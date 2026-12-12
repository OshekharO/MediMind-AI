"""Phase 4.7 admin authentication & RBAC service layer.

All admin state lives in PostgreSQL (Phase 4.7 migration). Access goes
through short-lived psycopg connections using DATABASE_URL; RLS denies the
anon/authenticated roles entirely, so this service is the only path to
admin data. The service:

- authenticates with Argon2id + generic failures + dummy verification
  (no account enumeration, DB-backed rate limiting via audit counts);
- creates/rotates/revokes opaque server-side sessions with idle and
  absolute expiry (only token hashes stored);
- enforces RBAC guards: no self role changes, no self-deactivation, last
  active Super Admin cannot be removed/demoted, no assigning Super Admin
  without holding it;
- appends audit records for every security-relevant event and never logs
  passwords, raw tokens, or secrets.

Actor identity is always derived from the validated session row — never
from request bodies or client-supplied ids.
"""

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import psycopg
from psycopg.rows import dict_row

from app.admin.security import (
    generate_token,
    hash_password,
    hash_token,
    password_needs_rehash,
    token_matches,
    validate_password,
    verify_against_dummy,
    verify_password,
)

GENERIC_LOGIN_FAILURE = "Invalid email or password."
GENERIC_TOKEN_FAILURE = "The provided token is invalid or has expired."

SUPER_ADMIN = "Super Admin"


class InvalidCredentials(Exception):
    """Generic authentication failure (deliberately unspecific)."""


class InvalidToken(Exception):
    """Generic invitation/reset token failure."""


class Forbidden(Exception):
    """Authenticated actor is not permitted to perform this operation."""


class Conflict(Exception):
    """Operation would violate an invariant (e.g. last Super Admin)."""


class NotFound(Exception):
    pass


class ValidationFailed(Exception):
    pass


@dataclass
class Actor:
    user_id: str
    email: str
    display_name: str | None
    roles: set[str]
    permissions: set[str]
    session_id: str | None = None
    session_csrf_hash: str | None = None

    def has(self, permission: str) -> bool:
        return permission in self.permissions


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def _now() -> datetime:
    return datetime.now(timezone.utc)


class AdminAuthService:
    def __init__(self, database_url: str, *, idle_minutes: int = 30,
                 absolute_hours: int = 12, max_failures: int = 5,
                 window_minutes: int = 15, invitation_ttl_hours: int = 48,
                 reset_ttl_hours: int = 2) -> None:
        self._url = database_url
        self._idle = timedelta(minutes=idle_minutes)
        self._absolute = timedelta(hours=absolute_hours)
        self._max_failures = max_failures
        self._window = timedelta(minutes=window_minutes)
        self._invitation_ttl = timedelta(hours=invitation_ttl_hours)
        self._reset_ttl = timedelta(hours=reset_ttl_hours)

    def _connect(self):
        return psycopg.connect(self._url, row_factory=dict_row)

    # -- internal helpers (cursor-scoped) -----------------------------------

    def _audit(self, cur, *, actor_id, event_type, outcome, target_type=None,
               target_id=None, reason=None, correlation_id=None, ip_hash=None,
               email_hash=None) -> None:
        cur.execute(
            "insert into public.admin_audit_logs"
            " (actor_id, event_type, outcome, target_type, target_id, reason,"
            "  correlation_id, ip_hash, email_hash)"
            " values (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (actor_id, event_type, outcome, target_type,
             str(target_id) if target_id is not None else None, reason,
             correlation_id, ip_hash, email_hash),
        )

    def _roles_permissions(self, cur, user_id) -> tuple[set[str], set[str]]:
        cur.execute(
            "select r.name as role from public.admin_user_roles ur"
            " join public.admin_roles r on r.id = ur.role_id where ur.user_id = %s",
            (user_id,),
        )
        roles = {row["role"] for row in cur.fetchall()}
        if not roles:
            return roles, set()
        cur.execute(
            "select distinct p.name as perm from public.admin_user_roles ur"
            " join public.admin_role_permissions rp on rp.role_id = ur.role_id"
            " join public.admin_permissions p on p.id = rp.permission_id"
            " where ur.user_id = %s",
            (user_id,),
        )
        return roles, {row["perm"] for row in cur.fetchall()}

    def _actor_for(self, cur, user: dict, session_row: dict | None = None) -> Actor:
        roles, permissions = self._roles_permissions(cur, user["id"])
        return Actor(
            user_id=str(user["id"]),
            email=user["email"],
            display_name=user.get("display_name"),
            roles=roles,
            permissions=permissions,
            session_id=str(session_row["id"]) if session_row else None,
            session_csrf_hash=session_row["csrf_token_hash"] if session_row else None,
        )

    def _failure_count(self, cur, email_hash: str, ip_hash: str | None) -> int:
        since = _now() - self._window
        cur.execute(
            "select count(*) as n from public.admin_audit_logs"
            " where event_type='login_failed' and outcome='failure'"
            " and created_at >= %s and (email_hash = %s or ip_hash = %s)",
            (since, email_hash, ip_hash),
        )
        return int(cur.fetchone()["n"])

    def _active_super_admin_count(self, cur) -> int:
        cur.execute(
            "select count(distinct u.id) as n from public.admin_users u"
            " join public.admin_user_roles ur on ur.user_id = u.id"
            " join public.admin_roles r on r.id = ur.role_id"
            " where r.name = %s and u.is_active",
            (SUPER_ADMIN,),
        )
        return int(cur.fetchone()["n"])

    def _validate_roles_exist(self, cur, role_names: list[str]) -> list[str]:
        wanted = sorted(set(role_names))
        if not wanted:
            raise ValidationFailed("at least one role is required")
        cur.execute("select name from public.admin_roles where name = any(%s)", (wanted,))
        found = {row["name"] for row in cur.fetchall()}
        missing = [r for r in wanted if r not in found]
        if missing:
            raise ValidationFailed(f"unknown role(s): {', '.join(missing)}")
        return wanted

    def _revoke_user_sessions(self, cur, user_id, *, except_session_id=None,
                              reason="revoked") -> int:
        if except_session_id:
            cur.execute(
                "update public.admin_sessions set revoked_at = now(), revoked_reason = %s"
                " where user_id = %s and revoked_at is null and id <> %s returning id",
                (reason, user_id, except_session_id),
            )
        else:
            cur.execute(
                "update public.admin_sessions set revoked_at = now(), revoked_reason = %s"
                " where user_id = %s and revoked_at is null returning id",
                (reason, user_id),
            )
        return len(cur.fetchall())

    # -- authentication -------------------------------------------------------

    def authenticate(self, email: str, password: str, *, ip_hash=None,
                     ua_hash=None, correlation_id=None,
                     presented_session_token: str | None = None
                     ) -> tuple[str, str, Actor]:
        """Verify credentials; return (raw_session_token, raw_csrf, actor).

        Every failure raises InvalidCredentials(GENERIC_LOGIN_FAILURE).
        """
        email_norm = normalize_email(email)
        email_hash = hash_token(email_norm)
        now = _now()
        with self._connect() as conn:
            with conn.cursor() as cur:
                locked = self._failure_count(cur, email_hash, ip_hash) >= self._max_failures
                cur.execute(
                    "select id, email, password_hash, display_name, is_active"
                    " from public.admin_users where lower(email) = %s",
                    (email_norm,),
                )
                user = cur.fetchone()
                password_ok = False
                if user is not None and not locked:
                    # Verify even for inactive accounts (timing), then fail.
                    password_ok = verify_password(user["password_hash"], password)
                else:
                    verify_against_dummy(password)
                if locked or user is None or not user["is_active"] or not password_ok:
                    self._audit(
                        cur, actor_id=None, event_type="login_failed", outcome="failure",
                        reason="locked_out" if locked else "invalid_credentials",
                        correlation_id=correlation_id, ip_hash=ip_hash,
                        email_hash=email_hash,
                    )
                    conn.commit()
                    raise InvalidCredentials(GENERIC_LOGIN_FAILURE)

                # Rotate: presenting an existing session revokes it (fixation defense).
                if presented_session_token:
                    cur.execute(
                        "update public.admin_sessions set revoked_at = %s,"
                        " revoked_reason = 'rotated_on_login'"
                        " where session_token_hash = %s and revoked_at is null",
                        (now, hash_token(presented_session_token)),
                    )

                raw_session = generate_token()
                raw_csrf = generate_token()
                absolute_expires = now + self._absolute
                cur.execute(
                    "insert into public.admin_sessions"
                    " (user_id, session_token_hash, csrf_token_hash, last_seen_at,"
                    "  idle_expires_at, absolute_expires_at, ip_hash, user_agent_hash)"
                    " values (%s,%s,%s,%s,%s,%s,%s,%s) returning id",
                    (user["id"], hash_token(raw_session), hash_token(raw_csrf),
                     now, now + self._idle, absolute_expires, ip_hash, ua_hash),
                )
                session_row = {"id": cur.fetchone()["id"], "csrf_token_hash": hash_token(raw_csrf)}
                cur.execute(
                    "update public.admin_users set last_login_at = %s, updated_at = now()"
                    " where id = %s",
                    (now, user["id"]),
                )
                if password_needs_rehash(user["password_hash"]):
                    cur.execute(
                        "update public.admin_users set password_hash = %s where id = %s",
                        (hash_password(password), user["id"]),
                    )
                actor = self._actor_for(cur, user, session_row)
                self._audit(
                    cur, actor_id=user["id"], event_type="login_success", outcome="success",
                    target_type="admin_user", target_id=user["id"],
                    correlation_id=correlation_id, ip_hash=ip_hash, email_hash=email_hash,
                )
                conn.commit()
                return raw_session, raw_csrf, actor

    def resolve_session(self, raw_token: str | None) -> Actor | None:
        """Validate an opaque session token; None when invalid/expired/revoked."""
        if not raw_token or len(raw_token) < 20 or len(raw_token) > 512:
            return None
        now = _now()
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select s.id as session_id, s.csrf_token_hash, s.user_id,"
                    " s.idle_expires_at, s.absolute_expires_at, s.revoked_at,"
                    " s.last_seen_at, u.email, u.display_name, u.is_active"
                    " from public.admin_sessions s"
                    " join public.admin_users u on u.id = s.user_id"
                    " where s.session_token_hash = %s",
                    (hash_token(raw_token),),
                )
                row = cur.fetchone()
                if row is None or row["revoked_at"] is not None or not row["is_active"]:
                    return None
                if now >= row["absolute_expires_at"] or now >= row["idle_expires_at"]:
                    cur.execute(
                        "update public.admin_sessions set revoked_at = %s,"
                        " revoked_reason = 'expired' where id = %s and revoked_at is null",
                        (now, row["session_id"]),
                    )
                    self._audit(
                        cur, actor_id=row["user_id"], event_type="session_expired",
                        outcome="failure", target_type="admin_session",
                        target_id=row["session_id"], reason="expired",
                    )
                    conn.commit()
                    return None
                # Sliding idle renewal (throttled to once a minute).
                if (now - row["last_seen_at"]).total_seconds() > 60:
                    cur.execute(
                        "update public.admin_sessions set last_seen_at = %s,"
                        " idle_expires_at = %s where id = %s",
                        (now, now + self._idle, row["session_id"]),
                    )
                    conn.commit()
                user = {"id": row["user_id"], "email": row["email"],
                        "display_name": row["display_name"]}
                session_row = {"id": row["session_id"], "csrf_token_hash": row["csrf_token_hash"]}
                return self._actor_for(cur, user, session_row)

    def verify_csrf(self, actor: Actor, raw_csrf: str | None) -> bool:
        if not raw_csrf or not actor.session_csrf_hash:
            return False
        return token_matches(raw_csrf, actor.session_csrf_hash)

    def rotate_csrf(self, actor: Actor) -> str:
        """Issue a fresh CSRF synchronizer token for the caller's session.

        Called by GET /auth/me so a restored browser session can obtain a
        current token without the stored hash ever being exposed.
        """
        raw_csrf = generate_token()
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "update public.admin_sessions set csrf_token_hash = %s where id = %s",
                    (hash_token(raw_csrf), actor.session_id),
                )
                conn.commit()
        actor.session_csrf_hash = hash_token(raw_csrf)
        return raw_csrf

    def logout(self, actor: Actor, *, ip_hash=None, correlation_id=None) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "update public.admin_sessions set revoked_at = now(),"
                    " revoked_reason = 'logout' where id = %s and revoked_at is null",
                    (actor.session_id,),
                )
                self._audit(
                    cur, actor_id=actor.user_id, event_type="logout", outcome="success",
                    target_type="admin_session", target_id=actor.session_id,
                    correlation_id=correlation_id, ip_hash=ip_hash,
                    email_hash=hash_token(actor.email),
                )
                conn.commit()

    def change_password(self, actor: Actor, current_password: str, new_password: str,
                        *, correlation_id=None) -> None:
        errors = validate_password(new_password, email=actor.email)
        if errors:
            raise ValidationFailed("; ".join(errors))
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select password_hash from public.admin_users where id = %s",
                    (actor.user_id,),
                )
                row = cur.fetchone()
                if row is None or not verify_password(row["password_hash"], current_password):
                    self._audit(
                        cur, actor_id=actor.user_id, event_type="password_change",
                        outcome="failure", target_type="admin_user",
                        target_id=actor.user_id, reason="current_password_mismatch",
                        correlation_id=correlation_id,
                    )
                    conn.commit()
                    raise InvalidCredentials(GENERIC_LOGIN_FAILURE)
                cur.execute(
                    "update public.admin_users set password_hash = %s,"
                    " password_changed_at = now(), updated_at = now() where id = %s",
                    (hash_password(new_password), actor.user_id),
                )
                self._revoke_user_sessions(
                    cur, actor.user_id, except_session_id=actor.session_id,
                    reason="password_changed",
                )
                self._audit(
                    cur, actor_id=actor.user_id, event_type="password_change",
                    outcome="success", target_type="admin_user", target_id=actor.user_id,
                    correlation_id=correlation_id, email_hash=hash_token(actor.email),
                )
                conn.commit()

    # -- invitations & resets ---------------------------------------------------

    def create_invitation(self, actor: Actor, email: str, role_names: list[str],
                          *, correlation_id=None) -> tuple[str, datetime]:
        email_norm = normalize_email(email)
        if "@" not in email_norm or len(email_norm) > 254:
            raise ValidationFailed("a valid email address is required")
        with self._connect() as conn:
            with conn.cursor() as cur:
                roles = self._validate_roles_exist(cur, role_names)
                cur.execute(
                    "select id from public.admin_users where lower(email) = %s", (email_norm,)
                )
                if cur.fetchone() is not None:
                    raise Conflict("an administrator with this email already exists")
                raw_token = generate_token()
                expires = _now() + self._invitation_ttl
                cur.execute(
                    "insert into public.admin_invitations"
                    " (email, token_hash, role_names, invited_by, expires_at)"
                    " values (%s,%s,%s,%s,%s) returning id",
                    (email_norm, hash_token(raw_token), json.dumps(roles), actor.user_id, expires),
                )
                invitation_id = cur.fetchone()["id"]
                self._audit(
                    cur, actor_id=actor.user_id, event_type="invitation_created",
                    outcome="success", target_type="admin_invitation", target_id=invitation_id,
                    reason=f"roles={','.join(roles)}", correlation_id=correlation_id,
                    email_hash=hash_token(email_norm),
                )
                conn.commit()
                return raw_token, expires

    def accept_invitation(self, raw_token: str, password: str, display_name: str | None,
                          *, correlation_id=None) -> Actor:
        errors = validate_password(password)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select id, email, role_names, expires_at, consumed_at, revoked_at"
                    " from public.admin_invitations where token_hash = %s",
                    (hash_token(raw_token or ""),),
                )
                inv = cur.fetchone()
                valid = (
                    inv is not None
                    and inv["consumed_at"] is None
                    and inv["revoked_at"] is None
                    and _now() < inv["expires_at"]
                )
                if not valid:
                    self._audit(
                        cur, actor_id=None, event_type="invitation_acceptance_failed",
                        outcome="failure", target_type="admin_invitation",
                        target_id=inv["id"] if inv else None, reason="invalid_or_expired",
                        correlation_id=correlation_id,
                    )
                    conn.commit()
                    raise InvalidToken(GENERIC_TOKEN_FAILURE)
                if errors:
                    raise ValidationFailed("; ".join(errors))
                cur.execute(
                    "select id from public.admin_users where lower(email) = %s", (inv["email"],)
                )
                if cur.fetchone() is not None:
                    raise InvalidToken(GENERIC_TOKEN_FAILURE)
                role_names = inv["role_names"]
                if isinstance(role_names, str):
                    role_names = json.loads(role_names)
                cur.execute(
                    "insert into public.admin_users (email, password_hash, display_name)"
                    " values (%s,%s,%s) returning id, email, display_name",
                    (inv["email"], hash_password(password), display_name),
                )
                user = cur.fetchone()
                for role_name in role_names:
                    cur.execute(
                        "insert into public.admin_user_roles (user_id, role_id, assigned_by)"
                        " select %s, r.id, nullif(%s::text,'')::uuid"
                        " from public.admin_roles r where r.name = %s",
                        (user["id"], str(inv.get("invited_by") or ""), role_name),
                    )
                cur.execute(
                    "update public.admin_invitations set consumed_at = now(), consumed_by = %s"
                    " where id = %s",
                    (user["id"], inv["id"]),
                )
                actor = self._actor_for(cur, {"id": user["id"], "email": user["email"],
                                              "display_name": user["display_name"]})
                self._audit(
                    cur, actor_id=user["id"], event_type="invitation_accepted",
                    outcome="success", target_type="admin_invitation", target_id=inv["id"],
                    reason="account_created", correlation_id=correlation_id,
                    email_hash=hash_token(inv["email"]),
                )
                conn.commit()
                return actor

    def create_password_reset(self, actor: Actor, target_user_id: str,
                              *, correlation_id=None) -> tuple[str, datetime]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select id, is_active from public.admin_users where id = %s",
                    (target_user_id,),
                )
                user = cur.fetchone()
                if user is None:
                    raise NotFound("administrator not found")
                if not user["is_active"]:
                    raise Conflict("administrator is deactivated")
                raw_token = generate_token()
                expires = _now() + self._reset_ttl
                cur.execute(
                    "insert into public.admin_password_reset_tokens"
                    " (user_id, token_hash, created_by, expires_at) values (%s,%s,%s,%s) returning id",
                    (user["id"], hash_token(raw_token), actor.user_id, expires),
                )
                token_id = cur.fetchone()["id"]
                self._audit(
                    cur, actor_id=actor.user_id, event_type="password_reset_created",
                    outcome="success", target_type="admin_user", target_id=user["id"],
                    reason=f"token={token_id}", correlation_id=correlation_id,
                )
                conn.commit()
                return raw_token, expires

    def accept_password_reset(self, raw_token: str, new_password: str,
                              *, correlation_id=None) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select t.id, t.user_id, t.expires_at, t.consumed_at, u.email, u.is_active"
                    " from public.admin_password_reset_tokens t"
                    " join public.admin_users u on u.id = t.user_id"
                    " where t.token_hash = %s",
                    (hash_token(raw_token or ""),),
                )
                row = cur.fetchone()
                valid = (
                    row is not None
                    and row["consumed_at"] is None
                    and row["is_active"]
                    and _now() < row["expires_at"]
                )
                if not valid:
                    self._audit(
                        cur, actor_id=None, event_type="password_reset_failed",
                        outcome="failure", target_type="admin_password_reset",
                        target_id=row["id"] if row else None, reason="invalid_or_expired",
                        correlation_id=correlation_id,
                    )
                    conn.commit()
                    raise InvalidToken(GENERIC_TOKEN_FAILURE)
                errors = validate_password(new_password, email=row["email"])
                if errors:
                    raise ValidationFailed("; ".join(errors))
                cur.execute(
                    "update public.admin_password_reset_tokens set consumed_at = now()"
                    " where id = %s",
                    (row["id"],),
                )
                cur.execute(
                    "update public.admin_users set password_hash = %s,"
                    " password_changed_at = now(), updated_at = now() where id = %s",
                    (hash_password(new_password), row["user_id"]),
                )
                self._revoke_user_sessions(cur, row["user_id"], reason="password_reset")
                self._audit(
                    cur, actor_id=row["user_id"], event_type="password_reset_accepted",
                    outcome="success", target_type="admin_user", target_id=row["user_id"],
                    correlation_id=correlation_id, email_hash=hash_token(row["email"]),
                )
                conn.commit()

    # -- administration ---------------------------------------------------------

    def list_users(self) -> list[dict]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select u.id, u.email, u.display_name, u.is_active, u.last_login_at,"
                    " u.created_at, coalesce(array_agg(r.name order by r.name)"
                    " filter (where r.name is not null), '{}') as roles"
                    " from public.admin_users u"
                    " left join public.admin_user_roles ur on ur.user_id = u.id"
                    " left join public.admin_roles r on r.id = ur.role_id"
                    " group by u.id order by u.created_at"
                )
                return [
                    {**row, "id": str(row["id"])} for row in cur.fetchall()
                ]

    def list_roles(self) -> list[dict]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select r.name as role, coalesce(array_agg(p.name order by p.name)"
                    " filter (where p.name is not null), '{}') as permissions"
                    " from public.admin_roles r"
                    " left join public.admin_role_permissions rp on rp.role_id = r.id"
                    " left join public.admin_permissions p on p.id = rp.permission_id"
                    " group by r.id, r.name order by r.name"
                )
                return cur.fetchall()

    def set_user_roles(self, actor: Actor, target_user_id: str, role_names: list[str],
                       *, correlation_id=None) -> None:
        if actor.user_id == str(target_user_id):
            raise Forbidden("administrators cannot modify their own roles")
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select id, is_active, email from public.admin_users where id = %s",
                    (target_user_id,),
                )
                target = cur.fetchone()
                if target is None:
                    raise NotFound("administrator not found")
                roles = self._validate_roles_exist(cur, role_names)
                if SUPER_ADMIN in roles and SUPER_ADMIN not in actor.roles:
                    raise Forbidden("only a Super Admin can grant the Super Admin role")
                cur.execute(
                    "select r.name from public.admin_user_roles ur"
                    " join public.admin_roles r on r.id = ur.role_id where ur.user_id = %s",
                    (target_user_id,),
                )
                current = {row["name"] for row in cur.fetchall()}
                if (SUPER_ADMIN in current and SUPER_ADMIN not in roles
                        and target["is_active"]
                        and self._active_super_admin_count(cur) <= 1):
                    raise Conflict("the last active Super Admin cannot be demoted")
                cur.execute(
                    "delete from public.admin_user_roles where user_id = %s", (target_user_id,)
                )
                for role_name in roles:
                    cur.execute(
                        "insert into public.admin_user_roles (user_id, role_id, assigned_by)"
                        " select %s, id, %s from public.admin_roles where name = %s",
                        (target_user_id, actor.user_id, role_name),
                    )
                self._audit(
                    cur, actor_id=actor.user_id, event_type="roles_changed",
                    outcome="success", target_type="admin_user", target_id=target_user_id,
                    reason=f"from={','.join(sorted(current))};to={','.join(roles)}",
                    correlation_id=correlation_id,
                )
                conn.commit()

    def deactivate_user(self, actor: Actor, target_user_id: str,
                        *, correlation_id=None) -> None:
        if actor.user_id == str(target_user_id):
            raise Forbidden("administrators cannot deactivate themselves")
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select id, is_active from public.admin_users where id = %s",
                    (target_user_id,),
                )
                target = cur.fetchone()
                if target is None:
                    raise NotFound("administrator not found")
                if not target["is_active"]:
                    raise Conflict("administrator is already deactivated")
                cur.execute(
                    "select exists(select 1 from public.admin_user_roles ur"
                    " join public.admin_roles r on r.id = ur.role_id"
                    " where ur.user_id = %s and r.name = %s) as is_super",
                    (target_user_id, SUPER_ADMIN),
                )
                if cur.fetchone()["is_super"] and self._active_super_admin_count(cur) <= 1:
                    raise Conflict("the last active Super Admin cannot be deactivated")
                cur.execute(
                    "update public.admin_users set is_active = false,"
                    " deactivated_at = now(), updated_at = now() where id = %s",
                    (target_user_id,),
                )
                revoked = self._revoke_user_sessions(cur, target_user_id, reason="deactivated")
                self._audit(
                    cur, actor_id=actor.user_id, event_type="user_deactivated",
                    outcome="success", target_type="admin_user", target_id=target_user_id,
                    reason=f"sessions_revoked={revoked}", correlation_id=correlation_id,
                )
                conn.commit()

    def deny_access_audit(self, actor: Actor, event_type: str, *, target_type=None,
                          target_id=None, correlation_id=None) -> None:
        """Record an unauthorized administrative attempt."""
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    self._audit(
                        cur, actor_id=actor.user_id, event_type=event_type,
                        outcome="denied", target_type=target_type, target_id=target_id,
                        correlation_id=correlation_id,
                    )
                    conn.commit()
        except Exception:
            pass

    def list_audit_logs(self, *, limit: int = 100, offset: int = 0,
                        event_type: str | None = None) -> list[dict]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select id, actor_id, event_type, outcome, target_type, target_id,"
                    " reason, correlation_id, created_at from public.admin_audit_logs"
                    " where (%s::text is null or event_type = %s::text)"
                    " order by created_at desc limit %s offset %s",
                    (event_type, event_type, max(1, min(limit, 500)), max(0, offset)),
                )
                return [
                    {**row, "id": str(row["id"]),
                     "actor_id": str(row["actor_id"]) if row["actor_id"] else None,
                     "correlation_id": str(row["correlation_id"]) if row["correlation_id"] else None}
                    for row in cur.fetchall()
                ]

    # -- bootstrap --------------------------------------------------------------

    def bootstrap_first_super_admin(self, email: str, password: str,
                                    display_name: str | None) -> str:
        """Create the first Super Admin. Refuses if one already exists."""
        email_norm = normalize_email(email)
        errors = validate_password(password, email=email_norm)
        if errors:
            raise ValidationFailed("; ".join(errors))
        with self._connect() as conn:
            with conn.cursor() as cur:
                if self._active_super_admin_count(cur) > 0:
                    raise Conflict("a Super Admin already exists; bootstrap refused")
                cur.execute(
                    "select id from public.admin_users where lower(email) = %s", (email_norm,)
                )
                if cur.fetchone() is not None:
                    raise Conflict("an administrator with this email already exists")
                cur.execute(
                    "insert into public.admin_users (email, password_hash, display_name)"
                    " values (%s,%s,%s) returning id",
                    (email_norm, hash_password(password), display_name),
                )
                user_id = cur.fetchone()["id"]
                cur.execute(
                    "insert into public.admin_user_roles (user_id, role_id, assigned_by)"
                    " select %s, id, %s from public.admin_roles where name = %s",
                    (user_id, user_id, SUPER_ADMIN),
                )
                self._audit(
                    cur, actor_id=user_id, event_type="bootstrap_super_admin_created",
                    outcome="success", target_type="admin_user", target_id=user_id,
                    email_hash=hash_token(email_norm),
                )
                conn.commit()
                return str(user_id)

