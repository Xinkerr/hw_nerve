# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Xinkerr

"""High-level HW Nerve device operations built on the raw frame client."""
from __future__ import annotations

import datetime as _dt
import struct
import time

from . import transport
from .capture import Capture
from .config import load_profile
from .protocol import (
    PROTO_VER, status_name,
    EP_CMD_OUT, EP_DATA_OUT,
    HELLO, GET_BOARD, GET_STATUS, GET_COUNTERS,
    SET_PIN, GET_PIN_STATE, GPIO_WRITE, OUT_ARM,
    PIO_IN_CFG, PIO_IN_CTRL, PIO_OUT_CFG, PIO_OUT_DATA, PIO_OUT_CTRL,
    UART_CFG, UART_CTRL, ADC_READ,
    STREAM_SAMPLE, STREAM_END, EVT_TRIGGER, EVT_ERROR, EVT_PLAY_DONE,
    FUNC_PIO_IN, FUNC_PIO_OUT, FUNC_GPIO, FUNC_ADC,
    FUNC_UART0_TX, FUNC_UART0_RX, FUNC_UART1_TX, FUNC_UART1_RX,
    MODE_IN_HIZ, MODE_OUT_STRONG,
    TRIGGER_TYPES, PARITY_VALUES,
    MAX_RECORDS_PER_FRAME, BOARD_NAMES, fw_version_str,
    pin_name, parse_trigger_type, parse_parity,
)
from .result import CliError

UART_DEFAULT_PINS = {0: {"tx": 18, "rx": 19}, 1: {"tx": 20, "rx": 21}}
UART_FUNCS = {
    0: {"tx": FUNC_UART0_TX, "rx": FUNC_UART0_RX},
    1: {"tx": FUNC_UART1_TX, "rx": FUNC_UART1_RX},
}


class DeviceSession:
    """Wraps a transport client with protocol helpers and handshake info."""

    def __init__(self, client, profile: dict | None = None):
        self.client = client
        self.profile = profile or load_profile()
        self.info: dict = {}

    # ------------------------------------------------------------ lifecycle
    @classmethod
    def open(cls, timeout: float = 2.0, client=None,
             profile: dict | None = None) -> "DeviceSession":
        if client is None:
            try:
                client = transport.open_client()
            except transport.UnsupportedPlatformError as e:
                raise CliError("EUNSUPPORTED", str(e)) from e
            except (transport.DeviceNotFoundError, RuntimeError) as e:
                raise CliError("ENODEV", str(e),
                               {"hint": "确认固件已运行且 USB 已连接"}) from e
            except OSError as e:
                raise CliError("EIO", f"failed to open USB device: {e}") from e
        sess = cls(client, profile=profile)
        sess.handshake(timeout=timeout)
        return sess

    def close(self) -> None:
        try:
            self.client.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    # ------------------------------------------------------------ low level
    def _req(self, typ: int, payload: bytes = b"", *, ep: int = EP_CMD_OUT,
             timeout: float = 1.0, ok_statuses=(0,), name: str | None = None):
        name = name or f"cmd 0x{typ:02x}"
        try:
            st, body, frame = self.client.request(typ, payload, ep=ep, timeout=timeout)
        except TimeoutError as e:
            raise CliError("ETIMEDOUT", f"{name}: no response within {timeout:.2f}s",
                           {"command": name}) from e
        except OSError as e:
            raise CliError("EIO", f"{name}: USB I/O error: {e}", {"command": name}) from e
        if st is None:
            raise CliError("EPROTOCOL", f"{name}: response missing status", {"command": name})
        if st not in ok_statuses:
            raise CliError(status_name(st), f"{name} failed: {status_name(st)}",
                           {"command": name, "status": st, "status_name": status_name(st)})
        return body, frame

    def _req_best_effort(self, typ: int, payload: bytes = b"", *, ep: int = EP_CMD_OUT,
                         timeout: float = 0.5) -> int | None:
        try:
            st, _, _ = self.client.request(typ, payload, ep=ep, timeout=timeout)
            return st
        except Exception:
            return None

    # ------------------------------------------------------------ info
    def handshake(self, timeout: float = 2.0) -> dict:
        try:
            st, body, _ = self.client.request(HELLO, bytes([PROTO_VER]), timeout=timeout)
        except TimeoutError as e:
            raise CliError("ETIMEDOUT", f"HELLO: no response within {timeout:.2f}s") from e
        except OSError as e:
            raise CliError("EIO", f"HELLO: USB I/O error: {e}") from e
        if st != 0:
            details = {"status": st, "status_name": status_name(st),
                       "host_proto_ver": PROTO_VER}
            if len(body) >= 1:
                details["device_proto_ver"] = body[0]
            raise CliError(status_name(st), f"HELLO failed: {status_name(st)}", details)
        return self._finish_handshake(body)

    def _finish_handshake(self, body: bytes) -> dict:
        if len(body) < 5:
            raise CliError("EPROTOCOL", "HELLO response too short", {"length": len(body)})
        proto_ver, max_payload = struct.unpack_from("<BI", body, 0)
        self.info["proto_ver"] = proto_ver
        self.info["max_payload"] = max_payload
        body, _ = self._req(GET_BOARD, timeout=1.0, name="GET_BOARD")
        board_id, fw = struct.unpack_from("<HI", body, 0)
        self.info["board_id"] = board_id
        self.info["board"] = BOARD_NAMES.get(board_id, f"0x{board_id:04x}")
        self.info["fw_version"] = fw
        self.info["fw_version_str"] = fw_version_str(fw)
        body, _ = self._req(GET_STATUS, timeout=1.0, name="GET_STATUS")
        self.info["status"] = self._parse_status(body)
        return self.info

    @staticmethod
    def _parse_status(body: bytes) -> dict:
        flags, free_sm, buf_used = struct.unpack_from("<BII", body, 0)
        return {
            "flags": flags,
            "armed": bool(flags & 0x01),
            "capturing": bool(flags & 0x02),
            "playing": bool(flags & 0x04),
            "free_pio_sm": free_sm,
            "cap_buffer_used": buf_used,
        }

    def get_status(self) -> dict:
        body, _ = self._req(GET_STATUS, name="GET_STATUS")
        return self._parse_status(body)

    def get_counters(self) -> dict:
        body, _ = self._req(GET_COUNTERS, name="GET_COUNTERS")
        crc_err, resyncs, dropped_total, usb_ovf, last_err = struct.unpack_from("<IIIIH", body, 0)
        return {
            "crc_errors": crc_err,
            "resyncs": resyncs,
            "samples_dropped": dropped_total,
            "usb_overflows": usb_ovf,
            "last_error": last_err,
            "last_error_name": status_name(last_err),
        }

    def get_pin_state(self) -> dict:
        body, _ = self._req(GET_PIN_STATE, name="GET_PIN_STATE")
        levels, claimed = struct.unpack_from("<II", body, 0)
        return {
            "levels": levels,
            "levels_hex": f"0x{levels:08x}",
            "claimed_mask": claimed,
            "claimed_hex": f"0x{claimed:08x}",
            "levels_by_pin": {pin_name(p): (levels >> p) & 1 for p in range(32)},
            "claimed_pins": [pin_name(p) for p in range(32) if (claimed >> p) & 1],
        }

    # ------------------------------------------------------------ pin helpers
    def set_pins(self, pins: list[int], function: int, mode: int = 0) -> None:
        max_pins = int(self.profile.get("gpio_count", 32))
        mask = 0
        for p in pins:
            if p >= max_pins:
                raise CliError("EINVAL",
                               f"{pin_name(p)} exceeds profile gpio_count ({max_pins})")
            mask |= 1 << p
        self._req(SET_PIN, struct.pack("<IBBB", mask, 1, function, mode), name="SET_PIN")

    def release_pins(self, pins: list[int]) -> None:
        mask = 0
        for p in pins:
            mask |= 1 << p
        if mask:
            self._req_best_effort(SET_PIN, struct.pack("<IBBB", mask, 0, 0, 0))

    # ------------------------------------------------------------ capture
    def _collect_frames(self, raw: bytearray, events: list, end_box: list,
                        stream_timeout_ms: int = 20, ctrl_timeout_ms: int = 1) -> None:
        stream_frames = self.client.poll_stream(stream_timeout_ms)
        for f in stream_frames:
            if f["type"] == STREAM_SAMPLE:
                raw.extend(f["payload"])
            elif f["type"] == STREAM_END:
                end_box[0] = f
            else:
                events.append(f)
        # Only touch the control endpoint when the stream is quiet, so a high-rate
        # burst is drained at full USB speed instead of losing frames while we
        # wait on the control pipe. Late events (EVT_TRIGGER etc.) are drained
        # after STREAM_END.
        if not stream_frames:
            for f in self.client.poll_ctrl(ctrl_timeout_ms):
                events.append(f)

    @staticmethod
    def _parse_event(f: dict) -> dict:
        typ = f["type"]
        p = f["payload"]
        if typ == EVT_TRIGGER and len(p) >= 5:
            pin, idx = struct.unpack_from("<BI", p, 0)
            return {"type": "trigger", "pin": pin, "pin_name": pin_name(pin),
                    "sample_index": idx}
        if typ == EVT_ERROR and len(p) >= 6:
            code, detail = struct.unpack_from("<HI", p, 0)
            return {"type": "error", "code": code, "code_name": status_name(code),
                    "detail": detail}
        if typ == EVT_PLAY_DONE:
            return {"type": "play_done", "detail": None}
        return {"type": "other", "frame_type": f"0x{typ:02x}", "payload_hex": p.hex(),
                "flags": f["flags"]}

    def capture(self, pins: list[int], rate_hz: int, *,
                max_duration_us: int = 0,
                trigger_type: str = "none",
                trigger_pin: int | None = None,
                pretrigger_us: int = 0,
                in_mode: int = MODE_IN_HIZ,
                timeout_ms: int | None = None,
                release: bool = True,
                device_info: dict | None = None) -> Capture:
        pins = sorted(set(int(p) for p in pins))
        if not pins:
            raise CliError("EINVAL", "capture needs at least one pin")
        if pins[-1] - pins[0] + 1 > 32:
            raise CliError("EINVAL", f"pin window too wide: {pin_name(pins[0])}..{pin_name(pins[-1])}")
        if rate_hz <= 0:
            raise CliError("EINVAL", "sample rate must be positive")
        trigger_type = parse_trigger_type(trigger_type)
        trig_code = TRIGGER_TYPES[trigger_type]
        if trigger_type == "none":
            trigger_pin = None
        else:
            if trigger_pin is None:
                raise CliError("EINVAL", "trigger_pin is required when trigger is enabled")
            if trigger_pin not in pins:
                raise CliError("EINVAL", f"trigger pin {pin_name(trigger_pin)} must be in capture pins")
        if pretrigger_us < 0 or max_duration_us < 0:
            raise CliError("EINVAL", "pretrigger_us/max_duration_us must be >= 0")
        if timeout_ms is None:
            cap_cfg = self.profile.get("capture", {})
            margin = float(cap_cfg.get("trigger_timeout_margin_ms", 2000.0))
            min_to = float(cap_cfg.get("min_timeout_ms", 2500.0))
            base_ms = (pretrigger_us + max_duration_us) / 1000.0 if max_duration_us else 1000.0
            timeout_ms = int(max(min_to, base_ms + margin))
        if timeout_ms <= 0:
            raise CliError("EINVAL", "timeout_ms must be positive")

        base = pins[0]
        width = pins[-1] - base + 1
        bps = (width + 7) // 8
        started_at = _dt.datetime.now(_dt.timezone.utc).astimezone().isoformat(timespec="milliseconds")
        started_mono = time.monotonic()
        raw = bytearray()
        events: list[dict] = []
        end_box: list = [None]
        actual_rate = 0
        timed_out = False
        cfg = (bytes([len(pins)]) + bytes(pins) +
               bytes([trig_code, trigger_pin if trigger_pin is not None else 0]) +
               struct.pack("<III", int(pretrigger_us), int(max_duration_us), int(rate_hz)))
        self.set_pins(pins, FUNC_PIO_IN, in_mode)
        try:
            body, _ = self._req(PIO_IN_CFG, cfg, name="PIO_IN_CFG")
            if len(body) < 4:
                raise CliError("EPROTOCOL", "PIO_IN_CFG response too short")
            actual_rate = struct.unpack_from("<I", body, 0)[0]
            self._req(PIO_IN_CTRL, bytes([1]), name="PIO_IN_CTRL(start)")
            deadline = started_mono + timeout_ms / 1000.0
            while time.monotonic() < deadline and end_box[0] is None:
                self._collect_frames(raw, events, end_box)
            if end_box[0] is None:
                timed_out = True
                self._req_best_effort(PIO_IN_CTRL, bytes([0]), timeout=0.5)
                stop_deadline = time.monotonic() + 0.6
                while time.monotonic() < stop_deadline and end_box[0] is None:
                    self._collect_frames(raw, events, end_box, 20, 5)
            # Drain any late control event (e.g. EVT_TRIGGER).
            for f in self.client.poll_ctrl(10):
                events.append(f)
        except CliError:
            self._req_best_effort(PIO_IN_CTRL, bytes([0]))
            raise
        except Exception:
            self._req_best_effort(PIO_IN_CTRL, bytes([0]))
            raise
        finally:
            if end_box[0] is not None or timed_out:
                self._req_best_effort(PIO_IN_CTRL, bytes([0]), timeout=0.2)
            if release:
                self.release_pins(pins)

        elapsed_ms = (time.monotonic() - started_mono) * 1000.0
        parsed_events = [self._parse_event(f) for f in events]
        trigger_event = None
        errors: list[str] = []
        for ev in parsed_events:
            if ev["type"] == "trigger" and trigger_event is None:
                trigger_event = dict(ev)
            elif ev["type"] == "error":
                errors.append(f"EVT_ERROR {ev['code_name']} detail={ev['detail']}")
        if trigger_event is not None and actual_rate:
            trigger_event["time_us"] = round(
                trigger_event["sample_index"] * 1_000_000.0 / actual_rate, 3)
        stream_end = None
        if end_box[0] is not None:
            p = end_box[0]["payload"]
            if len(p) >= 10:
                st, total, dropped = struct.unpack_from("<HII", p, 0)
                stream_end = {"status": st, "status_name": status_name(st),
                              "total_samples": total, "dropped_total": dropped}
            else:
                stream_end = {"raw_hex": p.hex()}

        raw_bytes = bytes(raw)
        if len(raw_bytes) % bps:
            raw_bytes = raw_bytes[:len(raw_bytes) - (len(raw_bytes) % bps)]
        n_samples = len(raw_bytes) // bps
        if stream_end and "total_samples" in stream_end:
            total = stream_end["total_samples"]
            if n_samples > total:
                raw_bytes = raw_bytes[:total * bps]
                n_samples = total
            elif n_samples < total:
                errors.append(f"stream truncated: received {n_samples} samples, expected {total}")

        cap = Capture(
            pins=pins, sample_rate_hz=actual_rate or rate_hz, raw=raw_bytes,
            bytes_per_sample=bps, requested_rate_hz=rate_hz,
            trigger={"type": trigger_type, "pin": trigger_pin,
                     "pin_name": pin_name(trigger_pin) if trigger_pin is not None else None,
                     "pretrigger_us": int(pretrigger_us), "max_duration_us": int(max_duration_us)},
            trigger_event=trigger_event, stream_end=stream_end,
            events=parsed_events, errors=errors, timed_out=timed_out,
            started_at=started_at, elapsed_ms=elapsed_ms,
            device=device_info or dict(self.info),
        )
        if trigger_type != "none" and trigger_event is None:
            raise CliError("ETIMEDOUT",
                           f"no {trigger_type} edge on {pin_name(trigger_pin)} within {timeout_ms} ms",
                           {"trigger": cap.trigger, "timeout_ms": timeout_ms,
                            "elapsed_ms": round(elapsed_ms, 2)})
        return cap

    # ------------------------------------------------------------ ADC
    def read_adc(self, ch: int, n_samples: int = 8, interval_us: int = 100,
                 *, keep: bool = False) -> dict:
        adc_pins = self.profile.get("adc_pins") or [26, 27, 28]
        if not 0 <= ch < len(adc_pins):
            raise CliError("EINVAL",
                           f"ADC channel must be 0..{len(adc_pins) - 1}, got {ch}",
                           {"adc_pins": adc_pins})
        if not 1 <= n_samples <= 64:
            raise CliError("EINVAL", f"ADC samples must be 1..64, got {n_samples}")
        if not 0 <= interval_us <= 65535:
            raise CliError("EINVAL", f"ADC interval_us must be 0..65535, got {interval_us}")
        pin = int(adc_pins[ch])
        self.set_pins([pin], FUNC_ADC, 0)
        try:
            body, _ = self._req(ADC_READ, struct.pack("<BBH", ch, n_samples, interval_us),
                                name="ADC_READ")
            if len(body) < 3:
                raise CliError("EPROTOCOL", "ADC_READ response too short")
            vref_mv, n = struct.unpack_from("<HB", body, 0)
            raw = list(struct.unpack_from(f"<{n}H", body, 3))
        finally:
            if not keep:
                self.release_pins([pin])
        volts = [round(r * vref_mv / 4095.0 / 1000.0, 4) for r in raw]
        mv = [round(r * vref_mv / 4095.0, 2) for r in raw]
        out = {
            "channel": ch, "pin": pin_name(pin), "vref_mv": vref_mv, "n": n,
            "raw": raw, "mv": mv, "volts": volts,
        }
        if raw:
            out["mean_v"] = round(sum(r * vref_mv / 4095.0 for r in raw) / len(raw) / 1000.0, 4)
            out["min_v"] = min(volts)
            out["max_v"] = max(volts)
        return out

    # ------------------------------------------------------------ GPIO drive
    def drive_level(self, pins: list[int], values: int, *, hold_ms: float = 100.0,
                    mode: int = MODE_OUT_STRONG, stay: bool = False) -> dict:
        pins = sorted(set(pins))
        mask = 0
        for p in pins:
            mask |= 1 << p
        started = time.monotonic()
        self.set_pins(pins, FUNC_GPIO, mode)
        try:
            self._req(OUT_ARM, bytes([1]), name="OUT_ARM(1)")
            self._req(GPIO_WRITE, struct.pack("<II", mask, values & mask), name="GPIO_WRITE")
            if hold_ms > 0:
                time.sleep(hold_ms / 1000.0)
            state = self.get_pin_state()
        finally:
            if not stay:
                self._req_best_effort(OUT_ARM, bytes([0]))
                self.release_pins(pins)
        observed = {pin_name(p): (state["levels"] >> p) & 1 for p in pins}
        return {
            "pins": [pin_name(p) for p in pins],
            "requested_levels": {pin_name(p): (values >> p) & 1 for p in pins},
            "observed_levels": observed,
            "held_ms": round((time.monotonic() - started) * 1000.0, 2),
            "released": not stay,
        }

    # ------------------------------------------------------------ PIO output
    def drive_play(self, pins: list[int], records: list[dict], *,
                   mode: int = MODE_OUT_STRONG, stay: bool = False,
                   timeout_ms: float | None = None) -> dict:
        """records: [{"value": window_bitmap, "duration_ticks": int}, ...]"""
        pins = sorted(set(pins))
        if not pins:
            raise CliError("EINVAL", "play needs at least one output pin")
        if not records:
            raise CliError("EINVAL", "play needs at least one record")
        total_ticks = 0
        norm = []
        for r in records:
            ticks = int(r["duration_ticks"])
            val = int(r["value"])
            if ticks < 1:
                raise CliError("EINVAL", "record duration must be >= 1 tick")
            if ticks > 0xFFFFFFFF:
                raise CliError("EINVAL", "record duration exceeds 2^32-1 ticks")
            norm.append({"value": val & 0xFFFFFFFF, "duration_ticks": ticks})
            total_ticks += ticks
        total_ms = total_ticks * 1000.0 / 150_000_000.0
        if timeout_ms is None:
            timeout_ms = total_ms + 2000.0

        started = time.monotonic()
        self.set_pins(pins, FUNC_PIO_OUT, mode)
        try:
            self._req(OUT_ARM, bytes([1]), name="OUT_ARM(1)")
            cfg = bytes([len(pins)]) + bytes(pins) + struct.pack("<I", len(norm))
            self._req(PIO_OUT_CFG, cfg, name="PIO_OUT_CFG")
            for offset in range(0, len(norm), MAX_RECORDS_PER_FRAME):
                chunk = norm[offset:offset + MAX_RECORDS_PER_FRAME]
                payload = struct.pack("<IH", offset, len(chunk)) + b"".join(
                    struct.pack("<II", r["value"], r["duration_ticks"]) for r in chunk)
                self._req(PIO_OUT_DATA, payload, ep=EP_DATA_OUT, timeout=2.0,
                          name="PIO_OUT_DATA")
            self._req(PIO_OUT_CTRL, bytes([1]), name="PIO_OUT_CTRL(start)")
            deadline = time.monotonic() + timeout_ms / 1000.0
            done = False
            while time.monotonic() < deadline and not done:
                for f in self.client.poll_ctrl(20):
                    if f["flags"] & 0x02 and f["type"] == EVT_PLAY_DONE:
                        done = True
            if not done:
                self._req_best_effort(PIO_OUT_CTRL, bytes([0]))
                raise CliError("ETIMEDOUT", f"playback did not finish within {timeout_ms:.0f} ms",
                               {"duration_ms": round(total_ms, 3), "timeout_ms": timeout_ms})
        finally:
            if not stay:
                self._req_best_effort(OUT_ARM, bytes([0]))
                self.release_pins(pins)
        return {
            "pins": [pin_name(p) for p in pins],
            "records": len(norm),
            "duration_ms": round(total_ms, 3),
            "play_done": True,
            "elapsed_ms": round((time.monotonic() - started) * 1000.0, 2),
            "released": not stay,
        }

    def release_outputs(self, pins: list[int] | None = None) -> None:
        self._req_best_effort(PIO_OUT_CTRL, bytes([0]))
        self._req_best_effort(OUT_ARM, bytes([0]))
        if pins:
            self.release_pins(pins)

    # ------------------------------------------------------------ UART
    def configure_uart(self, port: int, baud: int, *, data_bits: int = 8,
                       parity: str = "none", stop_bits: int = 1,
                       tx_pin: int | None = None, rx_pin: int | None = None) -> dict:
        if port not in (0, 1):
            raise CliError("EINVAL", f"UART port must be 0 or 1, got {port}")
        if baud <= 0:
            raise CliError("EINVAL", "baud must be positive")
        if not 5 <= data_bits <= 8:
            raise CliError("EINVAL", "UART data_bits must be 5..8")
        if stop_bits not in (1, 2):
            raise CliError("EINVAL", "UART stop_bits must be 1 or 2")
        parity = parse_parity(parity)
        prof_pins = (self.profile.get("uart_defaults") or {}).get(str(port)) or \
            UART_DEFAULT_PINS[port]
        tx = prof_pins["tx"] if tx_pin is None else tx_pin
        rx = prof_pins["rx"] if rx_pin is None else rx_pin
        funcs = UART_FUNCS[port]
        pins = [tx, rx]
        self.set_pins([tx], funcs["tx"], 0)
        self.set_pins([rx], funcs["rx"], 0)
        try:
            body, _ = self._req(
                UART_CFG, struct.pack("<BBBBI", port, data_bits, PARITY_VALUES[parity],
                                      stop_bits, baud), name="UART_CFG")
            actual_baud = struct.unpack_from("<I", body, 0)[0] if len(body) >= 4 else baud
            self._req(UART_CTRL, bytes([port, 1]), name="UART_CTRL(enable)")
        except Exception:
            self.release_pins(pins)
            raise
        return {"port": port, "tx_pin": tx, "rx_pin": rx, "pins": pins,
                "actual_baud": actual_baud, "baud": baud, "data_bits": data_bits,
                "parity": parity, "stop_bits": stop_bits}

    def disable_uart(self, port: int, pins: list[int] | None = None) -> None:
        self._req_best_effort(UART_CTRL, bytes([port, 0]))
        if pins:
            self.release_pins(pins)


# ---------------------------------------------------------------- UART host I/O

def find_uart_com(port: int):
    """Locate the CDC COM port for UART0/1 (pyserial). Returns (device, ports_info)."""
    try:
        from serial.tools import list_ports
    except Exception as e:
        raise CliError("EUNSUPPORTED", "pyserial is required for uart send/read (pip install pyserial)",
                       {"error": str(e)}) from e
    want = f"HW_NERVE UART{port}".upper()
    ports = list(list_ports.comports())
    info = []
    match = None
    cdc = []
    for p in ports:
        label = " ".join(str(x or "") for x in (
            getattr(p, "description", ""), getattr(p, "interface", ""), getattr(p, "name", "")))
        up = label.upper()
        entry = {"device": p.device, "description": getattr(p, "description", None),
                 "interface": getattr(p, "interface", None),
                 "hwid": getattr(p, "hwid", None)}
        info.append(entry)
        if want in up:
            if match is None:
                match = p.device
        elif "1209:0002" in (getattr(p, "hwid", "") or "").upper():
            cdc.append(p)
    if match is None and cdc:
        cdc.sort(key=lambda p: getattr(p, "location", "") or "")
        if port < len(cdc):
            match = cdc[port].device
    if match is None:
        raise CliError("ENODEV", f"COM port for HW_NERVE UART{port} not found",
                       {"available_ports": [e for e in info if e.get("device")],
                        "hint": "CDC 接口需固件已配置该 UART 引脚并启用"})
    return match, info


def list_cdc_ports() -> list[dict]:
    try:
        from serial.tools import list_ports
    except Exception:
        return []
    out = []
    for p in list_ports.comports():
        hwid = (getattr(p, "hwid", "") or "").upper()
        label = " ".join(str(x or "") for x in (
            getattr(p, "description", ""), getattr(p, "interface", "")))
        if "1209:0002" in hwid or "HW_NERVE" in label.upper():
            out.append({"device": p.device,
                        "description": getattr(p, "description", None),
                        "interface": getattr(p, "interface", None),
                        "hwid": getattr(p, "hwid", None),
                        "location": getattr(p, "location", None)})
    out.sort(key=lambda e: (e.get("location") or "", e.get("device") or ""))
    return out
