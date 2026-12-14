"""Phase 4.45: coordinate-aware NPPA compendium extraction.

The NPPA ceiling-price PDF prints each medicine group once: the section
number and medicine name appear on the group's first row, and subsequent
rows (other dosage forms / strengths of the same medicine) leave the
section and name columns blank. Flattened text extraction loses that
association, producing hundreds of nameless orphan rows.

This module uses PyMuPDF word coordinates to reconstruct rows:
words are grouped into visual lines (shared y band), split into table
columns by x position (column starts detected from each page's header
row, falling back to validated defaults), and the current medicine name
is carried forward within a table flow until a new section-numbered row
resets it. A section-numbered row without a name is NEVER inherited —
it stays quarantined as missing_identity.

Falls back to None when PyMuPDF is unavailable so the flattened-text
parser (v1.1.0 behaviour) remains the baseline.
"""

from __future__ import annotations

# Default column starts (points) validated against pages 3-4 of the
# 2022 compendium (612x792 letter pages). Used only when a page's
# header row cannot be detected.
_DEFAULT_COLS = {
    "section": 40.0,
    "name": 90.0,
    "form": 188.0,
    "unit": 300.0,
    "price": 362.0,
    "so": 428.0,
    "date": 478.0,
}

_HEADER_WORDS = {
    "Medicines": "name",
    "Dosage": "form",
    "Unit/Pack": "unit",
    "Ceiling": "price",
    "S.O.": "so",
    "Date": "date",
}


def _detect_columns(words: list) -> dict:
    """Derive column x-starts from the page header row.

    Header words sit in a tight y band near the top of the data area.
    Returns defaults merged with any detected starts. The name column
    start is pulled left of the 'Medicines' header because medicine
    names begin left of the header word (e.g. x=94 vs header x=122).
    """
    cols = dict(_DEFAULT_COLS)
    header = [w for w in words if w[4] in _HEADER_WORDS]
    if len(header) < 3:
        return cols
    for w in header:
        key = _HEADER_WORDS[w[4]]
        # Data text routinely starts LEFT of its header word (form data
        # at x=191 under a 'Dosage' header at x=198; names at x=94 under
        # 'Medicines' at x=122), so detected starts shift left.
        shift = {"name": 32.0, "form": 10.0}.get(key, 4.0)
        detected = w[0] - shift
        # Only accept detections near the validated defaults.
        if abs(detected - cols[key]) <= 45.0:
            cols[key] = detected
    # Preserve ordering guarantees.
    order = ["section", "name", "form", "unit", "price", "so", "date"]
    for i in range(len(order) - 1):
        if cols[order[i]] >= cols[order[i + 1]]:
            cols[order[i + 1]] = cols[order[i]] + 20.0
    return cols


def _group_lines(words: list) -> list[list]:
    """Group words into visual lines by y-band (words sorted by x)."""
    lines: dict[int, list] = {}
    for w in words:
        key = round(w[1] / 4.0)
        lines.setdefault(key, []).append(w)
    return [sorted(lines[k], key=lambda w: w[0]) for k in sorted(lines)]


def _column_text(words: list, cols: dict, lo: str, hi: str | None) -> str:
    lo_x = cols[lo]
    hi_x = cols[hi] if hi else float("inf")
    return " ".join(w[4] for w in words if lo_x <= w[0] < hi_x).strip()


def _is_header_line(words_on_line: list, cols: dict) -> bool:
    text = " ".join(w[4] for w in words_on_line)
    return (
        "Medicines" in text and "Dosage" in text
    ) or text.strip() in ("(1) (2) (3) (4) (5) (6) (7)",) or (
        text.startswith("(1)") and "(7)" in text
    )


def extract_nppa_coordinate_rows(payload: bytes) -> list[dict] | None:
    """Reconstruct NPPA logical rows using word coordinates.

    Returns a list of row dicts with keys:
      _line       reconstructed "Medicine DosageForm Strength" text
      _page       1-based source page
      _recovered  True when the medicine name was carried forward
      _raw        column-joined raw text for auditing
    Returns None when PyMuPDF is unavailable or the payload is not a PDF.
    """
    try:
        import pymupdf
    except ImportError:
        try:
            import fitz as pymupdf  # older module name
        except ImportError:
            return None
    try:
        doc = pymupdf.open(stream=payload, filetype="pdf")
    except Exception:
        return None

    rows: list[dict] = []
    current_name: str | None = None
    current_section: str | None = None

    for pno in range(len(doc)):
        page = doc[pno]
        words = page.get_text("words")
        if not words:
            continue
        cols = _detect_columns(words)
        # Header band y (top of header words): visual lines above it on
        # this page are preamble/front matter, not table data.
        header_ys = [w[1] for w in words if w[4] in _HEADER_WORDS]
        header_top = min(header_ys) - 6.0 if header_ys else None
        for line_words in _group_lines(words):
            if _is_header_line(line_words, cols):
                continue
            if header_top is not None and line_words and line_words[0][1] < header_top:
                continue
            section = _column_text(line_words, cols, "section", "name")
            name = _column_text(line_words, cols, "name", "form")
            form = _column_text(line_words, cols, "form", "unit")
            unit = _column_text(line_words, cols, "unit", "price")
            price = _column_text(line_words, cols, "price", "so")
            so = _column_text(line_words, cols, "so", "date")
            date = _column_text(line_words, cols, "date", None)
            raw = " ".join(w[4] for w in line_words).strip()
            if not raw:
                continue
            # Page furniture: running footer/header lines.
            if raw.startswith("91333/") or (len(raw) <= 3 and raw.isdigit()):
                continue

            has_section = bool(section)
            recovered = False
            if has_section:
                # New medicine group: name must be on this row.
                current_section = section
                if name:
                    current_name = name
                else:
                    current_name = None
            elif name:
                current_name = name
            elif current_name and form:
                # Continuation row of the current medicine group.
                name = current_name
                recovered = True
            elif not form and not name:
                # Price/unit/date-only fragment: orphan, keep raw for
                # quarantine accounting downstream.
                rows.append({
                    "_line": raw,
                    "_page": pno + 1,
                    "_recovered": False,
                    "_raw": raw,
                    "_outcome_hint": "no_name_fragment",
                })
                continue
            else:
                # Form text but no name and no current group: orphan.
                rows.append({
                    "_line": raw,
                    "_page": pno + 1,
                    "_recovered": False,
                    "_raw": raw,
                    "_outcome_hint": "missing_identity",
                })
                continue

            if not name:
                rows.append({
                    "_line": raw,
                    "_page": pno + 1,
                    "_recovered": False,
                    "_raw": raw,
                    "_outcome_hint": "missing_identity",
                })
                continue

            # Heading-only rows (section titles like "1.3 Preoperative
            # medication") carry a name fragment but no form/unit/price.
            # They are confirmed non-data: skip without emitting a row.
            if not form and not unit and not price:
                continue

            # Annotation/footnote rows: long prose in the form column
            # with no digit and no price (e.g. "All licenced oral liquid
            # dosage forms and strengths"). Emitted as quarantined
            # observations, never staged as identities.
            form_words = form.split()
            if len(form_words) >= 5 and not any(ch.isdigit() for ch in form) and not price:
                rows.append({
                    "_line": raw,
                    "_page": pno + 1,
                    "_recovered": False,
                    "_raw": raw,
                    "_outcome_hint": "annotation",
                })
                continue

            identity = " ".join(p for p in (name, form) if p).strip()
            rows.append({
                "_line": identity,
                "_page": pno + 1,
                "_recovered": recovered,
                "_raw": raw,
                "_outcome_hint": "recovered" if recovered else "direct",
                "_section": current_section or "",
                "_unit": unit,
                "_price": price,
                "_so": so,
                "_date": date,
            })

    # Join wrapped fixed-dose-combination fragments: when a row's text
    # has unbalanced parentheses (combination split across visual lines,
    # e.g. "Lignocaine (A) + Injection 1% (A) + 1:200000 (5" continuing
    # as "Adrenaline (B) mcg/ml) (B)"), append the next row's text.
    joined_rows: list[dict] = []
    i = 0
    while i < len(rows):
        row = rows[i]
        if row["_outcome_hint"] in ("direct", "recovered"):
            while (
                row["_line"].count("(") > row["_line"].count(")")
                and i + 1 < len(rows)
                and rows[i + 1]["_outcome_hint"] in ("direct", "recovered")
            ):
                i += 1
                row["_line"] = (row["_line"] + " " + rows[i]["_line"]).strip()
                row["_raw"] = (row["_raw"] + " " + rows[i]["_raw"]).strip()
        joined_rows.append(row)
        i += 1
    return joined_rows
