"""Read-only mission, reputation and blueprint relationships for one game build."""
from __future__ import annotations

import json
import math
import re
import sqlite3
import zlib
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import urlencode

from .blueprints import _systems
from .database import mission_uuid

SYSTEMS = {"派罗": "Pyro", "斯坦顿": "Stanton", "尼克斯": "Nyx"}
PAGE_SIZE = 7


def _norm(value):
    return " ".join(str(value or "").casefold().split())


def _contains_word(text, word):
    if re.fullmatch(r"[ivx]+", word):
        return re.search(r"(?<![a-z])" + word + r"(?![a-z])", text) is not None
    return word in text


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _version_matches(record, version):
    tag = record.get("game_version") or record.get("version")
    return not tag or str(tag).casefold() == version.casefold()


def _gate(mission):
    req = mission.get("reputation_prerequisite") or {}
    return req.get("min_standing") or mission.get("min_standing") or {}


def _faction(mission):
    return (mission.get("faction") or {}).get("name") or ""


def _scope_gain(mission, faction):
    return sum(v["amount"] for v in mission.get("reputation_gained") or []
               if v.get("scope") == "FactionReputation" and v.get("faction") == faction and _number(v.get("amount")))


def _section(label, lines):
    return {"kind": "text", "title": label, "paragraphs": list(lines)}


@dataclass(frozen=True)
class Choice:
    kind: str
    key: str
    label: str


def _snapshot(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        def read(table):
            return ({k: json.loads(zlib.decompress(v)) for k, v in db.execute(f"SELECT uuid,data FROM {table}")}
                    if table in tables else {})
        return read("missions"), read("blueprints")


class MissionBook:
    def __init__(self, version, missions, blueprints, loc=None):
        self.version = version

        @lru_cache(maxsize=12000)
        def display(name):
            return (loc and (loc.zh_for_en(name) or loc.phrase_zh(name))) or next(
                (zh for zh, en in SYSTEMS.items() if en == name), name)
        self.display = display
        self.missions = {k: m for k, m in missions.items()
                         if _version_matches(m, version) and m.get("released") is not False
                         and not m.get("not_for_release") and not m.get("work_in_progress")}
        self.blueprints = {k: b for k, b in blueprints.items() if _version_matches(b, version)}
        self.factions = {}
        self.by_blueprint = defaultdict(set)
        self.by_mission = defaultdict(set)
        self.search_text = {}
        for key, m in self.missions.items():
            faction = m.get("faction") or {}
            name = faction.get("name")
            if name and (name not in self.factions or faction.get("reputation_ladder")):
                self.factions[name] = faction
            fields = [m.get("title"), m.get("mission_giver"), name, m.get("mission_type"), *_systems(m)]
            self.search_text[key] = self.terms(fields)
            for pool in m.get("blueprints") or []:
                for item in pool.get("items") or []:
                    bp = (item.get("blueprint_link") or "").rstrip("/").rsplit("/", 1)[-1]
                    if bp in self.blueprints:
                        self.by_blueprint[bp].add(key)
                        self.by_mission[key].add(bp)
        for key, bp in self.blueprints.items():
            for entry in bp.get("unlocking_missions") or []:
                mid = mission_uuid(entry)
                if mid in self.missions:
                    self.by_blueprint[key].add(mid)
                    self.by_mission[mid].add(key)
        self.bp_text = {k: self.terms([bp.get("output_name"), bp.get("output_class")]) for k,bp in self.blueprints.items()}

    def terms(self, fields):
        return _norm(" ".join(value for field in fields if isinstance(field, str) and field
                              for value in (field, self.display(field))))

    def title(self, name):
        name = name or "名称未收录"
        zh = self.display(name)
        return f"{zh}（{name}）" if zh != name else name

    def match(self, query):
        raw, marker, item = query.partition("蓝图")
        words = _norm(raw).split()
        bp_words = _norm(item).split()
        bps = [bid for bid, text in self.bp_text.items() if bp_words and all(_contains_word(text, w) for w in bp_words)]
        exact = [k for k in bps if _norm(item) in (_norm(self.blueprints[k].get("output_name")),
                                                   _norm(self.display(self.blueprints[k].get("output_name") or "")))]
        bps = exact or bps
        if not words and len(bps) > 1:
            return sorted((Choice("blueprint", k, self.title(self.blueprints[k].get("output_name"))) for k in bps),
                          key=lambda c: (c.label, c.key))
        candidates = set().union(*(self.by_blueprint[bid] for bid in bps)) if bp_words else self.missions
        results = []
        for mid in candidates:
            m = self.missions[mid]
            if marker and not (m.get("has_blueprints") or self.by_mission[mid] or m.get("blueprints")):
                continue
            if not all(w in self.search_text[mid] for w in words):
                continue
            systems = " / ".join(self.display(s) for s in _systems(m))
            rank = _gate(m).get("name")
            label = " · ".join(filter(None, [self.title(m.get("title")), systems, self.display(rank) if rank else "",
                                           m.get("debug_name") if not systems and not rank else ""]))
            results.append(Choice("mission", mid, label))
        results.sort(key=lambda c: (_norm(self.missions[c.key].get("title")) != _norm(raw), c.label, c.key))
        if marker and bp_words and not results and not words:
            for bid in sorted(bps, key=lambda k: self.bp_text[k]):
                bp = self.blueprints[bid]
                results.append(Choice("blueprint", bid, self.title(bp.get("output_name"))))
        return results

    def mission_panel(self, mid):
        m = self.missions[mid]
        req = m.get("reputation_prerequisite") or {}
        standing = _gate(m)
        sys = "、".join(self.display(s) for s in _systems(m))
        where = [l["name"] for l in (m.get("merged_locations") or {}).get("Availability") or [] if l.get("name")]
        conditions = [f"发布方　{self.title(m.get('mission_giver') or _faction(m))}", f"星系　{sys or '未收录'}"]
        if where:
            conditions.append("可接取地点　" + "、".join(where[:5]) + (" 等" if len(where)>5 else ""))
        if standing:
            who = req.get("faction") or _faction(m)
            value = standing.get("min_reputation")
            conditions.append(f"最低声望　{self.display(who)} {self.title(standing.get('name'))}" +
                              (f"（{value:,} 点）" if _number(value) else ""))
        else:
            conditions.append("最低声望　未收录")
        for group in (m.get("prerequisite_groups") or [])[:3]:
            names = [self.title(x["title"]) for x in group.get("missions") or [] if x.get("title")]
            if names:
                conditions.append(f"前置任务组（需满足 {group.get('required_count') or 1} 项条件）　" + "、".join(names[:3]))
        reward = []
        cash = [x for x in [m.get("reward_min"), m.get("reward_max")] if _number(x) and x > 0]
        if cash:
            reward.append("合同报酬　" + "–".join(f"{v:,}" for v in sorted(set(cash))) + " " + (m.get("reward_currency") or "（单位未收录）"))
        for gain in (m.get("reputation_gained") or [])[:3]:
            if _number(gain.get("amount")):
                reward.append(f"声望收益　{self.display(gain.get('faction') or '对象未收录')} +{gain['amount']:,}（{gain.get('scope') or '类别未收录'}）")
        for pool in (m.get("blueprints") or [])[:4]:
            names = [self.title(i["name"]) for i in pool.get("items") or [] if i.get("name")]
            chance = pool.get("drop_chance_percent")
            if names:
                reward.append(f"蓝图奖励池（{'触发率 '+format(chance,'g')+'%' if _number(chance) else '触发率未收录'}）　" + "、".join(names[:4]) +
                              (f" 等 {len(names)} 项" if len(names)>4 else ""))
        if not m.get("blueprints") and self.by_mission[mid]:
            reward.append("关联蓝图　" + "、".join(sorted(self.title(self.blueprints[k]['output_name']) for k in self.by_mission[mid])[:6]))
        if any(len(pool.get("items") or []) > 1 for pool in m.get("blueprints") or []):
            reward.append("多件奖励共用同一个池，单件蓝图的实际概率未收录。")
        panel = self.panel(self.title(m.get("title")), [_section("接取条件", conditions), _section("完成奖励",reward or ["未收录"])])
        panel["source"] += "　·　SCMDB " + "https://scmdb.net/?" + urlencode({"g": mid})
        return panel

    def panel(self, title, sections):
        return {"title":title, "subtitle":self.version, "brand_label":"任务与声望", "sections":sections,
                "source":"Star Citizen Wiki 游戏数据"}

    def blueprint_panel(self, bid):
        bp = self.blueprints[bid]
        name = bp.get("output_name") or bid
        info = ["默认可用"] if bp.get("is_available_by_default") else []
        titles = sorted({self.title(self.missions[mid].get("title")) for mid in self.by_blueprint[bid]})
        info.extend(titles[:6])
        if titles:
            info.append("可用 /查任务 加任务名称查看门槛与奖励池。")
        if not info:
            info.append("当前数据未能匹配到可公开查询的解锁任务")
        info.append(f"材料与品质可发 /制造 {name}")
        return self.panel(self.title(name), [_section("蓝图来源", info)])

    def factions_matching(self, query):
        words = _norm(query).split()
        rows = [Choice("faction", name, self.title(name)) for name in self.factions
                if all(word in self.terms([name]) for word in words)]
        exact = [row for row in rows if _norm(row.key) == _norm(query) or _norm(self.display(row.key)) == _norm(query)]
        return exact or sorted(rows, key=lambda row: row.label)

    def reputation_panel(self, faction, current="", target=""):
        ladder = (self.factions[faction].get("reputation_ladder") or {}).get("standings") or []
        ladder = sorted((s for s in ladder if _number(s.get("min_reputation"))), key=lambda s:s["min_reputation"])

        def resolve(value):
            if re.fullmatch(r"-?\d{1,9}", value):
                return int(value)
            rank = re.fullmatch(r"(?:rank\s*)?(\d{1,2})\s*级", value, re.I)
            for entry in ladder:
                names = [entry.get("display_name"), entry.get("name")]
                if value and any(_norm(value) in (_norm(n), _norm(self.display(n))) for n in names if n):
                    return entry["min_reputation"]
                if rank and re.search(rf"Rank{int(rank[1])}$", entry.get("name") or "", re.I):
                    return entry["min_reputation"]
            return None

        start = resolve(current)
        end = resolve(target)
        steps = [f"{s['min_reputation']:,} 点　{self.title(s.get('display_name') or s.get('name'))}" for s in ladder]
        notes = []
        if (current and start is None) or (target and end is None):
            notes.append("未识别输入的等级。可按下面的等级名或声望点数重查。")
        elif start is not None and end is not None:
            notes.append(f"当前 {start:,} 点，目标 {end:,} 点，还需 {max(0,end-start):,} 点。")
        selected = []
        for mid, m in self.missions.items():
            gain = _scope_gain(m, faction)
            if gain <= 0:
                continue
            req = m.get("reputation_prerequisite") or {}
            same_gate = (req.get("faction") or _faction(m)) == faction
            floor = _gate(m).get("min_reputation") if same_gate else None
            ceiling = (req.get("max_standing") or m.get("max_standing") or {}).get("min_reputation")
            if start is not None and floor is not None and start < floor:
                continue
            # The upper bound is a standing, not the first point of that standing.
            if start is not None and same_gate and ceiling is not None:
                upper = next((s["min_reputation"] for s in ladder if s["min_reputation"] > ceiling), None)
                if upper is not None and start >= upper:
                    continue
            selected.append((-(gain), self.title(m.get("title")), floor))
        selected.sort(key=lambda x:(x[0], x[1], x[2] if x[2] is not None else float("-inf")))
        examples = []
        for neg, title, floor in selected:
            line = f"{title}　+{-neg:,} 点" + (f" · 门槛 {floor:,} 点" if _number(floor) else " · 本阵营门槛未收录")
            if line not in examples:
                examples.append(line)
            if len(examples) >= 5:
                break
        if examples:
            notes.append("下面按单次已记录的阵营声望增量列举。发 /查任务 加任务名，核对地点及前置条件。")
        else:
            notes.append("当前版本未收录符合条件且有明确阵营声望收益的任务。")
        return self.panel(self.title(faction), [_section("等级门槛",steps or ["该阵营的等级表尚未收录"]),
                                              _section("声望路线",notes + examples)])


def parse_rep(query):
    parts = re.fullmatch(r"(.*?)(?:\s+当前\s*([^\n]+?))?(?:\s+目标\s*([^\n]+))?", query.strip())
    faction, current, target = (v.strip() if v else "" for v in parts.groups())
    if not (current or target):
        match = re.fullmatch(r"(.+?)\s+(\d{1,2}级)", faction)
        if match:
            faction, target = match.groups()
    return faction, current, target


def get_book(svc, channel):
    from .production_data import load_catalog

    snapshot = load_catalog(svc, channel)
    local_db = svc.database() if channel == "LIVE" else None
    local_version = (local_db.meta().get("game_version") or "") if local_db else ""
    version = snapshot.get("version") if snapshot else local_version
    if not version or not re.search(rf"(?i)(?:^|[-.]){channel}(?:[.-]|$)", version):
        return None
    if local_version.casefold() != version.casefold():
        local_db = None
    loc = getattr(svc, "_loc", None)
    cache = getattr(svc,"_mission_books", {})
    hit = cache.get(channel)
    if hit and hit[0] is snapshot and hit[1] is local_db and hit[2] is loc:
        return hit[3]
    missions, blueprints = _snapshot(local_db.path) if local_db else ({},{})
    if snapshot:
        for target, key in ((missions, "missions"), (blueprints, "blueprints")):
            for uid, record in snapshot.get(key, {}).items():
                if uid not in target:
                    target[uid] = record
                else:
                    # List responses omit detail and may abbreviate nested faction records.
                    target[uid] = {**record, **target[uid]}
    book = MissionBook(version, missions, blueprints, loc)
    cache[channel] = (snapshot, local_db, loc, book)
    svc._mission_books = cache
    return book
