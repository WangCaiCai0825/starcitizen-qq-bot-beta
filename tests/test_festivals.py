from datetime import date, datetime

from scdata.beacons import TZ
from scdata.festivals import find, occurrence, upcoming

DATA = {
    "lunar_new_year": {2027: "02-06"},
    "festivals": [
        {"name": "星际航空航天博览会", "en": "IAE", "when": "window", "start": "11-20", "end": "12-03"},
        {"name": "光灯节", "en": "Luminalia", "when": "window", "start": "12-10", "end": "12-22",
         "dates": {2026: ["2026-12-12", "2026-12-23"]}},
        {"name": "火红节", "en": "Red Festival", "when": "lunar"},
        {"name": "瓦拉节", "en": "Day of the Vara", "when": "fixed", "date": "10-27"},
    ],
}


def test_next_occurrences_sorted_and_rolled_over():
    now = datetime(2026, 11, 1, 10, 0, tzinfo=TZ)
    items = upcoming(DATA, now)
    assert [o.festival["name"] for o in items] == ["星际航空航天博览会", "光灯节", "火红节", "瓦拉节"]
    iae, lum, red, vara = items
    assert (iae.start, iae.exact) == (date(2026, 11, 20), False) and iae.status(now.date()) == "还有 19 天"
    assert (lum.start, lum.end, lum.exact) == (date(2026, 12, 12), date(2026, 12, 23), True)  # 官方公布的日期优先
    assert red.start == date(2027, 2, 6)
    assert vara.start == date(2027, 10, 27)  # 今年的已经过了，算明年


def test_status_during_event_and_search():
    iae = occurrence(DATA["festivals"][0], 2026, {})
    assert iae.status(date(2026, 11, 25)) == "进行中，还剩 8 天"
    assert iae.status(date(2026, 12, 3)) == "进行中，今天最后一天"
    vara = occurrence(DATA["festivals"][3], 2026, {})
    assert vara.status(date(2026, 10, 27)) == "就是今天" and vara.status(date(2026, 10, 26)) == "明天"
    items = upcoming(DATA, datetime(2026, 11, 25, tzinfo=TZ))
    assert items[0].festival["en"] == "IAE"  # 正在进行的排最前
    assert [o.festival["name"] for o in find(items, "luminalia")] == ["光灯节"]


def test_parse_announced_ranges():
    from scdata.festivals import parse_range

    assert parse_range("From November 13 - 27, you have the chance", 2026) == (date(2026, 11, 13), date(2026, 11, 27))
    assert parse_range("Celebrate Foundation Festival July 29–August 10. Fly for free", 2027) == (
        date(2027, 7, 29), date(2027, 8, 10))
    assert parse_range("Dec. 18th through Jan 2", 2026) == (date(2026, 12, 18), date(2027, 1, 2))  # 跨年
    assert parse_range("Patch 4.3 on May 5", 2026) is None
    assert parse_range("June 1 - 30 and something", 2026) == (date(2026, 6, 1), date(2026, 6, 30))


def test_official_announcement_overrides_estimate_but_not_handwritten_dates():
    from types import SimpleNamespace as NS

    from scdata.festivals import with_announced

    data = {"festivals": [
        {"name": "奠基节", "en": "Foundation Festival", "when": "window", "start": "07-20", "end": "08-01",
         "rsi": "Foundation Festival"},
        {"name": "星际航空航天博览会", "en": "IAE", "when": "window", "start": "11-14", "end": "11-27",
         "rsi": "Intergalactic Aerospace Expo", "dates": {2026: ["2026-11-14", "2026-11-27"]}},
        {"name": "瓦拉节", "en": "Day of the Vara", "when": "fixed", "date": "10-27", "rsi": "Vara"},
    ]}
    posts = {
        "Foundation Festival": [
            NS(title="Foundation Festival 2956 Referral Bonus", summary="Earn a free Argo ATLS!"),
            NS(title="Foundation Festival 2957", summary="Celebrate Foundation Festival July 28–August 9."),
            NS(title="Foundation Festival 2955", summary="Celebrate July 30–August 11."),  # 往年的不算
        ],
        "Intergalactic Aerospace Expo": [NS(title="Intergalactic Aerospace Expo 2956 Free Fly", summary="November 13 - 27")],
    }
    out = with_announced(data, posts, date(2027, 3, 1))
    ff, iae, vara = out["festivals"]
    assert ff["dates"] == {2027: ["2027-07-28", "2027-08-09"]}  # 2957 = 2027 年的公告
    assert iae["dates"] == {2026: ["2026-11-14", "2026-11-27"]}  # 手写的（北京时间）不被覆盖
    assert "dates" not in vara  # 固定日期的不去官网查
    assert "dates" not in data["festivals"][0]  # 原数据不动
    items = upcoming(out, datetime(2027, 7, 30, tzinfo=TZ))
    assert items[0].festival["name"] == "奠基节" and items[0].exact and items[0].status(date(2027, 7, 30)) == "进行中，还剩 10 天"


def test_real_festival_file_iae_2026_is_running():
    from scdata.festivals import load_festivals

    items = upcoming(load_festivals(), datetime(2026, 11, 17, 12, 0, tzinfo=TZ))
    iae = items[0]
    assert iae.festival["en"].startswith("Intergalactic Aerospace Expo")
    assert (iae.start, iae.end, iae.exact) == (date(2026, 11, 14), date(2026, 11, 27), True)
    assert iae.status(date(2026, 11, 17)) == "进行中，还剩 10 天"
