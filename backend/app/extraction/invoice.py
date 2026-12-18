"""Generic, label-based invoice / credit-note parser with reconciliation.

Nothing here knows about specific vendors or layouts: header fields come from labels
(``Invoice no``, ``Document no.``, ``Date``, ``Currency``), line items from detected tables
whose header names identify the columns, and totals from summary labels. Reconciliation
*reports* differences (rows vs subtotal, subtotal + tax + charges vs printed total, qty x rate
vs amount per row) and never alters a printed value. Missing values stay ``null``.
"""
from __future__ import annotations

import re
from decimal import Decimal

from app.extraction.fields import KeyValue, LineRef, key_value
from app.extraction.models import field, missing, source, warning
from app.extraction.tables import Table, TableRow
from app.extraction.values import (
    find_amounts,
    find_date,
    is_amount_like,
    money,
    parse_amount,
    parse_percent,
    parse_quantity,
)

_INVOICE_NO_LABEL = re.compile(
    r"^(tax\s+)?(invoice|document|doc|bill|credit\s+note|debit\s+note|cn)\s*(no\.?|number|#|ref(erence)?)$", re.I)
_INVOICE_NO_TITLE = re.compile(
    r"\b(?:invoice|credit\s+note|bill)\s*(?:no\.?|number|#)?\s*[:\-]?\s*([A-Z0-9][A-Z0-9/\-]*\d[A-Z0-9/\-]*)\b", re.I)
_DATE_LABEL = re.compile(r"^(invoice\s+|document\s+|doc\s+|bill\s+|issue\s+)?date(d)?$", re.I)
_ORIGINAL_REF_LABEL = re.compile(r"original\s+(invoice|bill|document)|against\s+invoice|ref(erence)?\s+invoice", re.I)
_CURRENCY_RE = re.compile(r"\b(INR|USD|EUR|GBP|AED|SGD|AUD|CAD)\b")

_SUBTOTAL_RE = re.compile(r"^\s*(sub\s*-?\s*total|net\s+taxable(\s+value)?|taxable\s+value|total\s+taxable"
                          r"(\s+value)?|net\s+amount|total\s+before\s+tax)\b", re.I)
_PAGE_SUBTOTAL_RE = re.compile(r"^\s*page\s+sub\s*-?\s*total", re.I)
_TAX_RE = re.compile(r"^\s*(igst|cgst|sgst|utgst|gst|vat|tax|cess)\b(?!\s+(invoice|and\b))", re.I)
_TOTAL_RE = re.compile(r"^\s*(amount\s+due|grand\s+total|invoice\s+total|total\s+amount|printed\s+total|"
                       r"balance\s+due|total\s+payable|amount\s+payable|total)\b", re.I)
_CHARGE_RE = re.compile(r"^\s*(handling|freight|shipping|packing|packaging|delivery(\s+charges?)?|insurance|"
                        r"round(ing)?\s*-?\s*off|discount|other\s+charges?|carriage)\b", re.I)

_TOLERANCE = Decimal("0.01")
_ROW_TOLERANCE = Decimal("0.50")


def _percent_value(text: str) -> float | None:
    pct = parse_percent(text)
    return float(pct) if pct is not None else None


def _cents(v: Decimal | None) -> str:
    return "n/a" if v is None else f"{v:,.2f}"


def amount_column(t: Table) -> int | None:
    """Line-amount column: by header name, else (OCR-damaged header) the rightmost column whose
    cells are predominantly money-formatted."""
    by_name = t.col(r"taxable|amount|line\s+total|value|total")
    if by_name is not None:
        return by_name
    for i in range(len(t.header) - 1, -1, -1):
        cells = [r.cells[i] for r in t.rows if r.cells[i]]
        if len(cells) >= max(1, 0.7 * len(t.rows)) and \
                sum(1 for c in cells if is_amount_like(c)) >= 0.8 * len(cells):
            return i
    return None


def is_item_table(t: Table) -> bool:
    return amount_column(t) is not None and \
        (t.col(r"desc|particular|goods|item|product|service") is not None or t.col(r"qty|quantity") is not None)


class InvoiceParser:
    def __init__(self, document_id: str, lines: list[LineRef], tables: list[Table], is_credit_note: bool):
        self.doc = document_id
        self.lines = lines
        self.tables = tables
        self.is_credit_note = is_credit_note
        self.warnings: list[dict] = []
        self.kvs: list[KeyValue] = [kv for kv in (key_value(r) for r in lines) if kv]

    # ------------------------------------------------------------------ header fields
    def _kv_field(self, kv: KeyValue, value) -> dict:
        return field(value, raw=kv.value, confidence=kv.conf,
                     src=source(self.doc, kv.ref.page_no, kv.value_bbox(), kv.ref.line.plain))

    def invoice_number(self) -> dict:
        for kv in self.kvs:
            if _INVOICE_NO_LABEL.match(kv.label):
                return self._kv_field(kv, kv.value.split()[0])
        for ref in self.lines[:8]:
            m = _INVOICE_NO_TITLE.search(ref.line.plain)
            if m:
                return field(m.group(1), raw=ref.line.plain, confidence=ref.line.conf,
                             src=source(self.doc, ref.page_no, ref.line.bbox(), ref.line.plain))
        return missing()

    def date(self) -> dict:
        for kv in self.kvs:
            if _DATE_LABEL.match(kv.label):
                d = find_date(kv.value)
                if d:
                    return self._kv_field(kv, d[0]) | {"raw": d[1]}
        for ref in self.lines[:8]:  # header strip such as "NST-441 | 02 DEC 2026 | INR"
            d = find_date(ref.line.plain)
            if d:
                return field(d[0], raw=d[1], confidence=ref.line.conf,
                             src=source(self.doc, ref.page_no, ref.line.bbox(), ref.line.plain))
        return missing()

    def currency(self) -> dict:
        for ref in self.lines:
            m = re.search(r"currency\s*:?\s*([A-Z]{3})\b", ref.line.plain, re.I)
            if m:
                return field(m.group(1).upper(), raw=m.group(0), confidence=ref.line.conf,
                             src=source(self.doc, ref.page_no, ref.line.bbox(), ref.line.plain))
        for ref in self.lines[:8] + [r for r in self.lines if r.line.id in {t.header_line_id for t in self.tables}]:
            m = _CURRENCY_RE.search(ref.line.plain)
            if m:
                return field(m.group(1), raw=m.group(0), confidence=ref.line.conf * 0.9,
                             src=source(self.doc, ref.page_no, ref.line.bbox(), ref.line.plain))
        return missing()

    def original_invoice_ref(self) -> dict:
        if not self.is_credit_note:
            return missing()
        for kv in self.kvs:
            if _ORIGINAL_REF_LABEL.search(kv.label):
                return self._kv_field(kv, kv.value.split()[0])
        return missing()

    # ------------------------------------------------------------------ line items
    def line_items(self) -> list[tuple[dict, TableRow, Table]]:
        items = []
        n = 0
        for t in self.tables:
            if not is_item_table(t):
                continue
            c_amount = amount_column(t)
            c_tax = t.col(r"^gst$|^igst|tax\s*%|tax\s+rate|gst\s*%|^gst\b")
            c_rate = next((i for i, h in enumerate(t.header) if re.search(r"rate|price", h, re.I) and i != c_tax), None)
            c_qty = t.col(r"qty|quantity")
            c_unit = t.col(r"^uom$|^unit$|^units$|unit\s+of")
            c_desc = t.col(r"desc|particular|goods|product|service|item\b")
            c_sku = t.col(r"sku|item\s+code|part\s+no|code")
            c_hsn = t.col(r"hsn|sac")
            for row in t.rows:
                n += 1
                items.append((self._item(n, t, row, c_sku, c_desc, c_hsn, c_qty, c_unit, c_rate, c_tax, c_amount),
                              row, t))
        return items

    def _cell(self, t: Table, row: TableRow, i: int | None, parse=None):
        if i is None or not row.cells[i]:
            return missing(), None
        raw = row.cells[i]
        src = source(self.doc, t.page_no, row.cell_bbox(i), raw)
        conf = row.cell_conf(i)
        if parse is None:
            return field(raw, raw=raw, confidence=conf, src=src), raw
        value = parse(raw)
        if value is None:
            return field(None, raw=raw, status="illegible" if conf < 0.6 else "ambiguous",
                         confidence=conf, src=src), None
        return field(value, raw=raw, confidence=conf, src=src), value

    def _item(self, n, t, row, c_sku, c_desc, c_hsn, c_qty, c_unit, c_rate, c_tax, c_amount) -> dict:
        ocr = any(w.conf < 1.0 for w in row.words)
        sku, _ = self._cell(t, row, c_sku)
        desc, _ = self._cell(t, row, c_desc)
        hsn, _ = self._cell(t, row, c_hsn)
        rate_f, _ = self._cell(t, row, c_rate, lambda s: money(parse_amount(s)))
        tax_f, _ = self._cell(t, row, c_tax, _percent_value)
        amt_f, _ = self._cell(t, row, c_amount, lambda s: money(parse_amount(s)))
        qty_f, unit_f = missing(), missing()
        if c_qty is not None and row.cells[c_qty]:
            raw = row.cells[c_qty]
            src = source(self.doc, t.page_no, row.cell_bbox(c_qty), raw)
            conf = row.cell_conf(c_qty)
            q, unit, repaired = parse_quantity(raw, ocr=ocr)
            if q is None:
                qty_f = field(None, raw=raw, status="illegible" if conf < 0.6 else "ambiguous",
                              confidence=conf, src=src)
            else:
                qty_f = field(float(q), raw=raw, confidence=conf * (0.7 if repaired else 1.0), src=src)
                if repaired:
                    qty_f["ocr_repaired"] = True
                if unit:
                    unit_f = field(unit.upper(), raw=raw, confidence=conf, src=src)
        if c_unit is not None and row.cells[c_unit]:
            unit_f, _ = self._cell(t, row, c_unit)
        return {
            "row": n, "sku": sku, "description": desc, "hsn": hsn, "quantity": qty_f, "unit": unit_f,
            "unit_price": rate_f, "tax_rate": tax_f, "amount": amt_f,
            "source": source(self.doc, t.page_no, row.bbox(), row.anchor()),
        }

    # ------------------------------------------------------------------ totals
    def totals(self, item_line_ids: set[str]) -> dict:
        subtotal = tax = total = None
        tax_parts: list[tuple[Decimal, LineRef, str]] = []
        charges: list[dict] = []
        for ref in self.lines:
            if ref.line.id in item_line_ids:
                continue
            text = ref.line.plain
            amounts = [(v, r) for v, r in find_amounts(text) if is_amount_like(r)]
            if not amounts:
                continue
            value, raw = amounts[-1] if not _PAGE_SUBTOTAL_RE.match(text) else amounts[0]
            src = source(self.doc, ref.page_no, ref.line.bbox(), text)
            if _PAGE_SUBTOTAL_RE.match(text):
                self.warnings.append(warning(
                    "page_subtotal_not_total", "info",
                    f"Page {ref.page_no} subtotal {_cents(value)} is a per-page figure and was not used as the "
                    "invoice total.", src))
            elif _SUBTOTAL_RE.match(text):
                subtotal = (value, raw, ref)
            elif _TOTAL_RE.match(text):
                total = (value, raw, ref)
            elif _CHARGE_RE.match(text):
                label = re.split(r"[:\d(]", text, maxsplit=1)[0].strip().rstrip("-").strip()
                charges.append({"label": label, "amount": field(money(value), raw=raw,
                                                                confidence=ref.line.conf, src=src),
                                "_value": value})
            elif _TAX_RE.match(text):
                tax_parts.append((value, ref, raw))
        if tax_parts:
            tax_total = sum((v for v, _, _ in tax_parts), Decimal("0"))
            ref0 = tax_parts[-1][1]
            tax = (tax_total, " + ".join(r for _, _, r in tax_parts), ref0)

        def to_field(t):
            if t is None:
                return missing(), None
            v, raw, ref = t
            return field(money(v), raw=raw, confidence=ref.line.conf,
                         src=source(self.doc, ref.page_no, ref.line.bbox(), ref.line.plain)), v

        sub_f, sub_v = to_field(subtotal)
        tax_f, tax_v = to_field(tax)
        tot_f, tot_v = to_field(total)
        return {"subtotal": sub_f, "tax": tax_f, "total": tot_f, "other_charges": charges,
                "_values": (sub_v, tax_v, tot_v)}

    # ------------------------------------------------------------------ reconciliation
    def reconcile(self, items: list[tuple[dict, TableRow, Table]], totals: dict) -> dict:
        checks: list[str] = []
        sub_v, tax_v, tot_v = totals["_values"]
        charge_v = [c["_value"] for c in totals["other_charges"]]

        for item, _, _ in items:
            q, r, a = item["quantity"]["value"], item["unit_price"]["value"], item["amount"]["value"]
            if q is not None and r is not None and a is not None:
                expected = (Decimal(str(q)) * Decimal(str(r))).quantize(Decimal("0.01"))
                # half a unit of the printed precision absorbs rate rounding only
                if abs(expected - Decimal(str(a))) > _ROW_TOLERANCE:
                    self.warnings.append(warning(
                        "row_arithmetic_mismatch", "warning",
                        f"Row {item['row']}: quantity {q:g} x unit price {r:,.2f} = {expected:,.2f}, "
                        f"but the printed amount is {a:,.2f}.", item["source"]))

        amounts = [it["amount"]["value"] for it, _, _ in items]
        rows_sum = None
        if amounts and all(a is not None for a in amounts):
            rows_sum = sum((Decimal(str(a)) for a in amounts), Decimal("0"))
            checks.append(f"{len(amounts)} line amounts sum to {_cents(rows_sum)}")
        elif amounts:
            checks.append(f"{sum(a is None for a in amounts)} of {len(amounts)} line amounts unreadable; "
                          "rows were not summed")

        if rows_sum is not None and sub_v is not None:
            if abs(rows_sum - sub_v) > _TOLERANCE:
                self.warnings.append(warning(
                    "subtotal_mismatch", "review",
                    f"Line items sum to {_cents(rows_sum)} but the printed subtotal is {_cents(sub_v)} "
                    f"(difference {_cents(sub_v - rows_sum)}).", totals["subtotal"]["source"]))
                checks.append(f"rows sum {_cents(rows_sum)} != printed subtotal {_cents(sub_v)}")
            else:
                checks.append(f"rows sum matches printed subtotal {_cents(sub_v)}")

        base = sub_v if sub_v is not None else rows_sum
        expected = None
        if base is not None:
            expected = base + (tax_v or Decimal("0")) + sum(charge_v, Decimal("0"))
            parts = [f"{'subtotal' if sub_v is not None else 'rows sum'} {_cents(base)}"]
            parts.append(f"tax {_cents(tax_v)}" if tax_v is not None else "no tax line printed")
            parts += [f"{c['label']} {_cents(c['_value'])}" for c in totals["other_charges"]]
            checks.append("expected total = " + " + ".join(parts) + f" = {_cents(expected)}")

        status, difference = "insufficient_data", None
        if expected is not None and tot_v is not None:
            difference = tot_v - expected
            if abs(difference) <= _TOLERANCE:
                status = "match"
                checks.append(f"printed total {_cents(tot_v)} matches")
            else:
                status = "mismatch"
                self.warnings.append(warning(
                    "total_mismatch", "review",
                    f"Printed total {_cents(tot_v)} does not equal the computed {_cents(expected)} "
                    f"(difference {_cents(difference)}). Values are reported as printed, not corrected.",
                    totals["total"]["source"]))
                checks.append(f"printed total {_cents(tot_v)} differs by {_cents(difference)}")
        elif tot_v is None:
            checks.append("no printed total found")
        return {
            "rows_sum": money(rows_sum), "expected_total": money(expected), "displayed_total": money(tot_v),
            "difference": money(difference), "status": status, "checks": checks,
        }

    # ------------------------------------------------------------------ entry point
    def parse(self, bill_to: dict) -> dict:
        items = self.line_items()
        item_line_ids = {lid for _, row, _ in items for lid in row.line_ids}
        totals = self.totals(item_line_ids)
        recon = self.reconcile(items, totals)
        totals.pop("_values")
        for c in totals["other_charges"]:
            c.pop("_value")
        return {
            "vendor": None,  # filled by the caller from the seller party
            "invoice_number": self.invoice_number(),
            "date": self.date(),
            "currency": self.currency(),
            "bill_to": bill_to,
            "original_invoice_ref": self.original_invoice_ref(),
            "is_credit_note": self.is_credit_note,
            "line_items": [it for it, _, _ in items],
            "totals": totals,
            "reconciliation": recon,
        }
