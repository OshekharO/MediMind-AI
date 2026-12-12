# Phase 4.6 — Non-Medicine Review Report

Date: 2026-12-12. **Human decisions recorded: none.** All 10 candidates are
`pending`. Proposed decisions are machine suggestions only.

## Candidates

| Item | Label (Phase 4.5 classifier) | Proposed | Record |
| --- | --- | --- | --- |
| NONMED-01 | `source_describes_food_product` | `exclude` | Janaushadhi Poshan (Malt based food) Plastic Jar, 500gm |
| NONMED-02 | `device_not_medicine` | `exclude` | Insulin Pen (also the source's serial-2111 anomaly row) |
| NONMED-03 | `source_describes_food_product` | `exclude` | Janaushadhi Protein Bar |
| NONMED-04 | `source_describes_food_product` | `exclude` | Janaushadhi Poshan (Malt based food with Cocoa) Plastic Jar |
| NONMED-05 | `borderline_antiseptic_review` | `defer` | Hand Sanitizer and Chlorhexidine Gluconate |
| NONMED-06 | `source_describes_food_product` | `exclude` | Janaushadhi Poshan (Malt based food with Cocoa) |
| NONMED-07 | `source_describes_food_product` | `exclude` | Janaushadhi Poshan (Malt based food with Cocoa) Container |
| NONMED-08 | `source_describes_food_product` | `exclude` | Janaushadhi Poshan (Malt based food) Container |
| NONMED-09 | `source_describes_food_product` | `exclude` | Janaushadhi Ragi Malt based food Container |
| NONMED-10 | `source_describes_food_product` | `exclude` | Janaushadhi Ragi Malt based food Container |

PMBJP/Jan Aushadhi centres sell nutritionals alongside medicines, so the PIB
annexure legitimately lists food products. They are real source rows — staged
as `pending_review` in Phase 4.4's disposable rehearsal — but they are not
medicines and must never become publishable medicine records.

## Decision vocabulary

`exclude` (not a medicine; keep out of the medicine dataset) · `include`
(reviewer judges it a medicine despite the classifier) · `defer`.
The borderline antiseptic (NONMED-05) defaults to `defer`: chlorhexidine
antiseptics can be medicines, and its duplicate group DUP-05 should be
decided consistently.

## Effect of decisions

This workflow only **records** the decision. Exclusion is applied at staging
time by not staging excluded records (or by the existing pipeline's
quarantine path), under operator control. Nothing here deletes source rows
or rewrites the preserved PIB document; the audit trail keeps the original
classifier label, the proposed decision, and the reviewer's final decision
with name, reason, and timestamp.
