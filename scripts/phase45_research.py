import collections
import hashlib
import json
import sys
import time
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, r"D:\MediMind-AI\backend")

from app.ingestion.document_adapters import (  # noqa: E402
    assemble_pib_table_pages,
    build_adapter,
    extract_pdf_pages,
    parse_listed_name,
)
from app.ingestion.enrichment import (  # noqa: E402
    classify_non_medicine,
    enrich_dataset,
    ingredient_key,
    parse_gujarat_pages,
    parse_nlem_pages,
    parse_nppa_pages,
    salt_key,
)
from app.ingestion.normalizer import normalize_key, normalize_name, strength_key  # noqa: E402

BASE = Path(r"D:\MediMind-AI\backend\var\source_documents")
OUT = BASE.parent / "enrichment"
OUT.mkdir(parents=True, exist_ok=True)
PIB_PDF = BASE / "pib" / "pib-pmbjp-annexure-2110-medicines-2025-12-31.pdf"
PIB_URL = "https://static.pib.gov.in/WriteReadData/specificdocs/documents/2026/feb/doc202626781701.pdf"
RETRIEVED = "2026-12-12"


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def meta_for(source_id, url, org, title, pub, rel_path, source_type="regulator", jurisdiction="IN"):
    return {
        "url": url,
        "organisation": org,
        "title": title,
        "publication_date": pub,
        "retrieved_at": RETRIEVED,
        "sha256": sha(BASE / rel_path),
        "jurisdiction": jurisdiction,
        "source_type": source_type,
    }


META = {
    "nlem2022": meta_for(
        "nlem2022",
        "https://cdsco.gov.in/opencms/resources/UploadCDSCOWeb/2018/UploadConsumer/nlem2022.pdf",
        "Central Drugs Standard Control Organisation (CDSCO), Government of India",
        "National List of Essential Medicines 2022",
        "2022-09-13",
        "nlem/cdsco-nlem-2022.pdf",
    ),
    "gujarat_edl": meta_for(
        "gujarat_edl",
        "https://gmscl.gujarat.gov.in/images/pdf/EDL_2025_2026.pdf",
        "Gujarat Medical Services Corporation Ltd, Government of Gujarat",
        "Essential Drugs List 2025-26",
        "2026-03-05",
        "gmscl-gujarat/gujarat-edl-2025-2026.pdf",
    ),
    "nppa_compendium": meta_for(
        "nppa_compendium",
        "https://nppa.gov.in/storage/uploads/pdf/Compendium-Prices-2022pdf-464b22085495ff4e3f8700c0e00cf45d.pdf",
        "National Pharmaceutical Pricing Authority, Government of India",
        "Compendium of Ceiling Prices 2022 (updated 10.08.2022)",
        "2022-08-10",
        "nppa/nppa-compendium-of-prices-2022.pdf",
    ),
    "who_eml_2025": meta_for(
        "who_eml_2025",
        "https://iris.who.int/server/api/core/bitstreams/17642505-ecd3-4940-a691-4f1dfa0d835a/content",
        "World Health Organization",
        "WHO Model List of Essential Medicines, 24th list (2025)",
        "2025",
        "who/who-eml-2025-24th-list.pdf",
        source_type="clinical_guideline",
        jurisdiction="GLOBAL",
    ),
}

# ---- load corpora ----
nlem_forms = parse_nlem_pages(extract_pdf_pages((BASE / "nlem" / "cdsco-nlem-2022.pdf").read_bytes()))
guj_forms = parse_gujarat_pages(extract_pdf_pages((BASE / "gmscl-gujarat" / "gujarat-edl-2025-2026.pdf").read_bytes()))
nppa_forms = parse_nppa_pages(extract_pdf_pages((BASE / "nppa" / "nppa-compendium-of-prices-2022.pdf").read_bytes()))
who_pages = extract_pdf_pages((BASE / "who" / "who-eml-2025-24th-list.pdf").read_bytes())
who_joined = " ".join(" ".join(p.split()) for p in who_pages).lower()
formulations = nlem_forms + guj_forms + nppa_forms
print("FORMULATIONS nlem=", len(nlem_forms), "gujarat=", len(guj_forms), "nppa=", len(nppa_forms), "total=", len(formulations))

adapter_result = build_adapter("pib_pmbjp").build(
    str(PIB_PDF), operator="Phase45 Research", source_url=PIB_URL, effective_at="2025-12-31",
)
records = adapter_result.records
print("PIB_RECORDS:", len(records))

enriched = enrich_dataset(records, formulations, META, who_joined=who_joined)
summary = enriched["summary"]
print("SUMMARY:", json.dumps(summary, indent=1))

# proposal samples per field
by_field = collections.defaultdict(list)
for result in enriched["results"]:
    for proposal in result["proposals"]:
        by_field[proposal["field"].split(":")[0]].append({
            "ref": result["reference_identifier"], "original": proposal["original_value"],
            "proposed": proposal["proposed_value"], "source": proposal.get("source_id"),
            "locator": proposal.get("locator"),
        })
for field, items in sorted(by_field.items()):
    print(f"FIELD {field}: {len(items)} e.g. {json.dumps(items[0], ensure_ascii=False)[:260]}")

# ingredients with no Indian proposal/corroboration (international probe pool)
uninformed = set()
for result, record in zip(enriched["results"], records):
    indian = any(e["evidence_class"] == "official_indian_confirmed" for e in result["evidence"])
    if indian:
        continue
    for part in result["ingredient_parts"]:
        uninformed.add(part["key"])
uninformed_sorted = sorted(uninformed)
print("INGREDIENTS_WITHOUT_INDIAN_CONFIRMATION:", len(uninformed_sorted))

# ---- duplicate groups (recompute from assembled parse-valid rows) ----
rows = assemble_pib_table_pages(extract_pdf_pages(PIB_PDF.read_bytes()))
groups = collections.defaultdict(list)
for row in rows:
    parsed = parse_listed_name(row["_table_generic"])
    if "error" in parsed:
        continue
    key = (normalize_name(parsed["generic_name"]), strength_key(parsed.get("strength")), normalize_key(parsed.get("dosage_form")))
    groups[key].append(row)
dup_groups = {k: v for k, v in groups.items() if len(v) > 1}
print("DUPLICATE_GROUPS:", len(dup_groups))
index_keys = collections.defaultdict(list)
for formulation in formulations:
    for key in formulation["ingredients"]:
        index_keys[key].append(formulation)
dup_analysis = []
for key, members in sorted(dup_groups.items()):
    name_key = key[0]
    cands = index_keys.get(name_key, [])
    strengths = sorted({s for c in cands for s in c["strengths"]})
    forms = sorted({c["form"] for c in cands if c.get("form")})
    dup_analysis.append({
        "identity_key": key,
        "serials": [m["serial"] for m in members],
        "drug_codes": [m["drug_code"] for m in members],
        "raw_names": sorted({m["_table_generic"] for m in members}),
        "official_strength_candidates": strengths[:8],
        "official_form_candidates": forms[:8],
        "classification": (
            "distinct_official_strengths_unassigned" if len(strengths) > 1
            else "exact_repeat_after_normalization" if len(members) > 1 and len({m["_table_generic"] for m in members}) <= 2
            else "unresolved_review"
        ),
    })
    print(" DUP:", json.dumps(dup_analysis[-1], ensure_ascii=False)[:320])

# ---- non-medicine candidates among staged records ----
non_med = []
for record in records:
    hit = classify_non_medicine(record["generic_name"])
    if hit:
        non_med.append({
            "generic_name": record["generic_name"],
            "strength": record.get("strength"),
            "dosage_form": record.get("dosage_form"),
            "reference": (record.get("sources") or [{}])[0].get("reference_identifier"),
            "label": hit[0], "reason": hit[1],
        })
print("NON_MEDICINE_CANDIDATES:", len(non_med))
for item in non_med:
    print("  NONMED:", json.dumps(item, ensure_ascii=False)[:240])

# ---- EMA (EU) dataset supplementary matching ----
ema_path = BASE / "ema" / "ema-medicines-output-report.xlsx"
ema_names = set()
ema_header = []
try:
    import openpyxl
    wb = openpyxl.load_workbook(ema_path, read_only=True, data_only=True)
    ws = wb.active
    rows_iter = ws.iter_rows(values_only=True)
    header = next(rows_iter)
    ema_header = [str(h) if h is not None else "" for h in header]
    name_cols = [i for i, h in enumerate(ema_header) if "name" in h.lower() and "medicine" in h.lower()]
    if not name_cols:
        name_cols = [i for i, h in enumerate(ema_header) if "name" in h.lower()]
    for row in rows_iter:
        for col in name_cols[:1]:
            if row[col]:
                ema_names.add(ingredient_key(str(row[col])))
    print("EMA header:", ema_header)
    print("EMA names indexed:", len(ema_names))
except Exception as exc:  # noqa: BLE001
    print("EMA_PARSE_ERROR:", type(exc).__name__, str(exc)[:200])

all_ingredient_keys = set()
for record in records:
    from app.ingestion.enrichment import split_combo_parts
    for part in split_combo_parts(record["generic_name"]):
        all_ingredient_keys.add(part["key"])
ema_hits = sorted(k for k in all_ingredient_keys if k in ema_names)
ema_only = sorted(k for k in ema_hits if k in uninformed)
print("EMA ingredient hits:", len(ema_hits), "of", len(all_ingredient_keys), "; without Indian confirmation:", len(ema_only))
print("EMA-only sample:", ema_only[:15])

# ---- bounded international probes: DailyMed (US) <=20, emc (GB) <=8 ----
step = max(1, len(uninformed_sorted) // 20) if uninformed_sorted else 1
us_sample = uninformed_sorted[::step][:20]
uk_sample = us_sample[:8]
print("US_PROBE_SAMPLE:", us_sample)
print("UK_PROBE_SAMPLE:", uk_sample)

UA = {"User-Agent": "MediMindAI-pilot/4.5"}


def fetch_bytes(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310 - fixed official hosts above
        return resp.read()


intl = {"us_dailymed": [], "uk_emc": [], "ema": {
    "url": "https://www.ema.europa.eu/en/documents/report/medicines-output-medicines-report_en.xlsx",
    "sha256": sha(ema_path), "names_indexed": len(ema_names),
    "ingredient_hits": len(ema_hits), "hits_without_indian_confirmation": len(ema_only),
    "sample_hits_without_indian": ema_only[:25],
}, "canada": {"url": "https://health-products.canada.ca/dpd-bdpp/index-eng.jsp",
              "status": "form_based_query_portal_not_bulk_queried"}}

for slug in us_sample:
    query = slug.replace(" ", "%20")
    url = f"https://dailymed.nlm.nih.gov/dailymed/services/v2/drugnames.json?drug_name={query}"
    entry = {"ingredient": slug, "url": url, "jurisdiction": "US"}
    try:
        payload = fetch_bytes(url)
        dest = BASE / "us-dailymed" / f"probe_{slug.replace(' ', '_')}.json"
        dest.write_bytes(payload)
        data = json.loads(payload.decode("utf-8", errors="replace"))
        names = sorted({(r.get("drug_name") or "") for r in (data.get("data") or []) if r.get("drug_name")})
        entry.update({"status": "fetched", "rows": len(data.get("data") or []),
                      "sha256": hashlib.sha256(payload).hexdigest(), "sample_names": names[:5]})
    except Exception as exc:  # noqa: BLE001
        entry.update({"status": "failed", "error": type(exc).__name__})
    intl["us_dailymed"].append(entry)
    print("US_PROBE:", json.dumps(entry, ensure_ascii=False)[:260])
    time.sleep(0.5)

for slug in uk_sample:
    query = slug.replace(" ", "+")
    url = f"https://www.medicines.org.uk/emc/search?q={query}"
    entry = {"ingredient": slug, "url": url, "jurisdiction": "GB"}
    try:
        payload = fetch_bytes(url)
        dest = BASE / "uk-emc" / f"probe_{slug.replace(' ', '_')}.html"
        dest.write_bytes(payload)
        import re as _re
        ids = sorted(set(_re.findall(r"/emc/product/(\d+)", payload.decode("utf-8", errors="replace"))))
        entry.update({"status": "fetched", "product_ids": len(ids),
                      "sha256": hashlib.sha256(payload).hexdigest(), "sample_product_ids": ids[:5]})
    except Exception as exc:  # noqa: BLE001
        entry.update({"status": "failed", "error": type(exc).__name__})
    intl["uk_emc"].append(entry)
    print("UK_PROBE:", json.dumps(entry, ensure_ascii=False)[:260])
    time.sleep(0.5)

queue = {
    "summary": summary,
    "formulation_counts": {"nlem2022": len(nlem_forms), "gujarat_edl": len(guj_forms), "nppa_compendium": len(nppa_forms)},
    "duplicate_groups": dup_analysis,
    "non_medicine_candidates": non_med,
    "results": enriched["results"],
}
(OUT / "review_queue.json").write_text(json.dumps(queue, indent=1, ensure_ascii=False), encoding="utf-8")
(OUT / "international_evidence.json").write_text(json.dumps(intl, indent=1, ensure_ascii=False), encoding="utf-8")
print("WROTE:", OUT / "review_queue.json")
print("WROTE:", OUT / "international_evidence.json")
