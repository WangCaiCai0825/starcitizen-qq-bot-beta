from datetime import datetime

import pytest

from scdata.beacons import (
    CLOSED,
    FULL,
    OPEN,
    BeaconError,
    BeaconRequest,
    BeaconStore,
    Member,
    parse_request,
    TZ,
    parse_start,
    when_text,
)

CAPTAIN = Member("1", "舰长")
MING = Member("2", "小明")
HONG = Member("3", "小红")
GANG = Member("4", "小刚")
NOW = datetime(2026, 10, 26, 15, 0, tzinfo=TZ)  # 北京时间周一下午三点


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("采矿 3 Daymar 缺两个打手", BeaconRequest("采矿", 3, "Daymar 缺两个打手")),
        ("挖矿 2人", BeaconRequest("采矿", 2, "")),
        ("PVP 打 Pyro 海盗", BeaconRequest("战斗", None, "打 Pyro 海盗")),
        ("今晚一起去看看新版本", BeaconRequest("其他", None, "今晚一起去看看新版本")),
        ("护航 99", BeaconRequest("护航", 50, "")),
        ("运货 0", BeaconRequest("运货", 1, "")),
    ],
)
def test_parse_request(text, expected):
    assert parse_request(text, NOW) == expected


@pytest.mark.parametrize(
    ("text", "start", "rest"),
    [
        ("今晚21:00 Daymar", datetime(2026, 10, 26, 21, 0), "Daymar"),
        ("今晚9点", datetime(2026, 10, 26, 21, 0), ""),
        ("明天晚上8点半 打赏金", datetime(2026, 10, 27, 20, 30), "打赏金"),
        ("20:15", datetime(2026, 10, 26, 20, 15), ""),
        ("9:00 早点上", datetime(2026, 10, 27, 9, 0), "早点上"),  # 今天 9 点已经过了，算明天
        ("下午4点", datetime(2026, 10, 26, 16, 0), ""),
        ("30分钟后", datetime(2026, 10, 26, 15, 30), ""),
        ("1小时后 开打", datetime(2026, 10, 26, 16, 0), "开打"),
        ("缺两个打手", None, "缺两个打手"),
        ("北京时间10月31日晚上9:30分 缺队友", datetime(2026, 10, 31, 21, 30), "缺队友"),
        ("10.31 21:00", datetime(2026, 10, 31, 21, 0), ""),
        ("31号晚上9点", datetime(2026, 10, 31, 21, 0), ""),
        ("周六晚上8点", datetime(2026, 10, 31, 20, 0), ""),
        ("下周日 15:00", datetime(2026, 11, 8, 15, 0), ""),
        ("1月2日 20:00", datetime(2027, 1, 2, 20, 0), ""),  # 今年已经过了的日期算明年
        ("4.10版本 测试", None, "4.10版本 测试"),  # 版本号不当日期
    ],
)
def test_parse_start(text, start, rest):
    ts, left = parse_start(text, NOW)
    assert (datetime.fromtimestamp(ts, TZ).replace(tzinfo=None) if ts else None) == start and left == rest


def test_request_with_time_before_size():
    r = parse_request("采矿 今晚9点 3 Daymar", NOW)
    assert (r.kind, r.size, r.note) == ("采矿", 3, "Daymar")
    assert datetime.fromtimestamp(r.start_at, TZ).replace(tzinfo=None) == datetime(2026, 10, 26, 21, 0)
    assert when_text(r.start_at, NOW) == "今天 21:00"


@pytest.fixture
def store(tmp_path) -> BeaconStore:
    s = BeaconStore(tmp_path / "fleet.db")
    yield s
    s.close()


def test_full_then_waitlist_then_promote(store: BeaconStore):
    b = store.create("g1", CAPTAIN, BeaconRequest("采矿", 2, ""))
    assert b.status == OPEN
    r = store.join(b, MING)
    assert not r.just_filled and r.beacon.status == OPEN
    r = store.join(r.beacon, HONG)
    assert r.just_filled and r.beacon.status == FULL

    # 满员后报名进候补
    r = store.join(r.beacon, GANG)
    assert r.waitlisted and [m.name for m in r.beacon.waitlist] == ["小刚"] and r.beacon.waiting_position("4") == 1
    with pytest.raises(BeaconError, match="候补"):
        store.join(r.beacon, GANG)

    # 正式队员退出：候补第一位转正，依然满员
    left = store.leave(r.beacon, MING.user_id)
    assert left.promoted == GANG and left.beacon.status == FULL
    assert [m.name for m in left.beacon.members] == ["小红", "小刚"] and left.beacon.waitlist == []

    # 没人候补时退出：重新开放报名
    left = store.leave(left.beacon, HONG.user_id)
    assert left.promoted is None and left.beacon.status == OPEN


def test_leave_from_waitlist(store: BeaconStore):
    b = store.create("g1", CAPTAIN, BeaconRequest("采矿", 1, ""))
    b = store.join(b, MING).beacon
    b = store.join(b, HONG).beacon
    left = store.leave(b, HONG.user_id)
    assert left.promoted is None and left.beacon.waitlist == [] and left.beacon.status == FULL


def test_join_rules(store: BeaconStore):
    b = store.create("g1", CAPTAIN, BeaconRequest("护航", None, ""))
    with pytest.raises(BeaconError, match="发起人"):
        store.join(b, CAPTAIN)
    b = store.join(b, MING).beacon
    with pytest.raises(BeaconError, match="已经在"):
        store.join(b, MING)
    with pytest.raises(BeaconError, match="不在"):
        store.leave(b, HONG.user_id)


def test_resolve_by_group(store: BeaconStore):
    with pytest.raises(BeaconError, match="没有进行中"):
        store.resolve("g1", None)
    first = store.create("g1", CAPTAIN, BeaconRequest("采矿", 2, ""))
    other_group = store.create("g2", CAPTAIN, BeaconRequest("采矿", 2, ""))

    assert store.resolve("g1", None).id == first.id
    with pytest.raises(BeaconError, match="没有编号"):
        store.resolve("g1", other_group.id)

    second = store.create("g1", MING, BeaconRequest("运货", None, ""))
    with pytest.raises(BeaconError, match="多个集结"):
        store.resolve("g1", None)
    assert store.resolve("g1", second.id).id == second.id

    store.close_beacon(second)
    assert store.get(second.id).status == CLOSED
    with pytest.raises(BeaconError, match="已经结束"):
        store.resolve("g1", second.id)


def test_reminders_fire_once_ten_minutes_before(store: BeaconStore):
    start = 100_000.0
    b = store.create("g1", CAPTAIN, BeaconRequest("采矿", 2, "", start_at=start), now=start - 3600)
    soon = store.create("g1", MING, BeaconRequest("运货", 2, "", start_at=start), now=start - 300)
    assert not b.reminded and soon.reminded  # 离开始不到 10 分钟才发起的，不再提醒
    assert store.due_reminders(now=start - 1200) == []
    assert [x.id for x in store.due_reminders(now=start - 590)] == [b.id]
    assert store.due_reminders(now=start - 500) == []
    # 机器人没开、错过太久的提醒只标记不发
    late = store.create("g1", CAPTAIN, BeaconRequest("采矿", 2, "", start_at=start), now=start - 3600)
    assert store.due_reminders(now=start + 3600) == [] and store.get(late.id).reminded


def test_no_auto_expiry(store: BeaconStore):
    b = store.create("g1", CAPTAIN, BeaconRequest("采矿", 2, ""), now=0)
    assert store.get(b.id).status == OPEN and store.active_in_group("g1")


def test_survives_reopen_and_migrates_old_db(tmp_path):
    import sqlite3

    path = tmp_path / "fleet.db"
    # 老版本的表：没有 start_at / reminded / waitlist 列
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE beacons (id INTEGER PRIMARY KEY AUTOINCREMENT, group_id TEXT NOT NULL, kind TEXT NOT NULL,
            size INTEGER, note TEXT NOT NULL, creator_id TEXT NOT NULL, creator_name TEXT NOT NULL,
            created_at REAL NOT NULL, expires_at REAL NOT NULL, status TEXT NOT NULL);
        CREATE TABLE beacon_members (beacon_id INTEGER NOT NULL, user_id TEXT NOT NULL, name TEXT NOT NULL,
            joined_at REAL NOT NULL, PRIMARY KEY (beacon_id, user_id));
        INSERT INTO beacons VALUES (1, 'g1', '采矿', 3, 'x', '1', '舰长', 0, 10, 'open');
        INSERT INTO beacon_members VALUES (1, '2', '小明', 1);
    """)
    db.close()
    s = BeaconStore(path)
    old = s.get(1)
    assert old.start_at is None and [m.name for m in old.members] == ["小明"] and old.waitlist == []
    b = s.join(s.create("g1", CAPTAIN, BeaconRequest("采矿", 3, "y")), HONG).beacon
    s.close()

    s = BeaconStore(path)
    again = s.get(b.id)
    assert again is not None and [m.name for m in again.members] == ["小红"]
    s.close()


def test_custom_kind_and_beijing_display():
    r = parse_request("战术打击群 15 北京时间10月31日晚上9:30分 缺队友", NOW)
    assert (r.kind, r.size, r.note) == ("战术打击群", 15, "缺队友")
    assert when_text(r.start_at, NOW) == "10-31（周六） 21:30"
    # 电脑在美东也一样：显示按北京时间
    from datetime import timezone, timedelta

    eastern = NOW.astimezone(timezone(timedelta(hours=-4)))
    assert when_text(r.start_at, eastern) == "10-31（周六） 21:30"
