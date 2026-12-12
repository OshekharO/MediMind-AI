"""Medicine retrieval.

Phase 2 behaviour: delegate to MedicineRepository, which returns only
published + verified records (matching generic name, brand, ingredient,
strength, dosage form, or route) enriched with verified, source-attributed
claims, and returns nothing when no database is configured or a core
query fails. The database ships empty, so in practice this returns no
results until curated, source-backed records are published through the
ingestion and review workflow. That empty result is the safe answer, and
the response generator says so plainly.
"""

from app.repositories.medicine_repository import MedicineRepository


class MedicineRetriever:
    def __init__(self, supabase_client=None):
        self._repository = MedicineRepository(supabase_client)

    def search(self, terms: list[str]) -> list[dict]:
        return self._repository.search_published(terms)
