from concurrent.futures import ThreadPoolExecutor

import pytest

from scdata.alert_state import AlertState


def test_feed_baseline_and_retry_independently_for_each_group(tmp_path, monkeypatch):
    path = tmp_path / "state.db"
    groups = [12, 34, 12]
    state = AlertState(path)
    assert state.unseen("news", ["old"]) == []
    assert state.observe_feed("news", ["old"], groups, {}) == 0
    ids = ["newer", "new", "old", "new"]
    assert state.unseen("news", ids) == ["newer", "new"]
    assert state.observe_feed("news", ids, groups, {"new": "旧的一条"}) == 1
    assert state.unseen("news", ids) == ["newer"]
    assert state.observe_feed("news", ids, groups, {"newer": "新的一条"}) == 1
    assert state.observe_feed("news", ids, groups, {"newer": "duplicate"}) == 0
    first = state.claim(12)
    other = state.claim(34)
    assert first.text == other.text == "旧的一条"
    assert state.claim(12) is None
    assert state.ack(first)
    assert state.claim(12).text == "新的一条"

    monkeypatch.setattr("scdata.alert_state.time.time", lambda: 5000)
    assert state.retry(other, delay_seconds=20)
    reopened = AlertState(path)
    assert reopened.claim(34) is None
    monkeypatch.setattr("scdata.alert_state.time.time", lambda: 5020)
    again = reopened.claim(34, lease_seconds=10)
    assert again.id == other.id
    monkeypatch.setattr("scdata.alert_state.time.time", lambda: 5030)
    replacement = reopened.claim(34)
    assert replacement.id == again.id and replacement.token != again.token
    assert not reopened.ack(again)
    assert not reopened.retry(again)
    assert reopened.ack(replacement)
    assert reopened.claim(34).text == "新的一条"


def test_rejected_content_does_not_block_other_updates(tmp_path):
    state = AlertState(tmp_path / "state.db")
    state.observe_feed("patch", ["old"], [7], {})
    state.observe_feed("patch", ["b", "a", "old"], [7], {"a": "first", "b": "second"})
    failed = state.claim(7)
    assert failed.text == "first"
    assert state.retry(failed, delay_seconds=600, group_wide=False)
    assert state.claim(7).text == "second"


def test_accepted_audit_is_not_resent_after_restart(tmp_path):
    import sqlite3

    path = tmp_path / "state.db"
    state = AlertState(path)
    state.observe_feed("p", ["0"], [1], {})
    state.observe_feed("p", ["1", "0"], [1], {"1": "new"})
    state.record_audit(state.claim(1), "moderation-ticket")
    assert AlertState(path).claim(1) is None
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT audit_id,text FROM submitted_for_review").fetchone() == ("moderation-ticket", "new")


def test_store_confirms_separately_across_restart_and_drops_transient_change(tmp_path):
    path = tmp_path / "state.db"
    state = AlertState(path)
    original = {"s1": {"status": "on"}, "s2": {"status": "on"}}
    transition = {"s1": {"status": "sold_out"}, "s3": {"status": "on"}}
    current = {"s1": {"status": "sold_out"}, "s2": {"status": "on"}, "s3": {"status": "on"}}
    compared = []

    def render(old, new):
        compared.append((old, new))
        return ["A", "B"]

    assert state.observe_store("wb", original, [7], render) == 0
    assert state.observe_store("wb", transition, [7], render) == 0
    reopened = AlertState(path)
    assert reopened.observe_store("wb", current, [7], render) == 2
    assert compared == [(original, current)]
    assert reopened.observe_store("wb", current, [7], render) == 0
    msg = reopened.claim(7)
    assert msg.text == "A"
    reopened.ack(msg)
    assert reopened.claim(7).text == "B"


def test_store_empty_catalogue_removal_and_relisting(tmp_path):
    state = AlertState(tmp_path / "state.db")
    item = {"ccu:abc": {"name": "Ship", "price": 120}}
    render = lambda old, new: "上架" if new else "下架"
    for snapshot, result in [(item, 0), ({}, 0), ({}, 1), (item, 0), (item, 1)]:
        assert state.observe_store("store", snapshot, [1], render) == result
    first = state.claim(1)
    assert first.text == "下架" and state.ack(first)
    assert state.claim(1).text == "上架"


def test_failed_store_render_retries_and_ignored_metadata_is_committed(tmp_path):
    state = AlertState(tmp_path / "state.db")
    current = {"ship:1": {"name": "Drake"}}
    changes = []

    def render(old, new):
        changes.append((old, new))
        if len(changes) == 1:
            raise ValueError("failed rendering")
        return ""

    state.observe_store("store", {}, [9], render)
    state.observe_store("store", current, [9], render)
    with pytest.raises(ValueError):
        state.observe_store("store", current, [9], render)
    assert state.observe_store("store", current, [9], render) == 0
    assert state.observe_store("store", current, [9], render) == 0
    assert changes == [({}, current), ({}, current)] and state.claim(9) is None


def test_concurrent_feed_observations_queue_once(tmp_path):
    state = AlertState(tmp_path / "state.db")
    state.observe_feed("news", ["1"], [5], {})
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: state.observe_feed("news", ["2", "1"], [5], {"2": "test"}), range(4)))
    assert sorted(results) == [0, 0, 0, 1]
    with ThreadPoolExecutor(max_workers=4) as pool:
        leases = [lease for lease in pool.map(lambda _: state.claim(5), range(4)) if lease]
    assert len(leases) == 1 and state.ack(leases[0])
    assert state.claim(5) is None
