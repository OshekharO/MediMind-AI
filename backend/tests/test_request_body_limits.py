"""Phase 4.10 Stage D remediation: path-aware request-body limits.

The 64 KiB ceiling applies to every route except the exact
``POST /api/admin/artifacts/upload``, whose ceiling is
``artifact_max_bytes + ARTIFACT_UPLOAD_OVERHEAD_BYTES``. Enforcement
counts actual streamed bytes (Content-Length is a fast-path hint only),
so chunked, header-less, lying, invalid, and negative content-length
bodies cannot bypass it, and oversize aborts before downstream runs.

Dummy-ASGI tests use tiny limits so boundary arithmetic is exact;
real-app tests drive the complete FastAPI stack via TestClient.
"""

import asyncio

import pytest

from app.config import get_settings
from app.main import (
    ARTIFACT_UPLOAD_OVERHEAD_BYTES,
    ARTIFACT_UPLOAD_PATH,
    DEFAULT_BODY_MAX_BYTES,
    MaxRequestBodyMiddleware,
    is_artifact_replace_path,
)

REPLACE_UUID = "123e4567-e89b-12d3-a456-426614174000"
REPLACE = f"/api/admin/artifacts/{REPLACE_UUID}/replace"

UPLOAD = ARTIFACT_UPLOAD_PATH
# Dummy ceilings: ordinary 10 bytes, upload 20 bytes of file + 5 overhead.
LIMIT = 10
UPLOAD_FILE_MAX = 20
OVERHEAD = 5
UPLOAD_LIMIT = UPLOAD_FILE_MAX + OVERHEAD


class _Downstream:
    """Records whether/how it was called and echoes the body length."""

    def __init__(self):
        self.called = False
        self.body = b""

    async def __call__(self, scope, receive, send):
        self.called = True
        chunks = []
        while True:
            message = await receive()
            if message.get("type") != "http.request":
                break
            chunks.append(message.get("body") or b"")
            if not message.get("more_body"):
                break
        self.body = b"".join(chunks)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": str(len(self.body)).encode()})


def _run(*, method="POST", path="/api/chat", chunks=(b"",), headers=(),
         max_bytes=LIMIT, upload_max_bytes=UPLOAD_FILE_MAX,
         upload_overhead_bytes=OVERHEAD, scope_type="http"):
    downstream = _Downstream()
    middleware = MaxRequestBodyMiddleware(
        downstream, max_bytes=max_bytes, upload_max_bytes=upload_max_bytes,
        upload_overhead_bytes=upload_overhead_bytes,
    )
    scope = {"type": scope_type, "method": method, "path": path,
             "headers": list(headers)}
    pieces = list(chunks) or [b""]
    messages = [
        {"type": "http.request", "body": piece, "more_body": i < len(pieces) - 1}
        for i, piece in enumerate(pieces)
    ]
    index = {"i": 0}
    sent = []

    async def receive():
        i = index["i"]
        index["i"] += 1
        if i < len(messages):
            return messages[i]
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    asyncio.run(middleware(scope, receive, send))
    status = next(m["status"] for m in sent
                  if m["type"] == "http.response.start")
    return status, downstream


def _cl(value):
    return [(b"content-length", str(value).encode())]


# --- Dummy-ASGI: ordinary ceiling -------------------------------------------

def test_ordinary_ceiling_exact_boundary():
    status, downstream = _run(chunks=(b"x" * 6, b"x" * 4))
    assert status == 200 and downstream.body == b"x" * 10
    status, downstream = _run(chunks=(b"x" * 11,))
    assert status == 413 and not downstream.called


def test_chat_oversized_rejected_before_downstream():
    status, downstream = _run(path="/api/chat", chunks=(b"x" * (LIMIT + 1),))
    assert status == 413 and not downstream.called


@pytest.mark.parametrize("path", [
    "/api/admin/artifacts",
    "/api/admin/artifacts/report",
    "/api/admin/artifacts/123e4567-e89b-12d3-a456-426614174000/verify",
    "/api/admin/artifacts/123e4567-e89b-12d3-a456-426614174000/links",
    "/api/admin/auth/login",
    "/api/admin/review/items/PROP-001/decide",
])
def test_other_admin_endpoints_keep_ordinary_ceiling(path):
    status, downstream = _run(path=path, chunks=(b"x" * (LIMIT + 1),))
    assert status == 413 and not downstream.called


# --- Dummy-ASGI: exact upload exemption --------------------------------------

def test_exact_upload_accepts_at_and_below_ceiling():
    # Above the ordinary ceiling but within the upload ceiling: passes.
    status, downstream = _run(path=UPLOAD, chunks=(b"f" * 21,))
    assert status == 200 and len(downstream.body) == 21
    # Exactly at max file + full overhead allowance: passes.
    status, downstream = _run(path=UPLOAD, chunks=(b"f" * UPLOAD_LIMIT,))
    assert status == 200 and len(downstream.body) == UPLOAD_LIMIT


def test_near_max_file_not_rejected_for_multipart_overhead():
    # File bytes == artifact max, plus exactly the overhead allowance.
    body = b"f" * UPLOAD_FILE_MAX + b"-" * OVERHEAD
    status, downstream = _run(path=UPLOAD, chunks=(body,))
    assert status == 200 and downstream.body == body


def test_oversized_actual_file_rejected():
    status, downstream = _run(path=UPLOAD, chunks=(b"f" * (UPLOAD_LIMIT + 1),))
    assert status == 413 and not downstream.called


# --- Dummy-ASGI: exact replace exemption (Phase 4.13) ---------------------------

def test_exact_replace_accepts_at_and_below_ceiling():
    status, downstream = _run(path=REPLACE, chunks=(b"f" * (LIMIT + 1),))
    assert status == 200 and len(downstream.body) == LIMIT + 1
    status, downstream = _run(path=REPLACE, chunks=(b"f" * UPLOAD_LIMIT,))
    assert status == 200 and len(downstream.body) == UPLOAD_LIMIT
    status, downstream = _run(path=REPLACE, chunks=(b"f" * (UPLOAD_LIMIT + 1),))
    assert status == 413 and not downstream.called


@pytest.mark.parametrize("method,path", [
    ("GET", REPLACE),
    ("PUT", REPLACE),
    ("DELETE", REPLACE),
    ("POST", REPLACE + "/"),
    ("POST", REPLACE + "/extra"),
    ("POST", f"/api/admin/artifacts/{REPLACE_UUID}/replacex"),
    ("POST", "/api/admin/artifacts/not-a-uuid/replace"),
    ("POST", "/api/admin/artifacts//replace"),
    ("POST", f"/api/admin/artifacts/{REPLACE_UUID}/verify"),
    ("POST", "/api/admin/artifacts/upload/replace"),
])
def test_replace_variants_get_no_exemption(method, path):
    status, downstream = _run(method=method, path=path, chunks=(b"x" * (LIMIT + 1),))
    assert status == 413 and not downstream.called


def test_is_artifact_replace_path_matcher():
    assert is_artifact_replace_path("POST", REPLACE)
    assert not is_artifact_replace_path("POST", "/api/admin/artifacts/x/replace")
    assert not is_artifact_replace_path("GET", REPLACE)
    assert not is_artifact_replace_path("POST", REPLACE + "/")
    assert not is_artifact_replace_path(None, REPLACE)
    assert not is_artifact_replace_path("POST", None)


def test_excessive_overhead_rejected():
    # Near-max file with overhead beyond the allowance.
    body = b"f" * UPLOAD_FILE_MAX + b"-" * (OVERHEAD + 1)
    status, downstream = _run(path=UPLOAD, chunks=(body,))
    assert status == 413 and not downstream.called


@pytest.mark.parametrize("method,path", [
    ("POST", UPLOAD + "/"),
    ("POST", UPLOAD + "/extra"),
    ("POST", UPLOAD + "x"),
    ("POST", "/api/admin/artifacts/upload/../upload"),
    ("POST", "/api/admin/artifacts"),
    ("GET", UPLOAD),
    ("PUT", UPLOAD),
    ("DELETE", UPLOAD),
    ("POST", "/API/ADMIN/ARTIFACTS/UPLOAD"),
])
def test_prefix_trailing_and_method_variants_get_no_exemption(method, path):
    # Body exceeds the ordinary ceiling but is within the upload ceiling:
    # only the exact POST route may pass.
    status, downstream = _run(method=method, path=path,
                              chunks=(b"x" * (LIMIT + 1),))
    assert status == 413 and not downstream.called


# --- Dummy-ASGI: Content-Length cannot be trusted ----------------------------

def test_missing_content_length_chunked_cannot_bypass():
    status, downstream = _run(chunks=(b"x" * 6, b"x" * 6))  # no CL header
    assert status == 413 and not downstream.called
    status, downstream = _run(path=UPLOAD, chunks=(b"x" * 13, b"x" * 13))
    assert status == 413 and not downstream.called


def test_lying_small_content_length_cannot_bypass():
    status, downstream = _run(chunks=(b"x" * 11,), headers=_cl(2))
    assert status == 413 and not downstream.called
    status, downstream = _run(path=UPLOAD, chunks=(b"x" * 26,), headers=_cl(2))
    assert status == 413 and not downstream.called


def test_exceed_while_consumed_aborts_before_downstream():
    status, downstream = _run(chunks=(b"x" * 6, b"x" * 6))
    assert status == 413 and not downstream.called
    status, downstream = _run(path=UPLOAD, chunks=(b"x" * 10, b"x" * 10, b"x" * 10))
    assert status == 413 and not downstream.called


def test_excessive_valid_content_length_fast_path():
    status, downstream = _run(chunks=(b"x" * 3,), headers=_cl(999_999))
    assert status == 413 and not downstream.called


@pytest.mark.parametrize("cl_value", ["abc", "-100", "", "1.5", "10x"])
def test_invalid_or_negative_content_length_is_safe(cl_value):
    # Oversized actual body still rejects (no crash, no bypass)...
    status, downstream = _run(chunks=(b"x" * 11,), headers=_cl(cl_value))
    assert status == 413 and not downstream.called
    # ...and a within-limit actual body proceeds on actual counting.
    status, downstream = _run(chunks=(b"x" * 5,), headers=_cl(cl_value))
    assert status == 200 and downstream.body == b"x" * 5


def test_empty_body_passes():
    status, downstream = _run(method="GET", path="/health", chunks=(b"",))
    assert status == 200 and downstream.body == b""


def test_non_http_scope_passes_through_untouched():
    seen = {}

    async def app(scope, receive, send):
        seen["scope_type"] = scope.get("type")

    async def receive():  # must never be consumed for non-http scopes
        raise AssertionError("receive called for websocket scope")

    async def send(message):
        raise AssertionError("send called for websocket scope")

    middleware = MaxRequestBodyMiddleware(
        app, max_bytes=LIMIT, upload_max_bytes=UPLOAD_FILE_MAX,
        upload_overhead_bytes=OVERHEAD)
    asyncio.run(middleware({"type": "websocket", "path": UPLOAD}, receive, send))
    assert seen["scope_type"] == "websocket"


def test_middleware_configuration_validation():
    dummy = _Downstream()
    with pytest.raises(ValueError):
        MaxRequestBodyMiddleware(dummy, max_bytes=0)
    with pytest.raises(ValueError):
        MaxRequestBodyMiddleware(dummy, upload_max_bytes=-1)
    with pytest.raises(ValueError):
        MaxRequestBodyMiddleware(dummy, upload_overhead_bytes=-1)
    middleware = MaxRequestBodyMiddleware(
        dummy, max_bytes=LIMIT, upload_max_bytes=UPLOAD_FILE_MAX,
        upload_overhead_bytes=OVERHEAD)
    assert middleware.upload_limit == UPLOAD_LIMIT
    assert DEFAULT_BODY_MAX_BYTES == 65_536
    assert ARTIFACT_UPLOAD_OVERHEAD_BYTES == 65_536
    assert ARTIFACT_UPLOAD_PATH == "/api/admin/artifacts/upload"


# --- Real app (complete request path) ----------------------------------------

BIG_PDF = b"%PDF-1.7\n" + b"x" * 70_000  # >64 KiB, << artifact ceiling
ORIGIN = {"Origin": "http://localhost:5173"}


def test_real_app_wiring_uses_settings_artifact_ceiling():
    from app.main import app

    matches = [m for m in app.user_middleware
               if m.cls is MaxRequestBodyMiddleware]
    assert len(matches) == 1
    kwargs = matches[0].kwargs
    assert kwargs["max_bytes"] == DEFAULT_BODY_MAX_BYTES
    assert kwargs["upload_max_bytes"] == get_settings().artifact_max_bytes
    assert kwargs["upload_overhead_bytes"] == ARTIFACT_UPLOAD_OVERHEAD_BYTES


def test_real_chat_oversized_content_length_rejected(client):
    response = client.post(
        "/api/chat", content=b"x" * 70_000,
        headers={"Content-Type": "application/json"})
    assert response.status_code == 413
    assert response.json() == {"detail": "Request body too large"}


def test_real_chat_chunked_oversized_rejected(client):
    def generate():
        yield b"x" * 40_000
        yield b"x" * 40_000

    response = client.post(
        "/api/chat", content=generate(),
        headers={"Content-Type": "application/json"})
    assert response.status_code == 413


def test_real_other_admin_endpoint_oversized_rejected_before_auth(client):
    # Middleware precedes auth for non-exempt routes: 413, not 401/503.
    response = client.post(
        "/api/admin/artifacts/123e4567-e89b-12d3-a456-426614174000/verify",
        content=b"x" * 70_000, headers={**ORIGIN, "Content-Type": "application/json"})
    assert response.status_code == 413


@pytest.mark.parametrize("path", [
    "/api/admin/artifacts/upload/",
    "/api/admin/artifacts/upload/extra",
    "/api/admin/artifacts/uploadx",
    # Note: a literal "/upload/../upload" scope path is covered by the
    # dummy-ASGI tests; httpx normalizes dot-segments client-side here,
    # so this request genuinely targets the exact upload route.
])
def test_real_upload_variants_get_no_exemption(client, path):
    response = client.post(
        path, files={"file": ("big.pdf", BIG_PDF, "application/pdf")},
        headers=ORIGIN)
    assert response.status_code == 413


def test_real_exact_upload_passes_middleware_to_auth_gate(client):
    # >64 KiB multipart passes the middleware; the next gate is admin
    # auth, which fails closed (503 here: no DATABASE_URL in tests).
    # Crucially this is NOT a 413: unauthorized stays unauthorized.
    response = client.post(
        UPLOAD, files={"file": ("big.pdf", BIG_PDF, "application/pdf")},
        headers=ORIGIN)
    assert response.status_code != 413
    assert response.status_code == 503


def test_real_exact_replace_passes_middleware_to_auth_gate(client):
    # Phase 4.13: >64 KiB multipart to the exact replace route passes the
    # middleware and reaches the auth gate (503 without DATABASE_URL).
    response = client.post(
        REPLACE, files={"file": ("big.pdf", BIG_PDF, "application/pdf")},
        data={"reason": "replacement probe"}, headers=ORIGIN)
    assert response.status_code != 413
    assert response.status_code == 503


def test_real_replace_variants_get_no_exemption(client):
    for path in (REPLACE + "/", "/api/admin/artifacts/not-a-uuid/replace"):
        response = client.post(
            path, files={"file": ("big.pdf", BIG_PDF, "application/pdf")},
            data={"reason": "x"}, headers=ORIGIN)
        assert response.status_code == 413, path


def test_real_small_requests_still_work(client):
    assert client.get("/health").status_code == 200
    assert client.post("/api/chat", json={"message": "hello"}).status_code == 200
