"""Medicine retrieval.

Phase 1 behaviour: return only reviewed, published database records, and
return nothing when no database is configured or a query fails. The
database ships empty, so in practice this returns no results until
curated, source-backed records are published. That empty result is the
safe answer, and the response generator says so plainly.
"""

import logging

logger = logging.getLogger(__name__)


def _safe_like_term(term: str) -> str:
    # Strip LIKE wildcards so user text cannot widen the search.
    return term.replace("%", " ").replace("_", " ").strip().lower()


class MedicineRetriever:
    def __init__(self, supabase_client=None):
        self._client = supabase_client

    def search(self, terms: list[str]) -> list[dict]:
        if self._client is None:
            return []

        results: list[dict] = []
        for term in terms:
            safe_term = _safe_like_term(term)
            if len(safe_term) < 3:
                continue
            try:
                response = (
                    self._client.table("medicines")
                    .select("id,generic_name,normalized_name,description")
                    .eq("is_published", True)
                    .ilike("normalized_name", f"%{safe_term}%")
                    .limit(5)
                    .execute()
                )
                for row in response.data or []:
                    if row not in results:
                        results.append(row)
            except Exception as exc:  # fail closed: no unverified information
                logger.warning("Medicine retrieval failed: %s", type(exc).__name__)
                return []
        return results
