"""Phase 4.7 admin authentication package (custom server-side sessions).

No JWT, no Supabase Auth: Argon2id password hashing, opaque session ids
stored only as hashes in PostgreSQL, synchronizer-token CSRF protection,
database-backed RBAC, invitations, and append-only audit logging.
"""

from app.admin.service import AdminAuthService

__all__ = ["AdminAuthService"]
