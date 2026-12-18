"""Entity (party / GSTIN) questions answered from the ``facts`` table.

Pipeline:
1. ``split_parts`` breaks a multi-part question into clauses ("Who supplied X, who
   manufactured it, and what GSTIN belongs to the manufacturer?").
2. ``parse_part`` finds the asked role (seller / manufacturer / buyer / consignee), whether a
   GSTIN is asked, and the item topics ("steel stock", "timber", "safety shoes").
   Pronouns ("it", "them") and "the manufacturer"/"the supplier" inherit the previous topic.
3. ``resolve_topic_documents`` picks the document(s) whose line items / descriptions are
   about the topic (share of matching table rows, plus any mention), restricted to ready
   documents at their active generation.
4. Facts are read per role from those documents.

Hard rules (accounting correctness, not heuristics):
* seller, buyer, manufacturer and GST registrant are separate parties; a value is only
  ever reported for the role it was printed for;
* a manufacturer's GSTIN comes ONLY from a ``gst_registrant`` fact (or a manufacturer fact
  that itself prints a GSTIN) whose legal or trade name matches the manufacturer's name;
  the distributor's / seller's GSTIN is never reused;
* if there is no such evidence, the answer says "Not found in the indexed documents".
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from rapidfuzz import fuzz
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.search import text as T

NOT_FOUND = "Not found in the indexed documents"

ROLE_CUES: list[tuple[str, re.Pattern]] = [
    ("manufacturer", re.compile(r"\b(manufactur\w*|maker|made\s+by|produced\s+by|who\s+made|who\s+produced)\b", re.I)),
    ("seller", re.compile(
        r"\b(suppli\w*|seller|sold|vendor|billed\s+from|who\s+sold|bought\s+from|purchased\s+from)\b", re.I)),
    ("buyer", re.compile(r"\b(buyer|bill(?:ed)?\s+to|purchaser|who\s+(?:was|is)\s+billed)\b", re.I)),
    ("consignee", re.compile(r"\b(consignee|ship(?:ped)?\s+to|delivered\s+to)\b", re.I)),
]
GSTIN_CUE = re.compile(r"\b(gstin|gst\s*(?:no|number|registration|id)|gst)\b", re.I)
_PRONOUN = re.compile(r"\b(it|them|they|those|these|this|that|its|their)\b", re.I)
_SPLIT = re.compile(
    r"\?\s*|;\s*|,\s*(?:and\s+)?(?=(?:who|what|which|where|when|whose|how)\b)|\s+and\s+(?=(?:who|what|which|whose)\b)",
    re.I)
# words that describe roles/actions, not the goods themselves
_NON_TOPIC = re.compile(
    r"\b(who|what|which|whose|supplied|supplier|suppliers|supply|supplies|seller|sold|vendor|vendors|"
    r"manufactured|manufacturer|manufacturers|manufacture|made|maker|produced|buyer|billed|bill|"
    r"purchaser|consignee|shipped|ship|delivered|gstin|gst|number|registration|listed|list|belongs?|"
    r"belonging|registered|is|are|was|were|the|our|we|us|for|of|to|by|a|an|in|on|from|and|did|does|"
    r"do|give|tell|me|it|them|they|those|these|this|that|its|their|name|names|party|parties|company|"
    r"companies|firm|entity|registration|identifier|id|no|please|also)\b", re.I)


@dataclass
class EntityPart:
    raw: str
    roles: list[str]           # roles whose NAME is asked
    gstin_of: str | None       # role whose GSTIN is asked (seller / manufacturer / buyer ...)
    topics: list[str]
    inherited_topic: bool = False


# Instructions about the answer's presentation ("Cite the supplier's bill and the
# manufacturer's registration separately", "please show sources") are not sub-questions.
# Citations are always returned per source, so these clauses are dropped from parsing.
_DIRECTIVE = re.compile(
    r"^\s*(?:please\s+)?(?:cite|quote|reference|show|list|include|provide|give|attach|link|"
    r"keep|separate|use|mention)\b[^?]*\b(?:cite|cited|citations?|sources?|evidence|references?|"
    r"separately|bill|registration|document|page|pages|quote)\b", re.I)
_POSSESSIVE = re.compile(r"(\w)['\u2019]s\b")


def normalize_question(question: str) -> str:
    """Drop possessive 's ("supplier's" -> "supplier") so role/topic cues stay intact."""
    return _POSSESSIVE.sub(r"\1", question)


def is_directive(part: str) -> bool:
    return bool(_DIRECTIVE.search(part))


def split_parts(question: str) -> list[str]:
    q = normalize_question(question)
    # sentence boundaries first, then the clause splitter inside each sentence
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z])", q)
    parts: list[str] = []
    for sentence in sentences:
        for p in _SPLIT.split(sentence):
            p = (p or "").strip(" ,.")
            if p and not is_directive(p):
                parts.append(p)
    return parts or [normalize_question(question).strip()]


def is_entity_question(question: str) -> bool:
    q = question.lower()
    if GSTIN_CUE.search(q):
        return True
    return bool(re.search(r"\bwho\b|\bwhich (company|supplier|vendor|party|entity|firm)\b|\bname of\b", q)) and any(
        rx.search(q) for _, rx in ROLE_CUES)


def _topics_from(part: str) -> list[str]:
    """Item topics: split the clause on list separators first, then drop role/filler words."""
    pieces = re.split(r",|\band\b|&|/|\bor\b", part, flags=re.I)
    out = []
    for p in pieces:
        p = _NON_TOPIC.sub(" ", p)
        p = re.sub(r"[^\w\s-]", " ", p)
        p = re.sub(r"\s+", " ", p).strip(" -")
        if p and any(t not in T.STOPWORDS for t in T.tokens(p)):
            out.append(p)
    return out


def parse_part(part: str, prev: EntityPart | None) -> EntityPart | None:
    roles = [name for name, rx in ROLE_CUES if rx.search(part)]
    gst = bool(GSTIN_CUE.search(part))
    if not roles and not gst:
        return None
    gstin_of = None
    name_roles = roles
    if gst:
        # "GSTIN of the timber supplier" / "GSTIN belongs to the manufacturer"
        if roles:
            gstin_of = roles[0]
        elif prev is not None:
            gstin_of = prev.gstin_of or (prev.roles[0] if prev.roles else "seller")
        else:
            gstin_of = None  # "GSTIN of <name>" -> resolved by party name

        name_roles = []
    topics = _topics_from(part)
    inherited = False
    if not topics and prev is not None and (_PRONOUN.search(part) or roles or gst):
        topics = list(prev.topics)
        inherited = True
    return EntityPart(raw=part, roles=name_roles, gstin_of=gstin_of, topics=topics,
                      inherited_topic=inherited)


def parse_entity_question(question: str) -> tuple[list[EntityPart], list[str]]:
    """Returns (entity parts, non-entity leftover parts)."""
    parts, other = [], []
    prev: EntityPart | None = None
    for raw in split_parts(question):
        ep = parse_part(raw, prev)
        if ep is None:
            other.append(raw)
            continue
        # a single clause listing several topics for one role -> keep as one part
        parts.append(ep)
        prev = ep
    return parts, other


# ----------------------------------------------------------------- DB access
_READY = """d.workspace_id = :ws AND d.status = 'ready' AND d.active_generation IS NOT NULL
            AND (CAST(:doc AS uuid) IS NULL OR d.id = CAST(:doc AS uuid))"""


@dataclass
class TopicDoc:
    document_id: str
    filename: str
    doc_type: str | None
    score: float
    evidence_chunk: dict | None = None


def resolve_topic_documents(conn: Connection, workspace_id, document_id, topic: str) -> list[TopicDoc]:
    """Documents whose goods / descriptions are about ``topic`` (best first)."""
    concepts = T.build_concepts(topic)
    terms = T.tsquery_terms(concepts)
    if not terms:
        return []
    tsq = " | ".join(terms)
    p = {"ws": str(workspace_id), "doc": str(document_id) if document_id else None, "tsq": tsq}
    res = conn.execute(text(f"""
        SELECT d.id AS document_id, d.filename, d.doc_type, c.id AS chunk_id, c.kind, c.text,
               c.page_no, c.section_path, c.bbox, c.context_text,
               (c.tsv @@ to_tsquery('english', :tsq)) AS hit
        FROM documents d JOIN chunks c ON c.document_id = d.id AND c.index_generation = d.active_generation
        WHERE {_READY} AND c.workspace_id = :ws
          AND (c.kind IN ('table_row','line_item') OR c.tsv @@ to_tsquery('english', :tsq))
        """), p)
    rows_ = list(res)
    # ignore topic words that occur nowhere in scope ("steel STOCK" when no line says stock)
    present = [c_ for c_ in concepts
               if any(T.concept_in(c_, T.stems(r.text)) for r in rows_ if r.hit)]
    concepts = present or concepts
    per: dict[str, dict] = {}
    for r in rows_:
        d = per.setdefault(str(r.document_id), {"filename": r.filename, "doc_type": r.doc_type,
                                                 "rows": 0, "row_hits": 0, "hits": 0, "best": None,
                                                 "best_s": -1.0})
        st = T.stems(r.text)
        ss = set(st)
        matched = sum(c_.weight for c_ in concepts if T.concept_in(c_, st, ss))
        frac = matched / (len(concepts) or 1)
        if r.kind in ("table_row", "line_item"):
            d["rows"] += 1
            if frac > 0:
                d["row_hits"] += frac
        if r.hit and frac > 0:
            d["hits"] += 1
            s = frac + (0.3 if r.kind in ("table_row", "line_item") else 0)
            if s > d["best_s"]:
                d["best_s"] = s
                d["best"] = {"chunk_id": str(r.chunk_id), "page_no": r.page_no, "text": r.text,
                             "kind": r.kind, "section_path": r.section_path, "bbox": r.bbox,
                             "context": r.context_text}
    out: list[TopicDoc] = []
    for did, d in per.items():
        if d["hits"] == 0:
            continue
        row_share = d["row_hits"] / d["rows"] if d["rows"] else 0.0
        score = row_share + min(d["hits"], 5) * 0.02
        out.append(TopicDoc(did, d["filename"], d["doc_type"], score, d["best"]))
    out.sort(key=lambda t: -t.score)
    if not out:
        return []
    top = out[0].score
    return [t for t in out if t.score >= 0.7 * top]


def load_facts(conn: Connection, workspace_id, document_ids: list[str] | None,
               roles: list[str] | None = None) -> list[dict]:
    p = {"ws": str(workspace_id), "doc": None,
         "docs": document_ids if document_ids is not None else None,
         "roles": roles}
    res = conn.execute(text(f"""
        SELECT f.id, f.document_id, d.filename, d.doc_type, f.page_no, f.role, f.name, f.gstin,
               f.attributes, f.bbox, f.anchor_text
        FROM facts f JOIN documents d ON d.id = f.document_id
        WHERE {_READY} AND f.workspace_id = :ws AND f.index_generation = d.active_generation
          AND (CAST(:docs AS uuid[]) IS NULL OR f.document_id = ANY(CAST(:docs AS uuid[])))
          AND (CAST(:roles AS text[]) IS NULL OR f.role = ANY(CAST(:roles AS text[])))
        ORDER BY d.created_at, f.page_no"""), p)
    return [dict(r._mapping) for r in res]


def fact_chunk(conn: Connection, workspace_id, fact: dict) -> dict | None:
    """Best chunk on the fact's page that shows the fact (for a line-level citation)."""
    res = conn.execute(text("""
        SELECT c.id, c.page_no, c.kind, c.section_path, c.text, c.context_text, c.bbox
        FROM chunks c JOIN documents d ON d.id = c.document_id
        WHERE c.workspace_id = :ws AND c.document_id = :doc AND d.status = 'ready'
          AND c.index_generation = d.active_generation AND c.page_no = :page"""),
        {"ws": str(workspace_id), "doc": str(fact["document_id"]), "page": fact["page_no"]})
    needle = " ".join(x for x in (fact.get("anchor_text") or fact.get("name") or "",
                                  fact.get("gstin") or "") if x)
    best, best_s = None, 0.0
    for r in res:
        s = fuzz.partial_ratio(needle.lower(), r.text.lower()) if needle else 0
        if fact.get("gstin") and fact["gstin"] in r.text:
            s += 15
        if fact.get("name") and fact["name"].lower() in r.text.lower():
            s += 10
        if s > best_s:
            best, best_s = dict(r._mapping), s
    return best if best_s >= 60 else None


def names_match(a: str | None, b: str | None) -> bool:
    if not a or not b:
        return False
    na, nb = _norm_name(a), _norm_name(b)
    if na == nb:
        return True
    return fuzz.token_set_ratio(na, nb) >= 90 or fuzz.ratio(na, nb) >= 92


_SUFFIX = re.compile(r"\b(pvt|private|ltd|limited|llp|inc|co|company|corp|corporation|the|m/s)\b\.?", re.I)


def _norm_name(s: str) -> str:
    s = _SUFFIX.sub(" ", s.lower())
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def registrations_for(conn: Connection, workspace_id, entity_name: str) -> list[dict]:
    """Registration evidence (gst_registrant, or manufacturer facts printing a GSTIN) for a name.

    Searches the whole workspace (a registration certificate is usually a separate document),
    matching the legal name or a trade-name alias recorded in ``attributes``.
    """
    facts = load_facts(conn, workspace_id, None, ["gst_registrant", "manufacturer"])
    out = []
    for f in facts:
        if not f.get("gstin"):
            continue
        attrs = f.get("attributes") or {}
        aliases = [f.get("name")] + [attrs.get(k) for k in ("trade_name", "legal_name", "alias")
                                     if isinstance(attrs.get(k), str)]
        if any(names_match(entity_name, a) for a in aliases if a):
            out.append(f)
    # registrations first
    out.sort(key=lambda f: 0 if f["role"] == "gst_registrant" else 1)
    return out


@dataclass
class EntityFinding:
    """One answered (or unanswered) sub-question, with the facts used as evidence."""
    label: str
    sentence: str
    facts: list[dict] = field(default_factory=list)   # facts to cite, in order
    answered: bool = True
