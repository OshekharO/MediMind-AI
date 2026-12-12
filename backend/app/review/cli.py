"""Operator CLI for the Phase 2.3 review workflow.

Run server-side only (it uses the Supabase service-role client from
`app.db`); there are deliberately no HTTP endpoints for review actions,
so nothing can verify or publish records unauthenticated.

    set MEDIMIND_REVIEWER_NAME=Ada
    set MEDIMIND_REVIEWER_ROLE=reviewer
    python -m app.review.cli queue
    python -m app.review.cli show <medicine_id>
    python -m app.review.cli verify-source <source_id>
    python -m app.review.cli verify-claim <claim_id>
    python -m app.review.cli publish <medicine_id>   (admin role only)

Exit codes: 0 success, 2 usage/auth configuration, 1 decision refused.
Output is JSON on stdout.
"""

import argparse
import json
import os
import sys

from app.repositories.medicine_repository import MedicineRepository
from app.review.service import ReviewService, ReviewerIdentity


def load_actor(environ=None) -> ReviewerIdentity:
    env = os.environ if environ is None else environ
    name = (env.get("MEDIMIND_REVIEWER_NAME") or "").strip()
    role = (env.get("MEDIMIND_REVIEWER_ROLE") or "reviewer").strip().lower()
    if not name:
        raise ValueError("MEDIMIND_REVIEWER_NAME is required ")
    return ReviewerIdentity(name=name, role=role)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.review.cli", description="Medicine review operator CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    queue = sub.add_parser("queue", help="list pending_review medicines")
    queue.add_argument("--jurisdiction", default=None)
    queue.add_argument("--limit", type=int, default=50)

    show = sub.add_parser("show", help="print a medicine review dossier")
    show.add_argument("medicine_id")

    verify_source = sub.add_parser("verify-source")
    verify_source.add_argument("source_id")
    verify_source.add_argument("--notes", default=None)
    reject_source = sub.add_parser("reject-source")
    reject_source.add_argument("source_id")
    reject_source.add_argument("--reason", required=True)
    set_licence = sub.add_parser("set-licence")
    set_licence.add_argument("source_id")
    set_licence.add_argument("--status", required=True, choices=["unknown", "permitted", "restricted"])
    set_licence.add_argument("--notes", default=None)

    verify_claim = sub.add_parser("verify-claim")
    verify_claim.add_argument("claim_id")
    verify_claim.add_argument("--notes", default=None)
    reject_claim = sub.add_parser("reject-claim")
    reject_claim.add_argument("claim_id")
    reject_claim.add_argument("--reason", required=True)
    request_correction = sub.add_parser("request-correction")
    request_correction.add_argument("claim_id")
    request_correction.add_argument("--notes", required=True)
    correct_claim = sub.add_parser("correct-claim")
    correct_claim.add_argument("claim_id")
    correct_claim.add_argument("--text", required=True)
    correct_claim.add_argument("--reason", required=True)

    verify_medicine = sub.add_parser("verify-medicine")
    verify_medicine.add_argument("medicine_id")
    publish = sub.add_parser("publish", help="admin only")
    publish.add_argument("medicine_id")
    reject_medicine = sub.add_parser("reject-medicine")
    reject_medicine.add_argument("medicine_id")
    reject_medicine.add_argument("--reason", default=None)
    rollback_publication = sub.add_parser("rollback-publication", help="admin only")
    rollback_publication.add_argument("medicine_id")
    rollback_publication.add_argument("--reason", default=None)
    rollback_run = sub.add_parser("rollback-run", help="admin only")
    rollback_run.add_argument("run_id")

    pending_mappings = sub.add_parser("pending-mappings", help="list pending RxNorm identity mappings")
    pending_mappings.add_argument("--limit", type=int, default=50)
    accept_mapping = sub.add_parser("accept-mapping")
    accept_mapping.add_argument("mapping_id")
    reject_mapping = sub.add_parser("reject-mapping")
    reject_mapping.add_argument("mapping_id")
    reject_mapping.add_argument("--reason", required=True)
    enrich = sub.add_parser("enrich", help="propose RxNorm identity mappings for a medicine (reviewer)")
    enrich.add_argument("medicine_id")
    return parser


def _run(service: ReviewService, actor: ReviewerIdentity, args) -> object:
    command = args.command
    if command == "queue":
        return service.list_pending_queue(actor, jurisdiction=args.jurisdiction, limit=args.limit)
    if command == "show":
        return service.get_medicine_dossier(actor, args.medicine_id)
    if command == "verify-source":
        return service.verify_source(actor, args.source_id, args.notes)
    if command == "reject-source":
        return service.reject_source(actor, args.source_id, args.reason)
    if command == "set-licence":
        return service.set_source_licence(actor, args.source_id, args.status, args.notes)
    if command == "verify-claim":
        return service.verify_claim(actor, args.claim_id, args.notes)
    if command == "reject-claim":
        return service.reject_claim(actor, args.claim_id, args.reason)
    if command == "request-correction":
        return service.request_correction(actor, args.claim_id, args.notes)
    if command == "correct-claim":
        return service.correct_claim(actor, args.claim_id, args.text, args.reason)
    if command == "verify-medicine":
        return service.verify_medicine(actor, args.medicine_id)
    if command == "publish":
        return service.publish_medicine(actor, args.medicine_id)
    if command == "reject-medicine":
        return service.reject_medicine(actor, args.medicine_id, args.reason)
    if command == "rollback-publication":
        return service.rollback_publication(actor, args.medicine_id, args.reason)
    if command == "rollback-run":
        return service.rollback_run(actor, args.run_id)
    if command == "pending-mappings":
        return service.list_pending_identity_mappings(actor, limit=args.limit)
    if command == "accept-mapping":
        return service.accept_identity_mapping(actor, args.mapping_id)
    if command == "reject-mapping":
        return service.reject_identity_mapping(actor, args.mapping_id, args.reason)
    if command == "enrich":
        # Enrichment only stages pending_review terminology proposals;
        # it never verifies or publishes anything.
        from dataclasses import asdict

        from app.ingestion.identity_enrichment import IdentityEnrichmentService

        service._require_reviewer(actor)
        enrichment = IdentityEnrichmentService(service._repository)
        return asdict(enrichment.enrich_medicine(args.medicine_id, actor=actor.name))
    raise ValueError(f"unknown command {command}")


def main(argv=None, environ=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        actor = load_actor(environ)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    from app.db import get_supabase_client

    client = get_supabase_client()
    if client is None:
        print("error: database not configured (SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY)", file=sys.stderr)
        return 2

    service = ReviewService(MedicineRepository(client))
    try:
        result = _run(service, actor, args)
    except PermissionError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except (ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
