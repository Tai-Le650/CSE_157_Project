from __future__ import annotations

import threading
import time

import pytest

from app.sensors.browser_device import BrowserLinkLost, BrowserSerial
from app.sensors.stream import describe_serial_error


def test_relayed_bytes_are_read_in_order_and_an_empty_read_waits_briefly():
    link = BrowserSerial(timeout=0.05)
    assert link.feed(b"t_us,ax,ay,az,gx,gy,gz\n1000,")
    assert link.feed(b"0.1,0.2,0.3,0.4,0.5,0.6\n")
    assert link.in_waiting == 52
    assert link.read(link.in_waiting) == b"t_us,ax,ay,az,gx,gy,gz\n1000,0.1,0.2,0.3,0.4,0.5,0.6\n"
    started = time.perf_counter()
    assert link.read(1) == b""
    assert 0.03 < time.perf_counter() - started < 1.0


def test_a_waiting_read_wakes_up_as_soon_as_bytes_arrive():
    link = BrowserSerial(timeout=5.0)
    timer = threading.Timer(0.05, lambda: link.feed(b"abc"))
    timer.start()
    started = time.perf_counter()
    assert link.read(10) == b"abc"
    assert time.perf_counter() - started < 2.0
    timer.join()


def test_a_lost_link_drains_what_was_relayed_then_reports_the_loss():
    link = BrowserSerial()
    assert link.feed(b"12345\n")
    link.mark_lost()
    assert link.feed(b"67890\n") is False
    assert link.read(100) == b"12345\n"
    with pytest.raises(BrowserLinkLost) as lost:
        link.read(1)
    error = describe_serial_error(lost.value, during="read")
    assert error["code"] == "browser_disconnected"
    assert "Reconnect" in error["hint"]


def test_the_link_ends_instead_of_cutting_lines_when_the_reader_falls_behind():
    link = BrowserSerial(max_buffer_bytes=10)
    assert link.feed(b"123456\n")
    assert link.feed(b"7890\n") is False
    assert link.read(100) == b"123456\n"
    with pytest.raises(BrowserLinkLost, match="fell behind"):
        link.read(1)


def test_a_closed_link_accepts_and_returns_nothing():
    link = BrowserSerial()
    link.close()
    assert link.feed(b"x") is False
    with pytest.raises(OSError):
        link.read(1)
