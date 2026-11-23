# Hardware

## Supported setup

- Seeed Studio **XIAO MG24 Sense** (the Sense variant, with the LSM6DS3TR-C IMU), one or two boards.
- USB-C **data** cable to the Windows PC. Each board appears as its own COM port.
- Firmware: `firmware/gesture_stream/gesture_stream.ino`, unchanged. Flash it as described in the main README.

## What the firmware sends

| Property | Value | Consequence in the app |
|---|---|---|
| Baud | 115200 | Default baud in the connect form and Settings |
| Header | `t_us,ax,ay,az,gx,gy,gz`, printed **once at boot** | The board does not always reset when the port opens, so the header is often missed. Headerless 7-field lines are accepted, and the sensor card says the column order is assumed |
| Timestamp | `micros()` (32-bit) | Wraps every 2³² µs ≈ 71.6 minutes. The classifier unwraps it (tested with fixtures only, not on hardware yet) |
| IMU output data rate | 104 Hz | |
| Polling | every 10 ms on a fixed schedule | About 100 rows/s on the serial port. The app reports the rate it measures from device timestamps, not 104 Hz |
| Sending | queued lines go out in short groups, each followed by at least 15 ms of serial silence | Rows reach the PC about 15–40 ms after they are measured (see below) |
| Ranges | ±16 g, ±2000 deg/s | |
| Decimals | 3 | |
| Startup failure | `ERROR: IMU initialization failed`, repeated every second | Shown as a device error on the sensor card |

The firmware has no sequence numbers, so dropped samples can only be estimated from timestamp gaps. The app reports measured invalid counts and estimated drops separately.

### Why the firmware sends in groups (USB bridge timing)

The MG24 has no USB of its own. A SAMD11 chip on the board bridges its serial port to USB, and that chip's firmware (free-dap) forwards serial bytes in 64-byte USB packets. It sends a partly filled packet only after **10 ms without serial traffic**. A sketch that prints one line every 10 ms never leaves that much silence, so the bridge only ever sends full packets, and Windows completes a read only when its 4 KB buffer is full. Measured on this project's board running `imu_capture.ino`: rows arrived in 4 KB chunks (about 70 rows) every **0.67–0.70 s**, in every saved recording and in a live read of COM5.

Effects before the fix: gestures acted 0.3–0.7 s late; Live Recognition saw a new window position only every 0.7 s; and the recorder, which used to select a trial's rows by arrival time, saved trials that started about 0.7 s before the GO cue, so 50 of 200 saved gesture trials ended mid-gesture. The app now selects trial rows and recognition windows by the sensor's own timestamps (mapped to the PC clock from the fastest-arriving samples), so it stays correct even with bursty delivery. The firmware change removes the delay itself.

Check delivery after flashing: `.\.venv\Scripts\python.exe src\check_stream.py --port COM5` prints the largest gap between received rows (it should be well under 100 ms), and the sensor card shows **Arrival gap** with a warning above 150 ms. If gaps stay large, increase `QUIET_US` in the sketch.

### USB drops

Windows reports `ClearCommError failed … The device does not recognize the command` when the board's USB device disappears (cable or connector, USB port, power, or the bridge chip resetting). The COM port can stay missing for many seconds. The app shows **USB connection dropped**; with auto-reconnect on (the default) it keeps retrying (every 2 s, then every 5 s) until the port returns, and Live Recognition resumes on its own. PC control stays disarmed until you arm it again. If drops are frequent, try another data cable, plug the board straight into the PC (no hub), and strain-relieve the cable on the wrist strap.

### Other sketches in the project folder (reference only)

- `imu_capture/imu_capture.ino`: header `time_us,…`, a 9615 µs schedule (about 104 Hz), ±4 g / ±500 deg/s, 4 decimals, and it skips catch-up samples. Its three recordings measure a median of 104.01 Hz, with 1–3 corrupted timestamps each (see [validation-repair.md](validation-repair.md)). It prints one line per sample, so its data reaches the PC in ~0.7 s bursts (see above), and fast twists and flicks exceed its ±500 deg/s range.
- Lab 5 data (`Project Proposal Report/Le_Tai_lab05/data`) measures 104.00 Hz for both 104 Hz and 416 Hz output data rates, because that sketch also polls on a fixed schedule.
- The app accepts files from both sketches, but a dataset mixing very different rates is flagged.

## Using a board in the app

1. Close Arduino Serial Monitor/Plotter and the CLI scripts. Only one program can own a COM port.
2. Sensor Connections → pick the COM port → baud 115200 → set a sensor ID (for example `R` or `S1`) and the hand it is worn on → **Connect**.
3. The card should show *streaming*, a device rate near 100 Hz, and counters for lines, samples, malformed lines and clock events.
4. Strap the board firmly in the same position every session. Start a **new recording session** in the Gesture Recorder every time you re-mount it; evaluation keeps sessions apart.

Unplugging the board (or a USB drop) disarms PC control. With auto-reconnect (Settings → Acquisition, on by default) the card shows *reconnecting* and the app retries until the port returns; Live Recognition then resumes, but PC control is never re-armed automatically. With auto-reconnect off, the card shows *disconnected* and Live Recognition stops.

## Two sensors

- **Dual-sensor recording:** select two streaming sensors in the recorder. Each sensor gets its own file and clock, linked by a shared capture ID.
- **Clock alignment:** each board's clock is mapped to the host clock from the lower envelope of receive delays. **Measure alignment** (Sensor Connections) asks you to tap both boards together about once per second and reports the measured error.
- **Combined two-sensor inference is not implemented.** The sync gate records whether a measured alignment would allow it (error at most 20 ms), so that decision can be made on evidence later.

## Features that need different firmware

| Feature | Status | What is needed |
|---|---|---|
| Sound activation | Unavailable with real hardware; works with a labelled simulated microphone in Demo Mode | Firmware that streams a microphone level alongside the IMU lines on the same link, for example `M,<t_us>,<level>`, with its own device timestamps, plus a documented line format. The Lab 4 microphone sketch streams raw ADC values (`S,<value>`) without IMU data, so it cannot run alongside gesture sensing |
| Bluetooth LE | Not implemented (Bleak is not installed) | Firmware exposing a BLE GATT service for IMU data, with documented service/characteristic UUIDs and packet format, and a battery setup |
| Cursor mode | Implemented through the PC-control gate; not verified on hardware | Calibrate while holding still, then tune gain, dead zone and speed cap. Velocity = gain × (gyro rate − bias), so position does not drift the way double-integrated acceleration would |
| Air-writing | Experimental 1-NN DTW baseline; not verified on hardware | Trials recorded per character |

## Hardware verification still to do

Nothing below has been run with a board yet (no COM port was present during development). The checklist with results lives in [verification-log.md](verification-log.md).

1. COM discovery, connect, streaming and measured rate (expect about 100 Hz).
2. Header-at-boot versus headerless start (press the board's reset button while connected).
3. Unplug while streaming → card shows disconnected; with PC control armed → it disarms.
4. Port ownership: the app refuses a port held by Arduino Serial Monitor, and vice versa.
5. Record, save, reload and preview real trials; validation report on real data.
6. Train on real sessions (at least 2 sessions per label) and run Live Recognition.
7. Armed real keyboard/mouse actions in a safe target (Notepad or a test browser tab).
8. Emergency Stop: button, Shift+Esc, Ctrl+Alt+Backspace while another window has focus, and the PyAutoGUI corner fail-safe.
9. Two boards: dual recording and the tap alignment measurement.
10. Cursor mode with calibration.
