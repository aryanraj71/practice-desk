"""Party extraction: seller / buyer / consignee / manufacturer / GST registrant.

Parties are read from labelled sections (``SUPPLIER / BILLED FROM``, ``BILL TO`` ...). Each
party only ever receives values printed *inside its own section*: a GSTIN is never copied
from one party to another, and a manufacturer named on a distributor's invoice gets no GSTIN
unless the document prints one explicitly for the manufacturer.
"""
from __future__ import annotations

import re

from app.extraction.fields import KeyValue, LineRef, heading_role, is_heading, key_value
from app.extraction.models import field, missing, source
from app.extraction.tables import is_header_line
from app.extraction.values import normalise_gstin

_NAME_LABEL = re.compile(r"^(legal\s+name|name|company(\s+name)?|business\s+name|registered\s+name)$", re.I)
_TRADE_LABEL = re.compile(r"^trade\s+name$", re.I)
_GSTIN_LABEL = re.compile(r"\b(gstin|gst\s*(no|number|reg(istration)?(\s+no)?)|gst\s+id)\b", re.I)
_MANUFACTURER_LABEL = re.compile(r"^(manufacturer|manufactured\s+by|made\s+by|mfr\.?)$", re.I)
_MANUFACTURER_GSTIN_LABEL = re.compile(r"^(manufacturer|mfr\.?)\s+gstin", re.I)
_MAX_SECTION_LINES = 10


def _gstin_field(kv: KeyValue, document_id: str) -> dict:
    token = kv.value.split()[0] if kv.value.split() else kv.value
    value, valid, repaired = normalise_gstin(token, ocr=kv.ref.ocr)
    conf = kv.conf * (0.8 if repaired else 1.0)
    f = field(value, raw=kv.value, confidence=conf,
              src=source(document_id, kv.ref.page_no, kv.value_bbox(), kv.ref.line.plain))
    f["format_valid"] = valid
    if repaired:
        f["ocr_repaired"] = True
    return f


def _name_field(kv_or_ref, document_id: str) -> dict:
    if isinstance(kv_or_ref, KeyValue):
        kv = kv_or_ref
        return field(kv.value, raw=kv.value, confidence=kv.conf,
                     src=source(document_id, kv.ref.page_no, kv.value_bbox(), kv.ref.line.plain))
    ref: LineRef = kv_or_ref
    return field(ref.line.plain, raw=ref.line.plain, confidence=ref.line.conf,
                 src=source(document_id, ref.page_no, ref.line.bbox(), ref.line.plain))


def _sections(lines: list[LineRef]) -> list[tuple[str, LineRef, list[LineRef]]]:
    """(role, heading line, body lines) for every party heading, in reading order."""
    out = []
    for i, ref in enumerate(lines):
        role = heading_role(ref.line)
        if not role:
            continue
        body: list[LineRef] = []
        for nxt in lines[i + 1:i + 1 + _MAX_SECTION_LINES]:
            if nxt.page_no != ref.page_no or is_heading(nxt.line) or is_header_line(nxt.line):
                break
            body.append(nxt)
        out.append((role, ref, body))
    return out


def extract_parties(lines: list[LineRef], document_id: str) -> list[dict]:
    """First occurrence of each role wins (continuation pages repeat the same blocks)."""
    parties: dict[str, dict] = {}
    for role, head, body in _sections(lines):
        if role in parties:
            continue
        name = gstin = trade = None
        loose_name: LineRef | None = None
        for ref in body:
            kv = key_value(ref)
            if kv is None:
                if loose_name is None and re.search(r"[A-Za-z]{3}", ref.line.plain):
                    loose_name = ref
                continue
            if _NAME_LABEL.match(kv.label) and name is None:
                name = kv
            elif _TRADE_LABEL.match(kv.label):
                trade = kv
            elif _GSTIN_LABEL.search(kv.label) and gstin is None:
                gstin = kv
        if name is None and loose_name is None:
            continue
        party = {
            "role": role,
            "name": _name_field(name or loose_name, document_id),
            "gstin": _gstin_field(gstin, document_id) if gstin else missing(),
            "attributes": {"section_heading": head.line.plain},
        }
        if trade is not None:
            party["attributes"]["trade_name"] = trade.value
            party["attributes"]["trade_name_is_alias"] = True
            party["attributes"]["trade_name_source"] = source(
                document_id, trade.ref.page_no, trade.value_bbox(), trade.ref.line.plain)
        parties[role] = party

    # Manufacturer named anywhere (typically inside the consignee block of a distributor invoice).
    for ref in lines:
        kv = key_value(ref)
        if kv and _MANUFACTURER_LABEL.match(kv.label) and "manufacturer" not in parties:
            m_gstin = next((k for k in (key_value(r) for r in lines)
                            if k and _MANUFACTURER_GSTIN_LABEL.match(k.label)), None)
            parties["manufacturer"] = {
                "role": "manufacturer",
                "name": _name_field(kv, document_id),
                "gstin": _gstin_field(m_gstin, document_id) if m_gstin else missing(),
                "attributes": {"stated_in": "document text (manufacturer line)"},
            }
    return list(parties.values())
