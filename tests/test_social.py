import time

import pytest
from nonebot.adapters.onebot.v11 import Bot, GroupDecreaseNoticeEvent, GroupIncreaseNoticeEvent, GroupMessageEvent, Message, MessageSegment
from nonebot.adapters.onebot.v11.event import Sender
from nonebug import App


def card(mood: str, title: str) -> Message:
    return Message(MessageSegment.image(f"SAY:{mood}:{title}".encode()))


@pytest.fixture(autouse=True)
def fake_cards(monkeypatch: pytest.MonkeyPatch):
    from src.plugins import sc_social

    async def say_card(mood, title, lines=None, items=None, hint=None) -> bytes:
        return f"SAY:{mood}:{title}".encode()

    monkeypatch.setattr(sc_social, "say_card", say_card)
    sc_social._last_reply.clear()


FLEET = 910123001  # data/social.yaml 里的舰队群
OTHER = 20001


def increase(user_id: int = 10001, group_id: int = FLEET) -> GroupIncreaseNoticeEvent:
    return GroupIncreaseNoticeEvent(
        time=int(time.time()), self_id=999, post_type="notice", notice_type="group_increase",
        sub_type="approve", group_id=group_id, operator_id=0, user_id=user_id,
    )


def decrease(user_id: int = 10001, group_id: int = FLEET) -> GroupDecreaseNoticeEvent:
    return GroupDecreaseNoticeEvent(
        time=int(time.time()), self_id=999, post_type="notice", notice_type="group_decrease",
        sub_type="leave", group_id=group_id, operator_id=user_id, user_id=user_id,
    )


def message(text: str, message_id: int = 1, user_id: int = 10001) -> GroupMessageEvent:
    return GroupMessageEvent(
        time=int(time.time()), self_id=999, post_type="message", sub_type="normal", user_id=user_id,
        message_type="group", message_id=message_id, message=Message(text), original_message=Message(text),
        raw_message=text, font=0, sender=Sender(user_id=user_id, nickname="小明", card="小明", role="member"),
        to_me=False, group_id=20001,
    )


async def test_welcome_mentions_newcomer(app: App, welcome_enabled):
    from src.plugins.sc_social import welcome

    async with app.test_matcher(welcome) as ctx:
        bot = ctx.create_bot(base=Bot, self_id="999")
        event = increase()
        ctx.receive_event(bot, event)
        ctx.should_call_api("get_group_member_info", {"group_id": FLEET, "user_id": 10001, "no_cache": True},
                            result={"card": "", "nickname": "新人"})
        ctx.should_call_send(event, MessageSegment.at(10001) + card("welcome", "欢迎 新人 加入黑海岸驻斯坦顿分部！"), result=None)
        ctx.should_finished(welcome)


async def test_welcome_in_ordinary_group_uses_group_name(app: App, welcome_enabled):
    from src.plugins.sc_social import welcome

    async with app.test_matcher(welcome) as ctx:
        bot = ctx.create_bot(base=Bot, self_id="999")
        event = increase(group_id=OTHER)
        ctx.receive_event(bot, event)
        ctx.should_call_api("get_group_member_info", {"group_id": OTHER, "user_id": 10001, "no_cache": True},
                            result={"card": "小白", "nickname": "新人"})
        ctx.should_call_api("get_group_info", {"group_id": OTHER}, result={"group_name": "示例大群"})
        ctx.should_call_send(event, MessageSegment.at(10001) + card("welcome", "欢迎 小白 加入示例大群！"), result=None)
        ctx.should_finished(welcome)


async def test_bot_joining_is_not_welcomed(app: App, welcome_enabled):
    from src.plugins.sc_social import welcome

    async with app.test_matcher(welcome) as ctx:
        bot = ctx.create_bot(base=Bot, self_id="999")
        ctx.receive_event(bot, increase(user_id=999))
        ctx.should_finished(welcome)


@pytest.mark.parametrize("group_id", [FLEET, OTHER])
async def test_farewell_silent_by_default(app: App, group_id: int):
    from src.plugins.sc_social import farewell

    async with app.test_matcher(farewell) as ctx:
        bot = ctx.create_bot(base=Bot, self_id="999")
        ctx.receive_event(bot, decrease(group_id=group_id))
        ctx.should_finished(farewell)


async def test_farewell_o7(app: App, farewell_enabled):
    from src.plugins.sc_social import farewell

    async with app.test_matcher(farewell) as ctx:
        bot = ctx.create_bot(base=Bot, self_id="999")
        event = decrease()
        ctx.receive_event(bot, event)
        ctx.should_call_api("get_stranger_info", {"user_id": 10001}, result={"nickname": "老兵"})
        ctx.should_call_send(event, card("o7", "o7，老兵 离开了舰队"), result=None)
        ctx.should_finished(farewell)


async def test_farewell_in_ordinary_group(app: App, farewell_enabled):
    from src.plugins.sc_social import farewell

    async with app.test_matcher(farewell) as ctx:
        bot = ctx.create_bot(base=Bot, self_id="999")
        event = decrease(group_id=OTHER)
        ctx.receive_event(bot, event)
        ctx.should_call_api("get_stranger_info", {"user_id": 10001}, result={"nickname": "老兵"})
        ctx.should_call_send(event, card("o7", "o7，老兵 离开了群聊"), result=None)
        ctx.should_finished(farewell)


async def test_keyword_reply_with_cooldown(app: App):
    from src.plugins.sc_social import meme

    async with app.test_matcher(meme) as ctx:
        bot = ctx.create_bot(base=Bot, self_id="999")
        first = message("30K")
        ctx.receive_event(bot, first)
        ctx.should_call_send(first, card("30k", "又 30K 了……"), result=None)
        ctx.should_finished(meme)
        # 同一个人冷却时间内再发不回复
        again = message("30k", message_id=2)
        ctx.receive_event(bot, again)
        ctx.should_finished(meme)
        # 别的群友接着发照样回复（接龙 o7）
        other = message("30k", message_id=4, user_id=10002)
        ctx.receive_event(bot, other)
        ctx.should_call_send(other, card("30k", "又 30K 了……"), result=None)
        ctx.should_finished(meme)
        # 不是整条消息就是梗词的不触发
        ctx.receive_event(bot, message("今天又30k了好烦", message_id=3))
        ctx.should_not_pass_rule(meme)




def test_titles_by_group_and_role():
    from src.plugins.sc_social import _fill, titles

    assert titles(OTHER) == {"title": "公民", "everyone": "各位公民"}
    assert titles(FLEET, "member") == {"title": "舰队成员", "everyone": "各位舰队成员"}
    assert titles(FLEET, "admin") == {"title": "舰队成员", "everyone": "各位舰队成员"}
    # 舰队群群主发 o7：向舰团长致敬
    assert _fill("向{everyone}致敬", **titles(FLEET, "owner")) == "向舰团长致敬"
    # 普通群群主还是公民
    assert _fill("一路顺风，{title}", **titles(OTHER, "owner")) == "一路顺风，公民"
    assert _fill("愿星光照亮你的航路，{title}", **titles(FLEET)) == "愿星光照亮你的航路，舰队成员"


async def test_welcome_uses_group_specific_text(app: App, monkeypatch: pytest.MonkeyPatch, welcome_enabled):
    from src.plugins import sc_social

    big = 910123002  # 示例大群：social.yaml 里写了专用欢迎词
    texts = []

    async def say_card(mood, title, lines=None, items=None, hint=None) -> bytes:
        texts.append((title, list(lines or [])))
        return f"SAY:{mood}:{title}".encode()

    monkeypatch.setattr(sc_social, "say_card", say_card)
    async with app.test_matcher(sc_social.welcome) as ctx:
        bot = ctx.create_bot(base=Bot, self_id="999")
        event = increase(group_id=big)
        ctx.receive_event(bot, event)
        ctx.should_call_api("get_group_member_info", {"group_id": big, "user_id": 10001, "no_cache": True},
                            result={"card": "", "nickname": "新人"})
        ctx.should_call_send(event, MessageSegment.at(10001) + card("welcome", "欢迎 新人 加入示例大群！"), result=None)
        ctx.should_finished(sc_social.welcome)
    assert texts[0][1][:2] == ["请阅读置顶群公告，并将群ID改为公民ID以避免误清", "群KOOK：93012301"]


def test_official_bot_member_texts(welcome_enabled, farewell_enabled):
    from src.plugins.sc_social import official_texts

    assert official_texts("welcome", FLEET)[0] == "欢迎 新舰队成员 加入黑海岸驻斯坦顿分部！"
    title, lines = official_texts("welcome", 910123002)
    assert title == "欢迎 新公民 加入示例大群！" and lines[1] == "群KOOK：93012301"
    assert official_texts("welcome", None)[0] == "欢迎 新公民 加入本群！"  # 对照表里没有的群
    assert official_texts("farewell", FLEET) == ("o7，一位舰队成员 离开了舰队", ["愿星光照亮你的航路，舰队成员"])


class _FakeQQBot:
    def __init__(self, fail_passive: bool = False):
        self.sent: list[dict] = []
        self.fail_passive = fail_passive

    async def send_to_group(self, **kwargs):
        if kwargs.get("event_id") and self.fail_passive:
            raise RuntimeError("event expired")
        self.sent.append(kwargs)


async def test_official_bot_welcomes_only_when_napcat_is_offline(monkeypatch: pytest.MonkeyPatch, welcome_enabled, farewell_enabled):
    from types import SimpleNamespace as NS

    from scdata import brand
    from src.plugins import sc_social

    openid = next(k for k, v in brand.official_groups().items() if v == FLEET)
    event = NS(group_openid=openid, member_openid="M1", event_id="EV1")
    online = {"v": True}

    async def napcat_online():
        return online["v"]

    monkeypatch.setattr(sc_social, "napcat_online", napcat_online)
    bot = _FakeQQBot()
    await sc_social._official_member_card("welcome", "welcome", bot, event)
    assert bot.sent == []  # 小号在线，小号发

    online["v"] = False
    await sc_social._official_member_card("welcome", "welcome", bot, event)
    assert len(bot.sent) == 1 and bot.sent[0]["event_id"] == "EV1" and bot.sent[0]["group_openid"] == openid

    bot = _FakeQQBot(fail_passive=True)  # 被动回复不行就主动发
    await sc_social._official_member_card("farewell", "o7", bot, event)
    assert len(bot.sent) == 1 and "event_id" not in bot.sent[0]

    bot = _FakeQQBot()  # 对照表里没有的群（小号不在那个群），官方机器人直接发
    online["v"] = True
    await sc_social._official_member_card("welcome", "welcome", bot, NS(group_openid="UNKNOWN", event_id="E2"))
    assert len(bot.sent) == 1


def test_social_config_selects_private_override_when_present(tmp_path):
    from scdata.brand import social_config_path

    assert social_config_path(tmp_path) == tmp_path / "social.yaml"
    override = tmp_path / "social.local.yaml"
    override.write_text("official_groups: {}", encoding="utf-8")
    assert social_config_path(tmp_path) == override
