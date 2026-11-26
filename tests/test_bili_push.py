import pytest


def test_first_run_only_records_then_pushes_new_oldest_first():
    from src.plugins.sc_bili import new_videos

    state = {}
    assert new_videos(state, 42, [{"bvid": "B2"}, {"bvid": "B1"}]) == []  # 第一次只记下来
    assert new_videos(state, 42, [{"bvid": "B2"}, {"bvid": "B1"}]) == []
    fresh = new_videos(state, 42, [{"bvid": "B4"}, {"bvid": "B3"}, {"bvid": "B2"}])
    assert [v["bvid"] for v in fresh] == ["B3", "B4"]
    assert new_videos(state, 42, [{"bvid": "B4"}, {"bvid": "B3"}]) == []
    # 换了 UID：重新只记录
    assert new_videos(state, 7, [{"bvid": "X1"}]) == []


def test_comment_depends_on_group():
    from src.plugins.sc_bili import push_comment

    assert "舰团长" in push_comment(100000001) and "舰团长" not in push_comment(100000002)


async def test_check_pushes_card_to_every_group(monkeypatch: pytest.MonkeyPatch, tmp_path):
    from nonebot.adapters.onebot.v11 import Bot

    from src.plugins import sc_bili as bili_push

    monkeypatch.setattr(bili_push, "STATE_FILE", tmp_path / "push.json")
    monkeypatch.setattr(bili_push.config, "sc_bili_push_uid", 42)
    monkeypatch.setattr(bili_push.config, "sc_bili_push_groups", [1, 2])
    uploads = [[{"bvid": "B1"}], [{"bvid": "B2"}, {"bvid": "B1"}]]

    class FakeBili:
        async def uploads(self, mid, count=5):
            return uploads.pop(0)

        async def video(self, bvid, record=True):
            return {"bvid": bvid, "title": "新视频", "url": f"https://b23.tv/{bvid}"}

    sent = []

    class FakeBot(Bot):
        def __init__(self):
            pass

        async def send_group_msg(self, **kwargs):
            sent.append(kwargs)

    async def card(svc, video, comment=""):
        return f"CARD:{video['bvid']}:{comment}".encode()

    monkeypatch.setattr(bili_push, "get_bili", lambda: FakeBili())
    import nonebot

    fake = FakeBot()
    monkeypatch.setattr(bili_push, "get_bots", lambda: {"x": fake})
    monkeypatch.setattr(nonebot, "get_bots", lambda: {"x": fake})
    monkeypatch.setattr(bili_push, "bili_card", card)
    monkeypatch.setattr(bili_push, "get_service", lambda: None)
    assert await bili_push.check_uploads() == 0  # 第一次只记录
    assert await bili_push.check_uploads() == 1
    assert [s["group_id"] for s in sent] == [1, 2]
