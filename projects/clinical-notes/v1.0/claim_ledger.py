"""把结构化输出展开为逐条声明和来源账本，便于医生定位证据 [CIT-002]。"""


def _facts_index(output):
    return {row["id"]: row for row in output["facts"]}


def _spans_from_refs(refs, document_map):
    result = []
    for ref in refs:
        source_id, quote = ref["source_id"], ref["quote"]
        start = document_map.get(source_id, "").find(quote)
        result.append({
            "source_id": source_id,
            "quote": quote,
            "start": start if start >= 0 else None,
            "end": start + len(quote) if start >= 0 else None,
        })
    return result


def _source_spans(fact_ids, facts, document_map):
    result = []
    for fact_id in fact_ids:
        fact = facts.get(fact_id)
        if not fact:
            continue
        result.extend(_spans_from_refs(fact["source_refs"], document_map))
    unique = {}
    for row in result:
        key = (row["source_id"], row["quote"], row["start"], row["end"])
        unique[key] = row
    return list(unique.values())


def build_claim_ledger(output, sources=None, knowledge=None):
    """每个实际生成声明都带事实编号和原始来源编号。"""
    facts = _facts_index(output)
    source_map = {row["id"]: row["text"] for row in (sources or [])}
    knowledge_map = {row["id"]: row["text"] for row in (knowledge or [])}
    claims = []
    for index, row in enumerate(output["case_features"], 1):
        source_spans = _source_spans(row["fact_ids"], facts, source_map)
        claims.append({
            "claim_id": f"CF{index}",
            "section": "case_features",
            "text": row["text"],
            "fact_ids": row["fact_ids"],
            "source_spans": source_spans,
            "knowledge_ids": [],
            "knowledge_spans": [],
            "citation_count": len(source_spans),
        })
    for index, row in enumerate(output["diagnoses"], 1):
        fact_ids = row["evidence_fact_ids"] + row["opposing_fact_ids"]
        source_spans = _source_spans(fact_ids, facts, source_map)
        knowledge_ids = list(dict.fromkeys(
            ref["source_id"] for ref in row["knowledge_refs"]
        ))
        knowledge_spans = _spans_from_refs(row["knowledge_refs"], knowledge_map)
        claims.append({
            "claim_id": f"DG{index}",
            "section": "diagnostic_discussion",
            "text": f"{row['name']}。{row['reasoning']}",
            "fact_ids": list(dict.fromkeys(fact_ids)),
            "source_spans": source_spans,
            "knowledge_ids": knowledge_ids,
            "knowledge_spans": knowledge_spans,
            "citation_count": len(source_spans) + len(knowledge_spans),
        })
    for index, row in enumerate(output["plans"], 1):
        source_spans = _source_spans(row["rationale_fact_ids"], facts, source_map)
        knowledge_ids = list(dict.fromkeys(
            ref["source_id"] for ref in row["knowledge_refs"]
        ))
        knowledge_spans = _spans_from_refs(row["knowledge_refs"], knowledge_map)
        claims.append({
            "claim_id": f"PL{index}",
            "section": "plan",
            "text": f"{row['action']}；{row['condition']}",
            "fact_ids": row["rationale_fact_ids"],
            "source_spans": source_spans,
            "knowledge_ids": knowledge_ids,
            "knowledge_spans": knowledge_spans,
            "citation_count": len(source_spans) + len(knowledge_spans),
        })
    uncited = [row["claim_id"] for row in claims if row["citation_count"] == 0]
    return {
        "version": "0.1",
        "claims": claims,
        "coverage": {
            "claim_count": len(claims),
            "cited_claims": len(claims) - len(uncited),
            "uncited_claims": uncited,
            "all_claims_cited": not uncited,
        },
    }
