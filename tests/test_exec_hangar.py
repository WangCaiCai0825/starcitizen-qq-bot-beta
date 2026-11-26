from datetime import datetime, timedelta, timezone

from scdata.exec_hangar import durations, state_at

CFG = {"anchor": "2026-10-29T18:01:09.073-04:00", "online_minutes": 65, "offline_minutes": 120, "drift_ms": 350}
OPEN = datetime.fromisoformat(CFG["anchor"])


def test_cycle_lengths():
    cycle, open_len, close_len = durations(CFG)
    assert cycle == timedelta(minutes=185, milliseconds=350) and open_len + close_len == cycle


def test_phases_and_lights():
    s = state_at(OPEN + timedelta(minutes=1), CFG)
    assert s.online and s.lights == ("green",) * 5 and s.cycle_start == OPEN
    s = state_at(OPEN + timedelta(minutes=30), CFG)
    assert s.online and s.lights.count("green") == 3  # 每 12 分钟灭一盏
    s = state_at(OPEN + timedelta(minutes=62), CFG)
    assert s.online and s.lights == ("off",) * 5
    s = state_at(OPEN + timedelta(minutes=70), CFG)
    assert not s.online and s.lights == ("red",) * 5
    s = state_at(OPEN + timedelta(minutes=65 + 100), CFG)
    assert not s.online and s.lights == ("green",) * 4 + ("red",)
    cycle, open_len, _ = durations(CFG)
    assert s.next_change == OPEN + cycle
    # 很多个周期以后照样能算（漂移累加进去）
    later = state_at(OPEN + cycle * 40 + timedelta(minutes=2), CFG)
    assert later.online and later.cycle_start == OPEN + cycle * 40
    windows = later.windows(2, cycle, open_len)
    assert windows[0][0] == later.cycle_start and windows[1][0] == later.cycle_start + cycle


def test_save_anchor_keeps_comments(tmp_path):
    from scdata.exec_hangar import load_hangar, save_anchor

    path = tmp_path / "h.yaml"
    path.write_text('# 注释\nanchor: "2026-10-29T18:01:09.073-04:00"\nonline_minutes: 65\n', encoding="utf-8")
    save_anchor(datetime(2026, 11, 4, 14, 0, tzinfo=timezone.utc), path)
    text = path.read_text(encoding="utf-8")
    assert text.startswith("# 注释") and "2026-11-04T14:00:00.000+00:00" in text
    assert load_hangar(path)["online_minutes"] == 65
