"""Hybrid lexical retrieval + Python re-ranking.

Stage 1 (Postgres): candidate chunks from the caller's workspace, restricted to READY
documents and to each document's ACTIVE index generation. Candidates match an OR-expanded
``to_tsquery`` (weighted: section heading = B, chunk text = A) or a trigram word-similarity
on the raw question (catches OCR misspellings). Postgres supplies ``ts_rank_cd`` and the
trigram score as features.

Stage 2 (Python re-ranker), per candidate:
* concept coverage weighted by in-scope IDF (synonym groups count once),
* phrase / proximity of matched concepts,
* heading specificity: query qualifiers (e.g. "temperature-controlled") found in the
  chunk's section heading -- a specific schedule beats a generic clause,
* value presence for the detected intent (e.g. "within N days" for a deadline question),
* override cues ("overrides", "takes precedence") and scope-restriction cues
  ("applies to standard shipments only" when the question is about something else).

Every SQL statement uses bound parameters; the tsquery string is built only from
``[a-z0-9]`` tokens, so it cannot alter tsquery syntax.
"""
from __future__ import annotations

import math
import re
import uuid
from dataclasses import dataclass, field

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.search import text as T

# Kinds of chunks that are typically the "answer-bearing" prose.
_PROSE_KINDS = {"clause", "paragraph", "section", "handwriting", "field", "note"}

_SCOPE_SQL = """
    c.workspace_id = :ws
    AND d.workspace_id = :ws
    AND d.status = 'ready'
    AND d.active_generation IS NOT NULL
    AND c.index_generation = d.active_generation
    AND (CAST(:docs AS uuid[]) IS NULL OR c.document_id = ANY(CAST(:docs AS uuid[])))
"""


@dataclass
class Candidate:
    chunk_id: str
    document_id: str
    filename: str
    doc_type: str | None
    page_no: int
    kind: str
    section_path: str | None
    text: str
    context: str | None
    bbox: list | None
    chunk_index: int
    lex: float
    trgm: float
    # features filled by the re-ranker
    coverage: float = 0.0
    matched: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    heading_spec: float = 0.0
    value: str | None = None
    has_override: bool = False
    scope_limited: str | None = None
    not_stated: bool = False
    score: float = 0.0
    quote: str = ""


def _scope_params(workspace_id, document_id) -> dict:
    """``document_id`` may be None (whole workspace), one id, or a list of ids."""
    if document_id is None:
        docs = None
    elif isinstance(document_id, list | tuple | set):
        docs = [str(d) for d in document_id]
    else:
        docs = [str(document_id)]
    return {"ws": str(workspace_id), "docs": docs}


def term_document_frequencies(conn: Connection, workspace_id, document_id,
                              terms: list[str]) -> tuple[dict[str, int], int]:
    """Number of in-scope chunks matching each term (true IDF over the searchable set)."""
    p = _scope_params(workspace_id, document_id)
    total = conn.execute(text(
        f"SELECT count(*) FROM chunks c JOIN documents d ON d.id = c.document_id WHERE {_SCOPE_SQL}"),
        p).scalar() or 0
    if not terms:
        return {}, int(total)
    res = conn.execute(text(f"""
        SELECT t.term, count(c.id) AS n
        FROM unnest(CAST(:terms AS text[])) AS t(term)
        LEFT JOIN LATERAL (
            SELECT c.id FROM chunks c JOIN documents d ON d.id = c.document_id
            WHERE {_SCOPE_SQL} AND c.tsv @@ to_tsquery('english', t.term)
        ) c ON true
        GROUP BY t.term"""), {**p, "terms": terms})
    return {r.term: int(r.n) for r in res}, int(total)


def fetch_candidates(conn: Connection, workspace_id, document_id, question: str,
                     terms: list[str], pool: int = 250) -> list[Candidate]:
    p = _scope_params(workspace_id, document_id)
    tsq = " | ".join(terms) if terms else ""
    res = conn.execute(text(f"""
        SELECT c.id, c.document_id, d.filename, d.doc_type, c.page_no, c.kind, c.section_path,
               c.text, c.context_text, c.bbox, c.chunk_index,
               CASE WHEN :tsq = '' THEN 0
                    ELSE ts_rank_cd(c.tsv, to_tsquery('english', :tsq), 1) END AS lex,
               word_similarity(:q, c.text) AS trgm
        FROM chunks c JOIN documents d ON d.id = c.document_id
        WHERE {_SCOPE_SQL}
          AND ((:tsq <> '' AND c.tsv @@ to_tsquery('english', :tsq))
               OR :q <% c.text)
        ORDER BY lex DESC, trgm DESC
        LIMIT :pool"""), {**p, "tsq": tsq, "q": question[:300], "pool": pool})
    out = []
    for r in res:
        out.append(Candidate(
            chunk_id=str(r.id), document_id=str(r.document_id), filename=r.filename,
            doc_type=r.doc_type, page_no=r.page_no, kind=r.kind, section_path=r.section_path,
            text=r.text, context=r.context_text, bbox=r.bbox, chunk_index=r.chunk_index,
            lex=float(r.lex or 0), trgm=float(r.trgm or 0)))
    return out


def weight_concepts(concepts: list[T.Concept], df: dict[str, int], total: int) -> None:
    """IDF weight per concept = best (rarest) alternative's IDF; absent concepts weigh most.

    A concept that no searchable chunk contains gets the highest weight on purpose: a question
    whose key term appears nowhere ("Who is the CEO?") must fall under the no-answer threshold
    instead of being "answered" by a passage that only matches the other words. Typing noise
    is removed earlier, in ``text.build_concepts``, so it cannot trigger this.
    """
    n = max(total, 1)
    for c in concepts:
        # df keyed by the raw (unstemmed) words sent to Postgres; a concept is present in the
        # corpus if any of its words is (approximation for multi-word synonyms)
        c.df = max((df.get(t, 0) for t in c.raw_terms), default=0)
        if c.df == 0:
            c.weight = math.log(1 + n) + 1.5
        else:
            c.weight = math.log(1 + n / c.df) + 0.2


def rerank(cands: list[Candidate], analysis: T.QueryAnalysis) -> list[Candidate]:
    concepts = analysis.concepts
    total_w = sum(c.weight for c in concepts) or 1.0
    max_lex = max((c.lex for c in cands), default=0.0) or 1.0
    qual_terms = {t for q in analysis.qualifiers for t in q.all_terms()}
    for cand in cands:
        body = cand.text
        st = T.stems(body)
        ss = set(st)
        head_st = T.stems(cand.section_path or "")
        head_set = set(head_st)
        matched, missing, w = [], [], 0.0
        positions = []
        cand.value = T.extract_value(analysis.intent, body)
        satisfied_by_value = T.INTENT_CONCEPTS.get(analysis.intent.name, set()) if cand.value else set()
        for c in concepts:
            if (T.concept_in(c, st, ss) or T.concept_in(c, head_st, head_set)
                    or T.stem(c.label.split()[-1]) in satisfied_by_value):
                matched.append(c.label)
                w += c.weight
                positions.extend(T.concept_positions(c, st)[:3])
            else:
                missing.append(c.label)
        cand.coverage = w / total_w
        cand.matched, cand.missing = matched, missing
        # proximity: smallest window holding distinct matched concepts (approx.)
        prox = 0.0
        if len(positions) >= 2:
            positions.sort()
            span = positions[-1] - positions[0] + 1
            prox = min(1.0, (len(set(positions)) * 4) / max(span, 1))
        # heading specificity: qualifier concepts present in the heading / chunk head
        spec_w = 0.0
        qw = sum(q.weight for q in analysis.qualifiers) or 1.0
        for q in analysis.qualifiers:
            if T.concept_in(q, head_st, head_set):
                spec_w += q.weight
            elif T.concept_in(q, st[:40]):
                spec_w += 0.5 * q.weight
        cand.heading_spec = spec_w / qw if analysis.qualifiers else 0.0
        # phrase: consecutive question words appearing consecutively in the chunk
        phrase = 0.0
        if analysis.bigrams:
            text_bigrams = set(zip(st, st[1:], strict=False))
            phrase = sum(1 for bg in analysis.bigrams if bg in text_bigrams) / len(analysis.bigrams)
        cand.has_override = bool(T.OVERRIDE_RE.search(body))
        cand.not_stated = bool(T.NOT_STATED_RE.search(body)) and not cand.value
        m = T.SCOPE_ONLY_RE.search(body)
        if m:
            scope = m.group("scope") or m.group("scope2") or ""
            scope_st = set(T.stems(scope)) - T.STOPWORDS
            if qual_terms and not (scope_st & qual_terms):
                cand.scope_limited = scope.strip()
        score = (0.50 * cand.coverage
                 + 0.12 * (cand.lex / max_lex)
                 + 0.08 * min(cand.trgm, 1.0)
                 + 0.08 * prox
                 + 0.10 * phrase
                 + 0.22 * cand.heading_spec)
        if analysis.intent.value_re is not None and cand.value:
            score += 0.12
        if cand.has_override and cand.heading_spec > 0:
            score += 0.05
        if cand.scope_limited:
            score -= 0.12
        if cand.kind in ("table_row",) and analysis.intent.name == "deadline":
            score -= 0.05
        cand.score = round(score, 4)
        cand.quote = best_quote(cand, analysis)
    cands.sort(key=lambda c: (-c.score, c.page_no, c.chunk_index))
    return cands


def best_quote(cand: Candidate, analysis: T.QueryAnalysis) -> str:
    """The matched line/clause inside the chunk (plus a directly following override sentence)."""
    lines = [ln.strip() for ln in cand.text.splitlines() if ln.strip()]
    if cand.kind in ("field", "table_row", "handwriting") or len(lines) >= 3:
        sents = [ln for ln in lines if len(ln) > 2] or T.split_sentences(cand.text)
        if lines and re.match(r"^\d+(\.\d+)*\s", lines[0]) and len(lines) <= 3:
            sents = T.split_sentences(cand.text)  # clause heading + prose
    else:
        sents = T.split_sentences(cand.text)
    if not sents:
        return cand.text[:400]
    best_i, best_s = 0, -1.0
    for i, s in enumerate(sents):
        st = T.stems(s)
        ss = set(st)
        sc = sum(c.weight for c in analysis.concepts if T.concept_in(c, st, ss))
        if analysis.intent.value_re is not None and analysis.intent.value_re.search(s):
            sc += 0.6 * sum(c.weight for c in analysis.concepts)
        if sc > best_s:
            best_i, best_s = i, sc
    quote = sents[best_i]
    if best_i + 1 < len(sents) and T.OVERRIDE_RE.search(sents[best_i + 1]):
        quote = quote + " " + sents[best_i + 1]
    # strip a leading clause number heading like "13.2 Operative requirement"
    quote = re.sub(r"^\d+(\.\d+)*\s+[A-Z][\w ]{0,40}?\s(?=The |This |A |An |For |Where |If )", "", quote)
    return quote[:600]


def bounded_context(cand: Candidate, limit: int = 1200) -> str:
    ctx = cand.context or cand.text
    ctx = re.sub(r"[ \t]+", " ", ctx).strip()
    if len(ctx) <= limit:
        return ctx
    # centre the window on the quote when possible
    i = ctx.find(cand.quote[:60]) if cand.quote else -1
    start = max(0, i - limit // 3) if i >= 0 else 0
    return ("…" if start else "") + ctx[start:start + limit] + "…"


def analyse(question: str) -> T.QueryAnalysis:
    concepts = T.build_concepts(question)
    intent = T.detect_intent(question)
    ct = [T.stem(t) for t in T.content_tokens(question) if t not in T.QUESTION_WORDS]
    return T.QueryAnalysis(question=question, concepts=concepts, intent=intent,
                           bigrams=list(dict.fromkeys(zip(ct, ct[1:], strict=False))))


def mark_qualifiers(analysis: T.QueryAnalysis) -> None:
    """Qualifiers = the rarer, descriptive concepts that narrow the question.

    Concepts that only express the intent (deadline, claim, amount ...) or that are very
    common in scope are not qualifiers. The rest (e.g. 'temperature', 'controlled') are what
    makes one clause more specific than another.
    """
    generic_labels = {"deadline", "claim", "date", "amount", "rate", "day", "days", "period",
                      "time", "limit", "value", "total"}
    intentish = re.compile(r"deadline|claim|remedy|within|time|limit|date|amount|rate|value|total")
    weights = sorted((c.weight for c in analysis.concepts), reverse=True)
    median = weights[len(weights) // 2] if weights else 0
    quals = []
    for c in analysis.concepts:
        if c.label in generic_labels or intentish.search(c.label):
            continue
        if c.df == 0:
            continue
        if c.weight >= median * 0.9:
            quals.append(c)
    analysis.qualifiers = quals


def retrieve(conn: Connection, workspace_id: uuid.UUID | str, document_id, question: str,
             pool: int = 250) -> tuple[T.QueryAnalysis, list[Candidate]]:
    analysis = analyse(question)
    terms = T.tsquery_terms(analysis.concepts)
    df, total = term_document_frequencies(conn, workspace_id, document_id, terms)
    weight_concepts(analysis.concepts, df, total)
    mark_qualifiers(analysis)
    cands = fetch_candidates(conn, workspace_id, document_id, question, terms, pool)
    return analysis, rerank(cands, analysis)
