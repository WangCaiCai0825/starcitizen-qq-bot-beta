"""可识别的空间站和轨道任务设施。名称、状态和设施分别判断。"""

import re

from .search import normalize


STATION_STATUS_ZH = {"open": "对外运营", "restricted": "任务或限制进入",
                     "closed": "原有业务已停运", "unverified": "运营未核实"}
_GATE = re.compile(r"^(.+ Gateway) \(([^()]+)\)$", re.I)
_PYAM = re.compile(r"PYAM-(?:FARSTAT|SUPVISR|EXHANG)-\d+-\d+$", re.I)
_MINE = re.compile(r"Mining Base #[A-Z0-9]+-[A-Z0-9]+$", re.I)
_QV = re.compile(r"QV Breaker Station BRK-\d+$", re.I)
_REMOTE = re.compile(r"R(?:A|M)B-[A-Z]+$", re.I)
_HATHOR = re.compile(r"\S+ OLP$", re.I)
_FAMILIES = {"QV Extraction Station", "QV Logistics Station"}
_STATUS_ORDER = {"open": 0, "restricted": 1, "closed": 2, "unverified": 3}


def station_system(hit):
    if hit.uex and hit.uex.path:
        return hit.uex.path[0].removesuffix(" System")
    return (hit.wiki or {}).get("system", "").removesuffix(" System")


def station_wiki_names(u):
    """补充英文匹配键。星门括号是 UEX 所属星系，绝不可当作目的地星系。"""
    if u.resource != "space_stations":
        return ()
    gate = _GATE.fullmatch(u.name)
    if gate and u.path and normalize(gate[2]) == normalize(u.path[0]):
        return (gate[1],)
    if u.name == "Green Imperial Housing Exchange" and u.nickname.casefold() == "grim hex":
        return (u.nickname,)
    return ()


def station_pair_override(w, u):
    """只跨越有明确依据的类型或父级写法差异；仍须同名、同星系。"""
    if not u.path or normalize(u.path[0]) != normalize(w["system"].removesuffix(" System")):
        return None
    if normalize(u.name) != normalize(w["name"]):
        return None
    if u.resource == "space_stations":
        if u.name.startswith("PYAM-SUPVISR-") and w["type"] == "Asteroid_ValidQT":
            return "supervisor control station" in w["description"].lower()
        if u.name == "INS Jericho" and w["type"] == "Manmade":
            return ("MIC L1" in w["path"] and "microTech Lagrange Point 1" in u.path)
    if u.resource == "poi" and u.poitype == "Asteroid Field":
        if (_MINE.fullmatch(w["name"]) or _REMOTE.fullmatch(w["name"])) and w["type"] in ("Asteroid", "Asteroid_ValidQT"):
            return bool(re.search(r"(asteroid|mining) base", w["description"], flags=re.I))
    return None


def station_kind(hit):
    """站本体、军事站、遗址和任务站；不继承子标记或同名商店类别。"""
    w, u = hit.wiki, hit.uex
    if u and (u.decommissioned or u.live is False or u.resource == "terminals"):
        return None
    name = w["name"] if w else u.name if u else ""
    system = station_system(hit)
    desc = (w or {}).get("description", "").casefold()
    kind = (w or {}).get("type", "")
    if system == "Nyx":
        if name == "Levski" and (kind == "Manmade" or (u and u.resource == "cities")):
            return "小行星港口"
        if name in _FAMILIES and kind in ("Outpost", "Asteroid", "Asteroid_ValidQT"):
            return "同名任务站记录"
        if _QV.fullmatch(name) and kind == "Manmade":
            return "小行星碎岩站"
        if name == "Moraine Base" and "asteroid mining base" in desc:
            return "小行星采矿基地"
    if system == "Stanton":
        if name == "INS Jericho" and (kind == "Manmade" or (u and u.resource == "space_stations")):
            return "海军补给站"
        if kind == "Manmade":
            if name == "Security Post Kareah":
                return "轨道安保站"
            if name == "Covalex Shipping Hub Gundo":
                return "废弃货运站"
        if _HATHOR.fullmatch(name) and "orbital laser platform" in desc:
            return "轨道激光平台"
        if kind == "Asteroid" and _MINE.fullmatch(name) and "mining base" in desc:
            return "小行星采矿基地"
    if system == "Pyro":
        if _PYAM.fullmatch(name) and (w or (u and u.resource == "space_stations")):
            if "-EXHANG-" in name:
                return "轨道任务机库"
            if "-SUPVISR-" in name:
                return "轨道主管控制站"
            return "远程空间站"
        if kind in ("Asteroid", "Asteroid_ValidQT") and _REMOTE.fullmatch(name) and "base" in desc:
            return "小行星采矿基地" if name.startswith("RMB-") else "小行星远程基地"
    if u and u.resource == "space_stations" and u.live is True:
        return "星门中转站" if "Gateway" in u.name else "空间站"
    # 无 UEX 时，仍展示正文和地点类型都明确指向站点的 LIVE 星图记录。
    # 避免把历史 Cry-Astro、WIP、区域导航点、医院和站内商店识别为运营空间站。
    if kind in ("Manmade", "Manmade_VisibleOnInteraction"):
        if name.endswith(" Gateway") and "station" in desc:
            return "星门中转站"
        if name.startswith("People's Service Station ") and "service station" in desc:
            return "空间站"
        if re.match(r"(?:MIC|ARC|CRU|HUR)-L[1-5] ", name) and name.endswith(" Station"):
            return "空间站"
    return None


def station_status(hit):
    kind = station_kind(hit)
    if kind is None:
        return None
    if kind == "同名任务站记录":
        return "restricted"
    desc = (hit.wiki or {}).get("description", "").casefold().strip()
    if (desc.startswith("[ closed ]") or re.search(r"\b(?:decom{1,2}issioned|shuttered)\b", desc)
            or "no longer in service" in desc or "no longer in active operation" in desc
            or kind == "废弃货运站"):
        return "closed"
    if kind in ("海军补给站", "轨道安保站", "小行星采矿基地", "轨道任务机库",
                "轨道主管控制站", "小行星碎岩站", "轨道激光平台", "小行星远程基地"):
        return "restricted"
    if kind == "远程空间站":
        return "unverified"
    if hit.uex and hit.uex.live is True and (hit.wiki or hit.uex.terminal_facilities):
        return "open"
    return "unverified"


def station_family_note(hit):
    if station_kind(hit) != "同名任务站记录":
        return ""
    purpose = ("调查任务要求前往旧 QV 物流站的仓储设施取回走私活动的加密情报。"
               if hit.wiki["name"] == "QV Logistics Station" else
               "战术打击小组的救援任务会前往旧 QV 采掘站，搜救失踪的人民联盟飞行员。")
    return (purpose + "同名记录没有可独立核实的站点编号和位置，"
            "不能用其中一条记录推断某座站的营业状态或货运、精炼设施。")


def station_extra_sources(hit):
    kind = station_kind(hit)
    patch_notes = "https://robertsspaceindustries.com/en/comm-link/Patch-Notes/"
    if kind == "小行星碎岩站":
        return (("CIG 4.7 更新说明", patch_notes + "21070-Star-Citizen-Alpha-47"),
                ("CIG 碎岩站设计资料", "https://media.robertsspaceindustries.com/px8gxtb43pv4j/source.pdf"))
    if kind == "小行星港口":
        return (("CIG 列夫斯基地点介绍", "https://robertsspaceindustries.com/en/comm-link/spectrum-dispatch/14953-Observist-Dark-Levski-Nyx"),)
    if kind == "同名任务站记录" and hit.wiki["name"] == "QV Extraction Station":
        return (("CIG 4.8 更新说明", patch_notes + "21168-Star-Citizen-Alpha-48"),
                ("游戏任务目的地", "https://api.star-citizen.wiki/missions/tactical-strike-group-needed"))
    if kind == "同名任务站记录" and hit.wiki["name"] == "QV Logistics Station":
        return (("CIG 4.4 更新说明", patch_notes + "20899-Star-Citizen-Alpha-440"),
                ("游戏任务简报", "https://api.star-citizen.wiki/missions/retrieve-additional-smuggler-intel"))
    return ()


def _station_id(hit):
    kind = station_kind(hit)
    name = (hit.wiki or {}).get("name", hit.name)
    group = kind == "同名任务站记录" or _QV.fullmatch(name) or _MINE.fullmatch(name) or name == "Moraine Base"
    # 仅在同一星系内合并有明确编号的设施或共用显示名的任务组。
    # 未知站即使同名，同一星系也可能有多个不同站址。
    return station_system(hit), kind, name.casefold(), "" if group else hit.key


def _representative_order(hit):
    w = hit.wiki or {}
    return (not bool(hit.uex and w), bool(w.get("hide_in_world")), bool(w.get("hide_in_starmap")), hit.key)


def station_catalog(index):
    """一张卡对应一个可识别的站名。同名无定位的任务记录合并说明。"""
    groups = {}
    for hit in index.hits:
        if station_kind(hit):
            key = _station_id(hit)
            if key not in groups or _representative_order(hit) < _representative_order(groups[key]):
                groups[key] = hit
    return sorted(groups.values(), key=lambda h: (station_system(h), _STATUS_ORDER[station_status(h)],
                                                   h.title.casefold(), h.key))


def station_record_count(index, hit):
    identity = _station_id(hit)
    if identity[-1]:
        return 1
    name = identity[2]
    return sum(h.name.casefold() == name and _station_id(h) == identity for h in index.hits)
