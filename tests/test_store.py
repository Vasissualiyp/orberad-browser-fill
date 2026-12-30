"""The fill store and state machine: every allowed edge and every refused one, rev and expect_rev,
one filling at a time, event and picture caps, gc, the shapes of the routes, unreadable records."""

import fcntl
import json
import os
import stat
import struct
import threading

import pytest

from orberad_browser_fill import pictures, record
from orberad_browser_fill import store as st

T0 = 1_900_000_000.0


@pytest.fixture
def clock():
    return [T0]


@pytest.fixture
def store(tmp_path, clock):
    return st.Store(tmp_path / "state", lambda: clock[0])


def make(store, app="desk-7", **kw):
    fields = {
        "app_id": app,
        "site": "office",
        "start_url": "https://forms.example.org/desks/7/?lang=en",
        "kind": "readfake",
    }
    return store.create({**fields, **kw})


def fill_in(store, state, app="desk-7", **kw):
    fill = make(store, app, **kw)
    if state == "filling":
        return fill
    if state == "failed":
        return store.transition(fill["id"], "failed", reason="stopped")
    if state == "needs_you":
        return store.transition(fill["id"], "needs_you", reason="captcha", detail="a puzzle")
    fill = store.transition(fill["id"], "needs_review")
    return store.transition(fill["id"], "submitted") if state == "submitted" else fill


def png(w=1440, h=900, pad=0):
    head = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", w, h)
    return head + b"\x08\x02\x00\x00\x00" + bytes(4) + b"x" * pad


def mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


def test_create_stores_0600_in_0700(store):
    fill = make(store, id="bf-0123456789")
    assert (fill["v"], fill["state"], fill["rev"]) == (1, "filling", 1)
    assert fill["created"] == fill["since"] == fill["updated"] == T0
    assert fill["events"][0]["kind"] == "start" and fill["agent"] is None
    folder = store.fill_dir(fill["id"])
    assert mode(folder / "fill.json") == 0o600 and mode(folder / "lock") == 0o600
    assert mode(folder) == 0o700 and mode(store.fills_dir()) == 0o700
    assert mode(store.root) == 0o700
    assert store.load(fill["id"]) == fill
    assert "title" not in fill and "company" not in fill


def test_list_filters_and_order(store, clock):
    fill_in(store, "needs_review", app="desk-1", id="bf-0000000001")
    clock[0] += 10
    fill_in(store, "submitted", app="desk-2", id="bf-0000000003")
    assert [f["id"] for f in store.list_fills()] == ["bf-0000000003", "bf-0000000001"]
    assert [f["id"] for f in store.list_fills(live_only=True)] == ["bf-0000000001"]
    assert [f["id"] for f in store.list_fills("desk-2")] == ["bf-0000000003"]


TARGET = {
    "filling": {},
    "needs_you": {"reason": "login"},
    "needs_review": {},
    "submitted": {},
    "failed": {"reason": "stopped"},
}


def test_every_allowed_edge(store):
    seen = []

    def hook(fill, old, new):
        seen.append((old, new))
        with open(store.fill_dir(fill["id"]) / "lock", "r+") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)  # hooks run outside the lock
            fcntl.flock(handle, fcntl.LOCK_UN)

    store.hooks.append(hook)
    edges = [(old, new) for old, to in record.TRANSITIONS.items() if old for new in to]
    for number, (old, new) in enumerate(edges):
        fill = fill_in(store, old, app=f"desk-{number}")
        before = store.load(fill["id"])
        out = store.transition(fill["id"], new, **TARGET[new])
        assert out["state"] == new and out["rev"] == before["rev"] + 1
        assert store.load(fill["id"]) == out and (old, new) in seen
        if new not in record.TERMINAL:
            store.transition(fill["id"], "failed", reason="stopped")


def test_every_refused_edge_changes_nothing(store):
    number = 0
    for old in record.STATES:
        for new in record.STATES:
            if new in record.TRANSITIONS[old]:
                continue
            number += 1
            fill = fill_in(store, old, app=f"desk-{number}")
            before = store.load(fill["id"])
            with pytest.raises(record.FillError) as refused:
                store.transition(fill["id"], new, **TARGET[new])
            assert refused.value.status == 409 and str(refused.value) == f"This fill is {old}."
            assert store.load(fill["id"]) == before
            if old not in record.TERMINAL:
                store.transition(fill["id"], "failed", reason="stopped")


def test_only_the_applications_own_word_leads_from_filling_to_submitted(store):
    fill = fill_in(store, "filling")
    for wrong in (None, False, 1, "yes"):
        with pytest.raises(record.FillError):
            store.transition(fill["id"], "submitted", applied=wrong)
    done = store.transition(fill["id"], "submitted", applied=True)
    assert done["state"] == "submitted" and "applied" not in done
    other = fill_in(store, "filling", app="desk-2")
    store.transition(other["id"], "failed", reason="stopped")
    with pytest.raises(record.FillError):
        store.transition(other["id"], "submitted", applied=True)


def test_an_unknown_id_leaves_no_folder(store):
    fid = "bf-00000000aa"

    def lock():
        with store.locked(fid):
            pass

    for act in (
        lock,
        lambda: store.transition(fid, "failed", reason="stopped"),
        lambda: store.patch(fid, tab="T1"),
        lambda: store.add_event(fid, "note", "x"),
        lambda: store.add_shot(fid, png(), "step"),
    ):
        with pytest.raises(record.FillError) as refused:
            act()
        assert refused.value.status == 404
    assert not store.fill_dir(fid).exists()


def test_expect_rev_and_an_unknown_fill(store):
    fill = fill_in(store, "filling")
    assert store.transition(fill["id"], "needs_review", expect_rev=1)["rev"] == 2
    for stale in (1, True, "2"):
        with pytest.raises(record.FillError) as refused:
            store.transition(fill["id"], "filling", expect_rev=stale)
        assert (refused.value.status, refused.value.code) == (409, "changed")
    assert store.transition(fill["id"], "filling", expect_rev=2)["rev"] == 3
    assert store.add_event(fill["id"], "note", "hello", expect_rev=3)["rev"] == 4
    with pytest.raises(record.FillError):
        store.add_event(fill["id"], "note", "x", expect_rev=3)
    with pytest.raises(record.FillError) as missing:
        store.transition("bf-0000000000", "needs_you", reason="captcha")
    assert missing.value.status == 404


def test_stored_words_are_capped_and_sensitive_values_never_stored(store):
    fill = fill_in(store, "filling")
    out = store.transition(
        fill["id"],
        "needs_review",
        unanswered=["q" * 250] + [f"q{i}" for i in range(35)],
        fields=[
            {
                "label": "Door code",
                "kind": "password",
                "value": "rosebud-77",
                "sensitive": True,
                "required": True,
                "filled": True,
                "extra": "nope",
            }
        ],
    )
    assert len(out["unanswered"]) == 30 and all(len(s) <= 200 for s in out["unanswered"])
    assert out["fields"] == [
        {
            "label": "Door code",
            "kind": "password",
            "value": "",
            "from": "",
            "required": True,
            "filled": True,
        }
    ]
    raw = (store.fill_dir(fill["id"]) / "fill.json").read_text()
    assert "rosebud-77" not in raw and "nope" not in raw
    out = store.transition(fill["id"], "filling", reason="bogus", detail="x" * 700)
    assert len(out["detail"]) == 600 and out["reason"] is None


@pytest.mark.parametrize("end", record.TERMINAL)
def test_the_values_and_the_copied_files_go_when_a_fill_ends(store, end):
    fill = fill_in(store, "filling")
    uploads = store.upload_dir(fill["id"])
    uploads.mkdir()
    (uploads / "plan.pdf").write_text("logs")
    store.transition(
        fill["id"], "needs_review", fields=[{"label": "Town", "value": "Sampleton", "filled": True}]
    )
    assert uploads.exists()
    store.transition(fill["id"], end)
    assert not uploads.exists()
    assert "Sampleton" not in (store.fill_dir(fill["id"]) / "fill.json").read_text()


def test_one_filling_at_a_time_across_threads(store):
    barrier, results = threading.Barrier(2), []

    def start(app):
        barrier.wait()
        try:
            results.append(("ok", make(store, app)["id"]))
        except record.FillError as error:
            results.append(("err", error.status, error.code))

    threads = [threading.Thread(target=start, args=(f"desk-{i}",)) for i in (1, 2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(r[0] for r in results) == ["err", "ok"]
    assert next(r for r in results if r[0] == "err")[1:] == (409, "busy")
    assert mode(store.fills_dir() / "index.lock") == 0o600


def test_one_live_fill_per_application_and_no_second_filling_by_continue(store):
    first = fill_in(store, "needs_you", app="desk-1")
    with pytest.raises(record.FillError):
        make(store, "desk-1")
    make(store, "desk-2")
    with pytest.raises(record.FillError) as busy:
        store.transition(first["id"], "filling")
    assert busy.value.code == "busy"


def test_events_are_capped_and_redacted(store):
    fill = fill_in(store, "filling")
    for i in range(231):
        store.add_event(fill["id"], "note", f"kettle {i}")
    events = store.load(fill["id"])["events"]
    assert len(events) == 200
    assert events[0]["text"] == "kettle 31" and events[-1]["text"] == "kettle 230"
    key = "sk-ant-" + "Zq7Lm2Xv9Rt4Yp8Ns3Wd"
    out = store.add_event(fill["id"], "note", f"the key is {key}")
    assert key not in out["events"][-1]["text"]
    assert len(store.add_event(fill["id"], "note", "z" * 500)["events"][-1]["text"]) == 300


def test_pictures_and_their_paths(store):
    fill = fill_in(store, "filling")
    data = png()
    assert store.add_shot(fill["id"], data, "step") == 1
    assert store.load(fill["id"])["shots"] == [
        {"n": 1, "at": T0, "kind": "step", "bytes": len(data), "w": 1440, "h": 900}
    ]
    path = store.shot_path(fill["id"], 1)
    assert path == store.shot_dir(fill["id"]) / "001.png" and path.read_bytes() == data
    assert store.shot_path(fill["id"], "1") == path
    assert mode(path) == 0o600 and mode(path.parent) == 0o700
    for bad in (2, 0, "x", "../1", 1000, True):
        with pytest.raises(record.FillError) as missing:
            store.shot_path(fill["id"], bad)
        assert missing.value.status == 404
    with pytest.raises(record.FillError):
        store.shot_path("../escape", 1)
    with pytest.raises(record.FillError) as unknown:
        store.add_shot(fill["id"], data, "bogus")
    assert unknown.value.status == 400
    other = path.parent / "elsewhere.bin"
    other.write_bytes(b"x")
    path.unlink()
    path.symlink_to(other)
    with pytest.raises(record.FillError):
        store.shot_path(fill["id"], 1)


def test_at_forty_pictures_the_oldest_step_pictures_give_way(store):
    fill = fill_in(store, "filling")
    small = png(100, 100)
    store.add_shot(fill["id"], small, "needs_you")
    for _ in range(44):
        store.add_shot(fill["id"], small, "step")
    shots = store.load(fill["id"])["shots"]
    assert [s["n"] for s in shots] == [1, *range(7, 46)]
    assert not (store.shot_dir(fill["id"]) / "002.png").exists()
    assert (store.shot_dir(fill["id"]) / "045.png").exists()


def test_review_pictures_are_never_dropped_for_a_new_one(store):
    fill = fill_in(store, "filling")
    small = png(100, 100)
    for i in range(40):
        store.add_shot(fill["id"], small, ("needs_you", "review")[i % 2])
    before = store.load(fill["id"])["shots"]
    assert store.add_shot(fill["id"], small, "step") == 0
    assert store.add_shot(fill["id"], small, "review") == 0
    after = store.load(fill["id"])
    assert after["shots"] == before and "dropped" in after["events"][-1]["text"]


@pytest.mark.parametrize("smaller,kept", [(png(75, 75), 1), (None, 0), (png(pad=3_000_001), 0)])
def test_a_picture_over_3mb_is_made_smaller_once_or_dropped(store, monkeypatch, smaller, kept):
    fill = fill_in(store, "filling")
    monkeypatch.setattr(pictures, "_reencode", lambda data: smaller)
    assert store.add_shot(fill["id"], png(100, 100, pad=3_000_001), "step") == kept
    shots = store.load(fill["id"])["shots"]
    assert [s["w"] for s in shots] == [75] * kept


def test_gc_removes_old_records_and_old_pictures(store, clock):
    def aged(state, app, days):
        clock[0] = T0 - days * 86400
        fill = fill_in(store, "filling", app=app)
        store.add_shot(fill["id"], png(), "step")
        if state != "filling":
            store.transition(fill["id"], state, reason="stopped")
        return fill["id"]

    old = aged("failed", "desk-1", 31)
    term = aged("failed", "desk-2", 8)
    clock[0] = T0 - 6 * 86400
    store.add_shot(term, png(), "review")
    live = aged("needs_you", "desk-3", 8)
    clock[0] = T0
    assert store.gc() == 1
    assert not store.fill_dir(old).exists()
    assert [s["n"] for s in store.load(term)["shots"]] == [2]
    assert not (store.shot_dir(term) / "001.png").exists()
    assert [s["n"] for s in store.load(live)["shots"]] == [1]
    assert store.gc() == 0


def test_the_shapes_of_the_routes_hold_no_path_query_or_start_address(store):
    fill = make(store)
    fid = fill["id"]
    store.add_shot(fid, png(), "step")
    store.add_event(fid, "note", "first")
    store.transition(
        fid,
        "needs_you",
        reason="captcha",
        detail="a puzzle below the form",
        page="forms.example.org/desks/7/",
        unanswered=["Which locker?"],
    )
    stored = store.load(fid)
    short, full = record.summary(stored), record.detail(stored, agent_state="working")
    assert set(short) == {
        "id",
        "app_id",
        "state",
        "reason",
        "reason_text",
        "since",
        "updated",
        "rev",
        "shots",
    }
    assert set(full) == set(short) | {
        "detail",
        "page",
        "site",
        "agent",
        "agent_state",
        "kind",
        "model",
        "shots",
        "fields",
        "unanswered",
        "unlocked_until",
        "looks_sent",
        "step",
        "events",
    }
    assert short["shots"] == 1 and short["reason_text"].startswith("The form shows a captcha")
    assert full["shots"][0]["n"] == 1 and full["events"][0]["kind"] == "needs_you"
    blob = json.dumps(full)
    assert "lang=en" not in blob and str(store.root) not in blob and "start_url" not in blob


def test_unreadable_records_are_errors_and_are_left_out_of_the_list(store):
    for fid, code in (("bf-0000000000", 404), ("../escape", 404)):
        with pytest.raises(record.FillError) as refused:
            store.load(fid)
        assert refused.value.status == code
    good = fill_in(store, "filling", id="bf-0000000001")
    for fid, text in (
        ("bf-0000000002", "{broken"),
        ("bf-0000000003", json.dumps({"id": "bf-0000000003", "state": "weird"})),
    ):
        folder = store.fills_dir() / fid
        folder.mkdir()
        (folder / "fill.json").write_text(text)
        with pytest.raises(record.FillError) as refused:
            store.load(fid)
        assert refused.value.status == 502
    assert [f["id"] for f in store.list_fills()] == [good["id"]]


def test_a_fill_that_fails_keeps_nothing_of_what_was_asked_before(store):
    fill = make(store)
    store.transition(fill["id"], "needs_you", reason="login", detail="It asks to sign in.")
    out = store.transition(fill["id"], "failed", reason="stopped")
    assert (out["reason"], out["detail"]) == ("stopped", "")
