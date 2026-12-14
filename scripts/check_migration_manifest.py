"""Migration manifest consistency check (Phase 3.1, stdlib only).

Verifies that supabase/migrations/ contains exactly the expected files
in the documented application order, prints a SHA-256 manifest,
and asserts the load-bearing fragments (search_path pinning, F3 RPC
lockdown) plus the absence of data-destroying statements (DROP TABLE,
DROP COLUMN, TRUNCATE, DELETE FROM) anywhere in the chain.

Exit code 0 means the manifest is consistent. This script reads files
only; it never connects to a database.
"""

import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = ROOT / "supabase" / "migrations"

EXPECTED = [
    "20261211170000_phase1_schema.sql",
    "20261211170100_seed_safety_rules.sql",
    "20261212120000_phase2_medicine_schema.sql",
    "20261212130000_phase22_jurisdiction.sql",
    "20261212140000_phase22_provenance.sql",
    "20261212150000_phase23_review_workflow.sql",
    "20261212160000_phase26_rxnorm_identity.sql",
    "20261212170000_phase271_identity_lookup.sql",
    "20261212180000_phase272_identity_normalization.sql",
    "20261212190000_phase29_identity_snapshot.sql",
    "20261212200000_phase30_function_search_path.sql",
    "20261212210000_phase30_rpc_execute_lockdown.sql",
    # Phase 4.7 admin auth: prepared locally, NOT applied to production.
    "20261212220000_phase47_admin_auth.sql",
    # Phase 4.8 review workflow storage: prepared locally, NOT applied.
    "20261212230000_phase48_review_workflow.sql",
    # Phase 4.9 evidence artifact metadata: prepared locally, NOT applied.
    "20261212240000_phase49_evidence_artifacts.sql",
    # Phase 4.9.1 provider swap to Supabase Storage: prepared locally.
    "20261212250000_phase491_supabase_storage_provider.sql",
    # Phase 4.10 Stage C artifact lifecycle removal: prepared locally.
    "20261212260000_phase410_artifact_lifecycle.sql",
    # Phase 4.12 source registry/provenance: prepared locally, NOT applied.
    "20261212270000_phase412_source_registry_provenance.sql",
    # Phase 4.13 artifact replacement lineage: prepared locally, NOT applied.
    "20261212280000_phase413_artifact_replacement.sql",
    # Phase 4.16 independent source licence review: prepared locally,
    # NOT applied to production (awaiting explicit operator approval).
    "20261212290000_phase416_independent_source_licence_review.sql",
    # Phase 4.21 provenance hardening: prepared locally, NOT applied to
    # production (awaiting the Phase 4.21 production gate).
    "20261212300000_phase421_provenance_hardening.sql",
    # Phase 4.23 DailyMed registration + historical assignment.
    "20261212310000_phase423_dailymed_registration.sql",
    # Phase 4.28 GLOBAL jurisdiction widening (char(2) -> text + known-set
    # checks on medicines/brands country and source/claim jurisdiction):
    # prepared locally, NOT applied to production by Phase 4.28 (operator
    # applies deliberately before deploying GLOBAL-writing code).
    "20261212320000_phase428_global_jurisdiction.sql",
]

DESTRUCTIVE_MARKERS = ("drop table", "drop column", "truncate", "delete from")


def main() -> int:
    failures: list[str] = []

    actual_files = sorted(p.name for p in MIGRATIONS_DIR.glob("*.sql"))
    if actual_files != EXPECTED:
        failures.append(
            "migration file set mismatch: "
            f"missing={sorted(set(EXPECTED) - set(actual_files))} "
            f"extra={sorted(set(actual_files) - set(EXPECTED))} "
            f"order_ok={actual_files == sorted(EXPECTED)}"
        )

    texts: dict[str, str] = {}
    for position, filename in enumerate(EXPECTED, start=1):
        path = MIGRATIONS_DIR / filename
        if not path.exists():
            continue
        raw = path.read_bytes()
        text = raw.decode("utf-8")
        texts[filename] = text.lower()
        digest = hashlib.sha256(raw).hexdigest()[:16]
        print(f"{position:2d}. {filename} sha256:{digest}...")
        for marker in DESTRUCTIVE_MARKERS:
            if marker in text.lower():
                failures.append(f"{filename}: destructive marker {marker!r} present")

    search_path = texts.get("20261212200000_phase30_function_search_path.sql", "")
    if search_path.count("set search_path = pg_catalog, public") != 4:
        failures.append("phase30 search_path migration does not pin exactly 4 functions")
    if "revoke create on schema public from anon, authenticated" not in search_path:
        failures.append("phase30 search_path migration missing CREATE revoke")

    lockdown = texts.get("20261212210000_phase30_rpc_execute_lockdown.sql", "")
    needle = (
        "revoke execute on function public.identity_candidates_for_terms"
        "(text[], text) from public, anon, authenticated;"
    )
    if needle not in lockdown:
        failures.append("F3 lockdown migration missing exact EXECUTE revoke")
    if "grant execute on function public.identity_candidates_for_terms(text[], text) to service_role;" not in lockdown:
        failures.append("F3 lockdown migration missing service_role grant")

    snapshot = texts.get("20261212190000_phase29_identity_snapshot.sql", "")
    if "revoke all on function public.identity_candidates_for_terms(text[], text) from public;" not in snapshot:
        failures.append("phase29 snapshot migration missing PUBLIC revoke")

    lifecycle = texts.get("20261212260000_phase410_artifact_lifecycle.sql", "")
    for needle in ("artifact_purpose", "lifecycle_status", "synthetic_test",
                   "artifacts.lifecycle.remove", "removal_requested",
                   "removal_executed", "removal_verified", "removal_failed"):
        if needle not in lifecycle:
            failures.append(f"phase410 lifecycle migration missing {needle!r}")

    registry = texts.get("20261212270000_phase412_source_registry_provenance.sql", "")
    for needle in ("public.sources", "source_licence_decisions",
                   "evidence_artifacts", "source_id", "source_assigned",
                   "review.queue.sync", "nhsrc_aam_shc_eml",
                   "nhsrc_aam_phc_uphc_eml", "who_eml_2025", "ema_medicines",
                   "gujarat_edl", "delhi_eml"):
        if needle not in registry:
            failures.append(f"phase412 registry migration missing {needle!r}")
    # The B7 tombstone hash must never appear in the backfill: B7 keeps
    # source_id NULL by design.
    if "2dfe898f53119c2321d02facfe062fde259ab0a0739fd2d960a932752c384fdf" in registry:
        failures.append("phase412 migration must not match the B7 tombstone hash")

    replacement = texts.get("20261212280000_phase413_artifact_replacement.sql", "")
    for needle in ("replaces_artifact_id", "artifacts.replace",
                   "'replaced'", "'replaced_by'", "evidence_artifacts_replaces_idx"):
        if needle not in replacement:
            failures.append(f"phase413 replacement migration missing {needle!r}")
    # Replacement must stay Super Admin only in the seed grants.
    if "where r.name = 'super admin'" not in replacement:
        failures.append("phase413 migration must grant artifacts.replace to Super Admin only")

    independent = texts.get("20261212290000_phase416_independent_source_licence_review.sql", "")
    for needle in ("sources.licence.review", "where r.name in ('data reviewer', 'super admin')",
                   "permitted_with_restrictions", "'deferred'", "restrictions"):
        if needle not in independent:
            failures.append(f"phase416 migration missing {needle!r}")
    # The Phase 4.16 permission-scope audit: the broader source-management
    # permission must NOT be granted by this migration (it stays
    # Super-Admin-only); only the dedicated licence-review permission is.
    if "p.name = 'sources.manage'" in independent:
        failures.append("phase416 migration must not grant sources.manage to any role")

    hardening = texts.get("20261212300000_phase421_provenance_hardening.sql", "")
    for needle in ("provenance_status", "source_row_hash", "original_text",
                   "identity_quality_issues", "identity_quality_issue_events",
                   "medicine_sources_provenance_immutable", "evidence_locator",
                   "evidence_classification", "replayed_backfill"):
        if needle not in hardening:
            failures.append(f"phase421 hardening migration missing {needle!r}")
    # Dosage must stay unrepresentable: no new claim type may appear.
    if "'dosage'" in hardening:
        failures.append("phase421 migration must not introduce a dosage claim type")

    registration = texts.get("20261212310000_phase423_dailymed_registration.sql", "")
    for needle in ("dailymed_spl", "permission_required", "source_assigned",
                   "claim_deferred", "parser_name", "document_sha256",
                   "migration_20261212310000_exact_sha256_backfill"):
        if needle not in registration:
            failures.append(f"phase423 registration migration missing {needle!r}")
    # The B7 tombstone hash must never be matched by the DailyMed
    # backfill: B7 keeps source_id NULL by design.
    if "2dfe898f53119c2321d02facfe062fde259ab0a0739fd2d960a932752c384fdf" in registration:
        failures.append("phase423 migration must not match the B7 tombstone hash")

    if failures:
        print("\nMANIFEST CHECK: FAIL")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print(f"\nMANIFEST CHECK: PASS ({len(EXPECTED)} migrations, order and hardening fragments intact)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
