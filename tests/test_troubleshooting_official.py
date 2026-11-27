from types import SimpleNamespace

import pytest
from nonebot.adapters.qq import Bot, MessageSegment
from nonebot.adapters.qq.config import BotInfo
from nonebot.adapters.qq.exception import NetworkError

from test_qq_official import qq_group_event


async def test_troubleshooting_ignores_onebot(app):
    from nonebot.adapters.onebot.v11 import Bot as OneBot
    from test_plugins import group_message

    from src.plugins.sc_query.troubleshooting import troubleshoot_cmd

    event = group_message("/排障 30000")
    async with app.test_matcher(troubleshoot_cmd) as ctx:
        bot = ctx.create_bot(base=OneBot)
        ctx.receive_event(bot, event)
        ctx.should_not_pass_rule(troubleshoot_cmd)


@pytest.mark.parametrize("mode", ["picture", "upload_error", "missing", "choices"])
async def test_official_troubleshooting_reply(app, tmp_path, monkeypatch, mode):
    from src.plugins.sc_query import troubleshooting as command

    row = {
        "id": "SC-500", "codes": ["30000", "30k"], "context": "超时",
        "meaning": "连接已断开。", "action": "先查服务状态。", "next": "",
        "evidence": "RSI 知识库",
    }
    selection = mode == "choices"
    expected_query = "30005" if selection else "30000"
    hint = "同码还有其他场景，可用相同命令加序号查看。"

    def resolve(query):
        assert query == expected_query
        return SimpleNamespace(entry=None if selection else row, text=hint)

    monkeypatch.setattr(command, "load_catalog", lambda: SimpleNamespace(resolve=resolve))
    monkeypatch.setattr(command, "CARD_DIR", tmp_path)
    image = b"test-jpeg"
    if mode != "missing":
        (tmp_path / "SC-500.jpg").write_bytes(image)
    event = qq_group_event(" /排障 " + expected_query)
    async with app.test_matcher(command.troubleshoot_cmd) as ctx:
        bot = ctx.create_bot(base=Bot, bot_info=BotInfo(id="test", secret=""))
        ctx.receive_event(bot, event)
        if mode in {"picture", "upload_error"}:
            error = NetworkError("upload failed") if mode == "upload_error" else None
            ctx.should_call_send(event, MessageSegment.file_image(image), exception=error)
        if mode in {"upload_error", "missing"}:
            ctx.should_call_send(event, "30000 / 30k · 超时\n连接已断开。\n先查服务状态。\nRSI 知识库\n" + hint)
        else:
            ctx.should_call_send(event, hint)
