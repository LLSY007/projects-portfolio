"""临床智录严格生成约束 V0.1，Python 3.11，仅使用标准库。

接入：把 SYSTEM_PROMPT 放 system 消息，把 build_payload(...) 放 user 消息；
模型返回值交给 accept_output。仅 draft_for_review 可以进入人工审核队列。
python strict_generation.py 运行离线合同测试，不调用模型或外部服务。
"""
import copy
import json
import unittest

from prompt_bundle import load_prompt_bundle


PROMPT_BUNDLE = load_prompt_bundle()
SYSTEM_PROMPT = PROMPT_BUNDLE.text

OUTPUT_TEMPLATE = {
    "status": "partial",
    "facts": [],  # {id,field,value,polarity,kind,source_refs:[{source_id,quote}]}
    "missing": [],  # {id,field,status,fact_ids}
    "conflicts": [],  # {id,field,fact_ids,impact}
    "case_features": [],  # {text,fact_ids}
    "diagnoses": [],  # {name,level,evidence_fact_ids,opposing_fact_ids,
    # limitations_missing_ids,reasoning,knowledge_refs:[{source_id,quote}]}
    "plans": [],  # {action,condition,category,execution,rationale_fact_ids,
    # knowledge_refs,blocked_by_missing_ids}
    "questions": [],  # {field,question,why,priority,missing_ids}
    "errors": [],  # {code,message}
}


def build_payload(sources, knowledge):
    """ID、片段边界、文献元数据由程序给定。不要把病例拼进 system 消息。"""
    return json.dumps({"sources": sources, "knowledge": knowledge,
                       "OUTPUT_TEMPLATE": OUTPUT_TEMPLATE}, ensure_ascii=False)


def _check_output(data, sources, knowledge):
    """检查结构与引用完整性；不声称自动证明医学正确或语义蕴含。"""
    def require(ok, code):
        if not ok:
            raise ValueError(code)

    def obj(item, keys):
        require(isinstance(item, dict) and set(item) == set(keys.split()), "BAD_FIELDS")

    def nonempty(value):
        return isinstance(value, str) and bool(value.strip())

    def index(rows, prefix):
        result = {}
        for row in rows:
            require(isinstance(row, dict), "BAD_ROW")
            ident = row.get("id")
            require(isinstance(ident, str) and ident.startswith(prefix)
                    and ident[len(prefix):].isdigit() and ident not in result, "BAD_ID")
            result[ident] = row
        return result

    def refs(items, registry, required=False):
        require(isinstance(items, list) and (bool(items) or not required), "MISSING_CITATION")
        for ref in items:
            obj(ref, "source_id quote")
            ident, quote = ref["source_id"], ref["quote"]
            require(isinstance(ident, str) and ident in registry, "UNKNOWN_SOURCE")
            require(nonempty(quote) and quote in registry[ident]["text"], "QUOTE_MISMATCH")

    def ids(items, registry, required=False):
        require(isinstance(items, list) and (bool(items) or not required), "MISSING_LINK")
        require(all(isinstance(x, str) and x in registry for x in items), "DANGLING_LINK")
        require(len(items) == len(set(items)), "DUPLICATE_LINK")

    source_map, knowledge_map = {}, {}
    for rows, target in ((sources, source_map), (knowledge, knowledge_map)):
        require(isinstance(rows, list), "BAD_INPUT")
        for row in rows:
            require(isinstance(row, dict) and nonempty(row.get("id"))
                    and nonempty(row.get("text")), "BAD_INPUT")
            require(row["id"] not in target, "DUPLICATE_SOURCE")
            target[row["id"]] = row
    require(not (set(source_map) & set(knowledge_map)), "SOURCE_NAMESPACE_COLLISION")
    obj(data, " ".join(OUTPUT_TEMPLATE))
    require(data["status"] in ("draft_for_review", "partial", "failed"), "BAD_STATUS")
    for key in OUTPUT_TEMPLATE:
        if key != "status":
            require(isinstance(data[key], list), "BAD_ARRAY")
    facts, missing, conflicts = (index(data[key], prefix) for key, prefix in
                                (("facts", "F"), ("missing", "M"), ("conflicts", "C")))
    for fact in facts.values():
        obj(fact, "id field value polarity kind source_refs")
        require(nonempty(fact["field"]) and nonempty(fact["value"]), "BAD_FACT")
        require(fact["polarity"] in ("positive", "negative", "uncertain"), "BAD_POLARITY")
        require(fact["kind"] in ("recorded", "reported"), "BAD_KIND")
        refs(fact["source_refs"], source_map, True)
    for item in missing.values():
        obj(item, "id field status fact_ids")
        require(nonempty(item["field"]), "BAD_MISSING")
        require(item["status"] in ("not_documented", "not_asked", "not_done", "pending", "conflict"),
                "BAD_MISSING_STATUS")
        ids(item["fact_ids"], facts, item["status"] != "not_documented")
    for item in conflicts.values():
        obj(item, "id field fact_ids impact")
        ids(item["fact_ids"], facts, True)
        require(len(item["fact_ids"]) >= 2 and nonempty(item["field"])
                and nonempty(item["impact"]), "BAD_CONFLICT")
        require(any(m["status"] == "conflict" and m["field"] == item["field"]
                    and set(item["fact_ids"]) <= set(m["fact_ids"])
                    for m in missing.values()), "UNLINKED_CONFLICT")
    for item in data["case_features"]:
        obj(item, "text fact_ids")
        require(nonempty(item["text"]), "EMPTY_FEATURE")
        ids(item["fact_ids"], facts, True)
    for item in data["diagnoses"]:
        obj(item, "name level evidence_fact_ids opposing_fact_ids limitations_missing_ids reasoning knowledge_refs")
        require(nonempty(item["name"]) and nonempty(item["reasoning"]), "BAD_DIAGNOSIS")
        require(item["level"] in ("source_recorded", "working", "differential"), "DIAGNOSIS_UPGRADE")
        ids(item["evidence_fact_ids"], facts, True)
        ids(item["opposing_fact_ids"], facts)
        ids(item["limitations_missing_ids"], missing)
        refs(item["knowledge_refs"], knowledge_map, item["level"] != "source_recorded")
    for item in data["plans"]:
        obj(item, "action condition category execution rationale_fact_ids knowledge_refs blocked_by_missing_ids")
        require(nonempty(item["action"]) and nonempty(item["condition"]), "UNCONDITIONAL_PLAN")
        require(item["category"] in ("verify", "test", "treatment", "monitor"), "BAD_PLAN")
        require(item["execution"] == "proposed", "PLAN_AS_COMPLETED")
        ids(item["rationale_fact_ids"], facts, True)
        ids(item["blocked_by_missing_ids"], missing)
        refs(item["knowledge_refs"], knowledge_map, item["category"] != "verify")
    covered = set()
    for item in data["questions"]:
        obj(item, "field question why priority missing_ids")
        require(all(nonempty(item[k]) for k in ("field", "question", "why")), "BAD_QUESTION")
        require(item["priority"] in ("high", "normal"), "BAD_PRIORITY")
        ids(item["missing_ids"], missing, True)
        covered.update(item["missing_ids"])
    require(covered == set(missing), "MISSING_QUESTION")
    for item in data["errors"]:
        obj(item, "code message")
        require(nonempty(item["code"]) and nonempty(item["message"]), "BAD_ERROR")
    if data["status"] == "draft_for_review":
        require(bool(facts) and bool(data["case_features"]) and bool(data["diagnoses"])
                and bool(data["plans"]) and not missing and not conflicts
                and not data["errors"], "PREMATURE_READY")
    else:
        require(bool(data["errors"]), "MISSING_ERROR")
    if data["status"] == "failed":
        require(not any(data[k] for k in ("case_features", "diagnoses", "plans")), "FAILED_HAS_DRAFT")
    else:
        require(bool(facts) and bool(data["case_features"]), "NO_CLINICAL_FACTS")


def failure(code, message):
    result = copy.deepcopy(OUTPUT_TEMPLATE)
    result["status"] = "failed"
    result["errors"] = [{"code": code, "message": message}]
    return result


def accept_output(raw, sources, knowledge):
    """校验失败时拒绝草稿，返回结构化错误，禁止直接回退到原始模型文本。"""
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("DUPLICATE_JSON_KEY")
            result[key] = value
        return result
    try:
        data = json.loads(raw, object_pairs_hook=unique_object,
                          parse_constant=lambda _: (_ for _ in ()).throw(ValueError("NONFINITE_NUMBER")))
        _check_output(data, sources, knowledge)
        return data
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
        code = str(exc) if isinstance(exc, ValueError) and str(exc).isupper() else "INVALID_OUTPUT"
        return failure(code, "输出未通过合同校验；已阻断草稿，请检查日志或转人工核实。")


# 完全虚构的合同测试资料；K1 仅测试引用机制，不是真实医学指南，禁止收入正式知识库。
TEST_SOURCES = [
    {"id": "S1", "text": "男，20岁。发热3天、咳嗽2天。初步考虑呼吸系统感染，待进一步证实。患者自述无药物过敏。体温38.2℃。既往史未询问。"},
    {"id": "S2", "text": "交班便签：青霉素过敏？待核对。胸部影像未做。"},
]
TEST_KNOWLEDGE = [{"id": "K1", "title": "虚构测试片段，非医学指南", "version": "test-only",
                   "text": "发热伴咳嗽可提示呼吸系统感染，但不足以确定病原或肺炎；需结合查体及相关检查。"}]


def minimal_example():
    result = copy.deepcopy(OUTPUT_TEMPLATE)
    rows = [
        ("F1", "人口学", "男，20岁", "positive", "recorded", "S1", "男，20岁。"),
        ("F2", "症状", "发热3天、咳嗽2天", "positive", "recorded", "S1", "发热3天、咳嗽2天。"),
        ("F3", "药物过敏史", "患者自述无药物过敏", "negative", "reported", "S1", "患者自述无药物过敏。"),
        ("F4", "体温", "38.2℃", "positive", "recorded", "S1", "体温38.2℃。"),
        ("F5", "既往史", "未询问", "uncertain", "recorded", "S1", "既往史未询问。"),
        ("F6", "药物过敏史", "青霉素过敏？待核对", "uncertain", "recorded", "S2", "青霉素过敏？待核对。"),
        ("F7", "胸部影像", "未做", "uncertain", "recorded", "S2", "胸部影像未做。"),
        ("F0", "初步诊断", "初步考虑呼吸系统感染，待进一步证实", "uncertain", "recorded",
         "S1", "初步考虑呼吸系统感染，待进一步证实。"),
    ]
    result["facts"] = [dict(id=i, field=f, value=v, polarity=p, kind=k,
                            source_refs=[{"source_id": s, "quote": q}]) for i,f,v,p,k,s,q in rows]
    result["missing"] = [
        dict(id="M1", field="药物过敏史", status="conflict", fact_ids=["F3", "F6"]),
        dict(id="M2", field="既往史", status="not_asked", fact_ids=["F5"]),
        dict(id="M3", field="胸部影像", status="not_done", fact_ids=["F7"]),
        dict(id="M4", field="其余生命体征与呼吸系统查体", status="not_documented", fact_ids=[]),
    ]
    result["conflicts"] = [dict(id="C1", field="药物过敏史", fact_ids=["F3", "F6"],
                               impact="药物过敏信息不一致，具体治疗建议需先核实。")]
    result["case_features"] = [dict(text="男性，20岁，发热3天、咳嗽2天，记录体温38.2℃。",
                                    fact_ids=["F1", "F2", "F4"]),
                               dict(text="药物过敏史资料不一致，待核实；既往史未询问，胸部影像未做。",
                                    fact_ids=["F3", "F5", "F6", "F7"])]
    result["diagnoses"] = [dict(name="考虑呼吸系统感染，待进一步证实", level="working",
        evidence_fact_ids=["F2", "F4", "F0"], opposing_fact_ids=[], limitations_missing_ids=["M2", "M3", "M4"],
        reasoning="初步记录提出该方向，发热和咳嗽提供部分支持，但尚不足以判断是否肺炎及具体病原。",
        knowledge_refs=[dict(source_id="K1", quote=TEST_KNOWLEDGE[0]["text"])])]
    result["plans"] = [dict(action="核对药物过敏史，补问既往史并补齐已有生命体征、查体资料。",
        condition="由医生核实患者陈述和原始记录后补录。", category="verify", execution="proposed",
        rationale_fact_ids=["F2", "F3", "F5", "F6"], knowledge_refs=[],
        blocked_by_missing_ids=["M1", "M2", "M4"])]
    result["questions"] = [
        dict(field=m["field"], question=q, why=w, priority=p, missing_ids=[m["id"]])
        for m,q,w,p in zip(result["missing"],
            ["是否有青霉素或其他药物过敏？请核实具体反应和记录来源。", "既往有哪些疾病及相关诊疗史？",
             "是否有后续胸部影像报告？若确未做，请医生结合查体判断检查必要性。",
             "其余生命体征及呼吸系统查体是否已有记录？请提供。"],
            ["影响用药安全。", "影响诊断判断与治疗前提。", "影响肺炎等疾病的进一步评估。", "影响病情评估，不能认定病情稳定。"],
            ["high", "normal", "normal", "high"])]
    result["questions"].sort(key=lambda x: x["priority"] != "high")
    result["errors"] = [dict(code="INCOMPLETE_OR_CONFLICTING_INPUT", message="存在资料缺失和过敏史冲突，仅生成部分审核草稿。")]
    return result


class ContractTests(unittest.TestCase):
    def accept(self, result, knowledge=None):
        return accept_output(json.dumps(result, ensure_ascii=False), TEST_SOURCES,
                             TEST_KNOWLEDGE if knowledge is None else knowledge)

    def test_valid_partial(self):
        self.assertEqual(self.accept(minimal_example())["status"], "partial")

    def test_bad_quote(self):
        d = minimal_example(); d["facts"][0]["source_refs"][0]["quote"] = "女性，65岁。"
        self.assertEqual(self.accept(d)["errors"][0]["code"], "QUOTE_MISMATCH")

    def test_invented_source(self):
        d = minimal_example(); d["diagnoses"][0]["knowledge_refs"][0]["source_id"] = "K999"
        self.assertEqual(self.accept(d)["status"], "failed")

    def test_upgrade(self):
        d = minimal_example(); d["diagnoses"][0]["level"] = "confirmed"
        self.assertEqual(self.accept(d)["errors"][0]["code"], "DIAGNOSIS_UPGRADE")

    def test_no_knowledge(self):
        self.assertEqual(self.accept(minimal_example(), [])["status"], "failed")
        d = minimal_example(); d["diagnoses"] = []
        self.assertEqual(self.accept(d, [])["status"], "partial")

    def test_missing_question(self):
        d = minimal_example(); d["questions"] = []
        self.assertEqual(self.accept(d)["errors"][0]["code"], "MISSING_QUESTION")

    def test_no_condition(self):
        d = minimal_example(); d["plans"][0]["condition"] = ""
        self.assertEqual(self.accept(d)["status"], "failed")

    def test_false_ready(self):
        d = minimal_example(); d["status"] = "draft_for_review"
        self.assertEqual(self.accept(d)["errors"][0]["code"], "PREMATURE_READY")

    def test_json_failure(self):
        for raw in ("not json", '{"status":"failed","status":"partial"}', 'NaN'):
            self.assertEqual(accept_output(raw, TEST_SOURCES, TEST_KNOWLEDGE)["status"], "failed")

    def test_dangling_fact(self):
        d = minimal_example(); d["case_features"][0]["fact_ids"] = ["F999"]
        self.assertEqual(self.accept(d)["status"], "failed")

    def test_empty_input(self):
        d = failure("NO_CLINICAL_FACTS", "无可用临床资料。")
        self.assertEqual(accept_output(json.dumps(d), [], [])["status"], "failed")


if __name__ == "__main__":
    unittest.main()
