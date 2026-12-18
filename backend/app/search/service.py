"""Public search / answering API (CONTRACT §4).

``conn`` is always a ``tenant_tx`` connection (RLS restricts the firm); every query here
additionally filters ``workspace_id`` and only reads chunks / facts of documents with
``status = 'ready'`` at ``index_generation = active_generation``.
"""
from __future__ import annotations

import logging
import re
import time
import uuid

from app.config import get_settings
from app.search import cache as C
from app.search import entities as E
from app.search import text as T
from app.search.compose import NOT_FOUND, AnswerBuilder, llm_rewrite
from app.search.retrieval import Candidate, bounded_context, retrieve

log = logging.getLogger("pd.search")

# Calibrated on the gate below: best candidate must cover this share of the (IDF-weighted)
# question concepts, otherwise the concept asked about is not in the documents.
MIN_COVERAGE = 0.6
RELATED_COVERAGE = 0.45
CONFLICT_COVERAGE = 0.4
MAX_QUESTION_CHARS = 2000


# =========================================================== passages
def _passage(c: Candidate) -> dict:
    return {"chunk_id": c.chunk_id, "document_id": c.document_id, "filename": c.filename,
            "page_no": c.page_no, "kind": c.kind, "section_path": c.section_path,
            "text": c.quote or c.text[:600], "context": bounded_context(c), "bbox": c.bbox,
            "score": c.score}


def search_passages(conn, *, firm_id, workspace_id, query: str,
                    document_id: uuid.UUID | None = None, limit: int = 8) -> list[dict]:
    """Ranked passages (clause / row level) for a free-text query in one workspace."""
    query = (query or "").strip()[:MAX_QUESTION_CHARS]
    if not query:
        return []
    limit = max(1, min(int(limit or 8), 50))
    _, cands = retrieve(conn, workspace_id, document_id, query)
    cands = [c for c in cands if c.coverage > 0 or c.trgm >= 0.6]
    return [_passage(c) for c in cands[:limit]]


# =========================================================== answers
def answer_question(conn, *, firm_id, workspace_id, user_id, question: str,
                    document_id: uuid.UUID | None = None,
                    history: list[dict] | None = None) -> dict:
    t0 = time.perf_counter()
    s = get_settings()
    question = (question or "").strip()[:MAX_QUESTION_CHARS]
    scope = "document" if document_id else "workspace"
    doc_str = str(document_id) if document_id else None
    index_version = C.get_index_version(conn, workspace_id)
    model_version = s.llm_model if s.llm_enabled else "deterministic"
    nq = T.normalize_query(question)
    key = C.make_key(firm_id=firm_id, workspace_id=workspace_id, scope=scope,
                     document_id=doc_str, normalized_query=nq, index_version=index_version,
                     retrieval_version=s.retrieval_version, model_version=model_version)
    bypass = C.depends_on_history(question, history)

    if not bypass and question:
        hit = C.lookup(conn, workspace_id=workspace_id, cache_key=key)
        if hit is not None:
            hit.setdefault("meta", {})
            hit["meta"].update({"cache": "hit", "cache_key": key,
                                "total_ms": round((time.perf_counter() - t0) * 1000, 2)})
            return hit

    effective_q = question
    if bypass:
        prev = [h.get("content", "") for h in (history or []) if h.get("role") == "user"]
        if prev:
            effective_q = f"{question} {prev[-1]}"[:MAX_QUESTION_CHARS]

    b = AnswerBuilder()
    t_r = time.perf_counter()
    if not question:
        b.unanswered.append("(empty question)")
    else:
        _compute(conn, workspace_id, doc_str, effective_q, b)
    retrieval_ms = (time.perf_counter() - t_r) * 1000

    status = b.status()
    answer_text = b.text() if status != "not_found" else _not_found_text(b)
    model_used = "deterministic"
    if status != "not_found" and s.llm_enabled:
        rewritten = llm_rewrite(question, answer_text, b.citations)
        if rewritten:
            answer_text, model_used = rewritten, s.llm_model

    result = {
        "answer": answer_text,
        "status": status,
        "citations": b.citations if status != "not_found" else [],
        "facts": b.facts if status != "not_found" else [],
        "conflicts": b.conflicts if status != "not_found" else [],
        "unanswered": b.unanswered,
        "meta": {"cache": "bypass" if bypass else "miss", "cache_key": key,
                 "index_version": index_version, "model": model_used,
                 "retrieval_ms": round(retrieval_ms, 2),
                 "total_ms": round((time.perf_counter() - t0) * 1000, 2),
                 "scope": scope, "document_id": doc_str},
    }
    # Do not cache an LLM-configured answer that fell back to deterministic wording, so a
    # later request can still get the model's answer under the same key.
    cacheable = not bypass and question and (model_used == model_version)
    if cacheable:
        try:
            C.store(conn, firm_id=firm_id, workspace_id=workspace_id, cache_key=key,
                    index_version=index_version, model_version=model_version, scope=scope,
                    normalized_query=nq, result=result)
        except Exception:  # noqa: BLE001 - cache must never break answering
            log.exception("query cache store failed")
    return result


def _not_found_text(b: AnswerBuilder) -> str:
    detail = "; ".join(b.unanswered) if b.unanswered else ""
    base = f"{NOT_FOUND}."
    return f"{base} ({detail})" if detail and len(detail) < 300 else base


def _compute(conn, workspace_id, document_id, question: str, b: AnswerBuilder) -> None:
    if E.is_entity_question(question):
        parts, other = E.parse_entity_question(question)
    else:
        parts, other = [], [question]
    for p in parts:
        _answer_entity_part(conn, workspace_id, document_id, p, b)
    leftovers = [o for o in other if _is_substantive(o) and not E.is_directive(o)]
    if parts and leftovers:
        for o in leftovers:
            _answer_passages(conn, workspace_id, document_id, o, b, label=o)
    elif not parts:
        _answer_passage_question(conn, workspace_id, document_id, question, b)


def _is_substantive(part: str) -> bool:
    return len([t for t in T.content_tokens(part)]) >= 2


# "Does the service notice state a different deadline, or does the agreement supply it?"
# asks WHICH source governs the value asked in the main sentence. The main answer already
# cites every source that states (or expressly does not state) the value and explains which
# governs, so such follow-ups must not be merged into the retrieval query (they would dilute
# concept coverage with words like "notice", "different", "supply").
_SOURCE_FOLLOWUP = re.compile(
    r"\b(?:does|do|is|are|did|which|whether)\b.*\b(?:notice|agreement|contract|invoice|bill|document|"
    r"schedule|register|certificate|clause|section|letter)s?\b", re.I)
_SOURCE_VERB = re.compile(r"\b(?:state|states|say|says|supply|supplies|give|gives|specify|specifies|"
                          r"different|differ|same|override|overrides|govern|governs|amend|amends|"
                          r"contain|contains|mention|mentions)\b", re.I)


def _sentences(question: str) -> list[str]:
    parts = re.split(r"(?<=[?.!])\s+(?=[A-Z])", question.strip())
    return [p.strip() for p in parts if p.strip()]


def _answer_passage_question(conn, workspace_id, document_id, question: str, b: AnswerBuilder) -> None:
    sentences = [s for s in _sentences(question) if not E.is_directive(s)]
    if len(sentences) <= 1:
        _answer_passages(conn, workspace_id, document_id, sentences[0] if sentences else question, b, label=None)
        return
    main, rest = sentences[0], sentences[1:]
    _answer_passages(conn, workspace_id, document_id, main, b, label=main.rstrip("?"))
    for s in rest:
        if _SOURCE_FOLLOWUP.search(s) and _SOURCE_VERB.search(s):
            continue  # answered by the main answer's conflict / "does not state" notes
        if _is_substantive(s):
            _answer_passages(conn, workspace_id, document_id, s, b, label=s.rstrip("?"))


# ----------------------------------------------------------- passage answers
_DOC_REF = re.compile(
    r"\b(?:on|in|of|from|for|under)\s+(?:the|our|this|that)\s+(?P<topic>[\w\- ]{2,40}?)\s+"
    r"(?P<kind>invoice|bill|agreement|contract|notice|credit note|register|log|registration|certificate)\b",
    re.I)


def _narrow_by_document_reference(conn, workspace_id, document_id, question: str):
    """'... on the steel invoice' -> restrict retrieval to the documents about steel.

    Returns (scope, question_without_reference). Only applies to workspace-scoped questions
    and only when the referenced topic resolves to at least one document.
    """
    if document_id:
        return document_id, question
    m = _DOC_REF.search(question)
    if not m:
        return None, question
    topic = m.group("topic").strip()
    if not any(t not in T.STOPWORDS for t in T.tokens(topic)):
        return None, question
    docs = E.resolve_topic_documents(conn, workspace_id, None, topic)
    if not docs:
        return None, question
    stripped = (question[:m.start()] + " " + question[m.end():]).strip()
    if len(T.content_tokens(stripped)) < 1:
        stripped = question
    return [d.document_id for d in docs], stripped


def _answer_passages(conn, workspace_id, document_id, question: str, b: AnswerBuilder,
                     label: str | None) -> None:
    what = label or question.strip().rstrip("?")
    scope, question = _narrow_by_document_reference(conn, workspace_id, document_id, question)
    analysis, cands = retrieve(conn, workspace_id, scope, question)
    if not cands or not analysis.concepts:
        b.unanswered.append(what)
        return
    top = cands[:25]
    best_cov = max(c.coverage for c in top)
    needs_value = analysis.intent.value_re is not None
    if best_cov < MIN_COVERAGE:
        b.unanswered.append(what)
        return

    if needs_value:
        with_value = [c for c in top if c.value and c.coverage >= RELATED_COVERAGE and not c.not_stated]
        if not with_value:
            b.unanswered.append(what)
            return
        primary = max(with_value, key=lambda c: (_governing_score(c) - _overridden_subject_penalty(c, analysis),
                                                 c.score))
    else:
        primary = top[0]
        if primary.coverage < MIN_COVERAGE:
            primary = max(top, key=lambda c: (c.coverage, c.score))

    n1 = _cite(b, primary)
    lead_value = (T.keyed_value(analysis.intent, primary.quote, analysis.concepts)
                  or T.extract_value(analysis.intent, primary.quote) or primary.value)
    if needs_value and lead_value:
        primary.value = lead_value
    lead = f"{_cap(lead_value)}. " if lead_value else ""
    where = f"{primary.filename}, page {primary.page_no}" + (
        f", {primary.section_path}" if primary.section_path else "")
    b.lines.append(f"{lead}{primary.quote} [{n1}] ({where})")
    b.answered_parts += 1

    # --- conflicting values (e.g. 30 vs 14 days) -------------------------------------
    # Only for rule-like values: different amounts / dates in one document are normal.
    if needs_value and analysis.intent.name in ("deadline", "rate", "terms"):
        others = []
        seen_vals: dict[str, list[Candidate]] = {}
        for c in top:
            if c is primary or not c.value or c.value == primary.value or c.not_stated:
                continue
            if c.coverage < CONFLICT_COVERAGE or not _same_subject(c, analysis):
                continue
            seen_vals.setdefault(c.value, []).append(c)
        for _val, cs in list(seen_vals.items())[:2]:
            others.extend(cs[:2])
        # clauses that restate a conflicting value and limit its scope ("applies to X only")
        # explain why it does not govern -> cite them too
        conflict_vals = {c.value for c in others}
        for c in top:
            if (c not in others and c is not primary and c.value in conflict_vals
                    and c.scope_limited and c.coverage >= CONFLICT_COVERAGE - 0.05):
                others.append(c)
        if others:
            ns = [_cite(b, c) for c in others]
            other_refs = ", ".join(f"{c.value} [{n}] ({c.filename} p.{c.page_no})"
                                   for c, n in zip(others, ns, strict=True))
            reasons = _governing_reasons(primary, others, ns, analysis)
            summary = (f"The documents give different values: {primary.value} [{n1}] versus "
                       f"{other_refs}. {_cap(primary.value)} governs here because {reasons}.")
            b.conflicts.append({"summary": summary, "citation_ns": [n1, *ns]})
            b.lines.append(summary)

    # --- documents that explicitly do NOT state the asked value -----------------------
    notes = []
    for c in top:
        if c.not_stated and c.coverage >= RELATED_COVERAGE and c.document_id != primary.document_id:
            sent = _not_stated_sentence(c)
            if (sent and any(T.concept_in(k, T.stems(sent)) for k in analysis.concepts)
                    and all(x.document_id != c.document_id for x in notes)):
                notes.append(c)
                c.quote = sent
    for c in notes[:3]:
        n = _cite(b, c)
        b.lines.append(f"Note: {c.filename} (page {c.page_no}) says: \"{c.quote}\" [{n}]")
        if b.conflicts:
            b.conflicts[-1]["citation_ns"].append(n)
            b.conflicts[-1]["summary"] += (f" {c.filename} does not set a value of its own "
                                           f"(it says so expressly) [{n}].")


def _same_subject(c: Candidate, analysis: T.QueryAnalysis) -> bool:
    """A competing value only conflicts if its sentence is about the same subject.

    Subject concepts = question concepts that are neither qualifiers nor intent words
    (e.g. 'claim', 'shipment' for a claim-deadline question). The value-bearing sentence
    (plus heading) must contain the rarest subject concept or half of the subject weight,
    so a 20-day invoice-dispute window is not reported against a shipment remedy deadline.
    """
    quals = {id(q) for q in analysis.qualifiers}
    subject = [k for k in analysis.concepts
               if id(k) not in quals and not T.INTENT_WORD_RE.search(k.label)]
    if not subject:
        return True
    sent = next((x for x in T.split_sentences(c.text)
                 if analysis.intent.value_re is not None and analysis.intent.value_re.search(x)), c.quote)
    st = T.stems(sent + " " + (c.section_path or ""))
    hit = [k for k in subject if T.concept_in(k, st)]
    rarest = max(subject, key=lambda k: k.weight)
    total = sum(k.weight for k in subject) or 1.0
    return rarest in hit or sum(k.weight for k in hit) / total >= 0.5


_OVERRIDE_SENT_RE = re.compile(r"\b(overrid\w*|supersed\w*|replac\w*|instead of|takes precedence)\b", re.I)


def _overridden_subject_penalty(c: Candidate, analysis: T.QueryAnalysis) -> float:
    """Penalise a clause whose match on the question's qualifier is only in its override sentence.

    "For temperature-controlled shipments ... 14 days. This rule overrides the STANDARD shipment
    deadline" mentions "standard" only as the rule it displaces, so for a question about
    standard shipments it is the overridden subject, not the governing rule.
    """
    if not analysis.qualifiers or analysis.intent.value_re is None:
        return 0.0
    sentences = T.split_sentences(c.text)
    value_sents = [s for s in sentences if analysis.intent.value_re.search(s) and not _OVERRIDE_SENT_RE.search(s)]
    override_sents = [s for s in sentences if _OVERRIDE_SENT_RE.search(s)]
    if not value_sents or not override_sents:
        return 0.0
    own = T.stems(" ".join(value_sents) + " " + (c.section_path or ""))
    over = T.stems(" ".join(override_sents))
    displaced = [q for q in analysis.qualifiers if not T.concept_in(q, own) and T.concept_in(q, over)]
    return 1.5 * len(displaced)


def _governing_score(c: Candidate) -> float:
    g = c.heading_spec * 2 + (0.6 if c.has_override else 0) - (1.0 if c.scope_limited else 0)
    if T.GENERAL_RE.search(c.quote or "") and c.heading_spec == 0:
        g -= 0.3
    return g + c.coverage


def _governing_reasons(primary: Candidate, others: list[Candidate], ns: list[int],
                       analysis: T.QueryAnalysis) -> str:
    reasons = []
    quals = [q.label for q in analysis.qualifiers
             if T.concept_in(q, T.stems((primary.section_path or "") + " " + primary.text))]
    if quals:
        sec = primary.section_path or f"{primary.filename} p.{primary.page_no}"
        reasons.append(f"it is the specific provision for this case ({sec}), and a specific "
                       f"rule overrides a general one")
    if primary.has_override:
        reasons.append("it expressly says it overrides the general deadline/rule")
    for c, n in zip(others, ns, strict=True):
        if c.scope_limited:
            reasons.append(f"[{n}] applies to {c.scope_limited} only")
        elif c.has_override and c.heading_spec < primary.heading_spec and c.section_path:
            reasons.append(f"[{n}] is a special rule limited to {c.section_path}, which the "
                           f"question does not concern")
        elif T.GENERAL_RE.search(c.quote or c.text):
            reasons.append(f"[{n}] is the general/standard rule")
    if not reasons:
        reasons.append("it is the closest match to the question; please review both provisions")
    return "; ".join(reasons)


def _not_stated_sentence(c: Candidate) -> str | None:
    for s in T.split_sentences(c.text):
        if T.NOT_STATED_RE.search(s):
            return s[:400]
    return None


def _cite(b: AnswerBuilder, c: Candidate) -> int:
    return b.cite(document_id=c.document_id, filename=c.filename, page_no=c.page_no,
                  chunk_id=c.chunk_id, kind=c.kind, section_path=c.section_path, quote=c.quote,
                  context=bounded_context(c), bbox=c.bbox)


def _cap(s: str | None) -> str:
    return (s[:1].upper() + s[1:]) if s else ""


# ----------------------------------------------------------- entity answers
_ROLE_WORD = {"seller": "Supplier", "manufacturer": "Manufacturer", "buyer": "Billed to (buyer)",
              "consignee": "Shipped to (consignee)"}


def _cite_fact(conn, workspace_id, b: AnswerBuilder, f: dict) -> int:
    ch = E.fact_chunk(conn, workspace_id, f)
    quote = f.get("anchor_text") or " ".join(x for x in (f.get("name"), f.get("gstin")) if x)
    if ch:
        return b.cite(document_id=f["document_id"], filename=f["filename"], page_no=f["page_no"],
                      chunk_id=ch["id"], kind=ch["kind"], section_path=ch["section_path"],
                      quote=quote, context=(ch.get("context_text") or ch["text"])[:1200],
                      bbox=f.get("bbox") or ch.get("bbox"))
    return b.cite(document_id=f["document_id"], filename=f["filename"], page_no=f["page_no"],
                  chunk_id=None, kind="field", section_path=None, quote=quote, context=quote,
                  bbox=f.get("bbox"))


def _dedupe_by_name(facts: list[dict]) -> list[dict]:
    # prefer original invoices over credit notes / other documents
    order = {"invoice": 0, "credit_note": 1}
    facts = sorted(facts, key=lambda f: order.get(f.get("doc_type") or "", 2))
    out: list[dict] = []
    for f in facts:
        if not f.get("name"):
            continue
        if any(E.names_match(f["name"], g["name"]) for g in out):
            continue
        out.append(f)
    return out


def _topic_label(topic: str | None) -> str:
    return _cap(topic) if topic else "All documents"


def _docs_for(conn, workspace_id, document_id, topic: str | None) -> list[E.TopicDoc] | None:
    if topic is None:
        return None  # = every document in scope
    return E.resolve_topic_documents(conn, workspace_id, document_id, topic)


def _answer_entity_part(conn, workspace_id, document_id, part: E.EntityPart, b: AnswerBuilder) -> None:
    topics: list[str | None] = list(part.topics) or [None]

    for role in part.roles:
        for topic in topics:
            label = f"{_ROLE_WORD.get(role, role)} of {topic}" if topic else _ROLE_WORD.get(role, role)
            docs = _docs_for(conn, workspace_id, document_id, topic)
            if docs is not None and not docs:
                # maybe the "topic" is a party name, e.g. "who manufactured for Northforge"
                b.lines.append(f"{_topic_label(topic)} — {role}: {NOT_FOUND} (no indexed document covers this item).")
                b.unanswered.append(label)
                continue
            ids = [d.document_id for d in docs] if docs is not None else None
            facts = _dedupe_by_name(E.load_facts(conn, workspace_id, ids, [role]))
            if document_id and ids is None:
                facts = [f for f in facts if str(f["document_id"]) == document_id]
            if not facts:
                b.lines.append(f"{_topic_label(topic)} — {role}: {NOT_FOUND}.")
                b.unanswered.append(label)
                continue
            descs = []
            for f in facts:
                n = _cite_fact(conn, workspace_id, b, f)
                b.add_fact(f, n)
                extra = ""
                if role == "seller":
                    mf = [m for m in E.load_facts(conn, workspace_id, [str(f["document_id"])], ["manufacturer"])
                          if m.get("name") and not E.names_match(m["name"], f["name"])]
                    if mf:
                        mn = _cite_fact(conn, workspace_id, b, mf[0])
                        b.add_fact(mf[0], mn)
                        extra = f" (the invoice names {mf[0]['name']} as manufacturer [{mn}])"
                descs.append(f"{f['name']} — {f['filename']} [{n}]{extra}")
            verb = {"seller": "supplied by", "manufacturer": "manufactured by",
                    "buyer": "billed to", "consignee": "shipped to"}.get(role, role)
            b.lines.append(f"{_topic_label(topic)}: {verb} " + "; ".join(descs) + ".")
            b.answered_parts += 1

    if part.gstin_of is not None or (part.roles == [] and part.gstin_of is None):
        for topic in topics:
            _answer_gstin(conn, workspace_id, document_id, part.gstin_of, topic, b)


def _answer_gstin(conn, workspace_id, document_id, role: str | None, topic: str | None,
                  b: AnswerBuilder) -> None:
    # --- "GSTIN of <party name>" --------------------------------------------------------
    if role is None:
        if not topic:
            _list_gstins(conn, workspace_id, document_id, b)
            return
        cands = [f for f in E.load_facts(conn, workspace_id, None, None)
                 if f.get("name") and (E.names_match(topic, f["name"]) or
                                       topic.lower() in f["name"].lower() or
                                       any(isinstance(v, str) and E.names_match(topic, v)
                                           for v in (f.get("attributes") or {}).values()))]
        if document_id:
            cands = [f for f in cands if str(f["document_id"]) == document_id]
        with_g = [f for f in cands if f.get("gstin")]
        if not with_g:
            b.lines.append(f"GSTIN of {topic}: {NOT_FOUND}.")
            b.unanswered.append(f"GSTIN of {topic}")
            return
        f = sorted(with_g, key=lambda x: 0 if x["role"] == "gst_registrant" else 1)[0]
        n = _cite_fact(conn, workspace_id, b, f)
        b.add_fact(f, n)
        b.lines.append(f"GSTIN of {f['name']}: {f['gstin']} ({f['role'].replace('_', ' ')}, {f['filename']}) [{n}].")
        b.answered_parts += 1
        return

    topic_txt = f"the {topic} {_role_noun(role)}" if topic else f"the {_role_noun(role)}"
    docs = _docs_for(conn, workspace_id, document_id, topic)
    if docs is not None and not docs:
        b.lines.append(f"GSTIN of {topic_txt}: {NOT_FOUND} (no indexed document covers this item).")
        b.unanswered.append(f"GSTIN of {topic_txt}")
        return
    ids = [d.document_id for d in docs] if docs is not None else None

    if role == "manufacturer":
        _answer_manufacturer_gstin(conn, workspace_id, document_id, ids, topic_txt, b)
        return

    facts = _dedupe_by_name(E.load_facts(conn, workspace_id, ids, [role]))
    if document_id:
        facts = [f for f in facts if str(f["document_id"]) == document_id]
    if not facts:
        b.lines.append(f"GSTIN of {topic_txt}: {NOT_FOUND} (party not identified).")
        b.unanswered.append(f"GSTIN of {topic_txt}")
        return
    for f in facts:
        n = _cite_fact(conn, workspace_id, b, f)
        if f.get("gstin"):
            b.add_fact(f, n)
            b.lines.append(f"GSTIN of {topic_txt} ({f['name']}): {f['gstin']}, as printed on {f['filename']} [{n}].")
            b.answered_parts += 1
        else:
            b.add_fact(f, n, gstin=None)
            b.lines.append(f"GSTIN of {topic_txt} ({f['name']}): {NOT_FOUND} — "
                           f"{f['filename']} does not print one [{n}].")
            b.unanswered.append(f"GSTIN of {topic_txt} ({f['name']})")


def _list_gstins(conn, workspace_id, document_id, b: AnswerBuilder) -> None:
    """'What is the GSTIN?' without a party: list every printed GSTIN in scope, by role."""
    facts = [f for f in E.load_facts(conn, workspace_id, [document_id] if document_id else None, None)
             if f.get("gstin") and f.get("name")]
    if not facts or (not document_id and len({f["document_id"] for f in facts}) > 3):
        b.lines.append(f"GSTIN: {NOT_FOUND} — please name the party or document.")
        b.unanswered.append("GSTIN (no party or document named)")
        return
    for f in facts:
        n = _cite_fact(conn, workspace_id, b, f)
        b.add_fact(f, n)
        b.lines.append(f"GSTIN of {f['name']} ({f['role'].replace('_', ' ')}): {f['gstin']} [{n}].")
    b.answered_parts += 1


def _role_noun(role: str) -> str:
    return {"seller": "supplier", "buyer": "buyer", "consignee": "consignee",
            "manufacturer": "manufacturer"}.get(role, role)


def _answer_manufacturer_gstin(conn, workspace_id, document_id, ids, topic_txt: str, b: AnswerBuilder) -> None:
    """Manufacturer GSTIN only from registration evidence matching the manufacturer's name."""
    mfacts = _dedupe_by_name(E.load_facts(conn, workspace_id, ids, ["manufacturer"]))
    if document_id and ids is None:
        mfacts = [f for f in mfacts if str(f["document_id"]) == document_id]
    if not mfacts:
        b.lines.append(f"GSTIN of {topic_txt}: {NOT_FOUND} (no manufacturer is named).")
        b.unanswered.append(f"GSTIN of {topic_txt}")
        return
    sellers = E.load_facts(conn, workspace_id, ids, ["seller"])
    for mf in mfacts:
        regs = E.registrations_for(conn, workspace_id, mf["name"])
        # never accept a GSTIN that is printed for a seller on the same documents (distributor)
        seller_gstins = {s["gstin"] for s in sellers if s.get("gstin")
                         and not E.names_match(s.get("name"), mf["name"])}
        regs = [r for r in regs if r["gstin"] not in seller_gstins]
        if regs:
            r = regs[0]
            n_reg = _cite_fact(conn, workspace_id, b, r)
            n_mf = _cite_fact(conn, workspace_id, b, mf) if not mf.get("gstin") or mf is not r else n_reg
            b.add_fact(mf, n_mf, gstin=mf.get("gstin"))
            b.add_fact(r, n_reg)
            alias = (r.get("attributes") or {}).get("trade_name")
            alias_txt = f", trade name {alias}" if alias else ""
            src = ("its GST registration record" if r["role"] == "gst_registrant"
                   else "the manufacturer details printed")
            line = (f"GSTIN of {topic_txt} ({mf['name']}): {r['gstin']}, from {src} "
                    f"({r['filename']}, legal name {r['name']}{alias_txt}) [{n_reg}]; the manufacturer "
                    f"is named on the supplier's document [{n_mf}].")
            dist = [s for s in sellers if s.get("gstin") and not E.names_match(s.get("name"), mf["name"])]
            if dist:
                line += (f" The GSTIN printed on the supplier's invoice belongs to the seller "
                         f"{dist[0]['name']}, not to the manufacturer.")
            b.lines.append(line)
            b.answered_parts += 1
        else:
            n_mf = _cite_fact(conn, workspace_id, b, mf)
            b.add_fact(mf, n_mf, gstin=None)
            b.lines.append(
                f"GSTIN of {topic_txt} ({mf['name']}): {NOT_FOUND}. The supplier's document names "
                f"the manufacturer [{n_mf}] but prints no GSTIN for it, and no GST registration for "
                f"{mf['name']} is indexed; the seller's GSTIN must not be used for the manufacturer.")
            b.unanswered.append(f"GSTIN of {topic_txt} ({mf['name']})")


__all__ = ["search_passages", "answer_question"]

