import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from scdata.alert_state import AlertState


def test_motd_announces_new_and_edited_paragraphs_once_per_group(tmp_path):
    path = tmp_path / "alerts.db"
    groups = [17, 21, 17]
    state = AlertState(path)
    assert state.motd_revision("ptu") is None
    initial = ["(Monday) Build 100 is live.", "Please test the mission boards."]
    assert state.motd_changes("ptu", 1, initial) == []
    assert state.observe_motd("ptu", 1, initial, groups, "", expected_changes=[]) == 0
    assert state.claim(17) is None

    current = ["(Tuesday) We are building a potential update.", "(Monday) Build 101 is live."]
    assert state.motd_changes("ptu", 2, current) == current
    assert state.observe_motd("ptu", 2, current, groups, "中文摘要", expected_changes=current) == 1
    reopened = AlertState(path)
    assert reopened.motd_revision("ptu") == 2
    assert reopened.motd_revision("other_channel") is None
    assert reopened.motd_changes("ptu", 3, current) == []
    for group in [17, 21]:
        delivery = reopened.claim(group)
        assert delivery.text == "中文摘要"
        assert reopened.ack(delivery) and reopened.claim(group) is None


def test_motd_silently_discards_removals_reordering_and_display_timestamps(tmp_path):
    state = AlertState(tmp_path / "alerts.db")
    for revision, snapshot in enumerate((
        ["Message of the day", "16 minutes ago", "One line.", "Second line."],
        ["2 hours ago", "Second line.", "One  line."],
        ["Second line."],
        ["just now", "Second line.", "Second line."],
        ["Message of the day", "a day ago"],
    )):
        assert state.motd_changes("ptu", revision, snapshot) == []
        assert state.observe_motd("ptu", revision, snapshot, [4], "", expected_changes=[]) == 0
    assert state.motd_changes("ptu", 8, ["Second line.", "New line."]) == ["New line."]
    assert state.claim(4) is None


def test_motd_invalid_first_read_and_failed_render_do_not_consume_changes(tmp_path):
    state = AlertState(tmp_path / "alerts.db")
    assert state.observe_motd("ptu", 1, [], [5], "", expected_changes=[]) == 0
    assert state.observe_motd("ptu", 2, ["old"], [5], "", expected_changes=[]) == 0
    assert state.claim(5) is None
    for message, expected, groups in [("", ["new"], [5]), ("test", [], [5]), ("test", ["new"], [])]:
        assert state.observe_motd("ptu", 3, ["new"], groups, message, expected_changes=expected) == 0
        assert state.motd_changes("ptu", 3, ["new"]) == ["new"]
    assert state.observe_motd("ptu", 3, ["new"], [5], "test", expected_changes=["new"]) == 1


def test_motd_queue_and_snapshot_rollback_together(tmp_path):
    path = tmp_path / "alerts.db"
    state = AlertState(path)
    state.observe_motd("ptu", 1, ["old"], [4, 5], "", expected_changes=[])
    with sqlite3.connect(path) as db:
        db.execute("CREATE TRIGGER fail_group BEFORE INSERT ON deliveries WHEN NEW.target=5 "
                   "BEGIN SELECT RAISE(ABORT, 'failed'); END")
    with pytest.raises(sqlite3.IntegrityError):
        state.observe_motd("ptu", 2, ["new"], [4, 5], "both groups", expected_changes=["new"])
    assert state.motd_changes("ptu", 2, ["new"]) == ["new"]
    assert state.claim(4) is None


def test_motd_concurrent_polls_cannot_duplicate_or_roll_back_state(tmp_path):
    state = AlertState(tmp_path / "alerts.db")
    state.observe_motd("ptu", 1, ["old"], [5], "", expected_changes=[])
    later = ["newer", "new"]
    earlier = ["new", "old"]
    assert state.motd_changes("ptu", 3, later) == later
    state.observe_motd("ptu", 2, earlier, [5], "new", expected_changes=["new"])
    assert state.observe_motd("ptu", 3, later, [5], "obsolete combined text", expected_changes=later) == 0
    assert state.motd_changes("ptu", 3, later) == ["newer"]

    def commit(_):
        return state.observe_motd("ptu", 3, later, [5], "newer", expected_changes=["newer"])

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sorted(pool.map(commit, range(4))) == [0, 0, 0, 1]
    assert state.motd_changes("ptu", 2, earlier) == []
    assert state.observe_motd("ptu", 2, earlier, [5], "late", expected_changes=["old"]) == 0
    for text in ["new", "newer"]:
        delivery = state.claim(5)
        assert delivery.text == text and state.ack(delivery)
    assert state.claim(5) is None and state.motd_changes("ptu", 4, later) == []
