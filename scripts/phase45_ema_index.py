import hashlib
import json
import re
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, r"D:\MediMind-AI\backend")
from app.ingestion.document_adapters import build_adapter  # noqa: E402
from app.ingestion.enrichment import ingredient_key, split_combo_parts  # noqa: E402

BASE = Path(r"D:\MediMind-AI\backend\var\source_documents")
OUT = BASE.parent / "enrichment"

import openpyxl
wb = openpyxl.load_workbook(BASE / "ema" / "ema-medicines-output-report.xlsx", read_only=True, data_only=True)
ws = wb.active
rows = list(ws.iter_rows(values_only=True))
header_idx = 8
header = [str(c).lower() if c is not None else "" for c in rows[header_idx]]
inn_col = next(i for i, h in enumerate(header) if "international non-proprietary" in h)
active_col = next(i for i, h in enumerate(header) if "active substance" in h)
print("cols inn=", inn_col, "active=", active_col)

names = set()
for row in rows[header_idx + 1:]:
    for col in (inn_col, active_col):
        value = row[col] if col < len(row) else None
        if value:
            for piece in re.split(r"[/,]", str(value)):
                key = ingredient_key(piece)
                if key:
                    names.add(key)
print("EMA INN/active names indexed:", len(names))
print("sample presence paracetamol/amoxicillin/metformin:",
      all(k in names for k in ("paracetamol", "amoxicillin", "metformin")))

records = build_adapter("pib_pmbjp").build(
    str(BASE / "pib" / "pib-pmbjp-annexure-2110-medicines-2025-12-31.pdf"),
    operator="Phase45 Research",
    source_url="https://static.pib.gov.in/WriteReadData/specificdocs/documents/2026/feb/doc202626781701.pdf",
    effective_at="2025-12-31",
).records
all_keys = set()
for record in records:
    for part in split_combo_parts(record["generic_name"]):
        all_keys.add(part["key"])

queue = json.loads((OUT / "review_queue.json").read_text(encoding="utf-8"))
uninformed = set()
for result in queue["results"]:
    if any(e["evidence_class"] == "official_indian_confirmed" for e in result["evidence"]):
        continue
    for part in result["ingredient_parts"]:
        uninformed.add(part["key"])

hits = sorted(k for k in all_keys if k in names)
hits_u = sorted(k for k in hits if k in uninformed)
print("EMA hits:", len(hits), "of", len(all_keys), "; without Indian confirmation:", len(hits_u))
print("sample:", hits_u[:20])

intl = json.loads((OUT / "international_evidence.json").read_text(encoding="utf-8"))
intl["ema"].update({
    "names_indexed": len(names),
    "ingredient_hits": len(hits),
    "hits_without_indian_confirmation": len(hits_u),
    "sample_hits_without_indian": hits_u[:25],
    "note": "Indexed INN + active-substance columns (header row 9) of EMA medicines output workbook generated 12/12/2026; brand-name column not used for ingredient matching.",
})
(OUT / "international_evidence.json").write_text(json.dumps(intl, indent=1, ensure_ascii=False), encoding="utf-8")
print("UPDATED EMA section")
