from __future__ import annotations

import asyncio
import json
import time

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from ..realtime.hub import topic_is_valid, to_json
from ..sensors.browser_device import BURST_BYTES, MAX_BYTES_PER_S, MAX_FRAME_BYTES
from .errors import AppError
from .security import origin_matches_host, websocket_allowed

router = APIRouter()


async def resolve_socket(websocket: WebSocket):
    """Checks origin and session token; returns (container, sandbox or None), or closes the socket and returns None."""
    origin = websocket.headers.get("origin")
    token = websocket.query_params.get("token")
    registry = getattr(websocket.app.state, "sandboxes", None)
    if registry is not None:
        if origin is not None and not origin_matches_host(origin, websocket.headers.get("host")):
            await websocket.close(code=1008, reason="origin_rejected")
            return None
        sandbox = registry.lookup(token)
        if sandbox is None:
            await websocket.close(code=1008, reason="invalid_session_token")
            return None
        return sandbox.container, sandbox
    container = websocket.app.state.container
    allowed, reason = websocket_allowed(origin, token, container.config.allowed_origins, container.config.session_token)
    if not allowed:
        await websocket.close(code=1008, reason=reason)
        return None
    return container, None


@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    resolved = await resolve_socket(websocket)
    if resolved is None:
        return
    container, sandbox = resolved
    await websocket.accept()
    if sandbox is not None:
        sandbox.sockets.add(websocket)
    hub = container.hub
    conn = await hub.register(websocket)
    sender = asyncio.create_task(hub.sender(conn))
    try:
        while True:
            text = await websocket.receive_text()
            try:
                message = json.loads(text)
            except ValueError:
                conn.offer(to_json(hub.envelope("status", "error", {"code": "bad_json", "message": "Messages must be JSON"})), False)
                continue
            if not isinstance(message, dict):
                continue
            kind = message.get("type")
            if kind == "subscribe":
                topics = [t for t in message.get("topics", []) if isinstance(t, str) and topic_is_valid(t)]
                conn.topics.update(topics)
                conn.offer(to_json(hub.envelope("status", "subscribed", {"topics": sorted(conn.topics)})), False)
            elif kind == "unsubscribe":
                for topic in message.get("topics", []):
                    conn.topics.discard(topic)
                conn.offer(to_json(hub.envelope("status", "subscribed", {"topics": sorted(conn.topics)})), False)
            elif kind == "heartbeat":
                hub.heartbeat(conn.client_id)
            elif kind == "estop":
                await asyncio.to_thread(container.control.emergency_stop, f"websocket:{conn.client_id}")
            elif kind == "ping":
                conn.offer(to_json(hub.envelope("status", "pong", {"client_id": conn.client_id})), False)
            else:
                conn.offer(to_json(hub.envelope("status", "error", {"code": "unknown_message", "message": f"Unknown message type {kind!r}"})), False)
    except WebSocketDisconnect:
        pass
    except RuntimeError:
        pass
    finally:
        hub.unregister(conn.client_id)
        sender.cancel()
        try:
            await sender
        except (asyncio.CancelledError, Exception):
            pass
        if sandbox is not None:
            sandbox.sockets.discard(websocket)
            sandbox.touch()


@router.websocket("/ws/serial/{sensor_id}")
async def serial_relay(websocket: WebSocket, sensor_id: str):
    """Raw serial bytes, as binary frames, of a board the browser reads with the Web Serial API."""
    resolved = await resolve_socket(websocket)
    if resolved is None:
        return
    container, sandbox = resolved
    sensors = container.sensors
    try:
        session, link, generation = sensors.attach_link(sensor_id)
    except AppError as exc:
        await websocket.close(code=1008, reason=exc.code)
        return
    await websocket.accept()
    if sandbox is not None:
        sandbox.sockets.add(websocket)
    allowance = float(BURST_BYTES)
    last = time.monotonic()
    try:
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                break
            data = message.get("bytes")
            if not data:
                continue
            if len(data) > MAX_FRAME_BYTES:
                await websocket.close(code=1008, reason="frame_too_large")
                break
            now = time.monotonic()
            allowance = min(float(BURST_BYTES), allowance + (now - last) * MAX_BYTES_PER_S) - len(data)
            last = now
            if allowance < 0:
                await websocket.close(code=1008, reason="too_much_data")
                break
            if not sensors.feed_link(session, link, generation, data):
                await websocket.close(code=1000, reason="sensor_disconnected")
                break
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        sensors.detach_link(session, link, generation)
        if sandbox is not None:
            sandbox.sockets.discard(websocket)
            sandbox.touch()
