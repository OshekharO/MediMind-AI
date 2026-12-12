# Phase 4.6 — Conflict Resolution Report

Date: 2026-12-12. **Human decisions recorded: none.** All 536 conflicts are
`pending`. Conflicts are preserved and surfaced — never majority-voted away,
never merged by similar names, and jurisdiction is never changed to force a
match.

## Conflict inventory (536 records, tiered for review order)

| Tier | Label | Count | Meaning |
| --- | --- | --- | --- |
| 1 | `strength_mismatch` | 210 | Official Indian sources list the name but no matching strength (`official_sources_list_name_but_no_matching_strength`) |
| 2 | `partial_combination_overlap` | 324 | Only part of a PIB combination appears in an official formulation (`partial_official_combination_overlap_only`) |
| 3 | `form_mismatch` | 2 | PIB form absent among official candidates for the name (`pib_form_not_present_among_official_candidates_for_name`) |
| 4 | `other_conflict` | 0 | — |

Each conflict item (`CONF-0001…`) shows the record's generic name, strength,
dosage form, and every conflicting field with its candidate values.

## Decision vocabulary

`acknowledge` (reviewer has seen the conflict and accepts the record stands
as-is, still pending) · `request_more_evidence` · `defer`. There is
deliberately **no** "resolve" decision that picks a winning value from this
workflow: picking values happens only through proposal approval against
official Indian evidence, and even then the conflict items stay in the queue
as the audit trail of the disagreement.

## Rules honoured

- Tier 1 (strength mismatch) is reviewed first because a wrong strength is
  the highest-risk silent error; tier 2 partial overlaps usually mean the
  official source lists a different combination product entirely.
- Salt/spelling variants (e.g. Amoxycillin vs Amoxicillin) are **not**
  conflicts resolved here — Phase 4.5 recorded them as unresolved
  (`salt_or_spelling_variant_only`, 84 entries) and they stay unresolved
  until official evidence matches exactly.
- International evidence (WHO/EMA/DailyMed/emc) cannot downgrade, upgrade,
  or settle an Indian conflict. It is supplementary context only.

## Counts by decision

Pending: 536 · Acknowledged: 0 · Request-more-evidence: 0 · Deferred: 0.
A reviewer session should work tier 1 → tier 2 → tier 3.
