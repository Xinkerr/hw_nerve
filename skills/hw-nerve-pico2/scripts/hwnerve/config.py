# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Xinkerr

"""Hardware profile / defaults (JSON overlay, generic across probe variants).

Defaults match the stock Pico 2 HW Nerve pin map. Override per board or wiring
with ``--config FILE`` or the ``HW_NERVE_PROFILE`` environment variable.
"""
from __future__ import annotations

import copy
import json
import os

from .protocol import parse_mode
from .result import CliError

DEFAULT_PROFILE = {
    "name": "pico2-default",
    "gpio_count": 32,
    "adc_pins": [26, 27, 28],
    "pio_pins": list(range(2, 18)) + [22],
    "uart_defaults": {
        "0": {"tx": 18, "rx": 19},
        "1": {"tx": 20, "rx": 21},
    },
    "drive": {
        "max_level_ms": 10000.0,
        "max_play_ms": 5000.0,
        "max_records": 100000,
    },
    "capture": {
        "default_in_mode": "hiz",
        "trigger_timeout_margin_ms": 2000.0,
        "min_timeout_ms": 2500.0,
    },
    "defaults": {
        "uart_capture_rate_factor": 20,
        "uart_capture_rate_min": 1000000,
        "uart_capture_rate_max": 10000000,
    },
}


def _merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def _pin(v, label: str) -> int:
    if isinstance(v, bool):
        raise CliError("EINVAL", f"profile {label}: invalid pin {v!r}")
    try:
        pin = int(str(v).upper().replace("GPIO", "").replace("GP", ""))
    except (TypeError, ValueError) as e:
        raise CliError("EINVAL", f"profile {label}: invalid pin {v!r}") from e
    if not 0 <= pin <= 31:
        raise CliError("EINVAL", f"profile {label}: pin out of range 0..31: {pin}")
    return pin


def _positive(v, label: str, *, integer: bool = False) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0:
        raise CliError("EINVAL", f"profile {label}: must be positive, got {v!r}")
    return int(v) if integer else float(v)


def _validate_profile(profile: dict) -> dict:
    gc = profile.get("gpio_count")
    if isinstance(gc, bool) or not isinstance(gc, int) or not 1 <= gc <= 32:
        raise CliError("EINVAL", f"profile gpio_count must be an integer 1..32, got {gc!r}")

    adc = profile.get("adc_pins")
    if not isinstance(adc, list) or not adc:
        raise CliError("EINVAL", "profile adc_pins must be a non-empty list")
    profile["adc_pins"] = [_pin(v, f"adc_pins[{i}]") for i, v in enumerate(adc)]

    pio_pins = profile.get("pio_pins")
    if not isinstance(pio_pins, list) or not pio_pins:
        raise CliError("EINVAL", "profile pio_pins must be a non-empty list")
    profile["pio_pins"] = [_pin(v, f"pio_pins[{i}]") for i, v in enumerate(pio_pins)]

    uart = profile.get("uart_defaults")
    if not isinstance(uart, dict):
        raise CliError("EINVAL", "profile uart_defaults must be a mapping")
    for port, pins in uart.items():
        if not isinstance(pins, dict) or "tx" not in pins or "rx" not in pins:
            raise CliError("EINVAL", f"profile uart_defaults.{port} must be {{tx, rx}}")
        pins["tx"] = _pin(pins["tx"], f"uart_defaults.{port}.tx")
        pins["rx"] = _pin(pins["rx"], f"uart_defaults.{port}.rx")

    drive = profile.get("drive")
    if not isinstance(drive, dict):
        raise CliError("EINVAL", "profile drive must be a mapping")
    drive["max_level_ms"] = _positive(drive.get("max_level_ms"), "drive.max_level_ms")
    drive["max_play_ms"] = _positive(drive.get("max_play_ms"), "drive.max_play_ms")
    drive["max_records"] = _positive(drive.get("max_records"), "drive.max_records", integer=True)

    cap = profile.get("capture")
    if not isinstance(cap, dict):
        raise CliError("EINVAL", "profile capture must be a mapping")
    try:
        parse_mode(cap.get("default_in_mode", "hiz"), output=False)
    except ValueError as e:
        raise CliError("EINVAL", f"profile capture.default_in_mode: {e}") from e
    cap["trigger_timeout_margin_ms"] = _positive(
        cap.get("trigger_timeout_margin_ms"), "capture.trigger_timeout_margin_ms")
    cap["min_timeout_ms"] = _positive(cap.get("min_timeout_ms"), "capture.min_timeout_ms")

    defaults = profile.get("defaults")
    if not isinstance(defaults, dict):
        raise CliError("EINVAL", "profile defaults must be a mapping")
    defaults["uart_capture_rate_factor"] = _positive(
        defaults.get("uart_capture_rate_factor"), "defaults.uart_capture_rate_factor")
    defaults["uart_capture_rate_min"] = _positive(
        defaults.get("uart_capture_rate_min"), "defaults.uart_capture_rate_min", integer=True)
    defaults["uart_capture_rate_max"] = _positive(
        defaults.get("uart_capture_rate_max"), "defaults.uart_capture_rate_max", integer=True)
    return profile


def load_profile(path: str | None = None) -> dict:
    profile = copy.deepcopy(DEFAULT_PROFILE)
    path = path or os.environ.get("HW_NERVE_PROFILE") or os.environ.get("HW_NERVE_CONFIG")
    if path:
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
        except FileNotFoundError as e:
            raise CliError("ENOENT", f"profile file not found: {path}") from e
        except Exception as e:
            raise CliError("EINVAL", f"invalid profile {path}: {e}") from e
        if not isinstance(data, dict):
            raise CliError("EINVAL", "profile must be a JSON object")
        profile = _merge(profile, data)
    return _validate_profile(profile)
