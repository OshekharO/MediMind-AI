"""Phase 4.12 R1/R2: source registry completeness (unit, no DB)."""

from app.ingestion.source_registry import (
    DOCUMENT_SHA256_TO_SOURCE,
    MANUFACTURER_SOURCE_IDS,
    SOURCES,
    eligibility,
    get_source,
    list_sources,
)

NEW_SOURCE_IDS = {
    "gujarat_edl",
    "delhi_eml",
    "nhsrc_aam_shc_eml",
    "nhsrc_aam_phc_uphc_eml",
    "who_eml_2025",
    "ema_medicines",
}


def test_registry_has_33_sources_including_six_new_dailymed_openfda_and_manufacturers():
    # 24 pre-4.46 (incl. openFDA) + 9 Phase 4.46 manufacturers.
    assert len(SOURCES) == 33
    assert NEW_SOURCE_IDS <= set(SOURCES)
    assert MANUFACTURER_SOURCE_IDS <= set(SOURCES)
    assert len(list_sources()) == 33


def test_existing_classifications_preserved():
    assert get_source("pib_pmbjp").usage == "supported"
    assert get_source("nppa_prices").usage == "supported"
    assert get_source("nlem").usage == "permission_required"
    assert get_source("cdsco_manual").usage == "manual_only"
    assert get_source("mohfw_stg").usage == "excluded"


def test_new_sources_start_unresolved_permission_required():
    for source_id in NEW_SOURCE_IDS:
        definition = get_source(source_id)
        assert definition.usage == "permission_required", source_id
        basis = definition.licence_basis.lower()
        if source_id == "who_eml_2025":
            # Phase 4.46: the licence page was inspected in the document
            # itself (p.2), so the basis is resolved-with-restrictions.
            assert "cc by-nc-sa 3.0 igo" in basis
        else:
            assert "unresolved" in basis or "unverified" in basis, source_id


def test_jurisdiction_is_data():
    assert get_source("who_eml_2025").jurisdiction == "GLOBAL"
    assert get_source("ema_medicines").jurisdiction == "EU"
    assert get_source("dailymed_spl").jurisdiction == "US"
    assert get_source("openfda_drugsfda").jurisdiction == "US"
    for source_id, definition in SOURCES.items():
        if source_id not in ("who_eml_2025", "ema_medicines", "dailymed_spl", "openfda_drugsfda"):
            assert definition.jurisdiction == "IN", source_id
            assert definition.to_dict()["jurisdiction"] == "IN", source_id


def test_nhsrc_documents_are_distinct_sources():
    shc = get_source("nhsrc_aam_shc_eml")
    phc = get_source("nhsrc_aam_phc_uphc_eml")
    assert shc.source_id != phc.source_id
    assert shc.display_name != phc.display_name


def test_new_sources_blocked_without_licence_evidence():
    for source_id in NEW_SOURCE_IDS:
        allowed, _reason = eligibility(source_id, None)
        assert allowed is False, source_id
        allowed_blank, _ = eligibility(source_id, "   ")
        assert allowed_blank is False, source_id


def test_sha_map_exact_and_excludes_b7():
    assert len(DOCUMENT_SHA256_TO_SOURCE) == 9
    for sha, source_id in DOCUMENT_SHA256_TO_SOURCE.items():
        assert len(sha) == 64 and all(c in "0123456789abcdef" for c in sha)
        assert source_id in SOURCES
        assert SOURCES[source_id].jurisdiction in ("IN", "US", "GB", "EU", "GLOBAL")
    # B7 synthetic-test tombstone hash must stay unresolved (NULL source).
    assert "2dfe898f53119c2321d02facfe062fde259ab0a0739fd2d960a932752c384fdf" not in DOCUMENT_SHA256_TO_SOURCE
    # Spot-check the Phase 4.4 manifest mapping.
    assert DOCUMENT_SHA256_TO_SOURCE[
        "f54a140d9dc82880dcbb7672c18942417e8c9fe904376c742b6319665cdf9a08"] == "pib_pmbjp"
    assert DOCUMENT_SHA256_TO_SOURCE[
        "69daf7c8399b85978ba85e143d3af34e6ccf7f3d493b1e056daa7ef909d64eb2"] == "who_eml_2025"


def test_supported_sources_remain_eligible():
    for source_id in ("pib_pmbjp", "nppa_prices"):
        allowed, _ = eligibility(source_id, None)
        assert allowed is True
