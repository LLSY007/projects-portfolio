"""结构化现代医学知识库和病例相关检索。"""

import json
from pathlib import Path

from knowledge_retriever import retrieve_knowledge


RESOURCE_ROOT = Path(__file__).resolve().parent / "medical_resources"
REQUIRED_FIELDS = {
    "id", "category", "title", "clinical_problem", "applicable_conditions",
    "core_content", "diagnostic_differential", "investigation_management",
    "contraindications_limits", "source_ids", "source_locator",
    "source_version", "evidence_level", "rights_status", "match",
}


def _entry_text(entry):
    return "\n".join([
        entry["clinical_problem"],
        entry["applicable_conditions"],
        entry["core_content"],
        entry["diagnostic_differential"],
        entry["investigation_management"],
        entry["contraindications_limits"],
        "；".join(entry["match"]["terms"]),
    ])


def load_knowledge_base():
    knowledge = json.loads(
        (RESOURCE_ROOT / "knowledge_base.json").read_text(encoding="utf-8")
    )
    sources = json.loads(
        (RESOURCE_ROOT / "sources.json").read_text(encoding="utf-8")
    )
    source_ids = {row["id"] for row in sources["sources"]}
    seen = set()
    for entry in knowledge["entries"]:
        missing = REQUIRED_FIELDS - set(entry)
        if missing:
            raise ValueError(f"现代医学条目 {entry.get('id')} 缺少字段：{sorted(missing)}")
        if entry["id"] in seen:
            raise ValueError(f"现代医学条目编号重复：{entry['id']}")
        seen.add(entry["id"])
        unknown = set(entry["source_ids"]) - source_ids
        if unknown:
            raise ValueError(f"现代医学条目引用未知来源：{sorted(unknown)}")
    return knowledge, sources


def retrieve_for_case(sources, top_k=5):
    """检索现代医学知识并返回模型兼容条目和审核轨迹。"""
    knowledge, registered_sources = load_knowledge_base()
    source_map = {row["id"]: row for row in registered_sources["sources"]}
    rows = [
        {
            "id": entry["id"],
            "title": entry["title"],
            "version": entry["source_version"],
            "text": _entry_text(entry),
            "anchor_text": "；".join(entry["match"]["terms"]),
            "_entry": entry,
        }
        for entry in knowledge["entries"]
    ]
    selected, trace = retrieve_knowledge(
        sources,
        rows,
        top_k=top_k,
        expand_synonyms=True,
        title_weight=0.75,
    )
    # 模型提示只保留相对高分条目，避免用常见字符匹配填满上下文。
    if selected and trace.get("selected"):
        score_by_id = {
            row["id"]: row["score"] for row in trace["selected"]
            if row.get("score") is not None
        }
        top_score = max(score_by_id.values(), default=0)
        selected = [
            row for row in selected
            if score_by_id.get(row["id"], 0) >= top_score * 0.5
        ][:3]
        kept_ids = {row["id"] for row in selected}
        trace["selected"] = [
            row for row in trace["selected"] if row["id"] in kept_ids
        ]
        trace["selected_count"] = len(selected)
        trace["mode"] = "retrieved_relative_threshold" if selected else "no_positive_match"
        trace["relative_score_threshold"] = round(top_score * 0.5, 6)
        trace["max_entries_in_prompt"] = 3
    prompt_rows = []
    review_rows = []
    for row in selected:
        entry = row["_entry"]
        prompt_rows.append({
            "id": entry["id"],
            "title": entry["title"],
            "version": entry["source_version"],
            "text": row["text"],
        })
        review_rows.append({
            "id": entry["id"],
            "title": entry["title"],
            "category": entry["category"],
            "clinical_problem": entry["clinical_problem"],
            "applicable_conditions": entry["applicable_conditions"],
            "core_content": entry["core_content"],
            "diagnostic_differential": entry["diagnostic_differential"],
            "investigation_management": entry["investigation_management"],
            "contraindications_limits": entry["contraindications_limits"],
            "source_locator": entry["source_locator"],
            "source_version": entry["source_version"],
            "evidence_level": entry["evidence_level"],
            "rights_status": entry["rights_status"],
            "sources": [
                {
                    "id": source_id,
                    "title": source_map[source_id]["title"],
                    "url": source_map[source_id]["url"],
                    "version": source_map[source_id]["version"],
                }
                for source_id in entry["source_ids"]
            ],
        })
    trace["entry_count"] = len(knowledge["entries"])
    trace["source_count"] = len(registered_sources["sources"])
    return prompt_rows, review_rows, trace
