"""Medicine retrieval.

Delegates to MedicineRepository.search_published_with_identity: exact
published + verified matches first (generic/brand/ingredient names),
then — only when unambiguous — a single additional medicine reachable
through a manually accepted RxNorm identity mapping (Phase 2.7),
tagged with its identity provenance. RxNorm mappings are terminology
evidence only; clinical content in results still comes exclusively
from individually verified claims and their approved sources. With no
database configured, or a failed core query, the result is empty —
that empty result is the safe answer, and the response generator
says so plainly.
"""

from app.repositories.medicine_repository import MedicineRepository


class MedicineRetriever:
    def __init__(self, supabase_client=None):
        self._repository = MedicineRepository(supabase_client)

    def search(self, terms: list[str], jurisdiction: str | None = None) -> list[dict]:
        return self._repository.search_published_with_identity(terms, jurisdiction)
