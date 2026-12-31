"""临床智录 v1.0：证据约束、现代知识、中医药自动适配与审查工作台。

正式模型接口和输入输出 Schema 仍以赛方最新文件为准。本程序只负责调用
已配置的内网模型、校验返回结构，并将可审核草稿写为批处理结果。
"""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from claim_ledger import build_claim_ledger
from clinical_problem_matrix import build_clinical_problem_matrix
from knowledge_retriever import retrieve_knowledge
from medical_knowledge import retrieve_for_case as retrieve_medical_knowledge
from privacy_guard import audit_privacy
from semantic_guard import audit_output, filter_sources_by_metadata
from strict_generation import SYSTEM_PROMPT, accept_output, build_payload, failure
from tcm_engine import (
    evaluate_case as evaluate_tcm,
    integrate_into_record,
    should_evaluate as should_evaluate_tcm,
    validate_integrated_record,
)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class ModelCallError(RuntimeError):
    """带稳定错误码的模型调用失败；日志不得伪装成成功。"""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def load_local_dotenv(path=None):
    """读取同目录 .env；只补充未设置的环境变量，不覆盖评测环境。"""
    env_path = Path(path) if path is not None else Path(__file__).resolve().parent / ".env"
    if not env_path.is_file():
        return []
    loaded = []
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if not key or not key.replace("_", "").isalnum():
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key not in os.environ:
            os.environ[key] = value
            loaded.append(key)
    return loaded


def normalise_model_text(raw):
    """只移除模型响应最外层的单个 JSON 代码围栏，不修补正文内容。"""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("模型返回正文为空")
    text = raw.lstrip("\ufeff \t\r\n")
    stripped = text.strip()
    if stripped.startswith("```") and stripped.endswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 3 and lines[0].strip().lower() in ("```", "```json"):
            inner = "\n".join(lines[1:-1]).strip()
            if inner.startswith("{") and inner.endswith("}"):
                return inner, True
    return text, False


def read_cases(path):
    """读取病例数组，只在外层建立稳定的病例顺序和唯一编号。"""
    cases = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(cases, list):
        raise ValueError("输入应为病例数组")
    seen = set()
    for index, case in enumerate(cases, 1):
        if not isinstance(case, dict):
            raise ValueError(f"第 {index} 个病例应为对象")
        case_id = case.get("case_id")
        if not isinstance(case_id, str) or not case_id.strip():
            raise ValueError(f"第 {index} 个病例缺少有效 case_id")
        if case_id in seen:
            raise ValueError(f"病例号重复：{case_id}")
        seen.add(case_id)
    return cases


def _normalise_rows(rows, label):
    """兼容来源字段的两种历史命名：id/text 与 source_id/content。"""
    if not isinstance(rows, list):
        raise ValueError(f"{label} 应为数组")
    result = []
    seen = set()
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError(f"{label} 第 {index} 项应为对象")
        ident = row.get("id", row.get("source_id"))
        text = row.get("text", row.get("content"))
        if not isinstance(ident, str) or not ident.strip() or ident in seen:
            raise ValueError(f"{label} 编号缺失、无效或重复")
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"{label} 正文应为非空字符串")
        normalised = {"id": ident, "text": text}
        for key in ("title", "version", "section", "page", "published_at"):
            if key in row:
                normalised[key] = row[key]
        result.append(normalised)
        seen.add(ident)
    return result


def prepare_case(case, knowledge_top_k=8):
    """转换输入、排除明确晚于截止点的来源，并筛选固定版本知识。"""
    cutoff = case.get("record_cutoff")
    if not isinstance(cutoff, str) or not cutoff.strip():
        raise ValueError("缺少有效的 record_cutoff")
    sources = _normalise_rows(case.get("sources"), "sources")
    knowledge = _normalise_rows(case.get("knowledge", []), "knowledge")
    sources, dropped_sources = filter_sources_by_metadata(sources, cutoff)
    if not sources:
        raise ValueError("排除截止点后的来源后，没有可用于生成的资料")
    provided_knowledge, provided_trace = retrieve_knowledge(
        sources,
        knowledge,
        top_k=knowledge_top_k,
        expand_synonyms=True,
        title_weight=0.75,
    )
    remaining = max(1, knowledge_top_k - len(provided_knowledge))
    medical_prompt_rows, medical_review_rows, medical_trace = retrieve_medical_knowledge(
        sources, top_k=remaining
    )
    combined = list(provided_knowledge)
    known_ids = {row["id"] for row in combined}
    for row in medical_prompt_rows:
        if row["id"] not in known_ids:
            combined.append(row)
            known_ids.add(row["id"])
    knowledge = combined[:knowledge_top_k]
    retrieval_trace = {
        **provided_trace,
        "mode": "provided_plus_medical",
        "provided_selected_count": len(provided_knowledge),
        "medical_available_count": len(medical_prompt_rows),
        "combined_selected_count": len(knowledge),
    }
    if {row["id"] for row in sources} & {row["id"] for row in knowledge}:
        raise ValueError("sources 与 knowledge 使用了相同编号")
    return sources, knowledge, {
        "excluded_future_sources": dropped_sources,
        "medical_knowledge": {
            "selected": medical_review_rows,
            "trace": medical_trace,
        },
        "knowledge_retrieval": retrieval_trace,
    }


def render_case_features(output):
    lines = [row["text"].strip() for row in output["case_features"]
             if row["text"].strip()]
    return "\n".join(lines) if lines else "现有资料不足以形成病例特点，待补齐并核实关键信息。"


def render_discussion(output):
    labels = {
        "source_recorded": "原记录诊断",
        "working": "初步考虑",
        "differential": "需鉴别",
    }
    lines = []
    for item in output["diagnoses"]:
        name = item["name"].strip()
        reasoning = item["reasoning"].strip()
        line = f"{labels[item['level']]}：{name}。{reasoning}"
        lines.append(line if line.endswith(("。", "！", "？")) else f"{line}。")
    return "\n".join(lines) if lines else "现有资料不足以形成有依据的拟诊讨论，待补齐并核实关键信息。"


def render_plan(output):
    lines = []
    for item in output["plans"]:
        action = item["action"].strip().rstrip("。")
        condition = item["condition"].strip()
        prefix = "" if action.startswith(("拟", "建议由医生")) else "拟"
        line = f"{prefix}{action}；执行前提：{condition}"
        lines.append(line if line.endswith(("。", "！", "？")) else f"{line}。")
    return "\n".join(lines) if lines else "暂不形成具体诊疗计划，待医生核实所列缺失与冲突后决定。"


def render_evidence(output):
    """只把有逐字引文的患者事实写入兼容输出。"""
    evidence = []
    for fact in output["facts"]:
        refs = fact.get("source_refs", [])
        if not refs:
            continue
        evidence.append({
            "statement": refs[0]["quote"],
            "source_ids": list(dict.fromkeys(ref["source_id"] for ref in refs)),
            "kind": "fact",
        })
        if len(evidence) == 5:
            break
    return evidence


def render_medical_record(output):
    """生成兼容 v0.2 的三段正文外壳，完整审核信息另存 review_bundles。"""
    return {
        "case_features": render_case_features(output),
        "diagnostic_discussion": render_discussion(output),
        "plan": render_plan(output),
        "evidence": render_evidence(output),
        "review_items": [item["question"] for item in output["questions"]],
    }


def failed_case(case_id, code, message):
    return {
        "case_id": case_id,
        "status": "failed",
        "medical_record": None,
        "error": {"code": code, "message": message},
    }


def process_case(
    case, generate, knowledge_top_k=8, tcm_mode="off", enable_tcm=None
):
    """处理一例；异常只影响当前病例，后续病例继续。"""
    case_id = case["case_id"]
    started = time.monotonic()
    try:
        sources, knowledge, preprocessing = prepare_case(case, knowledge_top_k)
    except ValueError as error:
        audit = failure("INVALID_CASE", str(error))
        result = failed_case(case_id, "INVALID_CASE", str(error))
        return result, {
            "case_id": case_id,
            "audit": audit,
            "duration_ms": round((time.monotonic() - started) * 1000),
        }
    privacy = audit_privacy(sources)
    if privacy["status"] == "blocked":
        labels = "、".join(privacy["labels"])
        message = f"患者来源含高置信度直接标识符，已阻止模型调用：{labels}"
        audit = failure("PRIVACY_PREFLIGHT_BLOCKED", message)
        result = failed_case(case_id, "PRIVACY_PREFLIGHT_BLOCKED", message)
        return result, {
            "case_id": case_id,
            "audit": audit,
            "guard": {"status": "not_run", "errors": [], "warnings": []},
            "preprocessing": preprocessing,
            "privacy": privacy,
            "duration_ms": round((time.monotonic() - started) * 1000),
        }
    try:
        raw = generate(build_payload(sources, knowledge))
    except ModelCallError as error:
        audit = failure(error.code, error.message)
        result = failed_case(case_id, error.code, error.message)
        return result, {
            "case_id": case_id,
            "audit": audit,
            "guard": {"status": "not_run", "errors": [], "warnings": []},
            "preprocessing": preprocessing,
            "privacy": privacy,
            "model_calls_attempted": 1,
            "duration_ms": round((time.monotonic() - started) * 1000),
            "transport_error": error.code,
        }
    except (TimeoutError, URLError, OSError, ValueError) as error:
        audit = failure("MODEL_REQUEST_FAILED", "模型请求失败、超时或响应结构无效")
        result = failed_case(
            case_id, "MODEL_REQUEST_FAILED", "模型请求失败、超时或响应结构无效"
        )
        return result, {
            "case_id": case_id,
            "audit": audit,
            "guard": {"status": "not_run", "errors": [], "warnings": []},
            "preprocessing": preprocessing,
            "privacy": privacy,
            "model_calls_attempted": 1,
            "duration_ms": round((time.monotonic() - started) * 1000),
            "transport_error": type(error).__name__,
        }
    try:
        normalised_raw, fence_removed = normalise_model_text(raw)
    except ValueError as error:
        audit = failure("INVALID_OUTPUT", str(error))
        result = failed_case(case_id, "INVALID_OUTPUT", str(error))
        return result, {
            "case_id": case_id,
            "audit": audit,
            "guard": {"status": "not_run", "errors": [], "warnings": []},
            "preprocessing": preprocessing,
            "privacy": privacy,
            "duration_ms": round((time.monotonic() - started) * 1000),
        }
    candidate = accept_output(normalised_raw, sources, knowledge)
    ledger = (
        build_claim_ledger(candidate, sources, knowledge)
        if candidate["status"] != "failed"
        else None
    )
    if candidate["status"] == "failed":
        guard = {"status": "not_run", "errors": [], "warnings": []}
        problem_matrix = None
    else:
        guard = audit_output(candidate, sources, knowledge, case["record_cutoff"])
        problem_matrix = build_clinical_problem_matrix(
            candidate, guard.get("evidence_assessment", [])
        )
        if problem_matrix["coverage"]["unlinked_plans"] and guard["status"] != "failed":
            guard["warnings"].append({
                "code": "PLAN_NOT_LINKED_TO_CLINICAL_PROBLEM",
                "message": "存在未与任何诊断事实或缺失前提关联的计划项",
            })
        if ledger and not ledger["coverage"]["all_claims_cited"]:
            guard["status"] = "failed"
            guard["errors"].append({
                "code": "CLAIM_CITATION_MISSING",
                "message": "存在没有事实或知识来源的生成声明",
            })
        if guard["status"] != "failed":
            evidence_count = len(render_evidence(candidate))
            if not 3 <= evidence_count <= 5:
                guard["status"] = "failed"
                guard["errors"].append({
                    "code": "EVIDENCE_COUNT_OUT_OF_RANGE",
                    "message": (
                        f"正式证据条数为 {evidence_count}，要求为 3 到 5 条患者事实"
                    ),
                })
    duration_ms = round((time.monotonic() - started) * 1000)
    tcm_bundle = None
    if candidate["status"] == "failed":
        audit = candidate
        error = candidate["errors"][0]
        result = failed_case(case_id, error["code"], error["message"])
    elif guard["status"] == "failed":
        messages = "；".join(error["message"] for error in guard["errors"])
        audit = failure("SEMANTIC_GUARD_BLOCKED", messages)
        result = failed_case(case_id, "SEMANTIC_GUARD_BLOCKED", messages)
    else:
        audit = candidate
        medical_record = render_medical_record(audit)
        if enable_tcm is not None:
            tcm_mode = "on" if enable_tcm else "off"
        if tcm_mode not in ("off", "on", "auto"):
            raise ValueError(f"未知中医药模式：{tcm_mode}")
        run_tcm = tcm_mode == "on" or (
            tcm_mode == "auto" and should_evaluate_tcm(audit, sources)
        )
        if run_tcm:
            try:
                tcm_bundle = evaluate_tcm(audit, sources)
                core_record = medical_record
                integrated_record = integrate_into_record(core_record, tcm_bundle)
                integration_guard = validate_integrated_record(
                    core_record, integrated_record, tcm_bundle
                )
                tcm_bundle["integration_guard"] = integration_guard
                if integration_guard["status"] == "pass":
                    medical_record = integrated_record
                else:
                    tcm_bundle["overall_status"] = "failed"
                    tcm_bundle["reason"] = (
                        "中医药追加内容未通过最终安全检查，已保留核心病程结果。"
                    )
            except (OSError, ValueError, KeyError, TypeError) as error:
                tcm_bundle = {
                    "overall_status": "failed",
                    "reason": "中医药模块运行失败，已保留原核心病程结果。",
                    "error_type": type(error).__name__,
                    "candidates": [],
                    "doctor_questions": [],
                }
        elif tcm_mode == "auto":
            tcm_bundle = {
                "overall_status": "not_triggered",
                "reason": "当前病例未匹配已登记的专病中医药适用方向，未启动中医药评估。",
                "candidates": [],
                "doctor_questions": [],
            }
        result = {
            "case_id": case_id,
            "status": "success",
            "medical_record": medical_record,
            "error": None,
            "review_status": audit["status"],
        }
    return result, {
        "case_id": case_id,
        "audit": audit,
        "guard": guard,
        "medical_record": result["medical_record"],
        "claim_ledger": ledger,
        "clinical_problem_matrix": problem_matrix,
        "preprocessing": preprocessing,
        "privacy": privacy,
        "tcm": tcm_bundle,
        "source_snapshot": sources,
        "model_calls": 1,
        "response_normalization": {
            "outer_json_fence_removed": fence_removed,
        },
        "duration_ms": duration_ms,
    }


def process_cases(cases, generate, knowledge_top_k=8, tcm_mode="off"):
    results, bundles = [], []
    for case in cases:
        result, bundle = process_case(
            case, generate, knowledge_top_k, tcm_mode=tcm_mode
        )
        bundle.setdefault("medical_record", result["medical_record"])
        bundle.setdefault("execution_mode", "test_or_unknown")
        results.append(result)
        bundles.append(bundle)
    return results, bundles


def _write_json_atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as output:
            temporary = Path(output.name)
            json.dump(data, output, ensure_ascii=False, indent=2)
            output.write("\n")
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def model_client():
    endpoint = os.environ.get("ENDPOINT", "").strip()
    model = os.environ.get("MODEL_NAME", "").strip()
    try:
        timeout = float(os.environ.get("MODEL_TIMEOUT_SECONDS", "60"))
    except ValueError as error:
        raise ValueError("MODEL_TIMEOUT_SECONDS 应为数字") from error
    if not 1 <= timeout <= 300:
        raise ValueError("MODEL_TIMEOUT_SECONDS 应在 1 到 300 秒之间")
    url = urlsplit(endpoint)
    if (
        url.scheme not in ("http", "https")
        or not url.hostname
        or url.username
        or url.password
        or not model
    ):
        raise ValueError("请按赛方说明配置 ENDPOINT 和 MODEL_NAME")
    opener = build_opener(ProxyHandler({}), NoRedirect())

    def generate(payload):
        headers = {"Content-Type": "application/json"}
        body = {
            "model": model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": payload},
            ],
            "stream": False,
        }
        request = Request(
            endpoint,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with opener.open(request, timeout=timeout) as response:
                reply = json.load(response)
        except HTTPError as error:
            if error.code == 429:
                raise ModelCallError(
                    "MODEL_BUDGET_EXHAUSTED",
                    "模型接口返回调用额度不足或限流，未生成该病例",
                ) from error
            if error.code in (400, 404, 405, 415, 422):
                raise ModelCallError(
                    "MODEL_REQUEST_UNSUPPORTED",
                    f"模型接口拒绝当前请求协议（HTTP {error.code}）",
                ) from error
            raise ModelCallError(
                "MODEL_SERVICE_ERROR",
                f"模型接口返回 HTTP {error.code}，未生成该病例",
            ) from error
        except (TimeoutError, socket.timeout) as error:
            raise ModelCallError(
                "MODEL_TIMEOUT",
                "模型接口调用超时，未生成该病例",
            ) from error
        except URLError as error:
            raise ModelCallError(
                "MODEL_SERVICE_UNAVAILABLE",
                "模型接口不可达，未生成该病例",
            ) from error
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise ModelCallError(
                "MODEL_RESPONSE_INVALID_JSON",
                "模型接口外层响应不是合法 JSON",
            ) from error
        try:
            choice = reply["choices"][0]
        except (KeyError, IndexError, TypeError) as error:
            raise ModelCallError(
                "MODEL_RESPONSE_SCHEMA_ERROR",
                "模型响应结构与当前适配器不匹配",
            ) from error
        if choice.get("finish_reason") in ("length", "content_filter"):
            raise ModelCallError(
                "MODEL_RESPONSE_INCOMPLETE",
                "模型响应因长度或内容过滤未完整结束",
            )
        content = choice.get("message", {}).get("content")
        if not isinstance(content, str) or not content.strip():
            raise ModelCallError(
                "MODEL_EMPTY_RESPONSE",
                "模型返回正文为空",
            )
        return content

    return generate, {
        "model": model,
        "endpoint_host": url.hostname,
        "request_fields": ["model", "messages", "stream"],
        "stream": False,
        "authorization_header_sent": False,
    }


def knowledge_limit():
    raw = os.environ.get("KNOWLEDGE_TOP_K", "8").strip()
    try:
        value = int(raw)
    except ValueError as error:
        raise ValueError("KNOWLEDGE_TOP_K 应为整数") from error
    if not 1 <= value <= 50:
        raise ValueError("KNOWLEDGE_TOP_K 应在 1 到 50 之间")
    return value


def build_run_log(cases, results, bundles, mode, metadata, started_at):
    summary = {
        "cases": len(results),
        "success": sum(item["status"] == "success" for item in results),
        "failed": sum(item["status"] == "failed" for item in results),
        "draft_for_review": sum(
            item.get("audit", {}).get("status") == "draft_for_review" for item in bundles
        ),
        "partial": sum(
            item.get("audit", {}).get("status") == "partial" for item in bundles
        ),
        "guard_failed": sum(
            item.get("guard", {}).get("status") == "failed" for item in bundles
        ),
        "guard_warn": sum(
            item.get("guard", {}).get("status") == "warn" for item in bundles
        ),
        "future_sources_excluded": sum(
            len(item.get("preprocessing", {}).get("excluded_future_sources", []))
            for item in bundles
        ),
        "outer_json_fences_removed": sum(
            bool(item.get("response_normalization", {}).get("outer_json_fence_removed"))
            for item in bundles
        ),
        "privacy_blocked": sum(
            item.get("privacy", {}).get("status") == "blocked" for item in bundles
        ),
        "model_calls_attempted": sum(
            item.get("model_calls_attempted", item.get("model_calls", 0))
            for item in bundles
        ),
        "claims_total": sum(
            (item.get("claim_ledger") or {}).get("coverage", {}).get("claim_count", 0)
            for item in bundles
        ),
        "claims_uncited": sum(
            len((item.get("claim_ledger") or {}).get("coverage", {}).get("uncited_claims", []))
            for item in bundles
        ),
        "tcm_available": sum(
            (item.get("tcm") or {}).get("overall_status") == "available"
            for item in bundles
        ),
        "tcm_insufficient": sum(
            (item.get("tcm") or {}).get("overall_status") == "insufficient"
            for item in bundles
        ),
        "tcm_not_indicated": sum(
            (item.get("tcm") or {}).get("overall_status") == "not_indicated"
            for item in bundles
        ),
        "tcm_failed": sum(
            (item.get("tcm") or {}).get("overall_status") == "failed"
            for item in bundles
        ),
        "tcm_not_triggered": sum(
            (item.get("tcm") or {}).get("overall_status") == "not_triggered"
            for item in bundles
        ),
    }
    case_rows = []
    for result, bundle in zip(results, bundles):
        claims = bundle.get("claim_ledger") or {}
        case_rows.append({
            "case_id": result["case_id"],
            "status": result["status"],
            "review_status": bundle.get("audit", {}).get("status"),
            "guard_status": bundle.get("guard", {}).get("status"),
            "guard_error_codes": [
                row["code"] for row in bundle.get("guard", {}).get("errors", [])
            ],
            "knowledge_mode": bundle.get("preprocessing", {})
            .get("knowledge_retrieval", {})
            .get("mode"),
            "knowledge_selected": bundle.get("preprocessing", {})
            .get("knowledge_retrieval", {})
            .get("selected_count"),
            "medical_knowledge_selected": len(
                bundle.get("preprocessing", {})
                .get("medical_knowledge", {})
                .get("selected", [])
            ),
            "excluded_future_sources": bundle.get("preprocessing", {})
            .get("excluded_future_sources", []),
            "outer_json_fence_removed": bundle.get("response_normalization", {})
            .get("outer_json_fence_removed", False),
            "privacy_status": bundle.get("privacy", {}).get("status"),
            "identifier_labels": list(bundle.get("privacy", {}).get("labels", {})),
            "claims_total": claims.get("coverage", {}).get("claim_count", 0),
            "claims_uncited": claims.get("coverage", {}).get("uncited_claims", []),
            "clinical_problems": (bundle.get("clinical_problem_matrix") or {})
            .get("coverage", {})
            .get("problems", 0),
            "unlinked_plans": (bundle.get("clinical_problem_matrix") or {})
            .get("coverage", {})
            .get("unlinked_plans", 0),
            "tcm_status": (bundle.get("tcm") or {}).get("overall_status"),
            "tcm_candidates": len((bundle.get("tcm") or {}).get("candidates", [])),
            "tcm_plan_additions": len(
                (bundle.get("tcm") or {})
                .get("integrated_into_record", {})
                .get("plan_additions", [])
            ),
            "duration_ms": bundle.get("duration_ms"),
            "model_calls_attempted": bundle.get(
                "model_calls_attempted", bundle.get("model_calls", 0)
            ),
            "error_code": (result.get("error") or {}).get("code"),
        })
    return {
        "schema_version": "clinical-zhilu-v1.0",
        "mode": mode,
        "started_at": started_at,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "input_cases": [case["case_id"] for case in cases],
        "metadata": metadata,
        "summary": summary,
        "cases": case_rows,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    project_root = Path(__file__).resolve().parent
    parser.add_argument("--input", type=Path, default=project_root / "input.json")
    parser.add_argument("--output", type=Path, default=project_root / "output.json")
    parser.add_argument("--review-bundles", type=Path)
    parser.add_argument("--run-log", type=Path)
    parser.add_argument("--tcm-mode", choices=("off", "on", "auto"))
    args = parser.parse_args(argv)
    started_at = datetime.now(timezone.utc).isoformat()
    try:
        load_local_dotenv()
        if args.input.resolve() == args.output.resolve():
            raise ValueError("输入和输出必须是不同文件")
        cases = read_cases(args.input)
        if cases:
            generate, metadata = model_client()
            top_k = knowledge_limit()
            tcm_mode = args.tcm_mode or os.environ.get("TCM_MODE", "auto").strip().lower()
            if os.environ.get("TCM_ENGINE_ENABLED", "").strip().lower() in (
                "0", "false", "no"
            ):
                tcm_mode = "off"
            if tcm_mode not in ("off", "on", "auto"):
                raise ValueError("TCM_MODE 应为 off、on 或 auto")
            metadata["tcm_mode"] = tcm_mode
            results, bundles = process_cases(
                cases, generate, top_k, tcm_mode=tcm_mode
            )
            for bundle in bundles:
                bundle["execution_mode"] = "configured_endpoint"
            mode = "model"
        else:
            results, bundles = [], []
            metadata = {"model": None, "endpoint_host": None, "tcm_mode": "auto"}
            mode = "empty"
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 2
    review_path = args.review_bundles or args.output.with_name(
        f"{args.output.stem}.review_bundles.json"
    )
    log_path = args.run_log or args.output.with_name("run_log.json")
    try:
        _write_json_atomic(args.output, results)
        _write_json_atomic(review_path, bundles)
        _write_json_atomic(
            log_path,
            build_run_log(cases, results, bundles, mode, metadata, started_at),
        )
    except OSError as error:
        print(str(error), file=sys.stderr)
        return 1
    succeeded = sum(item["status"] == "success" for item in results)
    print(
        f"完成 {len(results)} 例：成功 {succeeded}，失败 {len(results) - succeeded}",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
