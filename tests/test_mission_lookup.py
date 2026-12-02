from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from scdata.mission_lookup import MissionBook, parse_rep


@pytest.fixture
def book():
    faction = {"name":"InterSec","reputation_ladder":{"standings":[
        {"display_name":"Neutral","name":"Neutral_Rank0","min_reputation":0},
        {"display_name":"Contractor","name":"Allied_Rank1","min_reputation":2200},
        {"display_name":"Senior","name":"Allied_Rank2","min_reputation":5800},
    ]}}
    bp = {"uuid":"b","output_name":"Omnisky III","unlocking_missions":[{"web_url":"https://example.invalid/missions/m1"}]}
    data = {"uuid":"m1","title":"Strike","debug_name":"Strike_Nyx_A","mission_giver":"InterSec","faction":faction,
            "min_standing":{"name":"Contractor","min_reputation":2200},
            "reputation_gained":[{"scope":"FactionReputation","amount":150,"faction":"InterSec"}],
            "blueprints":[{"drop_chance_percent":100,"items":[{"name":"Omnisky III","blueprint_link":"https://example.invalid/b"},
                                                               {"name":"Other","blueprint_link":"https://example.invalid/b2"}]}]}
    return MissionBook("4.10-LIVE.1",{"m1":data,"m2":dict(data,uuid="m2",released=False),
            "m3":dict(data,game_version="5.0-PTU.3")},{"b":bp,"b2":{"output_name":"Other"},"default":{"output_name":"Standard","is_available_by_default":True}})


def body(panel):
    return "\n".join(p for s in panel["sections"] for p in s["paragraphs"])


def test_mission_and_blueprint_reverse_lookup(book):
    for q in ["尼克斯 蓝图","InterSec","Strike","蓝图 Omnisky III","尼克斯 蓝图 Other"]:
        assert [c.key for c in book.match(q)] == ["m1"]
    assert not book.match("派罗 蓝图")
    assert book.match("蓝图 Standard")[0].kind == "blueprint"
    assert "默认可用" in body(book.blueprint_panel("default"))
    p = book.mission_panel("m1")
    assert p["subtitle"] == "4.10-LIVE.1" and "scmdb.net/?g=m1" in p["source"]
    assert "奖励池" in body(p) and "触发率 100%" in body(p) and "Omnisky III" in body(p)
    assert "2,200 点" in body(p)


def test_rep_progress_gates_and_unknown_rank(book):
    assert book.factions_matching("inter")[0].key == "InterSec"
    assert parse_rep("InterSec 当前2200 目标Senior") == ("InterSec","2200","Senior")
    assert parse_rep("InterSec 2级") == ("InterSec","","2级")
    p = body(book.reputation_panel("InterSec","2200","2级"))
    assert "3,600" in p and "Strike" in p and "+150" in p
    assert "Strike" not in body(book.reputation_panel("InterSec","0","5800"))
    assert "未识别" in body(book.reputation_panel("InterSec","","未知等级"))


@pytest.mark.parametrize("query,expected", [
    ("PTU 派罗 蓝图 第2页",("PTU","派罗 蓝图",2)),
    ("InterSec Defense Solutions",("LIVE","InterSec Defense Solutions",1)),
])
def test_command_channels_and_pagination(query,expected):
    from src.plugins.sc_query.mission_lookup import parse_request
    assert parse_request(query) == expected
    with pytest.raises(ValueError):
        parse_request("LIVE Pyro PTU")


async def test_command_unavailable_ptu_cannot_mix_live(monkeypatch):
    from src.plugins.sc_query import mission_lookup as plugin

    class End(Exception):
        pass
    seen=[]
    monkeypatch.setattr(plugin,"get_service",lambda:object())
    monkeypatch.setattr(plugin,"get_book",lambda svc,channel:seen.append(channel))
    matcher=SimpleNamespace(finish=AsyncMock(side_effect=End))
    with pytest.raises(End):
        await plugin._query(matcher,object(),"PTU 派罗 蓝图")
    assert seen == ["PTU"] and "PTU 尚无" in matcher.finish.await_args.args[0]
