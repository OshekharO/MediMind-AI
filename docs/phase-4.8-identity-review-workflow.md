# Phase 4.8 — Identity review workflow

The dashboard operationalizes the Phase 4.6 human-review workflow. Nothing
about the rules changed; the same `review_queue.py` validation, vocabularies,
and `apply_approved` semantics are used by CLI and API.

## Queues and decisions

| Queue (dashboard) | Item type | Decisions (Phase 4.6 vocabulary) |
|---|---|---|
| Identity Proposals | `proposal` (`PROP-…`) | `approve`, `reject`, `request_more_evidence`, `defer` |
| Conflict Review | `conflict` (`CONF-…`) | `acknowledge`, `request_more_evidence`, `defer` |
| Duplicate Review | `duplicate_group` (`DUP-…`) | `exact_duplicate`, `same_ingredient_different_strength`, `different_formulation`, `combination_mismatch`, `spelling_or_salt_variant`, `insufficient_evidence`, `defer` |
| Non-Medicine Review | `non_medicine` (`NONMED-…`) | `exclude`, `include`, `defer` |
| Unresolved Records | `unresolved_group` (`UNRES-…`) | `defer`, `request_more_evidence` (informational-only groups) |

Item detail shows: extracted record, proposal original-vs-proposed
comparison, conflicting evidence side by side, evidence panel with SHA-256
status and source links, append-only decision history, and (for
`review.identity.decide` holders) the decision form.

## Decision recording rules

- A decision requires: a valid allowed decision for the item type, a
  non-empty reason (repository enforces non-blank CHECK), and the correct
  optimistic `expected_version`. Reviewer identity is taken from the
  server-side session and `decided_at` from the database clock. Client
  supplied reviewer names are ignored.
- Decisions are append-only. "Latest decision wins" is a read-time rule
  (`latest_decisions_map`); history is never edited or deleted (database
  trigger raises on UPDATE/DELETE; changing a decision means appending a
  new version).
- Concurrent reviewers: whoever commits version N first wins; the second
  submission with a stale `expected_version` receives HTTP 409
  `version_conflict` with the current version — no silent overwrite.
- Retried submissions with the same `Idempotency-Key` and identical payload
  replay the original decision (HTTP 200, `idempotent_replay: true`). The
  same key with a different payload receives HTTP 409 `idempotency_conflict`.
- Every successful decision also writes a `review_decision` audit event
  (actor, item, decision, version, idempotency key) in the same
  transaction.

## What a decision does — and does not — do

- Recording a decision never verifies, publishes, merges, or deletes
  anything. There is no merge action anywhere (CLI, API, or UI): duplicate
  classification is recorded for a human to act on in a later, separately
  approved phase.
- Different strengths, dosage forms, and ingredient combinations stay
  separate records unless evidence establishes equivalence; the workflow
  records classifications, it does not collapse identities.
- "Unresolved" remains an explicit, permanent-able state. Automated QA
  results are labelled `automated_qa_not_human_approval` everywhere and are
  never presented as a human decision.
- Historical provenance and decisions are preserved: sync is
  insert-if-missing and never overwrites items; decision history is
  append-only.

## QA & apply-preview (read-only)

- QA endpoint exposes `review_queue.automated_evidence_qa` results per
  proposal (overlap with the stored payload QA, SHA presence/format).
- Apply-preview runs `apply_approved` in memory over stored items +
  decisions and returns would-apply/skipped/failed rows with the originals
  unchanged and a `mutated: false`, `persisted: false` contract. It is a
  POST only because it carries a decision payload and CSRF protection; it
  performs no writes. Actual correction application to medicine rows still
  requires the separate identity-field update service (see production
  readiness blockers).

## RBAC in this workflow

Deciding requires `review.identity.decide` (Super Admin, Data Reviewer).
Viewing items requires `records.view`; evidence requires `evidence.view`;
history requires `audit.view` or `review.identity.decide`. Auditors are
read-only. Backend checks are authoritative; the UI only hides what the
session cannot do.
