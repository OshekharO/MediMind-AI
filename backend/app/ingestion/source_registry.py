"""Source registry and eligibility for Indian ingestion (Phase 4.2).

Every supported source is declared once here with its publisher,
jurisdiction, document formats, licence basis and usage classification.
Technical accessibility never implies a right to ingest: `usage` decides
whether an adapter may run at all, and `permission_required` sources
additionally need recorded licence evidence (see
`app.ingestion.document_adapters`) before any file is parsed.

This registry is descriptive code, not a migration on its own: since
Phase 4.12 the same sources are seeded into the DB-backed
`public.sources` table (migration 18; `dailymed_spl` added by the
Phase 4.23 migration 22), and human licence *decisions* are append-only
rows in `public.source_licence_decisions` recorded by the backend from
the authenticated session. This module stays the source of truth for
local adapter tooling and must mirror the DB seed.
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
    # Phase 4.12 (R1/R2): jurisdiction is data, not a hard-coded "IN".
    # GLOBAL/EU sources must stay representable and must never be
    # presented as Indian approval.
    jurisdiction: str = "IN"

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


def _manufacturer(source_id: str, display_name: str, licence_basis: str | None = None) -> SourceDefinition:
    return SourceDefinition(
        source_id=source_id,
        display_name=display_name,
        publisher=display_name,
        source_type="official_label",
        usage=USAGE_PERMISSION_REQUIRED,
        licence_basis=licence_basis or (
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
        # Phase 4.46: the remaining owner-named Indian-market MAHs. These
        # are Indian marketing-authorisation holders (multinational
        # subsidiaries included); only Indian-entity product documents
        # may ever be supplied under these source_ids. No MAH permission
        # letter is held in-system: licence decisions recorded Phase
        # 4.46 rest on the project-owner authorization of 2026-12-14,
        # restricted to operator-supplied documents (no automated
        # fetching) with identity-only extraction.
        _manufacturer(
            "alkem", "Alkem Laboratories",
            licence_basis=(
                "Manufacturer copyright (Indian MAH). No automated fetching; "
                "operator-supplied product documents only. Owner authorization "
                "for all seven licence scopes recorded Phase 4.46 (2026-12-14); "
                "no MAH permission letter is held in-system - see "
                "source_licence_decisions restrictions before any reliance "
                "beyond identity-only staging."
            ),
        ),
        _manufacturer(
            "mankind_pharma", "Mankind Pharma",
            licence_basis=(
                "Manufacturer copyright (Indian MAH). No automated fetching; "
                "operator-supplied product documents only. Owner authorization "
                "for all seven licence scopes recorded Phase 4.46 (2026-12-14); "
                "no MAH permission letter is held in-system - see "
                "source_licence_decisions restrictions before any reliance "
                "beyond identity-only staging."
            ),
        ),
        _manufacturer(
            "pfizer", "Pfizer Ltd, India",
            licence_basis=(
                "Manufacturer copyright (Indian MAH: Pfizer Ltd). No automated "
                "fetching; operator-supplied Indian product documents only. "
                "Owner authorization for all seven licence scopes recorded "
                "Phase 4.46 (2026-12-14); no MAH permission letter is held "
                "in-system - see source_licence_decisions restrictions before "
                "any reliance beyond identity-only staging."
            ),
        ),
        _manufacturer(
            "gsk", "GlaxoSmithKline Pharmaceuticals",
            licence_basis=(
                "Manufacturer copyright (Indian MAH). No automated fetching; "
                "operator-supplied Indian product documents only. Owner "
                "authorization for all seven licence scopes recorded Phase "
                "4.46 (2026-12-14); no MAH permission letter is held "
                "in-system - see source_licence_decisions restrictions before "
                "any reliance beyond identity-only staging."
            ),
        ),
        _manufacturer(
            "novartis", "Novartis India",
            licence_basis=(
                "Manufacturer copyright (Indian MAH). No automated fetching; "
                "operator-supplied Indian product documents only. Owner "
                "authorization for all seven licence scopes recorded Phase "
                "4.46 (2026-12-14); no MAH permission letter is held "
                "in-system - see source_licence_decisions restrictions before "
                "any reliance beyond identity-only staging."
            ),
        ),
        _manufacturer(
            "sanofi", "Sanofi India",
            licence_basis=(
                "Manufacturer copyright (Indian MAH). No automated fetching; "
                "operator-supplied Indian product documents only. Owner "
                "authorization for all seven licence scopes recorded Phase "
                "4.46 (2026-12-14); no MAH permission letter is held "
                "in-system - see source_licence_decisions restrictions before "
                "any reliance beyond identity-only staging."
            ),
        ),
        _manufacturer(
            "astrazeneca", "AstraZeneca Pharma India",
            licence_basis=(
                "Manufacturer copyright (Indian MAH). No automated fetching; "
                "operator-supplied Indian product documents only. Owner "
                "authorization for all seven licence scopes recorded Phase "
                "4.46 (2026-12-14); no MAH permission letter is held "
                "in-system - see source_licence_decisions restrictions before "
                "any reliance beyond identity-only staging."
            ),
        ),
        _manufacturer(
            "bayer", "Bayer Pharmaceuticals",
            licence_basis=(
                "Manufacturer copyright (Indian MAH). No automated fetching; "
                "operator-supplied Indian product documents only. Owner "
                "authorization for all seven licence scopes recorded Phase "
                "4.46 (2026-12-14); no MAH permission letter is held "
                "in-system - see source_licence_decisions restrictions before "
                "any reliance beyond identity-only staging."
            ),
        ),
        _manufacturer(
            "merck", "Merck Ltd, India",
            licence_basis=(
                "Manufacturer copyright (Indian MAH: Merck Ltd). No automated "
                "fetching; operator-supplied Indian product documents only. "
                "Owner authorization for all seven licence scopes recorded "
                "Phase 4.46 (2026-12-14); no MAH permission letter is held "
                "in-system - see source_licence_decisions restrictions before "
                "any reliance beyond identity-only staging."
            ),
        ),
        # Phase 4.12 R1/R2: the six corpus sources that had no registry
        # entry (Phase 4.11 audit). Classifications mirror migration 18's
        # public.sources seed exactly; all start permission_required
        # with unresolved licence basis -- nothing is invented, and the
        # two NHSRC documents stay distinct sources.
        SourceDefinition(
            source_id="gujarat_edl",
            display_name="Gujarat Essential Drugs List 2025-26",
            publisher="Gujarat Medical Services Corporation Ltd (GMSCL)",
            source_type="regulator",
            usage=USAGE_PERMISSION_REQUIRED,
            licence_basis=(
                "Unresolved: no licence classification researched or recorded for "
                "this document in repo evidence. Private retention only; "
                "reproduction, extraction, and identity-only use are not "
                "established pending a recorded human licence decision."
            ),
            formats=("pdf",),
            homepage="https://gmscl.gujarat.gov.in/",
            notes="State essential-drugs list (identity/presence evidence only). 26 of 32 Phase 4.5 research proposals cite this document; that research reading does not establish a usage right.",
        ),
        SourceDefinition(
            source_id="delhi_eml",
            display_name="Delhi Essential Medicines List 2013",
            publisher="Government of NCT of Delhi",
            source_type="regulator",
            usage=USAGE_PERMISSION_REQUIRED,
            licence_basis=(
                "Unresolved: licence classification unresearched in repo "
                "evidence. Private retention only pending a recorded human "
                "licence decision."
            ),
            formats=("pdf",),
            homepage="https://aaagh.delhi.gov.in/",
            notes="Superseded 2013 list (identity/presence evidence only; OCR-grade source).",
        ),
        SourceDefinition(
            source_id="nhsrc_aam_shc_eml",
            display_name="NHSRC Ayushman Arogya Mandir SHC essential medicines list",
            publisher="National Health Systems Resource Centre (NHSRC)",
            source_type="regulator",
            usage=USAGE_PERMISSION_REQUIRED,
            licence_basis=(
                "Unresolved: licence classification unresearched in repo "
                "evidence; no prior registry entry existed. Private retention "
                "only pending a recorded human licence decision."
            ),
            formats=("pdf",),
            homepage="https://nhsrcindia.org/",
            notes="Facility-level (SHC) essential medicines list; name-only identity evidence. Distinct source from the PHC/UPHC list.",
        ),
        SourceDefinition(
            source_id="nhsrc_aam_phc_uphc_eml",
            display_name="NHSRC Ayushman Arogya Mandir PHC/UPHC essential medicines list",
            publisher="National Health Systems Resource Centre (NHSRC)",
            source_type="regulator",
            usage=USAGE_PERMISSION_REQUIRED,
            licence_basis=(
                "Unresolved: licence classification unresearched in repo "
                "evidence; no prior registry entry existed. Private retention "
                "only pending a recorded human licence decision."
            ),
            formats=("pdf",),
            homepage="https://nhsrcindia.org/",
            notes="Facility-level (PHC/UPHC) essential medicines list; name-only identity evidence. Distinct source from the SHC list.",
        ),
        SourceDefinition(
            source_id="who_eml_2025",
            display_name="WHO Model List of Essential Medicines 2025 (24th)",
            publisher="World Health Organization",
            source_type="clinical_guideline",
            usage=USAGE_PERMISSION_REQUIRED,
            licence_basis=(
                "WHO EML 24th list front matter (inspected Phase 4.46, p.2): "
                "CC BY-NC-SA 3.0 IGO licence - copy/redistribute/adapt for "
                "non-commercial purposes with citation; share-alike required; "
                "no WHO endorsement implication; WHO logo not permitted. "
                "Supplementary international presence evidence only; never "
                "Indian approval."
            ),
            formats=("pdf",),
            homepage="https://www.who.int/",
            notes="International model list. Jurisdiction GLOBAL must never be presented as Indian approval.",
            jurisdiction="GLOBAL",
        ),
        SourceDefinition(
            source_id="ema_medicines",
            display_name="EMA medicines output report (dataset)",
            publisher="European Medicines Agency",
            source_type="regulator",
            usage=USAGE_PERMISSION_REQUIRED,
            licence_basis=(
                "Unresolved: reuse terms not captured in repo research. "
                "Private retention only; supplementary product-index/presence "
                "evidence in research only. A human licence decision is "
                "required before any reliance."
            ),
            formats=("xlsx",),
            homepage="https://www.ema.europa.eu/en",
            notes="EU product index (not product information). Jurisdiction EU must never be presented as Indian approval.",
            jurisdiction="EU",
        ),
        # Phase 4.23: DailyMed registered as a first-class source.
        # Registration is not permission: store/extract still require
        # separate recorded licence decisions (permission_required), and
        # publish/display/reproduce scopes are never granted by registry
        # membership alone.
        SourceDefinition(
            source_id="dailymed_spl",
            display_name="DailyMed SPL drug labels (US)",
            publisher="US National Library of Medicine (DailyMed)",
            source_type="official_label",
            usage=USAGE_PERMISSION_REQUIRED,
            licence_basis=(
                "NLM Web Policies (Copyright): works produced by the U.S. "
                "government are not subject to copyright protection in the "
                "United States and may be freely used or reproduced without "
                "permission in the U.S. with NLM acknowledgement ('Courtesy "
                "of the National Library of Medicine' / 'Source: National "
                "Library of Medicine'). DailyMed also states that NLM does "
                "not review SPL content prior to publication and no "
                "endorsement is implied by inclusion; SPLs are "
                "manufacturer-submitted labeling, and NLM cannot guarantee "
                "the copyright status of any item. Store/extract decisions "
                "are therefore recorded separately by a human licence "
                "reviewer; registration alone grants nothing."
            ),
            formats=("xml",),
            homepage="https://dailymed.nlm.nih.gov/dailymed/",
            notes=(
                "US jurisdiction only; presence of a label is not an "
                "approval claim (regulatory_status stays unknown). The SPL "
                "dosage section (34068-7) is deliberately unmapped. "
                "Document version identity is setid + SPL version + "
                "effective date + SHA-256. Acquisition method: DailyMed "
                "SPL XML download from the official setid URL."
            ),
            jurisdiction="US",
        ),
    SourceDefinition(
        source_id="openfda_drugsfda",
        display_name="openFDA Drugs@FDA (US)",
        publisher="US Food and Drug Administration",
        source_type="regulator",
        usage=USAGE_PERMISSION_REQUIRED,
        licence_basis=(
            "openFDA is a public US government API (FDA). Data is in the "
            "public domain (US government work). No clinical-claims permission "
            "is implied by identity/terminology use; clinical content requires "
            "separate review."
        ),
        formats=("json",),
        homepage="https://open.fda.gov/apis/drug/drugsfda/",
        notes="US regulatory application database: sponsor, brand, active "
              "ingredients, strength, dosage form, route, marketing status. "
              "Identity/terminology source only; not a medicine catalogue.",
        jurisdiction="US",
    ),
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


# Phase 4.46: MAH (manufacturer) sources route to the identity-only
# ManufacturerDocumentAdapter. Membership is explicit data, tested
# against the registry above; never infer manufacturer-ness from
# source_id naming patterns.
MANUFACTURER_SOURCE_IDS = frozenset({
    "sun_pharma",
    "cipla",
    "dr_reddy",
    "lupin",
    "zydus",
    "torrent_pharma",
    "abbott_india",
    "alkem",
    "mankind_pharma",
    "pfizer",
    "gsk",
    "novartis",
    "sanofi",
    "astrazeneca",
    "bayer",
    "merck",
})


# Phase 4.12 R1: controlled artifact-to-source resolution is by EXACT
# full-document SHA-256 only (Phase 4.4 manifest, re-verified in
# Phase 4.11). Never infer a source from filename, organisation, or URL
# similarity. The B7 synthetic-test tombstone hash is deliberately
# absent: it has no source and must stay unresolved (NULL).
DOCUMENT_SHA256_TO_SOURCE: dict[str, str] = {
    "f54a140d9dc82880dcbb7672c18942417e8c9fe904376c742b6319665cdf9a08": "pib_pmbjp",
    "af77341daa9dc5e6a17823dfd62a45c504ac2efb1b8f3a9e0d48404150ff7e57": "nppa_prices",
    "17dfa27760a73cee226392109a4e96f2594921431cfd6b7a8acfe8eab5e01533": "nlem",
    "73df25962cf941b10fb513c3fd4c896e6383e5ac8a265ed604f0f9d7dfc5f2ac": "gujarat_edl",
    "dd0fd7940087188fcdcbbe675efe7df7c43de4ea6161b6b6bdcf43bd1d105050": "delhi_eml",
    "113d4e6a94a6a0d05b11fdaa939554ca67e961dc76bd9200ab7e26d3e78821fb": "nhsrc_aam_shc_eml",
    "0677d3c5cd39d8f093cc37d6bdd0af03993aa123896ad9c095fae22d85a586f0": "nhsrc_aam_phc_uphc_eml",
    "69daf7c8399b85978ba85e143d3af34e6ccf7f3d493b1e056daa7ef909d64eb2": "who_eml_2025",
    "9998be545198fef589dd932ee3262b9917b4e030d69d7e2eda48653f97075fb1": "ema_medicines",
}
