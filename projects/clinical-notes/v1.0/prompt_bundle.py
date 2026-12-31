"""提示词核心与扩展的确定性装配 [REQ-001]。

v0.6 默认仅加载核心提示词。隐私、检索、守门和证据账本保持为独立代码模块，
不写入系统提示词；未来提示词扩展必须通过目录清单和显式选择启用。
"""

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re


PROMPT_ROOT = Path(__file__).resolve().parent / "prompts"
_SAFE_ID = re.compile(r"[a-z0-9][a-z0-9-]*")


@dataclass(frozen=True)
class PromptBundle:
    text: str
    core_files: tuple[str, ...]
    extension_files: tuple[str, ...]


def _read_manifest():
    path = PROMPT_ROOT / "PROMPT_MANIFEST.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(manifest.get("core"), list) or not manifest["core"]:
        raise ValueError("提示词清单缺少核心文件")
    return manifest


def _safe_relative(relative_path):
    candidate = (PROMPT_ROOT / relative_path).resolve()
    if PROMPT_ROOT not in candidate.parents:
        raise ValueError("提示词路径越界")
    return candidate


def load_prompt_bundle(extension_ids=()):
    """加载核心和显式扩展；扩展顺序与传入顺序一致。"""
    manifest = _read_manifest()
    active = tuple(manifest.get("active_extensions", []))
    if active:
        raise ValueError("提示词清单中的 active_extensions 必须为空；扩展需运行时显式选择")
    core_files = tuple(manifest["core"])
    hashes = manifest.get("core_sha256", {})
    extension_files = tuple(f"extensions/{name}.md" for name in extension_ids)
    for name in extension_ids:
        if not isinstance(name, str) or not _SAFE_ID.fullmatch(name):
            raise ValueError("提示词扩展标识不合法")
    paths = core_files + extension_files
    parts = []
    for relative_path in paths:
        path = _safe_relative(relative_path)
        if not path.is_file():
            raise ValueError(f"提示词文件不存在：{relative_path}")
        text = path.read_text(encoding="utf-8").strip()
        if not text:
            raise ValueError(f"提示词文件为空：{relative_path}")
        if relative_path in hashes:
            actual = hashlib.sha256(text.encode("utf-8")).hexdigest()
            if actual != hashes[relative_path]:
                raise ValueError(f"核心提示词哈希不匹配：{relative_path}")
        parts.append(text)
    return PromptBundle(
        text="\n\n".join(parts),
        core_files=core_files,
        extension_files=extension_files,
    )
