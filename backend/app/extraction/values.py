"""Parsing of printed values: amounts, quantities, dates, GSTINs.

All parsers are conservative: they return ``None`` rather than guess. OCR-specific digit
confusions (``O``->``0``, ``S``->``5`` ...) are only repaired where the expected format
makes the repair unambiguous, and callers record such repairs (raw text is always kept).
"""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation

_AMOUNT_RE = re.compile(
    r"^\(?(?P<sign>[-\u2212\u2013]?)\s*(?:INR|Rs\.?|USD|EUR|GBP|\u20b9|\$|\u20ac|\u00a3)?\s*"
    r"(?P<num>\d{1,3}(?:,\d{2,3})*(?:\.\d+)?|\d+(?:\.\d+)?)\)?(?P<cr>\s*(?:CR|Cr))?$"
)
_NUM_TOKEN_RE = re.compile(
    r"\(?[-\u2212\u2013]?\s*(?:INR|Rs\.?|\u20b9|\$|\u20ac|\u00a3)?\s*\d{1,3}(?:,\d{2,3})*(?:\.\d+)?\)?"
    r"|\(?[-\u2212\u2013]?\d+(?:\.\d+)?\)?"
)

# OCR confusions between letters and digits, applied only inside numeric contexts.
_DIGIT_CONFUSIONS = str.maketrans({"O": "0", "o": "0", "D": "0", "Q": "0", "S": "5", "s": "5",
                                   "l": "1", "I": "1", "|": "1", "i": "1", "Z": "2", "B": "8"})


def parse_amount(text: str | None) -> Decimal | None:
    """Parse a printed money/number value. ``(1,234.00)`` and ``-1,234.00`` are negative."""
    if not text:
        return None
    t = text.strip().replace("\u00a0", " ").rstrip(".,;:")
    m = _AMOUNT_RE.match(t)
    if not m:
        return None
    try:
        val = Decimal(m.group("num").replace(",", ""))
    except InvalidOperation:
        return None
    negative = bool(m.group("sign")) or (t.startswith("(") and t.endswith(")")) or bool(m.group("cr"))
    return -val if negative else val


def find_amounts(text: str) -> list[tuple[Decimal, str]]:
    """All number-like tokens in ``text`` with their raw spelling, left to right."""
    out: list[tuple[Decimal, str]] = []
    for m in _NUM_TOKEN_RE.finditer(text):
        raw = m.group(0).strip()
        val = parse_amount(raw)
        if val is not None:
            out.append((val, raw))
    return out


def is_amount_like(text: str) -> bool:
    """True for values printed like money (has decimals or thousand separators)."""
    t = text.strip()
    return parse_amount(t) is not None and bool(re.search(r"[.,]\d{2}\)?$|^\(?-?\d{1,3}(,\d{2,3})+", t))


def parse_percent(text: str | None) -> Decimal | None:
    if not text:
        return None
    m = re.match(r"^\s*(\d{1,2}(?:\.\d+)?)\s*%\s*$", text)
    return Decimal(m.group(1)) if m else None


_QTY_RE = re.compile(r"^\s*(?P<num>-?\d+(?:[.,]\d+)?)\s*(?P<unit>[A-Za-z][A-Za-z.]{0,7})?\s*$")
_QTY_OCR_RE = re.compile(r"^\s*(?P<num>[0-9OoSsIl|]+)\s*(?P<unit>[A-Za-z]{1,6})?\s*$")


def parse_quantity(text: str | None, *, ocr: bool = False) -> tuple[Decimal | None, str | None, bool]:
    """Parse ``"45 KG"`` / ``"9M"`` / ``"12"`` into (quantity, unit, repaired).

    ``repaired`` is True when an OCR letter/digit confusion had to be undone (e.g. ``SEA`` ->
    5 EA). A repair is only attempted for OCR text and only for the numeric prefix.
    """
    if not text:
        return None, None, False
    m = _QTY_RE.match(text)
    if m:
        return Decimal(m.group("num").replace(",", "")), (m.group("unit") or None), False
    if ocr:
        m = _QTY_OCR_RE.match(text.replace(" ", ""))
        if m and m.group("unit"):
            num = m.group("num").translate(_DIGIT_CONFUSIONS)
            if num.isdigit():
                return Decimal(num), m.group("unit"), True
    return None, None, False


_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_DATE_PATTERNS = [
    re.compile(r"\b(?P<d>\d{1,2})[\s\-/.]+(?P<mon>[A-Za-z]{3,9})[\s\-/.,]+(?P<y>\d{4})\b"),
    re.compile(r"\b(?P<mon>[A-Za-z]{3,9})\s+(?P<d>\d{1,2}),?\s+(?P<y>\d{4})\b"),
    re.compile(r"\b(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})\b"),
    re.compile(r"\b(?P<d>\d{1,2})[/.\-](?P<m>\d{1,2})[/.\-](?P<y>\d{4})\b"),  # day-first (IN/UK)
]


def find_date(text: str) -> tuple[str, str] | None:
    """Return (iso_date, raw) for the first recognisable date in ``text``."""
    for pat in _DATE_PATTERNS:
        for m in pat.finditer(text):
            g = m.groupdict()
            try:
                if "mon" in g and g.get("mon"):
                    mon = _MONTHS.get(g["mon"][:3].lower())
                    if not mon:
                        continue
                    d = date(int(g["y"]), mon, int(g["d"]))
                else:
                    d = date(int(g["y"]), int(g["m"]), int(g["d"]))
            except ValueError:
                continue
            return d.isoformat(), m.group(0)
    return None


# GSTIN: 2-digit state code, 10-char PAN (5 letters, 4 digits, 1 letter), entity code,
# 'Z', checksum. Positions that must be digits / letters allow a safe OCR repair.
GSTIN_RE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]Z[0-9A-Z]$")
_GSTIN_DIGIT_POS = {0, 1, 7, 8, 9, 10}
_GSTIN_ALPHA_POS = {2, 3, 4, 5, 6, 11}
_TO_ALPHA = str.maketrans({"0": "O", "5": "S", "1": "I", "8": "B", "2": "Z", "6": "G"})


def normalise_gstin(raw: str, *, ocr: bool) -> tuple[str, bool, bool]:
    """Return (value, format_valid, repaired).

    Text-layer GSTINs are returned exactly as printed. For OCR text, a 15-character token
    whose only defects are letter/digit confusions in positions with a fixed character class
    is repaired (and reported as repaired); anything else is returned verbatim.
    """
    token = raw.strip().strip(".,;:")
    if GSTIN_RE.match(token) or not ocr or len(token) != 15:
        return token, bool(GSTIN_RE.match(token)), False
    chars = list(token.upper())
    for i, c in enumerate(chars):
        if i in _GSTIN_DIGIT_POS:
            chars[i] = c.translate(_DIGIT_CONFUSIONS)
        elif i in _GSTIN_ALPHA_POS:
            chars[i] = c.translate(_TO_ALPHA)
    fixed = "".join(chars)
    if GSTIN_RE.match(fixed):
        return fixed, True, fixed != token
    return token, False, False


def money(v: Decimal | None) -> float | None:
    return None if v is None else float(v.quantize(Decimal("0.01")))
