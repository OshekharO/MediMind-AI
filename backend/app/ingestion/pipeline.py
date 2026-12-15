"""Controlled ingestion pipeline.

Source data → parse → normalize → validate → duplicate detection →
stage for review. The pipeline never verifies or publishes anything and
never overwrites an existing record: identity collisions are reported
as duplicates and skipped. A per-record failure is reported in the
run report, never silently swallowed.

`ingest_documents` is the Phase 2.2 entry point for adapter output: it
carries the adapter's download errors, licence refusals, and missing
fields into the same report, and compares incoming duplicate claims
against stored claims so a reviewer sees source conflicts explicitly.
Re-running the same ingestion is idempotent: every record resolves to
the already-staged identity as a duplicate.
"""

import logging

from app.ingestion.adapters.base import AdapterResult
from app.ingestion.normalizer import normalize_claim_text
from app.ingestion.validator import validate_record
from app.models import IngestionReport
from app.repositories.medicine_repository import MedicineRepository

logger = logging.getLogger(__name__)


class IngestionPipeline:
    def __init__(self, repository: MedicineRepository):
        self._repository = repository

    def ingest_records(
        self,
        raw_records: list[dict],
        *,
        source_name: str,
        source_type: str | None = None,
        source_url: str | None = None,
        data_version: str | None = None,
        operator: str | None = None,
    ) -> IngestionReport:
        report = IngestionReport(received=len(raw_records))
        return self._run(
            list(enumerate(raw_records)),
            source_name=source_name,
            source_type=source_type,
            source_url=source_url,
            data_version=data_version,
            operator=operator,
            report=report,
        )

    def ingest_documents(
        self,
        records: list[dict],
        *,
        source_name: str,
        adapter_result: AdapterResult | None = None,
        source_type: str | None = None,
        source_url: str | None = None,
        data_version: str | None = None,
        operator: str | None = None,
    ) -> IngestionReport:
        """Ingest adapter-produced records, preserving adapter diagnostics."""
        report = IngestionReport(received=len(records))
        if adapter_result is not None:
            report.received += len(adapter_result.errors)
            report.adapter_errors = list(adapter_result.errors)
            report.license_restricted = list(adapter_result.license_restricted)
            report.missing_fields = list(adapter_result.missing_fields)
        return self._run(
            list(enumerate(records)),
            source_name=source_name,
            source_type=source_type,
            source_url=source_url,
            data_version=data_version,
            operator=operator,
            report=report,
        )

    def ingest_adapter_result(
        self,
        result: AdapterResult,
        *,
        source_name: str,
        operator: str | None = None,
    ) -> IngestionReport:
        return self.ingest_documents(
            result.records,
            source_name=source_name,
            adapter_result=result,
            operator=operator,
        )

    def _run(self, indexed_records, *, source_name, source_type, source_url, data_version, operator, report):
        run_id = self._repository.start_run(
            source_name=source_name,
            source_type=source_type,
            source_url=source_url,
            data_version=data_version,
            operator=operator,
        )
        if run_id is None:
            raise RuntimeError("database not configured; cannot start ingestion run")
        try:
            for index, raw in indexed_records:
                self._ingest_one(index, raw, report, run_id, operator)
            self._repository.finish_run(
                run_id,
                status="completed",
                received=report.received,
                staged=report.staged,
                rejected=report.rejected,
                duplicates=report.duplicates,
            )
        except Exception as exc:
            self._repository.finish_run(
                run_id,
                status="failed",
                received=report.received,
                staged=report.staged,
                rejected=report.rejected,
                duplicates=report.duplicates,
                error_detail=type(exc).__name__,
            )
            raise
        return report

    def _stamp_licence_status(self, staged):
        """Propagate recorded source licence decisions into staged rows.

        Adapters stamp ``licence_status='unknown'`` (they are DB-free);
        the pipeline owns DB access, so it stamps from the latest
        ``store`` decision per source (Phase 4.46 Part D). Unknown
        statuses are preserved when no decision exists - permission is
        never inferred.
        """
        from dataclasses import replace

        fetch = getattr(self._repository, "latest_licence_decision", None)
        if fetch is None:
            return staged
        new_sources = []
        changed = False
        for src in staged.sources:
            if not src.source_id or src.licence_status != "unknown":
                new_sources.append(src)
                continue
            try:
                found = fetch(src.source_id, "store")
            except Exception:
                found = None
            if not found:
                new_sources.append(src)
                continue
            decision = found[0]
            if decision in ("permitted", "permitted_with_restrictions"):
                new_sources.append(replace(src, licence_status="permitted"))
                changed = True
            elif decision == "not_permitted":
                new_sources.append(replace(src, licence_status="restricted"))
                changed = True
            else:  # deferred - preserve unknown
                new_sources.append(src)
        if not changed:
            return staged
        return replace(staged, sources=tuple(new_sources))

    def _ingest_one(self, index, raw, report, run_id, operator) -> None:
        staged, errors = validate_record(raw)
        if errors:
            report.rejected += 1
            report.rejections.append({"index": index, "errors": errors})
            return
        assert staged is not None
        staged = self._stamp_licence_status(staged)
        existing = self._repository.find_duplicate(staged.medicine)
        if existing is not None:
            # Phase 4.23 §4: a duplicate *medicine* no longer discards the
            # incoming document's evidence. Conflicts are reported first
            # (against the pre-attach stored claims), then distinct
            # sources/claims from the new document are attached as new
            # pending-review candidates; identical re-ingestion attaches
            # nothing (evidence-level idempotency).
            self._report_conflicts(index, staged, existing, report)
            try:
                attached = self._repository.attach_evidence(
                    str(existing["id"]), staged, ingestion_run_id=run_id, actor=operator
                )
            except Exception as exc:
                report.rejected += 1
                report.rejections.append(
                    {"index": index, "errors": [f"evidence attach failed ({type(exc).__name__})"]}
                )
                logger.warning("Ingestion evidence attach failed: %s", type(exc).__name__)
                return
            report.duplicates += 1
            report.sources_attached += int(attached.get("sources_added", 0))
            report.claims_attached += int(attached.get("claims_added", 0))
            report.duplicate_of.append(
                {
                    "index": index,
                    "generic_name": staged.medicine.generic_name,
                    "existing_medicine_id": existing.get("id"),
                    "sources_attached": int(attached.get("sources_added", 0)),
                    "claims_attached": int(attached.get("claims_added", 0)),
                }
            )
            return
        try:
            medicine_id = self._repository.stage_record(
                staged, ingestion_run_id=run_id, actor=operator
            )
        except Exception as exc:
            report.rejected += 1
            report.rejections.append(
                {"index": index, "errors": [f"staging failed ({type(exc).__name__})"]}
            )
            logger.warning("Ingestion staging failed: %s", type(exc).__name__)
            return
        report.staged += 1
        report.staged_ids.append(medicine_id)

    def _report_conflicts(self, index, staged, existing, report) -> None:
        """Compare an incoming duplicate's claims with the stored claims.

        Runs before evidence attach (Phase 4.23): any incoming claim whose
        text is not already stored under the same claim type is reported
        as a conflict for human review, then attached as a distinct
        pending candidate. Identical re-ingestion reports none.
        """
        existing_id = existing.get("id")
        if not existing_id:
            return
        stored_claims = self._repository.claims_for_medicine(str(existing_id))
        stored_by_type: dict[str, list[dict]] = {}
        for stored in stored_claims:
            if stored.get("claim_type") and stored.get("claim_text"):
                stored_by_type.setdefault(str(stored["claim_type"]), []).append(stored)
        for claim in staged.claims:
            same_type = stored_by_type.get(claim.claim_type, [])
            matched = [
                stored
                for stored in same_type
                if normalize_claim_text(str(stored["claim_text"])) == normalize_claim_text(claim.claim_text)
            ]
            source = staged.sources[claim.source_index] if claim.source_index < len(staged.sources) else None
            if matched:
                # Same text, but sourced from a different jurisdiction than
                # every stored copy: still a conflict a reviewer must see.
                stored_jurisdictions = sorted({str(s.get("jurisdiction")) for s in matched if s.get("jurisdiction")})
                if claim.jurisdiction and stored_jurisdictions and claim.jurisdiction not in stored_jurisdictions:
                    report.conflicts.append(
                        {
                            "index": index,
                            "existing_medicine_id": existing_id,
                            "claim_type": claim.claim_type,
                            "kind": "jurisdiction_mismatch",
                            "incoming_text": claim.claim_text,
                            "incoming_jurisdiction": claim.jurisdiction,
                            "incoming_source_title": source.title if source else None,
                            "incoming_source_url": source.url if source else None,
                            "existing_texts": [str(s["claim_text"]) for s in matched],
                            "existing_jurisdictions": stored_jurisdictions,
                        }
                    )
                continue
            report.conflicts.append(
                {
                    "index": index,
                    "existing_medicine_id": existing_id,
                    "claim_type": claim.claim_type,
                    # Phase 4.24: distinguish a claim type the medicine did
                    # not have before (new evidence, nothing to disagree
                    # with) from different text for an existing claim type
                    # (genuinely conflicting evidence). Both are surfaced
                    # for human review; neither is auto-resolved.
                    "kind": "new_claim_type" if not same_type else "conflicting_text",
                    "incoming_text": claim.claim_text,
                    "incoming_source_title": source.title if source else None,
                    "incoming_source_url": source.url if source else None,
                    "existing_texts": [str(s["claim_text"]) for s in same_type],
                }
            )
