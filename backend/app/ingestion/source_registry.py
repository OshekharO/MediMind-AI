"""Source registry and eligibility for Indian ingestion (Phase 4.2).

Every supported source is declared once here with its publisher,
jurisdiction, document formats, licence basis and usage classification.
Technical accessibility never implies a right to ingest: `usage` decides
whether an adapter may run at all, and `permission_required` sources
additionally need recorded licence evidence (see
`app.ingestion.document_adapters`) before any file is parsed.

This registry is descriptive code, not a migration: licence *decisions*
on staged rows still belong to reviewers via the existing review CLI
(`licence_status` starts `unknown` on every staged source).
"""

from dataclasses import dataclass

USAGE_SUPPORTED = "supported"
USAGE_PERMISSION_REQUIRED = "permission_required"
USAGE_MANUAL_ONLY = "manual_only"
USAGE_EXCLUDED = "excluded"

USAGES = (
    USAGE_SUPPORTED,
    USAGE_PERMISSION_REQUIRED,
    USAGE_MANUAL_ONLY,
    USAGE_EXCLUDED,
)


@dataclass(frozen=True)
class SourceDefinition:
    source_id: str
    display_name: str
    publisher: str
    source_type: str
    usage: str
    licence_basis: str
    formats: tuple[str, ...]
    homepage: str
    notes: str = ""

    @property
    def jurisdiction(self) -> str:
        return "IN"

    def to_dict(self) -> dict:
        return {
            "source_id": self.source_id,
            "display_name": self.display_name,
            "publisher": self.publisher,
            "jurisdiction": self.jurisdiction,
            "source_type": self.source_type,
            "usage": self.usage,
            "licence_basis": self.licence_basis,
            "formats": list(self.formats),
            "homepage": self.homepage,
            "notes": self.notes,
        }


def _manufacturer(source_id: str, display_name: str) -> SourceDefinition:
    return SourceDefinition(
        source_id=source_id,
        display_name=display_name,
        publisher=display_name,
        source_type="official_label",
        usage=USAGE_PERMISSION_REQUIRED,
        licence_basis=(
            "Manufacturer copyright; sampled Indian MAH terms (CiplaMed, Sun Pharma) "
            "allow personal/non-commercial use only and prohibit scraping without "
            "prior written permission. Per-MAH written licence required."
        ),
        formats=("pdf", "html", "json", "csv"),
        homepage="",
        notes="Structured/manual supply only under a recorded per-MAH licence; no automated fetching.",
    )


SOURCES: dict[str, SourceDefinition] = {
    definition.source_id: definition
    for definition in (
        SourceDefinition(
            source_id="pib_pmbjp",
            display_name="PIB PMBJP medicine-list annexure",
            publisher="Press Information Bureau, Government of India",
            source_type="regulator",
            usage=USAGE_SUPPORTED,
            licence_basis=(
                "PIB Copyright Policy: material may be reproduced free of charge with "
                "no prior approval, accurately and with prominent source acknowledgement; "
                "third-party material excluded (reviewer confirms annexure applicability)."
            ),
            formats=("pdf", "txt", "csv"),
            homepage="https://pib.gov.in/",
            notes="Identity fields only. Annexure republishes PMBJP list values quarterly.",
        ),
        SourceDefinition(
            source_id="nppa_prices",
            display_name="NPPA ceiling-price lists and Gazette orders",
            publisher="National Pharmaceutical Pricing Authority",
            source_type="regulator",
            usage=USAGE_SUPPORTED,
            licence_basis=(
                "NPPA Copyright Policy: material may be reproduced free of charge in any "
                "format or media without requiring specific permission, accurately and "
                "with prominent source acknowledgement; third-party material excluded."
            ),
            formats=("pdf", "txt", "csv", "json", "xlsx"),
            homepage="https://nppa.gov.in/",
            notes="Scheduled formulations only. Prices are parsed solely to be discarded; MediMind stores no prices.",
        ),
        SourceDefinition(
            source_id="pmbi_products",
            display_name="PMBI Jan Aushadhi product and MRP list (CSV)",
            publisher="Pharmaceuticals & Medical Devices Bureau of India (PMBI)",
            source_type="regulator",
            usage=USAGE_PERMISSION_REQUIRED,
            licence_basis=(
                "PMBI Copyright Policy: reproduction allowed after taking proper "
                "permission by mail, accurately and with prominent acknowledgement."
            ),
            formats=("csv", "xlsx"),
            homepage="https://pmbi.co.in/",
            notes="Identity fields only; MRP/unit-size columns are discarded by the adapter.",
        ),
        SourceDefinition(
            source_id="nlem",
            display_name="National List of Essential Medicines (NLEM)",
            publisher="Ministry of Health and Family Welfare",
            source_type="regulator",
            usage=USAGE_PERMISSION_REQUIRED,
            licence_basis=(
                "Unresolved: no single governing reuse text located for the NLEM PDF "
                "(MoHFW vs host-domain policies conflict). Written clarification required."
            ),
            formats=("csv", "json", "xlsx"),
            homepage="https://www.mohfw.gov.in/",
            notes="Operator-transcribed structured supply only; PDF table layout is not auto-parsed.",
        ),
        SourceDefinition(
            source_id="cdsco_manual",
            display_name="CDSCO manual submissions",
            publisher="Central Drugs Standard Control Organisation",
            source_type="regulator",
            usage=USAGE_MANUAL_ONLY,
            licence_basis=(
                "CDSCO Copyright Policy: contents may not be reproduced partially or "
                "fully without due permission from CDSCO. Manual transcription still "
                "needs the operator licence attestation and, for claims, permission scope."
            ),
            formats=("json",),
            homepage="https://cdsco.gov.in/",
            notes="Backed by the existing CDSCOAdapter manual-submission path; no automated CDSCO fetching.",
        ),
        SourceDefinition(
            source_id="ipc_nfi",
            display_name="National Formulary of India (NFI)",
            publisher="Indian Pharmacopoeia Commission",
            source_type="pharmacopoeia",
            usage=USAGE_PERMISSION_REQUIRED,
            licence_basis=(
                "NFI is sold (digital/print) under IPC copyright; edition notices prohibit "
                "reproduction without prior written permission of IPC."
            ),
            formats=("json", "csv"),
            homepage="https://ipc.gov.in/",
            notes="Structured/manual supply only under IPC written permission. Best-structured Indian claim source if licensed.",
        ),
        SourceDefinition(
            source_id="ipc_pharmacopoeia",
            display_name="Indian Pharmacopoeia monographs",
            publisher="Indian Pharmacopoeia Commission",
            source_type="pharmacopoeia",
            usage=USAGE_PERMISSION_REQUIRED,
            licence_basis=(
                "IP is sold by subscription (IP Online); terms prohibit unauthorised "
                "circulation/copying. Quality standards, not label claims."
            ),
            formats=("json", "csv"),
            homepage="https://ipc.gov.in/",
            notes="Identity corroboration at most; never a clinical-claim source.",
        ),
        SourceDefinition(
            source_id="mohfw_stg",
            display_name="MoHFW Standard Treatment Guidelines",
            publisher="Ministry of Health and Family Welfare",
            source_type="clinical_guideline",
            usage=USAGE_EXCLUDED,
            licence_basis="Mixed/unknown portal policies; documents contain dosing regimens.",
            formats=("pdf",),
            homepage="https://clinicalestablishments.mohfw.gov.in/standard-treatment-guidelines",
            notes="Excluded: guideline statements are not medicine-label claims and dosage annexures must not be ingested. Revisit only under a dedicated governance decision.",
        ),
        SourceDefinition(
            source_id="cdsco_sugam_web",
            display_name="CDSCO SUGAM search website",
            publisher="Central Drugs Standard Control Organisation",
            source_type="regulator",
            usage=USAGE_EXCLUDED,
            licence_basis="CDSCO prohibits reproduction without due permission; search UI JSON is not a licensed API.",
            formats=("html", "json"),
            homepage="https://cdsco.gov.in/",
            notes="Excluded: no automated collection from the approvals-search UI. Use cdsco_manual with permission scope instead.",
        ),
        _manufacturer("sun_pharma", "Sun Pharmaceutical Industries"),
        _manufacturer("cipla", "Cipla"),
        _manufacturer("dr_reddy", "Dr. Reddy's Laboratories"),
        _manufacturer("lupin", "Lupin"),
        _manufacturer("zydus", "Zydus Lifesciences"),
        _manufacturer("torrent_pharma", "Torrent Pharmaceuticals"),
        _manufacturer("abbott_india", "Abbott India"),
    )
}


def get_source(source_id: str) -> SourceDefinition:
    try:
        return SOURCES[source_id]
    except KeyError:
        known = ", ".join(sorted(SOURCES))
        raise KeyError(f"unknown source_id {source_id!r}; known sources: {known}") from None


def list_sources() -> list[SourceDefinition]:
    return [SOURCES[key] for key in sorted(SOURCES)]


def eligibility(source_id: str, licence_evidence: str | None) -> tuple[bool, str]:
    """Decide whether a document from this source may be parsed at all.

    `supported` sources may run under their published policies (the
    reviewer still decides licence_status per staged row later).
    `permission_required` sources need non-empty licence evidence recorded
    by the operator (CLI `--licence-evidence` or a prior `source register`
    entry). `manual_only` sources run through the structured/manual path
    with per-submission attestation. `excluded` never runs.
    """
    definition = get_source(source_id)
    if definition.usage == USAGE_SUPPORTED:
        return True, "source usage is supported under its published policy"
    if definition.usage == USAGE_PERMISSION_REQUIRED:
        if licence_evidence and licence_evidence.strip():
            return True, "licence evidence recorded by operator"
        return False, (
            f"source {source_id} requires recorded licence evidence before ingestion "
            f"({definition.licence_basis})"
        )
    if definition.usage == USAGE_MANUAL_ONLY:
        return True, "manual-submission source; per-record attestation still required"
    return False, f"source {source_id} is excluded from ingestion: {definition.notes or definition.licence_basis}"
