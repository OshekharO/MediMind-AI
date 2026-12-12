"""Phase 4.7 cryptographic primitives for admin authentication.

- Passwords: Argon2id (argon2-cffi `PasswordHasher`, explicit Type.ID).
  Plaintext passwords are never stored or logged.
- Session ids, CSRF tokens, invitation tokens and reset tokens: opaque
  `secrets` values; only SHA-256 hashes are stored in PostgreSQL.
  SHA-256 is appropriate here (not for passwords) because the tokens are
  high-entropy random values, so lookup-by-hash is safe and fast.
- No custom cryptographic algorithms are implemented anywhere here.
"""

import hashlib
import hmac
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from argon2.low_level import Type

# OWASP-recommended Argon2id parameters (also argon2-cffi defaults).
_HASHER = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=4,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 128

_BLOCKLIST = {
    "password1234",
    "password12345",
    "admin123456",
    "administrator",
    "medimind123",
    "changeme1234",
    "letmein12345",
}

_dummy_hash: str | None = None


def hash_password(password: str) -> str:
    return _HASHER.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return bool(_HASHER.verify(password_hash, password))
    except (VerifyMismatchError, InvalidHashError):
        return False


def password_needs_rehash(password_hash: str) -> bool:
    try:
        return _HASHER.check_needs_rehash(password_hash)
    except InvalidHashError:
        return True


def get_dummy_hash() -> str:
    """Hash of a random throwaway password, generated once per process.

    Used to equalize login timing when the account does not exist (or is
    locked/inactive), so responses do not reveal account existence.
    """
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = _HASHER.hash(secrets.token_urlsafe(32))
    return _dummy_hash


def verify_against_dummy(password: str) -> None:
    try:
        _HASHER.verify(get_dummy_hash(), password)
    except (VerifyMismatchError, InvalidHashError):
        pass


def validate_password(password: str, email: str | None = None) -> list[str]:
    """Return policy violations (empty list = acceptable)."""
    errors: list[str] = []
    if len(password) < MIN_PASSWORD_LENGTH:
        errors.append(f"password must be at least {MIN_PASSWORD_LENGTH} characters long")
    if len(password) > MAX_PASSWORD_LENGTH:
        errors.append(f"password must be at most {MAX_PASSWORD_LENGTH} characters long")
    if not any(c.isalpha() for c in password):
        errors.append("password must contain at least one letter")
    if not any(c.isdigit() for c in password):
        errors.append("password must contain at least one digit")
    lowered = password.lower()
    if lowered in _BLOCKLIST:
        errors.append("password is too common")
    if email:
        local = email.split("@", 1)[0].strip().lower()
        if local and lowered == local:
            errors.append("password must not match the account email")
    return errors


def generate_token() -> str:
    """Opaque cryptographically random token (43 url-safe characters)."""
    return secrets.token_urlsafe(32)


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def hash_fingerprint(value: str | None) -> str | None:
    """SHA-256 of a low-sensitivity fingerprint (IP / user-agent) for audit."""
    if not value:
        return None
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def token_matches(raw_token: str, stored_hash: str) -> bool:
    return hmac.compare_digest(hash_token(raw_token), stored_hash)
