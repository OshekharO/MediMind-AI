"""Phase 4.21: controlled multi-jurisdiction acquisition evaluation.

Pure, fail-closed decisions about whether a document from a registered
source may be *acquired* (downloaded/stored) or *extracted* under the
recorded licence scope for that source. This module performs no network
fetching and grants nothing by itself: it checks the registry's usage
classification, the latest recorded licence decision for the exact scope
requested, and jurisdiction honesty (document jurisdiction is the
registry's, never rewritten to the caller's market).

Governance exclusions in the registry (`usage == excluded`, currently
`cdsco_sugam_web` and `mohfw_stg`) block acquisition unconditionally.
Manual-only sources (CDSCO manual submissions) may only be acquired via
the manual path with per-submission attestation.

Document-identity helpers (`ema_product_information_identity`,
`dailymed_document_identity`) describe the metadata that must be captured
for a document to be acquired at all; missing identity is recorded as a
blocker, never filled in by guessing. Not every EMA product page has a
downloadable SmPC: acquisition of an EU product-information document
requires the exact SmPC document identity (product, document type,
version/date, canonical URL) supplied by the operator.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.ingestion.normalizer import normalize_name
from app.ingestion.source_registry import (
    USAGE_EXCLUDED,
    USAGE_MANUAL_ONLY,
    USAGE_PERMISSION_REQUIRED,
    USAGE_SUPPORTED,
    get_source,
)

# Phase 4.23 salt-form classifier. Exact normalized equality stays the
# only auto-association rule; a name that differs only by trailing
# salt/hydrate tokens is reported as `salt_variant` for human review and
# is NEVER attached automatically. The original SPL expression is always
# preserved verbatim in the result.
SALT_SUFFIX_TOKENS = frozenset({
    "hydrochloride", "dihydrochloride", "trihydrochloride", "hydrobromide",
    "dihydrobromide", "hydroiodide", "sulfate", "sulphate", "bisulfate",
    "bisulphate", "phosphate", "diphosphate", "acetate", "maleate",
    "fumarate", "tartrate", "bitartrate", "succinate", "hemisuccinate",
    "mesylate", "besylate", "tosylate", "esylate", "edisylate",
    "napsylate", "isethionate", "citrate", "lactate", "gluconate",
    "benzoate", "salicylate", "pamoate", "stearate", "palmitate",
    "valerate", "propionate", "enanthate", "cypionate", "undecanoate",
    "undecylenate", "decanoate", "bicarbonate", "carbonate", "hydroxide",
    "oxide", "nitrate", "sodium", "potassium", "calcium", "magnesium",
    "zinc", "tromethamine", "meglumine", "lysine", "arginine", "choline",
    "trihydrate", "dihydrate", "monohydrate", "hemihydrate", "hydrate",
    "anhydrous", "sesquihydrate", "pentahydrate",
})

MATCH_EXACT = "exact"
MATCH_SALT_VARIANT = "salt_variant"
MATCH_NONE = "no_match"


@dataclass(frozen=True)
class IngredientMatch:
    """Classifier result; `spl_ingredient_name` is the original preserved."""

    classification: str  # exact | salt_variant | no_match
    spl_ingredient_name: str
    matched_candidate: str | None = None
    salt_tokens: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {
            "classification": self.classification,
            "spl_ingredient_name": self.spl_ingredient_name,
            "matched_candidate": self.matched_candidate,
            "salt_tokens": list(self.salt_tokens),
        }


def _strip_salt_suffixes(normalized: str) -> tuple[str, tuple[str, ...]]:
    tokens = normalized.split()
    stripped: list[str] = []
    while len(tokens) > 1 and tokens[-1] in SALT_SUFFIX_TOKENS:
        stripped.append(tokens.pop())
    return " ".join(tokens), tuple(reversed(stripped))


def classify_ingredient_match(spl_ingredient_name: str | None,
                              candidate_normalized_names) -> IngredientMatch:
    """Classify an SPL ingredient name against staged candidates.

    `exact`: normalized forms are identical.
    `salt_variant`: forms differ only by trailing salt/hydrate tokens on
    either side (e.g. SPL 'cetirizine hydrochloride' vs candidate
    'cetirizine'; 'atorvastatin calcium trihydrate' vs 'atorvastatin').
    Human review must decide equivalence; nothing auto-attaches.
    `no_match`: anything else.
    """
    original = (spl_ingredient_name or "").strip()
    if not original:
        return IngredientMatch(MATCH_NONE, original)
    target = normalize_name(original)
    candidates = [str(c) for c in candidate_normalized_names if str(c).strip()]
    for candidate in candidates:
        if target == normalize_name(candidate):
            return IngredientMatch(MATCH_EXACT, original, candidate, ())
    base, salt_tokens = _strip_salt_suffixes(target)
    for candidate in candidates:
        cand_norm = normalize_name(candidate)
        cand_base, cand_salt = _strip_salt_suffixes(cand_norm)
        if base == cand_norm or target == cand_base or base == cand_base:
            tokens = salt_tokens or cand_salt
            return IngredientMatch(MATCH_SALT_VARIANT, original, candidate, tokens)
    return IngredientMatch(MATCH_NONE, original)


def ingredient_identity_match(spl_ingredient_name: str | None,
                              candidate_normalized_names) -> bool:
    """Strict identity association for acquired documents (Phase 4.22).

    Matches only on exact normalized ingredient-name equality. Salt forms
    (e.g. SPL 'CETIRIZINE HYDROCHLORIDE' vs staged 'cetirizine') deliberately
    do NOT match: salt stripping would be inference, so such documents stay
    unresolved acquisition candidates until a reviewer decides. Use
    `classify_ingredient_match` when the salt-variant distinction itself
    must be recorded for that reviewer.
    """
    return classify_ingredient_match(
        spl_ingredient_name, candidate_normalized_names
    ).classification == MATCH_EXACT


ACQUISITION_SCOPES = ("store", "extract")

# DailyMed SPL source id/jurisdiction (Phase 4.23: registered in the code
# registry and DB `sources` like every other source; the former
# acquisition bypass was removed so store/extract require recorded
# licence decisions exactly like permission-required sources).
DAILYMED_SOURCE_ID = "dailymed_spl"
DAILYMED_JURISDICTION = "US"


@dataclass(frozen=True)
class AcquisitionDecision:
    allowed: bool
    source_id: str
    jurisdiction: str | None
    scope: str
    manual_only: bool = False
    blockers: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict:
        return {
            "allowed": self.allowed,
            "source_id": self.source_id,
            "jurisdiction": self.jurisdiction,
            "scope": self.scope,
            "manual_only": self.manual_only,
            "blockers": list(self.blockers),
        }


def evaluate_acquisition(
    source_id: str,
    *,
    scope: str = "store",
    latest_licence_decision: str | None = None,
    document_jurisdiction: str | None = None,
) -> AcquisitionDecision:
    """Decide whether acquiring/extracting from `source_id` is allowed.

    `latest_licence_decision` is the exact latest recorded decision for
    (source_id, scope): only the literal value ``permitted`` satisfies a
    permission-required source, mirroring the staging gate. Foreign
    evidence keeps its registry jurisdiction; a caller-supplied
    `document_jurisdiction` that differs is a blocker, not a rewrite.
    """
    if scope not in ACQUISITION_SCOPES:
        return AcquisitionDecision(
            False, source_id, None, scope,
            blockers=(f"scope_blocked:{scope}",),
        )
    try:
        definition = get_source(source_id)
    except KeyError:
        return AcquisitionDecision(
            False, source_id, None, scope,
            blockers=("source_not_registered",),
        )
    jurisdiction = definition.jurisdiction
    blockers = []
    if document_jurisdiction is not None and document_jurisdiction != jurisdiction:
        blockers.append("jurisdiction_mismatch")
    manual_only = definition.usage == USAGE_MANUAL_ONLY
    if definition.usage == USAGE_EXCLUDED:
        blockers.append("source_excluded")
    elif definition.usage == USAGE_PERMISSION_REQUIRED:
        if latest_licence_decision != "permitted":
            blockers.append("licence_not_permitted")
    elif definition.usage == USAGE_MANUAL_ONLY:
        if latest_licence_decision is not None and latest_licence_decision != "permitted":
            blockers.append("licence_not_permitted")
    elif definition.usage != USAGE_SUPPORTED:
        blockers.append("source_usage_unknown")
    return AcquisitionDecision(
        not blockers, source_id, jurisdiction, scope,
        manual_only=manual_only, blockers=tuple(blockers),
    )


def ema_product_information_identity(
    *, product_name: str | None, document_type: str | None,
    version: str | None, source_url: str | None,
) -> tuple[dict, tuple[str, ...]]:
    """Validate the exact SmPC/product-information identity for EU docs.

    Returns (identity, blockers). An EMA product page alone is not a
    document: without the SmPC document type, version/date and canonical
    https URL, acquisition is blocked and honestly recorded as such.
    """
    identity = {
        "product_name": (product_name or "").strip() or None,
        "document_type": (document_type or "").strip() or None,
        "version": (version or "").strip() or None,
        "source_url": (source_url or "").strip() or None,
        "jurisdiction": "EU",
    }
    blockers = []
    if not identity["product_name"]:
        blockers.append("ema_product_unidentified")
    if (identity["document_type"] or "").lower() != "smpc":
        blockers.append("ema_document_not_smpc")
    if not identity["version"]:
        blockers.append("ema_document_version_unknown")
    if not (identity["source_url"] or "").startswith("https://"):
        blockers.append("ema_document_url_not_https")
    return identity, tuple(blockers)


def dailymed_document_identity(
    *, setid: str | None, version: str | None, effective_at: str | None,
    source_url: str | None,
) -> tuple[dict, tuple[str, ...]]:
    """Validate DailyMed SPL document identity (setid/version/effective)."""
    identity = {
        "setid": (setid or "").strip() or None,
        "version": (version or "").strip() or None,
        "effective_at": (effective_at or "").strip() or None,
        "source_url": (source_url or "").strip() or None,
        "jurisdiction": DAILYMED_JURISDICTION,
    }
    blockers = []
    if not identity["setid"]:
        blockers.append("dailymed_setid_unknown")
    if not identity["version"]:
        blockers.append("dailymed_version_unknown")
    if not identity["effective_at"]:
        blockers.append("dailymed_effective_date_unknown")
    if not (identity["source_url"] or "").startswith("https://"):
        blockers.append("dailymed_document_url_not_https")
    return identity, tuple(blockers)
