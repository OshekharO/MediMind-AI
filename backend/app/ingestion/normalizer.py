"""Field normalization for ingestion.

Normalization is deterministic and conservative: it lowercases, strips
punctuation, and collapses whitespace for identity/search keys, and
canonicalizes simple strength strings such as "500 MG" / "500mg" to
"500 mg". It never infers doses or alters clinical meaning; the original
source text is preserved verbatim in the database alongside these keys.
"""

import re

_WHITESPACE_RE = re.compile(r"\s+")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_STRENGTH_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([a-zA-Z/%]*)\s*$")


def normalize_name(value: str) -> str:
    """Canonical search/identity key for a medicine, brand, or ingredient."""
    lowered = value.strip().lower()
    spaced = _NON_ALNUM_RE.sub(" ", lowered)
    return _WHITESPACE_RE.sub(" ", spaced).strip()


def normalize_key(value: str | None) -> str:
    """Identity-key form of an optional field; missing becomes ''."""
    if value is None:
        return ""
    return normalize_name(value)


def normalize_strength_text(value: str | None) -> str | None:
    """Canonical display form for a label strength, or None when absent."""
    if value is None:
        return None
    match = _STRENGTH_RE.match(value.strip())
    if match and match.group(2):
        return f"{match.group(1)} {match.group(2).lower()}"
    cleaned = _WHITESPACE_RE.sub(" ", value.strip())
    return cleaned or None


def strength_key(value: str | None) -> str:
    # Preserve meaningful characters (``%``, decimal points) that
    # normalize_name would strip: "5 %" and "5" are different strengths and
    # must not collapse into one identity.
    canonical = normalize_strength_text(value)
    if canonical is None:
        return ""
    return _WHITESPACE_RE.sub(" ", canonical.lower()).strip()


def normalize_claim_text(value: str) -> str:
    """Comparison key for claim-text conflict detection.

    Only case and whitespace are normalized. Punctuation is preserved, so
    meaningful differences such as "5%" vs "5", "1.5 mg" vs "15 mg", or a
    dropped negation remain visible as conflicts instead of being hidden.
    """
    return _WHITESPACE_RE.sub(" ", value.strip().casefold()).strip()
