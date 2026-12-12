# Phase 4.8 — API and permissions

All endpoints are under `/api/admin`, require a validated Phase 4.7 session
(except none — every Phase 4.8 endpoint is authenticated), and are denied by
default. Actor identity always comes from the session.

## Endpoints

| Method & path | Permission | CSRF | Purpose |
|---|---|---|---|
| `GET /api/admin/review/summary` | `records.view` | — | Live counts: items by type, decided/pending, conflict tiers, blocker sources |
| `GET /api/admin/review/items?type=&status=&priority=&q=&limit=&offset=` | `records.view` | — | Paginated/filterable/searchable item list with latest-decision status and version |
| `GET /api/admin/review/items/{item_id}` | `records.view` | — | Full item detail incl. payload, latest decision, history (metadata for store-scoped roles) |
| `GET /api/admin/review/items/{item_id}/evidence` | `evidence.view` | — | Stored evidence metadata only; SHA status vs preserved document |
| `POST /api/admin/review/items/{item_id}/decision` | `review.identity.decide` | yes | Append a decision (transactional, audited, idempotent, version-checked) |
| `GET /api/admin/review/history?limit=&item_id=` | `audit.view` **or** `review.identity.decide` | — | Append-only decision history (also in Phase 4.7 audit log as `review_decision`) |
| `GET /api/admin/review/qa` | `records.view` | — | Automated evidence QA (read-only; not human approval) |
| `POST /api/admin/review/apply-preview` | `review.identity.decide` | yes | Read-only in-memory preview via Phase 4.6 `apply_approved`; never writes |
| `GET /api/admin/sources` | `records.view` | — | Phase 4.2 source registry definitions (read-only) |

Response/error conventions: success JSON from the service layer; `401` for
missing/expired session (generic), `403` for permission/CSRF/Origin
failures, `404` for unknown items, `409` for `version_conflict` /
`idempotency_conflict`, `422` for validation failures (decision vocabulary,
blank reason, bad types). Error bodies contain no SQL, DSNs, or stack
traces. List endpoints clamp `limit` to 1–200 and `offset` ≥ 0.

## Permission matrix (Phase 4.7 roles)

| Role | summary/list/detail | evidence | decision | history | QA | apply-preview | sources |
|---|---|---|---|---|---|---|---|
| Super Admin | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Data Reviewer | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Clinical Reviewer | ✓ | ✓ | ✗ (403) | ✗ (403) | ✓ | ✗ (403) | ✓ |
| Publisher | ✓ | ✓ | ✗ (403) | ✗ (403) | ✓ | ✗ (403) | ✓ |
| Auditor | ✓ | ✓ | ✗ (403) | ✓ (`audit.view`) | ✓ | ✗ (403) | ✓ |
| Anonymous | 401 | 401 | 401 | 401 | 401 | 401 | 401 |

Note: maintainer foresight — the Phase 4.7 permission names are
`records.view`, `evidence.view`, `review.identity.decide`,
`review.claims.verify`, `review.publish`, `audit.view`. Phase 4.8 uses only
those already seeded; no new permissions were invented, so no permission
migration was needed.

## Request contract (decision)

```json
POST /api/admin/review/items/PROP-001/decision
Headers: Cookie: mm_admin_session=…; X-CSRF-Token: …; Idempotency-Key: <uuid> (optional header; body field also accepted)
Body: { "decision": "approve", "reason": "…", "expected_version": 0, "idempotency_key": "…" }
```

There is deliberately no `reviewer`/`user_id` field. Extra fields are
ignored by the schema. `expected_version` must equal the item's current
decision count.

## Frontend mapping

`frontend/src/admin/api.ts` exposes typed clients for every endpoint above.
The dashboard hides navigation by `me.permissions`; a 403 from any endpoint
renders a permission notice (backend stays authoritative). The CSRF token
lives in memory only and is sent as `X-CSRF-Token` on POSTs.
