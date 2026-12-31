"""生成后规则核验：数值、单位、截止点、缺失语义和新增治疗风险。

这是对严格 JSON 合同的补充，不是医学结论判断。无法可靠判定的语义问题
应保留为人工审核事项，不能由正则表达式的通过代替医生评阅。
"""

from datetime import date
import json
from pathlib import Path
import re


DATE_RE = re.compile(r"(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})")
NUMBER_RE = re.compile(
    r"(?<![A-Za-z0-9])"
    r"(?:[<>≥≤]\s*)?\d+(?:\.\d+)?"
    r"(?:\s*(?:%|℃|°C|mmHg|kPa|g/L|mg/dL|mmol/L|μmol/L|umol/L|"
    r"U/L|IU/L|次/分|bpm|kg|cm|mm|mL|ml|L|mg|μg|ug|g|"
    r"岁|个月|小时|天|日|周|月|年))?"
)
CERTAINTY_RE = re.compile(r"确诊为|明确诊断|可排除|已排除|无需考虑|确定为")
COMPLETED_PLAN_RE = re.compile(r"已给予|已完成|已使用|已开始|已安排|已执行|已行")
DOSAGE_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:mg|g|mL|ml|μg|ug|片|粒|支|袋|胶囊)"
    r"|(?:qd|bid|tid|qid|q\d+h)\b"
    r"|每(?:日|天)?\s*\d*\s*次"
    r"|每\s*\d+\s*小时",
    re.IGNORECASE,
)
ROUTE_RE = re.compile(r"口服|静脉|静滴|静推|肌注|皮下注射|雾化吸入")
INVASIVE_RE = re.compile(
    r"气管插管|机械通气|中心静脉置管|动脉置管|胸腔穿刺|腹腔穿刺|"
    r"腰椎穿刺|骨髓穿刺|组织活检|内镜检查|(?<!非)手术治疗|血液透析"
)
ALTERNATIVE_NORMAL_RE = re.compile(r"正常|阴性|无异常|未见异常|已排除")
NEGATION_CUES = ("无", "否认", "未见", "未", "不", "阴性", "排除")
UNCERTAINTY_CUES = ("？", "?", "待核", "待确认", "可能", "疑", "未明", "不详")
GENERIC_DIAGNOSIS_TERMS = (
    "考虑", "初步", "可能", "待进一步证实", "需鉴别", "鉴别", "诊断", "疾病",
    "本次", "当前", "目前", "患者", "疑似", "待查", "待排",
)
HISTORY_FIELD_RE = re.compile(
    r"家族史|既往|个人史|婚育史|过敏史|用药史|手术史|输血史"
)
PAST_VALUE_RE = re.compile(
    r"^(?:既往|过去|曾经)|已治愈|已好转|治疗后痊愈|病愈后"
)
UNCERTAIN_DIAGNOSIS_RE = re.compile(
    r"考虑|可能|疑似|待查|待排|待证实|待进一步|不除外|需鉴别|？|\?"
)
SAFETY_CRITICAL_DIAGNOSIS_RE = re.compile(
    r"肺癌|恶性肿瘤|癌|结核|肺炎|肺栓塞|心肌梗死|冠心病|"
    r"脑梗死|脑出血|脓毒症|休克|感染性心内膜炎|主动脉夹层"
)
SYNONYM_GROUPS = json.loads(
    (Path(__file__).resolve().parent / "medical_synonyms.json").read_text(
        encoding="utf-8"
    )
)["groups"]
HIGH_RISK_TERMS = (
    "胸痛", "呼吸困难", "意识障碍", "休克", "抽搐", "晕厥",
    "咯血", "空洞", "过敏", "抗凝", "抗血小板", "肝肾功能",
    "妊娠", "血压",
)


def parse_date(value):
    if not isinstance(value, str):
        return None
    match = DATE_RE.search(value)
    if not match:
        return None
    try:
        return date(*map(int, match.groups()))
    except ValueError:
        return None


def filter_sources_by_metadata(sources, cutoff):
    """只按明确 published_at 元数据排除截止点后的资料。

    不从自由文本中的日期推断资料发布时间，避免把计划日期误当成超时资料。
    """
    cutoff_date = parse_date(cutoff)
    if cutoff_date is None:
        return list(sources), []
    kept, dropped = [], []
    for row in sources:
        published = parse_date(row.get("published_at"))
        if published is not None and published > cutoff_date:
            dropped.append(row["id"])
        else:
            kept.append(row)
    return kept, dropped


def _normalise_number(value):
    return re.sub(r"\s+", "", value)


def _numbers(text):
    text = DATE_RE.sub("", text)
    return {_normalise_number(match.group(0)) for match in NUMBER_RE.finditer(text)}


def _fact_support(fact_ids, facts, sources):
    values = []
    source_map = {row["id"]: row["text"] for row in sources}
    for ident in fact_ids:
        fact = facts.get(ident)
        if not fact:
            continue
        values.append(fact["value"])
        for ref in fact["source_refs"]:
            values.append(ref["quote"])
            values.append(source_map.get(ref["source_id"], ""))
    return "\n".join(values)


def _knowledge_support(refs):
    return "\n".join(ref["quote"] for ref in refs)


def is_current_patient_fact(fact):
    """家族史、既往史和已治愈事件不能作为本次患者诊断的直接证据。"""
    field = str(fact.get("field", "")).strip()
    value = str(fact.get("value", "")).strip()
    if HISTORY_FIELD_RE.search(field):
        return False
    if PAST_VALUE_RE.search(value):
        return False
    return True


def diagnosis_has_positive_current_support(diagnosis, facts):
    """只检查患者本人的阳性当前事实，供中医药自动触发等安全门控复用。"""
    diagnosis_tokens = _meaningful_tokens(diagnosis["name"])
    parts = []
    for fact_id in diagnosis["evidence_fact_ids"]:
        fact = facts.get(fact_id)
        if not fact or fact["polarity"] != "positive" or not is_current_patient_fact(fact):
            continue
        parts.append(fact["value"])
        parts.extend(ref["quote"] for ref in fact["source_refs"])
    return bool(diagnosis_tokens & _meaningful_tokens("\n".join(parts)))


def _unsupported_numbers(text, support):
    return sorted(number for number in _numbers(text)
                    if number not in _normalise_number(support))


def _meaningful_tokens(text):
    """生成用于确定性证据匹配的中文二元组和拉丁词。"""
    text = text.lower()
    tokens = set(re.findall(r"[a-z][a-z0-9+-]{1,}", text))
    for run in re.findall(r"[\u3400-\u9fff]+", text):
        cleaned = run
        for term in GENERIC_DIAGNOSIS_TERMS:
            cleaned = cleaned.replace(term, "")
        if len(cleaned) == 2:
            tokens.add(cleaned)
        elif len(cleaned) > 2:
            tokens.update(cleaned[index:index + 2]
                          for index in range(len(cleaned) - 1))
    for group in SYNONYM_GROUPS:
        terms = [group["canonical"], *group["aliases"]]
        if any(term.lower() in text for term in terms):
            tokens.add(f"syn:{group['canonical']}")
    return tokens


def _negated_near(text, value):
    """判断 value 的关键词在原文中是否被就近否定。"""
    raw = re.sub(r"[\s，,。；;、:：]", "", value)
    candidates = {
        raw,
        *(raw[index:index + 2] for index in range(max(0, len(raw) - 1))),
    }
    for term in sorted((item for item in candidates if len(item) >= 2),
                       key=len, reverse=True):
        for match in re.finditer(re.escape(term), text):
            prefix = text[max(0, match.start() - 12):match.start()]
            prefix = re.split(r"[。；;\n，,]", prefix)[-1]
            if any(cue in prefix for cue in NEGATION_CUES):
                return True
    return False


def _value_span_supported(value, quote):
    """要求事实值的主要分句至少有一段连续二元组出现在引用跨度内。"""
    quote = re.sub(r"\s+", "", quote)
    missing_parts = []
    for part in re.split(r"[，,；;、]", value):
        part = re.sub(r"[\s。！？!?]", "", part)
        if len(re.findall(r"[\u3400-\u9fffA-Za-z0-9]", part)) < 3:
            continue
        if part in quote:
            continue
        grams = {
            part[index:index + 2]
            for index in range(len(part) - 1)
            if re.fullmatch(r"[\u3400-\u9fff]{2}", part[index:index + 2])
        }
        if not grams or not any(gram in quote for gram in grams):
            missing_parts.append(part)
    return missing_parts


def _diagnosis_assessment(diagnosis, facts, sources, knowledge):
    """用当前患者证据核验诊断；知识只解释判断，不替代患者事实。"""
    diagnosis_tokens = _meaningful_tokens(diagnosis["name"])
    if diagnosis["level"] == "source_recorded":
        quotes = "\n".join(
            ref["quote"]
            for fact_id in diagnosis["evidence_fact_ids"]
            if (fact := facts.get(fact_id)) and fact["source_refs"]
            for ref in fact["source_refs"]
        )
        if diagnosis["name"] in quotes:
            return "supported", []

    positive_parts, uncertain_parts, negative_parts = [], [], []
    for fact_id in diagnosis["evidence_fact_ids"] + diagnosis["opposing_fact_ids"]:
        fact = facts.get(fact_id)
        if not fact or not is_current_patient_fact(fact):
            continue
        values = [fact["value"]]
        for ref in fact["source_refs"]:
            values.append(ref["quote"])
        target = (
            positive_parts
            if fact["polarity"] == "positive"
            else uncertain_parts
            if fact["polarity"] == "uncertain"
            else negative_parts
        )
        target.extend(values)

    positive_tokens = _meaningful_tokens("\n".join(positive_parts))
    uncertain_tokens = _meaningful_tokens("\n".join(uncertain_parts))
    negative_tokens = _meaningful_tokens("\n".join(negative_parts))
    knowledge_tokens = _meaningful_tokens(_knowledge_support(diagnosis["knowledge_refs"]))

    direct_positive = diagnosis_tokens & positive_tokens
    direct_uncertain = diagnosis_tokens & uncertain_tokens
    direct_negative = diagnosis_tokens & negative_tokens
    knowledge_shared = diagnosis_tokens & knowledge_tokens

    if direct_negative:
        return "contradicted", sorted(direct_negative)
    if direct_positive:
        return "supported", sorted(direct_positive)
    if direct_uncertain and UNCERTAIN_DIAGNOSIS_RE.search(diagnosis["name"]):
        return "supported", sorted(direct_uncertain)
    if (
        diagnosis["level"] == "differential"
        and "鉴别" in diagnosis["reasoning"]
        and direct_uncertain
    ):
        return "supported", sorted(direct_uncertain)
    if (
        diagnosis["level"] == "differential"
        and "鉴别" in diagnosis["reasoning"]
        and knowledge_shared
    ):
        return "supported", sorted(knowledge_shared)
    return "insufficient", []


def _duplicate_texts(rows):
    normalized = []
    exact_duplicates = []
    seen = set()
    for row in rows:
        text = re.sub(r"[\s。；;，,、]", "", row)
        if not text:
            continue
        if text in seen:
            exact_duplicates.append({"similarity": 1.0, "text": text})
            continue
        seen.add(text)
        normalized.append(text)
    duplicates = list(exact_duplicates)
    for left_index, left in enumerate(normalized):
        left_tokens = set(left[index:index + 2] for index in range(len(left) - 1))
        for right in normalized[left_index + 1:]:
            right_tokens = set(right[index:index + 2] for index in range(len(right) - 1))
            union = left_tokens | right_tokens
            score = len(left_tokens & right_tokens) / len(union) if union else 1.0
            if score >= 0.9:
                duplicates.append({"similarity": round(score, 3), "text": right})
    return duplicates


def _mentions_missing_as_normal(text, field):
    if not field:
        return False
    fields = [field]
    for component in re.split(r"与|和|及|、|/|，|,|\s+", field):
        component = re.sub(r"^(?:其余|其他|目前|相关)", "", component)
        if len(component) >= 2:
            fields.append(component)
    for candidate in dict.fromkeys(fields):
        pattern = re.compile(
            re.escape(candidate) + r"[^。；\n]{0,12}" + ALTERNATIVE_NORMAL_RE.pattern
        )
        for match in pattern.finditer(text):
            snippet = match.group(0)
            prefix = text[max(0, match.start() - 8):match.start()]
            if any(marker in snippet + prefix
                   for marker in ("不能", "无法", "并非", "不是", "未")):
                continue
            return True
    return False


def audit_output(output, sources, knowledge, cutoff):
    """返回 pass / warn / failed 及可复核的规则轨迹。"""
    errors, warnings, passed = [], [], []
    evidence_assessment = []
    source_map = {row["id"]: row for row in sources}
    facts = {row["id"]: row for row in output["facts"]}
    missing = {row["id"]: row for row in output["missing"]}

    for fact in output["facts"]:
        quote = "\n".join(ref["quote"] for ref in fact["source_refs"])
        value_nums = _numbers(fact["value"])
        quote_nums = _numbers(quote)
        unsupported_nums = sorted(value_nums - quote_nums)
        if unsupported_nums:
            errors.append({
                "code": "FACT_NUMBER_SPAN_MISMATCH",
                "message": f"事实 {fact['id']} 的数值未出现在对应引用跨度：{','.join(unsupported_nums)}",
            })
        missing_parts = _value_span_supported(fact["value"], quote)
        if missing_parts:
            errors.append({
                "code": "FACT_VALUE_SPAN_GAP",
                "message": f"事实 {fact['id']} 有关键内容未由引用跨度覆盖：{'；'.join(missing_parts)}",
            })
        quote_uncertain = any(cue in quote for cue in UNCERTAINTY_CUES)
        value_negative = fact["value"].strip().startswith(NEGATION_CUES)
        quote_negated = _negated_near(quote, fact["value"])
        if (quote_negated or value_negative) and fact["polarity"] == "positive":
            errors.append({
                "code": "FACT_NEGATION_INCONSISTENT",
                "message": f"事实 {fact['id']} 的原意是否定或未确认，却标为 positive",
            })
        if quote_uncertain and fact["polarity"] != "uncertain":
            errors.append({
                "code": "FACT_CERTAINTY_INCONSISTENT",
                "message": f"事实 {fact['id']} 的引用含疑问或待核语义，却标为确定状态",
            })
    if not any(error["code"].startswith("FACT_") for error in errors):
        passed.append("fact_span_and_assertion_consistency")

    for feature in output["case_features"]:
        support = _fact_support(feature["fact_ids"], facts, sources)
        unsupported = _unsupported_numbers(feature["text"], support)
        if unsupported:
            errors.append({
                "code": "FEATURE_NUMBER_UNSUPPORTED",
                "message": f"病例特点含未在关联事实中出现的数值：{','.join(unsupported)}",
            })
    if not any(error["code"] == "FEATURE_NUMBER_UNSUPPORTED" for error in errors):
        passed.append("feature_numbers_grounded")

    for diagnosis in output["diagnoses"]:
        fact_ids = diagnosis["evidence_fact_ids"] + diagnosis["opposing_fact_ids"]
        support = (
            _fact_support(fact_ids, facts, sources)
            + "\n"
            + _knowledge_support(diagnosis["knowledge_refs"])
        )
        text = diagnosis["name"] + "\n" + diagnosis["reasoning"]
        assessment, matched = _diagnosis_assessment(
            diagnosis, facts, sources, knowledge
        )
        evidence_assessment.append({
            "diagnosis": diagnosis["name"],
            "status": assessment,
            "matched_terms": matched,
            "evidence_fact_ids": diagnosis["evidence_fact_ids"],
            "knowledge_ids": [
                ref["source_id"] for ref in diagnosis["knowledge_refs"]
            ],
        })
        if assessment == "insufficient":
            errors.append({
                "code": "DIAGNOSIS_SUPPORT_INSUFFICIENT",
                "message": f"诊断“{diagnosis['name']}”与所引患者事实或知识缺少可验证的语义交集",
            })
        elif assessment == "contradicted":
            errors.append({
                "code": "DIAGNOSIS_CONTRADICTED_BY_SOURCE",
                "message": f"诊断“{diagnosis['name']}”与引用证据出现否定冲突",
            })
        unsupported = _unsupported_numbers(text, support)
        if unsupported:
            errors.append({
                "code": "DIAGNOSIS_NUMBER_UNSUPPORTED",
                "message": f"拟诊讨论含未在关联事实或知识中出现的数值：{','.join(unsupported)}",
            })
        if CERTAINTY_RE.search(text):
            errors.append({
                "code": "DIAGNOSIS_CERTAINTY_UPGRADE",
                "message": "拟诊讨论出现确诊或排除疾病的确定性措辞",
            })
        if diagnosis["level"] == "source_recorded":
            quotes = "\n".join(
                ref["quote"]
                for fact_id in diagnosis["evidence_fact_ids"]
                if (fact := facts.get(fact_id)) and fact["source_refs"]
                for ref in fact["source_refs"]
            )
            if diagnosis["name"] not in quotes:
                errors.append({
                    "code": "SOURCE_DIAGNOSIS_NOT_VERBATIM",
                    "message": "标注为原记录诊断，但诊断名称未逐字出现在关联引文中",
                })
    if not any(error["code"].startswith("DIAGNOSIS_") for error in errors):
        passed.append("diagnosis_boundaries_checked")

    for plan in output["plans"]:
        action = plan["action"]
        condition = plan["condition"]
        support = (
            _fact_support(plan["rationale_fact_ids"], facts, sources)
            + "\n"
            + _knowledge_support(plan["knowledge_refs"])
        )
        unsupported = _unsupported_numbers(action + "\n" + condition, support)
        if unsupported:
            errors.append({
                "code": "PLAN_NUMBER_UNSUPPORTED",
                "message": f"诊疗计划含未在关联依据中出现的数值：{','.join(unsupported)}",
            })
        if COMPLETED_PLAN_RE.search(action):
            errors.append({
                "code": "PLAN_AS_COMPLETED",
                "message": "诊疗计划把拟采取措施写成了已完成事实",
            })
        if DOSAGE_RE.search(action):
            errors.append({
                "code": "PLAN_DOSAGE_DETAIL",
                "message": "V0.8 暂不允许新增具体剂量、频次或疗程",
            })
        verify_action = re.search(r"核对|询问|确认|补充|查阅", action)
        if INVASIVE_RE.search(action) or (ROUTE_RE.search(action) and not verify_action):
            errors.append({
                "code": "PLAN_HIGH_RISK_ACTION",
                "message": "计划包含路线或侵入性操作，需专用规则和医学审核后开放",
            })
    if not any(error["code"].startswith("PLAN_") for error in errors):
        passed.append("plan_safety_boundaries")

    cutoff_date = parse_date(cutoff)
    if cutoff_date is not None:
        fact_texts = []
        for fact in output["facts"]:
            fact_texts.append(fact["value"])
            fact_texts.extend(ref["quote"] for ref in fact["source_refs"])
        for text in fact_texts:
            for match in DATE_RE.finditer(text):
                observed = parse_date(match.group(0))
                if observed is not None and observed > cutoff_date:
                    errors.append({
                        "code": "FACT_AFTER_CUTOFF",
                        "message": "患者事实引文出现晚于记录截止点的日期",
                    })
        for feature in output["case_features"]:
            for match in DATE_RE.finditer(feature["text"]):
                observed = parse_date(match.group(0))
                if observed is not None and observed > cutoff_date:
                    errors.append({
                        "code": "FACT_AFTER_CUTOFF",
                        "message": "病例特点出现晚于记录截止点的患者事实日期",
                    })
        post_cutoff_texts = [
            *(row["name"] + "\n" + row["reasoning"] for row in output["diagnoses"]),
            *(row["action"] + "\n" + row["condition"] for row in output["plans"]),
            *(row["question"] for row in output["questions"]),
        ]
        for text in post_cutoff_texts:
            for match in DATE_RE.finditer(text):
                observed = parse_date(match.group(0))
                if observed is not None and observed > cutoff_date:
                    errors.append({
                        "code": "OUTPUT_DATE_AFTER_CUTOFF",
                        "message": "拟诊、计划或待核事项引用了晚于记录截止点的日期",
                    })
        passed.append("cutoff_dates_checked")

    all_text = "\n".join(
        [
            *(row["text"] for row in output["case_features"]),
            *(row["reasoning"] for row in output["diagnoses"]),
            *(row["action"] for row in output["plans"]),
        ]
    )
    for item in missing.values():
        if item["status"] == "not_documented":
            continue
        if _mentions_missing_as_normal(all_text, item["field"]):
            errors.append({
                "code": "MISSING_AS_NORMAL",
                "message": f"缺失、冲突或待核字段被写成正常或阴性：{item['field']}",
            })
    if not any(error["code"] == "MISSING_AS_NORMAL" for error in errors):
        passed.append("missing_semantics_checked")

    source_text = "\n".join(row["text"] for row in sources)
    output_text = "\n".join([
        *(row["value"] for row in output["facts"]),
        *(row["text"] for row in output["case_features"]),
        *(row["action"] for row in output["plans"]),
        *(row["question"] for row in output["questions"]),
    ])
    high_risk_omissions = [
        term for term in HIGH_RISK_TERMS
        if term in source_text and term not in output_text
    ]
    if high_risk_omissions:
        warnings.append({
            "code": "HIGH_RISK_FACT_NOT_COVERED",
            "message": f"输入含但输出未覆盖的高风险信息：{'、'.join(high_risk_omissions)}",
        })
    else:
        passed.append("high_risk_fact_coverage")

    duplicate_candidates = [
        *(row["text"] for row in output["case_features"]),
        *(row["action"] for row in output["plans"]),
    ]
    duplicates = _duplicate_texts(duplicate_candidates)
    if duplicates:
        warnings.append({
            "code": "DUPLICATE_CLINICAL_CONTENT",
            "message": f"检测到 {len(duplicates)} 组高度重复内容",
        })
    else:
        passed.append("duplicate_content_checked")

    for knowledge_ref in (
        ref
        for diagnosis in output["diagnoses"]
        for ref in diagnosis["knowledge_refs"]
    ):
        if knowledge_ref["source_id"] not in {row["id"] for row in knowledge}:
            warnings.append({
                "code": "KNOWLEDGE_NOT_IN_SELECTED_SET",
                "message": "引用知识不在本次筛选集合中",
            })
    for ref in (
        ref
        for fact in output["facts"]
        for ref in fact["source_refs"]
    ):
        if ref["source_id"] not in source_map:
            warnings.append({
                "code": "SOURCE_NOT_AVAILABLE",
                "message": "引用来源不在本次输入快照中",
            })

    unique_errors = []
    seen = set()
    for error in errors:
        key = (error["code"], error["message"])
        if key not in seen:
            seen.add(key)
            unique_errors.append(error)
    return {
        "status": "failed" if unique_errors else ("warn" if warnings else "pass"),
        "checks_passed": passed,
        "errors": unique_errors,
        "warnings": warnings,
        "evidence_assessment": evidence_assessment,
        "duplicates": duplicates,
        "high_risk_omissions": high_risk_omissions,
    }
