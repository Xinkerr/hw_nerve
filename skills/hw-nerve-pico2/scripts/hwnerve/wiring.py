# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Xinkerr

"""Wiring planner: DUT <-> Pico 2 pin assignment and step-by-step hookup guide.

Used by the `wire` CLI command. The AI presents the returned steps to the user
one at a time and waits for confirmation before any capture/drive operation.
"""
from __future__ import annotations

import re

from .protocol import parse_pin, pin_name
from .result import CliError

_LEVEL_WARNING = ("探针数字输入为 1.8–5.0 V 逻辑（阈值判决）；ADC GP26–28 仅 0–3.3 V。"
                  "超出范围必须加分压/电平转换。")
_GROUND_NOTE = "共地是必须的，否则所有电平无参考。"
_NO_POWER_WARNING = "不要将探针 3V3 与目标板电源直接并联，除非确认供电方案；目标板应独立供电或按设计供电。"


def _parse_omit(text: str) -> set[str]:
    return {s.strip().upper() for s in re.split(r"[,\s]+", text or "") if s.strip()}


def _parse_pin_map(text: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for item in re.split(r"[,\s]+", (text or "").strip()):
        if not item:
            continue
        if "=" in item:
            k, v = item.split("=", 1)
        elif ":" in item:
            k, v = item.split(":", 1)
        else:
            raise CliError("EINVAL", f"invalid --pin-map item {item!r} (expected NAME=GPx)")
        try:
            out[k.strip().upper()] = parse_pin(v.strip())
        except ValueError as e:
            raise CliError("EINVAL", f"--pin-map {item!r}: {e}") from e
    return out


def _protocol_signals(protocol: str, mode: str, raw_signals: list[str],
                      omit: set[str]) -> tuple[list[dict], list[str], dict]:
    """Return (signals, warnings, meta) before pin assignment."""
    warnings: list[str] = []
    meta: dict = {}
    if protocol == "i2c":
        signals = [
            {"name": "SCL", "direction": "input", "function": "PIO_IN 高阻监听",
             "note": "I2C 时钟线；总线需外部上拉，空闲时应为高电平"},
            {"name": "SDA", "direction": "bidir", "function": "PIO_IN 高阻监听（开漏语义）",
             "note": "I2C 数据线；总线需外部上拉，空闲时应为高电平"},
        ]
        warnings += ["I2C 为开漏总线，必须有外部上拉电阻（或目标板已有）；探针只监听，不会主动驱动总线。"]
    elif protocol == "spi":
        signals = [
            {"name": "SCK", "direction": "input", "function": "PIO_IN 高阻监听",
             "note": "SPI 时钟"},
            {"name": "MOSI", "direction": "input", "function": "PIO_IN 高阻监听",
             "note": "主机输出/从机输入（探针监听方向）"},
            {"name": "MISO", "direction": "input", "function": "PIO_IN 高阻监听",
             "note": "主机输入/从机输出；不需要可 --omit MISO"},
            {"name": "CS", "direction": "input", "function": "PIO_IN 高阻监听",
             "note": "片选（低有效或高有效按目标协议）；不需要可 --omit CS"},
        ]
        warnings += ["SPI 为推挽信号，探针高阻监听；确认 MOSI/MISO 方向与目标板一致。"]
    elif protocol == "uart":
        if mode == "bridge":
            meta["bridge"] = True
            signals = [
                {"name": "DUT_RX", "direction": "output", "function": "UART TX（探针→DUT）",
                 "note": "接到被调试设备的 RX（交叉连接）"},
                {"name": "DUT_TX", "direction": "input", "function": "UART RX（DUT→探针）",
                 "note": "接到被调试设备的 TX（交叉连接）"},
            ]
            warnings += ["UART 需要交叉连接 TX↔RX；bridge 模式会驱动 DUT_RX，先确认目标板电压/方向安全。"]
        else:
            signals = [
                {"name": "DUT_TX", "direction": "input", "function": "PIO_IN 高阻监听",
                 "note": "接到被调试设备的 TX（探针旁听发送波形，不驱动）"},
            ]
    elif protocol == "onewire":
        signals = [
            {"name": "DQ", "direction": "bidir", "function": "PIO_IN 高阻监听（开漏语义）",
             "note": "1-Wire 数据线；需要外部上拉到 3.3V（典型 4.7kΩ）"},
        ]
        warnings += ["1-Wire 必须外部上拉（典型 4.7kΩ 到 3.3V）；探针监听时不驱动总线。"]
    elif protocol == "custom":
        signals = []
        for item in raw_signals:
            name, _, role = item.partition(":")
            name = name.strip().upper()
            role = (role or "in").strip().lower()
            if not name:
                raise CliError("EINVAL", "custom --signal requires NAME[:in|out|bidir]")
            if role in ("in", "input"):
                direction = "input"
            elif role in ("out", "output"):
                direction = "output"
            elif role in ("bidir", "bidirectional", "io"):
                direction = "bidir"
            else:
                raise CliError("EINVAL", f"invalid --signal role {role!r} (in/out/bidir)")
            signals.append({"name": name, "direction": direction,
                            "function": "PIO_IN 高阻监听" if direction != "output" else "PIO_OUT（探针驱动）",
                            "note": ""})
        if not signals:
            raise CliError("EINVAL", "custom protocol requires at least one --signal (e.g. --signal CLK:in)")
        if any(s["direction"] == "output" for s in signals):
            warnings += ["包含探针输出引脚：确认目标板对应引脚是输入/可安全驱动后，再使用 drive 命令武装输出。"]
    else:
        raise CliError("EINVAL", f"unsupported protocol for wire: {protocol!r}")

    if omit:
        signals = [s for s in signals if s["name"].upper() not in omit]
        if not signals:
            raise CliError("EINVAL", "all signals were omitted")
    return signals, warnings, meta


def _reserved_pins(profile: dict) -> set[int]:
    reserved = {0, 1}  # debug UART default off; keep free for safety
    reserved.update(profile.get("adc_pins") or [])
    for pins in (profile.get("uart_defaults") or {}).values():
        reserved.add(int(pins["tx"]))
        reserved.add(int(pins["rx"]))
    return reserved


def plan_wiring(*, protocol: str, profile: dict, mode: str = "observe",
                port: int = 0, raw_signals: list[str] | None = None,
                omit: str = "", pin_map_text: str = "") -> dict:
    protocol = str(protocol).lower()
    mode = str(mode).lower()
    if protocol != "uart" or mode != "bridge":
        mode_out = "observe"
    else:
        mode_out = "bridge"
    signals, warnings, meta = _protocol_signals(
        protocol, mode_out, list(raw_signals or []), _parse_omit(omit))
    overrides = _parse_pin_map(pin_map_text)
    names = [s["name"].upper() for s in signals]
    for name in overrides:
        if name not in names:
            raise CliError("EINVAL", f"--pin-map refers to unknown signal {name!r} "
                           f"(signals: {', '.join(s['name'] for s in signals)})")

    reserved = _reserved_pins(profile)
    pin_map: dict[str, int] = {}
    used: set[int] = set()
    bridge_pins = None
    if protocol == "uart" and mode_out == "bridge":
        if port not in (0, 1):
            raise CliError("EINVAL", f"UART port must be 0 or 1, got {port}")
        uart_pins = (profile.get("uart_defaults") or {}).get(str(port))
        if not uart_pins:
            raise CliError("EINVAL", f"profile has no uart_defaults for port {port}")
        bridge_pins = {"DUT_RX": int(uart_pins["tx"]), "DUT_TX": int(uart_pins["rx"])}

    # Reserve explicit overrides, then auto-assign the rest from profile pio_pins
    for s in signals:
        name_u = s["name"].upper()
        if name_u in overrides:
            pin = overrides[name_u]
            pin_map[s["name"]] = pin
            used.add(pin)
    if bridge_pins:
        for s in signals:
            name_u = s["name"].upper()
            if name_u in overrides:
                continue
            pin = bridge_pins[name_u]
            pin_map[s["name"]] = pin
            used.add(pin)
    pool = [int(p) for p in (profile.get("pio_pins") or [])]
    for s in signals:
        if s["name"] in pin_map:
            continue
        pick = None
        for p in pool:
            if p in used or p in reserved:
                continue
            if p >= int(profile.get("gpio_count", 32)):
                continue
            pick = p
            break
        if pick is None:
            raise CliError("EINVAL", "no free PIO pin in profile pio_pins for wiring",
                           {"pio_pins": pool, "used": sorted(used), "reserved": sorted(reserved)})
        pin_map[s["name"]] = pick
        used.add(pick)

    # Validate explicit pins are not duplicated and not in reserved set
    pin_to_signal: dict[int, str] = {}
    for name, pin in pin_map.items():
        if pin in pin_to_signal:
            raise CliError("EINVAL", f"pin {pin_name(pin)} assigned to both "
                           f"{pin_to_signal[pin]} and {name}")
        pin_to_signal[pin] = name
        if pin >= int(profile.get("gpio_count", 32)):
            raise CliError("EINVAL", f"{name}: {pin_name(pin)} exceeds profile gpio_count")
        if pin in reserved:
            allowed_bridge = bool(bridge_pins and pin in bridge_pins.values())
            if not allowed_bridge:
                raise CliError("EINVAL",
                               f"{name}: {pin_name(pin)} is reserved by profile "
                               f"(uart/adc/debug pins); pick another pin",
                               {"reserved": sorted(reserved), "pin_map": pin_map})

    steps = [{
        "step": 1,
        "dut_signal": "GND",
        "pico_pin": "GND",
        "function": "ground",
        "direction": "—",
        "instruction": "先将被调试设备的 GND 与 Pico 2 的 GND 连接（共地）",
        "note": _GROUND_NOTE,
    }]
    for i, s in enumerate(signals, start=2):
        pin = pin_map[s["name"]]
        note = s.get("note", "")
        if protocol == "uart" and mode_out == "bridge":
            port_label = f"UART{port}"
            func = f"{port_label} {'TX' if s['name'] == 'DUT_RX' else 'RX'}"
        else:
            func = s.get("function", "PIO_IN 高阻监听")
        steps.append({
            "step": i,
            "dut_signal": s["name"],
            "pico_pin": pin_name(pin),
            "function": func,
            "direction": s["direction"],
            "instruction": f"将被调试设备的 {s['name']} 连接到 Pico 2 的 {pin_name(pin)}（{func}）",
            "note": note,
        })

    warnings = list(warnings)
    warnings.append(_LEVEL_WARNING)
    warnings.append(_NO_POWER_WARNING)

    verify_pins = [pin_name(pin_map[s["name"]]) for s in signals]
    if protocol == "i2c":
        verify = {"pins": verify_pins, "rate": "1M", "window_ms": 1, "in_mode": "up",
                  "expect": "空闲时 SCL/SDA 均为高电平（若目标板无外部上拉）"}
    elif protocol == "spi":
        verify = {"pins": verify_pins, "rate": "10M", "window_ms": 1, "in_mode": "hiz",
                  "expect": "CS 空闲无效电平，SCK 空闲电平符合 CPOL"}
    elif protocol == "uart":
        verify = {"pins": verify_pins, "rate": "1M", "window_ms": 2, "in_mode": "hiz",
                  "expect": "DUT_TX 空闲为高（UART 空闲态）"}
    elif protocol == "onewire":
        verify = {"pins": verify_pins, "rate": "1M", "window_ms": 2, "in_mode": "up",
                  "expect": "DQ 空闲为高（外部上拉）"}
    else:
        verify = {"pins": verify_pins, "rate": "1M", "window_ms": 2, "in_mode": "hiz",
                  "expect": "各信号空闲电平符合预期，无 stuck 低/高"}
    verify["command"] = (
        f"capture --pins {','.join(verify_pins)} --rate {verify['rate']} "
        f"--window-ms {verify['window_ms']} --in-mode {verify['in_mode']} --analyze"
    )

    data = {
        "protocol": protocol,
        "mode": mode_out,
        "pin_map": {name: pin_name(pin) for name, pin in pin_map.items()},
        "steps": steps,
        "warnings": warnings,
        "verify": verify,
    }
    if protocol == "uart" and mode_out == "bridge":
        data["port"] = port
    return data
