from datetime import datetime
from types import SimpleNamespace

import pytest

from scdata.beacons import (
    CLOSED,
    EXPIRED,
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
        ("2月29日 21:00", datetime(2028, 2, 29, 21, 0), ""),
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


def test_next_monday_from_weekend():
    saturday = datetime(2026, 11, 28, 16, tzinfo=TZ)
    start, _ = parse_start("下周一 21:00", saturday)
    assert datetime.fromtimestamp(start, TZ) == datetime(2026, 11, 30, 21, tzinfo=TZ)


@pytest.mark.parametrize("invalid", ["2月31日 21:00", "32号 20:00", "明天25:10"])
def test_invalid_schedule_is_not_used_as_today_or_an_unscheduled_rally(invalid):
    assert parse_start(invalid, NOW) == (None, invalid)
    with pytest.raises(BeaconError, match="日期或时间无效"):
        parse_request(f"采矿 3 {invalid}", NOW)


@pytest.fixture
def store(tmp_path) -> BeaconStore:
    s = BeaconStore(tmp_path / "fleet.db")
    yield s
    s.close()


@pytest.fixture
def set_clock(monkeypatch):
    def set_time(timestamp):
        monkeypatch.setattr("scdata.beacons.time", SimpleNamespace(time=lambda: timestamp))

    return set_time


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
    with pytest.raises(BeaconError, match="队长"):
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


def test_reminders_fire_once_ten_minutes_before(store: BeaconStore, set_clock):
    start = 100_000.0
    set_clock(start - 3600)
    b = store.create("g1", CAPTAIN, BeaconRequest("采矿", 2, "", start_at=start), now=start - 3600)
    soon = store.create("g1", MING, BeaconRequest("运货", 2, "", start_at=start), now=start - 300)
    assert not b.reminded and soon.reminded  # 离开始不到 10 分钟才发起的，不再提醒
    assert store.due_reminders(now=start - 1200) == []
    assert [x.id for x in store.due_reminders(now=start - 590)] == [b.id]
    assert store.due_reminders(now=start - 500) == []
    # 机器人没开、错过太久的提醒只标记不发
    late = store.create("g1", CAPTAIN, BeaconRequest("采矿", 2, "", start_at=start), now=start - 3600)
    assert store.due_reminders(now=start + 3600) == [] and store.get(late.id).reminded


def test_expiry_boundary_for_open_full_closed_and_unscheduled(store: BeaconStore, set_clock):
    start = NOW.timestamp()
    set_clock(start - 24 * 3600)
    rally = BeaconRequest("采矿", 1, "", start_at=start)
    open_team = store.create("g1", CAPTAIN, rally)
    full_team = store.join(store.create("g2", CAPTAIN, rally), MING).beacon
    closed = store.close_beacon(store.create("g1", CAPTAIN, rally))
    unscheduled = store.create("g1", CAPTAIN, BeaconRequest("护航", 2, ""))

    set_clock(start + 5 * 3600 - 1)
    assert store.expire_due() == 0
    assert store.get(open_team.id).status == OPEN and store.get(full_team.id).status == FULL
    set_clock(start + 5 * 3600)
    assert store.expire_due() == 2
    assert store.expire_due() == 0
    assert store.get(open_team.id).status == store.get(full_team.id).status == EXPIRED
    assert store.get(closed.id).status == CLOSED
    assert store.all_active() == store.active_in_group("g1") == [unscheduled]
    assert store.active_in_group("g2") == []


def test_retime_or_cancel_changes_deadline_but_handoff_does_not(store: BeaconStore, set_clock):
    start = NOW.timestamp()
    set_clock(start - 3600)
    rally = BeaconRequest("护航", 3, "", start_at=start)
    moved = store.create("g", CAPTAIN, rally)
    cancelled = store.create("g", CAPTAIN, rally)
    handoff = store.join(store.create("g", CAPTAIN, rally), MING).beacon
    set_clock(start + 4 * 3600)
    store.set_start(moved, start + 6 * 3600)
    store.set_start(cancelled, None)
    store.transfer_and_leave(handoff, CAPTAIN.user_id, 2)

    set_clock(start + 5 * 3600)
    assert store.get(handoff.id).status == EXPIRED
    assert store.get(handoff.id).creator == MING
    assert store.get(moved.id).status == store.get(cancelled.id).status == OPEN
    set_clock(start + 11 * 3600)
    assert store.get(moved.id).status == EXPIRED
    assert store.active_in_group("g") == [store.get(cancelled.id)]


def test_stale_roster_cannot_accept_registrations_after_deadline(store: BeaconStore, set_clock):
    start = NOW.timestamp()
    set_clock(start - 3600)
    snapshot = store.create("g", CAPTAIN, BeaconRequest("护航", 2, "", start_at=start))
    set_clock(start + 5 * 3600)
    with pytest.raises(BeaconError):
        store.join(snapshot, MING)
    with pytest.raises(BeaconError):
        store.set_start(snapshot, None)
    assert store.get(snapshot.id).status == EXPIRED
    assert store.get(snapshot.id).members == []
    assert store.due_reminders() == []
    with pytest.raises(BeaconError):
        store.resolve("g", snapshot.id)


def test_default_group_selection_ignores_overdue_rally_before_next_timer(store: BeaconStore, set_clock):
    start = NOW.timestamp()
    set_clock(start - 3600)
    store.create("g", CAPTAIN, BeaconRequest("采矿", 2, "", start_at=start))
    next_rally = store.create("g", CAPTAIN, BeaconRequest("护航", 2, "", start_at=start + 12 * 3600))
    set_clock(start + 5 * 3600)
    assert store.resolve("g", None) == next_rally


def test_restart_with_overdue_unreminded_rally(tmp_path, set_clock):
    start = NOW.timestamp()
    path = tmp_path / "fleet.db"
    set_clock(start - 3600)
    first = BeaconStore(path)
    try:
        rally = first.create("g1", CAPTAIN, BeaconRequest("运货", 2, "", start_at=start))
        assert not rally.reminded
    finally:
        first.close()

    set_clock(start + 24 * 3600)
    reopened = BeaconStore(path)
    try:
        assert reopened.due_reminders() == []
        assert reopened.active_in_group("g1") == []
        assert reopened.get(rally.id).status == EXPIRED
    finally:
        reopened.close()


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
    assert old.status == OPEN and old.start_at is None
    assert [m.name for m in old.members] == ["小明"] and old.waitlist == []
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

def test_transfer_to_number_two_preserves_event_and_promotes_first_waiter(store: BeaconStore, set_clock):
    start = 100_000.0
    set_clock(start - 300)
    b = store.create("g1", CAPTAIN, BeaconRequest("采矿", 2, "Daymar", start_at=start), now=start - 300)
    b = store.join(b, MING, now=10).beacon
    b = store.join(b, HONG, now=10).beacon
    b = store.join(b, GANG, now=20).beacon
    last = Member("5", "小林")
    b = store.join(b, last, now=20).beacon
    assert b.everyone == [CAPTAIN, MING, HONG]

    result = store.transfer_and_leave(b, CAPTAIN.user_id, 2)
    moved = result.beacon
    assert moved.everyone == [MING, HONG, GANG]
    assert moved.waitlist == [last] and result.promoted == GANG
    assert moved.status == FULL
    assert (moved.id, moved.group_id, moved.kind, moved.size, moved.note) == (b.id, "g1", "采矿", 2, "Daymar")
    assert (moved.created_at, moved.start_at, moved.reminded) == (b.created_at, start, True)
    assert store.resolve("g1", b.id) == moved
    with pytest.raises(BeaconError, match="现任队长"):
        store.transfer_and_leave(b, CAPTAIN.user_id, 3)
    assert store.get(b.id) == moved

    # 新任队长也可以再次移交，按移交后的队伍名单重新编号。
    moved_again = store.transfer_and_leave(moved, MING.user_id, 3).beacon
    assert moved_again.everyone == [GANG, HONG, last] and not moved_again.waitlist
    assert store.join(moved_again, CAPTAIN).waitlisted


def test_transfer_reopens_slot_and_survives_restart(tmp_path, set_clock):
    set_clock(90_000)
    path = tmp_path / "fleet.db"
    s = BeaconStore(path)
    b = s.create("g", CAPTAIN, BeaconRequest("运货", 1, "", start_at=100_000), now=90_000)
    b = s.join(b, MING).beacon
    assert b.status == FULL
    after = s.transfer_and_leave(b, CAPTAIN.user_id, 2)
    assert after.promoted is None and after.beacon.status == OPEN
    s.close()
    reopened = BeaconStore(path)
    try:
        assert reopened.get(b.id) == after.beacon
        assert after.beacon.everyone == [MING]
        assert reopened.due_reminders(99_500)[0].everyone == [MING]
        assert reopened.join(after.beacon, CAPTAIN).just_filled
    finally:
        reopened.close()


def test_transfer_only_current_captain_to_numbered_active_member(store: BeaconStore):
    b = store.create("g", CAPTAIN, BeaconRequest("运货", 1, ""))
    with pytest.raises(BeaconError, match="正式队员编号"):
        store.transfer_and_leave(b, CAPTAIN.user_id, 2)
    b = store.join(b, MING).beacon
    b = store.join(b, HONG).beacon
    for actor, number in [(MING, 2), (HONG, 2), (GANG, 2), (CAPTAIN, 1), (CAPTAIN, 0), (CAPTAIN, -1), (CAPTAIN, 3)]:
        with pytest.raises(BeaconError):
            store.transfer_and_leave(b, actor.user_id, number)
        assert store.get(b.id) == b
    closed = store.close_beacon(b)
    with pytest.raises(BeaconError, match="已经结束"):
        store.transfer_and_leave(b, CAPTAIN.user_id, 2)
    assert store.get(b.id) == closed


def test_transfer_rejects_reassigned_member_number(store: BeaconStore):
    b = store.create("g", CAPTAIN, BeaconRequest("护航", None, ""))
    b = store.join(b, MING).beacon
    b = store.join(b, HONG).beacon
    current = store.leave(b, MING.user_id).beacon
    with pytest.raises(BeaconError, match="编号已变化"):
        store.transfer_and_leave(b, CAPTAIN.user_id, 2)
    assert store.get(b.id) == current


def test_simultaneous_transfers_cannot_both_succeed(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    path = tmp_path / "fleet.db"
    a, b = BeaconStore(path), BeaconStore(path)
    try:
        snapshot = a.create("g", CAPTAIN, BeaconRequest("采矿", None, ""))
        snapshot = a.join(snapshot, MING).beacon
        snapshot = a.join(snapshot, HONG).beacon
        start = Barrier(2)

        def transfer(store, number):
            start.wait(timeout=5)
            try:
                return store.transfer_and_leave(snapshot, CAPTAIN.user_id, number).beacon.creator
            except BeaconError:
                return None

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(transfer, a, 2), executor.submit(transfer, b, 3)]
            assigned = [f.result(timeout=10) for f in futures]
        (successor,) = [m for m in assigned if m is not None]
        current = a.get(snapshot.id)
        assert current.creator == successor
        assert set(current.everyone) == {MING, HONG} and len(current.everyone) == 2
    finally:
        a.close()
        b.close()


def test_former_captain_cannot_close_with_old_snapshot(store: BeaconStore):
    b = store.create("g", CAPTAIN, BeaconRequest("运货", None, ""))
    b = store.join(b, MING).beacon
    transferred = store.transfer_and_leave(b, CAPTAIN.user_id, 2).beacon
    with pytest.raises(BeaconError, match="只有现任队长或群管理"):
        store.close_beacon(b, actor_id=CAPTAIN.user_id)
    assert store.get(b.id) == transferred
    assert store.close_beacon(transferred, actor_id=MING.user_id).status == CLOSED


def test_failed_transfer_rolls_back_the_roster(store: BeaconStore, monkeypatch):
    b = store.create("g", CAPTAIN, BeaconRequest("采矿", 1, ""))
    b = store.join(b, MING).beacon
    b = store.join(b, HONG).beacon

    def fail_readback(beacon_id):
        raise RuntimeError("模拟写入后读取失败")

    with monkeypatch.context() as m:
        m.setattr(store, "active", fail_readback)
        with pytest.raises(RuntimeError, match="读取失败"):
            store.transfer_and_leave(b, CAPTAIN.user_id, 2)
    assert store.get(b.id) == b
