# MediMind AI

MediMind AI is an India-focused medical information and health education
assistant. Phase 1 is the foundation: a React chat frontend, a FastAPI
backend with safety-first placeholder responses, a Supabase PostgreSQL
schema with Row Level Security, and stub modules where custom NLP models
will plug in later. No paid AI API is used anywhere.

## Safety position

MediMind AI is an educational information assistant, not a doctor. It
must never diagnose, prescribe, invent dosages, or present unverified
medical claims as facts. Phase 1 enforces this in code:

- The safety engine escalates emergency symptoms (with 112, India's
  emergency number), blocks dosage requests, and redirects diagnosis and
  antibiotic questions to a qualified clinician or pharmacist.
- Medicine tables ship empty. Nothing is answered from invented data.
- Every API response carries a medical disclaimer.

## Quick start

Prerequisites: Python 3.11 or newer, Node.js 20 or newer.

### 1. Backend (FastAPI, port 8000)

```powershell
# Windows PowerShell, from the repository root
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt
uvicorn app.main:app --app-dir backend --reload --port 8000
```

```bash
# macOS / Linux
python3 -m venv .venv
source .venv/bin/activate
pip install -r backend/requirements.txt
uvicorn app.main:app --app-dir backend --reload --port 8000
```

Check it: open http://127.0.0.1:8000/health or read http://127.0.0.1:8000/docs.

### 2. Frontend (Vite, port 5173)

```powershell
cd frontend
npm install
npm run dev
```

Open http://127.0.0.1:5173. The header shows whether the backend is
reachable. Send a message to get a Phase 1 placeholder reply, try the
dosage question to see the safety refusal, or clear the conversation.

### 3. Tests

```bash
python -m pytest backend/tests -v
cd frontend && npm run build
```

## Supabase setup

The app runs with no database configured (chat storage is skipped and
/health reports `not_configured`). To connect a real Supabase project:

1. Create a project at https://supabase.com.
2. Apply the migrations in order. Either paste each file in
   `supabase/migrations/` into the SQL Editor (Dashboard, then SQL
   Editor), or use the Supabase CLI from the repository root:

   ```bash
   supabase link --project-ref <your-project-ref>
   supabase db push
   ```

   Legacy files-to-run order: `20261211170000_phase1_schema.sql`, then
   `20261211170100_seed_safety_rules.sql`. The second file seeds only
   operational safety rules (assistant behaviour), no medicine facts.
3. Copy `.env.example` to `.env` at the repository root and fill in the
   values from Project Settings, then API:
   - `SUPABASE_URL`: project URL.
   - `SUPABASE_ANON_KEY`: anon public key (safe in the browser; RLS
     restricts what it can read).
   - `SUPABASE_SERVICE_ROLE_KEY`: service role secret. Backend only.
     It bypasses RLS, so it must never appear in frontend code or any
     `VITE_` variable. Vite only exposes `VITE_`-prefixed variables.
   - `DATABASE_URL`: Postgres connection string (Settings, Database).
4. Restart the backend. `/health` should report database status `ok`.

Security rules baked into the schema:

- Row Level Security is enabled on every table.
- Reference tables (medicines, brands, ingredients, sources) are
  readable by anon/authenticated clients only for published, verified
  rows, and writable only by the service role.
- Chat tables are readable/writable by authenticated users only for
  their own sessions. The anonymous Phase 1 demo writes chat rows
  through the backend with the service key; the anon key gets no
  direct chat access.
- `.env` is gitignored. Only placeholder values live in `.env.example`.

## API

| Endpoint | Description |
| --- | --- |
| `GET /health` | App status and credential-free database status |
| `GET /api/info` | Product name, version, disclaimer, endpoint list |
| `POST /api/chat` | Chat. Body: `{"message": "...", "session_id": null, "anonymous_id": null}` |

Example:

```bash
curl -X POST http://127.0.0.1:8000/api/chat \
  -H "Content-Type: application/json" \
  -d '{"message": "What dosage should I take?"}'
```

The reply includes `intent`, `entities`, `safety_flags`, `disclaimer`,
and `emergency_notice` (set only for emergency escalations). No response
ever contains keys, connection strings, or database internals.

## Project structure

```text
backend/
  app/
    main.py            FastAPI app: /health, /api/info, /api/chat
    config.py          Environment-only settings (server side)
    db.py              Supabase client + SQLAlchemy health check
    schemas.py         Pydantic request/response models
    services/chat_service.py  Chat pipeline orchestration
    ai/
      intent_classifier.py    Phase 1 rules; sklearn model later
      entity_extractor.py     Surface-form extraction only
      medicine_retriever.py   Published-records-only lookup
      safety_engine.py        Emergency/dosage/diagnosis guardrails
      response_generator.py   Safe Phase 1 template replies
  tests/               API, safety, and schema-contract tests
frontend/              React + TypeScript + Vite + Tailwind CSS v4
supabase/migrations/   PostgreSQL schema, RLS policies, safety-rule seed
docs/                  Architecture and roadmap
PRODUCT.md             Product context and direction contract
DESIGN.md              Design tokens and layout rationale
```

## Limitations (Phase 1)

- Chat replies are placeholders. The medicine database is empty by
  design, so medicine questions are answered honestly with "no verified
  records yet" rather than invented facts.
- Intent and entity components are rule-based stand-ins with the same
  interfaces the trained scikit-learn models will use later.
- Login is not required. Supabase Auth is prepared for in the schema
  (own-data RLS policies) but the UI is an anonymous demo.
- The live Supabase connection was verified in code paths and schema
  tests; applying migrations requires your own project credentials.

## Next steps

See `docs/phase-1-roadmap.md`: curated source-backed medicine data,
custom NLP training with clinician-reviewed data, Supabase Auth and
chat history, then safety evaluation before any public launch.
Architecture details live in `docs/architecture.md`. The Phase 2.1
verified medicine database (schema, sources, ingestion, review workflow)
is documented in `docs/medicine-database.md`.
