# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Xinkerr

"""Declarative test plan runner (plan.yaml -> capture -> decode -> checks)."""
from __future__ import annotations

import os
import re

from .analysis import add_violation_context
from .capture import Capture, export_csv, export_vcd
from .decode import decode_capture, normalize_decode_spec, text_or_hex_to_bytes
from .device import DeviceSession
from .protocol import (
    BOARD_IDS, parse_duration_us, parse_level, parse_mode,
    parse_pin, parse_rate, parse_trigger_type,
    pin_name, status_name,
)
from .result import CliError, check, make_result

SPEC_RESERVED = {"protocol", "input", "decode"}


def parse_signals(raw) -> dict[str, int]:
    signals: dict[str, int] = {}
    if raw is None:
        return signals
    if isinstance(raw, dict):
        for name, pin in raw.items():
            try:
                signals[str(name)] = parse_pin(pin)
            except ValueError as e:
                raise CliError("EINVAL", f"signals.{name}: {e}") from e
        return signals
    if isinstance(raw, list):
        for i, item in enumerate(raw):
            if not isinstance(item, dict) or "name" not in item or "pin" not in item:
                raise CliError("EINVAL", f"signals[{i}] must be {{name, pin}}")
            try:
                signals[str(item["name"])] = parse_pin(item["pin"])
            except ValueError as e:
                raise CliError("EINVAL", f"signals[{i}]: {e}") from e
        return signals
    raise CliError("EINVAL", "signals must be a mapping or a list of {name, pin}")


def resolve_pin(value, signals: dict[str, int]) -> int:
    if isinstance(value, str) and value in signals:
        return signals[value]
    try:
        return parse_pin(value)
    except ValueError as e:
        raise CliError("EINVAL", f"unknown signal or pin {value!r}: {e}") from e


def _resolve_pins(value, signals: dict[str, int]) -> list[int]:
    if isinstance(value, int):
        items = [value]
    elif isinstance(value, str):
        # Could be a comma list of names/GPn or a single signal name
        if value in signals:
            items = [value]
        else:
            items = [p for p in re.split(r"[,\s]+", value.strip()) if p]
    else:
        items = list(value)
    pins = [resolve_pin(v, signals) for v in items]
    pins = sorted(set(pins))
    if not pins:
        raise CliError("EINVAL", "at least one pin is required")
    if pins[-1] - pins[0] + 1 > 32:
        raise CliError("EINVAL", "pin window wider than 32")
    return pins


# ---------------------------------------------------------------- config builders

def resolve_decode_spec(raw, signals: dict[str, int] | None = None) -> dict:
    """Normalize a decode spec from plan.yaml or CLI args (shared validation)."""
    signals = signals or {}
    try:
        return normalize_decode_spec(raw, lambda v: resolve_pin(v, signals))
    except CliError:
        raise
    except ValueError as e:
        raise CliError("EINVAL", str(e)) from e


def normalize_capture_config(raw, signals: dict[str, int], profile: dict | None = None) -> dict:
    if not isinstance(raw, dict):
        raise CliError("EINVAL", "capture must be a mapping")
    if raw.get("pins") is None:
        raise CliError("EINVAL", "capture.pins is required")
    pins = _resolve_pins(raw["pins"], signals)
    rate_raw = raw.get("rate_hz", raw.get("rate", raw.get("sample_rate_hz")))
    if rate_raw is None:
        raise CliError("EINVAL", "capture.rate_hz is required")
    rate_hz = parse_rate(rate_raw)

    window_us = None
    for key in ("max_duration_us", "duration_us", "window_us"):
        if raw.get(key) is not None:
            window_us = int(round(parse_duration_us(raw[key])))
            break
    if window_us is None:
        for key in ("duration_ms", "window_ms"):
            if raw.get(key) is not None:
                window_us = int(round(float(raw[key]) * 1000.0))
                break
    if window_us is None:
        raise CliError("EINVAL", "capture.window_ms (or window_us/max_duration_us) is required")

    pretrigger_us = int(raw.get("pretrigger_us", 0) or 0)
    if raw.get("pretrigger_ms") is not None:
        pretrigger_us = int(round(float(raw["pretrigger_ms"]) * 1000.0))

    trigger_cfg = raw.get("trigger")
    trigger_type = "none"
    trigger_pin = None
    if isinstance(trigger_cfg, dict):
        trigger_type = parse_trigger_type(trigger_cfg.get("type", "none"))
        if trigger_cfg.get("pin") is not None:
            trigger_pin = resolve_pin(trigger_cfg["pin"], signals)
        if trigger_cfg.get("pretrigger_us") is not None:
            pretrigger_us = int(round(parse_duration_us(trigger_cfg["pretrigger_us"])))
        elif trigger_cfg.get("pretrigger_ms") is not None:
            pretrigger_us = int(round(float(trigger_cfg["pretrigger_ms"]) * 1000.0))
    elif isinstance(trigger_cfg, str):
        trigger_type = parse_trigger_type(trigger_cfg)
    elif trigger_cfg is not None:
        raise CliError("EINVAL", "capture.trigger must be a string or mapping")
    if raw.get("trigger_type") is not None:
        trigger_type = parse_trigger_type(raw["trigger_type"])
    if raw.get("trigger_pin") is not None:
        trigger_pin = resolve_pin(raw["trigger_pin"], signals)
    if trigger_type != "none" and trigger_pin is None:
        if len(pins) == 1:
            trigger_pin = pins[0]
        else:
            raise CliError("EINVAL", "capture.trigger.pin is required for multi-pin captures")
    if trigger_pin is not None and trigger_pin not in pins:
        raise CliError("EINVAL", f"trigger pin {pin_name(trigger_pin)} not in capture.pins")

    default_mode = ((profile or {}).get("capture") or {}).get("default_in_mode", "hiz")
    mode = parse_mode(raw.get("in_mode", raw.get("mode", default_mode)), output=False)
    timeout_ms = raw.get("timeout_ms")
    if timeout_ms is not None:
        timeout_ms = int(round(float(timeout_ms)))
    return {
        "pins": pins, "rate_hz": rate_hz, "max_duration_us": window_us,
        "trigger_type": trigger_type, "trigger_pin": trigger_pin,
        "pretrigger_us": pretrigger_us, "in_mode": mode,
        "timeout_ms": timeout_ms, "release": bool(raw.get("release", True)),
    }


# ---------------------------------------------------------------- checks

def pick_decoded(spec: dict, decodes: list[dict]) -> dict:
    if not decodes:
        raise CliError("EDECODE", "expectation needs a decoded result, but the plan has no decode")
    sel = spec.get("decode")
    if sel is None:
        sel = spec.get("protocol")
    if isinstance(sel, bool):
        sel = None
    if isinstance(sel, int):
        if not 0 <= sel < len(decodes):
            raise CliError("EINVAL", f"decode index {sel} out of range ({len(decodes)} decodes)")
        return decodes[sel]
    if isinstance(sel, str):
        low = sel.lower()
        for d in decodes:
            if str(d.get("protocol")).lower() == low:
                return d
        raise CliError("EINVAL", f"no decoded result with protocol {sel!r}")
    if len(decodes) == 1:
        return decodes[0]
    raise CliError("EINVAL", "multiple decode results: set 'decode' (index) or 'protocol' in expectation")


def _runs(bits: list[int]) -> list[tuple[int, int, int]]:
    """Run-length encode bits -> [(level, start_index, length), ...]."""
    if not bits:
        return []
    out = []
    start = 0
    cur = bits[0]
    for i in range(1, len(bits)):
        if bits[i] != cur:
            out.append((cur, start, i - start))
            cur = bits[i]
            start = i
    out.append((cur, start, len(bits) - start))
    return out


# Expectation handlers are registered by name; adding a new expectation type
# only needs a decorated function (spec, name, ctx) -> check dict.
_EXPECTATIONS: dict[str, callable] = {}


def register_expectation(*names: str):
    def deco(fn):
        for n in names:
            _EXPECTATIONS[n] = fn
        return fn
    return deco


def supported_expectations() -> list[str]:
    return sorted(_EXPECTATIONS)


def _need_capture(ctx: dict):
    if ctx["capture"] is None:
        raise CliError("ENODATA", f"expect[{ctx['idx']}] ({ctx['typ']}) needs captured samples")
    return ctx["capture"]


@register_expectation("no_overflow")
def _exp_no_overflow(spec, name, ctx):
    cap = _need_capture(ctx)
    se = cap.stream_end or {}
    dropped = se.get("dropped_total")
    st = se.get("status")
    total = se.get("total_samples")
    complete = total is None or cap.sample_count == total
    passed = cap.stream_end is not None and dropped == 0 and st == 0 and complete
    msg = ""
    if not passed:
        if dropped:
            msg = "samples dropped during capture"
        elif not complete:
            msg = f"capture truncated: got {cap.sample_count} of {total} samples"
        else:
            msg = "stream did not end cleanly"
    return check(name, passed,
                 expected={"dropped_total": 0, "stream_end_status": "OK",
                           "sample_count_equals_total": True},
                 actual={"dropped_total": dropped, "stream_end_status":
                         status_name(st) if st is not None else None,
                         "sample_count": cap.sample_count, "total_samples": total,
                         "timed_out": cap.timed_out},
                 message=msg)


@register_expectation("trigger_seen")
def _exp_trigger_seen(spec, name, ctx):
    cap = _need_capture(ctx)
    ev = cap.trigger_event
    return check(name, ev is not None, expected="EVT_TRIGGER", actual=ev,
                 message="" if ev is not None else "no trigger event was observed")


@register_expectation("decoded_contains")
def _exp_decoded_contains(spec, name, ctx):
    dec = pick_decoded(spec, ctx["decodes"])
    if spec.get("hex") is not None:
        needle = text_or_hex_to_bytes({"hex": spec["hex"]})
        hay = bytes(dec.get("bytes", []))
        passed = needle in hay
        actual = dec.get("hex", "")
    elif spec.get("text") is not None:
        hay = str(dec.get("text", ""))
        needle = str(spec["text"])
        if spec.get("case_insensitive"):
            passed = needle.lower() in hay.lower()
        else:
            passed = needle in hay
        actual = hay
    else:
        raise CliError("EINVAL", "decoded_contains requires 'text' or 'hex'")
    expected = spec.get("text") if spec.get("text") is not None else spec.get("hex")
    return check(name, passed, expected=expected, actual=actual,
                 message="" if passed else "decoded output does not contain expected value")


@register_expectation("decoded_equals")
def _exp_decoded_equals(spec, name, ctx):
    dec = pick_decoded(spec, ctx["decodes"])
    want = text_or_hex_to_bytes(spec)
    if want is None:
        raise CliError("EINVAL", "decoded_equals requires 'text' or 'hex'")
    got = bytes(dec.get("bytes", []))
    passed = got == want
    return check(name, passed, expected={"hex": want.hex(), "length": len(want)},
                 actual={"hex": got.hex(), "length": len(got)},
                 message="" if passed else "decoded bytes do not match")


@register_expectation("decoded_regex")
def _exp_decoded_regex(spec, name, ctx):
    dec = pick_decoded(spec, ctx["decodes"])
    pattern = spec.get("pattern")
    if pattern is None:
        raise CliError("EINVAL", "decoded_regex requires 'pattern'")
    flags = re.S | (re.I if spec.get("case_insensitive") else 0)
    m = re.search(str(pattern), str(dec.get("text", "")), flags)
    actual = m.group(0) if m else None
    return check(name, m is not None, expected=pattern, actual=actual,
                 message="" if m else "pattern not found in decoded text")


@register_expectation("decoded_length")
def _exp_decoded_length(spec, name, ctx):
    dec = pick_decoded(spec, ctx["decodes"])
    n = len(dec.get("bytes", []))
    ok = True
    criteria = {}
    if spec.get("equals") is not None:
        criteria["equals"] = int(spec["equals"])
        ok = ok and n == int(spec["equals"])
    if spec.get("min") is not None:
        criteria["min"] = int(spec["min"])
        ok = ok and n >= int(spec["min"])
    if spec.get("max") is not None:
        criteria["max"] = int(spec["max"])
        ok = ok and n <= int(spec["max"])
    if not criteria:
        raise CliError("EINVAL", "decoded_length requires equals/min/max")
    return check(name, ok, expected=criteria, actual=n,
                 message="" if ok else "decoded byte count out of range")


@register_expectation("decoded_clean", "no_framing_errors")
def _exp_decoded_clean(spec, name, ctx):
    dec = pick_decoded(spec, ctx["decodes"])
    fe = int(dec.get("framing_errors", 0))
    pe = int(dec.get("parity_errors", 0))
    viol = list(dec.get("violations") or [])
    passed = fe == 0 and pe == 0 and not viol
    msg = ""
    if not passed:
        if viol:
            msg = "protocol violations in decoded stream: " + ", ".join(
                sorted({str(v.get("type")) for v in viol}))
        else:
            msg = "framing/parity errors in decoded stream"
    return check(name, passed,
                 expected={"framing_errors": 0, "parity_errors": 0, "violations": 0},
                 actual={"framing_errors": fe, "parity_errors": pe,
                         "violation_count": len(viol), "violations": viol[:10]},
                 message=msg)


@register_expectation("pin_edges")
def _exp_pin_edges(spec, name, ctx):
    cap = _need_capture(ctx)
    if spec.get("pin") is None:
        raise CliError("EINVAL", "pin_edges requires 'pin'")
    pin = resolve_pin(spec["pin"], ctx["signals"])
    edge = str(spec.get("edge", "any")).lower()
    if edge not in ("any", "rising", "falling"):
        raise CliError("EINVAL", "pin_edges edge must be any/rising/falling")
    count = len(cap.pin_edges(pin, edge))
    ok = True
    criteria = {"edge": edge}
    if spec.get("equals") is not None:
        criteria["equals"] = int(spec["equals"])
        ok = ok and count == int(spec["equals"])
    if spec.get("min") is not None:
        criteria["min"] = int(spec["min"])
        ok = ok and count >= int(spec["min"])
    if spec.get("max") is not None:
        criteria["max"] = int(spec["max"])
        ok = ok and count <= int(spec["max"])
    if spec.get("equals") is None and spec.get("min") is None and spec.get("max") is None:
        criteria["min"] = 1
        ok = count >= 1
    return check(name, ok, expected=criteria, actual=count,
                 message="" if ok else f"edge count on {pin_name(pin)} out of range")


@register_expectation("pin_level", "signal_level")
def _exp_pin_level(spec, name, ctx):
    cap = _need_capture(ctx)
    if spec.get("pin") is None:
        raise CliError("EINVAL", "pin_level requires 'pin'")
    pin = resolve_pin(spec["pin"], ctx["signals"])
    want = parse_level(spec.get("level", 1))
    bits = cap.pin_bits(pin)
    at = spec.get("at", "end")
    if at == "start":
        pos = 0
    elif at == "end":
        pos = len(bits) - 1
    elif at == "trigger":
        ev = cap.trigger_event
        if ev is None:
            return check(name, False, expected={"pin": pin_name(pin), "level": want, "at": "trigger"},
                         actual=None, message="no trigger event for level check")
        pos = int(ev.get("sample_index", 0))
    else:
        pos = int(at)
    if pos < 0 or pos >= len(bits):
        return check(name, False, expected={"pin": pin_name(pin), "level": want, "at": at},
                     actual=None, message=f"sample index {pos} out of range 0..{len(bits) - 1}")
    got = bits[pos]
    ok = got == want
    return check(name, ok, expected={"pin": pin_name(pin), "level": want, "at": at},
                 actual={"level": got, "sample": pos},
                 message="" if ok else f"{pin_name(pin)} is {got} at {at}, expected {want}")


@register_expectation("pin_pulse")
def _exp_pin_pulse(spec, name, ctx):
    cap = _need_capture(ctx)
    if spec.get("pin") is None:
        raise CliError("EINVAL", "pin_pulse requires 'pin'")
    pin = resolve_pin(spec["pin"], ctx["signals"])
    level = parse_level(spec.get("level", 1))
    min_us = 0.0
    max_us = float("inf")
    if spec.get("min_us") is not None:
        min_us = float(spec["min_us"])
    elif spec.get("min_ms") is not None:
        min_us = float(spec["min_ms"]) * 1000.0
    if spec.get("max_us") is not None:
        max_us = float(spec["max_us"])
    elif spec.get("max_ms") is not None:
        max_us = float(spec["max_ms"]) * 1000.0
    bits = cap.pin_bits(pin)
    period_us = 1_000_000.0 / cap.sample_rate_hz if cap.sample_rate_hz else 0.0
    matching = []
    for lv, start, length in _runs(bits):
        if lv != level:
            continue
        dur_us = length * period_us
        if min_us <= dur_us <= max_us:
            matching.append(round(dur_us, 3))
    ok = len(matching) > 0
    return check(name, ok,
                 expected={"pin": pin_name(pin), "level": level,
                           "min_us": min_us if min_us else None,
                           "max_us": None if max_us == float("inf") else max_us},
                 actual=matching[:50],
                 message="" if ok else f"no {level} pulse on {pin_name(pin)} within bounds")


@register_expectation("voltage_between")
def _exp_voltage_between(spec, name, ctx):
    device = ctx["device"]
    if device is None:
        raise CliError("ENODEV", "voltage_between expectation requires a connected device")
    if spec.get("ch") is None:
        raise CliError("EINVAL", "voltage_between requires 'ch'")
    ch = int(spec["ch"])
    samples = int(spec.get("samples", 8))
    interval_us = int(spec.get("interval_us", 100))
    res = device.read_adc(ch, samples, interval_us)
    mean_v = res.get("mean_v", 0.0)
    lo = spec.get("min_v")
    hi = spec.get("max_v")
    ok = True
    if lo is not None:
        ok = ok and mean_v >= float(lo)
    if hi is not None:
        ok = ok and mean_v <= float(hi)
    if lo is None and hi is None:
        raise CliError("EINVAL", "voltage_between requires min_v and/or max_v")
    return check(name, ok,
                 expected={"ch": ch, "min_v": lo, "max_v": hi},
                 actual={"mean_v": mean_v, "min_v": res.get("min_v"),
                         "max_v": res.get("max_v"), "vref_mv": res.get("vref_mv")},
                 message="" if ok else f"ADC{ch} mean {mean_v} V outside [{lo}, {hi}]")


def evaluate_check(spec: dict, idx: int, *, capture, decodes: list[dict], device,
                   signals: dict[str, int]) -> dict:
    if isinstance(spec, str):
        spec = {"type": spec}
    if not isinstance(spec, dict):
        raise CliError("EINVAL", f"expect[{idx}] must be a mapping")
    typ = str(spec.get("type", "")).strip().lower()
    fn = _EXPECTATIONS.get(typ)
    if fn is None:
        raise CliError("EINVAL",
                       f"expect[{idx}]: unsupported expectation type {typ!r} "
                       f"(supported: {', '.join(supported_expectations())})")
    name = spec.get("name") or f"{typ}[{idx}]"
    ctx = {"capture": capture, "decodes": decodes, "device": device,
           "signals": signals, "idx": idx, "typ": typ}
    return fn(spec, name, ctx)


# ---------------------------------------------------------------- runner

def _target_checks(plan: dict, device_info: dict) -> list[dict]:
    target = plan.get("target")
    if target is None:
        return []
    out = []
    if isinstance(target, str):
        target = {"board": target}
    if not isinstance(target, dict):
        raise CliError("EINVAL", "target must be a mapping or board name")
    if "board_id" in target or "board" in target:
        if "board_id" in target:
            want_id = int(target["board_id"])
        else:
            key = str(target["board"]).lower()
            if key not in BOARD_IDS:
                raise CliError("EINVAL", f"unknown target.board {target['board']!r}")
            want_id = BOARD_IDS[key]
        got_id = device_info.get("board_id")
        out.append(check("target_board", got_id == want_id,
                         expected={"board_id": want_id},
                         actual={"board_id": got_id, "board": device_info.get("board")},
                         message="" if got_id == want_id else "connected board does not match target"))
    if "fw_version" in target:
        want_fw = str(target["fw_version"])
        got_fw = device_info.get("fw_version_str")
        out.append(check("target_fw_version", got_fw == want_fw,
                         expected=want_fw, actual=got_fw,
                         message="" if got_fw == want_fw else "firmware version does not match target"))
    return out


def _artifact_path(override, plan_dir: str, *candidates):
    if override:
        return override
    for c in candidates:
        if c:
            return c if os.path.isabs(c) else os.path.join(plan_dir, c)
    return None


def execute_plan(plan, *, plan_path: str = "", plan_dir: str | None = None,
                 device: DeviceSession | None = None,
                 save_path: str | None = None,
                 vcd_path: str | None = None,
                 csv_path: str | None = None,
                 profile: dict | None = None) -> dict:
    if not isinstance(plan, dict):
        raise CliError("EINVAL", "plan must be a mapping")
    plan_dir = plan_dir or (os.path.dirname(os.path.abspath(plan_path)) if plan_path else os.getcwd())
    signals = parse_signals(plan.get("signals"))
    capture_raw = plan.get("capture")
    decode_raw = plan.get("decode")
    if decode_raw is None:
        decode_specs_raw = []
    elif isinstance(decode_raw, dict):
        decode_specs_raw = [decode_raw]
    elif isinstance(decode_raw, list):
        decode_specs_raw = decode_raw
    else:
        raise CliError("EINVAL", "decode must be a mapping or list of mappings")
    expect_raw = plan.get("expect") or []
    if isinstance(expect_raw, dict):
        expect_raw = [expect_raw]
    if not isinstance(expect_raw, list):
        raise CliError("EINVAL", "expect must be a list")
    plan_artifacts = plan.get("artifacts") or {}
    if not isinstance(plan_artifacts, dict):
        raise CliError("EINVAL", "artifacts must be a mapping (nrv/vcd/csv)")

    needs_device = (capture_raw is not None or plan.get("target") is not None or
                    any(isinstance(e, dict) and str(e.get("type", "")).lower() == "voltage_between"
                        for e in expect_raw))

    owned = False
    sess = device
    if needs_device and sess is None:
        sess = DeviceSession.open(profile=profile)
        owned = True
    checks: list[dict] = []
    artifacts: list[str] = []
    decodes: list[dict] = []
    cap: Capture | None = None
    offline_cap: Capture | None = None
    try:
        if sess is not None:
            checks.extend(_target_checks(plan, sess.info))
        if capture_raw is not None:
            cfg = normalize_capture_config(capture_raw, signals, profile=profile)
            cap = sess.capture(device_info=dict(sess.info), **cfg)
            nrv = _artifact_path(save_path, plan_dir, capture_raw.get("save"),
                                 plan_artifacts.get("nrv"))
            if nrv:
                artifacts.append(cap.save_nrv(nrv))
            vcd = _artifact_path(vcd_path, plan_dir, plan_artifacts.get("vcd"))
            if vcd:
                artifacts.append(export_vcd(cap, vcd))
            csvp = _artifact_path(csv_path, plan_dir, plan_artifacts.get("csv"))
            if csvp:
                artifacts.append(export_csv(cap, csvp))
        for i, raw in enumerate(decode_specs_raw):
            if not isinstance(raw, dict):
                raise CliError("EINVAL", f"decode[{i}] must be a mapping")
            spec = resolve_decode_spec(raw, signals)
            try:
                if cap is not None:
                    dec = decode_capture(cap, spec)
                    dec["source"] = "capture"
                    context_cap = cap
                else:
                    inp = raw.get("input")
                    if not inp:
                        raise CliError("EINVAL",
                                       f"decode[{i}] needs capture, or an 'input' NRV file when the plan has no capture")
                    path = inp if os.path.isabs(inp) else os.path.join(plan_dir, inp)
                    try:
                        offline_cap = Capture.from_nrv(path)
                    except FileNotFoundError as e:
                        raise CliError("ENOENT", f"capture input not found: {path}") from e
                    except ValueError as e:
                        raise CliError("EINVAL", str(e)) from e
                    dec = decode_capture(offline_cap, spec)
                    dec["source"] = path
                    context_cap = offline_cap
            except ValueError as e:
                raise CliError("EDECODE", f"decode[{i}]: {e}") from e
            try:
                context_edges = int(spec.get("context_edges") or 0)
            except (TypeError, ValueError) as e:
                raise CliError("EINVAL", f"decode[{i}].context_edges must be an integer") from e
            if context_edges > 0:
                add_violation_context(context_cap, dec, context_edges)
            decodes.append(dec)
        check_cap = cap if cap is not None else offline_cap
        ctx_device = sess if needs_device else None
        for i, spec in enumerate(expect_raw):
            checks.append(evaluate_check(spec, i, capture=check_cap, decodes=decodes,
                                         device=ctx_device, signals=signals))
    finally:
        if owned and sess is not None:
            sess.close()

    decoded_out = None
    if len(decodes) == 1:
        decoded_out = decodes[0]
    elif len(decodes) > 1:
        decoded_out = decodes
    data = {
        "plan": plan.get("name") or os.path.basename(plan_path) if plan_path else plan.get("name"),
        "plan_path": plan_path or None,
        "device": dict(sess.info) if sess is not None else None,
        "capture": cap.summary() if cap is not None else None,
        "decode_count": len(decodes),
        "expectation_count": len(expect_raw),
    }
    return make_result("run", data=data, checks=checks, decoded=decoded_out, artifacts=artifacts)
