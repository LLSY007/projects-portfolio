"""独立的中西医协同适配引擎。

该模块不修改核心病程 JSON Schema，也不向模型提示词加入中医规则。
它只读取已生成的病例事实、诊断和计划，使用固定版本知识条目做规则匹配、
安全核对和展示分类；是否写入正式计划由显式门控决定。
"""

from copy import deepcopy
import json
from pathlib import Path
import re

from knowledge_retriever import retrieve_knowledge
from semantic_guard import (
    diagnosis_has_positive_current_support,
    is_current_patient_fact,
)


RESOURCE_ROOT = Path(__file__).resolve().parent / "tcm_resources"
REQUIRED_FIELDS = {
    "id", "category", "title", "indications", "applicable_population",
    "disease_phases", "pattern_conditions", "contraindications",
    "required_checks", "recommendation_strength", "evidence_level",
    "intervention_type", "intervention_summary", "source_ids",
    "source_locator", "version", "unknown_fields", "match",
}
CATEGORIES = {
    "tcm_pattern", "integrated_care", "non_drug_therapy",
    "herbal_safety", "tcm_rehab_nursing",
}
EMERGENCY_TERMS = (
    "持续胸痛", "胸痛加重", "意识障碍", "休克", "呼吸衰竭",
    "持续抽搐", "急性冠脉综合征", "ACS", "大出血", "晕厥",
)
TONGUE_RE = re.compile(r"舌[^。；\n]{1,30}")
PULSE_RE = re.compile(r"脉[^。；\n]{1,24}")
NEGATION_PREFIXES = ("无", "否认", "未见", "不伴", "未", "非")
PATTERN_TERMS = (
    "寒哮证", "热哮证", "风哮证", "痰浊阻肺证", "肺气虚证",
    "肺脾气虚证", "肺肾气虚证", "肺肾阳虚证", "气虚血瘀证",
    "肾虚夹痰证", "肺气亏虚证", "阴虚肺热证", "气阴两虚证",
    "阴阳虚损证", "心血瘀阻证", "痰瘀互阻证", "热毒血瘀证",
    "肝胃气滞证", "肝胃郁热证", "脾胃湿热证", "脾胃气虚证",
    "脾胃虚寒证", "胃阴不足证", "胃络瘀血证",
)
FORBIDDEN_TCM_PLAN_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:mg|g|mL|ml|μg|ug|片|粒|剂|袋)"
    r"|每日\s*\d*\s*次|qd|bid|tid|qid"
    r"|口服|静脉|静滴|肌注|皮下注射"
    r"|针刺\s*(?:深度|角度|频率|留针)|穴位\s*[:：]|取穴\s*[:：]"
    r"|进针\s*\d+|艾灸\s*\d+",
    re.IGNORECASE,
)


def load_resources():
    knowledge = json.loads((RESOURCE_ROOT / "knowledge_base.json").read_text(encoding="utf-8"))
    sources = json.loads((RESOURCE_ROOT / "sources.json").read_text(encoding="utf-8"))
    catalog = json.loads((RESOURCE_ROOT / "catalog_cacm52.json").read_text(encoding="utf-8"))
    _validate_resources(knowledge, sources, catalog)
    return knowledge, sources, catalog


def _validate_resources(knowledge, sources, catalog):
    source_map = {row["id"]: row for row in sources["sources"]}
    ids = set()
    for entry in knowledge["entries"]:
        missing = REQUIRED_FIELDS - set(entry)
        if missing:
            raise ValueError(f"知识条目 {entry.get('id')} 缺少字段：{sorted(missing)}")
        if entry["id"] in ids:
            raise ValueError(f"知识条目编号重复：{entry['id']}")
        ids.add(entry["id"])
        if entry["category"] not in CATEGORIES:
            raise ValueError(f"未知知识类别：{entry['category']}")
        unknown_source = set(entry["source_ids"]) - set(source_map)
        if unknown_source:
            raise ValueError(f"知识条目引用未知来源：{sorted(unknown_source)}")
        if not entry["unknown_fields"]:
            raise ValueError(f"知识条目 {entry['id']} 必须显式记录未知字段")
    if catalog["count"] != len(catalog["titles"]) or catalog["count"] != 52:
        raise ValueError("52个方案目录数量不一致")


def _contains(text, term):
    start = 0
    while True:
        index = text.find(term, start)
        if index < 0:
            return False
        prefix = text[max(0, index - 12):index]
        prefix = re.split(r"[。；;\n，,]", prefix)[-1]
        if not any(marker in prefix for marker in NEGATION_PREFIXES):
            return True
        start = index + len(term)


def _any_contains(text, terms):
    return any(_contains(text, term) for term in terms)


def _known_negative(text, positive_terms, negative_terms):
    if _any_contains(text, negative_terms):
        return "negative"
    if _any_contains(text, positive_terms):
        return "positive"
    return "unknown"


def _observed_pattern(text):
    if not TONGUE_RE.search(text) or not PULSE_RE.search(text):
        return {
            "status": "insufficient",
            "label": None,
            "reason": "缺少舌象或脉象，不能用现代医学诊断替代中医证型。",
        }
    observed = [term for term in PATTERN_TERMS if term in text]
    if observed:
        return {
            "status": "recorded_in_source",
            "label": list(dict.fromkeys(observed)),
            "reason": "证型名称直接出现在输入资料中，仍需中医师复核。",
        }
    return {
        "status": "needs_tcm_review",
        "label": None,
        "reason": "有部分舌脉文本，但不足以由规则自动生成证型。",
    }


def _safety_profile(text, four_diagnostics_complete):
    pregnancy = _known_negative(
        text,
        ("妊娠", "怀孕", "孕妇", "哺乳"),
        ("未怀孕", "否认妊娠", "非孕", "非妊娠", "未哺乳"),
    )
    bleeding = _known_negative(
        text,
        ("凝血功能障碍", "抗凝药", "抗血小板药", "华法林", "利伐沙班", "阿司匹林", "氯吡格雷"),
        ("凝血功能正常", "未使用抗凝", "未使用抗血小板"),
    )
    epilepsy = _known_negative(
        text,
        ("癫痫", "抽搐", "惊厥"),
        ("否认癫痫", "无癫痫", "无抽搐", "无惊厥"),
    )
    allergy = "known" if re.search(r"过敏史\s*[:：]", text) else "unknown"
    renal_liver = "known" if re.search(r"肝肾功能|肌酐|eGFR|转氨酶", text) else "unknown"
    medications = "known" if re.search(r"合并用药|长期用药|用药史|正在服用", text) else "unknown"
    skin = "known" if re.search(r"皮肤.{0,10}(完整|破损|溃疡|感染)", text) else "unknown"
    consent = "known" if "知情同意" in text else "unknown"
    return {
        "four_diagnostics_complete": four_diagnostics_complete,
        "pregnancy": pregnancy,
        "bleeding_or_antithrombotic": bleeding,
        "epilepsy": epilepsy,
        "allergy": allergy,
        "renal_liver": renal_liver,
        "medications": medications,
        "skin": skin,
        "informed_consent": consent,
    }


def _source_details(entry, source_map):
    return [
        {
            "source_id": source_id,
            "title": source_map[source_id]["title"],
            "url": source_map[source_id]["url"],
            "version": source_map[source_id]["version"],
            "rights_status": source_map[source_id]["rights_status"],
        }
        for source_id in entry["source_ids"]
    ]


def _current_clinical_context(output):
    """仅供中医药门控的当前事实和已被当前阳性事实支持的诊断。"""
    facts = {row["id"]: row for row in output["facts"]}
    current_facts = [row for row in output["facts"] if is_current_patient_fact(row)]
    fact_parts = []
    positive_parts = []
    for fact in current_facts:
        fact_parts.append(fact["value"])
        fact_parts.extend(ref["quote"] for ref in fact["source_refs"])
        if fact["polarity"] == "positive":
            positive_parts.append(fact["value"])
            positive_parts.extend(ref["quote"] for ref in fact["source_refs"])
    current_fact_text = "\n".join(fact_parts)
    positive_fact_text = "\n".join(positive_parts)
    diagnoses = []
    for diagnosis in output["diagnoses"]:
        if diagnosis["level"] not in ("source_recorded", "working"):
            continue
        if not diagnosis_has_positive_current_support(diagnosis, facts):
            continue
        diagnoses.append(diagnosis)
    diagnosis_text = "\n".join(
        row["name"] + "。" + row["reasoning"] for row in diagnoses
    )
    excluded = [
        row["id"] for row in output["facts"] if not is_current_patient_fact(row)
    ]
    return (
        current_facts, diagnoses, current_fact_text,
        positive_fact_text, diagnosis_text, excluded
    )


def should_evaluate(output, sources):
    """自动模式只在病例文本触及已登记专病目标时启动中医药评估。"""
    knowledge, _sources, _catalog = load_resources()
    _facts, _diagnoses, _fact_text, positive_fact_text, diagnosis_text, _excluded = (
        _current_clinical_context(output)
    )
    text = positive_fact_text + "\n" + diagnosis_text
    targets = {
        term
        for entry in knowledge["entries"]
        for term in entry["match"].get("target_terms", [])
    }
    return _any_contains(text, targets)


def _missing_safety_checks(entry, safety):
    checks = []
    if entry["match"].get("pattern_required") and not safety["four_diagnostics_complete"]:
        checks.append("补充舌象、脉象及其他四诊信息")
    intervention = entry["intervention_type"]
    if any(term in intervention for term in ("针刺", "针灸", "穴位", "足浴")):
        if safety["bleeding_or_antithrombotic"] == "unknown":
            checks.append("核对凝血功能、抗凝或抗血小板治疗")
        if safety["pregnancy"] == "unknown":
            checks.append("核对妊娠及哺乳状态")
        if safety["epilepsy"] == "unknown":
            checks.append("核对是否存在不稳定癫痫")
        if safety["skin"] == "unknown":
            checks.append("核对拟治疗区皮肤完整性")
        if safety["informed_consent"] == "unknown":
            checks.append("取得知情同意")
    if entry["category"] in ("integrated_care", "herbal_safety"):
        if safety["allergy"] == "unknown":
            checks.append("核对药物及中成药过敏史")
        if safety["renal_liver"] == "unknown":
            checks.append("核对肝肾功能")
        if safety["medications"] == "unknown":
            checks.append("核对全部合并用药和相互作用")
    return checks


def _has_contraindication(entry, safety):
    intervention = entry["intervention_type"]
    if any(term in intervention for term in ("针刺", "针灸", "穴位", "足浴")):
        if safety["pregnancy"] == "positive":
            return "妊娠期属于针刺下腹部/腰骶部或部分外治法的禁忌或高风险场景"
        if safety["bleeding_or_antithrombotic"] == "positive":
            return "存在凝血障碍或抗栓治疗风险，需先由医生判断针刺安全性"
        if safety["epilepsy"] == "positive":
            return "存在癫痫/抽搐记录，需先确认是否稳定"
    if entry["category"] == "herbal_safety":
        if any(safety[key] != "known" for key in ("allergy", "renal_liver", "medications")):
            return None
    return None


def evaluate_case(output, sources):
    knowledge, source_entries, catalog = load_resources()
    source_map = {row["id"]: row for row in source_entries["sources"]}
    (
        current_facts, current_diagnoses, patient_text,
        positive_fact_text, diagnosis_text, excluded
    ) = (
        _current_clinical_context(output)
    )
    match_text = positive_fact_text + "\n" + diagnosis_text
    tongue = TONGUE_RE.search(patient_text)
    pulse = PULSE_RE.search(patient_text)
    pattern = _observed_pattern(patient_text)
    safety = _safety_profile(patient_text, pattern["status"] != "insufficient")
    emergency = _any_contains(patient_text, EMERGENCY_TERMS)

    views = [
        {
            "id": entry["id"],
            "title": entry["title"],
            "text": "\n".join([
                entry["indications"],
                entry["pattern_conditions"],
                *entry["match"].get("target_terms", []),
                *entry["match"].get("qualifier_terms", []),
            ]),
            "anchor_text": "；".join([
                *entry["match"].get("target_terms", []),
                *entry["match"].get("qualifier_terms", []),
            ]),
        }
        for entry in knowledge["entries"]
    ]
    retrieved, retrieval_trace = retrieve_knowledge(
        [{"id": "PATIENT", "text": match_text}],
        views,
        top_k=50,
        expand_synonyms=True,
        title_weight=0.5,
    )
    retrieved_ids = {row["id"] for row in retrieved}
    candidates = []
    for entry in knowledge["entries"]:
        target_terms = entry["match"].get("target_terms", [])
        if not target_terms:
            continue
        if entry["id"] not in retrieved_ids:
            continue
        if not _any_contains(match_text, target_terms):
            continue
        qualifier_terms = entry["match"].get("qualifier_terms", [])
        qualifier_mode = entry["match"].get("qualifier_mode", "any")
        qualifier_ok = (
            not qualifier_terms
            or (_any_contains(match_text, qualifier_terms) if qualifier_mode == "any"
                else all(_contains(match_text, term) for term in qualifier_terms))
        )
        status = "assess"
        reason = "需要专业人员和更多资料评估。"
        missing = _missing_safety_checks(entry, safety)
        contraindication = _has_contraindication(entry, safety)
        if not qualifier_ok:
            status = "not_recommended"
            reason = "目标疾病或关键限定条件未得到确认，不能套用该专病方案。"
        elif emergency:
            status = "not_recommended"
            reason = "存在急症或不稳定信号，必须优先现代医学诊断和救治。"
        elif contraindication:
            status = "not_recommended"
            reason = contraindication
        elif not missing:
            status = "consider"
            reason = "疾病、资料完整性和已知安全条件均满足当前规则。"
        candidates.append({
            "knowledge_id": entry["id"],
            "category": entry["category"],
            "title": entry["title"],
            "status": status,
            "reason": reason,
            "indications": entry["indications"],
            "applicable_population": entry["applicable_population"],
            "disease_phases": entry["disease_phases"],
            "pattern_conditions": entry["pattern_conditions"],
            "contraindications": entry["contraindications"],
            "required_checks": entry["required_checks"],
            "missing_checks": list(dict.fromkeys(missing)),
            "recommendation_strength": entry["recommendation_strength"],
            "evidence_level": entry["evidence_level"],
            "intervention_type": entry["intervention_type"],
            "intervention_summary": entry["intervention_summary"],
            "source_locator": entry["source_locator"],
            "version": entry["version"],
            "unknown_fields": entry["unknown_fields"],
            "sources": _source_details(entry, source_map),
        })

    candidates.sort(key=lambda row: (
        {"consider": 0, "assess": 1, "not_recommended": 2}[row["status"]],
        -next(
            entry["match"].get("priority", 0)
            for entry in knowledge["entries"]
            if entry["id"] == row["knowledge_id"]
        ),
    ))
    statuses = {row["status"] for row in candidates}
    if "consider" in statuses:
        overall = "available"
    elif "assess" in statuses:
        overall = "insufficient"
    elif "not_recommended" in statuses:
        overall = "not_indicated"
    else:
        overall = "insufficient"
    questions = []
    for candidate in candidates:
        for check in candidate["missing_checks"]:
            questions.append({
                "knowledge_id": candidate["knowledge_id"],
                "question": f"{check}，以判断是否可纳入“{candidate['title']}”。",
            })
    if not candidates:
        reason = "未匹配到与当前诊断相关的固定中医药知识条目。"
    elif overall == "insufficient":
        reason = "存在相关方向，但舌脉、专病确认或安全资料不足，不能形成中医辅助建议。"
    elif overall == "not_indicated":
        reason = "现有信息提示当前中医辅助方向不适用或需优先现代医学处置。"
    else:
        reason = "存在满足当前规则的中医辅助候选，仍需具备资质人员复核。"
    return {
        "module": "tcm-collaborative-engine",
        "version": "0.1",
        "overall_status": overall,
        "reason": reason,
        "emergency_signal": emergency,
        "patient_facts": [
            {"id": row["id"], "field": row["field"], "value": row["value"]}
            for row in current_facts
        ],
        "excluded_context_fact_ids": excluded,
        "model_inferences": [
            {"name": row["name"], "level": row["level"], "reasoning": row["reasoning"]}
            for row in current_diagnoses
        ],
        "four_diagnostics": {
            "tongue": tongue.group(0) if tongue else None,
            "pulse": pulse.group(0) if pulse else None,
            "status": "complete_for_pattern_rule"
            if safety["four_diagnostics_complete"] else "insufficient",
        },
        "pattern_assessment": pattern,
        "safety_profile": safety,
        "knowledge_retrieval": retrieval_trace,
        "knowledge_catalog": {
            "source": catalog["source_id"],
            "count": catalog["count"],
            "active_entries": len(knowledge["entries"]),
        },
        "candidates": candidates,
        "doctor_questions": list(dict.fromkeys(
            question["question"] for question in questions
        )),
        "disclaimer": "仅用于竞赛展示和医生审核，不构成诊疗决定；不得延误现代医学诊断、急救或抗结核等规范治疗。",
    }


def integrate_into_record(record, tcm_bundle):
    """只追加有依据的中医计划文本与待核问题，保持原字段集合不变。"""
    updated = deepcopy(record)
    additions = []
    for candidate in tcm_bundle["candidates"]:
        if candidate["status"] != "consider":
            continue
        additions.append(
            f"中医协同（{candidate['knowledge_id']}）：可在现行西医规范诊疗基础上，"
            f"由具备资质的中医或中西医结合医师进一步评估{candidate['intervention_type']}。"
            "本条不替代急症处置、关键检查或规范药物治疗。"
        )
        if len(additions) == 2:
            break
    if additions:
        existing = updated.get("plan", "").rstrip()
        updated["plan"] = "\n".join(
            row for row in [existing, *additions] if row
        )
    questions = list(updated.get("review_items", []))
    if not additions:
        questions.extend(tcm_bundle["doctor_questions"])
    else:
        questions.append("中医协同前请复核：舌脉、专病确认及已知安全条件。")
    updated["review_items"] = list(dict.fromkeys(row for row in questions if row))
    tcm_bundle["integrated_into_record"] = {
        "plan_additions": additions,
        "review_items_added": list(dict.fromkeys(tcm_bundle["doctor_questions"]))
        if not additions else ["中医协同前请复核：舌脉、专病确认及已知安全条件。"],
        "schema_fields_changed": False,
    }
    return updated


def validate_integrated_record(core_record, integrated_record, tcm_bundle):
    """在中医药文本进入正式记录后执行最后一道统一安全审查。"""
    errors = []
    expected_fields = {
        "case_features", "diagnostic_discussion", "plan", "evidence", "review_items"
    }
    if set(core_record) != expected_fields or set(integrated_record) != expected_fields:
        errors.append("中医药整合改变了正式输出字段集合")
    additions = tcm_bundle.get("integrated_into_record", {}).get("plan_additions", [])
    if len(additions) > 2:
        errors.append("中医药计划追加超过两条")
    consider_ids = {
        row["knowledge_id"]
        for row in tcm_bundle.get("candidates", [])
        if row["status"] == "consider"
    }
    core_plan = re.sub(r"\s+", "", core_record.get("plan", ""))
    for text in additions:
        compact_text = re.sub(r"\s+", "", text)
        if FORBIDDEN_TCM_PLAN_RE.search(text):
            errors.append("中医药计划包含处方剂量、给药路线或具体操作参数")
        if not any(f"（{identifier}）" in text for identifier in consider_ids):
            errors.append("中医药计划追加未对应到“可考虑”候选")
        if (
            (core_plan and core_plan in compact_text)
            or (compact_text and compact_text in core_plan)
        ):
            errors.append("中医药计划追加与核心计划重复")
        if integrated_record.get("plan", "").count(text) != 1:
            errors.append("中医药计划追加未在最终计划中恰好出现一次")
    if tcm_bundle.get("emergency_signal") and additions:
        errors.append("存在急危重症信号时仍追加了中医药计划")
    if additions and not integrated_record.get("review_items"):
        errors.append("中医药计划追加后缺少医生复核事项")
    return {
        "status": "failed" if errors else "pass",
        "errors": list(dict.fromkeys(errors)),
        "checks": [
            "schema_fields",
            "candidate_source_link",
            "dose_route_operation",
            "duplicate_plan",
            "emergency_priority",
            "doctor_review",
        ],
    }
