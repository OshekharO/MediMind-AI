"""Phase 4.9 evidence artifact storage service.

Originals are stored in a private object store (Supabase Storage — see
Phase 4.9.1 — or a local-filesystem test double with identical
semantics). The FastAPI backend is the only client: browsers never talk to
storage directly, object keys are server-generated, and every retrieval is
authorized, integrity-checked, and audit-logged here.

Integrity model: the SHA-256 recorded at upload is the content identity.
An artifact is shown "verified" only when stored bytes re-hash to the
recorded SHA-256 (and to an expected hash when one was supplied at
upload). Availability never implies verification, and neither implies
legal reuse permission — source eligibility stays with the Phase 4.2
registry untouched by this module.

Phase 4.10 Stage C lifecycle removal: only artifacts uploaded with
purpose='synthetic_test' (disposable fixtures) — plus one narrow legacy
exception for the exact B7 smoke artifact (see LEGACY_B7_* constants) —
may be removed, and only with zero review-item links, after a two-step
inspect/confirm flow under the Super Admin-only
`artifacts.lifecycle.remove` permission. Evidence artifacts can never
be removed through this path. Removal tombstones the row
(lifecycle_status='removed'); metadata and the append-only event log
are retained, and retrieval of a removed artifact refuses.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import uuid
import zipfile
from pathlib import Path
from typing import Protocol

import psycopg
from psycopg.rows import dict_row

from app.db_pool import pooled_connection

DEFAULT_MAX_BYTES = 25 * 1024 * 1024
_KEY_RE = re.compile(r"^artifacts/[0-9a-f]{64}/[0-9a-f-]{36}$")
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class ArtifactValidationFailed(ValueError):
    pass


class ArtifactNotFound(LookupError):
    pass


class ArtifactMissing(LookupError):
    pass


class ArtifactIntegrityError(RuntimeError):
    pass


class ArtifactStoreUnavailable(RuntimeError):
    pass


class ArtifactConflict(RuntimeError):
    """Lifecycle state conflict (e.g. confirm without inspect, op mismatch)."""


# --- Phase 4.10 Stage C: synthetic-test lifecycle removal -------------------
# The B7 storage smoke artifact (docs/phase-4.10-stage-b7-storage-smoke-
# report.md) predates the artifact_purpose column, so its row carries the
# default purpose 'evidence'. It — and only it — may be removed through the
# legacy exception below, and only when EVERY field matches exactly and the
# artifact has zero review-item links. Any mismatch fails closed. Never
# generalize this exception to other rows.
LEGACY_B7_ARTIFACT_ID = "9c6d87a4-b0ef-4987-974e-90c26a2e4d62"
LEGACY_B7_FILENAME = "medimind-storage-smoke-test-cf23e3689bff514a.pdf"
LEGACY_B7_SHA256 = "2dfe898f53119c2321d02facfe062fde259ab0a0739fd2d960a932752c384fdf"
LEGACY_B7_SIZE_BYTES = 965
LEGACY_B7_STORAGE_PROVIDER = "supabase_storage"

ARTIFACT_PURPOSES = ("evidence", "synthetic_test")


def sanitize_filename(filename: str) -> str:
    """Basename-only, control/path characters stripped. Display/safety only:
    filenames never become storage paths."""
    name = filename.replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip()
    name = re.sub(r"\s+", " ", name)[:200].strip()
    return name or "document"


def sniff_mime(content: bytes, filename: str) -> str:
    """Validate by content signature, cross-checked with the extension.
    Returns the canonical MIME type or raises ArtifactValidationFailed."""
    ext = Path(filename).suffix.lower()
    if not content:
        raise ArtifactValidationFailed("empty file")
    if content.startswith(b"%PDF-"):
        if ext != ".pdf":
            raise ArtifactValidationFailed("PDF content requires a .pdf filename")
        return "application/pdf"
    if content.startswith(b"PK\x03\x04"):
        # XLSX is a zip; require the spreadsheet workbook entry. Never
        # execute or macro-process contents — we only list entry names.
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as zf:
                names = set(zf.namelist())
        except zipfile.BadZipFile as exc:
            raise ArtifactValidationFailed("malformed zip container") from exc
        if "[Content_Types].xml" in names and "xl/workbook.xml" in names:
            if ext != ".xlsx":
                raise ArtifactValidationFailed("XLSX content requires a .xlsx filename")
            return _XLSX_MIME
        raise ArtifactValidationFailed("unsupported zip-based format")
    # Text family: strict UTF-8, no NULs, no HTML/script payloads.
    sample = content[:8192]
    if b"\x00" in sample:
        raise ArtifactValidationFailed("binary content is not a supported text format")
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ArtifactValidationFailed("content is not valid UTF-8 text") from exc
    stripped = text.lstrip()
    if stripped.startswith("<"):
        # Phase 4.22 narrow exception: genuine HL7 SPL documents (DailyMed)
        # are legitimate clinical evidence. Accept ONLY a well-formed XML
        # document in the HL7 v3 namespace with a document/ClinicalDocument
        # root (real SPLs use lowercase <document>), no DOCTYPE (no
        # entity-expansion surface), under a .xml filename. All other
        # HTML/XML-shaped uploads stay rejected.
        if ext == ".xml" and "<!DOCTYPE" not in text[:4096].upper():
            try:
                import xml.etree.ElementTree as _ET

                root = _ET.fromstring(content)
            except Exception as exc:
                raise ArtifactValidationFailed("malformed XML document") from exc
            local = root.tag.rsplit("}", 1)[-1]
            if root.tag.startswith("{urn:hl7-org:v3}") and local in ("document", "ClinicalDocument"):
                return "application/xml"
        raise ArtifactValidationFailed("HTML/XML uploads are not accepted as evidence")
    if ext == ".json":
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ArtifactValidationFailed("malformed JSON") from exc
        if not isinstance(parsed, (dict, list)):
            raise ArtifactValidationFailed("JSON root must be an object or array")
        return "application/json"
    if ext == ".csv":
        return "text/csv"
    if ext == ".txt":
        return "text/plain"
    raise ArtifactValidationFailed("unsupported file type")


class ArtifactStore(Protocol):
    name: str

    def put(self, key: str, content: bytes) -> None: ...
    def get(self, key: str) -> bytes | None: ...
    def exists(self, key: str) -> bool: ...
    def list_keys(self, prefix: str) -> list[str]: ...
    def remove(self, key: str) -> bool:
        """Delete the exact server-generated key. True when an object was
        removed, False when it was already absent. Raises
        ArtifactStoreUnavailable when the outcome is unknown/fails."""
        ...


class LocalFilesystemStore:
    """Disposable/test-double store with the same semantics as the hosted one.

    Root is explicit configuration; keys are validated against the strict
    server-generated pattern before touching the filesystem."""

    name = "local"

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _resolve(self, key: str) -> Path:
        if not _KEY_RE.match(key):
            raise ArtifactValidationFailed("invalid object key")
        path = (self.root / key).resolve()
        if not str(path).startswith(str(self.root.resolve())):
            raise ArtifactValidationFailed("object key escapes store root")
        return path

    def put(self, key: str, content: bytes) -> None:
        path = self._resolve(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            if path.read_bytes() == content:
                return
            raise ArtifactIntegrityError("refusing to overwrite existing object with different bytes")
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(content)
        tmp.replace(path)

    def get(self, key: str) -> bytes | None:
        path = self._resolve(key)
        return path.read_bytes() if path.exists() else None

    def exists(self, key: str) -> bool:
        return self._resolve(key).exists()

    def list_keys(self, prefix: str) -> list[str]:
        base = self.root / prefix
        if not base.exists():
            return []
        return sorted(
            str(p.relative_to(self.root)).replace("\\", "/")
            for p in base.rglob("*")
            if p.is_file() and _KEY_RE.match(str(p.relative_to(self.root)).replace("\\", "/"))
        )

    def remove(self, key: str) -> bool:
        path = self._resolve(key)
        if not path.exists():
            return False
        path.unlink()
        return not path.exists()


class SupabaseStorageStore:
    """Supabase Storage private bucket via the official supabase-py client.

    Phase 4.9.1 replaced the R2/S3 store with this (R2 needs payment-card
    verification; the project already runs on Supabase Free). The bucket
    (`medimind-evidence`) is private: this backend, holding the service-role
    key server-side only, is the sole client. The browser never receives
    credentials, bucket access, public URLs, or signed URLs — delivery
    stays backend-mediated through ArtifactService. No Supabase Auth and
    no JWT bearer flow are involved; admin identity remains Phase 4.7
    server-side sessions.

    The supabase client is created lazily (and is injectable for tests);
    its factory mirrors `app.db.get_supabase_client` conventions."""

    name = "supabase_storage"

    def __init__(self, supabase_url: str, service_role_key: str,
                 bucket: str = "medimind-evidence", client=None) -> None:
        if not bucket:
            raise ArtifactStoreUnavailable("artifact bucket is not configured")
        self.bucket = bucket
        self._url = supabase_url
        self._key = service_role_key
        self._client = client

    def _bucket(self):
        if self._client is None:
            if not self._url or not self._key:
                raise ArtifactStoreUnavailable("Supabase artifact storage is not configured")
            try:
                from supabase import create_client

                self._client = create_client(self._url, self._key)
            except Exception as exc:
                raise ArtifactStoreUnavailable(
                    f"Supabase client unavailable ({type(exc).__name__})") from exc
        return self._client.storage.from_(self.bucket)

    @staticmethod
    def _check_key(key: str) -> None:
        if not _KEY_RE.match(key):
            raise ArtifactValidationFailed("invalid object key")

    @staticmethod
    def _is_not_found(exc: Exception) -> bool:
        if getattr(exc, "status_code", None) == 404 or getattr(exc, "status", None) == 404:
            return True
        text = str(exc).lower()
        return "not found" in text or "404" in text

    def put(self, key: str, content: bytes) -> None:
        self._check_key(key)
        bucket = self._bucket()
        existing = None
        try:
            existing = bucket.download(key)
        except Exception as exc:
            if not self._is_not_found(exc):
                raise ArtifactStoreUnavailable(
                    f"storage put check failed ({type(exc).__name__})") from exc
        if existing is not None:
            if existing == content:
                return
            raise ArtifactIntegrityError(
                "refusing to overwrite existing object with different bytes")
        try:
            bucket.upload(key, content, {"upsert": "false"})
        except Exception as exc:
            raise ArtifactStoreUnavailable(
                f"storage put failed ({type(exc).__name__})") from exc

    def get(self, key: str) -> bytes | None:
        self._check_key(key)
        try:
            return self._bucket().download(key)
        except Exception as exc:
            if self._is_not_found(exc):
                return None
            raise ArtifactStoreUnavailable(
                f"storage get failed ({type(exc).__name__})") from exc

    def exists(self, key: str) -> bool:
        self._check_key(key)
        bucket = self._bucket()
        exists_fn = getattr(bucket, "exists", None)
        if callable(exists_fn):
            try:
                return bool(exists_fn(key))
            except Exception:
                return False
        return self.get(key) is not None

    def list_keys(self, prefix: str) -> list[str]:
        # Supabase list() is per-folder; walk folders breadth-first and
        # keep only keys matching the server-generated pattern. Folder
        # entries carry id=None in storage3 responses.
        bucket = self._bucket()
        keys: list[str] = []
        queue: list[str] = [prefix if prefix.endswith("/") or not prefix else prefix + "/"]
        seen: set[str] = set()
        while queue:
            folder = queue.pop(0)
            if folder in seen:
                continue
            seen.add(folder)
            try:
                entries = bucket.list(folder)
            except Exception as exc:
                raise ArtifactStoreUnavailable(
                    f"storage list failed ({type(exc).__name__})") from exc
            for entry in entries or []:
                name = entry.get("name") if isinstance(entry, dict) else getattr(entry, "name", None)
                if not name:
                    continue
                full = f"{folder}{name}"
                entry_id = entry.get("id") if isinstance(entry, dict) else getattr(entry, "id", None)
                metadata = entry.get("metadata") if isinstance(entry, dict) else getattr(entry, "metadata", None)
                if entry_id is None and metadata is None:
                    queue.append(full if full.endswith("/") else full + "/")
                elif _KEY_RE.match(full):
                    keys.append(full)
        return sorted(keys)

    def remove(self, key: str) -> bool:
        # supabase-py storage: bucket.remove([path]) deletes objects and
        # returns the removed entries. Absence is verified by the caller
        # (ArtifactService) via exists()/get() — never trust the response
        # shape alone, and never raise "not found" for an absent key here:
        # an already-absent object is the desired end state of removal.
        self._check_key(key)
        bucket = self._bucket()
        existed = None
        try:
            existed = self.exists(key)
        except Exception:
            existed = None  # unknown; the post-delete absence check decides
        try:
            bucket.remove([key])
        except Exception as exc:
            raise ArtifactStoreUnavailable(
                f"storage remove failed ({type(exc).__name__})") from exc
        return bool(existed)


def _public_row(row: dict) -> dict:
    out = dict(row)
    # Object keys are storage-internal: never exposed to clients (finding
    # keys must not become a way to address storage directly).
    out.pop("object_key", None)
    for field in ("publication_date", "retrieved_at", "verified_at", "created_at",
                  "updated_at", "removal_requested_at", "removed_at"):
        value = out.get(field)
        if value is not None and hasattr(value, "isoformat"):
            out[field] = value.isoformat()
    aid = out.get("id")
    out["id"] = str(aid) if aid is not None else None
    uid = out.get("uploaded_by")
    out["uploaded_by"] = str(uid) if uid is not None else None
    for field in ("removal_operation_id", "removal_requested_by"):
        value = out.get(field)
        out[field] = str(value) if value is not None else None
    if "replaces_artifact_id" in out:
        value = out.get("replaces_artifact_id")
        out["replaces_artifact_id"] = str(value) if value is not None else None
    return out


class ArtifactService:
    def __init__(self, database_url: str, store: ArtifactStore, *,
                 max_bytes: int = DEFAULT_MAX_BYTES) -> None:
        self.database_url = database_url
        self.store = store
        self.max_bytes = max_bytes

    def _connect(self):
        return pooled_connection(self.database_url)

    @staticmethod
    def _event(cur, artifact_id, actor_id, event_type: str, detail: dict) -> None:
        cur.execute(
            "insert into public.evidence_artifact_events (artifact_id, actor_id, event_type, detail)"
            " values (%s,%s,%s,%s::jsonb)",
            (artifact_id, actor_id, event_type, json.dumps(detail)),
        )

    def upload(self, content: bytes, filename: str, actor_id,
               *, expected_sha256: str | None = None, source_url: str = "",
               source_organisation: str = "", document_title: str = "",
               publication_date: str | None = None, retrieved_at: str | None = None,
               jurisdiction: str = "IN", purpose: str = "evidence",
               source_id: str | None = None) -> dict:
        if not content:
            raise ArtifactValidationFailed("empty file")
        if len(content) > self.max_bytes:
            raise ArtifactValidationFailed(
                f"file exceeds maximum size of {self.max_bytes} bytes")
        safe_name = sanitize_filename(filename)
        mime = sniff_mime(content, safe_name)
        sha = hashlib.sha256(content).hexdigest()
        expected = (expected_sha256 or "").strip().lower() or None
        if expected is not None and not _SHA_RE.match(expected):
            raise ArtifactValidationFailed("expected_sha256 must be 64 hex characters")
        if jurisdiction not in ("IN", "US", "GB", "EU", "GLOBAL"):
            raise ArtifactValidationFailed("unsupported jurisdiction")
        purpose_norm = (purpose or "evidence").strip().lower()
        if purpose_norm not in ARTIFACT_PURPOSES:
            raise ArtifactValidationFailed(
                "purpose must be 'evidence' or 'synthetic_test'")
        # Phase 4.12 R1: optional explicit artifact-to-source assignment
        # at upload. Validated against the registry; the DB FK enforces
        # it again. Never inferred from filename/organisation/URL.
        source_norm = (source_id or "").strip().lower() or None
        if source_norm is not None:
            from app.ingestion.source_registry import get_source

            try:
                get_source(source_norm)
            except KeyError as exc:
                raise ArtifactValidationFailed(
                    f"unknown source_id {source_norm!r}") from exc
        object_key = f"artifacts/{sha}/{uuid.uuid4()}"
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select * from public.evidence_artifacts where sha256=%s", (sha,))
                existing = cur.fetchone()
                if existing is not None:
                    # Content identity wins: the stored row's purpose is the
                    # first writer's. A mismatched requested purpose is
                    # recorded in the event detail, never silently applied.
                    # Same for source_id (Phase 4.12): duplicates never
                    # re-point the source; use the explicit assignment
                    # endpoint with a reason instead.
                    self._event(cur, existing["id"], actor_id, "duplicate_upload",
                                {"filename": safe_name,
                                 "requested_purpose": purpose_norm,
                                 "requested_source_id": source_norm,
                                 "stored_source_id": existing.get("source_id")})
                    conn.commit()
                    result = _public_row(existing)
                    result["created"] = False
                    return result
        status = "hash_mismatch" if (expected is not None and expected != sha) else "stored"
        self.store.put(object_key, content)
        readback = self.store.get(object_key)
        readback_ok = readback is not None and hashlib.sha256(readback).hexdigest() == sha
        if readback_ok and status == "stored":
            status = "verified"
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "insert into public.evidence_artifacts"
                    " (sha256, original_filename, storage_provider, object_key, mime_type,"
                    "  file_size_bytes, source_url, source_organisation, document_title,"
                    "  publication_date, retrieved_at, jurisdiction, status, expected_sha256,"
                    "  uploaded_by, verified_at, artifact_purpose, source_id)"
                    " values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::date,%s::timestamptz,%s,%s,%s,%s,"
                    "  case when %s='verified' then now() end, %s, %s)"
                    " returning *",
                    (sha, safe_name, self.store.name, object_key, mime, len(content),
                     source_url, source_organisation, document_title,
                     publication_date, retrieved_at, jurisdiction, status, expected,
                     actor_id, status, purpose_norm, source_norm),
                )
                row = cur.fetchone()
                self._event(cur, row["id"], actor_id, "uploaded",
                            {"filename": safe_name, "size": len(content)})
                if status == "verified":
                    self._event(cur, row["id"], actor_id, "verified", {"readback": True})
                elif status == "hash_mismatch":
                    self._event(cur, row["id"], actor_id, "hash_mismatch",
                                {"expected_present": expected is not None})
                if not readback_ok:
                    self._event(cur, row["id"], actor_id, "verification_failed",
                                {"readback": False})
                conn.commit()
        result = _public_row(row)
        result["created"] = True
        return result

    def _raw(self, artifact_id: str) -> dict | None:
        try:
            uuid.UUID(str(artifact_id))
        except (ValueError, AttributeError, TypeError):
            return None
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select * from public.evidence_artifacts where id=%s", (str(artifact_id),))
                return cur.fetchone()

    def get(self, artifact_id: str) -> dict | None:
        row = self._raw(artifact_id)
        return _public_row(row) if row else None

    def list_artifacts(self, status: str | None = None, limit: int = 100,
                       offset: int = 0, source_id: str | None = None,
                       search: str | None = None, jurisdiction: str | None = None,
                       mime_type: str | None = None, purpose: str | None = None,
                       lifecycle_status: str | None = None) -> dict:
        limit = max(1, min(limit, 500))
        offset = max(0, offset)
        clauses, params = [], []
        if status:
            clauses.append("status=%s")
            params.append(status)
        if source_id:
            clauses.append("source_id=%s")
            params.append(source_id)
        if jurisdiction:
            clauses.append("jurisdiction=%s")
            params.append(jurisdiction)
        if mime_type:
            clauses.append("mime_type=%s")
            params.append(mime_type)
        if purpose:
            clauses.append("artifact_purpose=%s")
            params.append(purpose)
        if lifecycle_status:
            clauses.append("lifecycle_status=%s")
            params.append(lifecycle_status)
        term = (search or "").strip()
        if term:
            pattern = f"%{term}%"
            clauses.append(
                "(original_filename ilike %s or document_title ilike %s"
                " or source_organisation ilike %s or source_url ilike %s"
                " or sha256 ilike %s)"
            )
            params.extend([pattern] * 5)
        where = f"where {' and '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"select count(*) as n from public.evidence_artifacts {where}", params)
                total = cur.fetchone()["n"]
                cur.execute(
                    f"select * from public.evidence_artifacts {where}"
                    " order by created_at desc, id limit %s offset %s",
                    (*params, limit, offset),
                )
                rows = [_public_row(r) for r in cur.fetchall()]
        return {"total": total, "limit": limit, "offset": offset, "artifacts": rows}

    def overview(self) -> dict:
        """Phase 4.13 storage overview from DATABASE metadata only.

        Byte totals are sums of recorded file_size_bytes over artifact
        rows -- explicitly NOT provider-reported bucket usage (the
        backend never queries provider quota/usage APIs, and no object
        key or credential is exposed here)."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                def grouped(column: str) -> dict:
                    cur.execute(
                        f"select coalesce({column}::text,'') as k, count(*) as n"
                        f" from public.evidence_artifacts group by {column}")
                    return {r["k"]: int(r["n"]) for r in cur.fetchall()}

                by_status = grouped("status")
                by_lifecycle = grouped("lifecycle_status")
                by_mime = grouped("mime_type")
                by_jurisdiction = grouped("jurisdiction")
                by_purpose = grouped("artifact_purpose")
                by_provider = grouped("storage_provider")
                cur.execute(
                    "select coalesce(source_id,'') as sid, count(*) as n"
                    " from public.evidence_artifacts where lifecycle_status <> 'removed'"
                    " group by source_id")
                by_source: dict[str, int] = {}
                unresolved_source_count = 0
                for r in cur.fetchall():
                    if r["sid"]:
                        by_source[r["sid"]] = int(r["n"])
                    else:
                        unresolved_source_count = int(r["n"])
                cur.execute(
                    "select count(*) as total,"
                    " coalesce(sum(file_size_bytes),0) as total_bytes,"
                    " count(*) filter (where lifecycle_status <> 'removed') as active_count,"
                    " coalesce(sum(file_size_bytes) filter"
                    "   (where lifecycle_status <> 'removed'),0) as active_bytes,"
                    " count(*) filter (where status = 'stored') as pending_verification,"
                    " count(*) filter (where status in ('hash_mismatch','missing'))"
                    "   as failed_verification,"
                    " count(*) filter (where lifecycle_status = 'pending_removal')"
                    "   as pending_removal,"
                    " count(*) filter (where lifecycle_status = 'removal_failed')"
                    "   as removal_failed,"
                    " count(*) filter (where lifecycle_status = 'removed') as tombstones"
                    " from public.evidence_artifacts")
                totals = cur.fetchone()
                cur.execute("select count(*) as n from public.evidence_artifact_links")
                link_count = int(cur.fetchone()["n"])
                cur.execute(
                    "select count(distinct artifact_id) as n"
                    " from public.evidence_artifact_links")
                linked_artifacts = int(cur.fetchone()["n"])
                cur.execute(
                    "select event_type, count(*) as n from public.evidence_artifact_events"
                    " where event_type in ('replaced','replaced_by') group by event_type")
                replacement_events = {r["event_type"]: int(r["n"]) for r in cur.fetchall()}
        return {
            "storage_provider": self.store.name,
            "access_model": "backend_mediated_private",
            "bytes_basis": "database_recorded_file_size_bytes_not_provider_usage",
            "total": int(totals["total"]),
            "active_count": int(totals["active_count"]),
            "total_bytes": int(totals["total_bytes"]),
            "active_bytes": int(totals["active_bytes"]),
            "by_status": by_status,
            "by_lifecycle": by_lifecycle,
            "by_mime_type": by_mime,
            "by_jurisdiction": by_jurisdiction,
            "by_purpose": by_purpose,
            "by_source": by_source,
            "unresolved_source_count": unresolved_source_count,
            "pending_verification": int(totals["pending_verification"]),
            "failed_verification": int(totals["failed_verification"]),
            "pending_removal": int(totals["pending_removal"]),
            "removal_failed": int(totals["removal_failed"]),
            "tombstones": int(totals["tombstones"]),
            "link_count": link_count,
            "linked_artifact_count": linked_artifacts,
            "replacements": {
                "replaced_events": replacement_events.get("replaced", 0),
                "replaced_by_events": replacement_events.get("replaced_by", 0),
            },
        }

    def list_events(self, artifact_id: str, limit: int = 100) -> dict:
        aid = self._parse_uuid(artifact_id)
        if aid is None:
            raise ArtifactNotFound("artifact not found")
        if self._raw(str(aid)) is None:
            raise ArtifactNotFound("artifact not found")
        limit = max(1, min(int(limit), 500))
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select id, artifact_id, actor_id, event_type, detail, created_at"
                    " from public.evidence_artifact_events where artifact_id=%s"
                    " order by created_at, id limit %s",
                    (str(aid), limit),
                )
                events = []
                for r in cur.fetchall():
                    item = {**r, "id": str(r["id"]),
                            "artifact_id": str(r["artifact_id"]) if r.get("artifact_id") else None,
                            "actor_id": str(r["actor_id"]) if r.get("actor_id") else None}
                    created = item.get("created_at")
                    if created is not None and hasattr(created, "isoformat"):
                        item["created_at"] = created.isoformat()
                    events.append(item)
        return {"artifact_id": str(aid), "events": events}

    def versions(self, artifact_id: str) -> dict:
        """Replacement lineage chain for one artifact (Phase 4.13).

        predecessors: walked via replaces_artifact_id upward (nearest
        first). successors: walked downward breadth/depth via rows whose
        replaces_artifact_id points at the current artifact. Cycles
        (impossible through the service, possible via direct SQL) are
        cut with a visited set -- lineage reads never loop."""
        aid = self._parse_uuid(artifact_id)
        if aid is None:
            raise ArtifactNotFound("artifact not found")
        root_id = str(aid)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select * from public.evidence_artifacts where id=%s", (root_id,))
                root = cur.fetchone()
                if root is None:
                    raise ArtifactNotFound("artifact not found")
                cur.execute(
                    "with recursive chain(id, depth) as ("
                    "  select replaces_artifact_id, 1 from public.evidence_artifacts"
                    "   where id=%s and replaces_artifact_id is not null"
                    "  union all"
                    "  select a.replaces_artifact_id, c.depth+1 from public.evidence_artifacts a"
                    "   join chain c on a.id = c.id"
                    "   where a.replaces_artifact_id is not null and c.depth < 100)"
                    " select a.* from public.evidence_artifacts a"
                    " join chain c on a.id = c.id order by c.depth",
                    (root_id,),
                )
                predecessors = [_public_row(r) for r in cur.fetchall()]
                cur.execute(
                    "with recursive chain(id, depth) as ("
                    "  select id, 1 from public.evidence_artifacts"
                    "   where replaces_artifact_id=%s"
                    "  union all"
                    "  select a.id, c.depth+1 from public.evidence_artifacts a"
                    "   join chain c on a.replaces_artifact_id = c.id"
                    "   where c.depth < 100)"
                    " select a.* from public.evidence_artifacts a"
                    " join chain c on a.id = c.id order by c.depth, a.created_at",
                    (root_id,),
                )
                successors = [_public_row(r) for r in cur.fetchall()]
        root_public = _public_row(root)
        chain = list(reversed(predecessors)) + [root_public] + successors
        return {"artifact_id": root_id, "chain": chain,
                "predecessors": predecessors, "successors": successors}

    def replace(self, artifact_id: str, content: bytes, filename: str, actor_id,
                *, reason: str, expected_sha256: str | None = None) -> dict:
        """Phase 4.13: create a NEW immutable artifact replacing another.

        The predecessor row, metadata, links, and event history are
        preserved untouched; links are NEVER redirected (re-linking is a
        separate explicit operator action). Source/provenance fields are
        copied from the predecessor -- copying grants NO licence or
        identity eligibility. Removal tombstones cannot be replaced,
        identical bytes conflict, and a mandatory reason is required.
        The new bytes are independently sniffed/hashed/read-back
        verified exactly as a fresh upload."""
        aid = self._parse_uuid(artifact_id)
        if aid is None:
            raise ArtifactNotFound("artifact not found")
        reason_clean = (reason or "").strip()
        if not reason_clean or len(reason_clean) > 1000:
            raise ArtifactValidationFailed("a replacement reason is required")
        if not content:
            raise ArtifactValidationFailed("empty file")
        if len(content) > self.max_bytes:
            raise ArtifactValidationFailed(
                f"file exceeds maximum size of {self.max_bytes} bytes")
        safe_name = sanitize_filename(filename)
        mime = sniff_mime(content, safe_name)
        new_sha = hashlib.sha256(content).hexdigest()
        expected = (expected_sha256 or "").strip().lower() or None
        if expected is not None and not _SHA_RE.match(expected):
            raise ArtifactValidationFailed("expected_sha256 must be 64 hex characters")
        if expected is not None and expected != new_sha:
            raise ArtifactValidationFailed("expected_sha256 does not match the uploaded bytes")
        original = self._raw(str(aid))
        if original is None:
            raise ArtifactNotFound("artifact not found")
        if original.get("lifecycle_status") == "removed":
            raise ArtifactConflict("a removed artifact cannot be replaced")
        if new_sha == original.get("sha256"):
            raise ArtifactConflict(
                "replacement bytes are identical to the artifact being replaced")
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select id from public.evidence_artifacts where sha256=%s", (new_sha,))
                duplicate = cur.fetchone()
        if duplicate is not None:
            raise ArtifactConflict(
                f"replacement bytes already exist as artifact {duplicate['id']};"
                " reference that artifact instead of creating duplicate lineage")
        object_key = f"artifacts/{new_sha}/{uuid.uuid4()}"
        self.store.put(object_key, content)
        readback = self.store.get(object_key)
        readback_ok = readback is not None and hashlib.sha256(readback).hexdigest() == new_sha
        status = "verified" if readback_ok else "stored"
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "insert into public.evidence_artifacts"
                    " (sha256, original_filename, storage_provider, object_key, mime_type,"
                    "  file_size_bytes, source_url, source_organisation, document_title,"
                    "  publication_date, retrieved_at, jurisdiction, status, expected_sha256,"
                    "  uploaded_by, verified_at, artifact_purpose, source_id,"
                    "  replaces_artifact_id)"
                    " values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,"
                    "  case when %s='verified' then now() end, %s, %s, %s)"
                    " returning *",
                    (new_sha, safe_name, self.store.name, object_key, mime, len(content),
                     original.get("source_url") or "",
                     original.get("source_organisation") or "",
                     original.get("document_title") or "",
                     original.get("publication_date"),
                     original.get("retrieved_at"),
                     original.get("jurisdiction") or "IN",
                     status, expected, actor_id, status,
                     original.get("artifact_purpose") or "evidence",
                     original.get("source_id"), str(aid)),
                )
                row = cur.fetchone()
                self._event(cur, row["id"], actor_id, "uploaded",
                            {"filename": safe_name, "size": len(content),
                             "method": "artifact_replace"})
                if status == "verified":
                    self._event(cur, row["id"], actor_id, "verified", {"readback": True})
                else:
                    self._event(cur, row["id"], actor_id, "verification_failed",
                                {"readback": False})
                self._event(cur, row["id"], actor_id, "replaced", {
                    "replaces_artifact_id": str(aid),
                    "reason": reason_clean,
                    "filename": safe_name,
                    "size": len(content),
                })
                self._event(cur, original["id"], actor_id, "replaced_by", {
                    "replacement_artifact_id": str(row["id"]),
                    "replacement_sha256": new_sha,
                    "reason": reason_clean,
                })
                conn.commit()
        result = _public_row(row)
        result["created"] = True
        return result

    def verify(self, artifact_id: str, actor_id=None) -> dict:
        row = self._raw(artifact_id)
        if row is None:
            raise ArtifactNotFound("artifact not found")
        if row.get("lifecycle_status") == "removed":
            # Tombstone: never touch storage or resurrect integrity status.
            return _public_row(row)
        data = self.store.get(row["object_key"])
        with self._connect() as conn:
            with conn.cursor() as cur:
                if data is None:
                    cur.execute(
                        "update public.evidence_artifacts set status='missing', updated_at=now()"
                        " where id=%s", (row["id"],))
                    self._event(cur, row["id"], actor_id, "missing", {})
                    conn.commit()
                    return _public_row({**row, "status": "missing"})
                actual = hashlib.sha256(data).hexdigest()
                expected_ok = row["expected_sha256"] is None or row["expected_sha256"] == actual
                if actual == row["sha256"] and expected_ok:
                    cur.execute(
                        "update public.evidence_artifacts set status='verified',"
                        " verified_at=now(), updated_at=now() where id=%s", (row["id"],))
                    self._event(cur, row["id"], actor_id, "verified", {"rehash": True})
                    new_status = "verified"
                else:
                    cur.execute(
                        "update public.evidence_artifacts set status='hash_mismatch',"
                        " verified_at=null, updated_at=now() where id=%s", (row["id"],))
                    self._event(cur, row["id"], actor_id, "hash_mismatch", {"rehash": True})
                    new_status = "hash_mismatch"
                conn.commit()
        return _public_row({**row, "status": new_status})

    def retrieve(self, artifact_id: str, actor_id=None,
                 event_type: str = "retrieved") -> tuple[dict, bytes]:
        row = self._raw(artifact_id)
        if row is None or row.get("lifecycle_status") == "removed":
            raise ArtifactNotFound("artifact not found")
        data = self.store.get(row["object_key"])
        if data is None:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "update public.evidence_artifacts set status='missing', updated_at=now()"
                        " where id=%s", (row["id"],))
                    self._event(cur, row["id"], actor_id, "missing", {})
                    conn.commit()
            raise ArtifactMissing("artifact object is missing from storage")
        if hashlib.sha256(data).hexdigest() != row["sha256"]:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "update public.evidence_artifacts set status='hash_mismatch',"
                        " verified_at=null, updated_at=now() where id=%s", (row["id"],))
                    self._event(cur, row["id"], actor_id, "hash_mismatch", {"on_retrieval": True})
                    conn.commit()
            raise ArtifactIntegrityError("stored object failed integrity check")
        with self._connect() as conn:
            with conn.cursor() as cur:
                self._event(cur, row["id"], actor_id, event_type, {})
                conn.commit()
        return _public_row(row), data

    def link(self, artifact_id: str, item_id: str, locator: str, actor_id=None) -> dict:
        existing = self.get(artifact_id)
        if existing is None:
            raise ArtifactNotFound("artifact not found")
        if existing.get("lifecycle_status") == "removed":
            raise ArtifactConflict("a removed artifact cannot be linked")
        with self._connect() as conn:
            with conn.cursor() as cur:
                try:
                    cur.execute(
                        "insert into public.evidence_artifact_links (artifact_id, item_id, locator, created_by)"
                        " values (%s,%s,%s,%s)"
                        " on conflict (artifact_id, item_id, locator) do nothing returning id",
                        (artifact_id, item_id, locator or "", actor_id),
                    )
                except psycopg.errors.ForeignKeyViolation as exc:
                    raise ArtifactNotFound("review item not found") from exc
                inserted = cur.fetchone()
                if inserted:
                    self._event(cur, artifact_id, actor_id, "linked",
                                {"item_id": item_id, "locator": locator or ""})
                conn.commit()
        return {"artifact_id": str(artifact_id), "item_id": item_id,
                "locator": locator or "", "created": bool(inserted)}

    def assign_source(self, artifact_id: str, source_id: str, actor_id=None,
                      reason: str = "") -> dict:
        """Phase 4.12 R1: controlled, auditable artifact-to-source assignment.

        Explicit operator action only (validated source, mandatory
        reason for any change, append-only `source_assigned` event with
        the previous value). Re-assigning the same source is an
        idempotent no-op. Removed artifacts (incl. the B7 tombstone)
        can never be assigned: their metadata is sealed. Resolution is
        never inferred from filename/organisation/URL similarity.
        """
        aid = self._parse_uuid(artifact_id)
        if aid is None:
            raise ArtifactNotFound("artifact not found")
        source_norm = (source_id or "").strip().lower()
        if not source_norm:
            raise ArtifactValidationFailed("source_id is required")
        from app.ingestion.source_registry import get_source

        try:
            get_source(source_norm)
        except KeyError as exc:
            raise ArtifactValidationFailed(
                f"unknown source_id {source_norm!r}") from exc
        reason_clean = (reason or "").strip()
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select * from public.evidence_artifacts where id=%s for update",
                    (str(aid),))
                row = cur.fetchone()
                if row is None:
                    raise ArtifactNotFound("artifact not found")
                if row.get("lifecycle_status") == "removed":
                    raise ArtifactConflict(
                        "a removed artifact cannot be assigned a source")
                previous = row.get("source_id")
                if previous == source_norm:
                    conn.commit()
                    result = _public_row(row)
                    result.update({"assigned": False, "idempotent_replay": True,
                                   "previous_source_id": previous})
                    return result
                if not reason_clean:
                    raise ArtifactValidationFailed(
                        "a reason is required to assign/change an artifact source")
                cur.execute(
                    "update public.evidence_artifacts"
                    " set source_id=%s, updated_at=now() where id=%s",
                    (source_norm, row["id"]))
                self._event(cur, row["id"], actor_id, "source_assigned", {
                    "source_id": source_norm,
                    "previous_source_id": previous,
                    "method": "admin_api",
                    "reason": reason_clean,
                })
                conn.commit()
        result = _public_row({**row, "source_id": source_norm})
        result.update({"assigned": True, "idempotent_replay": False,
                       "previous_source_id": previous})
        return result

    def item_artifacts(self, item_id: str) -> list[dict]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select a.*, l.locator from public.evidence_artifact_links l"
                    " join public.evidence_artifacts a on a.id=l.artifact_id"
                    " where l.item_id=%s order by l.created_at, a.created_at",
                    (item_id,),
                )
                return [_public_row(r) for r in cur.fetchall()]

    def report(self) -> dict:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select status, count(*) as n from public.evidence_artifacts group by status")
                by_status = {r["status"]: r["n"] for r in cur.fetchall()}
                cur.execute(
                    "select lifecycle_status, count(*) as n from public.evidence_artifacts"
                    " group by lifecycle_status")
                by_lifecycle = {r["lifecycle_status"]: r["n"] for r in cur.fetchall()}
                cur.execute("select id, sha256 from public.evidence_artifacts where status='missing'")
                missing = [{"id": str(r["id"]), "sha256": r["sha256"]} for r in cur.fetchall()]
                cur.execute(
                    "select id, sha256 from public.evidence_artifacts where status='hash_mismatch'")
                mismatched = [{"id": str(r["id"]), "sha256": r["sha256"]} for r in cur.fetchall()]
                # Phase 4.12 R6: per-source counts + unresolved associations
                # (active artifacts with no source are explicit gaps, never
                # silently inferred). Removed tombstones excluded.
                cur.execute(
                    "select coalesce(source_id, '') as sid, count(*) as n"
                    " from public.evidence_artifacts where lifecycle_status <> 'removed'"
                    " group by source_id")
                by_source: dict[str, int] = {}
                unresolved_source_count = 0
                for r in cur.fetchall():
                    if r["sid"]:
                        by_source[r["sid"]] = int(r["n"])
                    else:
                        unresolved_source_count = int(r["n"])
        return {"by_status": by_status, "by_lifecycle": by_lifecycle,
                "missing": missing, "hash_mismatch": mismatched,
                "by_source": by_source,
                "unresolved_source_count": unresolved_source_count}

    def reconcile(self, actor_id=None) -> dict:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select id, object_key, lifecycle_status from public.evidence_artifacts")
                db_rows = cur.fetchall()
        # Removed artifacts are intentionally absent from storage: exclude
        # them from db_keys so absence is not reported missing, while a
        # still-present object for a removed row surfaces as an orphan.
        db_keys = {r["object_key"] for r in db_rows
                   if r.get("lifecycle_status") != "removed"}
        store_keys = set(self.store.list_keys("artifacts/"))
        missing_ids = [str(r["id"]) for r in db_rows
                       if r.get("lifecycle_status") != "removed"
                       and r["object_key"] not in store_keys]
        orphans = sorted(store_keys - db_keys)
        result = {"db_objects": len(db_keys), "store_objects": len(store_keys),
                  "missing_in_store": missing_ids, "orphans_in_store": orphans}
        with self._connect() as conn:
            with conn.cursor() as cur:
                self._event(cur, None, actor_id, "reconciled", result)
                conn.commit()
        return result

    # -- Phase 4.10 Stage C: controlled synthetic-artifact removal ----------
    #
    # Two-step flow, Super Admin-only (permission enforced at the router):
    #   1. inspect_removal: eligibility (purpose/legacy exception, zero
    #      links, storage re-hash) -> lifecycle 'pending_removal' with a
    #      server-generated removal_operation_id (idempotent re-inspect
    #      returns the pending operation).
    #   2. confirm_removal: caller must echo artifact id, expected SHA-256,
    #      operation id, mandatory reason, and the exact confirmation
    #      phrase "REMOVE {artifact_id}". The object is deleted from
    #      storage OUTSIDE any transaction, absence is verified, and only
    #      then is the row tombstoned (lifecycle 'removed') with
    #      removal_executed + removal_verified events. A timeout/unknown
    #      storage outcome records removal_failed and can be retried with
    #      the same operation; replaying a completed operation returns the
    #      prior result without touching storage again.
    # The object key always comes from the database row (server-generated
    # at upload and pattern-validated by the stores) — never from the
    # client. Evidence artifacts (other than the exact legacy B7 row) are
    # never eligible, and any linked artifact is never eligible.

    @staticmethod
    def _parse_uuid(value) -> uuid.UUID | None:
        try:
            return uuid.UUID(str(value))
        except (ValueError, AttributeError, TypeError):
            return None

    @staticmethod
    def _is_legacy_b7(row: dict) -> bool:
        return (
            str(row.get("id")) == LEGACY_B7_ARTIFACT_ID
            and row.get("original_filename") == LEGACY_B7_FILENAME
            and row.get("sha256") == LEGACY_B7_SHA256
            and row.get("file_size_bytes") == LEGACY_B7_SIZE_BYTES
            and row.get("storage_provider") == LEGACY_B7_STORAGE_PROVIDER
        )

    @staticmethod
    def _link_count(cur, artifact_id) -> int:
        cur.execute(
            "select count(*) as n from public.evidence_artifact_links where artifact_id=%s",
            (artifact_id,),
        )
        return int(cur.fetchone()["n"])

    def _removal_blockers(self, cur, row: dict) -> tuple[list[str], int]:
        """DB-level eligibility. Fail closed: anything unexpected blocks."""
        blockers: list[str] = []
        links = self._link_count(cur, row["id"])
        purpose = row.get("artifact_purpose") or "evidence"
        if purpose == "synthetic_test":
            pass
        elif self._is_legacy_b7(row):
            pass
        else:
            blockers.append("not_synthetic_test")
        if links > 0:
            blockers.append("linked_to_review_items")
        return blockers, links

    def _removal_summary(self, row: dict, links: int) -> dict:
        return {
            "artifact_id": str(row["id"]),
            "original_filename": row.get("original_filename"),
            "sha256": row.get("sha256"),
            "file_size_bytes": row.get("file_size_bytes"),
            "storage_provider": row.get("storage_provider"),
            "artifact_purpose": row.get("artifact_purpose") or "evidence",
            "lifecycle_status": row.get("lifecycle_status") or "active",
            "status": row.get("status"),
            "link_count": links,
            "is_legacy_b7_exception": self._is_legacy_b7(row),
        }

    def inspect_removal(self, artifact_id: str, actor_id=None) -> dict:
        aid = self._parse_uuid(artifact_id)
        if aid is None:
            raise ArtifactNotFound("artifact not found")
        # Step A: short read — row + DB-level eligibility.
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select * from public.evidence_artifacts where id=%s", (str(aid),))
                row = cur.fetchone()
                if row is None:
                    raise ArtifactNotFound("artifact not found")
                blockers, links = self._removal_blockers(cur, row)
        summary = self._removal_summary(row, links)
        if summary["lifecycle_status"] == "removed":
            return {**summary, "eligible": False, "already_removed": True,
                    "blockers": ["already_removed"], "storage_verified": False,
                    "removal_operation_id": (
                        str(row["removal_operation_id"])
                        if row.get("removal_operation_id") else None)}
        if blockers:
            return {**summary, "eligible": False, "already_removed": False,
                    "blockers": blockers, "storage_verified": False,
                    "removal_operation_id": None}
        # Step B: storage re-hash outside any transaction.
        data = self.store.get(row["object_key"])
        if data is None:
            if summary["lifecycle_status"] == "removal_failed" and row.get("removal_operation_id"):
                # A prior removal attempt may have deleted the object but
                # failed before tombstoning; re-confirming the same
                # operation (absence verified there) completes it safely.
                return {**summary, "eligible": True, "already_removed": False,
                        "blockers": [], "storage_verified": False,
                        "removal_operation_id": str(row["removal_operation_id"]),
                        "confirmation_phrase": f"REMOVE {aid}"}
            return {**summary, "eligible": False, "already_removed": False,
                    "blockers": ["object_missing"], "storage_verified": False,
                    "removal_operation_id": None}
        if hashlib.sha256(data).hexdigest() != row["sha256"]:
            return {**summary, "eligible": False, "already_removed": False,
                    "blockers": ["integrity_check_failed"], "storage_verified": False,
                    "removal_operation_id": None}
        # Step C: under row lock — recheck, then open (or reuse) the operation.
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select * from public.evidence_artifacts where id=%s for update",
                    (str(aid),))
                locked = cur.fetchone()
                if locked is None:
                    raise ArtifactNotFound("artifact not found")
                blockers2, links2 = self._removal_blockers(cur, locked)
                locked_summary = self._removal_summary(locked, links2)
                if locked_summary["lifecycle_status"] == "removed":
                    conn.commit()
                    return {**locked_summary, "eligible": False,
                            "already_removed": True, "blockers": ["already_removed"],
                            "storage_verified": True,
                            "removal_operation_id": (
                                str(locked["removal_operation_id"])
                                if locked.get("removal_operation_id") else None)}
                if blockers2:
                    conn.commit()
                    return {**locked_summary, "eligible": False,
                            "already_removed": False, "blockers": blockers2,
                            "storage_verified": True, "removal_operation_id": None}
                operation_id = locked.get("removal_operation_id")
                if locked_summary["lifecycle_status"] in ("pending_removal", "removal_failed") \
                        and operation_id:
                    operation = str(operation_id)  # idempotent re-inspect
                else:
                    operation = str(uuid.uuid4())
                    cur.execute(
                        "update public.evidence_artifacts"
                        " set lifecycle_status='pending_removal', removal_operation_id=%s,"
                        "     removal_requested_by=%s, removal_requested_at=now(),"
                        "     updated_at=now()"
                        " where id=%s",
                        (operation, actor_id, locked["id"]),
                    )
                    self._event(cur, locked["id"], actor_id, "removal_requested", {
                        "operation_id": operation,
                        "link_count": links2,
                        "legacy_b7_exception": self._is_legacy_b7(locked),
                        "requested_purpose": locked_summary["artifact_purpose"],
                    })
                    locked_summary = {**locked_summary,
                                      "lifecycle_status": "pending_removal"}
                conn.commit()
        return {**locked_summary, "eligible": True, "already_removed": False,
                "blockers": [], "storage_verified": True,
                "removal_operation_id": operation,
                "confirmation_phrase": f"REMOVE {aid}"}

    def _storage_absent(self, key: str) -> bool | None:
        """True = verifiably absent, False = present, None = unknown."""
        try:
            return not self.store.exists(key)
        except Exception:
            pass
        try:
            return self.store.get(key) is None
        except Exception:
            return None

    def _record_removal_failure(self, artifact_id, actor_id, operation_id: str,
                                stage: str, reason: str) -> None:
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "update public.evidence_artifacts"
                        " set lifecycle_status='removal_failed', updated_at=now()"
                        " where id=%s and removal_operation_id=%s"
                        " and lifecycle_status in ('pending_removal','removal_failed')",
                        (artifact_id, operation_id),
                    )
                    if cur.rowcount:
                        self._event(cur, artifact_id, actor_id, "removal_failed", {
                            "operation_id": operation_id,
                            "stage": stage,
                            "reason": reason,
                        })
                    conn.commit()
        except Exception:
            pass  # failure recording must never mask the original error

    def confirm_removal(self, artifact_id: str, actor_id, *,
                        expected_sha256: str, removal_operation_id: str,
                        reason: str, confirmation_phrase: str) -> dict:
        aid = self._parse_uuid(artifact_id)
        if aid is None:
            raise ArtifactNotFound("artifact not found")
        reason_clean = (reason or "").strip()
        if not reason_clean or len(reason_clean) > 1000:
            raise ArtifactValidationFailed("a removal reason is required")
        expected = (expected_sha256 or "").strip().lower()
        if not _SHA_RE.match(expected):
            raise ArtifactValidationFailed("expected_sha256 must be 64 hex characters")
        if confirmation_phrase != f"REMOVE {aid}":
            raise ArtifactValidationFailed(
                "confirmation_phrase must exactly match 'REMOVE {artifact_id}'")
        operation = self._parse_uuid(removal_operation_id)
        if operation is None:
            raise ArtifactValidationFailed("invalid removal_operation_id")
        operation_str = str(operation)

        row = self._raw(str(aid))
        if row is None:
            raise ArtifactNotFound("artifact not found")
        lifecycle = row.get("lifecycle_status") or "active"
        if lifecycle == "removed":
            if str(row.get("removal_operation_id") or "") == operation_str:
                return {"artifact_id": str(aid), "lifecycle_status": "removed",
                        "removal_operation_id": operation_str,
                        "already_removed": True, "storage_absent": True,
                        "sha256": row.get("sha256")}
            raise ArtifactConflict("artifact already removed under a different operation")
        if lifecycle not in ("pending_removal", "removal_failed"):
            raise ArtifactConflict("removal must be inspected before confirmation")
        if str(row.get("removal_operation_id") or "") != operation_str:
            raise ArtifactConflict(
                "removal_operation_id does not match the inspected operation")
        if row.get("sha256") != expected:
            raise ArtifactValidationFailed(
                "expected_sha256 does not match the stored artifact hash")
        # Pre-delete eligibility recheck (fresh read; race window is closed
        # by the locked recheck before tombstoning below).
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select * from public.evidence_artifacts where id=%s", (str(aid),))
                fresh = cur.fetchone()
                if fresh is None:
                    raise ArtifactNotFound("artifact not found")
                blockers, _links = self._removal_blockers(cur, fresh)
        if blockers:
            raise ArtifactConflict(
                "artifact is no longer eligible for removal: " + ",".join(blockers))

        key = row["object_key"]  # server-generated; never client-supplied
        delete_error: ArtifactStoreUnavailable | None = None
        try:
            self.store.remove(key)
        except ArtifactStoreUnavailable as exc:
            delete_error = exc  # outcome unknown yet: reconcile by absence
        absent = self._storage_absent(key)
        if absent is not True:
            stage = "storage_delete" if delete_error is not None else "verify_absence"
            self._record_removal_failure(
                row["id"], actor_id, operation_str, stage, reason_clean)
            if delete_error is not None:
                raise delete_error
            raise ArtifactStoreUnavailable(
                "stored object is still present after the removal attempt")

        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select * from public.evidence_artifacts where id=%s for update",
                    (str(aid),))
                locked = cur.fetchone()
                if locked is None:
                    raise ArtifactNotFound("artifact not found")
                if (locked.get("lifecycle_status") == "removed"
                        and str(locked.get("removal_operation_id") or "") == operation_str):
                    conn.commit()
                    return {"artifact_id": str(aid), "lifecycle_status": "removed",
                            "removal_operation_id": operation_str,
                            "already_removed": True, "storage_absent": True,
                            "sha256": locked.get("sha256")}
                links_now = self._link_count(cur, locked["id"])
                cur.execute(
                    "update public.evidence_artifacts"
                    " set lifecycle_status='removed', removed_at=now(),"
                    "     removal_reason=%s, updated_at=now()"
                    " where id=%s",
                    (reason_clean, locked["id"]),
                )
                self._event(cur, locked["id"], actor_id, "removal_executed", {
                    "operation_id": operation_str,
                    "reason": reason_clean,
                    "link_count_at_confirm": links_now,
                    "legacy_b7_exception": self._is_legacy_b7(locked),
                })
                self._event(cur, locked["id"], actor_id, "removal_verified", {
                    "operation_id": operation_str,
                    "storage_absent": True,
                })
                conn.commit()
        return {"artifact_id": str(aid), "lifecycle_status": "removed",
                "removal_operation_id": operation_str,
                "already_removed": False, "storage_absent": True,
                "sha256": row.get("sha256")}


# ---------------------------------------------------------------------------
# Operator CLI: python -m app.ingestion.artifacts <command>
#
# Environment safety (learned in Phase 4.8): every command requires an
# EXPLICIT DATABASE_URL in the process environment — this CLI never reads
# .env/settings files, so it cannot silently target whatever database a
# local .env happens to point at. Hosted-looking targets refuse writes
# unless MEDIMIND_HOSTED_WRITE_APPROVAL=APPROVED-HOSTED-WRITE is set
# deliberately. Targets are described sanitized (host only, no credentials)
# before anything runs.
# ---------------------------------------------------------------------------

_HOSTED_MARKERS = ("supabase", "amazonaws.com", "rds.", "render.com", "onrender")


def _looks_hosted(database_url: str) -> bool:
    import os as _os
    from urllib.parse import urlparse

    if _os.environ.get("MEDIMIND_TARGET_ENV", "").strip().lower() == "production":
        return True
    host = (urlparse(database_url).hostname or "").lower()
    return any(marker in host for marker in _HOSTED_MARKERS)


def _describe_target(database_url: str, store_kind: str, bucket: str,
                     local_root: str) -> str:
    from urllib.parse import urlparse

    parsed = urlparse(database_url)
    host = parsed.hostname or "?"
    suffix = f" bucket={bucket}" if store_kind == "supabase" else f" local_root={local_root or '(default)'}"
    return (f"target db_host={host} db_name={parsed.path.lstrip('/')} "
            f"store={store_kind}{suffix} hosted_looking={_looks_hosted(database_url)}")


def _cli_service():
    import os as _os

    database_url = _os.environ.get("DATABASE_URL")
    if not database_url:
        raise ArtifactValidationFailed(
            "DATABASE_URL must be set explicitly in the environment (no .env fallback)")
    store_kind = (_os.environ.get("ARTIFACT_STORE") or "local").strip().lower()
    bucket = _os.environ.get("ARTIFACT_SUPABASE_BUCKET") or "medimind-evidence"
    local_root = _os.environ.get("ARTIFACT_LOCAL_ROOT", "")
    max_bytes = int(_os.environ.get("ARTIFACT_MAX_BYTES") or DEFAULT_MAX_BYTES)
    if store_kind == "supabase":
        store: ArtifactStore = SupabaseStorageStore(
            _os.environ.get("SUPABASE_URL", ""),
            _os.environ.get("SUPABASE_SERVICE_ROLE_KEY", ""),
            bucket,
        )
    elif store_kind == "local":
        root = Path(local_root) if local_root else (
            Path(__file__).resolve().parents[1] / "var" / "artifact_store")
        store = LocalFilesystemStore(root)
    else:
        raise ArtifactValidationFailed("ARTIFACT_STORE must be 'local' or 'supabase'")
    return ArtifactService(database_url, store, max_bytes=max_bytes), database_url, store_kind, bucket, local_root


def _cli_guard_write(database_url: str) -> None:
    import os as _os

    if _looks_hosted(database_url) and (
            _os.environ.get("MEDIMIND_HOSTED_WRITE_APPROVAL") != "APPROVED-HOSTED-WRITE"):
        raise ArtifactValidationFailed(
            "refusing hosted write: target looks hosted. Set "
            "MEDIMIND_HOSTED_WRITE_APPROVAL=APPROVED-HOSTED-WRITE only with "
            "explicit operator approval for this exact target.")


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="app.ingestion.artifacts")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("inventory")
    up = sub.add_parser("upload")
    up.add_argument("--file", required=True)
    up.add_argument("--expected-sha256", default=None)
    up.add_argument("--source-url", default="")
    up.add_argument("--source-org", default="")
    up.add_argument("--title", default="")
    up.add_argument("--publication-date", default=None)
    up.add_argument("--retrieved-at", default=None)
    up.add_argument("--jurisdiction", default="IN")
    up.add_argument("--purpose", default="evidence",
                    choices=["evidence", "synthetic_test"],
                    help="synthetic_test marks a disposable fixture eligible "
                         "for Stage C lifecycle removal")
    up.add_argument("--link-item", default=None)
    up.add_argument("--locator", default="")
    ri = sub.add_parser("remove-inspect")
    ri.add_argument("--artifact-id", required=True)
    rc = sub.add_parser("remove-confirm")
    rc.add_argument("--artifact-id", required=True)
    rc.add_argument("--expected-sha256", required=True)
    rc.add_argument("--operation-id", required=True)
    rc.add_argument("--reason", required=True)
    rc.add_argument("--phrase", required=True,
                    help="must exactly equal REMOVE {artifact_id}")
    ver = sub.add_parser("verify")
    ver.add_argument("--artifact-id", default=None)
    ver.add_argument("--all", action="store_true")
    sub.add_parser("report")
    sub.add_parser("reconcile")
    sub.add_parser("check")
    args = parser.parse_args(argv)

    try:
        service, database_url, store_kind, bucket, local_root = _cli_service()
        print(_describe_target(database_url, store_kind, bucket, local_root))
        if args.command in ("upload", "verify", "reconcile",
                            "remove-inspect", "remove-confirm"):
            _cli_guard_write(database_url)
        if args.command == "inventory":
            out = service.list_artifacts(limit=500)
            for row in out["artifacts"]:
                print(f"{row['id']} status={row['status']} sha256={row['sha256'][:12]}... "
                      f"file={row['original_filename']} org={row['source_organisation']}")
            print(f"total={out['total']}")
        elif args.command == "upload":
            path = Path(args.file)
            content = path.read_bytes()
            row = service.upload(
                content, path.name, None,
                expected_sha256=args.expected_sha256, source_url=args.source_url,
                source_organisation=args.source_org, document_title=args.title,
                publication_date=args.publication_date, retrieved_at=args.retrieved_at,
                jurisdiction=args.jurisdiction, purpose=args.purpose,
            )
            print(f"artifact_id={row['id']} status={row['status']} created={row['created']} "
                  f"sha256={row['sha256']}")
            if args.link_item:
                linked = service.link(row["id"], args.link_item, args.locator)
                print(f"linked item={args.link_item} created={linked['created']}")
        elif args.command == "remove-inspect":
            info = service.inspect_removal(args.artifact_id)
            print(f"artifact_id={info['artifact_id']} eligible={info['eligible']} "
                  f"lifecycle={info['lifecycle_status']} purpose={info['artifact_purpose']} "
                  f"links={info['link_count']} legacy_b7={info['is_legacy_b7_exception']}")
            if info.get("removal_operation_id"):
                print(f"removal_operation_id={info['removal_operation_id']}")
            if info.get("confirmation_phrase"):
                print(f"confirmation_phrase={info['confirmation_phrase']}")
            if info.get("blockers"):
                print(f"blockers={','.join(info['blockers'])}")
        elif args.command == "remove-confirm":
            done = service.confirm_removal(
                args.artifact_id, None,
                expected_sha256=args.expected_sha256,
                removal_operation_id=args.operation_id,
                reason=args.reason, confirmation_phrase=args.phrase,
            )
            print(f"artifact_id={done['artifact_id']} lifecycle={done['lifecycle_status']} "
                  f"already_removed={done['already_removed']} "
                  f"storage_absent={done['storage_absent']}")
        elif args.command == "verify":
            if args.all:
                out = service.list_artifacts(limit=500)
                for row in out["artifacts"]:
                    checked = service.verify(row["id"])
                    print(f"{row['id']} -> {checked['status']}")
            elif args.artifact_id:
                checked = service.verify(args.artifact_id)
                print(f"{args.artifact_id} -> {checked['status']}")
            else:
                parser.error("verify requires --artifact-id or --all")
        elif args.command == "report":
            rep = service.report()
            print(f"by_status={rep['by_status']}")
            print(f"missing={len(rep['missing'])} hash_mismatch={len(rep['hash_mismatch'])}")
            for item in rep["missing"]:
                print(f"missing {item['id']} sha256={item['sha256'][:12]}...")
            for item in rep["hash_mismatch"]:
                print(f"mismatch {item['id']} sha256={item['sha256'][:12]}...")
        elif args.command == "reconcile":
            result = service.reconcile()
            print(f"db_objects={result['db_objects']} store_objects={result['store_objects']} "
                  f"missing_in_store={len(result['missing_in_store'])} "
                  f"orphans={len(result['orphans_in_store'])}")
        elif args.command == "check":
            keys = service.store.list_keys("artifacts/")
            rep = service.report()
            print(f"connectivity ok: store_objects_visible={len(keys)} "
                  f"db_artifacts={sum(rep['by_status'].values())}")
        return 0
    except ArtifactValidationFailed as exc:
        print(f"error: {exc}")
        return 2
    except (ArtifactConflict, ArtifactNotFound) as exc:
        print(f"error: {exc}")
        return 2
    except Exception as exc:  # never leak connection details in CLI output
        print(f"error: operation failed ({type(exc).__name__})")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

