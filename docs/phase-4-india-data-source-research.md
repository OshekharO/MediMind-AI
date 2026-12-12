# Phase 4 — India Medicine Data Source Research

Status: research only (2026-12-12). No source was ingested, no production
database was contacted, and no medicine fact below was written to any
database. Policy quotations were captured from the cited official pages on
2026-12-12. This document records evidence, not legal advice; unresolved
questions are listed explicitly in §6 for operator/counsel decision.

## Executive summary

India has authoritative medicine sources, but **no discovered Indian source
carries an unambiguous open licence covering clinical label content for
bulk ingestion**. The two Indian regulators/publishers that matter most
(CDSCO for approvals/labels, IPC for the National Formulary and
Pharmacopoeia) reserve reproduction rights. Manufacturer labels are
explicitly personal-use-only with scraping prohibited (sampled: CiplaMed,
Sun Pharma). What *is* openly reusable today is narrower:

- **Identity-level government lists** whose host policies expressly permit
  reproduction without prior approval: PIB releases (PMBJP medicine list)
  and NPPA ceiling-price lists (formulation + strength + pack).
- **PMBI's own product list**, whose policy prescribes a mail-permission
  mechanism (low friction, single society).
- **data.gov.in (GODL)** datasets in general, although no suitable medicine
  identity/claims dataset was found there (search scope in §2.8).

Consequence for MediMind AI: an India (`IN`) identity layer can be built
legally now; clinical claims (indications, contraindications, warnings,
interactions, side effects, storage) require either written permission
(CDSCO / IPC / manufacturer of record) or a future policy decision. Until
then, published clinical answers must remain honest placeholders. The
existing database already refuses to publish a medicine without at least
one verified, licence-permitted claim, so this legal limit and the safety
architecture point the same way.

## 1. How to read the licensing findings

Three licence states used in this document map to the existing schema
(`medicine_sources.licence_status in ('unknown','permitted','restricted')`,
Phase 2.3 migration):

- **Permitted (candidate)**: the host's own published policy expressly
  allows the reproduction, subject to stated conditions (accuracy +
  acknowledgement). A human reviewer must still record the decision per
  source row; adapters never self-permit.
- **Permission required**: the policy prohibits reproduction without prior
  permission, or the content is sold under subscription. Until written
  permission exists, treat as `licence_status='restricted'` for planning
  (schema default is `unknown`; reviewers may set `restricted`).
- **Unresolved**: the governing policy text could not be located for the
  exact document/host combination. Conservative default: not usable until
  resolved. Public accessibility is never treated as permission.

"Automated ingestion permitted?" is answered against the same policies.
No Indian source below publishes a supported public API for medicine
content; the CDSCO website search has a JSON-backed UI (see §2.1), but a
UI backend endpoint is not a licensed API and CDSCO's policy requires
permission for reproduction regardless of collection technique.

## 2. Source-by-source findings

### 2.1 CDSCO — Central Drugs Standard Control Organisation (DCGI)

- Organization/jurisdiction: national drug regulator, MoHFW, India.
  https://cdsco.gov.in/opencms/opencms/en/Home/
- Available medicine information:
  - Approved-drugs searching (SUGAM "Approved Drugs" search) returning
    records with drug name, composition, manufacturer, licence/approval
    dates, type, and a free-text indication field. Third-party analysis of
    the site's JSON response reported ~8,907 records with frequent empty
    fields and unusable indication values ("As Approved", "NA").
  - "Approved New Drugs Lists" PDFs by year: name, indication, approval
    date (e.g. 2025 list spans 42 approvals).
  - Downloadable approval/composition lists; therapeutic-board advice
    documents; a small "Prescribing Information" page (about 10 SmPC PDFs,
    2017–2019, several marked Confidential; §2.9).
  - Banned drugs / FDC prohibition lists (regulatory notices).
- Formats: web search UI (JSON-backed, undocumented), lists as PDF and
  spreadsheets/pages; no published API or bulk-download licence.
- Accessibility/update frequency: public search; lists updated
  continuously/periodically without a public changelog or versioned feed.
- Licensing (CDSCO Copyright Policy, fetched 2026-12-12):
  "The contents of this website may not be reproduced partially or fully
  without due permission from CDSCO. However, the contents may be referred
  to... The source must be duly acknowledged." Third-party material needs
  the copyright holder's authorisation.
- Automated ingestion: **No basis.** Reproduction (including partial)
  requires due permission; no API terms were found. Fingerprinting the
  search UI's JSON endpoint would still be reproduction from CDSCO.
- Reliability/limitations: highest regulatory authority, but data quality
  is uneven: blank/`NA` indications, composition strings that embed
  strengths and forms in free text, single-word indications, and no
  structured contraindication/warning/interaction/side-effect/storage
  fields. Approval ≠ current marketing in every case; state-licensed
  products are fragmented across State FDAs.
- Human verification: mandatory (already enforced by design).

### 2.2 Ministry of Health and Family Welfare (MoHFW) — NLEM and Standard Treatment Guidelines

- Organization/jurisdiction: Union health ministry, India.
  https://www.mohfw.gov.in/
- Available medicine information:
  - **National List of Essential Medicines (NLEM) 2022**: 384 medicines
    with healthcare level and listed dosage form(s)/strength(s) per
    medicine (a *listed formulation strength*, not a dosing
    recommendation). Issued by MoHFW order dated 13 Sep 2022; PDF hosted
    by CDSCO and NPPA. No clinical claim text.
  - **Standard Treatment Guidelines (STGs)** by speciality/condition
    (clinicalestablishments.mohfw.gov.in and NHSRC portals): guidance
    documents, some with drug annexures that include regimens/dosages.
- Formats: PDF documents; no API. NLEM updates are edition-based
  (2011/2015/2022), STGs are per-condition PDFs of varying vintage.
- Licensing: **unresolved/mixed.** No single MoHFW-wide policy text was
  located for the NLEM PDF itself. Sampled MoHFW-family portals carry
  conflicting standard texts: several require due permission (e.g. NTCP,
  Rare Diseases dashboard), others allow reproduction only after taking
  permission by mail (Clinical Establishments, PMBI). Because the NLEM
  PDF is officially hosted on CDSCO/NPPA domains, it is also unclear
  whether the host domain's policy or MoHFW's governs the document.
  Conservative treatment: permission-required until MoHFW/NPPA confirms
  in writing which text governs NLEM reuse.
- Automated ingestion: **No basis found** (PDFs are documents; no licence
  text permitting bulk automation).
- Reliability/limitations: NLEM is authoritative for *which* generics and
  listed strengths India considers essential, but carries no label claims.
  STGs are clinical guidance, not product labels; their drug annexures
  contain dosing regimens that MediMind must exclude by design (and the
  extractor must be proven to exclude them).
- Human verification: mandatory; STG-derived statements would additionally
  need a governance decision on whether guideline statements may become
  medicine claims at all (recommendation: defer; labels/CDSCO first).

### 2.3 Indian Pharmacopoeia Commission (IPC) — Indian Pharmacopoeia (IP) and National Formulary of India (NFI)

- Organization/jurisdiction: autonomous institute of MoHFW; publisher of
  official drug quality standards (Second Schedule, Drugs & Cosmetics
  Act) and of the NFI formulary. https://ipc.gov.in/
- Available medicine information:
  - **IP monographs** (3,000+): authoritative quality standards for
    identity, purity and strength of substances/formulations. These are
    analytical standards, not label claims.
  - **NFI 2026** (7th edition, released 21 Sep 2026): formulary monographs
    that, per IPC's own salient-features page, include only
    CDSCO-approved indications, clinically relevant precautions and
    contraindications, common/serious adverse effects, clinically
    significant interactions, and storage for selected products.
    Formulation strengths are based on CDSCO/NLEM inputs. **This is the
    single best-structured Indian claim source found, and it is sold:**
    digital ₹660/user, print ₹800 (IPC supply-order form 2026).
  - Amendment lists, draft monographs for public comment, guidance
    documents: freely posted PDFs (drafts are pre-official).
- Formats: print volumes; IP Online / NFI Online subscription portals
  (login-gated search); public PDFs for drafts/amendments/notices.
- Licensing:
  - NFI 2016 edition front matter: "© 2016, Indian Pharmacopoeia
    Commission. All rights reserved. No part of this publication may be
    reproduced... without the prior written permission of the Indian
    Pharmacopoeia Commission." (NFI 2026 sold under the same publication
    model.)
  - IP Online Terms & Conditions: registration does not imply access to
    paid content; IPC may block/de-register sources of unauthorised
    circulation/copies; subscription cancellable for unauthorised use.
  - IPC *website* Copyright Policy is liberal (material may be reproduced
    free of charge with accuracy + source acknowledgement, third-party
    material excluded), but that general website text does not override
    the book-specific notices for IP/NFI content.
- Automated ingestion: **No** for IP/NFI subscription content. Public
  draft monographs are comments-stage documents and must not become
  claims.
- Reliability/limitations: IP is legally enforceable as a *quality*
  standard in India but says nothing about indications/contraindications.
  NFI is explicitly "neither legally binding nor a substitute for
  statutory provisions" (NFI 2026 public notice) and omits dosage
  regimens from monographs (which conveniently matches MediMind's
  no-dosage rule), but reuse needs IPC written permission.
- Human verification: mandatory; plus a licence decision by IPC first.

### 2.4 PMBI / PMBJP — Pradhan Mantri Bhartiya Janaushadhi Pariyojana (Dept. of Pharmaceuticals)

- Organization/jurisdiction: Pharmaceuticals & Medical Devices Bureau of
  India (PMBI), Dept. of Pharmaceuticals, GoI.
  https://pmbi.co.in/ · scheme portal https://janaushadhi.gov.in/
- Available medicine information: the PMBJP product & MRP list
  (2,453 products in the copy sampled): drug code, generic name with
  embedded strength and pharmaceutical form, unit size (pack), MRP,
  group (e.g. Generic/Branded-Generic/Surgical). Updated roughly
  quarterly (PIB release: list revised every three months; 2,110
  medicines until 31.12.2025 in the Feb 2026 release). No indication,
  contraindication, warning, interaction, side-effect, or storage fields.
- Formats: CSV download from pmbi.co.in ("Product & MRP List"), plus
  monthly product lists; downloadable spreadsheets from the scheme
  portal. No documented API.
- Licensing (PMBI Copyright Policy, fetched 2026-12-12): "The material
  (contents) featured on this web site may be reproduced *after taking
  proper permission by sending a mail to us*... The material must be
  reproduced accurately and not used in a derogatory manner or in a
  misleading context. Wherever the material is being published or issued
  to others, the source must be prominently acknowledged." Third-party
  material excluded.
- Automated ingestion: **permission-first.** The policy itself prescribes
  the mechanism (mail permission). After documented permission, the CSV
  is the cleanest Indian identity dataset found (one row per product,
  generic name embeds strength/form for parsing). Until permission is
  recorded, licence status cannot be `permitted`.
- Reliability/limitations: authoritative for what PMBJP sells, which is a
  subset of the Indian market biased to listed generics; MRP column has
  no schema home and must be discarded (MediMind stores no prices);
  embedded strength/form strings need a parser and human spot-checks;
  "Branded-Generic" rows do not identify the brand in the sampled columns.
- Human verification: mandatory for parsed identities.

### 2.5 Press Information Bureau (PIB) — publisher of the PMBJP list release

- Organization/jurisdiction: Ministry of Information & Broadcasting, GoI.
  https://pib.gov.in/
- Available medicine information: PIB releases the PMBJP medicine list
  with an annexure PDF (e.g. release of Feb 2026: "List of 2110 medicines
  till 31.12.2025", plus the statement that the list is revised every
  three months). Also publishes other GoI drug-policy releases.
- Formats: HTML release + annexure PDF (static.pib.gov.in). No API.
- Licensing (PIB Copyright Policy & Terms, fetched 2026-12-12): "Material
  featured on this website may be reproduced free of charge and there is
  no need for any prior approval for using the content... reproduced
  accurately and not used in a derogatory manner or in a misleading
  context. Wherever the material is being published or issued to others,
  the source must be prominently acknowledged." Third-party material
  excluded ("authorisation must be obtained from the
  departments/copyright holders concerned").
- Automated ingestion: **permitted by policy** for PIB material subject
  to the accuracy/acknowledgement conditions; normal politeness limits
  apply (quarterly PDF; no bulk endpoint to hammer). One judgement call
  remains for the reviewer: the annexure republishes PMBI-originated
  data. PIB material is GoI material and PMBI is a GoI bureau, but the
  reviewer must confirm the annexure is not "third-party material"
  within PIB's exclusion before recording `permitted` (see §6).
- Reliability/limitations: secondary republication; verify annexure
  columns/content against the PMBI list at ingestion time; identity
  fields only; update cadence quarterly via new releases.
- Human verification: mandatory (licence applicability + parsed fields).

### 2.6 NPPA — National Pharmaceutical Pricing Authority (Dept. of Pharmaceuticals)

- Organization/jurisdiction: GoI pricing authority under DPCO 2013.
  https://nppa.gov.in/
- Available medicine information: ceiling-price lists by therapeutic
  category (PDFs) and Gazette price orders. Tables give formulation name,
  strength, unit/pack size, ceiling price. This corroborates *scheduled*
  (NLEM-based) formulations with listed strengths. No clinical claims.
- Formats: PDF lists and Gazette-order PDFs; HTML order pages. No API.
- Licensing (NPPA Copyright Policy, fetched 2026-12-12): "Material
  featured on this site may be reproduced free of charge in any format or
  media without requiring specific permission... reproduced accurately
  and not used in a derogatory manner or in a misleading context. Where
  the material is being published or issued to others, the source must
  be prominently acknowledged." Third-party material excluded.
- Automated ingestion: **permitted by policy** on the same conditions as
  PIB; "any format or media" is the broadest GoI wording found and
  comfortably covers database ingestion with acknowledgement.
- Reliability/limitations: covers only price-controlled scheduled
  formulations (subset); prices themselves must be discarded (no price
  field by design); Gazette orders are irregular/one-off documents, so
  extraction is per-document with effective-date provenance.
- Human verification: mandatory.

### 2.7 Manufacturer documentation (sampled: CiplaMed, Sun Pharma)

- Organization/jurisdiction: marketing authorisation holders; Indian
  labels/prescribing information (PIL/SmPC) are the legal source for
  product-specific claims, but each manufacturer/site has its own terms.
  Samples: https://www.ciplamed.com/ · https://www.sunpharma.com/
- Available medicine information: near-complete label content per product
  (indications, contraindications, warnings/precautions, interactions,
  adverse reactions, storage) — exactly the claim types MediMind models.
- Formats: HTML product pages (CiplaMed) and PDFs; fragmented across
  dozens of manufacturers; no common feed; some HCP-gated.
- Licensing:
  - CiplaMed Terms: content "strictly for personal and non-commercial
    use"; users "shall not distribute, modify, reproduce, display, share,
    reuse, copy or download contents for any commercial purposes without
    prior written permission"; copyrighted content requires "prior
    express consent".
  - Sun Pharma Terms & Conditions: personal use only; expressly
    prohibits copying/distributing/reproducing and "manual or automated
    software... to scrape, data mine, or extract" content, and prohibits
    using content to train AI/ML models.
- Automated ingestion: **prohibited without written licence** in both
  samples; assume the same default for every manufacturer until its own
  terms (or a signed licence) say otherwise.
- Reliability/limitations: authoritative *for that MAH's product*, but
  labels differ between manufacturers of the same generic; version/date
  tracking per PDF is essential; coverage requires per-manufacturer
  negotiation, so this is a scaled-later source, not a first source.
- Human verification: mandatory; plus licence verification per MAH.

### 2.8 data.gov.in / Government Open Data Licence (GODL) India

- Organization/jurisdiction: National Informatics Centre, GoI open-data
  platform. https://data.gov.in/
- Available medicine information: search (2026-12-12) found medicine-
  adjacent datasets only: Jan Aushadhi Kendra counts/locations, ASHA
  medicine-kit stock, facility essential-medicine counts, drug-sale
  registers. **No dataset of medicine identities or label claims was
  found.** This is a negative result within the searched scope, not proof
  none exists; recheck periodically.
- Formats: per-dataset CSV/API where published.
- Licensing (GODL): worldwide, royalty-free, non-exclusive licence to
  use, adapt, publish, distribute and commercialise data, with Mandatory
  Attribution, Non-Endorsement and Exemptions clauses. Datasets carry
  their licence in metadata.
- Automated ingestion: permitted *for datasets actually published under
  GODL* (respect per-resource API limits). Not currently applicable to
  medicine content because no suitable dataset was found.
- Reliability/limitations: custodian-declared quality varies; Kendra/
  stock datasets are operations data, not medicine information.
- Human verification: mandatory if ever used.

### 2.9 CDSCO "Prescribing Information" (SmPC) PDFs

- What it is: a CDSCO web page listing ~10 product SmPC PDFs (2017–2019:
  antivirals, oncology, ophthalmic), several watermarked Confidential.
- Licensing: governed by CDSCO's strict site policy (§2.1); Confidential
  marking further bars reuse.
- Verdict: not a scalable or reusable source. Individual confirmed-public
  SmPCs could be approached per-product only with written permission;
  excluded from the pilot.

### 2.10 Other providers considered and excluded/deferred

- **ICMR treatment guidelines**: guideline publisher; no licence text was
  assessed in this pass. Deferred behind the MoHFW STG governance
  decision (§2.2); do not use until assessed.
- **Commercial databases** (MIMS India, CIMS, practo/company directories,
  Wikipedia-derived/crowdsourced drugboxes): commercial or uncontrolled
  licensing and provenance; excluded as claim sources. (They may be
  *discovery hints* for an operator, never ingestion inputs.)
- **WHO / foreign regulators (EMA, FDA DailyMed, MHRA emc)**: authoritative
  for their own jurisdictions only. Already handled architecturally:
  DailyMed is `US`-scoped via licence attestation; none of these may
  supply `IN` facts. WHO-rehosting of NLEM does not change the NLEM
  licence question (§2.2).
- **State drug controllers / State FDAs**: product licensing is fragmented
  across states; no consolidated, licence-clear feed was found; deferred.

## 3. Licensing summary table

| Source | Content usable as facts | Automated? | Licence basis (evidence) | Planning status |
|---|---|---|---|---|
| CDSCO approvals/SUGAM | Indication, composition, dates | No | "may not be reproduced partially or fully without due permission" | Permission required |
| CDSCO SmPC page | Label claims (10 products) | No | CDSCO policy + Confidential marks | Excluded |
| MoHFW NLEM 2022 | Identity + listed strengths | No basis found | Governing text unresolved (mixed portal policies) | Permission/clarification required |
| MoHFW STGs | Guideline statements (incl. dosing annexures to exclude) | No basis found | Mixed portal policies; governance undecided | Deferred |
| IPC — IP monographs | Quality standards (not claims) | No | Sold subscription; anti-circulation terms | Permission required |
| IPC — NFI 2026 | Indications, contraindications, warnings, adverse, interactions, storage | No | Sold; "no part reproduced without prior written permission" (2016 notice) | Permission required (best claim source if granted) |
| PMBI product list (CSV) | Identity: generic+strength+form, pack | After mail permission | PMBI policy prescribes mail permission | Permission mechanism defined |
| PIB PMBJP annexure | Identity list (2,110 meds, quarterly) | Yes, per PIB policy* | Reproduce free, no prior approval, accuracy + acknowledgement | **First usable (identity)** *reviewer confirms not third-party material |
| NPPA price lists/Gazette | Formulation+strength+pack (scheduled only) | Yes, per NPPA policy | Reproduce free in any format, no specific permission, accuracy + acknowledgement | **Usable (identity corroboration)** |
| data.gov.in (GODL) | None suitable found | n/a | GODL: worldwide royalty-free reuse w/ attribution | No suitable dataset found |
| Manufacturers (Cipla/Sun samples) | Full label claims per product | No (express scraping ban at Sun) | Personal/non-commercial only; written permission | Per-MAH licence required |

## 4. Facts, assumptions, and unresolved questions

**Verified facts** (quoted policy text / observed documents, §2): CDSCO's
no-reproduction-without-permission policy; PMBI's mail-permission policy;
PIB's and NPPA's reproduce-free policies with conditions; IPC's sale +
no-reproduction notices for NFI/IP; CiplaMed and Sun Pharma personal-use /
anti-scraping terms; GODL terms; NLEM's content shape (384 medicines,
listed forms/strengths, no claims); PMBJP list shape and quarterly cadence;
CDSCO search result shape and ~8,907-record scale.

**Assumptions made for planning (flagged, not evidence):**

- PIB's annexure PDF is PIB/GoI material (not excluded third-party
  material) because it republishes a fellow GoI bureau's list under a
  GoI release. Reasonable but requires reviewer confirmation (§6 Q1).
- NPPA's liberal policy covers its price-list PDFs (they are featured on
  the NPPA site under that policy). Lower risk than the PIB case.
- Manufacturer terms sampled (Cipla, Sun) are representative of the
  default; each MAH must still be checked individually.

**Unresolved legal/licence questions (operator/counsel decisions):**

- Q1. Does PIB's reproduce-free policy cover the PMBJP annexure
  specifically, and does "reproduce" cover transformation into a database
  (vs NPPA's explicit "any format or media")?
- Q2. Does extracting bare facts (a drug name + one-line indication) from
  CDSCO require permission under "may not be reproduced partially"?
  Conservative planning answer: yes until CDSCO says otherwise.
- Q3. Which policy governs the NLEM PDF (MoHFW vs host CDSCO/NPPA), and
  can MoHFW confirm reuse for identity fields?
- Q4. Would IPC grant a database licence for NFI monograph *facts*
  (indications/contraindications/etc.), and at what scope/price?
- Q5. What is the correct Indian-law position (government works,
  database rights, fair dealing) behind these site policies? This
  research intentionally does not answer Q5; site policies are treated
  as binding constraints regardless.

## 5. Recommended first legally usable Indian source

**PIB-hosted PMBJP medicine-list annexure, corroborated by NPPA scheduled
formulation lists — for identity fields only.**

Why first:

1. **Permission already granted by published policy.** PIB requires no
   prior approval (accuracy + prominent acknowledgement); NPPA requires
   no specific permission in any format. No waiting on a regulator's
   inbox before the first lawful ingestion, unlike CDSCO/IPC/manufacturers.
2. **Official GoI provenance and `IN` jurisdiction by construction**,
   matching the schema's jurisdiction separation.
3. **Machine-usable shape**: a bounded list (~2,110 entries, quarterly
   cadence) of generic identities; PMBI's CSV (same underlying list,
   2,453 products incl. pack/MRP columns to discard) becomes available
   the moment PMBI's mail permission is granted, and NPPA PDFs give an
   independent second source for scheduled formulations/strengths.
4. **Zero clinical-claim risk**: identity fields only (generic name,
   parsed strength/form), so no medical statement is published from a
   pricing/availability list.

Hard limit of this recommendation: identity-only records **cannot be
published** under current rules, which require ≥1 verified claim resting
on a licence-permitted source (`_assert_publishable`). The PIB/NPPA layer
therefore stages verified *identities* for review/deduplication while
publication waits for a permitted claim source (CDSCO written permission
or a manufacturer licence) or an explicit future policy decision on
identity-only publication (see architecture doc §6). The parallel track
to start immediately, because it has the longest lead time, is a written
permission request to CDSCO (single regulator; covers approvals +
indications) and, subsequently, IPC for NFI.

## 6. Sources for further reading (primary)

- CDSCO: https://cdsco.gov.in/opencms/opencms/en/Home/ ·
  Copyright Policy: https://cdsco.gov.in/opencms/opencms/en/Copyright-Policy/ ·
  Approved lists & search: https://cdsco.gov.in/opencms/opencms/en/approvnewdrugs/ ·
  https://cdsco.gov.in/opencms/opencms/en/Approved-Drugs/
- PMBI: https://pmbi.co.in/ · Copyright Policy: https://pmbi.co.in/copyright.aspx ·
  Product & MRP List: https://pmbi.co.in/frmProducts.aspx
- PIB: https://pib.gov.in/ · Copyright Policy:
  https://pib.gov.in/Content/102_2_Copyright-Policy.aspx ·
  PMBJP list release & annexure (Feb 2026): static.pib.gov.in annexure PDF
  referenced from the release "Ayushman Bharat PM Jan Aushadhi Kendra..."
- NPPA: https://nppa.gov.in/ · Copyright Policy:
  https://nppa.gov.in/en/copyrightpolicy ·
  Therapeutic-category ceiling price lists:
  https://nppa.gov.in/en/therapeuticcategorywiseceilingpricelist
- IPC: https://ipc.gov.in/ · NFI salient features:
  https://ipc.gov.in/mandates/nfi/salient-features-of-nfi-2016.html ·
  NFI 2026 release/pricing: https://ipc.gov.in/mandates/nfi/release-of-national-formulary-of-india-2026.html ·
  IP Online terms: https://www.onlinestore.ipc.gov.in/jspui/terms-condition.jsp
- MoHFW NLEM 2022 (CDSCO host): https://cdsco.gov.in/opencms/export/sites/CDSCO_WEB/Pdf-downloads/prescription/Final%20NLEM%202022.pdf ·
  NPPA host: https://nppa.gov.in/storage/uploads/regulation/16_1717747970.pdf ·
  STG portal: https://clinicalestablishments.mohfw.gov.in/standard-treatment-guidelines
- data.gov.in / GODL: https://data.gov.in/ ·
  https://data.gov.in/sites/default/files/OGLPS-1-3.pdf
- CiplaMed terms: https://www.ciplamed.com/terms · Sun Pharma terms:
  https://sunpharma.com/disclaimer
