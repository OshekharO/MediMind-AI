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


def _public_row(row: dict) -> dict:
    out = dict(row)
    # Object keys are storage-internal: never exposed to clients (finding
    # keys must not become a way to address storage directly).
    out.pop("object_key", None)
    for field in ("publication_date", "retrieved_at", "verified_at", "created_at", "updated_at"):
        value = out.get(field)
        if value is not None:
            out[field] = value.isoformat()
    aid = out.get("id")
    out["id"] = str(aid) if aid is not None else None
    uid = out.get("uploaded_by")
    out["uploaded_by"] = str(uid) if uid is not None else None
    return out


class ArtifactService:
    def __init__(self, database_url: str, store: ArtifactStore, *,
                 max_bytes: int = DEFAULT_MAX_BYTES) -> None:
        self.database_url = database_url
        self.store = store
        self.max_bytes = max_bytes

    def _connect(self):
        return psycopg.connect(self.database_url, row_factory=dict_row)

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
               jurisdiction: str = "IN") -> dict:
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
        object_key = f"artifacts/{sha}/{uuid.uuid4()}"
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select * from public.evidence_artifacts where sha256=%s", (sha,))
                existing = cur.fetchone()
                if existing is not None:
                    self._event(cur, existing["id"], actor_id, "duplicate_upload",
                                {"filename": safe_name})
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
                    "  uploaded_by, verified_at)"
                    " values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::date,%s::timestamptz,%s,%s,%s,%s,"
                    "  case when %s='verified' then now() end)"
                    " returning *",
                    (sha, safe_name, self.store.name, object_key, mime, len(content),
                     source_url, source_organisation, document_title,
                     publication_date, retrieved_at, jurisdiction, status, expected,
                     actor_id, status),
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
                       offset: int = 0) -> dict:
        limit = max(1, min(limit, 500))
        offset = max(0, offset)
        clauses, params = [], []
        if status:
            clauses.append("status=%s")
            params.append(status)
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

    def verify(self, artifact_id: str, actor_id=None) -> dict:
        row = self._raw(artifact_id)
        if row is None:
            raise ArtifactNotFound("artifact not found")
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
        if row is None:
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
        if self.get(artifact_id) is None:
            raise ArtifactNotFound("artifact not found")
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
                cur.execute("select id, sha256 from public.evidence_artifacts where status='missing'")
                missing = [{"id": str(r["id"]), "sha256": r["sha256"]} for r in cur.fetchall()]
                cur.execute(
                    "select id, sha256 from public.evidence_artifacts where status='hash_mismatch'")
                mismatched = [{"id": str(r["id"]), "sha256": r["sha256"]} for r in cur.fetchall()]
        return {"by_status": by_status, "missing": missing, "hash_mismatch": mismatched}

    def reconcile(self, actor_id=None) -> dict:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("select id, object_key from public.evidence_artifacts")
                db_rows = cur.fetchall()
        db_keys = {r["object_key"] for r in db_rows}
        store_keys = set(self.store.list_keys("artifacts/"))
        missing_ids = [str(r["id"]) for r in db_rows if r["object_key"] not in store_keys]
        orphans = sorted(store_keys - db_keys)
        result = {"db_objects": len(db_keys), "store_objects": len(store_keys),
                  "missing_in_store": missing_ids, "orphans_in_store": orphans}
        with self._connect() as conn:
            with conn.cursor() as cur:
                self._event(cur, None, actor_id, "reconciled", result)
                conn.commit()
        return result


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
    up.add_argument("--link-item", default=None)
    up.add_argument("--locator", default="")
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
        if args.command in ("upload", "verify", "reconcile"):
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
                jurisdiction=args.jurisdiction,
            )
            print(f"artifact_id={row['id']} status={row['status']} created={row['created']} "
                  f"sha256={row['sha256']}")
            if args.link_item:
                linked = service.link(row["id"], args.link_item, args.locator)
                print(f"linked item={args.link_item} created={linked['created']}")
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
    except Exception as exc:  # never leak connection details in CLI output
        print(f"error: operation failed ({type(exc).__name__})")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

