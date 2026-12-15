"""Shared bounded PostgreSQL connection pools (Phase 4.31).

Every admin/ingestion service previously opened a fresh psycopg.connect()
per operation. Connections do close on context exit, but under suite/load
volume the create-close churn exhausts client ephemeral ports (observed
as Windows "Address already in use" / 10048 mid-suite in Phase 4.30).
One lazily-created ConnectionPool per DSN (max 8 connections) reuses
sockets instead. Write paths in this codebase commit explicitly before
returning a connection; the pool rolls back any transaction still open
on check-in, so no state leaks between operations.
"""

import threading
from contextlib import AbstractContextManager

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

_POOLS: dict[str, ConnectionPool] = {}
_POOLS_LOCK = threading.Lock()
POOL_MAX_SIZE = 8


def pooled_connection(database_url: str) -> AbstractContextManager[psycopg.Connection]:
    """Context manager yielding a pooled connection for ``database_url``.

    An empty DSN means "not configured" (e.g. the hermetic E2E backend,
    which blanks DATABASE_URL): fail fast instead of letting psycopg
    default to a localhost server and burning the 30 s pool-acquire
    timeout on every request.
    """
    if not (database_url or "").strip():
        raise ValueError("database_url is not configured")
    pool = _POOLS.get(database_url)
    if pool is None:
        with _POOLS_LOCK:
            pool = _POOLS.get(database_url)
            if pool is None:
                pool = ConnectionPool(
                    database_url, min_size=1, max_size=POOL_MAX_SIZE,
                    kwargs={"row_factory": dict_row}, open=True,
                )
                _POOLS[database_url] = pool
    return pool.connection()
