"""The nudge trigger: canvas marks become turns, claimed once under a file lock."""

import asyncio
import os
from datetime import datetime, timedelta

import pytest

from board import config, daemon, nudge, store

MARK = "- 2026-11-08T12:44:56+07:00 — board: arch [targets: auth,redis] — check TTL"
OTHER = "- 2026-11-08T12:44:56+07:00 — board: arch [targets: db] — index this?"
BARE = "- 2026-11-08T12:44:56+07:00 — board: arch"
WITH_SNAP = "- 2026-11-08T12:44:56+07:00 — board: ui [targets: img1] [snapshot: /tmp/snap.png] — fix margin"


def mark_made_now(msg: str, name: str = "arch") -> str:
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    return f"- {stamp} — board: {name} — {msg}"


@pytest.fixture
def meta(tmp_path):
    folder = tmp_path / ".board"
    folder.mkdir()
    return folder


def write_inbox(meta, *lines):
    (meta / nudge.INBOX_NAME).write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_a_mark_is_parsed_with_targets_snapshot_and_message(meta):
    write_inbox(meta, MARK, WITH_SNAP, BARE)
    marks = nudge.read_inbox_marks(meta)
    assert [m.name for m in marks] == ["arch", "ui", "arch"]
    assert marks[0].targets == ("auth", "redis")
    assert marks[0].message == "check TTL"
    assert marks[1].snapshot == "/tmp/snap.png"
    assert marks[1].targets == ("img1",)
    assert marks[2].targets == ()
    assert marks[2].message == ""
    assert marks[0].id == store.mark_id(MARK)


def test_a_line_that_is_not_a_mark_is_skipped(meta):
    write_inbox(meta, "not a mark", "- 2026-11-08T12:44:56+07:00 — something else", MARK)
    assert [m.message for m in nudge.read_inbox_marks(meta)] == ["check TTL"]


def test_prompt_directs_agent_to_zoom_patch_and_retire(meta):
    write_inbox(meta, WITH_SNAP)
    mark = nudge.next_unread_mark(meta)
    prompt = mark.prompt()
    assert 'BoardZoom("ui", "img1")' in prompt
    assert "/tmp/snap.png" in prompt
    assert 'BoardPatch("ui"' in prompt
    assert f'BoardRetireMarks(id="{mark.id}")' in prompt
    assert "board-authoring" in prompt


def test_bare_mark_directs_agent_to_board_map(meta):
    write_inbox(meta, BARE)
    prompt = nudge.next_unread_mark(meta).prompt()
    assert 'BoardMap("arch")' in prompt
    assert 'BoardPatch("arch"' in prompt


def test_format_canvas_mark_roundtrips_through_parser():
    formatted = nudge.format_canvas_mark(
        "arch", targets=["f1", "n2"], snapshot_path="/tmp/s.png", message="thoughts?"
    )
    line = f"- 2026-11-08T12:44:56+07:00 — {formatted}"
    parsed = nudge._read_mark_line(line)
    assert parsed is not None
    assert parsed.name == "arch"
    assert parsed.targets == ("f1", "n2")
    assert parsed.snapshot == "/tmp/s.png"
    assert parsed.message == "thoughts?"


def test_marks_are_claimed_one_at_a_time_even_in_same_second(meta):
    write_inbox(meta, MARK, OTHER)
    first = nudge.next_unread_mark(meta)
    second = nudge.next_unread_mark(meta)
    assert first.stamp == second.stamp
    assert first.id != second.id
    assert first.message == "check TTL"
    assert second.message == "index this?"
    assert nudge.next_unread_mark(meta) is None


def test_two_identical_lines_count_as_one_mark(meta):
    write_inbox(meta, MARK, MARK)
    assert nudge.next_unread_mark(meta) is not None
    assert nudge.next_unread_mark(meta) is None


def test_a_restart_does_not_re_fire_what_was_already_claimed(meta):
    write_inbox(meta, MARK)
    nudge.next_unread_mark(meta)
    assert nudge.claimed_ids(meta) == {store.mark_id(MARK)}
    assert nudge.next_unread_mark(meta) is None


def test_a_chat_that_stops_after_one_turn_does_not_lose_the_second(meta):
    write_inbox(meta, MARK, OTHER)
    marks = nudge._claim_in_order(meta, enabled=lambda: True)
    first = next(marks)
    marks.close()
    assert first.message == "check TTL"
    assert nudge.next_unread_mark(meta).message == "index this?"


def test_the_switch_is_off_until_set(monkeypatch, meta):
    monkeypatch.delenv(config.env_name("NUDGE"), raising=False)
    monkeypatch.setenv(config.env_name("META"), str(meta))
    monkeypatch.setenv(config.env_name("NUDGE_EVERY"), "0.01")
    write_inbox(meta, MARK)

    async def nothing_comes():
        trigger = nudge.board_nudge()
        try:
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(trigger.__anext__(), timeout=0.15)
        finally:
            await trigger.aclose()

    asyncio.run(nothing_comes())
    assert nudge.claimed_ids(meta) == set()


def test_the_trigger_yields_each_mark_once(monkeypatch, meta):
    monkeypatch.setenv(config.env_name("META"), str(meta))
    monkeypatch.setenv(config.env_name("NUDGE_EVERY"), "0")
    monkeypatch.setenv(config.env_name("NUDGE"), "1")
    write_inbox(meta, MARK, OTHER)

    async def two_turns():
        trigger = nudge.board_nudge()
        try:
            return [await trigger.__anext__(), await trigger.__anext__()]
        finally:
            await trigger.aclose()

    first, second = asyncio.run(two_turns())
    assert "check TTL" in first
    assert "index this?" in second


def test_a_fresh_mark_waits_for_settle_window(meta):
    write_inbox(meta, mark_made_now("still drawing"))
    assert nudge.quiet_for(meta) < config.DEFAULT_NUDGE_SETTLE
    assert nudge.next_unread_mark(meta) is None


def test_the_wait_can_be_turned_off(monkeypatch, meta):
    monkeypatch.setenv(config.env_name("NUDGE_SETTLE"), "0")
    write_inbox(meta, mark_made_now("immediate"))
    assert nudge.next_unread_mark(meta) is not None


def test_an_expired_claim_is_retried(meta):
    write_inbox(meta, MARK)
    nudge.next_unread_mark(meta)
    expired = datetime.now().astimezone() - timedelta(seconds=nudge.CLAIM_TTL_SECONDS + 1)
    nudge.write_ledger(meta, {store.mark_id(MARK): expired})
    assert nudge.claimed_ids(meta) == set()
    assert nudge.next_unread_mark(meta) is not None


def test_a_second_chat_cannot_claim_while_lock_is_held(meta):
    write_inbox(meta, MARK)
    with daemon.only_one(meta / nudge.LEDGER_LOCK_NAME) as mine:
        assert mine
        assert nudge.next_unread_mark(meta) is None
    assert nudge.next_unread_mark(meta) is not None


def test_temporary_ledger_is_pid_scoped(meta):
    assert str(os.getpid()) in nudge._temporary(meta / nudge.LEDGER_NAME).name


def test_a_mark_retired_between_claim_and_yield_gets_no_turn(meta, monkeypatch):
    write_inbox(meta, MARK)
    claim = nudge.next_unread_mark

    def claim_then_retire(m, settle=None):
        mark = claim(m, settle)
        write_inbox(m)
        return mark

    monkeypatch.setattr(nudge, "next_unread_mark", claim_then_retire)
    assert list(nudge._claim_in_order(meta, enabled=lambda: True)) == []
