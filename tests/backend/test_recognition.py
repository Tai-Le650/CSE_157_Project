from __future__ import annotations

import time
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.ml.features.registry import WindowRejected
from app.ml.inference import window_ends
from conftest import BASE_URL, Api, BurstyStream, FlakyPorts, wait_for


def test_window_ends_follow_device_time_one_hop_at_a_time():
    ends, next_end, restarted = window_ends(None, 5_000_000, 100_000, 1_500_000)
    assert ends == [5_000_000] and next_end == 5_100_000 and restarted
    ends, next_end, restarted = window_ends(5_100_000, 5_750_000, 100_000, 1_500_000)
    assert ends == [5_100_000 + i * 100_000 for i in range(7)] and next_end == 5_800_000 and not restarted
    assert window_ends(5_800_000, 5_750_000, 100_000, 1_500_000) == ([], 5_800_000, False)
    ends, _next, restarted = window_ends(5_800_000, 9_000_000, 100_000, 1_500_000)
    assert ends == [9_000_000] and restarted
    ends, _next, restarted = window_ends(9_100_000, 2_000_000, 100_000, 1_500_000)
    assert ends == [2_000_000] and restarted


class SwipeFeature:
    version = "stub-gz-v1"

    def window_features(self, t_us, values, start_us, window_s, src_dir):
        inside = (t_us >= start_us) & (t_us <= start_us + window_s * 1e6)
        if int(inside.sum()) < 5:
            raise WindowRejected("insufficient_samples", "too few samples")
        return np.array([np.max(np.abs(values[inside, 5]))])


class SwipeEstimator:
    def predict_proba(self, rows):
        return np.array([[0.0, 1.0] if row[0] > 100 else [1.0, 0.0] for row in rows])


def stub_model():
    return SimpleNamespace(model_id="stub", name="stub swipe model", feature=SwipeFeature(), window_s=0.5, labels=["idle", "swipe_left"], idle_labels=["idle"], source="test", rate_requirements={}, estimator=SwipeEstimator(), workspace="real")


@pytest.fixture
def rec_api(app_factory):
    ports = FlakyPorts()
    app = app_factory(serial_opener=ports, reconnect_delay_s=0.05, reconnect_max_delay_s=0.05)
    with TestClient(app, base_url=BASE_URL) as client:
        api = Api(client)
        api.ports = ports
        api.container.registry.load = lambda _model_id: stub_model()
        api.streams = []
        yield api
        api.post("/api/recognition/stop")
        for stream in api.streams:
            stream.stop()


def feed(api, port_index: int, start_us: int = 1_000_000) -> BurstyStream:
    port = wait_for(lambda: len(api.ports.ports) > port_index and api.ports.ports[port_index])
    stream = BurstyStream(port, start_us=start_us)
    api.streams.append(stream)
    stream.start()
    return stream


def recognition(api) -> dict:
    return api.get("/api/recognition").json()


def test_bursty_usb_delivery_still_scores_every_hop_and_detects(rec_api):
    rec_api.post("/api/sensors", {"sensor_id": "S1", "port": "COM5"})
    stream = feed(rec_api, 0)
    wait_for(lambda: rec_api.get("/api/sensors/S1").json()["status"] == "streaming", timeout=5)
    started = rec_api.post("/api/recognition/start", {"model_id": "stub", "sensor_id": "S1", "hop_s": 0.1, "smoothing_k": 1, "debounce_n": 1})
    assert started.status_code == 200, started.text
    time.sleep(1.5)
    now = time.perf_counter_ns()
    stream.move(now, now + 300_000_000)
    detections = wait_for(lambda: recognition(rec_api)["detections"], timeout=5)
    assert detections[0]["label"] == "swipe_left"
    time.sleep(1.0)
    state = recognition(rec_api)
    elapsed = time.time() - state["started_at"]
    # One window per 0.1 s of sensor time even though samples arrive 0.7 s at a time (minus the burst still in flight).
    assert state["counters"]["windows"] >= (elapsed - 0.8) / 0.1 - 2
    assert state["counters"].get("skipped_stale", 0) == 0
    assert state["last_prediction"]["windows_in_batch"] >= 1


def test_recognition_keeps_running_through_a_usb_drop_and_resumes(rec_api):
    rec_api.post("/api/sensors", {"sensor_id": "S1", "port": "COM5"})
    first = feed(rec_api, 0)
    wait_for(lambda: rec_api.get("/api/sensors/S1").json()["status"] == "streaming", timeout=5)
    assert rec_api.post("/api/recognition/start", {"model_id": "stub", "sensor_id": "S1"}).status_code == 200
    wait_for(lambda: recognition(rec_api)["counters"].get("windows", 0) > 0, timeout=5)
    first.stop()
    rec_api.ports.ports[0].drop()
    waiting = wait_for(lambda: (s := recognition(rec_api))["message"].startswith("Sensor") and s, timeout=5)
    assert waiting["running"] is True
    feed(rec_api, 1, start_us=50_000_000)
    wait_for(lambda: rec_api.get("/api/sensors/S1").json()["status"] == "streaming", timeout=5)
    before = recognition(rec_api)["counters"]["windows"]
    state = wait_for(lambda: (s := recognition(rec_api))["counters"]["windows"] > before + 5 and s, timeout=6)
    assert state["running"] is True
    assert state["counters"].get("restarts", 0) >= 1


def test_recognition_stops_when_the_user_disconnects(rec_api):
    rec_api.post("/api/sensors", {"sensor_id": "S1", "port": "COM5"})
    feed(rec_api, 0)
    wait_for(lambda: rec_api.get("/api/sensors/S1").json()["status"] == "streaming", timeout=5)
    assert rec_api.post("/api/recognition/start", {"model_id": "stub", "sensor_id": "S1"}).status_code == 200
    rec_api.post("/api/sensors/S1/disconnect")
    state = wait_for(lambda: (s := recognition(rec_api))["running"] is False and s, timeout=5)
    assert "disconnected" in state["message"]
