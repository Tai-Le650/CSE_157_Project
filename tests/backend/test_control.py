from __future__ import annotations

import threading
import time
import pytest
from pydantic import ValidationError

from app.control.actions import HotkeyAction, KeyAction, describe_action, parse_gesture_action
from app.control.executor import RecordingFakeBackend
from app.control.gate import GateInputs, gate_decision
from app.control.service import ControlService
from app.settings.service import AppSettings
from conftest import receive_until, wait_for


class FakeHub:
    def __init__(self):
        self.clients = {"tab1": time.monotonic()}
        self.messages = []

    def has_client(self, cid):
        return cid in self.clients

    def last_heartbeat(self, cid):
        return self.clients.get(cid)

    def publish(self, topic, type_, data):
        self.messages.append((topic, type_, data))


class FakeActivity:
    def __init__(self):
        self.entries = []

    def info(self, *a, **k):
        self.entries.append(("info", a))

    def warning(self, *a, **k):
        self.entries.append(("warning", a))

    def error(self, *a, **k):
        self.entries.append(("error", a))


class FakeSettings:
    def __init__(self, enabled=True, cooldown=0.5, heartbeat=3.0):
        base = AppSettings().model_dump()
        base["control"]["pc_control_enabled"] = enabled
        base["control"]["heartbeat_timeout_s"] = heartbeat
        base["inference"]["cooldown_s"] = cooldown
        self.current = AppSettings.model_validate(base)


def make_service(workspace="real", enabled=True, cooldown=0.5, heartbeat=3.0, factory=None, always_simulated=False):
    hub = FakeHub()
    backend = RecordingFakeBackend()
    svc = ControlService(hub, FakeActivity(), FakeSettings(enabled, cooldown, heartbeat), lambda: workspace, backend_factory=factory or (lambda: backend), enable_global_hotkey=False, always_simulated=always_simulated)
    svc.start()
    return svc, hub, backend


def gate(**overrides):
    base = dict(armed=True, estop_latched=False, generation_matches=True, session_alive=True, sensor_healthy=True, allowlisted=True, is_idle_label=False, cooldown_ok=True, repeat=False, activation_ok=True, workspace_matches=True)
    base.update(overrides)
    return gate_decision(GateInputs(**base))


def test_gate_blocks_each_condition():
    assert gate() == (True, "ok")
    assert gate(estop_latched=True)[1] == "emergency_stop_latched"
    assert gate(armed=False)[1] == "not_armed"
    assert gate(generation_matches=False)[1] == "stale_request"
    assert gate(session_alive=False)[1] == "control_session_lost"
    assert gate(sensor_healthy=False)[1] == "sensor_unhealthy"
    assert gate(allowlisted=False)[1] == "action_not_allowlisted"
    assert gate(is_idle_label=True)[1] == "idle_never_acts"
    assert gate(repeat=True)[1] == "repeat_detection"
    assert gate(cooldown_ok=False)[1] == "cooldown"
    assert gate(workspace_matches=False)[1] == "workspace_changed"


def test_allowlist_rejects_unsafe_actions():
    assert isinstance(parse_gesture_action({"type": "key", "key": "left"}), KeyAction)
    assert describe_action(HotkeyAction(modifiers=["shift", "ctrl"], key="tab")) == "Press Ctrl+Shift+Tab"
    for bad in (
        {"type": "key", "key": "win"},
        {"type": "key", "key": "delete"},
        {"type": "hotkey", "modifiers": ["alt"], "key": "f4"},
        {"type": "hotkey", "modifiers": ["ctrl", "shift"], "key": "esc"},
        {"type": "hotkey", "modifiers": ["win"], "key": "r"},
        {"type": "type_text", "text": "rm -rf"},
        {"type": "run", "command": "calc.exe"},
        {"type": "scroll", "notches": 0},
        {"type": "mouse_move", "dx": 5, "dy": 5},
    ):
        with pytest.raises(ValidationError):
            parse_gesture_action(bad)


def test_disarmed_service_never_executes():
    svc, _hub, backend = make_service()
    assert svc.submit("swipe_left", {"type": "key", "key": "left"}, "d1") == "preview"
    time.sleep(0.2)
    assert len(backend.calls) == 0
    svc.stop()


def test_armed_execution_cooldown_repeat_and_estop():
    svc, _hub, backend = make_service(cooldown=0.5)
    svc.arm("tab1", True)
    assert svc.submit("swipe_left", {"type": "key", "key": "left"}, "d1", sensor_id=None) == "queued"
    wait_for(lambda: len(backend.calls) == 1)
    svc.submit("swipe_left", {"type": "key", "key": "left"}, "d2")
    time.sleep(0.2)
    assert len(backend.calls) == 1
    assert svc.history[-1]["reason"] == "cooldown"
    time.sleep(0.55)
    svc.submit("swipe_left", {"type": "key", "key": "left"}, "d1")
    time.sleep(0.2)
    assert len(backend.calls) == 1
    assert svc.history[-1]["reason"] == "repeat_detection"
    svc.emergency_stop("test")
    assert svc.armed is False and svc.estop_latched
    assert svc.submit("swipe_right", {"type": "key", "key": "right"}, "d3") == "preview"
    with pytest.raises(Exception):
        svc.arm("tab1", True)
    svc.reset_estop()
    assert svc.armed is False
    svc.stop()


def test_estop_clears_pending_actions():
    svc, _hub, backend = make_service()
    svc.arm("tab1", True)
    with svc.lock:
        svc.submit("swipe_left", {"type": "key", "key": "left"}, "p1")
        assert len(svc.pending) == 1
        svc.emergency_stop("test")
        assert len(svc.pending) == 0
    time.sleep(0.2)
    assert len(backend.calls) == 0
    svc.stop()


def test_idle_never_acts_even_when_armed():
    svc, _hub, backend = make_service()
    svc.arm("tab1", True)
    assert svc.submit("idle", {"type": "key", "key": "space"}, "i1", is_idle=True) == "blocked"
    time.sleep(0.2)
    assert len(backend.calls) == 0
    svc.stop()


def test_session_loss_and_hardware_loss_disarm():
    svc, hub, _backend = make_service(heartbeat=1.0)
    svc.arm("tab1", True)
    hub.clients["tab1"] = time.monotonic() - 5
    wait_for(lambda: not svc.armed, timeout=2)
    assert svc.last_disarm_reason == "control_session_heartbeat_lost"
    hub.clients["tab1"] = time.monotonic()
    svc.arm("tab1", True)
    svc.on_client_closed("tab1")
    assert not svc.armed and svc.last_disarm_reason == "control_session_closed"
    svc.arm("tab1", True)
    svc.monitored_sensors = lambda: {"S1"}
    svc.on_sensor_event("stalled", "S2", {})
    assert svc.armed
    svc.on_sensor_event("lost", "S1", {})
    assert not svc.armed and svc.last_disarm_reason.startswith("sensor_lost")
    svc.stop()


def test_stale_request_dropped_after_rearm():
    from app.control.service import ActionRequest

    svc, _hub, backend = make_service()
    svc.arm("tab1", True)
    old_generation = svc.generation
    svc.disarm("user")
    svc.arm("tab1", True)
    stale = ActionRequest("r1", "swipe_left", KeyAction(key="left"), "s1", "gesture", None, old_generation, "real")
    with svc.wakeup:
        svc.pending.append(stale)
        svc.wakeup.notify_all()
    wait_for(lambda: svc.history and svc.history[-1]["reason"] == "stale_request")
    assert len(backend.calls) == 0
    svc.stop()


def test_demo_mode_never_builds_real_backend():
    def forbidden():
        raise AssertionError("real OS backend must not be constructed in Demo Mode")

    svc, _hub, _backend = make_service(workspace="demo", factory=forbidden)
    svc.arm("tab1", True)
    svc.submit("swipe_left", {"type": "hotkey", "modifiers": ["ctrl"], "key": "tab"}, "x1")
    wait_for(lambda: svc.counters["simulated"] == 1)
    assert svc.counters["executed"] == 0
    assert svc.history[-1]["outcome"] == "simulated"
    svc.stop()


def test_online_control_simulates_actions_with_a_real_board():
    def forbidden():
        raise AssertionError("the online server must never build a real OS backend")

    svc, _hub, _backend = make_service(workspace="real", factory=forbidden, always_simulated=True)
    assert svc.state()["simulated_actions"] is True
    svc.arm("tab1", True)
    svc.submit("swipe_left", {"type": "key", "key": "left"}, "o1")
    wait_for(lambda: svc.counters["simulated"] == 1)
    assert svc.counters["executed"] == 0
    assert svc.history[-1]["outcome"] == "simulated"
    svc.stop()


def test_disabled_by_default_and_prerequisites_reported(api):
    with api.ws() as ws:
        client_id = ws.receive_json()["data"]["client_id"]
        response = api.post("/api/control/arm", {"control_session_id": client_id, "confirm": True})
        assert response.status_code == 409
        reasons = response.json()["error"]["details"]["reasons"]
        assert any("disabled in Settings" in r for r in reasons)
        assert any("Live Recognition" in r for r in reasons)
        api.patch("/api/settings", {"values": {"control": {"pc_control_enabled": True}}})
        response = api.post("/api/control/arm", {"control_session_id": client_id, "confirm": False})
        reasons = response.json()["error"]["details"]["reasons"]
        assert any("confirmation" in r for r in reasons)
        assert not any("disabled in Settings" in r for r in reasons)
    state = api.get("/api/control").json()
    assert state["armed"] is False and state["pc_control_enabled"] is True


def test_setting_and_mode_changes_republish_control_state(api):
    with api.ws() as ws:
        ws.receive_json()
        ws.send_json({"type": "subscribe", "topics": ["status"]})
        receive_until(ws, lambda m: m["type"] == "subscribed")
        api.patch("/api/settings", {"values": {"control": {"pc_control_enabled": True}}})
        allowed = receive_until(ws, lambda m: m["type"] == "control" and m["data"]["pc_control_enabled"] is True)
        assert allowed["data"]["simulated_actions"] is False
        api.post("/api/settings/demo-mode", {"enabled": True, "confirm": True})
        demo = receive_until(ws, lambda m: m["type"] == "control" and m["data"]["simulated_actions"] is True)
        assert demo["data"]["workspace"] == "demo"
        assert demo["data"]["armed"] is False


def test_websocket_estop_latches(api):
    with api.ws() as ws:
        ws.receive_json()
        ws.send_json({"type": "estop"})
        wait_for(lambda: api.get("/api/control").json()["estop_latched"])
    assert api.get("/api/status").json()["estop_latched"] is True
    api.post("/api/control/reset")
    assert api.get("/api/control").json()["estop_latched"] is False


def test_mapping_profiles_and_simulation(api):
    profiles = {p["profile_id"]: p for p in api.get("/api/mappings/profiles").json()}
    legacy = profiles["legacy-cli"]
    assert legacy["read_only"] is True
    assert {m["label_id"]: m["action"] for m in legacy["mappings"]} == {"flick_up": {"type": "key", "key": "space"}, "swipe_left": {"type": "key", "key": "left"}, "swipe_right": {"type": "key", "key": "right"}}
    browser = profiles["browser-navigation"]
    assert browser["active"] is True
    assert all(m["enabled"] is False for m in browser["mappings"])
    assert api.put("/api/mappings/profiles/legacy-cli/labels/swipe_left", {"action": {"type": "key", "key": "up"}, "enabled": True}).status_code == 409
    assert api.put("/api/mappings/profiles/browser-navigation/labels/idle", {"action": {"type": "key", "key": "up"}, "enabled": True}).status_code == 422
    assert api.put("/api/mappings/profiles/browser-navigation/labels/swipe_left", {"action": {"type": "key", "key": "win"}, "enabled": True}).status_code == 422
    copy = api.post("/api/mappings/profiles", {"name": "mine", "copy_from": "legacy-cli"}).json()
    assert len(copy["mappings"]) == 3 and all(not m["enabled"] for m in copy["mappings"])
    simulated = api.post("/api/mappings/simulate", {"action": {"type": "scroll", "notches": -3}}).json()
    assert simulated == {"label_id": None, "mapped": True, "action": {"type": "scroll", "notches": -3}, "description": "Would scroll down 3 notches", "executed": False, "simulated": True}
    unmapped = api.post("/api/mappings/simulate", {"label_id": "swipe_left"}).json()
    assert unmapped["mapped"] is False


def test_hotkey_stop_from_its_own_thread_does_not_raise():
    from app.control.hotkey import GlobalHotkey

    hotkey = GlobalHotkey("ctrl+alt+backspace", lambda: None)
    hotkey.thread = threading.current_thread()
    hotkey.thread_id = 1
    posted = []
    hotkey._post_quit = lambda: posted.append(True)
    hotkey.stop()
    assert posted == [True] and hotkey.thread is None


def test_emergency_stop_from_two_paths_is_logged_once():
    svc, hub, _backend = make_service()
    svc.arm("tab1", True)
    svc.emergency_stop("websocket:tab1")
    svc.emergency_stop("ui_button")
    stops = [e for e in svc.activity.entries if "EMERGENCY STOP" in e[1][1]]
    assert len(stops) == 1
    assert svc.estop_reason == "websocket:tab1" and svc.estop_latched and not svc.armed
    svc.stop()


def test_gesture_cooldown_compares_when_the_gestures_happened():
    svc, _hub, backend = make_service(cooldown=0.5)
    svc.arm("tab1", True)
    t0 = time.perf_counter() - 2.0
    svc.submit("swipe_left", {"type": "key", "key": "left"}, "g1", event_time=t0)
    wait_for(lambda: len(backend.calls) == 1)
    # Delivered late and back to back, but performed 0.6 s apart: allowed.
    svc.submit("swipe_left", {"type": "key", "key": "left"}, "g2", event_time=t0 + 0.6)
    wait_for(lambda: len(backend.calls) == 2)
    svc.submit("swipe_left", {"type": "key", "key": "left"}, "g3", event_time=t0 + 0.7)
    wait_for(lambda: svc.history[-1]["detection_id"] == "g3")
    assert len(backend.calls) == 2 and svc.history[-1]["reason"] == "cooldown"
    svc.stop()


def test_test_action_requires_arming_and_the_allowlist(api):
    refused = api.post("/api/control/test-action", {"action": {"type": "hotkey", "modifiers": ["alt"], "key": "left"}, "label": "swipe_right"})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "not_armed"
    unsafe = api.post("/api/control/test-action", {"action": {"type": "hotkey", "modifiers": ["alt"], "key": "f4"}})
    assert unsafe.status_code == 422


def test_keyboard_events_carry_scan_codes_and_extended_flags():
    from app.control.keyboard_win import KEYEVENTF_EXTENDEDKEY, key_downs

    scan = {0x12: 0x38, 0x25: 0x4B, 0x11: 0x1D, 0x52: 0x13}.__getitem__
    assert key_downs(["alt"], "left", scan) == [(0x12, 0x38, 0), (0x25, 0x4B, KEYEVENTF_EXTENDEDKEY)]
    assert key_downs(["ctrl"], "r", scan) == [(0x11, 0x1D, 0), (0x52, 0x13, 0)]


def test_keyboard_releases_modifiers_when_a_key_cannot_be_sent(monkeypatch):
    from app.control import keyboard_win

    sent = []

    def fake_send(_user32, vk, scan, flags):
        if vk == 0x25 and not flags & keyboard_win.KEYEVENTF_KEYUP:
            raise OSError(5, "blocked")
        sent.append((vk, flags))

    monkeypatch.setattr(keyboard_win, "_send", fake_send)
    monkeypatch.setattr(keyboard_win, "_dll", lambda: type("User32", (), {"MapVirtualKeyW": staticmethod(lambda vk, kind: 0)})())
    monkeypatch.setattr(keyboard_win, "HOLD_S", 0)
    with pytest.raises(OSError):
        keyboard_win.press("left", ["alt"])
    assert sent == [(0x12, 0), (0x12, keyboard_win.KEYEVENTF_KEYUP)]
