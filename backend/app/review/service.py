"""Human review workflow for staged medicine records (Phase 2.3).

`ReviewService` is the only intended path from staged records to
publication. It adds what the repository deliberately does not decide:
who may act (roles), that a claim may be verified only against a verified
source in the medicine's jurisdiction, and the reviewer-facing dossier
(queue, conflicts, missing metadata). The repository re-enforces the
evidence rules at verify/publish time, so direct repository calls cannot
publish on weaker evidence.
"""

from dataclasses import dataclass

from app.ingestion.normalizer import normalize_claim_text
from app.models import LICENCE_STATUSES
from app.repositories.medicine_repository import MedicineRepository

ROLES = ("reviewer", "admin")


@dataclass(frozen=True)
class ReviewerIdentity:
    name: str
    role: str = "reviewer"

    def __post_init__(self):
        if not self.name or not str(self.name).strip():
            raise ValueError("reviewer name is required")
        if self.role not in ROLES:
            raise ValueError(f"role must be one of {', '.join(ROLES)}")


class ReviewService:
    def __init__(self, repository: MedicineRepository):
        self._repository = repository

    # -- authorization -------------------------------------------------------

    @staticmethod
    def _require_role(actor: ReviewerIdentity, *roles: str) -> None:
        if not isinstance(actor, ReviewerIdentity):
            raise PermissionError("a reviewer identity is required")
        if actor.role not in roles:
            raise PermissionError(
                f"role '{actor.role}' cannot perform this action (requires: {', '.join(roles)})"
            )

    def _require_reviewer(self, actor: ReviewerIdentity) -> None:
        self._require_role(actor, "reviewer", "admin")

    # -- queue / dossier -----------------------------------------------------

    def list_pending_queue(self, actor: ReviewerIdentity, jurisdiction: str | None = None, limit: int = 50) -> list[dict]:
        self._require_reviewer(actor)
        return self._repository.list_pending_medicines(jurisdiction=jurisdiction, limit=limit)

    def get_medicine_dossier(self, actor: ReviewerIdentity, medicine_id: str) -> dict:
        """Full review view: identity, sources, claims, conflicts, gaps."""
        self._require_reviewer(actor)
        medicine = self._repository._fetch_one("medicines", medicine_id)
        if medicine is None:
            raise ValueError(f"medicine {medicine_id} not found")
        sources = self._repository.sources_for_medicine(medicine_id)
        claims = self._repository.claims_for_medicine(medicine_id)

        sources_by_id = {str(s.get("id")): s for s in sources}
        for claim in claims:
            claim["source_title"] = (sources_by_id.get(str((claim.get("source") or {}).get("id", ""))) or {}).get(
                "title"
            ) or (claim.get("source") or {}).get("title")

        conflicts: list[dict] = []
        by_type: dict[str, list[dict]] = {}
        for claim in claims:
            if claim.get("verification_status") == "superseded":
                continue
            by_type.setdefault(str(claim.get("claim_type")), []).append(claim)
        for claim_type, group in by_type.items():
            texts = {normalize_claim_text(str(c.get("claim_text") or "")) for c in group}
            jurisdictions = {str(c.get("jurisdiction")) for c in group if c.get("jurisdiction")}
            if len(texts) > 1 or len(jurisdictions) > 1:
                conflicts.append(
                    {
                        "claim_type": claim_type,
                        "claim_ids": [str(c.get("id")) for c in group],
                        "texts": [c.get("claim_text") for c in group],
                        "jurisdictions": sorted(jurisdictions),
                    }
                )

        missing: list[dict] = []
        for field_name in ("manufacturer", "strength_text", "dosage_form", "route_of_admin"):
            if not medicine.get(field_name):
                missing.append({"scope": "medicine", "field": field_name})
        for source in sources:
            for field_name in ("reference_identifier", "accessed_at"):
                if not source.get(field_name):
                    missing.append({"scope": "source", "source_id": source.get("id"), "field": field_name})
            if source.get("licence_status", "unknown") == "unknown":
                missing.append({"scope": "source", "source_id": source.get("id"), "field": "licence_status"})

        return {
            "medicine": medicine,
            "sources": sources,
            "claims": claims,
            "conflicts": conflicts,
            "missing_metadata": missing,
        }

    # -- source decisions ------------------------------------------------------

    def verify_source(self, actor: ReviewerIdentity, source_id: str, notes: str | None = None) -> dict:
        self._require_reviewer(actor)
        return self._repository.verify_source(source_id, actor.name, notes)

    def reject_source(self, actor: ReviewerIdentity, source_id: str, reason: str) -> dict:
        self._require_reviewer(actor)
        if not reason or not reason.strip():
            raise ValueError("a rejection reason is required")
        return self._repository.reject_source(source_id, actor.name, reason)

    def set_source_licence(
        self, actor: ReviewerIdentity, source_id: str, licence_status: str, notes: str | None = None
    ) -> dict:
        self._require_reviewer(actor)
        if licence_status not in LICENCE_STATUSES:
            raise ValueError(f"licence_status must be one of {', '.join(LICENCE_STATUSES)}")
        return self._repository.set_source_licence(source_id, actor.name, licence_status, notes)

    # -- claim decisions ---------------------------------------------------------

    def _claim_and_medicine(self, claim_id: str) -> tuple[dict, dict]:
        claim = self._repository._fetch_one("medicine_claims", claim_id)
        if claim is None:
            raise ValueError(f"claim {claim_id} not found")
        medicine = self._repository._fetch_one("medicines", str(claim.get("medicine_id")))
        if medicine is None:
            raise ValueError(f"medicine {claim.get('medicine_id')} not found")
        claim.setdefault("id", claim_id)
        return claim, medicine

    def verify_claim(self, actor: ReviewerIdentity, claim_id: str, notes: str | None = None) -> dict:
        """Verify one claim only if its source is verified and jurisdictions match."""
        self._require_reviewer(actor)
        claim, medicine = self._claim_and_medicine(claim_id)
        status = claim.get("verification_status", "pending_review")
        if status in ("rejected", "superseded"):
            raise ValueError(f"cannot verify a {status} claim")
        source = self._repository._fetch_one("medicine_sources", str(claim.get("source_id")))
        if source is None or not source.get("is_verified"):
            raise ValueError("cannot verify a claim whose source is not verified")
        claim_jurisdiction = claim.get("jurisdiction")
        country = str(medicine.get("country_code") or "").upper()
        if claim_jurisdiction and str(claim_jurisdiction).upper() != country:
            raise ValueError(
                f"claim jurisdiction {claim_jurisdiction} does not match medicine jurisdiction {country}"
            )
        return self._repository.verify_claim(claim_id, actor.name, notes)

    def reject_claim(self, actor: ReviewerIdentity, claim_id: str, reason: str) -> dict:
        self._require_reviewer(actor)
        if not reason or not reason.strip():
            raise ValueError("a rejection reason is required")
        return self._repository.reject_claim(claim_id, actor.name, reason)

    def request_correction(self, actor: ReviewerIdentity, claim_id: str, notes: str) -> dict:
        self._require_reviewer(actor)
        if not notes or not notes.strip():
            raise ValueError("correction notes are required")
        return self._repository.request_correction(claim_id, actor.name, notes)

    def correct_claim(self, actor: ReviewerIdentity, claim_id: str, new_text: str, reason: str) -> dict:
        self._require_reviewer(actor)
        if not reason or not reason.strip():
            raise ValueError("a correction reason is required")
        return self._repository.correct_claim(claim_id, actor.name, new_text, reason)

    # -- medicine decisions -------------------------------------------------------

    def verify_medicine(self, actor: ReviewerIdentity, medicine_id: str) -> dict:
        self._require_reviewer(actor)
        return self._repository.verify_medicine(medicine_id, actor.name, actor=actor.name)

    def publish_medicine(self, actor: ReviewerIdentity, medicine_id: str) -> dict:
        """Publication is an admin action on top of repository evidence checks."""
        self._require_role(actor, "admin")
        return self._repository.publish_medicine(medicine_id, actor=actor.name)

    def reject_medicine(self, actor: ReviewerIdentity, medicine_id: str, reason: str | None = None) -> dict:
        self._require_reviewer(actor)
        return self._repository.reject_medicine(medicine_id, actor=actor.name, reason=reason)

    def rollback_publication(self, actor: ReviewerIdentity, medicine_id: str, reason: str | None = None) -> dict:
        self._require_role(actor, "admin")
        return self._repository.rollback_publication(medicine_id, actor=actor.name, reason=reason)

    def rollback_run(self, actor: ReviewerIdentity, run_id: str) -> int:
        self._require_role(actor, "admin")
        return self._repository.rollback_run(run_id, actor=actor.name)

    # -- RxNorm identity mapping decisions (Phase 2.6) ---------------------------
    #
    # Terminology review only: accepting a mapping records the reviewed
    # RxCUI for a medicine; it verifies no claim and publishes nothing.

    def list_pending_identity_mappings(self, actor: ReviewerIdentity, limit: int = 50) -> list[dict]:
        self._require_reviewer(actor)
        return self._repository.list_pending_identity_mappings(limit=limit)

    def accept_identity_mapping(self, actor: ReviewerIdentity, mapping_id: str) -> dict:
        self._require_reviewer(actor)
        return self._repository.review_identity_mapping(mapping_id, actor.name, "accepted")

    def reject_identity_mapping(self, actor: ReviewerIdentity, mapping_id: str, reason: str) -> dict:
        self._require_reviewer(actor)
        if not reason or not reason.strip():
            raise ValueError("a rejection reason is required")
        return self._repository.review_identity_mapping(mapping_id, actor.name, "rejected", reason)
