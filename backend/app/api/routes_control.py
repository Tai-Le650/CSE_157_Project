from __future__ import annotations

from fastapi import APIRouter
from pydantic import ValidationError

from ..control.actions import allowlist_description, describe_action, parse_gesture_action
from ..schemas.control import ArmRequest, DisarmRequest, EmergencyStopRequest, TestActionRequest
from .deps import Container
from .errors import AppError, conflict

router = APIRouter(prefix="/api/control", tags=["control"])


@router.get("", summary="PC-control state: armed, Emergency Stop latch, counters, recent outcomes")
def state(c: Container) -> dict:
    return c.control.state()


@router.get("/allowlist", summary="Action types and keys that may ever reach the OS")
def allowlist() -> dict:
    return allowlist_description()


@router.post("/arm", summary="Explicitly arm PC control", description="Fails with 409 and a list of reasons unless PC control is enabled in Settings, Emergency Stop is reset, recognition runs with a trusted compatible model, the sensor streams, mappings are enabled and the control session is live.")
def arm(body: ArmRequest, c: Container) -> dict:
    return c.control.arm(body.control_session_id, body.confirm)


@router.post("/disarm", summary="Disarm PC control")
def disarm(body: DisarmRequest, c: Container) -> dict:
    return c.control.disarm(body.reason or "user")


@router.post("/emergency-stop", summary="Emergency Stop: disarm immediately, clear pending actions, latch until reset")
def emergency_stop(body: EmergencyStopRequest, c: Container) -> dict:
    return c.control.emergency_stop(body.source or "api")


@router.post("/reset", summary="Reset the Emergency Stop latch (does not re-arm)")
def reset(c: Container) -> dict:
    return c.control.reset_estop()


@router.post("/test-action", summary="Send one mapped action now, to check that it works in the target window", description="Only while armed. The action passes the same safety gate as a recognised gesture (Emergency Stop, heartbeat, allowlist); the result appears in the action history.")
def test_action(body: TestActionRequest, c: Container) -> dict:
    try:
        action = parse_gesture_action(body.action)
    except ValidationError:
        raise AppError("action_not_allowed", "That action is not on the allowlist", 422)
    if not c.control.armed:
        raise conflict("not_armed", "Arm PC control first; a test action goes through the same safety gate as a gesture")
    outcome = c.control.submit(body.label or "test", action, None, source="test")
    return {"outcome": outcome, "description": describe_action(action), "simulated": c.control.state()["simulated_actions"]}
