"""Handwritten frames, a private AF_UNIX endpoint, and a deterministic clock (no compositor)."""

import socket
from types import SimpleNamespace

import pytest

from niri_desktop_continuity import window_wake as mod
from niri_desktop_continuity.reopen_collect import collect

ACK = b'{"Ok":"Handled"}\n'
MATCH = b'{"WindowOpenedOrChanged":{"window":{"id":923,"app_id":"editor"}}}\n'
OTHER = b'{"WindowFocusChanged":{"id":923}}\n'


def test_subscription_wire_contract_and_cleanup():
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
        server.bind(
            b""
        )  # Linux autobind: private disposable endpoint, no path or environment lookup
        server.listen(1)
        server.settimeout(1)
        with mod.window_wake(server.getsockname()) as hint:
            peer, _ = server.accept()
            with peer:
                assert peer.recv(128) == b'"EventStream"\n'
                peer.sendall(ACK + OTHER + MATCH)
                hint.wait(0.5, "editor")
                assert hint.wakes == 1
        assert hint.stream is None


@pytest.mark.parametrize("offset", range(len(ACK + MATCH) + 1))
def test_every_split_of_reply_and_first_event(offset):
    hint = mod.WindowWake(None)
    wire = ACK + MATCH
    hits = [hint._chunk(piece, "editor") for piece in (wire[:offset], wire[offset:])]
    assert sum(hits) == 1 and hint.accepted and not hint.tail


def test_filtered_updates_cannot_supply_or_substitute_a_window_id():
    hint = mod.WindowWake(None)
    assert not hint._chunk(ACK + OTHER + MATCH, "viewer")
    assert hint._chunk(b'{"WindowsChanged":{"windows":[]}}\n', "viewer")


class TimedSocket:
    def __init__(self, reply):
        self.reply = reply
        self.clock = 0.0
        self.calls = 0
        self.closed = False

    def settimeout(self, left):
        self.timeout = left

    def recv(self, size):
        self.calls += 1
        self.sleep(min(self.timeout, 0.01))
        return self.reply

    def sleep(self, delay):
        self.clock += delay

    def close(self):
        self.closed = True


@pytest.mark.parametrize(
    "reply", [b"", b'{"Err":"unsupported"}\n', b"{broken\n", MATCH, b'{"Ok":"Handled"}\n\xff\n']
)
def test_invalid_or_closed_stream_disables_without_spinning_or_retrying(reply, monkeypatch):
    stream = TimedSocket(reply)
    monkeypatch.setattr(
        mod, "time", SimpleNamespace(monotonic=lambda: stream.clock, sleep=stream.sleep)
    )
    hint = mod.WindowWake(stream)
    hint.wait(0.4, "editor")
    hint.wait(0.4, "editor")
    assert hint.wakes == 0 and stream.closed and stream.calls == 1
    assert stream.clock == pytest.approx(0.8)


@pytest.mark.parametrize(
    "reply,frame,budget,disabled",
    [(b"x" * 64, 100, 4096, True), (OTHER, 4096, 128, True), (OTHER, 4096, 4096, False)],
)
def test_fragment_or_event_flood_cannot_extend_absolute_wait(
    reply, frame, budget, disabled, monkeypatch
):
    stream = TimedSocket(reply)
    monkeypatch.setattr(
        mod, "time", SimpleNamespace(monotonic=lambda: stream.clock, sleep=stream.sleep)
    )
    monkeypatch.setattr(mod, "MAX_FRAME", frame)
    monkeypatch.setattr(mod, "MAX_BYTES_PER_WAIT", budget)
    hint = mod.WindowWake(stream)
    hint.accepted = True
    hint.wait(0.07, "editor")
    assert hint.wakes == 0 and stream.clock == pytest.approx(0.07)
    assert stream.closed == disabled and stream.calls <= 8


def test_repeated_wakes_without_matching_query_results_do_not_extend_deadline():
    class NoWindow:
        wakes = 0
        t = 0.0
        queries = 0

        def windows(self):
            self.queries += 1
            return [{"id": 923, "app_id": "different"}]

        def monotonic(self):
            return self.t

        def sleep(self, delay):
            self.t += delay

        def wait(self, delay, app_id):
            self.wakes += 1

    desktop = NoWindow()
    timing = {}
    assert collect(desktop, set(), "editor", 1, 1.0, desktop, timing) == ([], False)
    assert desktop.t == 1 and desktop.queries <= 10 and timing == {}


def test_disappeared_candidates_are_not_moved_and_excess_is_not_hidden():
    class Churn:
        reads = iter(([1], [2, 3]))

        def windows(self):
            return [{"id": n, "app_id": "x"} for n in next(self.reads)]

        def monotonic(self):
            return 0

        def sleep(self, delay):
            pass

    current, excess = collect(Churn(), set(), "x", 2, 10, None, {})
    assert excess and [w["id"] for w in current] == [2, 3]


@pytest.mark.parametrize("timeout,late", [(1.0, 1.1), (25.0, 5.1)])
def test_slow_query_cannot_admit_window_after_prior_deadline(timeout, late):
    class SlowAnswer:
        t = 0
        calls = 0

        def windows(self):
            self.calls += 1
            if self.calls == 1:
                return [{"id": 1, "app_id": "x"}]
            self.t = late
            return [{"id": 1, "app_id": "x"}, {"id": 2, "app_id": "x"}]

        def monotonic(self):
            return self.t

        def sleep(self, delay):
            self.t += delay

    rows, excess = collect(SlowAnswer(), set(), "x", 2, timeout, None, {})
    assert [w["id"] for w in rows] == [1] and not excess


def test_optional_stream_cleanup_cannot_mask_restore_result():
    class BrokenClose:
        def close(self):
            raise OSError("close failed")

    hint = mod.WindowWake(BrokenClose())
    assert hint.status == "awaiting-reply"
    hint.accepted = True
    assert hint.status == "accepted"
    hint.disable()
    hint.disable()
    assert hint.status == "unavailable" and hint.stream is None
