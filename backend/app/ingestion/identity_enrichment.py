"""RxNorm identity-enrichment service (Phase 2.6).

Turns a stored medicine identity (generic name, brands, stored
ingredients, strength, dosage form, country) into *proposed* RxNorm
terminology mappings, staged as ``pending_review`` rows in
``medicine_identity_mappings`` via the repository. Hard boundaries:

- Terminology only. This service creates no medicine claims, verifies
  nothing (clinical or otherwise), and never changes a medicine's
  verification or publication status.
- Human review decides. Every proposal waits in ``pending_review``
  until a reviewer accepts or rejects it through `ReviewService`.
- Reviewed identities are protected. If an accepted mapping already
  exists for the medicine, enrichment is a no-op (no adapter calls, no
  writes), and the repository re-checks the same rule at staging time.
- No cross-jurisdiction effects. Mappings belong to exactly one
  medicine row; enriching an IN medicine cannot touch a US one. An
  RxCUI attached to a non-US medicine is a US-terminology reference for
  reviewers, never an identity merge.
- Similar names never merge records. Candidate discovery is by exact
  name first, approximate only as a fallback, and strength/dosage-form
  comparison (where RxNorm exposes them) downgrades — never silently
  upgrades — a proposal's classification.

Partial API failures are reported per stage in the `EnrichmentReport`
and never abort staging of proposals that were resolved cleanly.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone

from app.ingestion.adapters.base import AdapterError
from app.ingestion.adapters.rxnorm import RxCuiHistory, RxNormAdapter, RxNormConcept
from app.ingestion.normalizer import normalize_name, strength_key
from app.repositories.medicine_repository import MedicineRepository

# Product-level TTYs whose names encode strength/formulation. Ingredient-
# level concepts (IN) must not be strength-compared.
PRODUCT_TTYS = {"SCD", "SBD", "SCDC", "SBDC", "GPCK", "BPCK"}

_MAX_CANDIDATES = 5


@dataclass
class EnrichmentReport:
    medicine_id: str
    staged: list[dict] = field(default_factory=list)
    skipped_existing: int = 0
    protected: bool = False
    no_match_terms: list[str] = field(default_factory=list)
    ambiguous: list[dict] = field(default_factory=list)
    diagnostics: list[dict] = field(default_factory=list)
    errors: list[dict] = field(default_factory=list)
    release_version: str | None = None


class IdentityEnrichmentService:
    def __init__(self, repository: MedicineRepository, adapter: RxNormAdapter | None = None):
        self._repository = repository
        self._adapter = adapter or RxNormAdapter()

    def enrich_medicine(self, medicine_id: str, actor: str = "rxnorm-enrichment") -> EnrichmentReport:
        medicine = self._repository._fetch_one("medicines", medicine_id)
        if medicine is None:
            raise ValueError(f"medicine {medicine_id} not found")
        report = EnrichmentReport(medicine_id=medicine_id)

        existing = self._repository.identity_mappings_for_medicine(medicine_id)
        if any(m.get("review_status") == "accepted" for m in existing):
            report.protected = True
            return report

        try:
            release = self._adapter.get_version()
        except AdapterError as exc:
            report.errors.append({"stage": "version", "error": str(exc)})
            return report
        report.release_version = release
        retrieved_at = datetime.now(timezone.utc).isoformat()

        proposals: list[dict] = []
        seen: set[tuple[str, str]] = set()

        def add(proposal: dict) -> None:
            key = (proposal["mapping_kind"], proposal["proposed_rxcui"])
            if key not in seen:
                seen.add(key)
                proposals.append(proposal)

        generic_proposals = self._generic_proposals(medicine, report, release, retrieved_at)
        for proposal in generic_proposals:
            add(proposal)
        self._ingredient_proposals(medicine, generic_proposals, report, release, retrieved_at, add)
        self._brand_proposals(medicine, report, release, retrieved_at, add)

        for proposal in proposals:
            if proposal.get("tty") in PRODUCT_TTYS and proposal.get("ndc_count") is None:
                try:
                    proposal["ndc_count"] = self._adapter.ndc_count(proposal["proposed_rxcui"])
                except AdapterError as exc:
                    report.errors.append(
                        {"stage": "ndcs", "rxcui": proposal["proposed_rxcui"], "error": str(exc)}
                    )

        if proposals:
            result = self._repository.stage_identity_mappings(medicine_id, proposals, actor)
            report.staged = result["staged"]
            report.skipped_existing = result["skipped_existing"]
            report.protected = bool(result.get("protected"))
        return report

    # -- generic-name discovery ------------------------------------------------

    def _generic_proposals(self, medicine, report, release, retrieved_at) -> list[dict]:
        generic = str(medicine.get("generic_name") or "")
        proposals: list[dict] = []
        try:
            exact_ids = self._adapter.find_by_exact_name(generic)
        except AdapterError as exc:
            report.errors.append({"stage": "exact_name", "term": generic, "error": str(exc)})
            return proposals

        if exact_ids:
            for rxcui in exact_ids[:_MAX_CANDIDATES]:
                proposal = self._candidate_proposal(
                    rxcui, medicine, report, release, retrieved_at, approximate=False
                )
                if proposal:
                    proposals.append(proposal)
        else:
            try:
                candidates = self._adapter.approximate(generic, max_entries=_MAX_CANDIDATES)
            except AdapterError as exc:
                report.errors.append({"stage": "approximate", "term": generic, "error": str(exc)})
                candidates = []
            if not candidates:
                report.no_match_terms.append(generic)
            for candidate in candidates:
                proposal = self._candidate_proposal(
                    candidate.rxcui,
                    medicine,
                    report,
                    release,
                    retrieved_at,
                    approximate=True,
                    score=candidate.score,
                )
                if proposal:
                    proposals.append(proposal)

        exact = [p for p in proposals if p["match_classification"] == "exact_name"]
        if len(exact) > 1:
            for proposal in exact:
                proposal["match_classification"] = "ambiguous"
            report.ambiguous.append(
                {"term": generic, "rxcuis": [p["proposed_rxcui"] for p in exact]}
            )
        return proposals

    def _candidate_proposal(
        self, rxcui, medicine, report, release, retrieved_at, *, approximate: bool, score=None
    ) -> dict | None:
        try:
            concept = self._adapter.get_properties(rxcui)
            history = self._adapter.get_history_status(rxcui)
        except AdapterError as exc:
            report.errors.append({"stage": "properties", "rxcui": rxcui, "error": str(exc)})
            return None
        classification, notes = self._classify(concept, medicine, history, approximate=approximate)
        return self._proposal(
            kind="generic",
            concept=concept,
            classification=classification,
            score=score if approximate else None,
            release=release,
            retrieved_at=retrieved_at,
            endpoint=f"/REST/rxcui/{rxcui}/properties",
            notes=notes,
        )

    # -- ingredient discovery ----------------------------------------------------

    def _ingredient_proposals(self, medicine, generic_proposals, report, release, retrieved_at, add) -> None:
        stored = self._repository.ingredients_for_medicine(str(medicine.get("id")))
        for ingredient in stored:
            name = str(ingredient.get("name") or "")
            if not name:
                continue
            concepts: list[RxNormConcept] = []
            try:
                ids = self._adapter.find_by_exact_name(name)
            except AdapterError as exc:
                report.errors.append({"stage": "exact_name", "term": name, "error": str(exc)})
                ids = []
            for rxcui in ids[:3]:
                try:
                    concept = self._adapter.get_properties(rxcui)
                except AdapterError as exc:
                    report.errors.append({"stage": "properties", "rxcui": rxcui, "error": str(exc)})
                    continue
                if concept.tty == "IN" or normalize_name(concept.name) == normalize_name(name):
                    concepts.append(concept)
            if len(concepts) == 1:
                concept = concepts[0]
                history = self._safe_history(concept.rxcui, report)
                classification, notes = self._classify(
                    concept, medicine, history, approximate=False
                )
                add(
                    self._proposal(
                        kind="ingredient",
                        concept=concept,
                        classification=classification,
                        score=None,
                        release=release,
                        retrieved_at=retrieved_at,
                        endpoint=f"/REST/rxcui/{concept.rxcui}/properties",
                        notes=notes,
                        ingredient_name=name,
                    )
                )
            elif len(concepts) > 1:
                report.ambiguous.append(
                    {"term": name, "rxcuis": [c.rxcui for c in concepts]}
                )
                for concept in concepts:
                    add(
                        self._proposal(
                            kind="ingredient",
                            concept=concept,
                            classification="ambiguous",
                            score=None,
                            release=release,
                            retrieved_at=retrieved_at,
                            endpoint=f"/REST/rxcui/{concept.rxcui}/properties",
                            ingredient_name=name,
                        )
                    )
            else:
                related = self._related_ingredient(name, generic_proposals, report)
                if related is not None:
                    add(
                        self._proposal(
                            kind="ingredient",
                            concept=related,
                            classification="related",
                            score=None,
                            release=release,
                            retrieved_at=retrieved_at,
                            endpoint=f"/REST/rxcui/{related.rxcui}/properties",
                            ingredient_name=name,
                        )
                    )
                else:
                    report.no_match_terms.append(name)
                    report.diagnostics.append({"term": name, "kind": "ingredient", "reason": "no_match"})

    def _related_ingredient(self, name, generic_proposals, report) -> RxNormConcept | None:
        for proposal in generic_proposals:
            try:
                related = self._adapter.related(proposal["proposed_rxcui"], ["IN"])
            except AdapterError as exc:
                report.errors.append(
                    {"stage": "related", "rxcui": proposal["proposed_rxcui"], "error": str(exc)}
                )
                continue
            for concept in related:
                if normalize_name(concept.name) == normalize_name(name):
                    return concept
        return None

    # -- brand discovery -----------------------------------------------------------

    def _brand_proposals(self, medicine, report, release, retrieved_at, add) -> None:
        for brand in self._repository.brands_for_medicine(str(medicine.get("id"))):
            try:
                concepts = self._adapter.drugs_by_name(brand)
            except AdapterError as exc:
                report.errors.append({"stage": "drugs", "term": brand, "error": str(exc)})
                continue
            sbds = [c for c in concepts if c.tty == "SBD"][:3]
            if not sbds:
                report.no_match_terms.append(brand)
                report.diagnostics.append({"term": brand, "kind": "brand", "reason": "no_match"})
                continue
            for sbd in sbds:
                history = self._safe_history(sbd.rxcui, report)
                base = (
                    "exact_name"
                    if normalize_name(sbd.synonym or "") == normalize_name(brand)
                    else "approximate"
                )
                classification, notes = self._classify(
                    sbd, medicine, history, approximate=(base == "approximate")
                )
                add(
                    self._proposal(
                        kind="brand",
                        concept=sbd,
                        classification=classification,
                        score=None,
                        release=release,
                        retrieved_at=retrieved_at,
                        endpoint="/REST/drugs",
                        notes=notes,
                    )
                )
                try:
                    generics = self._adapter.generic_concepts(sbd.rxcui)
                except AdapterError as exc:
                    report.errors.append(
                        {"stage": "generic", "rxcui": sbd.rxcui, "error": str(exc)}
                    )
                    continue
                for generic in generics[:1]:
                    add(
                        self._proposal(
                            kind="generic",
                            concept=generic,
                            classification="related",
                            score=None,
                            release=release,
                            retrieved_at=retrieved_at,
                            endpoint=f"/REST/rxcui/{sbd.rxcui}/generic",
                            notes=f"derived from brand '{brand}' ({sbd.rxcui})",
                        )
                    )

    # -- classification helpers ------------------------------------------------------

    def _safe_history(self, rxcui, report) -> RxCuiHistory:
        try:
            return self._adapter.get_history_status(rxcui)
        except AdapterError as exc:
            report.errors.append({"stage": "historystatus", "rxcui": rxcui, "error": str(exc)})
            return RxCuiHistory(status=None, is_current=None, remapped_date=None)

    @staticmethod
    def _strength_form_status(concept: RxNormConcept, medicine: dict) -> str:
        """'match' | 'mismatch' | 'unknown' for product-level concepts."""
        if concept.tty not in PRODUCT_TTYS:
            return "unknown"
        strength = strength_key(medicine.get("strength_text"))
        form = normalize_name(str(medicine.get("dosage_form") or ""))
        if not strength and not form:
            return "unknown"
        candidate = normalize_name(concept.name)
        checks: list[bool] = []
        if strength:
            checks.append(strength in candidate)
        if form:
            checks.append(bool(set(form.split()) & set(candidate.split())))
        if checks and all(checks):
            return "match"
        if any(not ok for ok in checks):
            return "mismatch"
        return "unknown"

    def _classify(self, concept, medicine, history, *, approximate: bool) -> tuple[str, str | None]:
        notes: list[str] = []
        if history is not None and history.deprecated:
            detail = history.status or "not current"
            notes.append(f"RxNorm status: {detail}")
            if history.remapped_date:
                notes.append(f"remapped {history.remapped_date}")
            if history.remapped_rxcui:
                notes.append(f"remapped to RxCUI {history.remapped_rxcui}")
            return "deprecated_remapped", "; ".join(notes) or None
        status = self._strength_form_status(concept, medicine)
        if status == "mismatch":
            notes.append("candidate strength/form does not match stored identity")
            return "strength_form_mismatch", "; ".join(notes)
        return ("approximate" if approximate else "exact_name"), None

    @staticmethod
    def _proposal(
        *,
        kind: str,
        concept: RxNormConcept,
        classification: str,
        score,
        release: str,
        retrieved_at: str,
        endpoint: str,
        notes: str | None = None,
        ingredient_name: str | None = None,
    ) -> dict:
        return {
            "mapping_kind": kind,
            "proposed_rxcui": concept.rxcui,
            "proposed_name": concept.name,
            "tty": concept.tty,
            "match_classification": classification,
            "match_score": score,
            "ingredient_rxcui": concept.rxcui if kind == "ingredient" else None,
            "ingredient_name": ingredient_name,
            "ndc_count": None,
            "release_version": release,
            "endpoint": endpoint,
            "retrieved_at": retrieved_at,
            "review_notes": notes,
        }
