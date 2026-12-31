"""高置信度直接标识符预检。

设计边界参考 OpenMed 的“先去标识、结构化日志、失败关闭”原则
[CIT-001][CIT-003]。本文件是独立实现，只处理少数可确定识别的格式；
不能证明匿名化已完成。返回值只包含标签、数量和区间长度，不返回原始敏感值。
"""

from collections import Counter
import re


LABELED_NAME = re.compile(
    r"(?:患者姓名|姓名|联系人)\s*[:：]\s*([\u3400-\u9fff·]{2,8})"
)
CHINESE_ID = re.compile(
    r"(?<![0-9A-Za-z])\d{17}[0-9Xx](?![0-9A-Za-z])"
)
MOBILE = re.compile(r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d{9}(?!\d)")
EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
LABELED_RECORD_ID = re.compile(
    r"(?:住院号|病案号|门诊号|就诊号|病历号|床位号)"
    r"\s*[:：]?\s*([A-Za-z0-9-]{4,24})"
)
LABELED_DOB = re.compile(
    r"(?:出生日期|出生年月|生日|DOB)\s*[:：]\s*"
    r"(\d{4}[-/.年]\d{1,2}[-/.月]\d{1,2}(?:日)?)"
)
LABELED_ADDRESS = re.compile(
    r"(?:住址|地址|现住址)\s*[:：]\s*([^\n，,；;]{4,50})"
)
PLACEHOLDERS = {"未提供", "不详", "未知", "未记录", "无", "暂无"}


def _append(findings, match, label, value_group=1):
    value = match.group(value_group).strip()
    if value in PLACEHOLDERS:
        return
    start, end = match.span(value_group)
    findings.append({"label": label, "start": start, "end": end})


def scan_identifiers(text):
    """返回不含原文的高置信度标识符命中。"""
    findings = []
    for match in LABELED_NAME.finditer(text):
        _append(findings, match, "PERSON_NAME")
    for match in CHINESE_ID.finditer(text):
        findings.append({"label": "ID_NUMBER", "start": match.start(), "end": match.end()})
    for match in MOBILE.finditer(text):
        findings.append({"label": "PHONE", "start": match.start(), "end": match.end()})
    for match in EMAIL.finditer(text):
        findings.append({"label": "EMAIL", "start": match.start(), "end": match.end()})
    for match in LABELED_RECORD_ID.finditer(text):
        _append(findings, match, "RECORD_ID")
    for match in LABELED_DOB.finditer(text):
        _append(findings, match, "DATE_OF_BIRTH")
    for match in LABELED_ADDRESS.finditer(text):
        _append(findings, match, "ADDRESS")
    findings.sort(key=lambda row: (row["start"], row["end"], row["label"]))
    return findings


def audit_privacy(sources):
    """在任何外部模型调用前检查患者来源。任何命中均失败关闭。"""
    by_label = Counter()
    total = 0
    source_hits = 0
    for row in sources:
        findings = scan_identifiers(row["text"])
        if findings:
            source_hits += 1
            total += len(findings)
            by_label.update(item["label"] for item in findings)
    return {
        "status": "blocked" if total else "pass",
        "identifier_count": total,
        "source_hits": source_hits,
        "labels": dict(sorted(by_label.items())),
        "scope": "patient_sources",
        "guarantee": "high_confidence_patterns_only",
    }
