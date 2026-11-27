# WebSocket protocol

One WebSocket per browser tab carries live data and state changes: `ws://127.0.0.1:8000/ws?token=<session token>`.

## Connecting

1. `GET /api/session` returns the per-launch token.
2. Open `/ws?token=<token>`. The server checks the `Origin` header against the same allowlist as REST, and the token. On failure it closes with code **1008** and reason `origin_rejected` or `invalid_session_token`. The frontend then fetches a fresh token before reconnecting.
3. The first message is `hello`, carrying a `client_id` and a full state snapshot (the same data as `GET /api/snapshot`). After every reconnect the client rebuilds its state from this snapshot.

The `client_id` doubles as the **control session**: arming PC control is tied to the tab that armed it. See [control-safety.md](control-safety.md).

## Envelope

Every server message uses the same envelope:

```json
{ "v": 1, "type": "samples", "topic": "samples:S1", "seq": 1234, "ts": 1762300000.123, "data": { } }
```

| Field | Meaning |
|---|---|
| `v` | Protocol version (1) |
| `type` | Message type, listed below |
| `topic` | Topic the message was published on |
| `seq` | Server-wide increasing sequence number |
| `ts` | Server time (Unix seconds) when the message was created |
| `data` | Payload |

## Client messages

| Message | Effect |
|---|---|
| `{"type":"subscribe","topics":["predictions","samples:S1"]}` | Add topics. Unknown topic prefixes are ignored. The server answers `subscribed` with the full topic list |
| `{"type":"unsubscribe","topics":["samples:S1"]}` | Remove topics. The server answers `subscribed` |
| `{"type":"heartbeat"}` | Keeps the control session alive. The frontend sends one every second and also answers server messages with one (at most every 0.9 s), because browsers slow timers in background tabs but still deliver socket messages |
| `{"type":"estop"}` | Emergency Stop fast path (same effect as `POST /api/control/emergency-stop`) |
| `{"type":"ping"}` | Server answers `pong` |

Invalid JSON or an unknown message type gets an `error` message on the `status` topic. The connection stays open.

## Topics

A client subscribes to exact topics such as `samples:S1`, or to all topics with a prefix using `samples:*`.

| Topic | Message types | Content |
|---|---|---|
| `status` | `hello`, `status`, `settings`, `control`, `subscribed`, `pong`, `error` | System status (every second and on change), persisted settings after each change, PC-control state after each change |
| `connections` | `connections` | Sensor list with status, counters, clock epochs and measured rates |
| `samples:<sensor>` | `samples` | Batched samples (see below) |
| `predictions` | `prediction`, `recognition` | Every recognition window (probabilities, smoothed score, gating state) and recognizer state |
| `detections` | `detection` | Accepted gestures with mapped action and outcome |
| `actions` | `action` | Outcome of each action request (executed, simulated, blocked with reason) |
| `training` | `training` | Training job progress and results |
| `recorder` | `recorder` | Recorder state and staged trials |
| `log` | `log` | Activity log entries |
| `sound` | `sound` | Sound-activation state and recent levels (Demo Mode only) |
| `cursor` | `cursor` | Cursor-mode state |
| `sync` | `sync` | Two-sensor clock alignment |
| `spectra:<sensor>` | (none yet) | Reserved. Live spectra are requested with `POST /api/analysis/spectrum` (`source: "live"`) |

### Sample batches

Samples are batched every 50 ms per sensor:

```json
{
  "sensor_id": "S1", "simulated": false, "epoch": 1,
  "t_us": [1000000, 1009615],
  "ax": [0.01, 0.02], "ay": [0.0, 0.0], "az": [1.0, 0.99],
  "gx": [0.5, 0.4], "gy": [0.0, 0.1], "gz": [-0.2, -0.1]
}
```

- `t_us` is the device timestamp after unwrapping, in microseconds. Rows flagged as glitches, duplicates or out-of-order are not sent.
- `epoch` changes when the device clock restarts (board reset). The frontend clears its chart buffer on a new epoch.
- Units are the source units: g and deg/s.

## Back-pressure

Each client has two queues:

- **Priority** (never dropped): everything except samples.
- **Frames** (droppable): sample batches, at most 40 per client. When a slow tab falls behind, the oldest frames are dropped and counted in `ui_frames_dropped` (shown by `GET /api/advanced/performance`).

Dropping only affects that tab's display. Recording, inference and the other tabs still get every sample. If the backend cannot hand samples to the WebSocket layer at all (more than 4 000 pending per sensor), the excess is counted as `ui_samples_dropped`.

## Serial relay

A board plugged into the browser's computer reaches the server through a second socket per board: `/ws/serial/<sensor id>?token=<session token>`. The online version uses it because its server cannot open COM ports (see [hosting.md](hosting.md)). The local app accepts it too, with the same token and origin checks as `/ws`, but its frontend reads COM ports directly instead.

1. `POST /api/sensors` with `"browser": true` creates the sensor. Its port is `browser://<sensor id>`, and it waits for data.
2. The page reads the board with the Web Serial API and sends every chunk it reads, unchanged, as a **binary** frame. The server ignores text frames and never sends messages on this socket.
3. The bytes go through the same parser, timestamp checks and clock alignment as a COM port. Receive times are taken when the server reads the bytes, so they include the network delay; recordings and recognition use the device timestamps, as for a local board.

| Close code | Reason | Why |
|---|---|---|
| 1008 | `origin_rejected`, `invalid_session_token` | As for `/ws` |
| 1008 | `not_found`, `not_a_browser_sensor`, `sensor_not_connected` | No such sensor, it is not relayed by a browser, or it is disconnected (reconnect it with `POST /api/sensors/{id}/reconnect` first) |
| 1008 | `frame_too_large` | A frame over 16 KiB |
| 1008 | `too_much_data` | More than about 20 000 bytes/s, with bursts up to 40 000 bytes allowed; the firmware sends about 5 000 bytes/s |
| 1000 | `sensor_disconnected` | The sensor was disconnected or removed, or a newer relay for the same sensor (another tab, or a reload) took over |

When the relay socket closes for any reason, the sensor becomes *disconnected* with error code `browser_disconnected`. The server does not retry, because only the browser can reopen the port. Reconnecting means asking the browser for the board again, calling `POST /api/sensors/{id}/reconnect`, and opening a new relay socket.

## Frontend client

`frontend/src/services/ws.ts`:

- Reconnects with exponential backoff (800 ms, then up to 10 s) and re-subscribes to every topic in use.
- Reference-counts subscriptions: the first listener for a topic sends `subscribe`, and the last one to leave sends `unsubscribe`.
- `useLiveSamples` first loads up to 60 s of history from `GET /api/sensors/{id}/buffer?fmt=json`, then applies live batches that arrived in the meantime, skipping samples it already holds.

`frontend/src/services/webSerial.ts` runs the serial relay: it opens the board chosen in the browser's port chooser, relays each chunk it reads, and closes the port when the relay socket closes or the board is unplugged.
