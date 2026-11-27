"""Index for the Star Citizen troubleshooting cards, shared by the official QQ command."""
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path
import re
import unicodedata

from .troubleshooting_supplements import supplemental_entries


DEFAULT_CATALOG = Path(__file__).resolve().parents[1] / "data" / "troubleshooting_catalog.json"
_HELP = "用法：/排障 错误代码\n例如 /排障 30000、/排障 0xC0000005。也可以输入完整弹窗文字。"
_CODE_PREFIX = re.compile(
    r"(?:错误代码|错误码|报错代码|报错码|error\s*(?:code)?|code|http)\s*[:#]?\s*"
    r"(0x[0-9a-f]+|\d+[k]?)$"
)


def normalize(value: str) -> str:
    text = " ".join(unicodedata.normalize("NFKC", value).casefold().split())
    match = _CODE_PREFIX.fullmatch(text)
    return match.group(1) if match else text


@dataclass
class Reply:
    entry: dict | None = None
    text: str = ""


class Catalog:
    def __init__(self, document: dict):
        self.entries = [*document["entries"], *supplemental_entries(document)]
        self.checked_at = document["checked_at"]
        self.by_term: dict[str, list[dict]] = defaultdict(list)
        for entry in self.entries:
            terms = [entry["id"], *entry["codes"], *entry.get("search_terms", ())]
            for term in dict.fromkeys(normalize(t) for t in terms):
                self.by_term[term].append(entry)

        # 30K is the conventional short form for 30000, including its historical meanings.
        if "30000" in self.by_term and "30k" in self.by_term:
            self.by_term["30k"] = self.by_term["30000"]

    def resolve(self, query: str) -> Reply:
        key = normalize(query)
        if not key:
            return Reply(text=_HELP)

        # Match complete labels such as “HTTP 500” before interpreting a trailing selection.
        matches = self.by_term.get(key, [])
        selection = None
        if not matches:
            base, sep, number = key.rpartition(" ")
            if sep and re.fullmatch(r"[0-9]+", number) and normalize(base) in self.by_term:
                key = normalize(base)
                matches = self.by_term[key]
                selection = int(number) if len(number) <= 6 else -1

        if not matches:
            return Reply(text="暂未收录这个错误代码或提示。请核对完整编号、弹窗标题和出现位置。\n" + _HELP)

        if selection is not None:
            if 1 <= selection <= len(matches):
                return Reply(entry=matches[selection - 1])
            return Reply(text=f"序号范围是 1 至 {len(matches)}。例如 /排障 {key} 1。")

        if len(matches) == 1:
            return Reply(entry=matches[0])

        if key == "50xx":
            codes = sorted({c for row in matches for c in row["codes"] if c.isdigit()}, key=int)
            return Reply(text="50XX 是一组启动器错误。请输入弹窗里的完整四位编号，例如 /排障 "
                         + codes[0] + "。\n已收录：" + "、".join(codes))

        # A classification heading is supplementary to an exact error message.
        specific = [r for r in matches if r["id"].startswith("SC-")]
        preferred = key in ("30000", "30k") or len(specific) == 1
        if preferred:
            first = matches[0]
            rest = "；".join(f"{i} {row['group']}" for i, row in enumerate(matches[1:], 2))
            return Reply(entry=first, text=f"另有 {rest}。需要时发送 /排障 {key} 序号，例如 /排障 {key} 2。")

        options = "\n".join(f"{i}. {row['group']} · {row['context']}" for i, row in enumerate(matches, 1))
        return Reply(text=f"同一编号有多种记录，请按弹窗位置或版本选择：\n{options}\n例如 /排障 {key} 1。")


@lru_cache(maxsize=3)
def _read_catalog(path: Path, _mtime_ns: int, _size: int) -> Catalog:
    return Catalog(json.loads(path.read_text(encoding="utf-8-sig")))


def load_catalog(path: str | Path | None = None) -> Catalog:
    source = Path(path).resolve() if path is not None else DEFAULT_CATALOG
    stat = source.stat()
    return _read_catalog(source, stat.st_mtime_ns, stat.st_size)
