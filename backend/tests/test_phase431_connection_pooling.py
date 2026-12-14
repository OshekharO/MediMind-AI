"""Phase 4.31 regression tests: shared connection pooling.

Root cause pinned here: every admin/ingestion service opened a fresh
psycopg connection per operation. Connections close on context exit, but
the sheer create/close churn exhausts client ephemeral ports under the
full suite (Windows 10048 "Address already in use"). Services now share
one bounded pool per DSN; these tests pin that repeated service calls
reuse pooled backends instead of accumulating connections.

Env-gated on MEDIMIND_ADMIN_TEST_DATABASE_URL (disposable PostgreSQL).
"""

import os

import psycopg
import pytest

DSN = os.environ.get("MEDIMIND_ADMIN_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set (disposable PostgreSQL required)"
)


def _client_backends() -> int:
    with psycopg.connect(DSN) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "select count(*) from pg_stat_activity"
                " where datname = current_database()"
                " and pid <> pg_backend_pid()"
                " and backend_type = 'client backend'"
            )
            return int(cur.fetchone()[0])


def test_pooled_connection_reuse_bounds_backends():
    from app.db_pool import POOL_MAX_SIZE, pooled_connection

    for _ in range(120):
        with pooled_connection(DSN) as conn:
            with conn.cursor() as cur:
                cur.execute("select 1")
                assert 1 in cur.fetchone().values()
    backends = _client_backends()
    assert 1 <= backends <= POOL_MAX_SIZE


def test_service_connect_uses_shared_pool_across_instances():
    from app.admin.service import AdminAuthService
    from app.db_pool import POOL_MAX_SIZE

    svc_a = AdminAuthService(DSN)
    svc_b = AdminAuthService(DSN)
    for i in range(60):
        svc = svc_a if i % 2 == 0 else svc_b
        with svc._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("select 1")
                assert 1 in cur.fetchone().values()
    assert _client_backends() <= POOL_MAX_SIZE
