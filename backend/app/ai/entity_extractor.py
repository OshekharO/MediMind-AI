"""Entity extraction.

Phase 1 extracts only surface forms it can observe directly (quoted terms
and capitalised phrases). It does not claim to recognise medicine names,
because no reviewed formulary exists yet. A named-entity model trained on
reviewed data can replace this later behind the same interface.
"""

import re
from dataclasses import dataclass, field

_QUOTED_RE = re.compile(r"""["']([^"']{2,60})["']""")
_CAPITALISED_RE = re.compile(r"\b[A-Z][A-Za-z]{2,}(?:\s+[A-Z][A-Za-z]{2,})?\b")

# Capitalised words that are sentence furniture, not entities.
_STOP_PHRASES = {"I", "What", "How", "Can", "Do", "Should", "Please", "Tell", "Is", "Are"}


@dataclass(frozen=True)
class ExtractedEntities:
    quoted_terms: list[str] = field(default_factory=list)
    capitalised_phrases: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "quoted_terms": self.quoted_terms,
            "capitalised_phrases": self.capitalised_phrases,
            # Explicitly empty in Phase 1: no curated medicine list exists,
            # so nothing is presented as a recognised medicine.
            "medicine_candidates": [],
        }

    def search_terms(self) -> list[str]:
        seen: list[str] = []
        for term in self.quoted_terms + self.capitalised_phrases:
            if term not in seen:
                seen.append(term)
        return seen


def extract(text: str) -> ExtractedEntities:
    quoted = [match.strip() for match in _QUOTED_RE.findall(text) if match.strip()]
    capitalised = [
        phrase
        for phrase in _CAPITALISED_RE.findall(text)
        if phrase not in _STOP_PHRASES
    ]
    return ExtractedEntities(quoted_terms=quoted, capitalised_phrases=capitalised)
