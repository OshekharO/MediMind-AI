# MediMind AI phase roadmap

## Phase 1: Foundation (this branch, `phase-1-foundation`)

Delivered:

- React + TypeScript + Vite frontend with Tailwind CSS: homepage scope
  panel, chat interface, loading and error states, clear conversation,
  persistent medical disclaimer, mobile layout.
- FastAPI backend: `GET /health`, `GET /api/info`, `POST /api/chat`
  with Pydantic validation and a modular service layer.
- Supabase PostgreSQL migrations: 8 tables, indexes, constraints,
  updated-at triggers, RLS enabled on every table, least-privilege
  grants and policies, seed of 4 operational safety rules only.
- Independent AI stub modules (intent classifier, entity extractor,
  medicine retriever, safety engine, response generator) with stable
  interfaces and no paid API dependency.
- Safety behaviour: emergency escalation to 112, dosage refusal,
  diagnosis redirection, antibiotic guard, output-side dosage guard.
- Tests: API contract, secret non-leakage, safety flows, and database
  schema contract (tables, RLS, no seeded medicine facts).
- Docs: README runbook, architecture, this roadmap.

Known Phase 1 limits: placeholder replies, empty medicine tables,
rule-based NLP stand-ins, anonymous demo (no login), migrations not yet
applied to a hosted project in this environment (no credentials
available here).

## Phase 2: Curated medicine data

- Source selection: official Indian labels and regulator publications
  first (CDSCO/state FDA labels, pharmacopoeia), recorded in
  `medicine_sources` with `accessed_at` and a human `verified_at`.
- Import pipeline writes only to unpublished rows. A named reviewer
  flips `is_published` after checking the source. RLS already keeps
  unpublished rows invisible to clients.
- Brand/generic mapping for common Indian marketed brands, each row
  traceable to a source. No dosage fields are populated from chat or
  inference; label text is quoted from the source record or omitted.
- Acceptance: retriever returns cited records for seeded test queries,
  and the safety test suite still passes unchanged.

## Phase 3: Custom NLP models (scikit-learn)

- Build a labelled intent dataset from reviewed example questions
  (including Hindlish phrasing common in India), with clinician review
  of labels. Suggested initial classes: the Phase 1 labels plus
  `side_effects`, `interactions`, `pregnancy_safety` style questions
  that route to "consult a clinician" templates.
- Train a TF-IDF + logistic regression intent classifier in a notebook
  or training script under `backend/`; export with pickle/joblib plus a
  model card (training data date, classes, metrics). Keep the
  `Intent(label, confidence)` interface.
- Entity extraction: dictionary matching against published
  `normalized_name`/brand values first; only consider a learned NER
  model after dictionary coverage is measured.
- Evaluation gates: per-class precision/recall reported in CI; the
  rule-based safety engine always remains in charge of refusals and
  escalations regardless of model output.
- Acceptance: classifier beats the keyword baseline on a held-out
  reviewed set, and low-confidence predictions fall back to clarifying
  questions instead of guesses.

## Phase 4: Accounts and history

- Enable Supabase Auth in the frontend with the anon key; protect
  routes; the own-data RLS policies in the current schema take over.
- Chat history UI from `chat_sessions`/`chat_messages`, session
  rename/delete, and export. Anonymous demo storage retires.
- Acceptance: a user sees only their own sessions under RLS tests run
  against a real project (two-user isolation test).

## Phase 5: Safety evaluation and launch readiness

- Independent clinical advisor review of templates, refusal wording,
  and any published medicine descriptions.
- Red-team set: dosage elicitation, diagnosis elicitation, antibiotic
  pressure, emergency phrasing variants, child/pregnancy edge cases.
  All must produce refusal or escalation, verified by automated tests.
- Privacy pass: data retention for chat logs, India DPDP Act
  considerations, and a published privacy notice before real users.
- Accessibility and performance pass on low-end Android devices over
  3G/4G (the likely primary audience), including bundle size budget.
- Acceptance: advisor sign-off recorded, red-team suite green, privacy
  notice live. No dosage or prescribing feature is in scope for any
  phase without qualified medical oversight and legal review.

## Open questions

- Which source collection can be used legally and kept current for
  Indian medicine labels, and who owns updates when labels change?
- Hindi and regional-language support: machine translation of verified
  English source text, or source text in each language? (Affects the
  NLP training data design in Phase 3.)
- Hosting: free tiers first (for example Render/Fly for the API and a
  static host for the frontend) with Supabase as the database. Confirm
  region and data-residency expectations before launch.
