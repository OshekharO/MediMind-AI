"""Phase 4.8 hosted review service (dashboard backend).

Single source of truth remains the Phase 4.6 engine in
`app.ingestion.review_queue` (build/validate/apply/QA). This service adds
the hosted persistence layer the dashboard needs:

- Items: immutable snapshot synced once from the Phase 4.6
  `review_items.json` into `admin_review_items` (insert-if-missing only;
  decisions never rewrite item payloads).
- Decisions: append-only rows in `admin_review_decisions`, each bound to
  the authenticated actor (from the Phase 4.7 session — never request
  bodies), with a per-item monotonic version for optimistic concurrency
  and a unique idempotency key for safe retries. The latest version is
  the current decision; history is preserved.
- Validation is delegated to `review_queue.validate_decision` so the CLI
  (`scripts/phase46_review.py`) and this API enforce identical rules,
  including vocabulary per item type and mandatory reasons.

Apply-preview and QA are strictly read-only: they run the Phase 4.6
in-memory engine over adapter records and never write medicine rows.
Evidence endpoints never fetch URLs (no SSRF surface); they report only
server-stored metadata and hash verification against preserved local
documents, honestly distinguishing verified / mismatch / unavailable.
"""

import hashlib
import json
import os
import uuid
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Json

from app.admin.identity_matching import (
    ALGORITHM_VERSION as IDENTITY_ALGORITHM_VERSION,
)
from app.admin.identity_matching import (
    classify_medicine,
    complete_fields_from_source,
    normalize_key,
)
from app.admin.service import Actor, pooled_connection
from app.ingestion.review_queue import (
    allowed_decisions_for,
    apply_approved,
    automated_evidence_qa,
    validate_decision,
)

BACKEND_DIR = Path(__file__).resolve().parents[2]
DEFAULT_ITEMS_PATH = BACKEND_DIR / "var" / "review" / "review_items.json"
DEFAULT_QUEUE_PATH = BACKEND_DIR / "var" / "enrichment" / "review_queue.json"
PIB_PDF = BACKEND_DIR / "var" / "source_documents" / "pib" / "pib-pmbjp-annexure-2110-medicines-2025-12-31.pdf"
PIB_URL = "https://static.pib.gov.in/WriteReadData/specificdocs/documents/2026/feb/doc202626781701.pdf"

# Phase 4.15: tracked, versioned transfer package for the historical
# Phase 4.6 queue. The legacy `backend/var/review/review_items.json` is
# gitignored (absent from deploy checkouts), so the hosted backend syncs
# from this tracked file instead. The legacy path remains a fallback for
# local development; `MEDIMIND_REVIEW_ITEMS_PATH` always wins when set.
TRANSFER_ITEMS_PATH = BACKEND_DIR / "data" / "review_queue_transfer_v1.json"
TRANSFER_SCHEMA = "medimind.review_queue_transfer"
TRANSFER_SCHEMA_VERSION = 1


def _default_items_path() -> Path:
    env_path = os.environ.get("MEDIMIND_REVIEW_ITEMS_PATH")
    if env_path:
        return Path(env_path)
    if TRANSFER_ITEMS_PATH.exists():
        return TRANSFER_ITEMS_PATH
    return DEFAULT_ITEMS_PATH

SHA_FILES = {
    "nlem2022": BACKEND_DIR / "var" / "source_documents" / "nlem" / "cdsco-nlem-2022.pdf",
    "gujarat_edl": BACKEND_DIR / "var" / "source_documents" / "gmscl-gujarat" / "gujarat-edl-2025-2026.pdf",
    "nppa_compendium": BACKEND_DIR / "var" / "source_documents" / "nppa" / "nppa-compendium-of-prices-2022.pdf",
}


class ReviewNotFound(Exception):
    pass


class IdentityVerificationConflict(Exception):
    pass


class VersionConflict(Exception):
    def __init__(self, current_version: int) -> None:
        super().__init__("decision version conflict")
        self.current_version = current_version


class IdempotencyConflict(Exception):
    pass


class ReviewValidationFailed(Exception):
    pass


class ReviewSyncValidationFailed(Exception):
    """Sync payload file is missing/malformed; sync refuses (fail closed)."""


class ReviewSyncConflict(Exception):
    """Sync would collide with existing divergent rows; sync refuses."""


def _iso(value):
    return value.isoformat() if value is not None else None


class ReviewService:
    def __init__(self, database_url: str, *, items_path: Path | None = None,
                 queue_path: Path | None = None) -> None:
        self._url = database_url
        self._items_path = Path(items_path) if items_path else _default_items_path()
        self._queue_path = Path(queue_path) if queue_path else Path(
            os.environ.get("MEDIMIND_REVIEW_QUEUE_PATH") or DEFAULT_QUEUE_PATH)

    def _connect(self):
        return pooled_connection(self._url)

    # -- item sync -------------------------------------------------------------

    def sync_items(self, items: list[dict]) -> int:
        """Insert missing items only; returns number newly inserted."""
        inserted = 0
        with self._connect() as conn:
            with conn.cursor() as cur:
                for item in items:
                    cur.execute(
                        "insert into public.admin_review_items"
                        " (item_id, item_type, priority, tier_label, reference_identifier, payload)"
                        " values (%s,%s,%s,%s,%s,%s)"
                        " on conflict (item_id) do nothing returning item_id",
                        (item["item_id"], item["item_type"], int(item.get("priority", 4)),
                         item.get("tier_label"), item.get("reference_identifier"),
                         json.dumps(item, ensure_ascii=False)),
                    )
                    if cur.fetchone() is not None:
                        inserted += 1
                conn.commit()
        return inserted

    def sync_items_from_file(self) -> int:
        if not self._items_path.exists():
            return 0
        return self.sync_items(self._load_items_file())

    # Phase 4.12 R5: sync is an explicit, permissioned operator action.
    # Read paths (summary/list/detail/evidence/apply-preview) NEVER call
    # any sync method: GETs perform zero writes. The pre-4.12
    # `ensure_synced()` write-on-read hook is removed entirely.

    def _load_items_file(self) -> list[dict]:
        if not self._items_path.exists():
            raise ReviewSyncValidationFailed(
                "review items file not present on this server")
        try:
            data = json.loads(self._items_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ReviewSyncValidationFailed(
                f"review items file is unreadable ({type(exc).__name__})") from exc
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise ReviewSyncValidationFailed("review items file has no items list")
        # Phase 4.15 transfer package: when the wrapper declares a schema
        # version it must match exactly, and a declared expected total must
        # equal the actual item count. Both fail closed (zero writes).
        # Legacy unwrapped files (no schema_version key) remain accepted.
        if isinstance(data, dict) and "schema_version" in data:
            version = data.get("schema_version")
            if data.get("schema") != TRANSFER_SCHEMA or version != TRANSFER_SCHEMA_VERSION \
                    or isinstance(version, bool):
                raise ReviewSyncValidationFailed(
                    "review items file has an unsupported transfer schema/version")
        if isinstance(data, dict) and "expected_counts" in data:
            expected = data.get("expected_counts")
            declared_total = expected.get("total") if isinstance(expected, dict) else None
            if declared_total != len(items):
                raise ReviewSyncValidationFailed(
                    f"expected_counts.total={declared_total!r} does not match "
                    f"items list length {len(items)}")
        seen: set[str] = set()
        for index, item in enumerate(items):
            if not isinstance(item, dict):
                raise ReviewSyncValidationFailed(f"items[{index}] is not an object")
            item_id = item.get("item_id")
            if not isinstance(item_id, str) or not item_id.strip():
                raise ReviewSyncValidationFailed(f"items[{index}] has no item_id")
            if not isinstance(item.get("item_type"), str) or not item.get("item_type"):
                raise ReviewSyncValidationFailed(f"items[{index}] has no item_type")
            if item_id in seen:
                raise ReviewSyncValidationFailed(
                    f"duplicate item_id in sync file: {item_id}")
            seen.add(item_id)
        return items

    @staticmethod
    def _canonical(payload: dict) -> str:
        return json.dumps(payload, ensure_ascii=False, sort_keys=True)

    def preview_sync(self) -> dict:
        """Dry-run reconciliation. Read-only: writes nothing."""
        db_payloads: dict[str, str] = {}
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("select item_id, payload from public.admin_review_items")
                for r in cur.fetchall():
                    db_payloads[r["item_id"]] = self._canonical(r["payload"])
        if not self._items_path.exists():
            return {"file_available": False, "file_total": 0,
                    "db_total": len(db_payloads), "new_items": 0,
                    "existing_unchanged": 0, "conflicts": [],
                    "note": "Sync file not present on this server; nothing to sync."}
        try:
            items = self._load_items_file()
        except ReviewSyncValidationFailed as exc:
            return {"file_available": True, "file_total": 0,
                    "db_total": len(db_payloads), "new_items": 0,
                    "existing_unchanged": 0, "conflicts": [],
                    "file_error": str(exc)}
        new_items = 0
        existing = 0
        conflicts: list[str] = []
        for item in items:
            item_id = item["item_id"]
            if item_id not in db_payloads:
                new_items += 1
            elif db_payloads[item_id] == self._canonical(item):
                existing += 1
            else:
                conflicts.append(item_id)
        return {"file_available": True, "file_total": len(items),
                "db_total": len(db_payloads), "new_items": new_items,
                "existing_unchanged": existing, "conflicts": conflicts}

    def sync_items_explicit(self, *, expected_count: int | None = None) -> dict:
        """Explicit sync: validate everything first, then insert-if-missing
        in one transaction. Existing items and ALL decisions are never
        overwritten. Fails closed (zero writes) on malformed payloads,
        duplicate ids, divergent existing payloads, or count mismatch."""
        items = self._load_items_file()
        if expected_count is not None and int(expected_count) != len(items):
            raise ReviewSyncConflict(
                f"expected_count={expected_count} but sync file has {len(items)} items")
        preview = self.preview_sync()
        if preview.get("conflicts"):
            raise ReviewSyncConflict(
                "sync file payloads diverge from stored items for: "
                + ", ".join(preview["conflicts"][:10]))
        inserted = self.sync_items(items)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("select count(*) as n from public.admin_review_items")
                db_total = int(cur.fetchone()["n"])
        return {"inserted": inserted, "file_total": len(items),
                "db_total": db_total,
                "existing_unchanged": preview["existing_unchanged"]}

    # -- queries ---------------------------------------------------------------

    _LATEST_JOIN = (
        "left join lateral ("
        " select d.decision, d.version, d.actor_id, d.created_at, d.reason"
        " from public.admin_review_decisions d"
        " where d.item_id = i.item_id order by d.version desc limit 1"
        ") latest on true"
    )

    def summary(self) -> dict:
        from app.ingestion.source_registry import list_sources

        # Phase 4.12 R5: reads never write. Sync status is reported
        # read-only so operators can decide whether an explicit,
        # permissioned sync is needed.
        queue_sync = self.preview_sync()
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("select count(*) as n from public.admin_review_items")
                total = int(cur.fetchone()["n"])
                cur.execute(
                    "select i.item_type, count(*) as n,"
                    " count(latest.decision) as decided,"
                    " count(*) filter (where latest.decision is null) as pending"
                    f" from public.admin_review_items i {self._LATEST_JOIN}"
                    " group by i.item_type order by i.item_type"
                )
                by_type = {
                    r["item_type"]: {"total": int(r["n"]), "decided": int(r["decided"]),
                                     "pending": int(r["pending"])}
                    for r in cur.fetchall()
                }
                cur.execute(
                    "select latest.decision as decision, count(*) as n"
                    f" from public.admin_review_items i {self._LATEST_JOIN}"
                    " where latest.decision is not null group by latest.decision"
                    " order by latest.decision"
                )
                by_decision = {r["decision"]: int(r["n"]) for r in cur.fetchall()}
                # Phase 4.15 readiness: latest-decision counts per category
                # (approved/rejected/deferred/... per item type), so every
                # queue category can show total/pending/decided breakdown.
                cur.execute(
                    "select i.item_type, latest.decision as decision, count(*) as n"
                    f" from public.admin_review_items i {self._LATEST_JOIN}"
                    " where latest.decision is not null"
                    " group by i.item_type, latest.decision"
                    " order by i.item_type, latest.decision"
                )
                by_type_decisions: dict[str, dict[str, int]] = {}
                for r in cur.fetchall():
                    by_type_decisions.setdefault(r["item_type"], {})[r["decision"]] = int(r["n"])
                cur.execute(
                    "select tier_label, count(*) as n from public.admin_review_items"
                    " where item_type='conflict' group by tier_label order by tier_label"
                )
                conflicts_by_tier = {(r["tier_label"] or "other_conflict"): int(r["n"])
                                     for r in cur.fetchall()}
                cur.execute(
                    "select coalesce(sum(case"
                    " when payload->'display'->>'entry_count' is not null"
                    " then (payload->'display'->>'entry_count')::int else 0 end),0) as n"
                    " from public.admin_review_items where item_type='unresolved_group'"
                )
                unresolved_entries = int(cur.fetchone()["n"])
                cur.execute(
                    "select d.item_id, d.decision, d.created_at, u.email as actor_email,"
                    " i.item_type from public.admin_review_decisions d"
                    " join public.admin_users u on u.id = d.actor_id"
                    " join public.admin_review_items i on i.item_id = d.item_id"
                    " order by d.created_at desc limit 10"
                )
                recent = [
                    {"item_id": r["item_id"], "item_type": r["item_type"],
                     "decision": r["decision"], "actor_email": r["actor_email"],
                     "decided_at": _iso(r["created_at"])}
                    for r in cur.fetchall()
                ]
        registry = list_sources()
        usage_counts: dict[str, int] = {}
        for definition in registry:
            usage_counts[definition.usage] = usage_counts.get(definition.usage, 0) + 1
        return {
            "total_items": total,
            "by_type": by_type,
            "pending_total": sum(v["pending"] for v in by_type.values()),
            "decisions_by_value": by_decision,
            "by_type_decisions": by_type_decisions,
            "conflicts_by_tier": conflicts_by_tier,
            "unresolved_entry_count": unresolved_entries,
            "source_blockers": {
                "total_sources": len(registry),
                "by_usage": usage_counts,
                "permission_required": usage_counts.get("permission_required", 0),
                "manual_only": usage_counts.get("manual_only", 0),
                "excluded": usage_counts.get("excluded", 0),
            },
            "recent_activity": recent,
            "queue_sync": queue_sync,
        }

    def list_items(self, *, item_type=None, status=None, decision=None, search=None,
                   priority=None, limit=50, offset=0, sort="priority") -> dict:
        # Phase 4.16: reviewer-controlled ordering from a fixed whitelist
        # (values are never interpolated from request input directly).
        orders = {
            "priority": "i.priority, i.item_id",
            "item_id": "i.item_id",
            "recent": "latest.created_at desc nulls last, i.priority, i.item_id",
        }
        order_by = orders.get(sort or "priority", orders["priority"])
        clauses: list[str] = []
        params: list = []
        if item_type:
            clauses.append("i.item_type = %s"); params.append(item_type)
        if priority is not None:
            clauses.append("i.priority = %s"); params.append(priority)
        if status == "pending":
            clauses.append("latest.decision is null")
        elif status == "decided":
            clauses.append("latest.decision is not null")
        if decision:
            clauses.append("latest.decision = %s"); params.append(decision)
        if search:
            clauses.append("i.payload::text ilike %s"); params.append(f"%{search}%")
        where = (" where " + " and ".join(clauses)) if clauses else ""
        limit = max(1, min(int(limit), 200)); offset = max(0, int(offset))
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"select count(*) as n from public.admin_review_items i {self._LATEST_JOIN}{where}",
                    params,
                )
                total = int(cur.fetchone()["n"])
                cur.execute(
                    "select i.item_id, i.item_type, i.priority, i.tier_label,"
                    f" i.reference_identifier, i.payload, latest.decision, latest.version,"
                    f" latest.created_at as decided_at, latest.actor_id"
                    f" from public.admin_review_items i {self._LATEST_JOIN}{where}"
                    f" order by {order_by} limit %s offset %s",
                    [*params, limit, offset],
                )
                rows = cur.fetchall()
        items = []
        for r in rows:
            items.append({
                "item_id": r["item_id"], "item_type": r["item_type"], "priority": r["priority"],
                "tier_label": r["tier_label"], "reference_identifier": r["reference_identifier"],
                "display": r["payload"].get("display", {}),
                "allowed_decisions": list(allowed_decisions_for(r["item_type"])),
                "current_version": int(r["version"] or 0),
                "latest_decision": None if r["decision"] is None else {
                    "decision": r["decision"], "version": int(r["version"]),
                    "decided_at": _iso(r["decided_at"]),
                },
            })
        return {"total": total, "limit": limit, "offset": offset, "items": items}

    def get_item(self, item_id: str) -> dict:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select payload from public.admin_review_items where item_id = %s", (item_id,),
                )
                row = cur.fetchone()
                if row is None:
                    raise ReviewNotFound(item_id)
                payload = row["payload"]
                cur.execute(
                    "select d.id, d.decision, d.reason, d.version, d.created_at, u.email as actor_email"
                    " from public.admin_review_decisions d"
                    " join public.admin_users u on u.id = d.actor_id"
                    " where d.item_id = %s order by d.version asc",
                    (item_id,),
                )
                history = [
                    {"id": str(h["id"]), "decision": h["decision"], "reason": h["reason"],
                     "version": int(h["version"]), "actor_email": h["actor_email"],
                     "decided_at": _iso(h["created_at"])}
                    for h in cur.fetchall()
                ]
        return {
            "item": payload,
            "allowed_decisions": list(allowed_decisions_for(payload["item_type"])),
            "current_version": history[-1]["version"] if history else 0,
            "decisions": history,
        }

    def history(self, *, limit=50, offset=0, actor_id=None) -> dict:
        limit = max(1, min(int(limit), 200)); offset = max(0, int(offset))
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select count(*) as n from public.admin_review_decisions"
                    " where (%s::uuid is null or actor_id = %s::uuid)",
                    (actor_id, actor_id),
                )
                total = int(cur.fetchone()["n"])
                cur.execute(
                    "select d.id, d.item_id, i.item_type, d.decision, d.reason, d.version,"
                    " d.created_at, u.email as actor_email"
                    " from public.admin_review_decisions d"
                    " join public.admin_users u on u.id = d.actor_id"
                    " join public.admin_review_items i on i.item_id = d.item_id"
                    " where (%s::uuid is null or d.actor_id = %s::uuid)"
                    " order by d.created_at desc limit %s offset %s",
                    (actor_id, actor_id, limit, offset),
                )
                rows = [
                    {"id": str(r["id"]), "item_id": r["item_id"], "item_type": r["item_type"],
                     "decision": r["decision"], "reason": r["reason"], "version": int(r["version"]),
                     "actor_email": r["actor_email"], "decided_at": _iso(r["created_at"])}
                    for r in cur.fetchall()
                ]
        return {"total": total, "limit": limit, "offset": offset, "decisions": rows}

    # -- decisions ---------------------------------------------------------------

    def decide(self, actor: Actor, item_id: str, decision: str, reason: str,
               expected_version: int, idempotency_key: str | None,
               correlation_id: str | None = None) -> dict:
        reviewer = actor.email
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select item_type, payload from public.admin_review_items"
                    " where item_id = %s for update",
                    (item_id,),
                )
                row = cur.fetchone()
                if row is None:
                    raise ReviewNotFound(item_id)
                # Same engine rules as the CLI (vocabulary, reason, reviewer).
                try:
                    validate_decision({"item_type": row["item_type"]}, decision, reviewer, reason)
                except ValueError as exc:
                    raise ReviewValidationFailed(str(exc)) from exc

                if idempotency_key:
                    cur.execute(
                        "select id, item_id, actor_id, decision, reason, version, created_at"
                        " from public.admin_review_decisions where idempotency_key = %s",
                        (idempotency_key,),
                    )
                    prior = cur.fetchone()
                    if prior is not None:
                        if (prior["item_id"] == item_id and str(prior["actor_id"]) == actor.user_id
                                and prior["decision"] == decision
                                and prior["reason"] == reason.strip()):
                            return {"decision_id": str(prior["id"]), "item_id": item_id,
                                    "decision": prior["decision"], "version": int(prior["version"]),
                                    "decided_at": _iso(prior["created_at"]),
                                    "actor_email": reviewer, "idempotent_replay": True}
                        raise IdempotencyConflict("idempotency key already used for a different decision")

                cur.execute(
                    "select coalesce(max(version),0) as v from public.admin_review_decisions"
                    " where item_id = %s",
                    (item_id,),
                )
                current = int(cur.fetchone()["v"])
                if int(expected_version) != current:
                    raise VersionConflict(current)
                cur.execute(
                    "insert into public.admin_review_decisions"
                    " (item_id, actor_id, decision, reason, version, idempotency_key, correlation_id)"
                    " values (%s,%s,%s,%s,%s,%s,%s) returning id, created_at",
                    (item_id, actor.user_id, decision, reason.strip(), current + 1,
                     idempotency_key, correlation_id),
                )
                inserted = cur.fetchone()
                cur.execute(
                    "insert into public.admin_audit_logs"
                    " (actor_id, event_type, outcome, target_type, target_id, reason, correlation_id)"
                    " values (%s,'review_decision','success','admin_review_item',%s,%s,%s)",
                    (actor.user_id, item_id, f"decision={decision};version={current + 1}",
                     correlation_id),
                )
                conn.commit()
                return {"decision_id": str(inserted["id"]), "item_id": item_id,
                        "decision": decision, "version": current + 1,
                        "decided_at": _iso(inserted["created_at"]),
                        "actor_email": reviewer, "idempotent_replay": False}

    def latest_decisions_map(self) -> dict[str, dict]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select distinct on (item_id) item_id, decision"
                    " from public.admin_review_decisions order by item_id, version desc"
                )
                return {r["item_id"]: {"decision": r["decision"]} for r in cur.fetchall()}

    # -- medicine identity verification (Phase 4.30) ---------------------------

    @staticmethod
    def _identity_actor_type(actor: Actor) -> str:
        """Phase 4.35: 'automation' only for session-derived Automation*
        worker roles; every other actor is recorded as 'human'. Machine
        decisions are never recorded as independent human reviews."""
        if any(str(role).startswith("Automation") for role in (actor.roles or ())):
            return "automation"
        return "human"

    def verify_medicine_identity(self, actor: Actor, medicine_id: str, rationale: str,
                                 evidence_reference: str | None = None,
                                 correlation_id: str | None = None,
                                 automation: dict | None = None) -> dict:
        """Record an explicit human identity-verification decision.

        Sets medicines.verification_status pending_review -> verified with
        session-derived verified_by/at and dual audit in one transaction.
        Identity only: this never publishes, never verifies claims or
        sources, and never implies regulatory approval in any jurisdiction;
        the ten publication gates remain authoritative at publication time.
        The repository ``verify_medicine`` is deliberately not reused: it
        asserts publication-grade evidence (verified claims/sources), which
        identity-only records legitimately do not have.
        """
        clean = (rationale or "").strip()
        if len(clean) < 3:
            raise ReviewValidationFailed("a rationale is required to verify a medicine identity")
        if len(clean) > 2000:
            raise ReviewValidationFailed("rationale is too long (max 2000 characters)")
        evidence_ref = (evidence_reference or "").strip() or None
        if evidence_ref is not None and len(evidence_ref) > 100:
            raise ReviewValidationFailed("evidence_reference is too long (max 100 characters)")
        try:
            medicine_uuid = uuid.UUID(str(medicine_id))
        except (ValueError, TypeError):
            raise ReviewNotFound(medicine_id) from None
        # Phase 4.35: actor type is derived from the session roles only.
        # The automation block is honored solely for automation actors and
        # is built server-side by the batch path; it can never be supplied
        # or forged by a client.
        actor_type = self._identity_actor_type(actor)
        automation_block = automation if (actor_type == "automation" and automation) else None
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select id, generic_name, verification_status, country_code"
                    " from public.medicines where id = %s for update",
                    (medicine_uuid,),
                )
                row = cur.fetchone()
                if row is None:
                    raise ReviewNotFound(medicine_id)
                status = row["verification_status"]
                if status != "pending_review":
                    raise IdentityVerificationConflict(
                        f"medicine identity is {status!r}; "
                        "only pending_review medicines can be identity-verified"
                    )
                cur.execute(
                    "update public.medicines"
                    " set verification_status = 'verified', verified_by = %s,"
                    " verified_at = now(), updated_at = now()"
                    " where id = %s and verification_status = 'pending_review'"
                    " returning id",
                    (actor.email, medicine_uuid),
                )
                if cur.fetchone() is None:
                    raise IdentityVerificationConflict(
                        "medicine state changed concurrently; identity verification aborted"
                    )
                audit_reason = (
                    f"evidence_reference={evidence_ref}; rationale={clean[:400]}"
                    if evidence_ref else f"rationale={clean[:400]}"
                )
                if automation_block:
                    audit_reason += (
                        f";actor_type=automation;worker={actor.email}"
                        f";classification={automation_block.get('classification')}"
                        f";algorithm={IDENTITY_ALGORITHM_VERSION}"
                    )
                    audit_reason = audit_reason[:1000]
                cur.execute(
                    "insert into public.admin_audit_logs"
                    " (actor_id, event_type, outcome, target_type, target_id, reason, correlation_id)"
                    " values (%s, 'medicine_identity_verified', 'success', 'medicine', %s, %s, %s)",
                    (actor.user_id, str(medicine_uuid), audit_reason, correlation_id),
                )
                audit_details = {
                    "reviewer": actor.email,
                    "actor_type": actor_type,
                    "evidence_reference": evidence_ref,
                    "rationale": clean[:500],
                    "via": "hosted_identity_verification",
                    "previous_status": status,
                    "correlation_id": correlation_id,
                }
                if automation_block:
                    audit_details["automation"] = automation_block
                cur.execute(
                    "insert into public.medicine_audit_log"
                    " (medicine_id, action, actor, details)"
                    " values (%s, 'verified', %s, %s)",
                    (
                        medicine_uuid,
                        actor.email,
                        Json(audit_details),
                    ),
                )
            conn.commit()
        return {
            "medicine_id": str(medicine_uuid),
            "verification_status": "verified",
            "verified_by": actor.email,
            "actor_type": actor_type,
            "jurisdiction": row["country_code"],
            "evidence_reference": evidence_ref,
        }

    # -- identity candidates (Phase 4.32) ---------------------------------------

    _CANDIDATE_MEDICINE_COLS = (
        "id, generic_name, normalized_name, strength_text, strength_normalized,"
        " dosage_form, dosage_form_normalized,"
        " route_of_admin, country_code, regulatory_status, verification_status"
    )
    _CANDIDATE_SOURCE_COLS = (
        "medicine_id, source_id, title, publisher, jurisdiction,"
        " reference_identifier, source_hash, source_row_hash, artifact_id,"
        " parser_name, parser_version, licence_status, verification_status,"
        " original_text"
    )

    def _load_candidate_inputs(self, cur, *, jurisdiction=None, medicine_ids=None):
        """Load medicines + source rows + linked items + latest decisions."""
        if medicine_ids is not None:
            cur.execute(
                f"select {self._CANDIDATE_MEDICINE_COLS} from public.medicines where id = any(%s)",
                (list(medicine_ids),),
            )
        else:
            cur.execute(
                f"select {self._CANDIDATE_MEDICINE_COLS} from public.medicines"
                " where country_code = %s",
                (jurisdiction,),
            )
        medicines = cur.fetchall()
        if not medicines:
            return medicines, {}, ({}, {})
        med_ids = [m["id"] for m in medicines]
        cur.execute(
            f"select {self._CANDIDATE_SOURCE_COLS} from public.medicine_sources"
            " where medicine_id = any(%s)",
            (med_ids,),
        )
        sources_by_med = {}
        for row in cur.fetchall():
            sources_by_med.setdefault(str(row["medicine_id"]), []).append(row)
        refs = sorted({s["reference_identifier"] for rows in sources_by_med.values()
                       for s in rows if s.get("reference_identifier")})
        items_by_ref = {}
        if refs:
            cur.execute(
                "select item_id, item_type, reference_identifier, payload"
                " from public.admin_review_items where reference_identifier = any(%s)",
                (refs,),
            )
            for row in cur.fetchall():
                items_by_ref.setdefault(row["reference_identifier"], []).append(row)
        cur.execute(
            "select distinct on (item_id) item_id, decision from public.admin_review_decisions"
            " order by item_id, version desc"
        )
        latest = {r["item_id"]: r["decision"] for r in cur.fetchall()}
        return medicines, sources_by_med, (items_by_ref, latest)

    @staticmethod
    def _linked_items_for(medicine_sources, items_by_ref, latest) -> list[dict]:
        linked = []
        for ref in {s.get("reference_identifier") for s in medicine_sources}:
            for item in items_by_ref.get(ref, []):
                linked.append({
                    "item_id": item["item_id"], "item_type": item["item_type"],
                    "payload": item["payload"] or {},
                    "latest_decision": latest.get(item["item_id"]),
                })
        return linked

    def identity_candidates(self, *, jurisdiction="IN", readiness=None,
                            classification=None, search=None,
                            limit=25, offset=0) -> dict:
        """Phase 4.32: deterministic exact-match candidate queue.

        Re-classifies the whole jurisdiction population on every call
        (idempotent, resumable: verified records drop out as
        already_verified). Readiness is server-computed only.
        """
        with self._connect() as conn:
            with conn.cursor() as cur:
                medicines, sources_by_med, (items_by_ref, latest) = \
                    self._load_candidate_inputs(cur, jurisdiction=jurisdiction)
        results = []
        for med in medicines:
            if search and search.casefold() not in (med.get("generic_name") or "").casefold():
                continue
            srcs = sources_by_med.get(str(med["id"]), [])
            linked = self._linked_items_for(srcs, items_by_ref, latest)
            results.append(classify_medicine(med, srcs, linked))
        counts: dict[str, int] = {}
        for r in results:
            counts[r["classification"]] = counts.get(r["classification"], 0) + 1
        ready_total = sum(1 for r in results if r["ready_for_batch"])
        filtered = results
        if readiness == "ready":
            filtered = [r for r in filtered if r["ready_for_batch"]]
        elif readiness == "blocked":
            filtered = [r for r in filtered if not r["ready_for_batch"]]
        if classification:
            filtered = [r for r in filtered if r["classification"] == classification]
        filtered.sort(key=lambda r: (not r["ready_for_batch"],
                                     (r["generic_name"] or "").casefold(),
                                     r["medicine_id"]))
        page = filtered[offset:offset + limit]
        return {
            "jurisdiction": jurisdiction,
            "algorithm": IDENTITY_ALGORITHM_VERSION,
            "population_total": len(medicines),
            "ready_total": ready_total,
            "counts_by_classification": counts,
            "filtered_total": len(filtered),
            "items": [{
                "medicine_id": r["medicine_id"],
                "generic_name": r["generic_name"],
                "strength_text": r["strength_text"],
                "dosage_form": r["dosage_form"],
                "jurisdiction": r["jurisdiction"],
                "verification_status": r["verification_status"],
                "classification": r["classification"],
                "ready_for_batch": r["ready_for_batch"],
                "reasons": r["reasons"][:4],
                "reference_identifier": r["evidence"].get("reference_identifier"),
                "source_hash": r["evidence"].get("source_hash"),
            } for r in page],
        }

    def identity_candidate_detail(self, medicine_id: str) -> dict:
        try:
            medicine_uuid = uuid.UUID(str(medicine_id))
        except (ValueError, TypeError):
            raise ReviewNotFound(medicine_id) from None
        with self._connect() as conn:
            with conn.cursor() as cur:
                medicines, sources_by_med, extra = self._load_candidate_inputs(
                    cur, medicine_ids=[medicine_uuid])
                if not medicines:
                    raise ReviewNotFound(medicine_id)
                med = medicines[0]
                srcs = sources_by_med.get(str(med["id"]), [])
                if extra:
                    items_by_ref, latest = extra
                    linked = self._linked_items_for(srcs, items_by_ref, latest)
                else:
                    linked = []
                # Phase 4.33 §2: ingredient comparison + audit history.
                cur.execute(
                    "select i.name, mi.strength_text from public.medicine_ingredients mi"
                    " join public.ingredients i on i.id = mi.ingredient_id"
                    " where mi.medicine_id = %s order by i.name",
                    (medicine_uuid,),
                )
                ingredient_rows = cur.fetchall()
                cur.execute(
                    "select action, actor, created_at, details from public.medicine_audit_log"
                    " where medicine_id = %s order by created_at desc limit 20",
                    (medicine_uuid,),
                )
                medicine_audit = cur.fetchall()
                cur.execute(
                    "select event_type, outcome, created_at, reason from public.admin_audit_logs"
                    " where target_type = 'medicine' and target_id = %s"
                    " order by created_at desc limit 20",
                    (str(medicine_uuid),),
                )
                admin_audit = cur.fetchall()
        result = classify_medicine(med, srcs, linked)
        ingredients = [{
            "name": r["name"], "strength_text": r["strength_text"],
            "name_in_generic": all(
                t in (med.get("generic_name") or "").casefold()
                for t in (r["name"] or "").casefold().split()),
        } for r in ingredient_rows]
        return {
            **result,
            "proposed_normalized_identity": {
                "generic_name": med.get("normalized_name"),
                "strength_text": med.get("strength_normalized"),
                "dosage_form": med.get("dosage_form_normalized"),
            },
            "ingredients": ingredients,
            "audit_history": {
                "medicine_audit_log": [
                    {"action": r["action"], "actor": r["actor"],
                     "actor_type": (r["details"] or {}).get("actor_type")
                     if isinstance(r.get("details"), dict) else None,
                     "created_at": _iso(r["created_at"])} for r in medicine_audit],
                "admin_audit_logs": [
                    {"event_type": r["event_type"], "outcome": r["outcome"],
                     "created_at": _iso(r["created_at"]),
                     "reason": (r["reason"] or "")[:300]} for r in admin_audit],
            },
            "medicine": {k: med.get(k) for k in (
                "id", "generic_name", "normalized_name", "strength_text",
                "strength_normalized", "dosage_form", "dosage_form_normalized",
                "route_of_admin", "country_code",
                "regulatory_status", "verification_status")},
            "sources": [{
                "source_id": s.get("source_id"), "title": s.get("title"),
                "publisher": s.get("publisher"), "jurisdiction": s.get("jurisdiction"),
                "reference_identifier": s.get("reference_identifier"),
                "source_hash": s.get("source_hash"),
                "source_row_hash": s.get("source_row_hash"),
                "artifact_id": str(s["artifact_id"]) if s.get("artifact_id") else None,
                "parser": (f"{s.get('parser_name')} {s.get('parser_version')}"
                           if s.get("parser_name") else None),
                "licence_status": s.get("licence_status"),
                "verification_status": s.get("verification_status"),
                "original_text": s.get("original_text"),
            } for s in srcs],
            "linked_items": [{
                "item_id": it["item_id"], "item_type": it["item_type"],
                "latest_decision": it["latest_decision"],
                "display": (it["payload"] or {}).get("display"),
            } for it in linked],
        }

    def verify_identity_batch(self, actor: Actor, medicine_ids, rationale: str,
                              correlation_id: str | None = None) -> dict:
        """Phase 4.32: batch identity verification with per-item decisions.

        Every selected medicine is re-classified server-side immediately
        before its verification; only batch-ready classes proceed. Each
        verification is its own transaction with the same dual audit as
        the single endpoint, so the batch is idempotent and resumable:
        rerunning skips already-verified records with an explicit reason.
        The reviewer rationale is recorded on every item; the
        evidence_reference is generated server-side from the source row
        reference, classification, and algorithm version.
        """
        clean = (rationale or "").strip()
        if len(clean) < 3:
            raise ReviewValidationFailed("a rationale is required to verify medicine identities")
        if len(clean) > 2000:
            raise ReviewValidationFailed("rationale is too long (max 2000 characters)")
        if not medicine_ids or len(medicine_ids) > 100:
            raise ReviewValidationFailed("medicine_ids must contain between 1 and 100 items")
        seen: list[str] = []
        for raw in medicine_ids:
            if raw not in seen:
                seen.append(raw)
        verified, skipped = [], []
        for raw in seen:
            try:
                medicine_uuid = uuid.UUID(str(raw))
            except (ValueError, TypeError):
                skipped.append({"medicine_id": str(raw), "classification": None,
                                "reason": "malformed medicine id"})
                continue
            detail = None
            try:
                detail = self.identity_candidate_detail(str(medicine_uuid))
            except ReviewNotFound:
                skipped.append({"medicine_id": str(medicine_uuid), "classification": None,
                                "reason": "medicine not found"})
                continue
            if not detail["ready_for_batch"]:
                skipped.append({
                    "medicine_id": str(medicine_uuid),
                    "classification": detail["classification"],
                    "reason": detail["reasons"][0] if detail["reasons"] else "not batch-ready",
                })
                continue
            reference = detail["evidence"].get("reference_identifier") or "source_row"
            evidence_ref = (
                f"{reference} | {IDENTITY_ALGORITHM_VERSION} | {detail['classification']}"
            )[:100]
            # Phase 4.35: server-built automation attribution block. It is
            # recorded only when the session actor holds an Automation*
            # worker role; human batch actors keep the prior audit shape
            # plus actor_type=human.
            automation = {
                "worker_id": actor.email,
                "algorithm": IDENTITY_ALGORITHM_VERSION,
                "classification": detail["classification"],
                "evidence_basis": detail.get("evidence_basis"),
                "evidence": detail.get("evidence") or {},
                "original_values": {
                    "generic_name": detail.get("generic_name"),
                    "strength_text": detail.get("strength_text"),
                    "dosage_form": detail.get("dosage_form"),
                },
                "normalized_values": detail.get("proposed_normalized_identity") or {},
                "unit_conversion": {
                    "matched_via_unit_conversion": bool(
                        ((detail.get("comparison") or {}).get("strength") or {}).get(
                            "via_unit_conversion")),
                    "note": "exact rational conversions only (g/mg/mcg, ml/l); "
                            "denominators preserved",
                },
                "jurisdiction": detail.get("jurisdiction"),
            }
            try:
                verified_result = self.verify_medicine_identity(
                    actor, str(medicine_uuid), clean, evidence_ref,
                    correlation_id=correlation_id, automation=automation)
            except IdentityVerificationConflict as exc:
                skipped.append({"medicine_id": str(medicine_uuid),
                                "classification": detail["classification"],
                                "reason": str(exc)})
                continue
            verified.append({"medicine_id": str(medicine_uuid),
                             "classification": detail["classification"],
                             "actor_type": verified_result.get("actor_type"),
                             "evidence_reference": evidence_ref})
        return {
            "verified_count": len(verified), "skipped_count": len(skipped),
            "verified": verified, "skipped": skipped,
            "algorithm": IDENTITY_ALGORITHM_VERSION,
        }

    def complete_missing_fields(self, actor: Actor, medicine_id: str, rationale: str,
                                correlation_id: str | None = None) -> dict:
        """Phase 4.35: deterministically complete MISSING identity fields.

        Fills only empty ``strength_text`` / ``dosage_form`` from the
        record's own single pinned source row (see
        ``complete_fields_from_source``) and audits before/after values
        with the source hashes in one transaction with dual audit.
        Completion is extraction repair, not verification:
        ``verification_status`` is never changed here, present fields are
        never overwritten, and the completed record must still pass the
        identity classifier before any verification decision.
        """
        clean = (rationale or "").strip()
        if len(clean) < 3:
            raise ReviewValidationFailed("a rationale is required to complete missing fields")
        if len(clean) > 2000:
            raise ReviewValidationFailed("rationale is too long (max 2000 characters)")
        try:
            medicine_uuid = uuid.UUID(str(medicine_id))
        except (ValueError, TypeError):
            raise ReviewNotFound(medicine_id) from None
        actor_type = self._identity_actor_type(actor)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select id, generic_name, strength_text, dosage_form,"
                    " verification_status, country_code"
                    " from public.medicines where id = %s for update",
                    (medicine_uuid,),
                )
                med = cur.fetchone()
                if med is None:
                    raise ReviewNotFound(medicine_id)
                cur.execute(
                    f"select {self._CANDIDATE_SOURCE_COLS} from public.medicine_sources"
                    " where medicine_id = %s",
                    (medicine_uuid,),
                )
                sources = cur.fetchall()
                plan = complete_fields_from_source(med, sources)
                if not plan["completable"]:
                    raise ReviewValidationFailed(
                        "no deterministic field completion: " + "; ".join(plan["reasons"]))
                updates = plan["updates"]
                before = {field: med[field] for field in updates}
                after = dict(updates)
                new_strength = updates.get("strength_text", med["strength_text"])
                new_form = updates.get("dosage_form", med["dosage_form"])
                cur.execute(
                    "update public.medicines"
                    " set strength_text = %s, strength_normalized = %s,"
                    " dosage_form = %s, dosage_form_normalized = %s,"
                    " updated_at = now() where id = %s",
                    (new_strength, normalize_key(new_strength),
                     new_form, normalize_key(new_form), medicine_uuid),
                )
                fields_done = ",".join(sorted(updates))
                audit_reason = (
                    f"fields_completed={fields_done};actor_type={actor_type}"
                    f";rationale={clean[:400]}"
                )[:1000]
                cur.execute(
                    "insert into public.admin_audit_logs"
                    " (actor_id, event_type, outcome, target_type, target_id, reason, correlation_id)"
                    " values (%s, 'medicine_fields_completed', 'success', 'medicine', %s, %s, %s)",
                    (actor.user_id, str(medicine_uuid), audit_reason, correlation_id),
                )
                cur.execute(
                    "insert into public.medicine_audit_log"
                    " (medicine_id, action, actor, details)"
                    " values (%s, 'fields_completed', %s, %s)",
                    (
                        medicine_uuid,
                        actor.email,
                        Json({
                            "reviewer": actor.email,
                            "actor_type": actor_type,
                            "rationale": clean[:500],
                            "via": "missing_field_completion",
                            "algorithm": IDENTITY_ALGORITHM_VERSION,
                            "correlation_id": correlation_id,
                            "fields_before": before,
                            "fields_after": after,
                            "evidence": plan["evidence"],
                        }),
                    ),
                )
            conn.commit()
        return {
            "medicine_id": str(medicine_uuid),
            "completed_fields": sorted(updates),
            "fields_before": before,
            "fields_after": after,
            "verification_status": med["verification_status"],
            "actor_type": actor_type,
            "algorithm": IDENTITY_ALGORITHM_VERSION,
        }

    # -- evidence ------------------------------------------------------------------

    def _sha_status(self, source_id: str | None, proposal_sha: str | None) -> dict:
        if not proposal_sha:
            return {"status": "unavailable", "detail": "no hash recorded on the proposal"}
        path = SHA_FILES.get(source_id or "")
        if path is None or not path.exists():
            return {"status": "unavailable",
                    "detail": "preserved document not present on this server; hash not re-verified"}
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual.lower() == str(proposal_sha).lower():
            return {"status": "verified", "detail": "recomputed SHA-256 matches the preserved document"}
        return {"status": "mismatch",
                "detail": "recomputed SHA-256 differs from the proposal hash; treat evidence as unverified"}

    def evidence(self, item_id: str) -> dict:
        detail = self.get_item(item_id)
        payload = detail["item"]
        display = payload.get("display", {})
        proposal = payload.get("proposal")
        result: dict = {
            "item_id": item_id,
            "item_type": payload["item_type"],
            "reference_identifier": payload.get("reference_identifier"),
            "display": display,
            "current_version": detail["current_version"],
            "decisions": detail["decisions"],
        }
        if proposal:
            result["proposal"] = {
                "field": proposal.get("field"),
                "original_value": proposal.get("original_value"),
                "proposed_value": proposal.get("proposed_value"),
                "evidence_class": proposal.get("evidence_class"),
                "reason": proposal.get("reason"),
            }
            result["source"] = {
                "organisation": proposal.get("source_organisation"),
                "title": proposal.get("document_title"),
                "url": proposal.get("source_url"),
                "locator": proposal.get("locator"),
                "jurisdiction": proposal.get("jurisdiction"),
                "publication_date": proposal.get("publication_date"),
                "retrieved_at": proposal.get("retrieved_at"),
                "sha256": proposal.get("sha256"),
                "sha_status": self._sha_status(proposal.get("source_id"), proposal.get("sha256")),
            }
            result["conflicting_evidence"] = display.get("conflicting_evidence", [])
        if payload["item_type"] == "conflict":
            result["conflicts"] = display.get("conflicts", [])
        if payload["item_type"] in ("duplicate_group", "non_medicine"):
            result["group_evidence"] = display
        result["note"] = (
            "Evidence metadata as preserved at research time. The backend never "
            "fetches source URLs; open the source link in your browser to inspect "
            "the original document. sha_status 'unavailable' means the preserved "
            "file is not on this server and the hash was NOT re-verified."
        )
        return result

    # -- QA & apply preview (read-only) --------------------------------------------

    def _load_records(self):
        if PIB_PDF.exists():
            from app.ingestion.document_adapters import build_adapter
            return build_adapter("pib_pmbjp").build(
                str(PIB_PDF), operator="Phase48 Review API", source_url=PIB_URL,
                effective_at="2025-12-31",
            ).records
        # Hosted deploys do not ship the gitignored var/ preserved files.
        # Fall back to the same PIB records reconstructed read-only from
        # hosted rows (medicines + their pib_pmbjp sources/ingredients);
        # None keeps the honest unavailable response when no such rows exist.
        return self._load_records_from_db()

    @staticmethod
    def _db_date(value):
        return value.isoformat() if hasattr(value, "isoformat") else value

    def _load_records_from_db(self):
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "select m.id, m.generic_name, m.manufacturer, m.strength_text,"
                        " m.dosage_form, m.route_of_admin, m.country_code,"
                        " m.regulatory_status, m.requires_prescription,"
                        " ms.title, ms.url, ms.source_type, ms.publisher,"
                        " ms.reference_identifier, ms.data_version, ms.accessed_at,"
                        " ms.effective_at, ms.jurisdiction, ms.source_hash,"
                        " ms.licence_status, ms.submitted_by"
                        " from public.medicines m"
                        " join public.medicine_sources ms"
                        "   on ms.medicine_id = m.id and ms.source_id = 'pib_pmbjp'"
                        " order by m.id, ms.created_at, ms.id"
                    )
                    rows = cur.fetchall()
                    if not rows:
                        return None
                    medicine_ids = sorted({str(r["id"]) for r in rows})
                    ingredients_by_medicine: dict[str, list] = {}
                    cur.execute(
                        "select mi.medicine_id, i.name, mi.strength_text"
                        " from public.medicine_ingredients mi"
                        " join public.ingredients i on i.id = mi.ingredient_id"
                        " where mi.medicine_id = any(%s) order by i.name",
                        (medicine_ids,),
                    )
                    for r in cur.fetchall():
                        ingredients_by_medicine.setdefault(str(r["medicine_id"]), []).append(
                            {"name": r["name"], "strength": r["strength_text"]}
                        )
                    brands_by_medicine: dict[str, list] = {}
                    cur.execute(
                        "select medicine_id, brand_name from public.medicine_brands"
                        " where medicine_id = any(%s) order by brand_name",
                        (medicine_ids,),
                    )
                    for r in cur.fetchall():
                        brands_by_medicine.setdefault(str(r["medicine_id"]), []).append(r["brand_name"])
        except psycopg.Error:
            return None

        records_by_medicine: dict[str, dict] = {}
        for r in rows:
            medicine_id = str(r["id"])
            record = records_by_medicine.get(medicine_id)
            if record is None:
                record = {
                    "generic_name": r["generic_name"],
                    "manufacturer": r["manufacturer"],
                    "strength": r["strength_text"],
                    "dosage_form": r["dosage_form"],
                    "route": r["route_of_admin"],
                    "country_code": r["country_code"],
                    "regulatory_status": r["regulatory_status"],
                    "requires_prescription": r["requires_prescription"],
                    "ingredients": ingredients_by_medicine.get(medicine_id, []),
                    "brands": brands_by_medicine.get(medicine_id, []),
                    "claims": [],
                    "sources": [],
                }
                records_by_medicine[medicine_id] = record
            source = {
                "title": r["title"],
                "url": r["url"],
                "source_type": r["source_type"],
                "publisher": r["publisher"],
                "reference_identifier": r["reference_identifier"],
                "data_version": r["data_version"],
                "accessed_at": self._db_date(r["accessed_at"]),
                "effective_at": self._db_date(r["effective_at"]),
                "jurisdiction": r["jurisdiction"],
                "source_hash": r["source_hash"],
                "submitted_by": r["submitted_by"],
            }
            if r["licence_status"] is not None:
                source["licence_status"] = r["licence_status"]
            record["sources"].append(source)
        return list(records_by_medicine.values())

    def _queue_from_db(self):
        """Rebuild the QA queue input from hosted proposal items (fallback).

        Groups proposal payloads by reference identifier into the
        Phase 4.5 queue shape `automated_evidence_qa` consumes. Returns
        None when the database holds no proposal items.
        """
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "select payload from public.admin_review_items"
                        " where item_type = 'proposal' order by item_id"
                    )
                    payloads = [r["payload"] for r in cur.fetchall()]
        except psycopg.Error:
            return None
        grouped: dict[str, list] = {}
        order: list[str] = []
        for payload in payloads:
            if not isinstance(payload, dict):
                continue
            proposal = payload.get("proposal")
            if not isinstance(proposal, dict):
                continue
            reference = proposal.get("reference_identifier") or payload.get("reference_identifier")
            if not reference:
                continue
            if reference not in grouped:
                grouped[reference] = []
                order.append(reference)
            grouped[reference].append(proposal)
        if not grouped:
            return None
        return {
            "results": [
                {"reference_identifier": ref, "proposals": grouped[ref]} for ref in order
            ]
        }

    def qa(self) -> dict:
        records = self._load_records()
        if records is None:
            return {"available": False,
                    "reason": "preserved PIB annexure not present on this server and no PIB-sourced medicines found in the database"}
        if self._queue_path.exists():
            queue = json.loads(self._queue_path.read_text(encoding="utf-8"))
            queue_source = "phase45_queue_file"
        else:
            queue = self._queue_from_db()
            if queue is None:
                return {"available": False,
                        "reason": "Phase 4.5 queue file not present on this server and no proposal items found in the database"}
            queue_source = "database_proposals"
        by_ref = {}
        for record in records:
            ref = ((record.get("sources") or [{}])[0] or {}).get("reference_identifier")
            if ref:
                by_ref[ref] = record
        expected = {}
        for source_id, path in SHA_FILES.items():
            if path.exists():
                expected[source_id] = hashlib.sha256(path.read_bytes()).hexdigest()
        report = automated_evidence_qa(queue, by_ref, expected)
        return {"available": True, "records_loaded": len(records), "automated_qa": report,
                "automated_qa_not_human_approval": True,
                "queue_source": queue_source,
                "records_source": "preserved_pdf" if PIB_PDF.exists() else "database",
                "expected_sha_source": "preserved_files" if expected else "unavailable_on_server"}

    def apply_preview(self) -> dict:
        records = self._load_records()
        if records is None:
            return {"available": False,
                    "reason": "preserved PIB annexure not present on this server and no PIB-sourced medicines found in the database"}
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("select payload from public.admin_review_items order by item_id")
                items = [r["payload"] for r in cur.fetchall()]
        decisions = self.latest_decisions_map()
        _updated, report = apply_approved(records, items, decisions)
        applied_refs = {entry["reference"] for entry in report.get("applied", [])}
        return {
            "available": True,
            "records_loaded": len(records),
            "records_source": "preserved_pdf" if PIB_PDF.exists() else "database",
            "report": report,
            "would_change": report.get("applied", []),
            "records_unchanged": len(records) - len(applied_refs),
            "read_only": True,
        }
