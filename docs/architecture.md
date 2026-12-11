# MediMind AI architecture

Status: Phase 1 foundation. This document describes what exists now and
the contracts later phases must keep.

## System drawing

```text
Browser (React + Vite, frontend/)
  |
  |  POST /api/chat            GET /health (status pill)
  v
FastAPI backend (backend/app/main.py)
  |
  +-- services/chat_service.py ........ pipeline orchestration
  |     +-- ai/intent_classifier.py ... rule-based now, sklearn later
  |     +-- ai/entity_extractor.py .... quoted/capitalised terms only
  |     +-- ai/safety_engine.py ....... runs on input AND output
  |     +-- ai/medicine_retriever.py .. published records only
  |     +-- ai/response_generator.py .. safe templates now
  |
  +-- db.py ........................... server-side data access
        |
        +-- Supabase client (service role, server only)
        +-- SQLAlchemy (DATABASE_URL health check)
        v
Supabase PostgreSQL (RLS on every table)
```

## Chat request lifecycle

1. `POST /api/chat` validates the body with Pydantic (`ChatRequest`):
   message trimmed, non-empty, at most 4000 characters.
2. Intent classification returns a label (`greeting`, `medicine_info`,
   `dosage_query`, `diagnosis_query`, `antibiotic_query`, `emergency`,
   `general`) with a confidence score.
3. Entity extraction collects quoted terms and capitalised phrases.
   `medicine_candidates` is explicitly empty in Phase 1 because no
   reviewed formulary exists yet.
4. The safety engine assesses the user text:
   - emergency symptoms or self-harm language: `escalate`
   - dosage request: `block`
   - diagnosis or antibiotic request: `warn`
   - otherwise: `allow`
   Retrieval runs only on `allow` for `medicine_info` intent.
5. The response generator drafts a reply from safe templates. It
   receives the safety assessment first, so refusals and escalations
   take priority over content.
6. The safety engine assesses the drafted reply. Dosage-style
   instructional language (`500 mg twice per day`, `you should take`)
   triggers replacement with a fixed safe fallback.
7. The turn is stored best-effort (session row, user message,
   assistant message, `last_message_at`) when a database is configured.
   Storage failure never breaks the reply.
8. The response carries `session_id`, `reply`, `intent`, `entities`,
   `safety_flags`, `disclaimer`, `emergency_notice`, `is_placeholder`.

## AI module contracts

Each module is independent and replaceable. Callers depend only on the
signatures below.

| Module | Phase 1 | Later replacement |
| --- | --- | --- |
| `intent_classifier.classify(text) -> Intent(label, confidence)` | Keyword rules | scikit-learn pipeline (TF-IDF + logistic regression) trained on reviewed labelled sentences; same return type |
| `entity_extractor.extract(text) -> ExtractedEntities` | Quoted terms, capitalised phrases | Token-classification or dictionary matching against the published formulary; same return type |
| `medicine_retriever.MedicineRetriever.search(terms) -> list[dict]` | Published Supabase rows only; `[]` when unconfigured or on error (fail closed) | Ranking over trigram/Fuzzy matches plus source verification state |
| `safety_engine.assess_user_text / assess_assistant_text` | Regex rules mirroring `safety_rules` table | Rules stay authoritative; ML may add flags, never remove them |
| `response_generator.generate_response(...)` | Templates, `is_placeholder=True` | Retrieval-grounded generation constrained to verified source text, still behind the safety engine |

No commercial LLM API is used or required. Networking from the backend
goes only to Supabase.

## Database schema

All tables live in `public`, use UUID primary keys, `created_at` /
`updated_at` timestamps, and an `updated_at` trigger. Migrations are in
`supabase/migrations/` and apply in filename order.

| Table | Purpose | Key constraints |
| --- | --- | --- |
| `medicines` | Generic medicines (empty in Phase 1) | Unique lowercase `normalized_name`, trigram index on `generic_name`, `is_published` default false |
| `ingredients` | Active ingredients | Unique lowercase `normalized_name`, `is_published` default false |
| `medicine_ingredients` | Medicine to ingredient join | Composite PK, cascade deletes, free-text `strength_text` (source-verified only, never inferred) |
| `medicine_brands` | Marketed brands per generic | Unique `(medicine_id, normalized_brand_name)`, `country_code` default `IN` |
| `medicine_sources` | Provenance for facts | Must reference a medicine or ingredient, `source_type` allow-list, `verified_at` requires `is_verified` |
| `safety_rules` | Operational assistant-behaviour rules | Unique `rule_key`, severity/action allow-lists; seeded with 4 behaviour rules, no medical facts |
| `chat_sessions` | Conversations | Optional `user_id` (FK to `auth.users` added when that schema exists), optional `anonymous_id` for the Phase 1 demo |
| `chat_messages` | Turns within a session | `role` allow-list, non-blank content, `entities` object JSONB, `safety_flags` array JSONB, index on `(session_id, created_at)` |

### Row Level Security model

RLS is enabled on all eight tables.

- Reference tables: `anon`/`authenticated` may `SELECT` only published
  medicines/ingredients, their published joins and brands, verified
  sources of published records, and active safety rules. No write
  policies exist for those roles, so writes require the service role.
- Chat tables: `authenticated` users may access only rows tied to
  `auth.uid()`. Messages additionally inherit ownership through their
  session. Anonymous demo traffic goes through the backend, which uses
  the service role server-side; the anon key has no chat access.
- Table privileges mirror the policies: read-only grants on reference
  tables for anon/authenticated, own-data grants on chat tables for
  authenticated, full grants for `service_role`.

## Authentication plan (prepared, not enforced)

Phase 1 runs without login so the demo is public. The schema already
supports Supabase Auth: `chat_sessions.user_id` links to `auth.users`
and own-data policies are live. When login ships:

1. Frontend uses the anon key plus the user's session token (public by
   design, protected by RLS). The service role key never reaches the
   browser.
2. `session_id` ownership checks move into RLS as written; the backend
   keeps using the service role only for anonymous storage and
   moderation contexts, with explicit ownership checks in code.

## Frontend notes

- Design: solid teal and deep navy on white (the requested healthcare
  palette), system sans stack, no gradients or glass effects. Radius
  and shadow are reserved for the chat card so shape and elevation
  signal interactivity. Rationale is recorded in `frontend/src/index.css`.
- States: empty (suggested prompts), loading (typing indicator),
  error (banner with working Retry), and header backend status from
  `GET /health`. Clear conversation resets messages and session id.
- Accessibility: labelled input, `role="log"` live region, visible
  focus outlines, 44px minimum targets, reduced-motion support, and a
  disclaimer that is visible before the first message, not hidden in a
  modal.
- API base URL comes from `VITE_API_BASE_URL` (default
  `http://127.0.0.1:8000`). The Vite config reads the shared repository
  root `.env`; only `VITE_`-prefixed values can reach the browser.

## Configuration and secrets

All secrets are environment variables read by `backend/app/config.py`:
`SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`,
`DATABASE_URL`, `CORS_ORIGINS`. `/health` reports only booleans and
status strings (plus exception type names on failure), never values.
`.env` is gitignored; `.env.example` contains placeholders only.
