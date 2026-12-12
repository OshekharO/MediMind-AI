# Phase 4.6 — Duplicate Review Report

Date: 2026-12-12. **Human decisions recorded: none.** All 11 duplicate groups
are `pending`. Proposed classifications below are machine suggestions from
Phase 4.5 signals only — a reviewer must confirm each.

## Groups and proposed classifications

| Item | Identity (name, strength, form) | Serials | Proposed classification |
| --- | --- | --- | --- |
| DUP-01 | cefoperazone, —, — | 51, 888, 889 | `exact_duplicate` |
| DUP-02 | cefotaxime sodium, —, injection | 54, 57 | `exact_duplicate` |
| DUP-03 | ceftriaxone, —, — | 65, 66 | `same_ingredient_different_strength` |
| DUP-04 | ceftriaxone, —, injection | 70, 892 | `same_ingredient_different_strength` |
| DUP-05 | hand sanitizer and chlorhexidine gluconate, 0.5 %, — | 826, 827, 828 | `exact_duplicate` |
| DUP-06 | janaushadhi urja glucose orange flavour, —, powder | 799, 800 | `exact_duplicate` |
| DUP-07 | lactulose, —, solution | 158, 499 | `same_ingredient_different_strength` |
| DUP-08 | madhu makshik, —, — | 1590, 1591, 1592 | `exact_duplicate` |
| DUP-09 | povidone iodine, 10 %, solution | 113, 1706 | `same_ingredient_different_strength` |
| DUP-10 | sodium chloride plastic container, 0.9 %, injection | 526, 815 | `exact_duplicate` |
| DUP-11 | water for amp polypack, —, injection | 521, 522 | `exact_duplicate` |

Summary: 7 proposed `exact_duplicate`, 4 proposed
`same_ingredient_different_strength`. 14 surplus rows across 11 groups
(11 groups from 2111 assembled rows; 2040 parse-valid adapter records).

Empty strength in the identity key means the PIB cell carried no strength
(name-only rows, common for injectables where strength may sit in the unit
column). For DUP-03/04/07/09 the official-source strength candidates differ,
so the rows probably are *different* strengths the PIB annexure failed to
state — a reviewer must not collapse them without evidence.

## Decision vocabulary

`exact_duplicate` · `same_ingredient_different_strength` ·
`different_formulation` · `combination_mismatch` · `spelling_or_salt_variant`
· `insufficient_evidence` · `defer`.

## Why this matters downstream

The database unique identity index is (normalized name, strength key, form
key, `country_code`). Exact duplicates would collide at staging; the CLI's
idempotent re-run already deduplicates by identity. But **collapsing rows is
a reviewer decision**, not an automated one: the workflow records the
classification, it does not delete or merge records. DUP-05 also intersects
the non-medicine queue (Hand Sanitizer and Chlorhexidine Gluconate) — the
reviewer should decide NONMED-05 first.
