"""Typed records for the verified medicine database (Phase 2.1).

These dataclasses are the in-process shape of medicine, brand, ingredient,
source, and claim rows. They carry no behaviour beyond row mapping;
validation lives in `app.ingestion.validator` and persistence in
`app.repositories.medicine_repository`. Nothing here populates the database
by itself, and no default marks a record verified or published.
"""

from dataclasses import dataclass, field

# Claim types that may be stored and rendered. There is deliberately no
# dosage claim type: the schema and this codebase cannot represent dosage
# recommendations.
CLAIM_TYPES = (
    "indication",
    "contraindication",
    "warning",
    "interaction",
    "storage",
    "side_effect",
)

SOURCE_TYPES = (
    "official_label",
    "regulator",
    "pharmacopoeia",
    "peer_reviewed",
    "clinical_guideline",
    "other_verified",
)

REGULATORY_STATUSES = ("approved", "unknown", "withdrawn", "restricted")

# Regulatory jurisdictions a source/claim may originate from. A claim's
# jurisdiction is where its source was published, never inferred from the
# reader's country: US label text must not be presented as Indian approval.
JURISDICTIONS = ("IN", "US", "GB", "EU")

VERIFICATION_STATUSES = ("pending_review", "verified", "rejected")

# Phase 2.3 claim review states. Corrections supersede: the old claim moves
# to `superseded` and a new `pending_review` claim carries the corrected text.
CLAIM_REVIEW_STATUSES = (
    "pending_review",
    "verified",
    "rejected",
    "needs_correction",
    "superseded",
)

SOURCE_REVIEW_STATUSES = ("pending_review", "verified", "rejected")

# Licence/reuse decision for a source, distinct from authenticity review.
LICENCE_STATUSES = ("unknown", "permitted", "restricted")

# RxNorm identity-enrichment mappings (Phase 2.6). Terminology only: an
# accepted mapping records that an RxCUI denotes a medicine's identity. It
# creates no clinical claims and never verifies or publishes anything.
IDENTITY_MAPPING_KINDS = ("generic", "brand", "ingredient")

IDENTITY_MAPPING_CLASSIFICATIONS = (
    "exact_name",
    "approximate",
    "ambiguous",
    "deprecated_remapped",
    "strength_form_mismatch",
    "related",
)

IDENTITY_MAPPING_REVIEW_STATUSES = ("pending_review", "accepted", "rejected")


@dataclass(frozen=True)
class IngredientRecord:
    name: str
    strength_text: str | None = None
    cas_number: str | None = None


@dataclass(frozen=True)
class MedicineRecord:
    generic_name: str
    manufacturer: str | None = None
    strength_text: str | None = None
    dosage_form: str | None = None
    route_of_admin: str | None = None
    country_code: str = "IN"
    regulatory_status: str = "unknown"
    requires_prescription: bool | None = None
    description: str | None = None
    brand_names: tuple[str, ...] = ()
    ingredients: tuple[IngredientRecord, ...] = ()


@dataclass(frozen=True)
class SourceRecord:
    title: str
    url: str
    source_type: str = "other_verified"
    publisher: str | None = None
    reference_identifier: str | None = None
    data_version: int | None = None
    accessed_at: str | None = None
    verified_at: str | None = None
    reviewer: str | None = None
    is_verified: bool = False
    # Jurisdiction the source was published in; resolved by the validator
    # (defaults to the medicine's country) before it reaches the repository.
    jurisdiction: str | None = None
    # SHA-256 hex of the original document bytes (e.g. DailyMed SPL XML).
    source_hash: str | None = None
    # Effective date of the document itself (not the access date), ISO date.
    effective_at: str | None = None
    # Operator who submitted a manual document; never a verification reviewer.
    submitted_by: str | None = None
    # Licence/reuse decision; `unknown` until a reviewer decides. Distinct
    # from authenticity verification and from the submitter's attestation.
    licence_status: str = "unknown"


@dataclass(frozen=True)
class ClaimRecord:
    claim_type: str
    claim_text: str
    # Index into StagedMedicine.sources identifying the supporting source.
    source_index: int = 0
    is_verified: bool = False
    # Jurisdiction the claim was sourced from; resolved by the validator
    # (defaults to its source's jurisdiction) before persistence.
    jurisdiction: str | None = None


@dataclass(frozen=True)
class StagedMedicine:
    """One medicine with its brands, ingredients, sources, and claims."""

    medicine: MedicineRecord
    sources: tuple[SourceRecord, ...] = ()
    claims: tuple[ClaimRecord, ...] = ()


@dataclass
class IngestionReport:
    received: int = 0
    staged: int = 0
    rejected: int = 0
    duplicates: int = 0
    staged_ids: list[str] = field(default_factory=list)
    rejections: list[dict] = field(default_factory=list)
    duplicate_of: list[dict] = field(default_factory=list)
    # Adapter-level outcomes that never became records (download failures).
    adapter_errors: list[dict] = field(default_factory=list)
    # Claim texts that differ between an incoming duplicate and the stored
    # record. Conflicts are reported for a reviewer; nothing is overwritten.
    conflicts: list[dict] = field(default_factory=list)
    # Sources refused because their licence does not permit reuse.
    license_restricted: list[dict] = field(default_factory=list)
    # Optional source fields a document did not provide (recorded, not fatal).
    missing_fields: list[dict] = field(default_factory=list)
