"""Query/text analysis shared by retrieval, entity resolution and answer composition.

Everything here is pure Python (no DB) so it is cheap to unit-test. The vocabulary is
deliberately generic accounting / contract language -- nothing is specific to a demo
client, so the same rules apply to unfamiliar documents.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_WORD_RE = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")

STOPWORDS = frozenset(["a", "about", "above", "after", "again", "against", "all", "am", "an", "and", "any", "are", "aren't", "as", "at", "be", "because", "been", "before", "being", "below", "between", "both", "but", "by", "can", "could", "did", "do", "does", "doing", "down", "during", "each", "few", "for", "from", "further", "had", "has", "have", "having", "he", "her", "here", "hers", "herself", "him", "himself", "his", "how", "i", "if", "in", "into", "is", "it", "its", "itself", "just", "me", "more", "most", "my", "myself", "no", "nor", "not", "of", "off", "on", "once", "only", "or", "other", "our", "ours", "ourselves", "out", "over", "own", "same", "she", "should", "so", "some", "such", "than", "that", "the", "their", "theirs", "them", "themselves", "then", "there", "these", "they", "this", "those", "through", "to", "too", "under", "until", "up", "very", "was", "we", "were", "what", "when", "where", "which", "while", "who", "whom", "why", "will", "with", "would", "you", "your", "yours", "yourself", "yourselves", "tell", "show", "give", "find", "please", "list", "listed", "mention", "mentioned", "mentions", "state", "stated", "states", "say", "says", "said", "provide", "provided", "document", "documents", "doc", "docs", "per", "according", "regarding", "re", "us", "whose", "kindly", "also", "exactly", "many", "much", "must", "shall", "need", "needs", "required", "require", "requires", "can't", "cannot"])

# Question words that carry intent but are never retrieval evidence.
QUESTION_WORDS = frozenset({"what", "who", "whom", "which", "when", "where", "why", "how"})


def stem(word: str) -> str:
    """Very small suffix stripper (Porter-lite). Applied symmetrically to query and text."""
    w = word.lower()
    if len(w) <= 3 or w.isdigit():
        return w
    for suf, rep in (("ies", "y"), ("sses", "ss"), ("ing", ""), ("edly", ""), ("ed", ""),
                     ("es", ""), ("s", "")):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            if suf == "s" and w.endswith("ss"):
                return w
            if suf == "es" and not re.search(r"(sh|ch|x|z|ss)es$", w):
                # 'shoes' -> 'shoe', 'invoices' -> 'invoice'
                return w[:-1]
            w = w[: len(w) - len(suf)] + rep
            # 'controll' -> 'control', 'shipp' -> 'ship'
            if len(w) > 4 and w[-1] == w[-2] and w[-1] not in "lsz":
                w = w[:-1]
            if w.endswith("ll") and len(w) > 5:
                w = w[:-1]
            return w
    return w


def tokens(text: str) -> list[str]:
    return _WORD_RE.findall(text.lower().replace("\u2019", "'"))


def stems(text: str) -> list[str]:
    return [stem(t) for t in tokens(text)]


def content_tokens(text: str) -> list[str]:
    return [t for t in tokens(text) if t not in STOPWORDS and len(t) > 1]


# ----------------------------------------------------------------- synonym groups
# Each group is a concept; any alternative (a phrase) counts as the concept being present.
# Keep these generic. The FIRST entry is the canonical label.
SYNONYM_GROUPS: list[list[str]] = [
    ["claim", "remedy request", "remedy", "compensation request"],
    ["deadline", "time limit", "within", "cutoff", "cut off", "due by", "filing period"],
    ["supplier", "seller", "vendor", "billed from", "supplied", "sold by"],
    ["buyer", "bill to", "billed to", "purchaser", "customer"],
    ["manufacturer", "manufactured", "maker", "manufacture"],
    ["gstin", "gst registration", "gst number", "gst no", "gst"],
    ["invoice", "tax invoice", "bill"],
    ["delay", "delayed", "late delivery", "late shipment", "late"],
    ["temperature controlled", "temperature-controlled", "chilled", "refrigerated", "cold chain",
     "cold-chain", "reefer"],
    ["shipment", "consignment", "delivery"],
    ["footwear", "shoe", "shoes", "boot", "boots"],
    ["terminate", "termination", "cancel", "cancellation"],
    ["refund", "credit note", "credit"],
    ["penalty", "liquidated damages", "fine"],
    ["notice period", "notice"],
    ["payment terms", "credit terms", "terms of payment", "terms", "net"],
    ["total", "amount due", "grand total", "invoice total", "invoice value", "net payable", "payable"],
    ["number", "no", "ref", "reference", "id"],
    ["refer", "refers", "referred", "referenced", "original invoice", "against invoice"],
    ["date", "dated", "dt"],
]

_GROUP_INDEX: dict[str, int] = {}
for _gi, _alts in enumerate(SYNONYM_GROUPS):
    for _alt in _alts:
        _GROUP_INDEX.setdefault(" ".join(stems(_alt)), _gi)


@dataclass
class Concept:
    """One query concept: a label plus alternative stem-phrases that satisfy it."""
    label: str
    alternatives: list[tuple[str, ...]]
    weight: float = 1.0
    df: int = 0
    raw_terms: set[str] = field(default_factory=set)  # unstemmed words for Postgres FTS

    def all_terms(self) -> set[str]:
        return {t for alt in self.alternatives for t in alt}


# Two-character letter+digit fragments ("x1", "q2") are typing noise, not concepts. Real
# short codes such as "b2b" (3+ chars) and plain numbers are kept.
_NOISE_RE = re.compile(r"^(?=.*[a-z])(?=.*\d)[a-z\d]{2}$")


def build_concepts(question: str) -> list[Concept]:
    """Turn a question into concepts (content words, with multi-word synonyms merged)."""
    toks = [t for t in tokens(question) if t not in QUESTION_WORDS]
    st = [stem(t) for t in toks]
    out: list[Concept] = []
    used = [False] * len(toks)
    # multi-word phrases from the synonym table first (longest first)
    for n in (3, 2):
        for i in range(len(st) - n + 1):
            if any(used[i:i + n]):
                continue
            key = " ".join(st[i:i + n])
            if key in _GROUP_INDEX:
                out.append(_concept_from_group(_GROUP_INDEX[key], " ".join(toks[i:i + n])))
                for j in range(i, i + n):
                    used[j] = True
    for i, (t, s) in enumerate(zip(toks, st, strict=True)):
        if used[i] or t in STOPWORDS or len(t) < 2 or _NOISE_RE.match(t):
            continue
        if s in _GROUP_INDEX:
            out.append(_concept_from_group(_GROUP_INDEX[s], t))
        else:
            out.append(Concept(label=t, alternatives=[(s,)], raw_terms={t}))
    # de-duplicate concepts with identical alternatives
    seen: set[tuple] = set()
    uniq: list[Concept] = []
    for c in out:
        k = tuple(sorted(c.alternatives))
        if k not in seen:
            seen.add(k)
            uniq.append(c)
    return uniq


def _concept_from_group(gi: int, surface: str) -> Concept:
    alts = [tuple(stems(a)) for a in SYNONYM_GROUPS[gi]]
    own = tuple(stems(surface))
    if own not in alts:
        alts.insert(0, own)
    raw = set(tokens(surface))
    for a in SYNONYM_GROUPS[gi]:
        raw.update(tokens(a))
    return Concept(label=surface, alternatives=alts, raw_terms=raw)


def concept_in(concept: Concept, stem_list: list[str], stem_set: set[str] | None = None) -> bool:
    ss = stem_set if stem_set is not None else set(stem_list)
    for alt in concept.alternatives:
        if len(alt) == 1:
            if alt[0] in ss:
                return True
        elif all(a in ss for a in alt) and _has_sequence(stem_list, alt):
            return True
    return False


def concept_positions(concept: Concept, stem_list: list[str]) -> list[int]:
    pos = []
    for alt in concept.alternatives:
        n = len(alt)
        for i in range(len(stem_list) - n + 1):
            if tuple(stem_list[i:i + n]) == alt:
                pos.append(i)
    return pos


def _has_sequence(seq: list[str], sub: tuple[str, ...]) -> bool:
    n = len(sub)
    return any(tuple(seq[i:i + n]) == sub for i in range(len(seq) - n + 1))


def tsquery_terms(concepts: list[Concept]) -> list[str]:
    """Alphanumeric-only words safe to place in a to_tsquery() OR expression."""
    terms: set[str] = set()
    for c in concepts:
        for t in c.raw_terms:
            if t.isalnum() and t not in STOPWORDS and len(t) > 1:
                terms.add(t)
    return sorted(terms)


# ----------------------------------------------------------------- intents & values
@dataclass
class Intent:
    name: str                 # deadline | rate | amount | date | none
    value_re: re.Pattern | None = None


_DAYS_RE = re.compile(
    r"(?:\b(?:within|no later than|not later than|before|after|of|in|than)\s+(?P<n1>\d{1,4})\s*(?P<q1>calendar|business|working|clear)?\s*(?P<u1>days?|months?|weeks?|hours?)\b)"
    r"|(?:\b(?P<n2>\d{1,4})(?:\s+|-)(?P<q2>calendar|business|working|clear)(?:\s+|-)(?P<u2>days?|months?|weeks?|hours?)\b)"
    r"|(?:\b(?P<n3>\d{1,4})-(?P<u3>day|month|week|hour)\b)",
    re.I)
_TERMS_RE = re.compile(r"\b(net\s*\d{1,3}(?:\s*days?)?(?:\s*/\s*[\w ]{3,30})?|due on receipt|advance payment|\d{1,3}\s*days?\s+(?:from|after|of)\s+[\w ]{3,30})", re.I)
_IDENT_RE = re.compile(r"\b[A-Z]{1,6}(?:-[A-Z0-9]{1,10})+\b|\b(?=[A-Z0-9]*\d)(?=[A-Z0-9]*[A-Z])[A-Z0-9]{6,}\b")
_RATE_RE = re.compile(r"\b\d+(?:\.\d+)?\s*(?:%|per\s*cent|percent)", re.I)
_AMOUNT_RE = re.compile(r"(?:inr|rs\.?|usd|\$|eur|gbp|₹)\s*[\d,]+(?:\.\d+)?|\b\d{1,3}(?:,\d{2,3})+(?:\.\d+)?\b", re.I)
_DATE_RE = re.compile(
    r"\b(\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2}|\d{1,2}\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{4})\b",
    re.I)


def detect_intent(question: str) -> Intent:
    q = question.lower()
    if re.search(r"deadline|time ?limit|how (many|long)|within how|by when|cut-?off|how soon|"
                 r"limitation period|filing period|notice period|days? (do|does|to)|"
                 r"\bwhen\b.*\b(must|should|need|needs|due)\b", q):
        return Intent("deadline", _DAYS_RE)
    if re.search(r"\b(payment|credit) terms\b|\bterms of payment\b", q):
        return Intent("terms", _TERMS_RE)
    if re.search(r"\b(rate|percent|percentage|interest)\b", q):
        return Intent("rate", _RATE_RE)
    if re.search(r"\b(number|no\.?|reference|ref|id)\s*\??$|\b(number|reference no|ref no)\b", q) and not re.search(r"\bhow many\b", q):
        return Intent("identifier", _IDENT_RE)
    if re.search(r"\b(how much|amount|total|value|cost|price)\b", q):
        return Intent("amount", _AMOUNT_RE)
    if re.search(r"\b(date|dated|when)\b", q):
        return Intent("date", _DATE_RE)
    return Intent("none", None)


def extract_value(intent: Intent, text: str) -> str | None:
    """Normalised value (e.g. '14 calendar days') of the intent found in text, if any."""
    if intent.value_re is None:
        return None
    m = intent.value_re.search(text)
    if not m:
        return None
    if intent.name == "deadline":
        gd = m.groupdict()
        n = gd["n1"] or gd["n2"] or gd["n3"]
        qual = gd["q1"] or gd["q2"]
        unit = (gd["u1"] or gd["u2"] or gd["u3"]).lower()
        if not unit.endswith("s") and n != "1":
            unit += "s"
        return " ".join(x for x in (n, qual.lower() if qual else None, unit) if x)
    return re.sub(r"\s+", " ", m.group(0)).strip()


# ----------------------------------------------------------------- sentences / cues
_SENT_SPLIT = re.compile(r"(?<=[.;!?])\s+(?=[A-Z0-9\"'(])|\n{2,}")

OVERRIDE_RE = re.compile(
    r"\b(overrides?|takes? precedence|prevails?|supersedes?|notwithstanding|in place of)\b", re.I)
SCOPE_ONLY_RE = re.compile(
    r"\bappl(?:y|ies)\s+(?:to\s+)?(?P<scope>[\w\- ]{3,60}?)\s+only\b|\bonly\s+appl(?:y|ies)\s+to\s+(?P<scope2>[\w\- ]{3,60}?)[.,;]",
    re.I)
NOT_STATED_RE = re.compile(
    r"\b(does|do|did)\s+not\s+(?:itself\s+)?(?:\w+\s+or\s+)?(state|specify|set|change|amend|determine|establish|approve)\b"
    r"|\bis\s+not\s+itself\b", re.I)
INTENT_WORD_RE = re.compile(r"^(deadline|time|limit|within|date|amount|rate|value|total|period|due|days?|months?|weeks?|hours?)$", re.I)
GENERAL_RE = re.compile(r"\b(standard|general|default|ordinary)\b", re.I)


def split_sentences(text: str) -> list[str]:
    flat = re.sub(r"[ \t]+", " ", text.strip())
    parts = [p.strip() for p in _SENT_SPLIT.split(flat) if p and p.strip()]
    out: list[str] = []
    for p in parts:
        # long single lines (tables, OCR) -> keep per line
        if len(p) > 400 and "\n" in p:
            out.extend(x.strip() for x in p.split("\n") if x.strip())
        else:
            out.append(p.replace("\n", " "))
    return out


def normalize_query(q: str) -> str:
    q = q.lower().replace("\u2019", "'")
    q = re.sub(r"\s+", " ", q).strip()
    return q.rstrip(" ?.!")


@dataclass
class QueryAnalysis:
    question: str
    concepts: list[Concept]
    intent: Intent
    qualifiers: list[Concept] = field(default_factory=list)
    bigrams: list[tuple[str, str]] = field(default_factory=list)


# Question concepts that a value of the detected intent satisfies by itself
# ("invoice date" is answered by a line that shows a date even if it never says "date").
INTENT_CONCEPTS: dict[str, set[str]] = {
    "date": {"date"},
    "amount": {"amount", "total", "value", "cost", "price"},
    "rate": {"rate", "percent", "percentage"},
    "deadline": {"deadline", "limit", "day", "within"},
    "terms": {"term"},
    "identifier": {"number", "no", "ref", "reference", "id"},
}


_KV_RE = re.compile(r"(?P<key>[A-Za-z][A-Za-z /.&()-]{1,40}?)\s*:\s*(?P<val>[^|:\n]{1,60}?)(?=\s{2,}|\s+[A-Z][\w /.()-]{1,30}:|\s*\||$)")


def keyed_value(intent: Intent, text: str, concepts: list[Concept]) -> str | None:
    """For 'Key: value' text, the value whose key best matches the question concepts."""
    if intent.value_re is None:
        return None
    best, best_s = None, 0.0
    for m in _KV_RE.finditer(text):
        key_st = stems(m.group("key"))
        sc = sum(c.weight for c in concepts if concept_in(c, key_st))
        vm = intent.value_re.search(m.group("val"))
        if vm and sc > best_s:
            best, best_s = extract_value(intent, m.group("val")) or vm.group(0), sc
    return best
