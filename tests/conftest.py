from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import pytest
import serial
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.main import create_app
from app.settings.config import AppConfig
from app.settings.paths import AppPaths

BASE_URL = "http://127.0.0.1:8000"
ORIGIN = "http://127.0.0.1:5173"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
REFERENCE_RECORDINGS = ROOT.parent / "imu_capture" / "recordings"
WINDOWS_USB_DROP = "ClearCommError failed (PermissionError(13, 'The device does not recognize the command.', None, 22))"


def wait_for(predicate, timeout: float = 5.0, interval: float = 0.02):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = predicate()
        if last:
            return last
        time.sleep(interval)
    raise AssertionError(f"Condition not met within {timeout} s (last value: {last!r})")


def build_config(base: Path, **overrides) -> AppConfig:
    paths = AppPaths.for_tests(base, reference_root=overrides.pop("reference_root", None))
    options = dict(
        paths=paths,
        enable_os_control=False,
        enable_global_hotkey=False,
        serve_frontend=False,
        log_to_file=False,
        health_interval_s=0.1,
        ui_flush_interval_s=0.02,
    )
    options.update(overrides)
    return AppConfig(**options)


class Api:
    def __init__(self, client: TestClient):
        self.client = client
        self.token = client.get("/api/session").json()["token"]
        self.headers = {"x-session-token": self.token}

    @property
    def container(self):
        return self.client.app.state.container

    def get(self, path, **kw):
        return self.client.get(path, **kw)

    def post(self, path, json=None, **kw):
        return self.client.post(path, json=json, headers={**self.headers, **kw.pop("headers", {})}, **kw)

    def put(self, path, json=None, **kw):
        return self.client.put(path, json=json, headers={**self.headers, **kw.pop("headers", {})}, **kw)

    def patch(self, path, json=None, **kw):
        return self.client.patch(path, json=json, headers={**self.headers, **kw.pop("headers", {})}, **kw)

    def delete(self, path, **kw):
        return self.client.delete(path, headers={**self.headers, **kw.pop("headers", {})}, **kw)

    def ws(self, origin: str | None = ORIGIN):
        headers = {"origin": origin} if origin else {}
        return self.client.websocket_connect(f"ws://127.0.0.1:8000/ws?token={self.token}", headers=headers)

    def enable_demo(self):
        response = self.post("/api/settings/demo-mode", {"enabled": True, "confirm": True})
        assert response.status_code == 200, response.text
        return response.json()

    def connect_demo(self, sensor_id="1", rate=100.0, auto=False, hand="right"):
        response = self.post("/api/sensors", {"sensor_id": sensor_id, "simulated": True, "demo_rate_hz": rate, "demo_auto": auto, "hand": hand})
        assert response.status_code == 201, response.text
        return response.json()


@pytest.fixture
def config_factory(tmp_path):
    def factory(**overrides):
        return build_config(tmp_path, **overrides)

    return factory


@pytest.fixture
def app_factory(config_factory):
    def factory(**overrides):
        return create_app(config_factory(**overrides))

    return factory


@pytest.fixture
def api(app_factory):
    app = app_factory()
    with TestClient(app, base_url=BASE_URL) as client:
        yield Api(client)


def receive_until(ws, predicate, limit: int = 400):
    for _ in range(limit):
        message = ws.receive_json()
        if predicate(message):
            return message
    raise AssertionError("Expected WebSocket message not received")


class DroppingPort:
    """Streams what the test writes until drop(), then fails like pyserial on Windows when the USB device vanishes."""

    def __init__(self):
        self.data = bytearray()
        self.dropped = False

    def write(self, data: bytes) -> None:
        self.data.extend(data)

    def drop(self) -> None:
        self.dropped = True

    def _check(self) -> None:
        if self.dropped:
            raise serial.SerialException(WINDOWS_USB_DROP)

    @property
    def in_waiting(self) -> int:
        self._check()
        return len(self.data)

    def read(self, size: int = 1) -> bytes:
        self._check()
        if not self.data:
            time.sleep(0.01)
            return b""
        chunk = bytes(self.data[:size])
        del self.data[:size]
        return chunk

    def close(self) -> None:
        pass


class FlakyPorts:
    """Opens DroppingPorts; after a drop the COM port is missing for `missing_opens` attempts, as when Windows re-enumerates the board."""

    def __init__(self, missing_opens: int = 3):
        self.ports: list[DroppingPort] = []
        self.missing_opens = missing_opens
        self.failed_opens = 0

    def __call__(self, port: str, baud: int):
        if self.ports and self.ports[-1].dropped and self.failed_opens < self.missing_opens:
            self.failed_opens += 1
            raise serial.SerialException(f"could not open port '{port}': FileNotFoundError(2, 'The system cannot find the file specified.', None, 2)")
        handle = DroppingPort()
        self.ports.append(handle)
        return handle


class BurstyStream(threading.Thread):
    """Feeds a port like the XIAO MG24's USB bridge: a sample is measured every 10 ms but lines arrive in bursts.

    Device timestamps follow the host clock, so a test can make the sensor "move" (gz = 300 deg/s) during a
    perf_counter_ns interval and check where that motion lands.
    """

    def __init__(self, port, burst_s: float = 0.7, start_us: int = 1_000_000):
        super().__init__(daemon=True)
        self.port = port
        self.burst_ns = int(burst_s * 1e9)
        self.start_us = start_us
        self.motion: list[tuple[int, int]] = []
        self.lock = threading.Lock()
        self.stop_event = threading.Event()

    def move(self, start_ns: int, end_ns: int) -> None:
        with self.lock:
            self.motion.append((start_ns, end_ns))

    def run(self) -> None:
        t0 = time.perf_counter_ns()
        k = 0
        pending: list[str] = []
        next_flush = t0 + self.burst_ns
        while not self.stop_event.is_set():
            now = time.perf_counter_ns()
            while t0 + k * 10_000_000 <= now:
                measured = t0 + k * 10_000_000
                with self.lock:
                    moving = any(a <= measured <= b for a, b in self.motion)
                gz = 300.0 if moving else 0.5
                pending.append(f"{self.start_us + (measured - t0) // 1000},0.010,-0.020,0.990,0.50,-1.10,{gz:.2f}\n")
                k += 1
            if now >= next_flush:
                if pending:
                    self.port.write("".join(pending).encode())
                    pending.clear()
                next_flush += self.burst_ns
            time.sleep(0.002)

    def stop(self) -> None:
        self.stop_event.set()
        self.join(timeout=2)
