"""Phase 4.50 regulatory-evidence classification (evidence only, no decisions).

Classifies what authoritative regulatory evidence already exists in stored
source rows for a medicine identity. This is deliberately NOT a regulatory
decision: recording one still requires an authenticated reviewer through
`MedicineReviewService.record_regulatory_verification`. The classifier is
deterministic, jurisdiction-bound, and mirrors its SQL form in
`evidence_case_sql` (queue filter, per-row column, overview aggregates) —
keep the Python and SQL predicates in sync.

Signal model (rows whose jurisdiction differs from the medicine's are
match candidates at most and never produce signals):

- US + `openfda_drugsfda` + application number + marketing status
  Prescription / Over-the-counter  -> approval signal
- US + `openfda_drugsfda` + application number + status containing
  "withdrawn"                       -> withdrawal signal
- US + `openfda_drugsfda` + application number + status Discontinued
                                    -> discontinued signal
- US + `openfda_drugsfda` + application number + any other status
  (e.g. tentative approval)         -> incomplete signal
- US + `dailymed_spl` row           -> incomplete signal (label presence;
  the row carries no application number)
- IN + `cdsco_manual` row           -> approval signal (manual_only
  authoritative source; rows exist only if an operator entered them)
- GLOBAL + `who_eml_2025`           -> no signal: WHO listing is not a
  national marketing authorization.

Combination: approval together with withdrawal/discontinued signals is
`conflicting_evidence` (a reviewer must adjudicate); `official_restriction_evidence`,
`official_nonapproval_evidence` and `source_unavailable` are part of the
reported vocabulary but are never produced from currently stored rows —
they require acquisition/decision records that do not exist yet, and
missing evidence is never silently translated into a negative decision.
"""

EVIDENCE_STATES = (
    "official_approval_evidence",
    "official_withdrawal_evidence",
    "official_restriction_evidence",
    "official_nonapproval_evidence",
    "evidence_incomplete",
    "conflicting_evidence",
    "no_authoritative_evidence",
    "source_unavailable",
)

_ACTIVE_STATUSES = {"prescription", "over-the-counter"}


def _row_signal(medicine_jurisdiction: str, source: dict) -> tuple[str | None, str | None]:
    """Return (signal, reason) for one source row; signal may be None."""
    if (source.get("jurisdiction") or "").upper() != medicine_jurisdiction:
        return None, "cross-jurisdiction source ignored for regulatory evidence"
    source_id = source.get("source_id") or ""
    meta = source.get("extraction_meta") or {}
    if not isinstance(meta, dict):
        meta = {}
    if medicine_jurisdiction == "US" and source_id == "openfda_drugsfda":
        application = str(meta.get("application_number") or "").strip()
        if not application:
            return None, "OpenFDA row without application number carries no approval evidence"
        status = str(meta.get("marketing_status") or "").strip().lower()
        if status in _ACTIVE_STATUSES:
            return "approval", f"FDA application {application} with marketing status {status}"
        if "withdrawn" in status:
            return "withdrawal", f"FDA application {application} withdrawn"
        if status == "discontinued":
            return "discontinued", f"FDA application {application} discontinued (not marketed)"
        return "incomplete", f"FDA application {application} with non-active status {status or 'unspecified'}"
    if medicine_jurisdiction == "US" and source_id == "dailymed_spl":
        return "incomplete", "DailyMed label present without an application number"
    if medicine_jurisdiction == "IN" and source_id == "cdsco_manual":
        return "approval", "CDSCO manual authoritative record present"
    if medicine_jurisdiction == "GLOBAL" and source_id == "who_eml_2025":
        return None, "WHO EML listing is not a national marketing authorization"
    return None, None


def classify_regulatory_evidence(medicine_jurisdiction: str, sources) -> dict:
    """Classify stored regulatory evidence for one medicine.

    `sources` rows need at least source_id, jurisdiction and
    extraction_meta. Returns {state, signals, reasons} where reasons are
    human-readable explanations of every contributing signal. The state
    is evidence classification only — never a recorded decision."""
    jurisdiction = (medicine_jurisdiction or "").upper()
    signals: list[str] = []
    reasons: list[str] = []
    for source in sources or []:
        signal, reason = _row_signal(jurisdiction, source)
        if reason and reason not in reasons:
            reasons.append(reason)
        if signal and signal not in signals:
            signals.append(signal)
    has_approval = "approval" in signals
    has_conflict = has_approval and ("withdrawal" in signals or "discontinued" in signals)
    if has_conflict:
        state = "conflicting_evidence"
    elif has_approval:
        state = "official_approval_evidence"
    elif "withdrawal" in signals:
        state = "official_withdrawal_evidence"
    elif signals:
        state = "evidence_incomplete"
    else:
        state = "no_authoritative_evidence"
    return {"state": state, "signals": signals, "reasons": reasons}


# -- SQL mirror (keep in sync with _row_signal) ----------------------------------

def _exists_openfda(predicate: str) -> str:
    return (
        "exists (select 1 from public.medicine_sources ms_ev"
        " where ms_ev.medicine_id = m.id and ms_ev.jurisdiction = 'US'"
        " and ms_ev.source_id = 'openfda_drugsfda'"
        " and nullif(ms_ev.extraction_meta->>'application_number', '') is not null"
        f" and {predicate})"
    )


_APPROVAL_SQL = _exists_openfda(
    "lower(ms_ev.extraction_meta->>'marketing_status') in ('prescription', 'over-the-counter')")
_WITHDRAWAL_SQL = _exists_openfda(
    # %% stays a double wildcard in parameter-free queries and collapses
    # to % under psycopg parameter binding — correct in both paths.
    "lower(coalesce(ms_ev.extraction_meta->>'marketing_status', '')) like '%%withdrawn%%'")
_DISCONTINUED_SQL = _exists_openfda(
    "lower(ms_ev.extraction_meta->>'marketing_status') = 'discontinued'")
_INCOMPLETE_SQL = (
    "(exists (select 1 from public.medicine_sources ms_ev2"
    " where ms_ev2.medicine_id = m.id and ms_ev2.jurisdiction = 'US'"
    " and ms_ev2.source_id = 'openfda_drugsfda'"
    " and nullif(ms_ev2.extraction_meta->>'application_number', '') is not null"
    " and lower(ms_ev2.extraction_meta->>'marketing_status')"
    " not in ('prescription', 'over-the-counter'))"
    " or exists (select 1 from public.medicine_sources ms_ev3"
    " where ms_ev3.medicine_id = m.id and ms_ev3.jurisdiction = 'US'"
    " and ms_ev3.source_id = 'dailymed_spl'))"
)
_IN_APPROVAL_SQL = (
    "exists (select 1 from public.medicine_sources ms_ev4"
    " where ms_ev4.medicine_id = m.id and ms_ev4.jurisdiction = 'IN'"
    " and ms_ev4.source_id = 'cdsco_manual')"
)

EVIDENCE_CASE_SQL = (
    "case"
    f" when ({_APPROVAL_SQL} or {_IN_APPROVAL_SQL})"
    f" and ({_WITHDRAWAL_SQL} or {_DISCONTINUED_SQL}) then 'conflicting_evidence'"
    f" when {_APPROVAL_SQL} or {_IN_APPROVAL_SQL} then 'official_approval_evidence'"
    f" when {_WITHDRAWAL_SQL} then 'official_withdrawal_evidence'"
    f" when {_DISCONTINUED_SQL} or {_INCOMPLETE_SQL} then 'evidence_incomplete'"
    " else 'no_authoritative_evidence' end"
)
