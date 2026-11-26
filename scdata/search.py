import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

from pypinyin import lazy_pinyin
from rapidfuzz import fuzz

T = TypeVar("T")

# 保留文字（含中文）和数字，其余（空格、下划线、引号、横线、括号……）全部去掉
_STRIP = re.compile(r"[\W_]+")


_CJK = re.compile(r"[一-鿿]")

# 按读音比较时扣的分：同音字写错了也能找到，但排在字面一致的结果后面，也不算精确匹配
PINYIN_PENALTY = 3.0


# 独立的罗马数字（制空 III、Mk II、点火 II）换成阿拉伯数字，让「制空3」也能搜到。
# 前后不能紧挨字母或数字，避免把 100i、300i、X1 这类型号拆坏
_ROMAN = re.compile(r"(?<![A-Za-z0-9])(X{0,3})(IX|IV|V?I{0,3})(?![A-Za-z0-9])", re.IGNORECASE)
_ROMAN_VALUES = {"i": 1, "v": 5, "x": 10}


def _roman_to_int(match: re.Match[str]) -> str:
    numeral = match.group(0).casefold()
    if not numeral:
        return ""
    total = 0
    for i, ch in enumerate(numeral):
        value = _ROMAN_VALUES[ch]
        nxt = _ROMAN_VALUES[numeral[i + 1]] if i + 1 < len(numeral) else 0
        total += -value if value < nxt else value
    return str(total)


def normalize(text: str) -> str:
    text = _ROMAN.sub(_roman_to_int, unicodedata.normalize("NFKC", text))
    return _STRIP.sub("", text.casefold())


def to_pinyin(normalized: str) -> str | None:
    """把已经 normalize 过的名字转成拼音（不带声调）；不含汉字时返回 None。"""
    if not _CJK.search(normalized):
        return None
    return "".join(lazy_pinyin(normalized))


@dataclass(frozen=True)
class Match(Generic[T]):
    item: T
    score: float


class NameIndex(Generic[T]):
    """按名称模糊查找。每个条目可以有多个名字（英文名、中文名、别名、类名）。"""

    def __init__(self) -> None:
        self._entries: list[tuple[T, tuple[str, ...], float]] = []
        # 按读音查找用的拼音名字，第一次用到时才生成
        self._pinyin: list[tuple[T, tuple[str, ...], float]] | None = None

    def __len__(self) -> int:
        return len(self._entries)

    def items(self) -> list[T]:
        return [item for item, _, _ in self._entries]

    def add(self, item: T, names: list[str | None], penalty: float = 0.0) -> None:
        """penalty 用于同名变体（如年度最佳版），让它们排在基础款后面且不会被当作唯一精确结果。"""
        normalized = tuple(dict.fromkeys(n for n in (normalize(x) for x in names if x) if n))
        if normalized:
            self._entries.append((item, normalized, penalty))
            self._pinyin = None

    def search(self, query: str, limit: int = 8, cutoff: float = 72) -> list[Match[T]]:
        q = normalize(query)
        if not q:
            return []
        found = _search(self._entries, q, limit, cutoff)
        if found or (q_pinyin := to_pinyin(q)) is None:
            return found
        # 字面上找不到时按读音再找一次，例如把「伽马」写成「伽玛」、「黑弯刀」写成「黑湾刀」
        return [
            Match(m.item, m.score - PINYIN_PENALTY)
            for m in _search(self._pinyin_entries(), q_pinyin, limit, cutoff + PINYIN_PENALTY)
        ]

    def _pinyin_entries(self) -> list[tuple[T, tuple[str, ...], float]]:
        if self._pinyin is None:
            self._pinyin = []
            for item, names, penalty in self._entries:
                pinyin = tuple(p for p in (to_pinyin(n) for n in names) if p)
                if pinyin:
                    self._pinyin.append((item, pinyin, penalty))
        return self._pinyin


def _search(entries: list[tuple[T, tuple[str, ...], float]], q: str, limit: int, cutoff: float) -> list[Match[T]]:
    scored: list[tuple[float, int, T]] = []
    for item, names, penalty in entries:
        best, best_len = 0.0, 0
        for name in names:
            score = _score(q, name)
            if score > best:
                best, best_len = score, len(name)
        best -= penalty if best else 0.0
        if best >= cutoff:
            scored.append((best, best_len, item))
    scored.sort(key=lambda x: (-x[0], x[1]))
    # 同一个条目可能登记了两次（正式名字和简称分开登记），只留分数最高的那次
    seen: set[int] = set()
    unique = []
    for score, _, item in scored:
        if id(item) not in seen:
            seen.add(id(item))
            unique.append(Match(item, score))
    return unique[:limit]


def _score(q: str, name: str) -> float:
    if q == name:
        return 100.0
    if q in name:
        # 查询词占名称的比例越高越接近，最高 99 分，低于完全一致
        return 90.0 + 9.0 * len(q) / len(name)
    if len(q) < 3:
        return 0.0
    return fuzz.ratio(q, name) * 0.85


def pick(matches: list[Match[T]]) -> T | None:
    """能确定唯一结果时返回它，否则返回 None 让用户从候选里选。"""
    if not matches:
        return None
    if len(matches) == 1:
        return matches[0].item
    exact = [m for m in matches if m.score == 100.0]
    if len(exact) == 1:
        return exact[0].item
    ranked = sorted(matches, key=lambda m: -m.score)
    # 第一名分数够高、又明显领先第二名时直接选它（比如简称「流星维克洛」99 分，其次只有 74 分）
    if not exact and ranked[0].score >= CLEAR_SCORE and ranked[0].score - ranked[1].score >= CLEAR_GAP:
        return ranked[0].item
    return _base_model(matches)


CLEAR_SCORE = 90.0
CLEAR_GAP = 10.0


def _names(item: Any) -> list[str]:
    return [normalize(str(n)) for n in (getattr(item, "zh", None), getattr(item, "name", None), getattr(item, "en", None)) if n]


def _base_model(matches: list[Match[T]]) -> T | None:
    """候选里第一名是基础款、其余都是它的变体时（「徘徊者」和「徘徊者 多功能」「徘徊者 维克洛特别版」），直接选基础款。
    判断方法：其余每个候选的名字都以第一名的名字开头；同分时，其余的必须是带后缀的变体或名字更长。"""
    best = max(matches, key=lambda m: m.score)
    if best.score < 85:
        return None
    base_names = _names(best.item)
    if not base_names:
        return None
    for m in matches:
        if m is best:
            continue
        names = _names(m.item)
        if not any(n.startswith(b) for b in base_names for n in names):
            return None
        if m.score >= best.score:
            longer = all(len(n) > len(b) for b in base_names for n in names if n.startswith(b))
            variant = bool(getattr(m.item, "variant", None)) and not getattr(best.item, "variant", None)
            if not (longer or variant):
                return None
    return best.item
