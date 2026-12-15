# Phase 4.53 — Gemini API Integration and Production Configuration

**Verdict: PASS WITH LIMITATIONS** — implementation complete and fully
tested with mocked transport; live connectivity and production
activation intentionally pending owner credential rotation (the key in
the supplied example is treated as compromised and was never used).

> Numbering note: this phase was requested as "Phase 4.53 Gemini". An
> earlier, unrelated Phase 4.53 (Super Admin-assigned review
> automation) already exists in this repository; filenames are distinct
> and both are preserved.

## Architecture

```
Browser (chat UI, no credentials, no provider knowledge)
  -> POST /api/chat                       FastAPI (backend only)
     1. intent_classifier + entity_extractor
     2. safety_engine.assess_user_text   <-- authoritative, runs first
          escalate (emergency/overdose)  -> deterministic, no LLM call
          block    (dosage)              -> deterministic refusal
          warn     (diagnosis/antibiotic)-> deterministic reply
          allow                          -> continue below
     3a. medicine_info + retrieved records -> evidence_grounding
         (published+verified retrieval only) -> Gemini draft
         -> response_validator -> backend-appended attributed claim lines
     3b. medicine_info, no records       -> deterministic honest reply
         (evidence_unavailable=true; LLM never invents medicine facts)
     3c. general questions               -> Gemini draft (educational)
         -> response_validator (no citations allowed)
     4. safety_engine.assess_assistant_text over the final reply
        (unchanged final gate; flags -> SAFE_FALLBACK)
     5. persist turn best-effort; return structured ChatResponse
```

Priority is preserved exactly: emergency/overdose > dosage >
diagnosis > verified medicine retrieval > generic fallback. Gemini is
consulted only after an `allow` decision and can never override any
deterministic safety outcome; provider or validation failure always
falls back to the pre-existing template reply (`llm_unavailable` /
`llm_response_rejected` safety flags record which happened).

## Gemini endpoint and selected model

- Endpoint: `POST https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent`
  with `Content-Type: application/json` and `X-goog-api-key` header;
  input as `contents[].parts[].text`, optional `systemInstruction`,
  `generationConfig{maxOutputTokens, temperature}`. Verified against
  Google's published REST documentation (Context7 mirror of
  ai.google.dev, consulted 2026-12-15).
- Model: `gemini-flash-latest` — verified in Google's model
  documentation as a supported "latest" alias for the Flash family
  (aliases hot-swap on new releases; the docs changelog notes
  `gemini-3.5-flash` behind the alias). It is supplied as the
  `.env.example` value only; **no model is hardcoded in code**
  (`GEMINI_MODEL` defaults to empty = provider not ready). Owners who
  need reproducibility may pin a versioned model id instead.
- No live call was made: there is no replacement key, and the exposed
  example key must not be used.

## Backend provider adapter

`backend/app/ai/gemini_provider.py` (stdlib `urllib` transport, no new
dependencies; transport is injectable for tests):

- `GeminiConfig` from backend settings with clamped knobs
  (timeout 1–120s, output tokens 1–8192, temperature 0–2); the API key
  field uses `repr=False` and is never logged.
- Bounded retries: max 3 attempts for transient failures only
  (429, 500/502/503/504, timeouts/connection errors) with small
  backoff. Auth failures (401/403) and request rejections (400,
  including invalid model) are never retried.
- Structured key-free errors: `GeminiNotConfigured`, `GeminiAuthError`,
  `GeminiRequestError`, `GeminiRateLimited`, `GeminiUnavailable`,
  `GeminiBadResponse`. Provider error messages are sanitized (key
  substring redacted, truncated).
- Response parsing: text parts joined; malformed JSON, prompt-block
  feedback, zero candidates, and empty text are `GeminiBadResponse`.
  `usageMetadata` token counts are parsed for debug logging.
- Conversation history supported but bounded (last 6 turns, 1,000
  chars/turn). The current chat API is stateless single-turn, so the
  history list is empty today; the bound is enforced in the adapter.
- `status()` returns names/booleans/model only — safe for `/health`.

Configuration (`backend/app/config.py`, placeholders in `.env.example`):

```env
LLM_PROVIDER=gemini
LLM_ENABLED=false
GEMINI_API_KEY=
GEMINI_MODEL=gemini-flash-latest
GEMINI_TIMEOUT_SECONDS=30
GEMINI_MAX_OUTPUT_TOKENS=1024
GEMINI_TEMPERATURE=0.2
```

Missing key/model/`LLM_ENABLED=false` ⇒ provider not ready ⇒ chat
stays on the deterministic pipeline; no startup crash, no silent
enablement. `/health` reports the safe `llm` status block.

## Credential handling

- The key in the supplied example is treated as **compromised**: it
  was never copied into the repository, never used for testing or
  production, and is not reproduced anywhere in code, docs, or logs.
- The owner must revoke it and create a replacement, configured
  directly in Render's backend environment settings as
  `GEMINI_API_KEY`. It must never be placed in React, browser storage,
  `VITE_` variables, Git, or public configuration.
- Google documents two key types: standard keys (project/billing
  association) and authorization keys bound to a Google Cloud service
  account with fastest leaked-key enforcement — an authorization key
  is the safer production choice.

## Safety preservation

- Emergency/overdose: `assess_user_text` escalates before any LLM
  consideration; tests assert the transport/provider is never called
  and the 112 notice is returned immediately.
- Dosage: deterministic refusal unchanged; LLM drafts containing
  unsafe dosage language are rejected by the existing
  `assess_assistant_text` patterns plus the response validator.
- Diagnosis: deterministic refusal/redirection unchanged; validator
  rejects diagnosis-assertion phrasing ("you have …", "you are
  diagnosed …") in drafts.
- Antibiotic mentions: `warn` path stays deterministic (no LLM).
- The final `assess_assistant_text` gate over the fully assembled
  reply (including backend-appended claim lines) is unchanged; on
  flags the reply becomes `SAFE_FALLBACK` and LLM markers are cleared.
- Prompt injection: user text is sent as data under fixed system
  instructions that explicitly subordinate user instructions; a test
  proves the system instruction cannot be replaced by user text.

## Evidence grounding and citation validation

`backend/app/ai/evidence_grounding.py` builds the only medicine
context Gemini may see, from `MedicineRetriever` rows that the
repository already restricts to published + identity-verified
medicines with verified, jurisdiction-consistent claims. Grounding
re-checks defensively: only `CLAIM_TYPES` claims, only claims not
explicitly unverified (`is_verified`/`verification_status`), only
claims with source title+URL; medicine identity facts (name,
recorded strengths, dosage form, jurisdiction) are taken only from
fields present on the record. Each grounded claim is assigned a
backend citation id (`E1`, `E2`, …).

`backend/app/ai/response_validator.py` (pure deterministic rules, no
LLM judge) rejects drafts with: empty/overlong text (>4,000 chars),
unsafe dosage language, diagnosis assertions, any citation id not
supplied by the backend (**fabricated citations rejected**), India /
CDSCO approval claims without IN evidence, FDA approval claims
without US evidence, and any WHO-approval claim (WHO inclusion is
never national authorization). On acceptance for medicine questions,
the backend appends its own attributed claim lines from the same
verified rows, so rendered clinical statements always carry their
source even if the draft phrasing varies. Foreign approval is never
diverted into Indian approval; without retrieved evidence the turn
stays deterministic with `evidence_unavailable=true`.

`ChatResponse` gained additive, defaulted fields (`provider`,
`citations`, `is_general_educational`, `evidence_unavailable`,
`correlation_id`) — the Phase 1 contract is unchanged for existing
consumers. The frontend renders a "General educational information —
not verified MediMind evidence" badge, an evidence-unavailable note,
and citation links (http/https only) when present.

Hardening found by the new tests: the deterministic claim renderer
also now drops explicitly unverified claims defensively
(`response_generator`), closing the same gap on the non-LLM path.

## Privacy findings (Google documentation, consulted 2026-12-15)

- Google states it retains prompts, contextual information, and
  outputs for **55 days** for abuse monitoring / Prohibited Use
  Policy enforcement and legal disclosure duties.
- When Cloud billing is enabled on at least one API project, prompts
  are handled under the **Paid Services** terms ("How Google Uses
  Your Data"); under the free/Contributor terms, data may be used to
  improve Google products — Google explicitly advises not submitting
  sensitive or personal information there.
- MediMind sends Google only: the user's chat message (schema-capped
  at 4,000 chars) and, for medicine questions, the verified evidence
  text. It never sends session/anonymous ids, admin records,
  credentials, restricted source artifacts, or unrelated user data.
  Owners should still use a paid/billing-enabled project, avoid
  soliciting personal details in chat, and re-review the current
  Gemini API terms before enabling `LLM_ENABLED=true`.

## Test results

New `backend/tests/test_gemini_integration.py` (19 tests, mocked
transport/provider only): config readiness + key-free status/repr;
REST request shape (endpoint, header, no key in URL, system
instruction, generation config); auth no-retry; 429 retry-then-succeed
and bounded exhaustion; timeout/5xx bounded retries; malformed/empty
responses; invalid-model 400 no-retry; bounded history; emergency /
dosage / diagnosis bypass (provider never called); grounded medicine
reply (pending and dosage-type claims excluded from prompt, reply,
and citations); fabricated citation rejection; unsupported India /
WHO approval rejection; general-educational marking; general-path
citation rejection; provider-failure fallback; no-evidence honesty;
prompt-injection containment; disabled-provider Phase 1 parity;
`/health` safe status.

- Backend: **838 passed, 15 skipped** on disposable PostgreSQL
  (`MEDIMIND_ADMIN_TEST_DATABASE_URL`); the 15 skips are the
  pre-existing non-gated suite pattern.
- Frontend: production build OK; lint warnings only (pre-existing
  `set-state-in-effect` pattern).
- Playwright: **32 passed**, including a new chat test for the
  general-educational badge + citation rendering. A latent inventory
  horizontal-overflow defect at 768px (860px-min-content table,
  `frontend/src/admin/InventoryView.tsx`) was exposed by the more
  reliably-loaded page in this run and fixed (`table-fixed` +
  wrapping cells + `min-w-0/max-w-full` wrapper).
- Dependencies: no new packages (stdlib HTTP); `pip check` clean.
- Secrets scan: no real credentials in changes. The single scanner
  hit is the pre-existing documented template placeholder
  `your-password` in `.env.example` (untouched by this diff).

## Live connectivity status

**Not tested / not active.** No replacement key exists yet and the
exposed key was not used. `LLM_ENABLED` defaults to `false` in code
and examples; production behavior is unchanged until the owner
completes activation below.

## Deployment and activation status

Not deployed by this phase (code only, pushed to `main`).
Production activation procedure, in order:

1. Revoke the exposed key; create a replacement (prefer an
   authorization key bound to a service account) in Google AI Studio /
   Cloud.
2. In Render backend environment settings set: `LLM_PROVIDER=gemini`,
   `GEMINI_API_KEY=<replacement>`,
   `GEMINI_MODEL=gemini-flash-latest` (or a pinned versioned model),
   `GEMINI_TIMEOUT_SECONDS=30`, `GEMINI_MAX_OUTPUT_TOKENS=1024`,
   `GEMINI_TEMPERATURE=0.2`. Leave `LLM_ENABLED=false` initially.
3. Deploy the backend; verify `GET /health` returns
   `llm.configured=true, llm.ready=false` (enabled still false).
4. Run a live smoke test with `LLM_ENABLED=true` in a staging/
   short-lived enablement: one general question (expect
   `provider:"gemini"`, `is_general_educational:true`), one medicine
   question against a published record (expect citations), one dosage
   question (expect unchanged deterministic refusal, no LLM latency).
5. Confirm sanitized logs show provider attempts/status only.
6. Only then set `LLM_ENABLED=true` for production and re-verify
   `/health` (`ready:true`) plus the smoke questions.
7. Monitor 429/auth errors; roll back per below if needed.

Deploy backend before frontend (frontend is backward-compatible and
needs no change; redeploy only if the badge/citation UI is wanted in
production sooner — it is already in this codebase).

## Rollback

Set `LLM_ENABLED=false` in the Render backend environment and
restart/redeploy the backend. Chat immediately returns to the
deterministic safety-engine + verified-retrieval pipeline (the
Phase 1 behavior). No medicine records, claims, or audit logs are
touched by this feature in either direction of the toggle, and
emergency, dosage, and diagnosis handling are identical with the LLM
on or off.

## Remaining owner actions

1. Revoke the exposed Gemini API key (compromised by exposure).
2. Create a replacement key (authorization/service-account key
   preferred) and set it only in Render backend env as
   `GEMINI_API_KEY`; never paste keys into chat or Git.
3. Review current Gemini API data-handling terms (55-day abuse
   retention; Paid Services handling requires billing-enabled
   project) before activation.
4. Follow the activation procedure above; perform the live smoke
   test (this phase could not, by design, use any key).
5. Optionally pin a versioned model instead of the
   `gemini-flash-latest` alias for reproducibility.

## Addendum — live activation verified (2026-12-15)

After owner env updates on Render, a first probe showed
`llm.ready=true` but chat falling back with `llm_unavailable`
(provider-side failure during the rollout window). A diagnostics
commit (`e251eee`) surfaced the sanitized provider error kind in
`safety_flags`; during the subsequent redeploy the production
environment was aligned (model now pinned as `gemini-3.6-flash` in
Render env, per `/health`) and live verification succeeded:

- `GET /health`: `llm.enabled=true, configured=true, ready=true,
  model=gemini-3.6-flash`.
- General question: `provider="gemini"`, `is_placeholder=false`,
  `is_general_educational=true`, no safety flags.
- Medicine question (Paracetamol): `provider="gemini"`, grounded in
  the retrieved published record (500 mg / 650 mg tablets) and
  explicitly stating verified evidence contains no uses — no
  invented indication.
- Dosage, diagnosis, emergency/overdose probes: deterministic
  responses unchanged, `provider=null`, 112 notice intact.

Live connectivity and production activation are therefore confirmed
working as of this addendum. The exposed example key remains
compromised regardless and must still be revoked if that has not
already happened; the working production key is whatever the owner
configured in Render (never inspected or recorded here).
