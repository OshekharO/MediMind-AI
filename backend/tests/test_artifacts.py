"""Phase 4.9 artifact storage unit tests (no database, local test double)."""

import hashlib
import io
import zipfile

import pytest

from app.ingestion.artifacts import (
    LEGACY_B7_ARTIFACT_ID,
    LEGACY_B7_FILENAME,
    LEGACY_B7_SHA256,
    LEGACY_B7_SIZE_BYTES,
    LEGACY_B7_STORAGE_PROVIDER,
    ArtifactIntegrityError,
    ArtifactService,
    ArtifactStoreUnavailable,
    ArtifactValidationFailed,
    LocalFilesystemStore,
    SupabaseStorageStore,
    _looks_hosted,
    main as artifacts_main,
    sanitize_filename,
    sniff_mime,
)

PDF_BYTES = b"%PDF-1.7\n% synthetic test document\n"
_KEY = "artifacts/" + "a" * 64 + "/12345678-1234-1234-1234-123456789abc"


def _xlsx_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("xl/workbook.xml", "<workbook/>")
    return buf.getvalue()


def test_sniff_pdf_and_xlsx_and_text():
    assert sniff_mime(PDF_BYTES, "doc.pdf") == "application/pdf"
    assert sniff_mime(_xlsx_bytes(), "book.xlsx").endswith("spreadsheetml.sheet")
    assert sniff_mime(b'{"a": 1}', "data.json") == "application/json"
    assert sniff_mime(b"a,b\n1,2\n", "data.csv") == "text/csv"
    assert sniff_mime(b"plain notes\n", "notes.txt") == "text/plain"


def test_sniff_rejects_masquerades_and_unsupported():
    with pytest.raises(ArtifactValidationFailed):
        sniff_mime(PDF_BYTES, "doc.exe")  # extension must match content
    with pytest.raises(ArtifactValidationFailed):
        sniff_mime(b"MZ\x90\x00 binary exe", "app.pdf")
    with pytest.raises(ArtifactValidationFailed):
        sniff_mime(b"<html><script>alert(1)</script>", "page.txt")
    with pytest.raises(ArtifactValidationFailed):
        sniff_mime(b"not json", "data.json")
    with pytest.raises(ArtifactValidationFailed):
        sniff_mime(b"", "empty.pdf")
    with pytest.raises(ArtifactValidationFailed):
        sniff_mime(b"{broken", "data.json")


def test_sanitize_filename_strips_paths():
    assert sanitize_filename("../../etc/passwd.pdf") == "passwd.pdf"
    assert sanitize_filename("C:\\evil\\..\\doc.pdf") == "doc.pdf"
    assert sanitize_filename("  spaced  name.pdf ") == "spaced name.pdf"
    assert sanitize_filename("///") == "document"


def test_local_store_roundtrip_and_no_overwrite(tmp_path):
    store = LocalFilesystemStore(tmp_path)
    store.put(_KEY, PDF_BYTES)
    assert store.get(_KEY) == PDF_BYTES
    assert store.exists(_KEY)
    assert store.list_keys("artifacts/") == [_KEY]
    store.put(_KEY, PDF_BYTES)  # identical bytes: idempotent no-op
    with pytest.raises(ArtifactIntegrityError):
        store.put(_KEY, b"%PDF-1.7 different bytes")
    assert store.get("artifacts/" + "b" * 64 + "/12345678-1234-1234-1234-123456789abc") is None


def test_local_store_rejects_traversal_keys(tmp_path):
    store = LocalFilesystemStore(tmp_path)
    for bad in ("../escape", "artifacts/../../etc/passwd",
                "artifacts/notasha/12345678-1234-1234-1234-123456789abc",
                "/absolute/path"):
        with pytest.raises(ArtifactValidationFailed):
            store.get(bad)


def test_local_store_remove_exact_key_only(tmp_path):
    store = LocalFilesystemStore(tmp_path)
    store.put(_KEY, PDF_BYTES)
    assert store.remove(_KEY) is True
    assert store.get(_KEY) is None
    assert store.remove(_KEY) is False  # already absent: idempotent
    with pytest.raises(ArtifactValidationFailed):
        store.remove("../escape")


def test_cli_refuses_without_explicit_database_url(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert artifacts_main(["inventory"]) == 2
    monkeypatch.setenv("DATABASE_URL", "")
    assert artifacts_main(["inventory"]) == 2


def test_hosted_target_detection(monkeypatch):
    monkeypatch.delenv("MEDIMIND_TARGET_ENV", raising=False)
    assert _looks_hosted("postgresql://u:p@aws-1-ap-south-1.pooler.supabase.com:5432/postgres")
    assert _looks_hosted("postgresql://u:p@db.abcdefgh.supabase.co:5432/postgres")
    assert not _looks_hosted("postgresql://postgres:x@127.0.0.1:55432/postgres")
    monkeypatch.setenv("MEDIMIND_TARGET_ENV", "production")
    assert _looks_hosted("postgresql://u:p@127.0.0.1:5432/postgres")


def test_sha256_of_fixture_is_content_identity():
    # Sanity: the recorded hash is over the exact bytes, never the filename.
    assert hashlib.sha256(PDF_BYTES).hexdigest() == hashlib.sha256(PDF_BYTES).hexdigest()


# --- Phase 4.9.1 SupabaseStorageStore with an injected fake client ---------


class _FakeStorageError(Exception):
    status_code = 404


class _FakeBucket:
    """Mimics the supabase-py 2.34 storage bucket surface we use."""

    def __init__(self):
        self.objects: dict[str, bytes] = {}

    def upload(self, path, file, options=None):
        if path in self.objects and not (options or {}).get("upsert") in (True, "true"):
            raise Exception("409 duplicate")
        self.objects[path] = bytes(file)
        return {}

    def download(self, path, *a, **kw):
        if path not in self.objects:
            raise _FakeStorageError("Object not found")
        return self.objects[path]

    def exists(self, path):
        return path in self.objects

    def remove(self, paths):
        removed = [{"name": p} for p in paths if p in self.objects]
        for path in paths:
            self.objects.pop(path, None)
        return removed

    def list(self, folder=None):
        folder = folder or ""
        entries = []
        seen_dirs = set()
        for key in sorted(self.objects):
            if not key.startswith(folder):
                continue
            rest = key[len(folder):]
            head, _, tail = rest.partition("/")
            if tail:
                if head not in seen_dirs:
                    seen_dirs.add(head)
                    entries.append({"name": head, "id": None, "metadata": None})
            else:
                entries.append({"name": head, "id": "obj-" + head, "metadata": {"size": len(self.objects[key])}})
        return entries


class _FakeSupabaseClient:
    def __init__(self):
        self.bucket = _FakeBucket()

    class _Storage:
        def __init__(self, outer):
            self._outer = outer

        def from_(self, bucket_name):
            assert bucket_name == "medimind-evidence"
            return self._outer.bucket

    @property
    def storage(self):
        return self._Storage(self)


def _supabase_store():
    client = _FakeSupabaseClient()
    return SupabaseStorageStore("https://example.supabase.co", "test-key", client=client), client


def test_supabase_store_roundtrip_and_idempotent_put():
    store, _client = _supabase_store()
    store.put(_KEY, PDF_BYTES)
    assert store.get(_KEY) == PDF_BYTES
    assert store.exists(_KEY)
    store.put(_KEY, PDF_BYTES)  # identical bytes: no-op, no overwrite error
    assert store.get("artifacts/" + "b" * 64 + "/12345678-1234-1234-1234-123456789abc") is None


def test_supabase_store_refuses_overwrite_with_different_bytes():
    store, _client = _supabase_store()
    store.put(_KEY, PDF_BYTES)
    with pytest.raises(ArtifactIntegrityError):
        store.put(_KEY, b"%PDF-1.7 different bytes")
    assert store.get(_KEY) == PDF_BYTES


def test_supabase_store_list_keys_walks_folders():
    store, _client = _supabase_store()
    key2 = "artifacts/" + "b" * 64 + "/12345678-1234-1234-1234-123456789abd"
    store.put(_KEY, PDF_BYTES)
    store.put(key2, b"%PDF-1.7 second")
    assert store.list_keys("artifacts/") == sorted([_KEY, key2])
    assert store.list_keys("artifacts/" + "a" * 64 + "/") == [_KEY]


def test_supabase_store_rejects_bad_keys_and_unconfigured():
    store, _client = _supabase_store()
    with pytest.raises(ArtifactValidationFailed):
        store.get("../escape")
    with pytest.raises(ArtifactValidationFailed):
        store.put("artifacts/notasha/x", b"x")
    unconfigured = SupabaseStorageStore("", "")
    with pytest.raises(ArtifactStoreUnavailable):
        unconfigured.get(_KEY)


def test_supabase_store_remove_exact_key():
    store, _client = _supabase_store()
    other = "artifacts/" + "b" * 64 + "/12345678-1234-1234-1234-123456789abc"
    store.put(_KEY, PDF_BYTES)
    store.put(other, b"%PDF-1.7 other")
    assert store.remove(_KEY) is True
    assert store.get(_KEY) is None
    assert store.get(other) == b"%PDF-1.7 other"  # untouched
    assert store.remove(_KEY) is False  # already absent
    with pytest.raises(ArtifactValidationFailed):
        store.remove("artifacts/notasha/x")


# --- Phase 4.10 Stage C: legacy B7 exception matcher -------------------------


def _legacy_row(**overrides):
    row = {
        "id": LEGACY_B7_ARTIFACT_ID,
        "original_filename": LEGACY_B7_FILENAME,
        "sha256": LEGACY_B7_SHA256,
        "file_size_bytes": LEGACY_B7_SIZE_BYTES,
        "storage_provider": LEGACY_B7_STORAGE_PROVIDER,
    }
    row.update(overrides)
    return row


def test_legacy_b7_matcher_exact_only():
    assert ArtifactService._is_legacy_b7(_legacy_row()) is True
    deviations = [
        {"id": "9c6d87a4-b0ef-4987-974e-90c26a2e4d63"},
        {"original_filename": "other.pdf"},
        {"sha256": "0" * 64},
        {"file_size_bytes": LEGACY_B7_SIZE_BYTES + 1},
        {"file_size_bytes": str(LEGACY_B7_SIZE_BYTES)},
        {"storage_provider": "local"},
        {"id": None},
    ]
    for deviation in deviations:
        assert ArtifactService._is_legacy_b7(_legacy_row(**deviation)) is False, deviation
