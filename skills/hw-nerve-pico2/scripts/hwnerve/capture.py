# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Xinkerr

"""Capture container, sample extraction, .nrv persistence and CSV/VCD export."""
from __future__ import annotations

import csv
import datetime as _dt
import json
import os
import struct

from .protocol import PROTO_VER, pin_name

NRV_MAGIC = b"NRV1"
NRV_FORMAT_VERSION = 1


def _now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).astimezone().isoformat(timespec="milliseconds")


class Capture:
    """One capture session: uniform-rate samples across a contiguous pin window."""

    def __init__(self, *, pins: list[int], sample_rate_hz: int, raw: bytes,
                 bytes_per_sample: int, requested_rate_hz: int | None = None,
                 trigger: dict | None = None, trigger_event: dict | None = None,
                 stream_end: dict | None = None, events: list[dict] | None = None,
                 errors: list[str] | None = None, timed_out: bool = False,
                 started_at: str | None = None, elapsed_ms: float = 0.0,
                 device: dict | None = None, uart_logs: list | None = None,
                 supplementary: dict | None = None):
        self.pins = sorted(pins)
        self.base = self.pins[0]
        self.width = self.pins[-1] - self.base + 1
        self.sample_rate_hz = int(sample_rate_hz)
        self.requested_rate_hz = int(requested_rate_hz or sample_rate_hz)
        self.raw = bytes(raw)
        self.bytes_per_sample = int(bytes_per_sample)
        self.trigger = trigger or {"type": "none"}
        self.trigger_event = trigger_event
        self.stream_end = stream_end
        self.events = list(events or [])
        self.errors = list(errors or [])
        self.timed_out = bool(timed_out)
        self.started_at = started_at or _now_iso()
        self.elapsed_ms = round(float(elapsed_ms), 3)
        self.device = device or {}
        self.uart_logs = list(uart_logs or [])
        self.supplementary = dict(supplementary or {})
        self._values_cache: list[int] | None = None

    @property
    def sample_count(self) -> int:
        return len(self.raw) // self.bytes_per_sample if self.bytes_per_sample else 0

    @property
    def duration_ms(self) -> float:
        if not self.sample_rate_hz:
            return 0.0
        return round(self.sample_count * 1000.0 / self.sample_rate_hz, 3)

    def sample_period_us(self) -> float:
        return 1_000_000.0 / self.sample_rate_hz if self.sample_rate_hz else 0.0

    def sample_values(self) -> list[int]:
        if self._values_cache is not None:
            return self._values_cache
        n = self.sample_count
        bps = self.bytes_per_sample
        if n == 0:
            self._values_cache = []
            return self._values_cache
        data = self.raw[:n * bps]
        if bps == 1:
            vals = list(data)
        elif bps == 2:
            vals = list(struct.unpack(f"<{n}H", data))
        elif bps == 3:
            vals = [data[i] | (data[i + 1] << 8) | (data[i + 2] << 16)
                    for i in range(0, n * 3, 3)]
        elif bps == 4:
            vals = list(struct.unpack(f"<{n}I", data))
        else:
            vals = [int.from_bytes(data[i * bps:(i + 1) * bps], "little")
                    for i in range(n)]
        mask = (1 << self.width) - 1
        self._values_cache = [v & mask for v in vals]
        return self._values_cache

    def pin_bits(self, pin: int) -> list[int]:
        if pin not in self.pins:
            raise ValueError(f"pin GP{pin} is not in capture pins {[pin_name(p) for p in self.pins]}")
        shift = pin - self.base
        return [(v >> shift) & 1 for v in self.sample_values()]

    def pin_edges(self, pin: int, edge: str = "any") -> list[dict]:
        bits = self.pin_bits(pin)
        out = []
        for i in range(1, len(bits)):
            prev, cur = bits[i - 1], bits[i]
            if prev == cur:
                continue
            rising = prev == 0 and cur == 1
            if edge == "rising" and not rising:
                continue
            if edge == "falling" and rising:
                continue
            out.append({
                "sample": i,
                "level": cur,
                "dir": "rising" if rising else "falling",
                "time_us": round(i * 1_000_000.0 / self.sample_rate_hz, 3),
            })
        return out

    def to_header(self) -> dict:
        return {
            "format": "nrv",
            "format_version": NRV_FORMAT_VERSION,
            "protocol_version": PROTO_VER,
            "saved_at": _now_iso(),
            "started_at": self.started_at,
            "device": self.device,
            "pins": self.pins,
            "base": self.base,
            "width": self.width,
            "bytes_per_sample": self.bytes_per_sample,
            "sample_rate_hz": self.sample_rate_hz,
            "requested_rate_hz": self.requested_rate_hz,
            "sample_count": self.sample_count,
            "raw_bytes": len(self.raw),
            "duration_ms": self.duration_ms,
            "trigger": self.trigger,
            "trigger_event": self.trigger_event,
            "stream_end": self.stream_end,
            "events": self.events,
            "errors": self.errors,
            "timed_out": self.timed_out,
            "elapsed_ms": self.elapsed_ms,
            "uart_logs": self.uart_logs,
            "supplementary": self.supplementary,
        }

    def summary(self) -> dict:
        return {
            "pins": [pin_name(p) for p in self.pins],
            "base": self.base,
            "width": self.width,
            "bytes_per_sample": self.bytes_per_sample,
            "sample_rate_hz": self.sample_rate_hz,
            "requested_rate_hz": self.requested_rate_hz,
            "sample_count": self.sample_count,
            "duration_ms": self.duration_ms,
            "trigger": self.trigger,
            "trigger_event": self.trigger_event,
            "stream_end": self.stream_end,
            "timed_out": self.timed_out,
            "errors": self.errors,
            "elapsed_ms": self.elapsed_ms,
        }

    def save_nrv(self, path: str) -> str:
        header = self.to_header()
        hb = json.dumps(header, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        parent = os.path.dirname(os.path.abspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(path, "wb") as f:
            f.write(NRV_MAGIC)
            f.write(struct.pack("<I", len(hb)))
            f.write(hb)
            f.write(self.raw)
        return path

    @classmethod
    def from_nrv(cls, path: str) -> "Capture":
        with open(path, "rb") as f:
            data = f.read()
        if len(data) < 8 or data[:4] != NRV_MAGIC:
            raise ValueError(f"{path}: not an NRV recording (bad magic)")
        hlen = struct.unpack_from("<I", data, 4)[0]
        if 8 + hlen > len(data):
            raise ValueError(f"{path}: truncated header")
        try:
            header = json.loads(data[8:8 + hlen].decode("utf-8"))
        except Exception as e:
            raise ValueError(f"{path}: invalid header JSON: {e}") from e
        raw = data[8 + hlen:]
        return cls(
            pins=list(header.get("pins") or []),
            sample_rate_hz=int(header.get("sample_rate_hz") or 0),
            raw=raw[:int(header.get("raw_bytes", len(raw)))],
            bytes_per_sample=int(header.get("bytes_per_sample") or 1),
            requested_rate_hz=header.get("requested_rate_hz"),
            trigger=header.get("trigger"),
            trigger_event=header.get("trigger_event"),
            stream_end=header.get("stream_end"),
            events=header.get("events"),
            errors=header.get("errors"),
            timed_out=bool(header.get("timed_out", False)),
            started_at=header.get("started_at"),
            elapsed_ms=float(header.get("elapsed_ms") or 0),
            device=header.get("device"),
            uart_logs=header.get("uart_logs"),
            supplementary=header.get("supplementary"),
        )


def export_csv(capture: Capture, path: str) -> str:
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    pins = capture.pins
    bits = [capture.pin_bits(p) for p in pins]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["sample", "time_us"] + [pin_name(p) for p in pins])
        period = capture.sample_period_us()
        for i in range(capture.sample_count):
            w.writerow([i, f"{i * period:.3f}"] + [bits[k][i] for k in range(len(pins))])
    return path


def export_vcd(capture: Capture, path: str, scope: str = "hw_nerve") -> str:
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    pins = capture.pins
    ids = [f"p{i}" for i in range(len(pins))]
    bits = [capture.pin_bits(p) for p in pins]
    period_ns = 1_000_000_000.0 / capture.sample_rate_hz if capture.sample_rate_hz else 0.0
    lines = [
        "$version HW Nerve CLI $end",
        f"$date {capture.started_at} $end",
        "$timescale 1ns $end",
        f"$scope module {scope} $end",
    ]
    for p, ident in zip(pins, ids):
        lines.append(f"$var wire 1 {ident} {pin_name(p)} $end")
    lines += ["$upscope $end", "$enddefinitions $end", "$dumpvars"]
    for k, ident in enumerate(ids):
        lines.append(f"{bits[k][0] if bits[k] else 0}{ident}")
    lines.append("$end")

    last_t = 0
    for i in range(1, capture.sample_count):
        t = int(round(i * period_ns))
        if t <= last_t:
            t = last_t + 1
        changes = []
        for k in range(len(pins)):
            if bits[k][i] != bits[k][i - 1]:
                changes.append(f"{bits[k][i]}{ids[k]}")
        if changes:
            lines.append(f"#{t}")
            lines.extend(changes)
            last_t = t
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    return path
