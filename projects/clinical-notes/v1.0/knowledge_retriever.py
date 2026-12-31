"""确定性的本地知识筛选，仅使用 Python 标准库。

该模块不创造知识，只在程序已经获得的固定版本条目中筛选与当前病例
字符片段更相关的条目。它不能证明条目适用，最终引用仍由严格合同和医学审核把关。
"""

from collections import Counter
import json
import math
from pathlib import Path
import re


TOKEN_RE = re.compile(r"[\u3400-\u9fff]+|[A-Za-z]+|\d+(?:\.\d+)?")
STOP_NGRAMS = {
    "患者", "病人", "目前", "可能", "考虑", "进行", "检查", "治疗",
    "临床", "资料", "情况", "以及", "根据", "是否", "相关", "出现",
    "需要", "可以", "建议", "注意", "进一步", "待进", "一步",
}
SYNONYM_PATH = Path(__file__).resolve().parent / "medical_synonyms.json"
SYNONYM_GROUPS = json.loads(SYNONYM_PATH.read_text(encoding="utf-8"))["groups"]
NEGATION_CUES = ("无", "否认", "未见", "不伴", "没有", "非")


def _drop_negated_terms(text):
    """检索查询中删除被就近否定的已知症状，避免否定症状召回疾病条目。"""
    cleaned = text
    terms = sorted(
        {
            term
            for group in SYNONYM_GROUPS
            for term in [group["canonical"], *group["aliases"]]
        },
        key=len,
        reverse=True,
    )
    for term in terms:
        start = 0
        spans = []
        while True:
            index = cleaned.find(term, start)
            if index < 0:
                break
            prefix = cleaned[max(0, index - 8):index]
            prefix = re.split(r"[。；;\n，,]", prefix)[-1]
            if any(cue in prefix for cue in NEGATION_CUES):
                spans.append((index, index + len(term)))
            start = index + len(term)
        for begin, end in reversed(spans):
            cleaned = cleaned[:begin] + (" " * (end - begin)) + cleaned[end:]
    return cleaned


def _cjk_tokens(run):
    if len(run) <= 3:
        return {run}
    result = {run[index:index + 2] for index in range(len(run) - 1)}
    result.update(run[index:index + 3] for index in range(len(run) - 2))
    return result


def tokenize(text, expand_synonyms=False, drop_negated=False):
    if drop_negated:
        text = _drop_negated_terms(text)
    tokens = []
    for match in TOKEN_RE.finditer(text):
        value = match.group(0)
        if re.fullmatch(r"[\u3400-\u9fff]+", value):
            tokens.extend(token for token in _cjk_tokens(value)
                          if token not in STOP_NGRAMS)
        else:
            tokens.append(value.lower())
    if expand_synonyms:
        for group in SYNONYM_GROUPS:
            if any(term.lower() in text.lower()
                   for term in [group["canonical"], *group["aliases"]]):
                tokens.append(f"syn:{group['canonical']}")
    return tokens


def _document_text(row):
    parts = [
        str(row.get("title", "")),
        str(row.get("section", "")),
        str(row.get("text", "")),
    ]
    return "\n".join(part for part in parts if part)


def retrieve_knowledge(
    sources, knowledge, top_k=8, expand_synonyms=False, title_weight=0.25
):
    """返回筛选后的条目和可审计轨迹。

    候选条目不超过 top_k 时全部保留。超过 top_k 时，仅保留至少命中一个
    查询词的条目；没有命中则返回空列表，避免用无关知识凑数。
    """
    if not isinstance(top_k, int) or not 1 <= top_k <= 50:
        raise ValueError("top_k 应为 1 到 50 的整数")
    if not knowledge:
        return [], {
            "algorithm": "local-char-bm25",
            "version": "0.1",
            "top_k": top_k,
            "candidate_count": 0,
            "selected_count": 0,
            "selected": [],
            "mode": "empty",
        }
    if len(knowledge) <= top_k:
        return list(knowledge), {
            "algorithm": "local-char-bm25",
            "version": "0.1",
            "top_k": top_k,
            "candidate_count": len(knowledge),
            "selected_count": len(knowledge),
            "selected": [
                {"id": row["id"], "score": None} for row in knowledge
            ],
            "mode": "all_within_limit",
        }

    query = Counter(tokenize(
        "\n".join(row["text"] for row in sources),
        expand_synonyms=expand_synonyms,
        drop_negated=True,
    ))
    documents = []
    frequencies = []
    for row in knowledge:
        counts = Counter(tokenize(
            _document_text(row),
            expand_synonyms=expand_synonyms,
        ))
        documents.append(counts)
        frequencies.append(max(1, sum(counts.values())))
    average_length = sum(frequencies) / len(frequencies)
    document_frequency = Counter()
    for counts in documents:
        document_frequency.update(counts.keys())
    total = len(documents)
    k1, b = 1.5, 0.75
    scored = []
    for row, counts, length in zip(knowledge, documents, frequencies):
        score = 0.0
        title_tokens = set(tokenize(
            str(row.get("title", "")),
            expand_synonyms=expand_synonyms,
        ))
        anchor_tokens = set(tokenize(
            str(row.get("anchor_text", "")),
            expand_synonyms=expand_synonyms,
        ))
        negative_counts = Counter(tokenize(
            str(row.get("negative_text", "")),
            expand_synonyms=expand_synonyms,
        ))
        shared = set(query) & set(counts)
        strong_overlap = any(
            token.startswith("syn:")
            or len(token) >= 3
            or (len(token) >= 2 and token.isascii())
            or token in title_tokens
            or token in anchor_tokens
            for token in shared
        )
        if not strong_overlap:
            continue
        for token in query:
            frequency = counts.get(token, 0)
            if not frequency:
                continue
            if (
                frequency == negative_counts.get(token, 0)
                and token not in title_tokens
            ):
                continue
            df = document_frequency[token]
            idf = math.log(1 + (total - df + 0.5) / (df + 0.5))
            denominator = frequency + k1 * (1 - b + b * length / average_length)
            score += idf * frequency * (k1 + 1) / denominator
            if token in title_tokens:
                score += idf * title_weight
        if score > 0:
            scored.append((score, row))
    scored.sort(key=lambda item: (-item[0], item[1]["id"]))
    selected = [row for _, row in scored[:top_k]]
    return selected, {
        "algorithm": "local-char-bm25",
        "version": "0.1",
        "top_k": top_k,
        "candidate_count": len(knowledge),
        "selected_count": len(selected),
        "selected": [
            {"id": row["id"], "score": round(score, 6)}
            for score, row in scored[:top_k]
        ],
        "mode": "retrieved" if selected else "no_positive_match",
    }
