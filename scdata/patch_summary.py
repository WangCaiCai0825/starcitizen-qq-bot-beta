"""补丁说明的中文翻译总结：用本机 Ollama 里的大模型（默认 gpt-oss:20b）把 Spectrum 上的英文补丁说明总结成中文。

不用 DeepSeek 这类收费接口，不联网调大模型；Ollama 没开、模型没装、显存不够跑不动时返回 None，推送照常发（只是没有总结）。
总结过的存在 data/patch_summaries.json；同一篇正文修订后只保存更新的总结。不依赖 NoneBot。
"""

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

import httpx

logger = logging.getLogger("scdata")

CACHE_FILE = Path("data/patch_summaries.json")
# 送给模型的原文最多这么多字：补丁说明前面是测试重点、新内容和已知问题，后面是一长串修复，截掉的主要是零碎修复
MAX_SOURCE_CHARS = 14000
SECTION_ORDER = ("测试重点", "新内容与改动", "平衡调整", "主要修复", "已知问题")

PROMPT = (
    "下面是游戏《星际公民》（Star Citizen）官方发布的英文补丁说明。请为中文玩家写一份简洁的翻译总结。\n"
    "严格按这个格式输出，不要输出别的内容：\n"
    "概括：<一两句话，说明版本、测试范围和这次的重点>\n"
    "【测试重点】\n- <要点>\n"
    "【新内容与改动】\n- <要点>\n"
    "【平衡调整】\n- <要点>\n"
    "【主要修复】\n- <要点>\n"
    "【已知问题】\n- <要点>\n"
    "要求：没有内容的分类整个省略；每类最多 6 条，每条一句话、不超过 40 个汉字，挑对玩家影响最大的，同类修复合并成一条；"
    "舰船、地点、物品、系统的专有名词保留英文原名（例如 Starchitect、Nyx、Genesis）；只根据原文写，不要编造。\n\n"
    "补丁说明原文：\n"
)


@dataclass
class PatchSummary:
    overview: str
    sections: list[tuple[str, list[str]]] = field(default_factory=list)
    model: str = ""
    source_digest: str = ""

    def to_json(self) -> dict[str, Any]:
        return {"overview": self.overview, "sections": [[t, list(i)] for t, i in self.sections],
                "model": self.model, "source_digest": self.source_digest}

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "PatchSummary":
        return cls(str(data.get("overview") or ""), [(str(t), [str(x) for x in items]) for t, items in data.get("sections") or []],
                   str(data.get("model") or ""), str(data.get("source_digest") or ""))


def build_prompt(text: str) -> str:
    return PROMPT + (text or "")[:MAX_SOURCE_CHARS]


def parse_summary(text: str, model: str = "") -> PatchSummary | None:
    """模型的输出 → PatchSummary；格式完全对不上（没有概括也没有任何分类）返回 None。"""
    overview, sections, current = "", [], None
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if m := re.match(r"^(?:\*\*)?概括(?:\*\*)?\s*[:：]\s*(.+)$", line):
            overview = m.group(1).strip()
            continue
        if m := re.match(r"^(?:#+\s*)?(?:\*\*)?\s*[【\[]\s*([^】\]]+?)\s*[】\]]", line):
            current = (m.group(1).strip(), [])
            sections.append(current)
            continue
        if current is not None and (m := re.match(r"^(?:[-•*·]|\d+[.、)])\s*(.+)$", line)):
            item = m.group(1).strip().rstrip("；;")
            if item and item not in current[1] and len(current[1]) < 8:  # 小模型偶尔会复读同一条
                current[1].append(item)
    sections = [(t, items) for t, items in sections if items]
    if not overview and not sections:
        return None
    order = {t: i for i, t in enumerate(SECTION_ORDER)}
    sections.sort(key=lambda s: order.get(s[0], len(order)))
    return PatchSummary(overview, sections, model)


async def free_gpu_mb() -> int | None:
    """显卡还剩多少显存（MB）；没有 N 卡或查不到返回 None。"""
    try:
        proc = await asyncio.create_subprocess_exec(
            "nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(proc.communicate(), 20)
        return int(out.decode().split()[0])
    except (OSError, ValueError, IndexError, asyncio.TimeoutError):
        return None


async def summarize(text: str, *, ollama_url: str, model: str, min_free_gpu_mb: int = 10000,
                    timeout: float = 900.0) -> PatchSummary | None:
    """调本机 Ollama 写翻译总结。显存不够时（比如在渲染）改用 CPU 跑，慢一些但不跟显卡抢；失败返回 None。"""
    if not (text or "").strip():
        return None
    options: dict[str, Any] = {"num_ctx": 8192, "temperature": 0.2, "repeat_penalty": 1.15}
    free = await free_gpu_mb()
    if free is not None and free < min_free_gpu_mb:
        options["num_gpu"] = 0
        logger.info("显存只剩 %s MB，补丁总结改用 CPU 跑", free)
    started = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(f"{ollama_url.rstrip('/')}/api/generate", json={
                "model": model, "prompt": build_prompt(text), "stream": False, "options": options,
                "keep_alive": "2m"})  # 用完两分钟就把模型从显存里卸掉
            resp.raise_for_status()
            output = str(resp.json().get("response") or "")
    except (httpx.HTTPError, ValueError) as e:
        logger.warning("补丁总结失败（Ollama %s）：%s", model, e)
        return None
    summary = parse_summary(output, model)
    if summary is None:
        logger.warning("补丁总结的输出格式不对：%s", output[:200])
    else:
        logger.info("补丁总结完成，用了 %.0f 秒", time.monotonic() - started)
    return summary


# ---------- 缓存 ----------


def load_cache(path: Path | None = None) -> dict[str, PatchSummary]:
    try:
        data = json.loads((path or CACHE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): PatchSummary.from_json(v) for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}


def save_cached(note_id: str, summary: PatchSummary, path: Path | None = None, keep: int = 40) -> None:
    path = path or CACHE_FILE
    cache = load_cache(path)
    cache.pop(str(note_id), None)
    cache[str(note_id)] = summary
    items = list(cache.items())[-keep:]
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, prefix=path.name + ".",
                                suffix=".part", delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            json.dump({k: v.to_json() for k, v in items}, stream, ensure_ascii=False)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
