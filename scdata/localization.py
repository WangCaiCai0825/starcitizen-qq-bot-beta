"""中英文名称对照。

中文来自星际公民汉化组的 global.ini（StarCitizenToolBox/LocalizationData），
英文来自游戏解包的 labels.json（StarCitizenWiki/scunpacked-data）。两者共用游戏内的本地化 key，
所以可以通过 key 精确对应中英文名。
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

VEHICLE_PREFIX = "vehicle_name"
VEHICLE_DESC_PREFIX = "vehicle_desc"
ITEM_PREFIX = "item_name"
COMMODITY_PREFIX = "items_commodities_"
MANUFACTURER_PREFIX = "manufacturer_name"
MANUFACTURER_DESC_PREFIX = "manufacturer_desc"
_PREFIXES = (VEHICLE_PREFIX, ITEM_PREFIX, COMMODITY_PREFIX, MANUFACTURER_PREFIX)
# 描述、缩写等不是名称本身
_SKIP_SUFFIXES = ("_desc", "_short", "_description", "_desc_short", "_shortname")


def _is_name_key(key: str) -> bool:
    return key.startswith(_PREFIXES) and not key.endswith(_SKIP_SUFFIXES)


def _is_usable(value: str) -> bool:
    v = value.strip()
    return bool(v) and not v.startswith("@") and "PLACEHOLDER" not in v.upper()


def parse_ini(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if not sep:
            continue
        key = key.strip().lstrip("﻿").lower()
        # 舰船背景介绍只需要中文版
        if (_is_name_key(key) or key.startswith((VEHICLE_DESC_PREFIX, MANUFACTURER_DESC_PREFIX))) and _is_usable(value):
            result[key] = value.strip()
    return result


def parse_labels(data: dict[str, str]) -> dict[str, str]:
    result: dict[str, str] = {}
    for key, value in data.items():
        key = key.strip().lstrip("﻿").lower()
        if isinstance(value, str) and _is_name_key(key) and _is_usable(value):
            result[key] = value.strip()
    return result


# 任务名、阵营名、声望等级这类短语：只收单行、不太长的条目，长段的描述和简报不要
PHRASE_MAX_LEN = 80


# 任务名里的占位符：游戏写作 ~mission(Location)，Wiki 的任务数据里写作 [Location]
_PLACEHOLDER = re.compile(r"~mission\(([^()]+)\)")
_PLACEHOLDER_ZH = {
    "Location": "地点",
    "NearbyLocation": "附近地点",
    "Destination": "目的地",
    "Ship": "飞船",
    "TargetName": "目标",
    "Contractor|RecoverItemTitle": "物品回收委托",
}
_WHOLE_PLACEHOLDER = re.compile(r"^\[([^\[\]]+)\]$")
# 模板里除占位符以外至少要有这么多个字，否则（比如整条就是一个占位符）会匹配到任何标题
_TEMPLATE_MIN_LITERAL = 6


def _clean(value: str) -> str:
    # 本地化文件里的换行写成字面的「\n」两个字符，有些条目末尾多带一个
    v = value.strip()
    while v.endswith("\\n"):
        v = v[:-2].rstrip()
    return v


def _is_phrase(value: str) -> bool:
    v = _clean(value)
    other_markup = "~" in _PLACEHOLDER.sub("", v)
    return _is_usable(v) and len(v) <= PHRASE_MAX_LEN and "\\n" not in v and not other_markup


def _bracket(text: str) -> str:
    """~mission(Location) → [Location]，和 Wiki 任务数据的写法一致。"""
    return _PLACEHOLDER.sub(lambda m: f"[{m.group(1)}]", text)


def _bracket_zh(text: str) -> str:
    return _PLACEHOLDER.sub(lambda m: f"[{_PLACEHOLDER_ZH.get(m.group(1), m.group(1))}]", text)


@dataclass(frozen=True)
class Template:
    """带占位符的任务名，用来翻译已经填好内容的标题（Keep [Location] Safe → Keep Asteroid Mining Base Safe）。"""

    pattern: re.Pattern[str]
    names: tuple[str, ...]
    zh: str
    # 允许填进去的内容带占位符（嵌套的任务名），只在填进去的部分本身能翻译时采用
    loose: re.Pattern[str] | None = None


def _template(en: str, zh: str) -> Template | None:
    names = tuple(_PLACEHOLDER.findall(en))
    if not names or len(_PLACEHOLDER.sub("", en).strip()) < _TEMPLATE_MIN_LITERAL:
        return None
    regex = "".join(
        # 填进去的内容不能本身还是占位符（[NearbyLocation]），否则会套错模板
        r"([^\[\]]+?)" if i % 2 else re.escape(part) for i, part in enumerate(_PLACEHOLDER.split(en))
    )
    loose = "".join("(.+?)" if i % 2 else re.escape(part) for i, part in enumerate(_PLACEHOLDER.split(en)))
    return Template(re.compile(f"^{regex}$", re.IGNORECASE), names, zh, re.compile(f"^{loose}$", re.IGNORECASE))


def parse_phrases(zh_text: str, en_data: dict[str, str]) -> tuple[dict[str, str], list[Template]]:
    """全部本地化条目里的短语：英文（小写）→ 中文，以及带占位符的任务名模板。同一个英文有多个译法时取第一个。"""
    zh: dict[str, str] = {}
    for line in zh_text.splitlines():
        key, sep, value = line.partition("=")
        if sep and _is_phrase(value):
            zh[key.strip().lstrip("﻿").lower()] = _clean(value)
    phrases: dict[str, str] = {}
    templates: dict[str, Template] = {}
    for key, en in en_data.items():
        if not isinstance(en, str) or not _is_phrase(en):
            continue
        en = _clean(en)
        cn = zh.get(key.strip().lstrip("﻿").lower())
        if not cn or cn == en:
            continue
        phrases.setdefault(_bracket(en).casefold(), _bracket_zh(cn))
        if en.casefold() not in templates and (t := _template(en, cn)):
            templates[en.casefold()] = t
    # 字面内容多的模板更具体，优先匹配
    ordered = sorted(templates.values(), key=lambda t: -len(t.pattern.pattern))
    return phrases, ordered


def _normal_text(text: str) -> str:
    # 本地化文件里的换行是字面的「\n」两个字符
    return " ".join(text.replace("\\n", " ").split()).casefold()


@dataclass(frozen=True)
class NamePair:
    en: str
    zh: str | None


class Localization:
    def __init__(
        self,
        zh_by_key: dict[str, str],
        en_by_key: dict[str, str],
        phrases: dict[str, str] | None = None,
        templates: list[Template] | None = None,
    ):
        self.zh_by_key = zh_by_key
        self.en_by_key = en_by_key
        self._phrases = phrases or {}
        self._templates = templates or []
        # 长段文字（任务简报、维克洛的台词……）：英文原文 → 中文，第一次用到时才建
        self._texts: dict[str, str] | None = None
        self._files: tuple[Path, Path] | None = None
        self._zh_by_en: dict[str, str] = {}
        for key, en in en_by_key.items():
            zh = zh_by_key.get(key)
            if zh and zh != en:
                self._zh_by_en.setdefault(en.casefold(), zh)

    @classmethod
    def empty(cls) -> "Localization":
        return cls({}, {})

    @classmethod
    def from_files(cls, zh_ini: Path, en_labels: Path) -> "Localization":
        zh_text = zh_ini.read_text(encoding="utf-8-sig")
        en_data = json.loads(en_labels.read_text(encoding="utf-8-sig"))
        phrases, templates = parse_phrases(zh_text, en_data)
        loc = cls(parse_ini(zh_text), parse_labels(en_data), phrases, templates)
        loc._files = (zh_ini, en_labels)
        return loc

    def text_zh(self, english: str | None) -> str | None:
        """整段文字的中文（不限长度）；换行统一成真正的换行。"""
        if not english:
            return None
        if self._texts is None:
            self._texts = {}
            if self._files is not None:
                zh_ini, en_labels = self._files
                zh: dict[str, str] = {}
                for line in zh_ini.read_text(encoding="utf-8-sig").splitlines():
                    key, sep, value = line.partition("=")
                    if sep and _is_usable(value):
                        zh[key.strip().lower()] = value.strip()
                for key, en in json.loads(en_labels.read_text(encoding="utf-8-sig")).items():
                    if isinstance(en, str) and (cn := zh.get(key.strip().lower())) and cn != en.strip():
                        self._texts.setdefault(_normal_text(en), cn.replace("\\n", "\n"))
        return self._texts.get(_normal_text(english))

    def zh_for_en(self, english_name: str) -> str | None:
        return self._zh_by_en.get(english_name.casefold())

    def phrase_zh(self, english: str | None) -> str | None:
        """任意短语（任务名、阵营、声望等级……）的中文；物品舰船名优先，没有收录时返回 None。"""
        if not english:
            return None
        key = english.strip().casefold()
        found = self._zh_by_en.get(key) or self._phrases.get(key)
        if found:
            return found
        # 整个标题就是一个占位符（[Contractor|RecoverItemTitle]）
        if (m := _WHOLE_PLACEHOLDER.match(english.strip())) and m.group(1) in _PLACEHOLDER_ZH:
            return _PLACEHOLDER_ZH[m.group(1)]
        return self._from_template(english.strip())

    def _from_template(self, english: str) -> str | None:
        """已经填好内容的任务名：套模板翻译，填进去的部分（地点、目标……）能翻就翻。"""
        def known(value: str) -> str | None:
            return self._zh_by_en.get(value.casefold()) or self._phrases.get(value.casefold())

        for t in self._templates:
            if m := t.pattern.match(english):
                zh = t.zh
                for name, value in zip(t.names, m.groups()):
                    zh = zh.replace(f"~mission({name})", known(value) or value, 1)
                return zh
        # 第二轮：嵌套的任务名（「Rally at Remote Outpost near [NearbyLocation]」）
        for t in self._templates:
            if t.loose and (m := t.loose.match(english)):
                parts = [known(v) for v in m.groups()]
                if all(parts):
                    zh = t.zh
                    for name, part in zip(t.names, parts):
                        zh = zh.replace(f"~mission({name})", part, 1)
                    return zh
        return None

    def vehicle_zh(self, class_name: str, english_name: str | None = None) -> str | None:
        zh = self.zh_by_key.get(VEHICLE_PREFIX + class_name.lower())
        if zh:
            return zh
        return self.zh_for_en(english_name) if english_name else None

    # 舰船数据里的厂商代码和游戏文本里用的不一样的几家
    _MANUFACTURER_KEYS = {"orig": "origin", "glsn": "gats"}

    def manufacturer_zh(self, code: str) -> str | None:
        """厂商代码（ANVL、DRAK……）→ 游戏里的中文厂商名。"""
        return self._key_zh(MANUFACTURER_PREFIX + self._MANUFACTURER_KEYS.get(code.lower(), code.lower()))

    def manufacturer_en(self, code: str) -> str | None:
        return self.en_by_key.get(MANUFACTURER_PREFIX + self._MANUFACTURER_KEYS.get(code.lower(), code.lower()))

    def manufacturer_desc(self, code: str) -> str | None:
        """游戏里的中文厂商介绍；还没翻译（全是英文）的不要。"""
        desc = self._key_zh(MANUFACTURER_DESC_PREFIX + self._MANUFACTURER_KEYS.get(code.lower(), code.lower()))
        if not desc or not any("一" <= ch <= "鿿" for ch in desc):
            return None
        return desc.replace("\\n", "\n")

    def _key_zh(self, key: str) -> str | None:
        # 有的键带「,P」后缀
        return self.zh_by_key.get(key) or self.zh_by_key.get(key + ",p")

    def vehicle_desc(self, class_name: str) -> str | None:
        """游戏内的舰船介绍（汉化组译文），换行符还原成真正的换行。"""
        desc = self.zh_by_key.get(VEHICLE_DESC_PREFIX + class_name.lower())
        return desc.replace("\\n", "\n") if desc else None

    def commodity_zh(self, english_name: str) -> str | None:
        return self.zh_for_en(english_name)

    def item_names(self) -> list[NamePair]:
        """所有物品的中英名称，按英文名去重（同名的涂装、变体只保留一条）。"""
        seen: dict[str, NamePair] = {}
        for key, en in self.en_by_key.items():
            if not key.startswith(ITEM_PREFIX):
                continue
            folded = en.casefold()
            if folded in seen:
                continue
            seen[folded] = NamePair(en=en, zh=self.zh_by_key.get(key))
        return list(seen.values())
