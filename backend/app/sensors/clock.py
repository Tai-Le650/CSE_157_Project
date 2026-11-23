from __future__ import annotations

import threading
from collections import deque

import numpy as np

from ..api.errors import conflict


class ClockAlignment:
    """Maps one sensor's device clock onto the host perf_counter clock.

    Each host-time bucket keeps the sample with the smallest receive delay (host minus device time).
    A line fitted through those minima gives the offset and drift, so the mapping stays accurate when
    the USB link delivers samples in bursts long after they were measured.
    """

    def __init__(self, horizon_s: float = 120.0, bin_s: float = 1.0):
        self.horizon_s = horizon_s
        self.bin_s = bin_s
        self.points: deque[tuple[int, float, float]] = deque()
        self.lock = threading.Lock()
        self.epoch: int | None = None

    def add(self, samples: list) -> None:
        with self.lock:
            for s in samples:
                if not s.good or s.t_us is None:
                    continue
                if self.epoch != s.epoch:
                    self.points.clear()
                    self.epoch = s.epoch
                host_us = s.host_ns / 1000.0
                offset = host_us - s.t_us
                bucket = int(host_us / 1e6 / self.bin_s)
                if self.points and self.points[-1][0] == bucket:
                    if offset < self.points[-1][1]:
                        self.points[-1] = (bucket, offset, s.t_us)
                else:
                    self.points.append((bucket, offset, s.t_us))
                while self.points and bucket - self.points[0][0] > self.horizon_s / self.bin_s:
                    self.points.popleft()

    def fit(self) -> dict:
        with self.lock:
            points = list(self.points)
        if len(points) < 3:
            return {"ready": False, "points": len(points)}
        device = np.array([p[2] for p in points])
        offset = np.array([p[1] for p in points])
        ref = device[0]
        slope, intercept = np.polyfit(device - ref, offset, 1)
        residual = offset - (intercept + slope * (device - ref))
        return {"ready": True, "points": len(points), "reference_device_us": float(ref), "offset_us": float(intercept), "drift_ppm": float(slope * 1e6), "envelope_residual_us": float(np.std(residual))}

    def to_host_us(self, t_us):
        """Host time (µs) at which device time t_us happened, or None until ~3 s of data exist."""
        model = self.fit()
        if not model["ready"]:
            return None
        return t_us + model["offset_us"] + (model["drift_ppm"] / 1e6) * (t_us - model["reference_device_us"])

    def to_device_us(self, host_us: float) -> float | None:
        """Device time (µs) at host time host_us, or None until ~3 s of data exist."""
        model = self.fit()
        if not model["ready"]:
            return None
        slope = model["drift_ppm"] / 1e6
        return (host_us - model["offset_us"] + slope * model["reference_device_us"]) / (1.0 + slope)

    def device_to_host_us(self, t_us: np.ndarray) -> np.ndarray:
        mapped = self.to_host_us(t_us)
        if mapped is None:
            raise conflict("alignment_not_ready", "Not enough data to align this sensor's clock yet (needs ~3 s of streaming)")
        return mapped
