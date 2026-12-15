"""Phase 4.47 tests: manufacturer HTML acquisition/extraction and the
identity-only eligibility outcome.

All medicine/brand names are invented structural fixtures. They pin
parsing and governance behaviour only. No test here fetches the network
or manufactures licence evidence.
"""

import pytest

from app.admin.publication_service import evaluate_eligibility
from app.ingestion.document_adapters import build_adapter
from app.ingestion.validator import validate_record


def _write(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return str(path)


def _build(tmp_path, source_id, filename, html):
    path = _write(tmp_path, filename, html)
    return build_adapter(source_id).build(
        path, operator="Tester", licence_evidence="evidence",
        source_url="https://example.invalid/catalogue",
    )


# -- Recognised HTML catalogue tables -----------------------------------------

SUN_HTML = """
<html><body>
<table>
  <tr><th>SUPER GROUP</th><th>PACK</th><th>Product Description</th>
      <th>Generic Description</th><th>STRENGTH</th><th>FORM</th><th>BRAND</th></tr>
  <tr><td>Cardiology</td><td>30s</td><td>Examplexacin 500</td>
      <td>Examplexacin</td><td>500 mg</td><td>TABLET</td><td>EXAMPLEX</td></tr>
  <tr><td>Cardiology</td><td>30s</td><td>Examplexacin 500</td>
      <td>Examplexacin</td><td>500 mg</td><td>TABLET</td><td>EXAMPLEX</td></tr>
  <tr><td>Neurology</td><td>10ml</td><td>Examplezepam solution</td>
      <td>Examplezepam</td><td>2 mg/ml</td><td>ORAL SOLUTION</td><td>EXEPAM</td></tr>
</table>
</body></html>
"""


def test_html_table_generic_strength_form_brand(tmp_path):
    result = _build(tmp_path, "sun_pharma", "india-products.html", SUN_HTML)
    assert len(result.records) == 2
    reasons = " ".join(e["error"] for e in result.errors)
    assert "duplicate identity within file" in reasons
    first = result.records[0]
    assert first["generic_name"] == "Examplexacin"
    assert first["strength"] == "500 mg"
    assert first["dosage_form"] == "TABLET"  # source-faithful, not rewritten
    assert first["brands"] == ["EXAMPLEX"]
    assert first["claims"] == []
    assert first["manufacturer"] == "Sun Pharma" or first["manufacturer"]
    meta = first["sources"][0]["extraction_meta"]
    assert meta == {
        "layout": "structured", "format": "html",
        "manufacturer_source": "sun_pharma",
    }
    staged, errors = validate_record(first)
    assert errors == [] and staged is not None
    assert "EXAMPLEX" in staged.medicine.brand_names


MANKIND_HTML = """
<html><body><table>
<tr><th>Brands</th><th>Molecule Description</th></tr>
<tr><td>Examplekind</td><td>Examplepamil Besilate</td></tr>
<tr><td>Examplekind-AM</td><td>Examplepamil + Examplepril</td></tr>
</table></body></html>
"""


def test_html_brand_molecule_table_stages_bare_rows_with_brand(tmp_path):
    # Official Brand|Molecule catalogues omit strengths; the explicit
    # brand column makes the structured row product evidence.
    result = _build(tmp_path, "mankind_pharma", "all-products.html", MANKIND_HTML)
    assert len(result.records) == 2
    assert result.records[0]["generic_name"] == "Examplepamil Besilate"
    assert result.records[0]["brands"] == ["Examplekind"]
    assert result.records[0]["sources"][0]["extraction_meta"]["format"] == "html"


ALKEM_HTML = """
<html><body><table>
<tr><th>Brand</th><th>Therapy Area</th><th>SKU</th><th>Strength</th></tr>
<tr><td>EXAMPLECEF</td><td>Anti-infective</td>
    <td>Examplecillin 250mg + Examplesulbactam 125mg Injection</td>
    <td>Examplecillin 250mg + Examplesulbactam 125mg Inj</td></tr>
<tr><td>EXMULTI</td><td>Supplements</td><td>EXM Tab</td>
    <td>Multivitamin, Multiminerals</td></tr>
<tr><td>EXONLY</td><td>Anti-infective</td><td>EXO 500 Tab</td>
    <td>Examplenem 500mg</td></tr>
</table></body></html>
"""


def test_html_strength_cell_identity_and_sku_form_fallback(tmp_path):
    result = _build(tmp_path, "alkem", "rx-products.html", ALKEM_HTML)
    by_generic = {r["generic_name"]: r for r in result.records}
    assert "Examplecillin + Examplesulbactam" in by_generic
    combo = by_generic["Examplecillin + Examplesulbactam"]
    assert combo["dosage_form"] == "Injection"
    assert combo["brands"] == ["EXAMPLECEF"]
    reasons = " ".join(e["error"] for e in result.errors)
    # Bare text in a strength cell is not an identity source.
    assert "strength cell carries no strength" in reasons
    # SKU-derived form fallback when neither name nor form column has one.
    assert by_generic["Examplenem"]["dosage_form"] == "Tablet"


ZYdus_HTML = """
<html><body><table>
<tr><th>BRAND</th><th>Therapy</th><th>SKU</th><th>STRENGTH</th></tr>
<tr><td>EXAMPLEZY</td><td>Cardiology</td><td>EZ-10 Tab</td><td></td></tr>
<tr><td>EXAMPLEZY2</td><td>Cardiology</td><td>EZ-20 Tab</td><td>Tonic preparation</td></tr>
</table></body></html>
"""


def test_html_no_strength_anywhere_quarantines(tmp_path):
    result = _build(tmp_path, "zydus", "products.html", ZYdus_HTML)
    assert result.records == []
    reasons = " ".join(e["error"] for e in result.errors)
    assert "missing generic name" in reasons
    assert "strength cell carries no strength" in reasons


# -- Abbott MOLECULE/FORM/STRENGTH blocks --------------------------------------

ABBOTT_HTML = """
<html><body>
<div>Heading EXAMPLEABB Description Business:
MOLECULE: Examplemycin FORM: Tablet STRENGTH: 250 mg BUSINESS AREAS: Cardiology</div>
<div>MOLECULE: Examplelongcillin FORM: Injection
STRENGTH: This lengthy paragraph describes the composition in detail without any
usable strength value stated anywhere in the text BUSINESS AREAS: Antibiotics</div>
</body></html>
"""


def test_abbott_molecule_blocks_and_overlong_strength_quarantine(tmp_path):
    result = _build(tmp_path, "abbott_india", "products-a-html.html", ABBOTT_HTML)
    assert len(result.records) == 1
    record = result.records[0]
    assert record["generic_name"] == "Examplemycin"
    assert record["strength"] == "250 mg"
    assert record["dosage_form"] == "Tablet"
    assert record["brands"] == ["EXAMPLEABB"]
    reasons = " ".join(e["error"] for e in result.errors)
    assert "overlong strength cell" in reasons


# -- No prose fallback ---------------------------------------------------------

PROSE_HTML = """
<html><body>
<h1>Examplecorp Products</h1>
<p>Examplecin 250 mg Tablet is our flagship therapy for illustrative purposes
and this marketing sentence must never become a medicine identity.</p>
<table><tr><th>Price</th><th>Date</th></tr><tr><td>100</td><td>2026</td></tr></table>
</body></html>
"""


def test_html_prose_page_yields_zero_records(tmp_path):
    result = _build(tmp_path, "cipla", "product-index.html", PROSE_HTML)
    assert result.records == []


# -- Guards --------------------------------------------------------------------

GUARDS_HTML = """
<html><body><table>
<tr><th>Generic Name</th><th>Strength</th><th>Dosage Form</th><th>Brand</th></tr>
<tr><td>(blank)</td><td>10 mg</td><td>Tablet</td><td>EXBLANK</td></tr>
<tr><td>(Device - example pen)</td><td>100 IU</td><td>Device</td><td>EXDEV</td></tr>
<tr><td>Examplegood</td><td>10 mg</td><td>Tablet</td><td>https://example.invalid/junk</td></tr>
<tr><td>Examplelongbrand</td><td>5 mg</td><td>Capsule</td><td>""" + ("B" * 61) + """</td></tr>
</table></body></html>
"""


def test_placeholder_descriptor_and_brand_guards(tmp_path):
    result = _build(tmp_path, "sanofi", "pharmaceutical-products.html", GUARDS_HTML)
    generics = {r["generic_name"] for r in result.records}
    assert generics == {"Examplegood", "Examplelongbrand"}
    reasons = " ".join(e["error"] for e in result.errors)
    assert "placeholder generic name" in reasons
    assert "non-identity descriptor" in reasons
    by_generic = {r["generic_name"]: r for r in result.records}
    # URL / overlong brand captures are discarded, never staged as brands.
    assert by_generic["Examplegood"]["brands"] == []
    assert by_generic["Examplelongbrand"]["brands"] == []


def test_overlong_dosage_form_quarantines(tmp_path):
    long_form = "F" * 201
    html = f"""
    <html><body><table>
    <tr><th>Generic Name</th><th>Strength</th><th>Dosage Form</th></tr>
    <tr><td>Exampleform</td><td>10 mg</td><td>{long_form}</td></tr>
    </table></body></html>
    """
    result = _build(tmp_path, "sanofi", "pharmaceutical-products.html", html)
    assert result.records == []
    reasons = " ".join(e["error"] for e in result.errors)
    assert "dosage form exceeds 200 characters" in reasons


def test_claim_bearing_html_row_quarantines_identity_only(tmp_path):
    html = """
    <html><body><table>
    <tr><th>Generic Name</th><th>Strength</th><th>Dosage Form</th><th>Claims</th></tr>
    <tr><td>Exampleclaim</td><td>10 mg</td><td>Tablet</td>
        <td>Reduces illustrative risk factors</td></tr>
    </table></body></html>
    """
    result = _build(tmp_path, "torrent_pharma", "products.html", html)
    assert result.records == []
    reasons = " ".join(e["error"] for e in result.errors)
    assert "identity-only" in reasons


def test_html_rows_require_licence_evidence(tmp_path):
    path = _write(tmp_path, "india-products.html", SUN_HTML)
    result = build_adapter("sun_pharma").build(
        path, operator="Tester",
        source_url="https://example.invalid/sun",
    )
    assert result.records == []
    assert result.license_restricted
    assert result.license_restricted[0]["source_id"] == "sun_pharma"


# -- Eligibility: identity-only records never publish -----------------------------

def _pending_identity_only():
    medicine = {
        "id": "00000000-0000-0000-0000-000000000001",
        "generic_name": "Examplexacin",
        "country_code": "IN",
        "verification_status": "pending_review",
        "is_published": False,
        "regulatory_status": "unknown",
    }
    sources = [{
        "id": "00000000-0000-0000-0000-000000000002",
        "source_id": "sun_pharma",
        "is_verified": False,
        "verification_status": "pending_review",
        "licence_status": "permitted",
    }]
    return medicine, sources


def test_identity_only_record_is_never_eligible():
    medicine, sources = _pending_identity_only()
    for permissions in ([], ["review.publish"]):
        result = evaluate_eligibility(
            medicine, sources, [], {"sun_pharma": "permitted"}, permissions,
        )
        assert result["eligible"] is False
        blocked = {g["id"] for g in result["gates"] if g["status"] == "blocked"}
        assert {
            "medicine_identity", "source_verification",
            "clinical_verification", "regulatory_status", "repository_gates",
        } <= blocked


def test_verified_claim_on_unverified_source_still_blocks():
    medicine, sources = _pending_identity_only()
    medicine["verification_status"] = "verified"
    claims = [{
        "id": "00000000-0000-0000-0000-000000000003",
        "source_id": "sun_pharma",
        "verification_status": "verified",
        "is_verified": True,
        "jurisdiction": "IN",
    }]
    result = evaluate_eligibility(
        medicine, sources, claims, {"sun_pharma": "permitted"},
        ["review.publish"],
    )
    assert result["eligible"] is False
    blocked = {g["id"] for g in result["gates"] if g["status"] == "blocked"}
    assert "source_verification" in blocked
    assert "repository_gates" in blocked
