"""Document classification and non-invoice structure (agreements, registers, notices)."""
from __future__ import annotations

import re

from app.extraction.fields import LineRef
from app.extraction.models import field, missing, source, warning
from app.extraction.tables import Table

DOC_TYPES = ("invoice", "credit_note", "gst_registration", "agreement", "notice", "gst_register",
             "receiving_log", "other")

# Ordered: the first rule whose pattern matches the document's title area wins.
_TITLE_RULES: list[tuple[str, re.Pattern]] = [
    ("credit_note", re.compile(r"\b(credit\s+note|credit\s+memo)\b", re.I)),
    ("gst_registration", re.compile(r"\b(gst\s+registration|registration\s+(record|certificate)|"
                                    r"certificate\s+of\s+registration)\b", re.I)),
    ("receiving_log", re.compile(r"\b(receiving|goods\s+received|grn|receipt\s+log|tally\s+sheet)\b", re.I)),
    ("gst_register", re.compile(r"\b(register|gstr-?\d|sales\s+book|purchase\s+book|ledger)\b", re.I)),
    ("agreement", re.compile(r"\b(agreement|contract|terms\s+and\s+conditions|master\s+services)\b", re.I)),
    ("notice", re.compile(r"\b(notice|notification|intimation)\b", re.I)),
    ("invoice", re.compile(r"\b(invoice|bill\s+of\s+supply|tax\s+invoice|delivery\s+challan)\b", re.I)),
]


def title_field(lines: list[LineRef], document_id: str) -> dict:
    first_page = [r for r in lines if r.page_no == lines[0].page_no] if lines else []
    if not first_page:
        return missing()
    # tallest line among the first few is the title
    head = first_page[:6]
    best = max(head, key=lambda r: sum(w.h for w in r.line.words) / len(r.line.words))
    return field(best.line.plain, raw=best.line.plain, confidence=best.line.conf,
                 src=source(document_id, best.page_no, best.line.bbox(), best.line.plain))


def classify(lines: list[LineRef], tables: list[Table], title: str | None) -> tuple[str, str]:
    """Return (doc_type, reason)."""
    # The title is the strongest signal; the first lines are only consulted if it is silent.
    for scope, text in (("title", title or ""), ("header", " ".join(r.line.plain for r in lines[:3]))):
        for doc_type, pat in _TITLE_RULES:
            m = pat.search(text)
            if m:
                return doc_type, f"{scope} contains '{m.group(0)}'"
    body = " ".join(r.line.plain for r in lines[:200])
    if re.search(r"\b(amount\s+due|grand\s+total|invoice\s+(no|number))\b", body, re.I):
        return "invoice", "summary labels typical of an invoice"
    if sum(1 for r in lines if _TOP_SECTION.match(r.line.plain)) >= 3:
        return "agreement", "numbered clauses"
    return "other", "no rule matched"


# ----------------------------------------------------------------------------- agreements
_TOP_SECTION = re.compile(r"^(?P<num>\d{1,3})\.\s+(?P<title>[A-Z][^.]{2,90})$")
_SUB_SECTION = re.compile(r"^(?P<num>\d{1,3}\.\d{1,3})\.?\s+(?P<title>[A-Z][^.]{2,80})$")


def section_heading(line_text: str) -> tuple[int, str] | None:
    """(level, heading) for numbered headings like ``13. Schedule C: ...`` / ``13.2 Operative``."""
    text = line_text.strip()
    if len(text.split()) > 12:
        return None
    if _SUB_SECTION.match(text):
        return 2, text
    if _TOP_SECTION.match(text):
        return 1, text
    return None


def sections(lines: list[LineRef], document_id: str) -> list[dict]:
    out = []
    for ref in lines:
        h = section_heading(ref.line.plain)
        if h:
            level, heading = h
            out.append({"heading": heading, "level": level, "page": ref.page_no,
                        "source": source(document_id, ref.page_no, ref.line.bbox(), heading)})
    return out


# ----------------------------------------------------------------------------- registers
_RECORDS_RE = re.compile(r"records?\s+(\d+)\s+(?:to|-)\s+(\d+)\s+of\s+(\d+)", re.I)


def register_checks(lines: list[LineRef], tables: list[Table], document_id: str) -> list[dict]:
    """Compare the printed 'Records a to b of N' footers with the rows actually extracted."""
    warnings: list[dict] = []
    total_rows = sum(len(t.rows) for t in tables)
    declared = None
    for ref in lines:
        m = _RECORDS_RE.search(ref.line.plain)
        if not m:
            continue
        a, b, n = (int(x) for x in m.groups())
        declared = n
        page_rows = sum(len(t.rows) for t in tables if t.page_no == ref.page_no)
        if page_rows != b - a + 1:
            warnings.append(warning(
                "row_count_mismatch", "review",
                f"Page {ref.page_no} footer declares records {a}-{b} ({b - a + 1} rows) but {page_rows} rows "
                "were extracted.", source(document_id, ref.page_no, ref.line.bbox(), ref.line.plain)))
    if declared is not None and declared != total_rows:
        warnings.append(warning("row_count_mismatch", "review",
                                f"Register declares {declared} records; {total_rows} rows were extracted.", None))
    return warnings
