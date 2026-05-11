"""
USAF_STRSOH mapper — State Teachers Retirement System of Ohio

Responsibility: EXTRACT + TRANSFORM.
  Opens the downloaded PDF, extracts the "Overall Asset Mix" table, and
  merges results into the output history DataFrame.

PDF page 1 structure — "OVERALL ASSET MIX" table:
  Header row:     Market Value | Actual | Market Value | Actual | Neutral | ...
  Sub-header row: June 30, YYYY (prior) | Weight | Month DD, YYYY (current) | Weight | Weight
  Data rows:      Label | Prior MV | Prior Actual% | Current MV | Current Actual% | Neutral%

Column detection (context-based, not positional):
  - Current Market Value  → anchored by the current-period month name in the sub-header row
                            (e.g. "February" uniquely identifies it vs. "June" = prior period)
  - Target Allocation     → "Neutral" header word
  - Actual Allocation     → "Actual" header between MV anchor and Neutral

Section-context row mapping:
  The table is divided into sections detected by their headers:
    "Fixed Income:"            → fixed_income
    "Equities:"                → equities
    "Alternative Investments:" → alternatives
  Section headers are detected by TWO signals:
    1. Label ends with ":"  (current PDF convention)
    2. Label has NO words in numeric columns  (future-proof: catches dropped ":")
  Rows are matched using _LABEL_MAP which ties section context + label prefixes
  to output keys — so the same generic word (e.g. "Total") maps correctly within
  each section and not outside it.

Multi-label mapping with schema fidelity:
  Each output key lists all known historical labels from evidence in the
  reference DATA file and STRS Ohio investment plan PDFs:

  OTHERALTERNATIVES:
    2022-11 → 2025-05: "Opportunistic/Diversified"  (confirmed: Fiscal 2024 Investment Plan)
    2025-06 onward:    row absent — all three metrics are blank.
    "Private Credit" (introduced 2025-06) is a DIFFERENT asset class with no
    schema slot and must NOT be mapped here.

  ALTERNATIVES:
    2022-11 → 2025-05: "Total Alternative Investments"  (= PRIVATEEQUITY + OTHERALTERNATIVES)
    2025-06 onward:    "Liquid Alternatives"  (restructured; much smaller amount)

pdfplumber number-split reconstruction:
  Current MV values may be split at PDF column boundaries, e.g.:
    "2" + "0,652,386,011" → 20,652,386,011
    "1" + ",529,777,579"  → 1,529,777,579
  Fix: collect all words in the MV x-range, join text, strip $/%/commas/spaces.

Output: 36 value columns (> 20 → loaded from headers.json).
  cols  1-12: LEVEL       (full dollar amount)
  cols 13-24: ACTUAL ALLOCATION  (%)
  cols 25-36: TARGET ALLOCATION  (Neutral Weight %)

Asset class order: CASH, GLOBALBONDS, BILLS, BONDS, DOMESTICEQUITIES, GLOBALEQUITIES,
  EQUITIES, REALESTATE, PRIVATEEQUITY, OTHERALTERNATIVES, ALTERNATIVES, TOTAL
"""

import json
import os
import re
import sys

import pandas as pd

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

with open(os.path.join(os.path.dirname(__file__), "headers.json")) as _f:
    COLUMN_HEADERS = json.load(_f)

_ASSET_CLASSES = [
    "CASH", "GLOBALBONDS", "BILLS", "BONDS",
    "DOMESTICEQUITIES", "GLOBALEQUITIES", "EQUITIES",
    "REALESTATE", "PRIVATEEQUITY", "OTHERALTERNATIVES", "ALTERNATIVES", "TOTAL",
]

_COL_MAP = (
    [(key, "level",  i + 1)  for i, key in enumerate(_ASSET_CLASSES)]
    + [(key, "actual", i + 13) for i, key in enumerate(_ASSET_CLASSES)]
    + [(key, "target", i + 25) for i, key in enumerate(_ASSET_CLASSES)]
)

_MONTH_NUM = {
    "january": "01", "february": "02", "march": "03", "april": "04",
    "may": "05", "june": "06", "july": "07", "august": "08",
    "september": "09", "october": "10", "november": "11", "december": "12",
}

_MONTH_RE = re.compile(
    r"(January|February|March|April|May|June|July|August|"
    r"September|October|November|December)\s+\d+,\s*(\d{4})",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Section-context mapping
# ---------------------------------------------------------------------------
# (required_section | None, label_prefixes[], output_key)
#   required_section=None → matches in any section context
#   required_section=X    → only matches while inside section X
#
# Multiple prefixes per key cover renamed labels across PDF versions.
# Evidence for historical labels: reference DATA file + Fiscal 2024 Investment Plan.
# ---------------------------------------------------------------------------
_LABEL_MAP = [
    # Independent rows — not inside any named section
    (None,           ["LIQUIDITY RESERVES"],                              "CASH"),
    (None,           ["REAL ESTATE"],                                     "REALESTATE"),
    (None,           ["TOTAL FUND", "TOTAL PORTFOLIO"],                   "TOTAL"),

    # ── Fixed Income section ────────────────────────────────────────────────
    ("fixed_income", ["CORE PLUS FIXED INCOME", "CORE FIXED INCOME",
                      "CORE PLUS"],                                       "GLOBALBONDS"),
    ("fixed_income", ["LIQUID TREASURY", "SHORT TREASURY",
                      "TREASURY BILLS"],                                  "BILLS"),
    ("fixed_income", ["TOTAL FIXED INCOME", "TOTAL FIXED"],              "BONDS"),

    # ── Equities section ────────────────────────────────────────────────────
    ("equities",     ["DOMESTIC EQUITIES", "US EQUITIES",
                      "DOMESTIC EQUITY"],                                 "DOMESTICEQUITIES"),
    ("equities",     ["INTERNATIONAL", "GLOBAL EQUITIES",
                      "INTERNATIONAL EQUITIES"],                          "GLOBALEQUITIES"),
    ("equities",     ["TOTAL EQUITIES", "TOTAL EQUITY"],                 "EQUITIES"),

    # ── Alternative Investments section ─────────────────────────────────────
    ("alternatives", ["PRIVATE EQUITY"],                                  "PRIVATEEQUITY"),

    # OTHERALTERNATIVES: only populated when this concept appears by name.
    # Historical: "Opportunistic/Diversified" (2022–2025), target 10%.
    # Current (2025-06+): row absent → all three metrics blank.
    # "Private Credit" is a DIFFERENT asset class — NOT mapped here.
    ("alternatives", ["OPPORTUNISTIC/DIVERSIFIED", "OPPORTUNISTIC / DIVERSIFIED",
                      "OPPORTUNISTIC",
                      "OTHER ALTERNATIVES"],                              "OTHERALTERNATIVES"),

    # ALTERNATIVES:
    # Historical: "Total Alternative Investments" (= PE + Opp/Div, target 19%).
    # Current: "Liquid Alternatives" (small liquid sleeve, target ~1.75%).
    ("alternatives", ["TOTAL ALTERNATIVE INVESTMENTS", "TOTAL ALTERNATIVES",
                      "LIQUID ALTERNATIVES", "LIQUID ALTS",
                      "LIQUID ALTERNATIVE"],                              "ALTERNATIVES"),
]

# Section header patterns — broad keywords so renamed headers still match
_SECTION_PATTERNS = [
    ("FIXED INCOME", "fixed_income"),
    ("EQUIT",        "equities"),       # "Equities:", "Equity Investments:"
    ("ALTERNATIVE",  "alternatives"),   # "Alternative Investments:", "Alternatives:"
]


# ---------------------------------------------------------------------------
# PDF extraction helpers
# ---------------------------------------------------------------------------

def _detect_section(label: str, has_numeric_data: bool) -> str | None:
    """
    Detect whether a row is a section header and return its context name.

    Two signals — either is sufficient:
      1. Label ends with ":"  (explicit section marker, current PDF convention)
      2. Label has NO words in numeric columns  (future-proof; catches dropped ":")
         but only when the label also matches a known section keyword to avoid
         false-positives on blank data rows.
    """
    clean = label.strip()
    if not clean:
        return None
    is_colon_header  = clean.endswith(":")
    is_data_free_row = not has_numeric_data
    if not is_colon_header and not is_data_free_row:
        return None
    upper = clean.upper()
    for pattern, section in _SECTION_PATTERNS:
        if pattern in upper:
            return section
    return None


def _row_key(label: str, section: str | None) -> str | None:
    """Map a label + section context to an output key."""
    upper = label.strip().upper()
    for req_section, prefixes, key in _LABEL_MAP:
        if req_section and req_section != section:
            continue
        for prefix in prefixes:
            if upper.startswith(prefix):
                return key
    return None


def _parse_mv(text: str) -> float | None:
    """Reconstruct market value from possibly split word tokens (strips $, commas, spaces)."""
    cleaned = re.sub(r"[$,\s]", "", text)
    try:
        return float(cleaned)
    except ValueError:
        return None


def _parse_pct(text: str) -> float | None:
    """Parse a percentage string (with or without % sign)."""
    cleaned = re.sub(r"[%,\s]", "", text)
    try:
        return float(cleaned)
    except ValueError:
        return None


def _group_words_by_row(words: list, tol: float = 1.5) -> dict:
    """Group pdfplumber word dicts by row using top-coordinate proximity (tol px)."""
    row_map = {}
    for w in sorted(words, key=lambda x: x["top"]):
        matched = next((t for t in row_map if abs(w["top"] - t) <= tol), None)
        if matched is not None:
            row_map[matched].append(w)
        else:
            row_map[w["top"]] = [w]
    return dict(sorted(row_map.items()))


def _find_col_bounds(words: list, current_month: str) -> dict:
    """
    Derive column x-boundaries using semantic context — not ordinal position.

    1. Current Market Value column:
       Anchored by the current-period month name (e.g. "February") found in
       the sub-header row. This unambiguously identifies the current-period
       column even if the prior/current columns are ever reordered, because
       the prior period always uses a different month (fiscal year start).

    2. Target Allocation column:
       Anchored by the "Neutral" header word — "Neutral Weight" = target.

    3. Actual Allocation column:
       The "Actual" header word that lies between anchors 1 and 2.
    """
    sub_header = [w for w in words if 100 < w["top"] < 150]
    col_labels  = [w for w in words if w["top"] < 125]

    # Step 1 — current-period month in sub-header → current MV anchor
    cur_month_words = [w for w in sub_header if w["text"].lower() == current_month.lower()]
    if cur_month_words:
        x_cur_mv = cur_month_words[0]["x0"]
        print(f"[mapper] Current-period '{current_month}' sub-header at x={x_cur_mv:.1f} → Market Value column")
    else:
        markets = sorted([w for w in col_labels if w["text"] == "Market"], key=lambda w: w["x0"])
        x_cur_mv = markets[-1]["x0"] if markets else 303.0
        print(f"[mapper] WARNING: '{current_month}' not in sub-header; fallback x={x_cur_mv:.1f}")

    # Step 2 — "Neutral" header → Target Allocation column
    neutrals = [w for w in col_labels if w["text"] == "Neutral"]
    x_neutral = neutrals[0]["x0"] if neutrals else 413.0
    print(f"[mapper] 'Neutral' header at x={x_neutral:.1f} → Target Allocation column")

    # Step 3 — "Actual" between MV anchor and Neutral → Actual Allocation column
    actuals_between = sorted(
        [w for w in col_labels if w["text"] == "Actual"
         and x_cur_mv < w["x0"] < x_neutral],
        key=lambda w: w["x0"],
    )
    if actuals_between:
        x_cur_act = actuals_between[0]["x0"]
    else:
        all_actuals = sorted(
            [w for w in col_labels if w["text"] == "Actual" and w["x0"] < x_neutral],
            key=lambda w: w["x0"],
        )
        x_cur_act = all_actuals[-1]["x0"] if all_actuals else 375.0
        print(f"[mapper] WARNING: 'Actual' not found between MV and Neutral; fallback x={x_cur_act:.1f}")
    print(f"[mapper] 'Actual' header at x={x_cur_act:.1f} → Actual Allocation column")

    return {
        "cur_mv_start":  x_cur_mv  - 15,  # extend left to capture "$" signs
        "cur_mv_end":    x_cur_act - 5,
        "cur_act_start": x_cur_act - 5,
        "cur_act_end":   x_neutral - 5,
        "neutral_start": x_neutral - 5,
        "neutral_end":   x_neutral + 55,   # stop before Relative Weight columns
    }


def _extract_pdf(pdf_path: str) -> dict | None:
    """
    Open the downloaded PDF and extract the Overall Asset Mix table.
    Returns {"date": "YYYY-MM", "rows": {key: {"level", "actual", "target"}, ...}}
    """
    import pdfplumber

    with pdfplumber.open(pdf_path) as pdf:
        page = pdf.pages[0]
        words = page.extract_words()

    # Period from page title (top < 90)
    title_text = " ".join(
        w["text"] for w in sorted(
            [w for w in words if w["top"] < 90],
            key=lambda w: w["top"] * 1000 + w["x0"],
        )
    )
    m = _MONTH_RE.search(title_text)
    if not m:
        print("[mapper] WARNING: could not find period in PDF")
        return None
    month_num     = _MONTH_NUM.get(m.group(1).lower())
    period        = f"{m.group(2)}-{month_num}"
    current_month = m.group(1)
    print(f"[mapper] Period extracted: {period}")

    bounds     = _find_col_bounds(words, current_month)
    row_groups = _group_words_by_row(words)

    extracted = {}
    current_section = None

    for _top, row_words in row_groups.items():
        label_words = sorted(
            [w for w in row_words if w["x0"] < 180], key=lambda w: w["x0"]
        )
        numeric_words   = [w for w in row_words if w["x0"] > bounds["cur_mv_start"]]
        has_numeric_data = len(numeric_words) > 0

        label = " ".join(w["text"] for w in label_words)

        new_section = _detect_section(label, has_numeric_data)
        if new_section:
            current_section = new_section
            print(f"[mapper] Section: {label!r} → context={current_section}")
            continue

        key = _row_key(label, current_section)
        if not key:
            continue

        # Current MV — join split tokens, strip $/%/commas/spaces
        mv_words = sorted(
            [w for w in row_words if bounds["cur_mv_start"] < w["x0"] < bounds["cur_mv_end"]],
            key=lambda w: w["x0"],
        )
        level = _parse_mv("".join(w["text"] for w in mv_words))

        act_words = [w for w in row_words if bounds["cur_act_start"] < w["x0"] < bounds["cur_act_end"]]
        actual    = _parse_pct("".join(w["text"] for w in act_words)) if act_words else None

        neu_words = [w for w in row_words if bounds["neutral_start"] < w["x0"] < bounds["neutral_end"]]
        target    = _parse_pct("".join(w["text"] for w in neu_words)) if neu_words else None

        extracted[key] = {"level": level, "actual": actual, "target": target}
        print(f"[mapper]   {key}: level={level}, actual={actual}, target={target}")

    return {"date": period, "rows": extracted}


# ---------------------------------------------------------------------------
# Output transformation
# ---------------------------------------------------------------------------

def _record_to_row(record: dict) -> list:
    """Convert one extracted record to a 37-element output row [date, v1…v36]."""
    row = [record["date"]] + [None] * 36
    for key, metric, col_idx in _COL_MAP:
        entry = record.get("rows", {}).get(key, {})
        row[col_idx] = entry.get(metric)
    return row


def map_to_output(pdf_path: str, existing_path: str = None) -> pd.DataFrame:
    """
    Extract data from the downloaded PDF and merge into existing history.

    pdf_path:      path returned by scraper.fetch_data()
    existing_path: path to existing DATA xlsx (rows 0/1 = headers, row 2+ = data)
    Returns DataFrame with 2 header rows followed by merged, date-sorted data rows.
    """
    existing_rows = {}

    if existing_path and os.path.exists(existing_path):
        ex = pd.read_excel(existing_path, header=None)
        for _, r in ex.iloc[2:].iterrows():
            date_val = str(r.iloc[0]) if pd.notna(r.iloc[0]) else None
            if date_val:
                existing_rows[date_val] = list(r)
        print(f"[mapper] Loaded {len(existing_rows)} existing rows from {existing_path}")

    record = _extract_pdf(pdf_path)
    if record:
        row = _record_to_row(record)
        existing_rows[record["date"]] = row
        print(f"[mapper] Mapped {record['date']}")
    else:
        print("[mapper] WARNING: PDF extraction returned no data")

    sorted_rows = [existing_rows[d] for d in sorted(existing_rows)]
    all_rows    = [COLUMN_HEADERS["codes"], COLUMN_HEADERS["descriptions"]] + sorted_rows
    return pd.DataFrame(all_rows)


def build_metadata_rows() -> list:
    codes = COLUMN_HEADERS["codes"][1:]
    descs = COLUMN_HEADERS["descriptions"][1:]
    rows  = []
    for code, desc in zip(codes, descs):
        unit = "$" if ".LEVEL." in code else "%"
        rows.append({
            "CODE":              code,
            "DESCRIPTION":       desc,
            "FREQUENCY":         "Monthly",
            "UNIT":              unit,
            "SOURCE_NAME":       "State Teachers Retirement System of Ohio",
            "SOURCE_URL":        "https://www.strsoh.org/about/reports.html",
            "DATASET":           "USAF_STRSOH",
            "NEXT_RELEASE_DATE": "",
        })
    return rows
