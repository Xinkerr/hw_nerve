# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Xinkerr

"""HW Nerve wire protocol constants, frame codec and small parsers.

Matches pico2/docs/spec.md (protocol 0x11 / v1.1).
"""
from __future__ import annotations

import re
import struct

PROTO_VER = 0x11
MAGIC = b"\xA5\x5A"
FLAG_RESPONSE = 0x01
FLAG_EVENT = 0x02
MAX_PAYLOAD = 512
MAX_RECORDS_PER_FRAME = 63
TICK_HZ = 150_000_000  # PIO output time base: 1 tick = 1/150 MHz

EP_CMD_OUT = 0x01
EP_DATA_OUT = 0x02
EP_RESP_IN = 0x81
EP_STREAM_IN = 0x82

STATUS = {
    0: "OK", 1: "EINVAL", 2: "EBUSY", 3: "ENOTENABLED", 4: "EUNSUPPORTED",
    5: "EOVERFLOW", 6: "ETIMEDOUT", 7: "ECRC", 8: "EVER", 9: "EAGAIN",
    10: "EIO", 11: "EPERM",
}

# Commands
HELLO = 0x01
GET_BOARD = 0x02
GET_STATUS = 0x03
RESET = 0x04
BOOTSEL = 0x05
GET_COUNTERS = 0x09

SET_PIN = 0x10
GET_PIN_STATE = 0x11
GPIO_WRITE = 0x12
OUT_ARM = 0x13

PIO_IN_CFG = 0x20
PIO_IN_CTRL = 0x21
PIO_OUT_CFG = 0x22
PIO_OUT_DATA = 0x23
PIO_OUT_CTRL = 0x24

UART_CFG = 0x30
UART_CTRL = 0x31

ADC_READ = 0x40

STREAM_SAMPLE = 0x82
STREAM_END = 0x84

EVT_TRIGGER = 0x91
EVT_ERROR = 0x92
EVT_PLAY_DONE = 0x93

# Enums
FUNC_GPIO = 0
FUNC_PIO_IN = 1
FUNC_PIO_OUT = 2
FUNC_ADC = 3
FUNC_UART0_TX = 4
FUNC_UART0_RX = 5
FUNC_UART1_TX = 6
FUNC_UART1_RX = 7

MODE_IN_HIZ = 0
MODE_IN_UP = 1
MODE_IN_DOWN = 2
MODE_OUT_WEAK = 3
MODE_OUT_STRONG = 4
MODE_OUT_OD = 5
MODE_ANALOG = 6

MODE_NAMES = {
    "hiz": MODE_IN_HIZ, "high-z": MODE_IN_HIZ, "高阻": MODE_IN_HIZ,
    "up": MODE_IN_UP, "pullup": MODE_IN_UP, "上拉": MODE_IN_UP,
    "down": MODE_IN_DOWN, "pulldown": MODE_IN_DOWN, "下拉": MODE_IN_DOWN,
    "weak": MODE_OUT_WEAK, "弱推挽": MODE_OUT_WEAK,
    "strong": MODE_OUT_STRONG, "推挽": MODE_OUT_STRONG,
    "od": MODE_OUT_OD, "open-drain": MODE_OUT_OD, "opendrain": MODE_OUT_OD,
    "开漏": MODE_OUT_OD,
    "analog": MODE_ANALOG, "模拟": MODE_ANALOG,
}

TRIGGER_TYPES = {"none": 0, "rising": 1, "falling": 2, "either": 3, "any": 3}
TRIGGER_NAMES = {v: k for k, v in TRIGGER_TYPES.items() if k != "any"}

PARITY_VALUES = {"none": 0, "even": 1, "odd": 2}
PARITY_NAMES = {0: "none", 1: "even", 2: "odd"}

BOARD_NAMES = {0x0001: "pico2"}
BOARD_IDS = {"pico2": 0x0001, "pico-2": 0x0001, "rp2350": 0x0001, "rp2350a": 0x0001}


def status_name(code: int) -> str:
    return STATUS.get(code, f"E?{code}")


def crc16(data: bytes) -> int:
    """CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF)."""
    crc = 0xFFFF
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def encode_frame(typ: int, flags: int, seq: int, payload: bytes = b"") -> bytes:
    if len(payload) > MAX_PAYLOAD:
        raise ValueError(f"payload too large: {len(payload)} > {MAX_PAYLOAD}")
    hdr = MAGIC + bytes([PROTO_VER, flags, typ]) + struct.pack("<HH", seq, len(payload))
    body = hdr + payload
    return body + struct.pack("<H", crc16(body[2:]))


class FrameParser:
    def __init__(self) -> None:
        self.buf = bytearray()

    def feed(self, data: bytes) -> list[dict]:
        self.buf.extend(data)
        out: list[dict] = []
        while True:
            i = self.buf.find(MAGIC)
            if i < 0:
                if self.buf and self.buf[-1] == 0xA5:
                    del self.buf[:-1]
                else:
                    self.buf.clear()
                break
            if i > 0:
                del self.buf[:i]
            if len(self.buf) < 9:
                break
            ver, flags, typ, seq, ln = struct.unpack_from("<BBBHH", self.buf, 2)
            if ln > MAX_PAYLOAD:
                del self.buf[:1]
                continue
            total = 9 + ln + 2
            if len(self.buf) < total:
                break
            payload = bytes(self.buf[9:9 + ln])
            crc_rx = struct.unpack_from("<H", self.buf, 9 + ln)[0]
            crc_calc = crc16(bytes(self.buf[2:9 + ln]))
            if crc_rx != crc_calc:
                del self.buf[:1]
                continue
            out.append({"ver": ver, "flags": flags, "type": typ, "seq": seq,
                        "payload": payload})
            del self.buf[:total]
        return out


# ---------------------------------------------------------------- input parsers

_PIN_RE = re.compile(r"^(?:GPIO|GP|P)?\s*(\d+)$", re.IGNORECASE)


def parse_pin(value) -> int:
    """Accept 19, "19", "GP19", "GPIO19"."""
    if isinstance(value, bool):
        raise ValueError(f"invalid pin: {value!r}")
    if isinstance(value, int):
        pin = value
    elif isinstance(value, str):
        m = _PIN_RE.match(value.strip())
        if not m:
            raise ValueError(f"invalid pin: {value!r} (expected GPn or n)")
        pin = int(m.group(1))
    else:
        raise ValueError(f"invalid pin: {value!r}")
    if not 0 <= pin <= 31:
        raise ValueError(f"pin out of range 0..31: {pin}")
    return pin


def pin_name(pin: int) -> str:
    return f"GP{pin}"


def parse_pins(values) -> list[int]:
    """Parse a list or comma/space separated string of pins -> sorted unique ints."""
    if isinstance(values, (int, str)):
        items = re.split(r"[,\s]+", values.strip()) if isinstance(values, str) else [values]
    else:
        items = list(values)
    pins = []
    for v in items:
        if isinstance(v, str) and not v.strip():
            continue
        pins.append(parse_pin(v))
    pins = sorted(set(pins))
    if not pins:
        raise ValueError("at least one pin is required")
    if len(pins) > 32:
        raise ValueError("at most 32 pins supported")
    width = pins[-1] - pins[0] + 1
    if width > 32:
        raise ValueError(f"pin window too wide: GP{pins[0]}..GP{pins[-1]} (width {width} > 32)")
    return pins


def parse_mode(value, *, output: bool = False) -> int:
    if isinstance(value, int):
        if value not in (MODE_IN_HIZ, MODE_IN_UP, MODE_IN_DOWN, MODE_OUT_WEAK,
                         MODE_OUT_STRONG, MODE_OUT_OD, MODE_ANALOG):
            raise ValueError(f"invalid mode: {value}")
        return value
    key = str(value).strip().lower()
    if key not in MODE_NAMES:
        raise ValueError(f"invalid mode: {value!r}")
    mode = MODE_NAMES[key]
    if output and mode not in (MODE_OUT_WEAK, MODE_OUT_STRONG, MODE_OUT_OD):
        raise ValueError(f"mode {value!r} is not an output mode (use strong/weak/od)")
    if not output and mode not in (MODE_IN_HIZ, MODE_IN_UP, MODE_IN_DOWN):
        raise ValueError(f"mode {value!r} is not an input mode (use hiz/up/down)")
    return mode


def parse_trigger_type(value) -> str:
    key = str(value).strip().lower()
    if key == "any":
        key = "either"
    if key not in TRIGGER_TYPES:
        raise ValueError(f"invalid trigger type: {value!r} (none/rising/falling/either)")
    return key


_MULT = {"": 1, "k": 1_000, "khz": 1_000, "m": 1_000_000, "mhz": 1_000_000,
         "g": 1_000_000_000, "ghz": 1_000_000_000, "hz": 1}


def parse_rate(value) -> int:
    """Parse "10M", "500k", 1000000 -> Hz."""
    if isinstance(value, bool):
        raise ValueError(f"invalid rate: {value!r}")
    if isinstance(value, (int, float)):
        rate = int(value)
    else:
        s = str(value).strip().lower().replace("_", "")
        m = re.match(r"^(\d+(?:\.\d+)?)\s*([a-z]*)$", s)
        if not m:
            raise ValueError(f"invalid rate: {value!r} (examples: 1000000, 500k, 10M)")
        num = float(m.group(1))
        suf = m.group(2)
        if suf not in _MULT:
            raise ValueError(f"invalid rate suffix {suf!r} in {value!r}")
        rate = int(round(num * _MULT[suf]))
    if rate <= 0:
        raise ValueError(f"rate must be positive: {value!r}")
    return rate


_DUR_US = {"ns": 1e-3, "us": 1.0, "µs": 1.0, "ms": 1_000.0, "s": 1_000_000.0}


def parse_duration_us(value) -> float:
    """Parse "120ms", "200us", "1.5s" or a number (microseconds) -> microseconds."""
    if isinstance(value, bool):
        raise ValueError(f"invalid duration: {value!r}")
    if isinstance(value, (int, float)):
        us = float(value)
    else:
        s = str(value).strip().lower().replace(" ", "")
        m = re.match(r"^(\d+(?:\.\d+)?)(ns|us|µs|ms|s)$", s)
        if not m:
            raise ValueError(f"invalid duration: {value!r} (examples: 120ms, 200us, 1s)")
        us = float(m.group(1)) * _DUR_US[m.group(2)]
    if us < 0:
        raise ValueError(f"duration must be >= 0: {value!r}")
    return us


def duration_us_to_ticks(us: float) -> int:
    ticks = int(round(us * TICK_HZ / 1_000_000))
    return max(1, ticks)


def parse_level(value) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        if value in (0, 1):
            return value
        raise ValueError(f"invalid level: {value!r} (0/1/high/low)")
    key = str(value).strip().lower()
    if key in ("1", "high", "h", "true", "on"):
        return 1
    if key in ("0", "low", "l", "false", "off"):
        return 0
    raise ValueError(f"invalid level: {value!r} (0/1/high/low)")


def parse_parity(value) -> str:
    if isinstance(value, int):
        if value in PARITY_NAMES:
            return PARITY_NAMES[value]
        raise ValueError(f"invalid parity: {value}")
    key = str(value).strip().lower()
    if key not in PARITY_VALUES:
        raise ValueError(f"invalid parity: {value!r} (none/even/odd)")
    return key


def fw_version_str(fw: int) -> str:
    return f"{(fw >> 16) & 0xFF}.{(fw >> 8) & 0xFF}.{fw & 0xFF}"
