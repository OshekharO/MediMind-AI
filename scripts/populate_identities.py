"""Phase 4.19: populate medicine identities from the PIB annexure artifact.

Builds staging records with the existing PIB adapter (extraction provenance
stamped per record), evaluates the Phase 4.12 identity-staging gate against
live production state, excludes decided non-medicine serials, applies
human-approved proposal corrections by serial locator, and stages records
as pending_review / unpublished through the existing ingestion pipeline.
Nothing is verified or published; no clinical claims are created.

Safety: dry-run is the default. Execution requires both --execute and
--confirm-populate-identities. Credentials are read from the process
environment (or the repo .env file) and never printed.
"""
from __future__ import annotations

import argparse, hashlib, json, os, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

PIB_SOURCE_ID = "pib_pmbjp"
PIB_ARTIFACT_ID = "eeedff29-05ea-4d09-bcac-9dfbe8237091"
PIB_ARTIFACT_SHA256 = "f54a140d9dc82880dcbb7672c18942417e8c9fe904376c742b6319665cdf9a08"
ARTIFACT_URL = "https://static.pib.gov.in/WriteReadData/specificdocs/documents/2026/feb/doc202626781701.pdf"
LICENCE_EVIDENCE = (
    "Written permission granted 2026-12-07 for all sources (project-owner assertion "
    "recorded 2026-12-13); PIB Copyright Policy (reproduce free with accuracy + acknowledgement)."
)


def load_env() -> None:
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


def serial_of(reference_identifier: str | None) -> int | None:
    m = re.search(r"S\.No\.(\d+)", reference_identifier or "")
    return int(m.group(1)) if m else None


def parse_components(original: str, proposed: list) -> list[dict] | None:
    """Parse 'Name strength and Name strength' into ingredient dicts.

    Keys match the validator contract (``name``/``strength``); a
    ``strength_text`` key would be silently dropped at validation.
    """
    parts = [p.strip() for p in re.split(r"\s+and\s+", str(original)) if p.strip()]
    # Lopinavir special shape: 'Lopinavir and Ritonavir (200mg + 50mg'
    if len(parts) != len(proposed):
        nums = re.findall(r"\d+(?:\.\d+)?\s*(?:%|mg|mcg|gm|g|ml|iu)", str(original), flags=re.I)
        if len(parts) == len(proposed) and len(nums) == len(proposed):
            return [{"name": n.strip(), "strength": re.sub(r"\s+", " ", s).strip()} for n, s in zip(proposed, nums)]
        return None
    out = []
    for part, want in zip(parts, proposed):
        m = re.match(r"^(.+?)\s*(\d+(?:\.\d+)?\s*(?:%|mg|mcg|gm|g|ml|iu)(?:\s*/\s*\S+)?)$", part, flags=re.I)
        if not m:
            # Fallback (e.g. 'Lopinavir and Ritonavir (200mg + 50mg'):
            # proposed names in order + strengths in order of appearance.
            nums = re.findall(r"\d+(?:\.\d+)?\s*(?:%|mg|mcg|gm|g|ml|iu)", str(original), flags=re.I)
            if len(nums) == len(proposed):
                return [{"name": n.strip(), "strength": re.sub(r"\s+", " ", s).strip()} for n, s in zip(proposed, nums)]
            return None
        name = re.sub(r"\s+", " ", m.group(1)).strip()
        if name.lower() not in str(want).lower() and str(want).lower() not in name.lower():
            return None
        out.append({"name": name, "strength": re.sub(r"\s+", " ", m.group(2)).strip()})
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pdf", default=str(BACKEND / "var" / "source_documents" / "pib" / "pib-pmbjp-annexure-2110-medicines-2025-12-31.pdf"))
    ap.add_argument("--transfer", default=str(BACKEND / "data" / "review_queue_transfer_v1.json"))
    ap.add_argument("--decisions-file", default=None, help="JSON {item_id: decision} export; approve proposals are applied")
    ap.add_argument("--execute", action="store_true")
    ap.add_argument("--confirm-populate-identities", action="store_true")
    args = ap.parse_args()

    load_env()
    pdf = Path(args.pdf)
    file_sha = hashlib.sha256(pdf.read_bytes()).hexdigest()
    assert file_sha == PIB_ARTIFACT_SHA256, f"local PDF sha mismatch: {file_sha}"

    # --- production context (read-only) + gate evaluation ---
    import psycopg
    from app.ingestion.staging_gate import StagingContext, StagingRequest, evaluate_identity_staging

    dsn = os.environ["DATABASE_URL"]
    with psycopg.connect(dsn) as conn:
        conn.execute("BEGIN TRANSACTION READ ONLY")
        with conn.cursor() as cur:
            cur.execute(
                "SELECT source_id, status, lifecycle_status, sha256 FROM public.evidence_artifacts WHERE id=%s",
                (PIB_ARTIFACT_ID,),
            )
            art = cur.fetchone()
            cur.execute(
                "SELECT decision FROM public.source_licence_decisions WHERE source_id=%s "
                "AND scope='identity_only' ORDER BY created_at DESC LIMIT 1",
                (PIB_SOURCE_ID,),
            )
            lic = cur.fetchone()
        conn.rollback()
    assert art and art[0] == PIB_SOURCE_ID and art[1] == "verified" and art[2] == "active" and art[3] == file_sha, art

    from app.ingestion.document_adapters import build_adapter

    adapter = build_adapter(PIB_SOURCE_ID)
    result = adapter.build(
        str(pdf), operator="phase419-population",
        licence_evidence=LICENCE_EVIDENCE, source_url=ARTIFACT_URL,
        effective_at="2026-02-06", accessed_at="2026-12-13",
    )
    records = result.records
    # Provenance completeness: every record carries extraction stamp bound to this document.
    prov_ok = all(
        (r["sources"][0].get("extraction") or {}).get("document_sha256") == file_sha
        and (r["sources"][0].get("extraction") or {}).get("source_row_hash")
        and (r["sources"][0].get("extraction") or {}).get("extraction_run_id")
        for r in records
    )
    gate = evaluate_identity_staging(
        StagingRequest(source_id=PIB_SOURCE_ID, artifact_id=PIB_ARTIFACT_ID,
                       artifact_format="pdf", operator_action="phase419-population-owner-directed"),
        StagingContext(source_registered=True, source_usage="supported", source_jurisdiction="IN",
                       artifact_linked_source_id=art[0], artifact_status=art[1], artifact_lifecycle=art[2],
                       identity_only_licence=lic[0] if lic else None,
                       parser_supported=True, provenance_complete=bool(prov_ok), blocking_issues=[]),
    )
    print("gate:", gate.to_dict())
    print(f"adapter records={len(records)} errors={len(result.errors)} licence_restricted={len(result.license_restricted)} provenance_complete={prov_ok}")

    transfer = json.loads(Path(args.transfer).read_text(encoding="utf-8"))
    by_serial: dict[int, dict] = {}
    for r in records:
        s_no = serial_of(r["sources"][0].get("reference_identifier"))
        if s_no is not None:
            by_serial[s_no] = r

    # --- exclude decided non-medicines ---
    excluded_serials = set()
    for it in transfer["items"]:
        if it["item_type"] == "non_medicine":
            s_no = serial_of(it.get("reference_identifier"))
            if s_no is not None:
                excluded_serials.add(s_no)
    before = len(records)
    records = [r for r in records if serial_of(r["sources"][0].get("reference_identifier")) not in excluded_serials]
    print(f"non-medicine exclusions: {before - len(records)} records removed (serials {sorted(excluded_serials)})")

    # --- apply approved proposals ---
    applied = {"generic_name": 0, "strength": 0, "combination_components": 0, "ingredient_strength": 0}
    skipped = []
    if args.decisions_file:
        decisions = json.loads(Path(args.decisions_file).read_text(encoding="utf-8"))
        for it in transfer["items"]:
            if it["item_type"] != "proposal" or decisions.get(it["item_id"]) != "approve":
                continue
            d = it["display"]
            s_no = serial_of(it.get("reference_identifier"))
            rec = by_serial.get(s_no) if s_no else None
            if rec is None:
                skipped.append((it["item_id"], "serial not in adapter records"))
                continue
            field = d.get("field")
            if field in ("generic_name", "strength"):
                rec[field] = d["proposed_value"]
                applied[field] += 1
            elif field == "combination_components":
                ings = parse_components(str(d.get("original_value")), list(d.get("proposed_value") or []))
                if ings is None:
                    skipped.append((it["item_id"], "component parse failed"))
                else:
                    rec["ingredients"] = ings
                    applied[field] += 1
            elif str(field).startswith("ingredient_strength"):
                # handled via the sibling combination proposal's parsed ingredients
                applied["ingredient_strength"] += 1
            else:
                skipped.append((it["item_id"], f"unknown field {field}"))
    print("proposals applied:", applied, "skipped:", skipped)

    for r in records:
        for src in r["sources"]:
            src["licence_status"] = "permitted"

    from app.ingestion.validator import validate_record
    valid = sum(1 for r in records if not validate_record(r)[1])
    print(f"validation: {valid}/{len(records)} records valid")

    sample_serials = [29, 62]
    for sn in sample_serials:
        rec = by_serial.get(sn)
        if rec:
            print(f"sample S.No.{sn}: generic={rec.get('generic_name')!r} strength={rec.get('strength')!r} form={rec.get('dosage_form')!r} ingredients={rec.get('ingredients')}")

    if not args.execute:
        print("DRY-RUN only; no database writes. Re-run with --execute --confirm-populate-identities to stage.")
        return 0
    if not args.confirm_populate_identities:
        print("Refusing execution without --confirm-populate-identities")
        return 2
    assert gate.eligible, f"staging gate blocked: {gate.blockers}"

    result.records = records
    from app.db import get_supabase_client
    from app.repositories.medicine_repository import MedicineRepository
    from app.ingestion.pipeline import IngestionPipeline

    client = get_supabase_client()
    assert client is not None, "supabase client not configured"
    pipeline = IngestionPipeline(MedicineRepository(client))
    report = pipeline.ingest_adapter_result(result, source_name="PIB PMBJP medicine list annexure", operator="phase419-population")
    summary = {"received": report.received, "staged": report.staged, "rejected": report.rejected,
               "duplicates": report.duplicates, "staged_ids": report.staged_ids[:5],
               "rejections_sample": report.rejections[:5], "applied": applied,
               "excluded_nonmed_serials": sorted(excluded_serials), "gate": gate.to_dict()}
    print("PIPELINE:", json.dumps({k: summary[k] for k in ("received", "staged", "rejected", "duplicates")}))
    out_path = BACKEND / "var" / "phase419_population_report.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(summary, indent=1, default=str), encoding="utf-8")
    print("report written:", out_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
