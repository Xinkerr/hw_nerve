# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Xinkerr

"""Command line interface for the HW Nerve skill.

Every command prints one JSON document to stdout:
    {ok, verdict, command, checks, decoded, artifacts, data}
Exit code: 0 pass, 1 verdict fail, 2 error.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from contextlib import contextmanager

from . import __version__
from .analysis import add_violation_context, analyze_capture, edges_stream
from .capture import Capture, export_csv, export_vcd
from .config import load_profile
from .decode import decode_capture, supported_protocols
from .device import DeviceSession, find_uart_com, list_cdc_ports
from .plan import execute_plan, resolve_decode_spec
from .protocol import (
    TICK_HZ, duration_us_to_ticks, parse_duration_us, parse_level,
    parse_mode, parse_pin, parse_pins, parse_rate, pin_name,
)
from .result import CliError, check, emit, error_result, exit_code, make_result
from .uart_monitor import (
    cmd_monitor_clear, cmd_monitor_status, cmd_monitor_stop, reject_read_if_monitoring,
    inspect_monitor, require_idle_or_raise, run_monitor, send_via_monitor,
)
from .wiring import plan_wiring
from .yaml_lite import YamlError, load_file as load_yaml_file


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise CliError("EINVAL", f"invalid arguments: {message}")


# ---------------------------------------------------------------- argparse setup

def _add_decode_options(p: argparse.ArgumentParser, *, required: bool = False) -> None:
    p.add_argument("--protocol", choices=supported_protocols(),
                   required=required, default=None,
                   help=f"解码协议 ({'/'.join(supported_protocols())})；capture 中可选")
    p.add_argument("--pin", help="数据引脚 (uart/onewire)，如 GP19")
    p.add_argument("--baud", type=parse_rate, help="UART 波特率，如 115200 或 1M")
    p.add_argument("--data-bits", type=int, default=8, choices=[5, 6, 7, 8])
    p.add_argument("--parity", choices=["none", "even", "odd"], default="none")
    p.add_argument("--stop-bits", type=int, default=1, choices=[1, 2])
    p.add_argument("--sclk", help="SPI 时钟引脚")
    p.add_argument("--mosi", help="SPI MOSI 引脚")
    p.add_argument("--miso", help="SPI MISO 引脚")
    p.add_argument("--cs", help="SPI 片选引脚（可选）")
    p.add_argument("--cs-active", type=parse_level, default=0, help="SPI 片选有效电平 (0/1)")
    p.add_argument("--cpol", type=int, choices=[0, 1], default=0)
    p.add_argument("--cpha", type=int, choices=[0, 1], default=0)
    p.add_argument("--bit-order", choices=["msb", "lsb"], default="msb")
    p.add_argument("--word-size", type=int, default=8)
    p.add_argument("--scl", help="I2C SCL 引脚")
    p.add_argument("--sda", help="I2C SDA 引脚")
    p.add_argument("--context-edges", type=int, default=0, metavar="N",
                   help="为每个 violation 附加上下文边沿片段（目标 sample 前后各 N 个边沿）")


def _add_artifact_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--save", metavar="FILE.nrv", help="保存采集到 .nrv 文件")
    p.add_argument("--vcd", metavar="FILE.vcd", help="导出 VCD 波形")
    p.add_argument("--csv", metavar="FILE.csv", help="导出 CSV 采样表")


def build_parser() -> argparse.ArgumentParser:
    parser = JsonArgumentParser(
        prog="hw-nerve",
        description="HW Nerve 硬件探针 CLI：所有命令输出 JSON + verdict（退出码 0=pass, 1=fail, 2=error）",
    )
    parser.add_argument("--version", action="version", version=f"hw-nerve-pico2-skill {__version__}")
    parser.add_argument("--config", metavar="FILE.json",
                        help="硬件 profile JSON（覆盖默认引脚/安全上限；也可设 HW_NERVE_PROFILE）")
    parser.add_argument("--compact", action="store_true", help="输出单行 JSON")
    parser.add_argument("--debug", action="store_true", help="错误时在 stderr 打印堆栈")
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    # scan
    sub.add_parser("scan", help="发现设备并握手，返回板型/固件/状态与 CDC 串口")

    # status
    sub.add_parser("status", help="读取设备状态、计数器与引脚电平")

    # wire (connection guide)
    p = sub.add_parser("wire", help="调试前接线引导：生成 DUT↔Pico2 引脚分配与逐条接线步骤")
    p.add_argument("--protocol", required=True,
                   choices=["i2c", "spi", "uart", "onewire", "custom"],
                   help="被调试信号类型")
    p.add_argument("--mode", choices=["observe", "bridge"], default="observe",
                   help="仅 uart：observe=旁听 DUT TX（默认）；bridge=探针 UART 透传收发")
    p.add_argument("--port", type=int, choices=[0, 1], default=0,
                   help="uart bridge 使用的 UART 端口 (0/1，默认 0)")
    p.add_argument("--signal", action="append", default=None, metavar="NAME[:in|out|bidir]",
                   help="custom 模式信号，可重复，如 --signal CLK:in --signal DATA:in")
    p.add_argument("--omit", default="", help="省略的信号名，逗号分隔（如 MISO,CS）")
    p.add_argument("--pin-map", default="", metavar="NAME=GPx,...",
                   help="指定部分/全部引脚映射；未指定的从 profile pio_pins 自动分配")

    # analyze
    p = sub.add_parser("analyze", help="波形级分析 .nrv：电平/边沿/脉宽/毛刺（定位时序与电平异常）")
    p.add_argument("input", help=".nrv 采集文件路径")
    p.add_argument("--pins", help="只分析指定引脚（默认全部采集引脚）")
    wg = p.add_mutually_exclusive_group()
    wg.add_argument("--window-ms", nargs=2, type=float, metavar=("FROM", "TO"),
                    help="只分析时间窗口（相对采集起点，毫秒）")
    wg.add_argument("--window-us", nargs=2, type=float, metavar=("FROM", "TO"),
                    help="只分析时间窗口（相对采集起点，微秒）")
    p.add_argument("--glitch-us", type=float, help="报告宽度 <= 该值（微秒）的脉冲为毛刺")
    p.add_argument("--edges", action="store_true", help="输出边沿时间列表")
    p.add_argument("--max-edges", type=int, default=200, help="边沿列表上限（默认 200）")

    # edges (compact RLE / unified delta edge stream)
    p = sub.add_parser("edges", help="多引脚紧凑边沿流/RLE（delta 采样 + 位图，或每脚 [电平, 采样数]）")
    p.add_argument("input", help=".nrv 采集文件路径")
    p.add_argument("--pins", help="只输出指定引脚（默认全部采集引脚）")
    p.add_argument("--mode", choices=["events", "rle"], default="events",
                   help="events=多脚统一 delta 边沿流（默认）；rle=每脚 [level, duration_samples]")
    wg = p.add_mutually_exclusive_group()
    wg.add_argument("--window-ms", nargs=2, type=float, metavar=("FROM", "TO"))
    wg.add_argument("--window-us", nargs=2, type=float, metavar=("FROM", "TO"))
    p.add_argument("--max-edges", type=int, default=2000,
                   help="events 模式：最多输出事件数；rle 模式：每脚最多输出 run 数（默认 2000）")

    # capture
    p = sub.add_parser("capture", help="按速率/窗口采集数字波形，可选直接解码")
    p.add_argument("--pins", required=True, help="采集引脚，如 GP19 或 GP9,GP10,GP11")
    p.add_argument("--rate", required=True, type=parse_rate, help="采样率 Hz，如 1000000 / 500k / 10M")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--window-ms", type=float, help="采集窗口（毫秒）")
    g.add_argument("--window-us", type=float, help="采集窗口（微秒）")
    g.add_argument("--duration-ms", type=float, help="同 --window-ms")
    g.add_argument("--duration-us", type=float, help="同 --window-us")
    p.add_argument("--trigger", choices=["none", "rising", "falling", "either"], default="none")
    p.add_argument("--trigger-pin", help="触发电平所在引脚（默认取 --pins）")
    p.add_argument("--pretrigger-us", type=int, help="触发前保留时长（微秒）")
    p.add_argument("--pretrigger-ms", type=float, help="触发前保留时长（毫秒）")
    p.add_argument("--timeout-ms", type=int, help="整次采集超时（默认按窗口自动计算）")
    p.add_argument("--in-mode", default=None, help="输入电气模式：hiz/up/down（默认取 profile，通常 hiz）")
    p.add_argument("--keep-pins", action="store_true", help="采集结束后不释放引脚")
    p.add_argument("--analyze", action="store_true", help="附带波形级分析（电平/边沿/脉宽/毛刺）")
    _add_artifact_options(p)
    _add_decode_options(p)

    # decode
    p = sub.add_parser("decode", help="离线解码 .nrv 采集文件（UART/SPI/I2C/1-Wire）")
    p.add_argument("input", help=".nrv 采集文件路径")
    _add_decode_options(p, required=True)
    p.add_argument("--vcd", metavar="FILE.vcd", help="同时导出 VCD")
    p.add_argument("--csv", metavar="FILE.csv", help="同时导出 CSV")
    p.add_argument("--out", metavar="FILE.json", help="把解码结果另存为 JSON 文件")

    # drive
    p = sub.add_parser("drive", help="输出电平或任意波形（带安全时长上限，默认操作后释放）")
    dsub = p.add_subparsers(dest="drive_cmd", metavar="<subcommand>")
    dl = dsub.add_parser("level", help="驱动 GPIO 电平并保持一段时间")
    dl.add_argument("--pin", required=True, help="输出引脚，如 GP6 或 GP6,GP7")
    dl.add_argument("--level", required=True, help="high/low/1/0")
    dl.add_argument("--hold-ms", type=float, default=100.0, help="保持毫秒数（默认 100）")
    dl.add_argument("--mode", default="strong", help="输出模式：strong/weak/od（默认 strong）")
    dl.add_argument("--stay", action="store_true", help="保持后不释放/不解除武装")
    dl.add_argument("--max-ms", type=float, default=None, help="安全上限（默认取 profile，通常 10000 ms）")

    dp = dsub.add_parser("play", help="PIO 输出记录序列（按键/复位/协议时序模拟）")
    dp.add_argument("--pins", required=True, help="输出引脚窗口，如 GP6 或 GP6,GP7")
    src = dp.add_mutually_exclusive_group(required=True)
    src.add_argument("--pattern", help="简写模式：level@duration,... 如 0@120ms,1@10ms")
    src.add_argument("--records", help="JSON 记录数组或 @file.json，每项 {levels:{GP6:1}, duration:'120ms'}")
    dp.add_argument("--mode", default="strong", help="输出模式：strong/weak/od（默认 strong）")
    dp.add_argument("--stay", action="store_true", help="播放后不释放/不解除武装")
    dp.add_argument("--max-ms", type=float, default=None, help="总时长安全上限（默认取 profile，通常 5000 ms）")
    dp.add_argument("--timeout-ms", type=float, help="等待 EVT_PLAY_DONE 的超时")

    dr = dsub.add_parser("release", help="停止输出、解除武装并释放引脚")
    dr.add_argument("--pin", help="要释放的引脚（可选，缺省只解除武装/停止输出）")

    # uart
    p = sub.add_parser("uart", help="UART 透传收发（CDC）与物理线采样解码")
    usub = p.add_subparsers(dest="uart_cmd", metavar="<subcommand>")

    def add_uart_link_opts(sp):
        sp.add_argument("--port", type=int, required=True, choices=[0, 1], help="UART 端口 0/1")
        sp.add_argument("--baud", required=True, type=parse_rate, help="波特率，如 115200")
        sp.add_argument("--data-bits", type=int, default=8, choices=[5, 6, 7, 8])
        sp.add_argument("--parity", choices=["none", "even", "odd"], default="none")
        sp.add_argument("--stop-bits", type=int, default=1, choices=[1, 2])
        sp.add_argument("--tx-pin", help="覆盖默认 TX 引脚 (UART0=GP18, UART1=GP20)")
        sp.add_argument("--rx-pin", help="覆盖默认 RX 引脚 (UART0=GP19, UART1=GP21)")
        sp.add_argument("--com", help="覆盖自动发现的 CDC 串口（如 COM12 或 /dev/ttyACM0）")
        sp.add_argument("--keep", action="store_true", help="结束后保持引脚与 UART 使能")

    us = usub.add_parser("send", help="通过 CDC 向目标 UART 发送数据")
    add_uart_link_opts(us)
    payload = us.add_mutually_exclusive_group(required=True)
    payload.add_argument("--data", help="文本数据（UTF-8）")
    payload.add_argument("--hex", help="十六进制字节，如 55 AA 01")
    us.add_argument("--newline", choices=["none", "lf", "crlf", "cr"], default="none")
    us.add_argument("--timeout-ms", type=int, default=1000)

    ur = usub.add_parser("read", help="从目标 UART 的 CDC 口读取数据")
    add_uart_link_opts(ur)
    ur.add_argument("--timeout-ms", type=int, default=1000, help="总读取超时")
    ur.add_argument("--idle-ms", type=int, default=100, help="空闲多少毫秒后提前结束（0=只在总超时结束）")
    ur.add_argument("--max-bytes", type=int, default=4096)

    um = usub.add_parser("monitor", help="后台持续读取 CDC，并把数据追加到日志文件")
    um.add_argument("--port", type=int, required=True, choices=[0, 1], help="UART 端口 0/1")
    um.add_argument("--baud", required=True, type=parse_rate, help="波特率，如 115200")
    um.add_argument("--data-bits", type=int, default=8, choices=[5, 6, 7, 8])
    um.add_argument("--parity", choices=["none", "even", "odd"], default="none")
    um.add_argument("--stop-bits", type=int, default=1, choices=[1, 2])
    um.add_argument("--tx-pin", help="覆盖默认 TX 引脚 (UART0=GP18, UART1=GP20)")
    um.add_argument("--rx-pin", help="覆盖默认 RX 引脚 (UART0=GP19, UART1=GP21)")
    um.add_argument("--com", help="覆盖自动发现的 CDC 串口（如 COM12 或 /dev/ttyACM0）")
    um.add_argument("--out", help="日志文件路径（默认当前目录 uart<port>.log）")

    umc = usub.add_parser("monitor-clear", help="清空正在监测的 UART 日志文件")
    umc.add_argument("--port", type=int, required=True, choices=[0, 1], help="UART 端口 0/1")

    ums = usub.add_parser("monitor-status", help="查询 UART 监测是否在运行")
    ums.add_argument("--port", type=int, required=True, choices=[0, 1], help="UART 端口 0/1")

    umx = usub.add_parser("monitor-stop", help="停止 UART 监测并释放引脚")
    umx.add_argument("--port", type=int, required=True, choices=[0, 1], help="UART 端口 0/1")

    uc = usub.add_parser("capture", help="用 PIO 采样 UART TX 波形并在 PC 解码")
    uc.add_argument("--pin", required=True, help="被采样的 UART TX 引脚，如 GP19")
    uc.add_argument("--baud", required=True, type=parse_rate)
    uc.add_argument("--rate", type=parse_rate, help="PIO 采样率（默认约 20×baud，1M..10M）")
    uc.add_argument("--pre-ms", type=float, default=0.3, help="触发前缓冲（默认 0.3 ms）")
    uc.add_argument("--window-ms", type=float, default=10.0, help="触发后采集窗口（默认 10 ms）")
    uc.add_argument("--trigger", choices=["none", "rising", "falling", "either"], default="falling")
    uc.add_argument("--data-bits", type=int, default=8, choices=[5, 6, 7, 8])
    uc.add_argument("--parity", choices=["none", "even", "odd"], default="none")
    uc.add_argument("--stop-bits", type=int, default=1, choices=[1, 2])
    uc.add_argument("--timeout-ms", type=int)
    _add_artifact_options(uc)

    # voltage
    p = sub.add_parser("voltage", help="ADC 电压测量（GP26/27/28）")
    p.add_argument("--ch", type=int, required=True, help="ADC 通道（默认 profile: 0..2 -> GP26..28）")
    p.add_argument("--samples", type=int, default=8, help="样本数 1..64")
    p.add_argument("--interval-us", type=int, default=100, help="采样间隔微秒")
    p.add_argument("--min-v", type=float, help="期望最小电压（均值判定）")
    p.add_argument("--max-v", type=float, help="期望最大电压（均值判定）")
    p.add_argument("--keep", action="store_true", help="结束后保持 ADC 引脚使能")

    # run
    p = sub.add_parser("run", help="执行测试计划 plan.yaml")
    p.add_argument("plan", help="plan.yaml / plan.json 路径")
    p.add_argument("--save", metavar="FILE.nrv", help="覆盖/指定采集保存路径")
    p.add_argument("--vcd", metavar="FILE.vcd", help="导出 VCD")
    p.add_argument("--csv", metavar="FILE.csv", help="导出 CSV")

    return parser


# ---------------------------------------------------------------- helpers

def _duration_us(*, window_ms=None, window_us=None, duration_ms=None,
                 duration_us=None) -> int:
    val = None
    if window_us is not None:
        val = float(window_us)
    elif duration_us is not None:
        val = float(duration_us)
    elif window_ms is not None:
        val = float(window_ms) * 1000.0
    elif duration_ms is not None:
        val = float(duration_ms) * 1000.0
    if val is None:
        raise CliError("EINVAL", "a capture window (--window-ms/--window-us) is required")
    if val <= 0:
        raise CliError("EINVAL", "capture window must be > 0")
    return int(round(val))


def _parse_pins_or_raise(value) -> list[int]:
    try:
        return parse_pins(value)
    except ValueError as e:
        raise CliError("EINVAL", str(e)) from e


def _parse_pin_or_raise(value) -> int:
    try:
        return parse_pin(value)
    except ValueError as e:
        raise CliError("EINVAL", str(e)) from e


def _build_decode_spec(args, default_pin: int | None = None) -> dict | None:
    """Collect CLI decode options into a raw spec and normalize via plan.resolve_decode_spec."""
    proto = getattr(args, "protocol", None)
    if not proto:
        return None
    pin = getattr(args, "pin", None) or default_pin
    if proto == "uart":
        raw = {"protocol": "uart", "pin": pin,
               "baud": getattr(args, "baud", None),
               "data_bits": args.data_bits, "parity": args.parity,
               "stop_bits": args.stop_bits, "idle_level": 1}
    elif proto == "spi":
        raw = {"protocol": "spi", "sclk": args.sclk, "mosi": args.mosi,
               "miso": args.miso, "cs": args.cs, "cpol": args.cpol,
               "cpha": args.cpha, "bit_order": args.bit_order,
               "word_size": args.word_size, "cs_active": args.cs_active}
    elif proto == "i2c":
        raw = {"protocol": "i2c", "scl": args.scl, "sda": args.sda,
               "sda_inactive_level": 1}
    elif proto == "onewire":
        raw = {"protocol": "onewire", "pin": pin}
    else:
        raise CliError("EINVAL", f"unsupported protocol: {proto}")
    return resolve_decode_spec(raw)


def _save_capture_artifacts(cap: Capture, *, save=None, vcd=None, csv=None) -> list[str]:
    artifacts = []
    if save:
        artifacts.append(cap.save_nrv(save))
    if vcd:
        artifacts.append(export_vcd(cap, vcd))
    if csv:
        artifacts.append(export_csv(cap, csv))
    return artifacts


def _capture_and_decode(*, pins, rate_hz, window_us, trigger, trigger_pin,
                        pretrigger_us, in_mode, timeout_ms, keep_pins,
                        save, vcd, csv, decode_spec, profile=None, context_edges=0):
    """Shared capture pipeline: open -> capture -> artifacts -> optional decode."""
    with DeviceSession.open(profile=profile) as sess:
        cap = sess.capture(
            pins, rate_hz, max_duration_us=window_us,
            trigger_type=trigger, trigger_pin=trigger_pin,
            pretrigger_us=pretrigger_us, in_mode=in_mode,
            timeout_ms=timeout_ms, release=not keep_pins,
            device_info=dict(sess.info),
        )
        artifacts = _save_capture_artifacts(cap, save=save, vcd=vcd, csv=csv)
        decoded = None
        if decode_spec:
            try:
                decoded = decode_capture(cap, decode_spec)
            except ValueError as e:
                raise CliError("EDECODE", str(e)) from e
            if context_edges > 0:
                add_violation_context(cap, decoded, context_edges)
        device_info = dict(sess.info)
    return device_info, cap, decoded, artifacts


def _load_json_arg(text: str):
    if text.startswith("@"):
        path = text[1:]
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                return json.load(f)
        except FileNotFoundError as e:
            raise CliError("ENOENT", f"records file not found: {path}") from e
        except Exception as e:
            raise CliError("EINVAL", f"invalid records JSON in {path}: {e}") from e
    try:
        return json.loads(text)
    except Exception as e:
        raise CliError("EINVAL", f"invalid --records JSON: {e}") from e


def _normalize_play_records(pins: list[int], *, pattern: str | None = None,
                            records_text: str | None = None) -> list[dict]:
    base = pins[0]
    width = pins[-1] - base + 1
    allowed = 0
    for p in pins:
        allowed |= 1 << (p - base)
    window_mask = (1 << width) - 1

    def valid_value(v: int) -> int:
        if v & ~window_mask:
            raise CliError("EINVAL", f"level bitmap 0x{v:x} has bits outside pin window GP{base}..GP{pins[-1]}")
        if v & ~allowed:
            raise CliError("EINVAL", f"level bitmap 0x{v:x} sets unlisted pins in the window")
        return v

    out: list[dict] = []
    if pattern is not None:
        tokens = [t.strip() for t in pattern.split(",") if t.strip()]
        if not tokens:
            raise CliError("EINVAL", "--pattern is empty")
        for tok in tokens:
            if "@" not in tok:
                raise CliError("EINVAL", f"bad pattern item {tok!r} (expected level@duration)")
            lvl_s, dur_s = tok.rsplit("@", 1)
            lvl_s = lvl_s.strip()
            try:
                us = parse_duration_us(dur_s)
            except ValueError as e:
                raise CliError("EINVAL", f"bad pattern duration in {tok!r}: {e}") from e
            if us <= 0:
                raise CliError("EINVAL", f"pattern duration must be > 0: {tok!r}")
            ticks = duration_us_to_ticks(us)
            if len(pins) == 1:
                try:
                    val = parse_level(lvl_s)
                except ValueError:
                    try:
                        val = int(lvl_s, 0)
                    except ValueError as e:
                        raise CliError("EINVAL", f"bad pattern level in {tok!r}") from e
            else:
                try:
                    val = int(lvl_s, 0)
                except ValueError as e:
                    raise CliError("EINVAL",
                                   f"multi-pin pattern needs a bitmap value (e.g. 0x1), got {lvl_s!r}") from e
            val = valid_value(val)
            out.append({"value": val, "duration_ticks": ticks})
        return out

    data = _load_json_arg(records_text or "")
    if isinstance(data, dict) and "records" in data:
        data = data["records"]
    if not isinstance(data, list) or not data:
        raise CliError("EINVAL", "--records must be a non-empty JSON array")

    for i, item in enumerate(data):
        if not isinstance(item, dict):
            raise CliError("EINVAL", f"records[{i}] must be an object")
        us = None
        if item.get("duration") is not None:
            try:
                us = parse_duration_us(item["duration"])
            except ValueError as e:
                raise CliError("EINVAL", f"records[{i}].duration: {e}") from e
        elif item.get("duration_us") is not None:
            us = float(item["duration_us"])
        elif item.get("duration_ms") is not None:
            us = float(item["duration_ms"]) * 1000.0
        elif item.get("duration_ticks") is not None:
            ticks = int(item["duration_ticks"])
            if ticks < 1:
                raise CliError("EINVAL", f"records[{i}].duration_ticks must be >= 1")
            levels = item.get("levels", item.get("pin_levels", item.get("pins_levels")))
            val = _levels_value(levels, pins, base, valid_value, i)
            out.append({"value": val, "duration_ticks": ticks})
            continue
        if us is None or us <= 0:
            raise CliError("EINVAL", f"records[{i}] needs a positive duration/duration_us/duration_ms")
        levels = item.get("levels", item.get("pin_levels", item.get("pins_levels")))
        val = _levels_value(levels, pins, base, valid_value, i)
        out.append({"value": val, "duration_ticks": duration_us_to_ticks(us)})
    return out


def _levels_value(levels, pins, base, valid_value, i) -> int:
    if levels is None:
        raise CliError("EINVAL", f"records[{i}].levels is required")
    if isinstance(levels, dict):
        val = 0
        for k, v in levels.items():
            try:
                pin = parse_pin(k)
            except ValueError as e:
                raise CliError("EINVAL", f"records[{i}].levels: {e}") from e
            if pin not in pins:
                raise CliError("EINVAL", f"records[{i}].levels: {pin_name(pin)} not in --pins")
            try:
                bit = parse_level(v)
            except ValueError as e:
                raise CliError("EINVAL", f"records[{i}].levels[{k}]: {e}") from e
            val |= bit << (pin - base)
        return valid_value(val)
    if isinstance(levels, bool):
        levels = int(levels)
    if isinstance(levels, int):
        return valid_value(levels)
    if isinstance(levels, str):
        s = levels.strip()
        try:
            return valid_value(int(s, 0))
        except ValueError:
            if len(pins) == 1:
                try:
                    return valid_value(parse_level(s))
                except ValueError as e:
                    raise CliError("EINVAL", f"records[{i}].levels: {e}") from e
        raise CliError("EINVAL", f"records[{i}].levels: invalid value {levels!r}")
    raise CliError("EINVAL", f"records[{i}].levels must be a mapping or bitmap")


# ---------------------------------------------------------------- command handlers

def cmd_scan(args) -> dict:
    with DeviceSession.open(profile=args.profile) as sess:
        info = dict(sess.info)
        data = {
            "found": True,
            "interface": getattr(sess.client, "path", None),
            "device": info,
            "profile": sess.profile.get("name"),
            "uart_ports": list_cdc_ports(),
        }
    return make_result("scan", data=data)


def cmd_status(args) -> dict:
    with DeviceSession.open(profile=args.profile) as sess:
        data = {
            "device": dict(sess.info),
            "profile": sess.profile.get("name"),
            "status": sess.get_status(),
            "counters": sess.get_counters(),
            "pins": sess.get_pin_state(),
            "uart_ports": list_cdc_ports(),
        }
    return make_result("status", data=data)


def cmd_wire(args) -> dict:
    data = plan_wiring(
        protocol=args.protocol, profile=args.profile, mode=args.mode,
        port=args.port, raw_signals=args.signal or [], omit=args.omit,
        pin_map_text=args.pin_map)
    return make_result("wire", data=data)


def cmd_capture(args) -> dict:
    pins = _parse_pins_or_raise(args.pins)
    window_us = _duration_us(
        window_ms=args.window_ms, window_us=args.window_us,
        duration_ms=args.duration_ms, duration_us=args.duration_us)
    pretrigger_us = 0
    if args.pretrigger_us is not None:
        pretrigger_us = int(args.pretrigger_us)
    elif args.pretrigger_ms is not None:
        pretrigger_us = int(round(args.pretrigger_ms * 1000.0))
    if pretrigger_us < 0:
        raise CliError("EINVAL", "pretrigger must be >= 0")
    trigger_pin = None
    if args.trigger != "none":
        if args.trigger_pin is not None:
            trigger_pin = _parse_pin_or_raise(args.trigger_pin)
        elif len(pins) == 1:
            trigger_pin = pins[0]
        else:
            raise CliError("EINVAL", "--trigger-pin is required for multi-pin capture with trigger")
        if trigger_pin not in pins:
            raise CliError("EINVAL", f"trigger pin {pin_name(trigger_pin)} is not in --pins")
    decode_spec = _build_decode_spec(args, default_pin=pins[0] if len(pins) == 1 else None)
    in_mode_str = args.in_mode or args.profile["capture"]["default_in_mode"]
    try:
        in_mode = parse_mode(in_mode_str, output=False)
    except ValueError as e:
        raise CliError("EINVAL", str(e)) from e

    device_info, cap, decoded, artifacts = _capture_and_decode(
        pins=pins, rate_hz=args.rate, window_us=window_us,
        trigger=args.trigger, trigger_pin=trigger_pin,
        pretrigger_us=pretrigger_us, in_mode=in_mode,
        timeout_ms=args.timeout_ms, keep_pins=args.keep_pins,
        save=args.save, vcd=args.vcd, csv=args.csv, decode_spec=decode_spec,
        profile=args.profile, context_edges=args.context_edges,
    )
    data = {
        "device": device_info,
        "capture": cap.summary(),
        "decode_spec": decode_spec,
    }
    if args.analyze:
        data["analysis"] = analyze_capture(cap)
    return make_result("capture", data=data, decoded=decoded, artifacts=artifacts)


def cmd_analyze(args) -> dict:
    path = args.input
    try:
        cap = Capture.from_nrv(path)
    except FileNotFoundError as e:
        raise CliError("ENOENT", f"capture file not found: {path}") from e
    except (ValueError, OSError) as e:
        raise CliError("EINVAL", f"cannot read {path}: {e}") from e
    pins = _parse_pins_or_raise(args.pins) if args.pins else None
    if args.window_ms is not None:
        from_us, to_us = args.window_ms[0] * 1000.0, args.window_ms[1] * 1000.0
    elif args.window_us is not None:
        from_us, to_us = args.window_us
    else:
        from_us = to_us = None
    if args.glitch_us is not None and args.glitch_us < 0:
        raise CliError("EINVAL", "--glitch-us must be >= 0")
    if args.max_edges <= 0:
        raise CliError("EINVAL", "--max-edges must be > 0")
    try:
        analysis = analyze_capture(
            cap, pins=pins, from_us=from_us, to_us=to_us,
            glitch_us=args.glitch_us, include_edges=args.edges,
            max_edges=args.max_edges)
    except ValueError as e:
        raise CliError("EINVAL", str(e)) from e
    return make_result("analyze", data=analysis)


def cmd_edges(args) -> dict:
    path = args.input
    try:
        cap = Capture.from_nrv(path)
    except FileNotFoundError as e:
        raise CliError("ENOENT", f"capture file not found: {path}") from e
    except (ValueError, OSError) as e:
        raise CliError("EINVAL", f"cannot read {path}: {e}") from e
    pins = _parse_pins_or_raise(args.pins) if args.pins else None
    if args.window_ms is not None:
        from_us, to_us = args.window_ms[0] * 1000.0, args.window_ms[1] * 1000.0
    elif args.window_us is not None:
        from_us, to_us = args.window_us
    else:
        from_us = to_us = None
    try:
        data = edges_stream(cap, pins=pins, from_us=from_us, to_us=to_us,
                            max_edges=args.max_edges, mode=args.mode)
    except ValueError as e:
        raise CliError("EINVAL", str(e)) from e
    return make_result("edges", data=data)


def cmd_decode(args) -> dict:
    path = args.input
    try:
        cap = Capture.from_nrv(path)
    except FileNotFoundError as e:
        raise CliError("ENOENT", f"capture file not found: {path}") from e
    except (ValueError, OSError) as e:
        raise CliError("EINVAL", f"cannot read {path}: {e}") from e
    default_pin = cap.pins[0] if len(cap.pins) == 1 else None
    spec = _build_decode_spec(args, default_pin=default_pin)
    try:
        decoded = decode_capture(cap, spec)
    except ValueError as e:
        raise CliError("EDECODE", str(e)) from e
    if args.context_edges > 0:
        add_violation_context(cap, decoded, args.context_edges)
    artifacts = []
    if args.vcd:
        artifacts.append(export_vcd(cap, args.vcd))
    if args.csv:
        artifacts.append(export_csv(cap, args.csv))
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(decoded, f, ensure_ascii=False, indent=2)
        artifacts.append(args.out)
    data = {
        "input": path,
        "pins": [pin_name(p) for p in cap.pins],
        "sample_rate_hz": cap.sample_rate_hz,
        "sample_count": cap.sample_count,
        "duration_ms": cap.duration_ms,
        "decode_spec": spec,
    }
    return make_result("decode", data=data, decoded=decoded, artifacts=artifacts)


def cmd_drive(args) -> dict:
    if args.drive_cmd == "level":
        pins = _parse_pins_or_raise(args.pin)
        try:
            level = parse_level(args.level)
            mode = parse_mode(args.mode, output=True)
        except ValueError as e:
            raise CliError("EINVAL", str(e)) from e
        if args.hold_ms < 0:
            raise CliError("EINVAL", "--hold-ms must be >= 0")
        max_ms = args.max_ms if args.max_ms is not None else args.profile["drive"]["max_level_ms"]
        if args.hold_ms > max_ms:
            raise CliError("EINVAL",
                           f"--hold-ms {args.hold_ms} exceeds safety limit --max-ms {max_ms}",
                           {"hold_ms": args.hold_ms, "max_ms": max_ms})
        values = 0
        for p in pins:
            values |= level << p
        with DeviceSession.open(profile=args.profile) as sess:
            res = sess.drive_level(pins, values, hold_ms=args.hold_ms, mode=mode, stay=args.stay)
        ok_readback = res["observed_levels"] == res["requested_levels"]
        checks = [check("readback", ok_readback,
                        expected=res["requested_levels"], actual=res["observed_levels"],
                        message="" if ok_readback else "pin readback does not match driven level")]
        return make_result("drive", data=res, checks=checks)

    if args.drive_cmd == "play":
        pins = _parse_pins_or_raise(args.pins)
        try:
            mode = parse_mode(args.mode, output=True)
        except ValueError as e:
            raise CliError("EINVAL", str(e)) from e
        records = _normalize_play_records(pins, pattern=args.pattern, records_text=args.records)
        drive_cfg = args.profile["drive"]
        if len(records) > drive_cfg["max_records"]:
            raise CliError("EINVAL",
                           f"{len(records)} records exceed profile max_records {drive_cfg['max_records']}")
        max_ms = args.max_ms if args.max_ms is not None else drive_cfg["max_play_ms"]
        total_us = sum(r["duration_ticks"] for r in records) * 1_000_000.0 / TICK_HZ
        total_ms = total_us / 1000.0
        if total_ms > max_ms:
            raise CliError("EINVAL",
                           f"pattern total duration {total_ms:.3f} ms exceeds safety limit --max-ms {max_ms}",
                           {"duration_ms": round(total_ms, 3), "max_ms": max_ms})
        with DeviceSession.open(profile=args.profile) as sess:
            res = sess.drive_play(pins, records, mode=mode, stay=args.stay,
                                  timeout_ms=args.timeout_ms)
        res["total_duration_ms"] = round(total_ms, 3)
        return make_result("drive", data=res)

    if args.drive_cmd == "release":
        pins = _parse_pins_or_raise(args.pin) if args.pin else None
        with DeviceSession.open(profile=args.profile) as sess:
            sess.release_outputs(pins)
        return make_result("drive", data={"released_pins": [pin_name(p) for p in pins] if pins else [],
                                          "armed": False})

    raise CliError("EINVAL", "drive requires a subcommand: level / play / release")


def _serial_module():
    try:
        import serial
        return serial
    except Exception as e:
        raise CliError("EUNSUPPORTED", "pyserial is required for uart send/read (pip install pyserial)",
                       {"error": str(e)}) from e


def _open_serial(com: str, uart_cfg: dict, timeout: float):
    serial = _serial_module()
    bytesize = {5: serial.FIVEBITS, 6: serial.SIXBITS, 7: serial.SEVENBITS, 8: serial.EIGHTBITS}[
        int(uart_cfg["data_bits"])]
    parity = {"none": serial.PARITY_NONE, "even": serial.PARITY_EVEN, "odd": serial.PARITY_ODD}[
        uart_cfg["parity"]]
    stopbits = serial.STOPBITS_ONE if int(uart_cfg["stop_bits"]) == 1 else serial.STOPBITS_TWO
    last_err = None
    for attempt in range(2):
        try:
            return serial.Serial(com, baudrate=int(uart_cfg["actual_baud"]),
                                 bytesize=bytesize, parity=parity, stopbits=stopbits,
                                 timeout=timeout, write_timeout=max(0.2, timeout))
        except serial.SerialException as e:
            last_err = e
            if attempt == 0:
                time.sleep(0.1)
    raise CliError("EIO", f"cannot open {com}: {last_err}", {"com": com})


@contextmanager
def _uart_link(args, serial_timeout: float):
    """Configure UART + open CDC COM port, and always clean both up on exit."""
    tx_pin = _parse_pin_or_raise(args.tx_pin) if args.tx_pin else None
    rx_pin = _parse_pin_or_raise(args.rx_pin) if args.rx_pin else None
    with DeviceSession.open(profile=getattr(args, "profile", None)) as sess:
        cfg = sess.configure_uart(args.port, args.baud, data_bits=args.data_bits,
                                  parity=args.parity, stop_bits=args.stop_bits,
                                  tx_pin=tx_pin, rx_pin=rx_pin)
        pins = cfg.pop("pins")
        try:
            com = args.com or find_uart_com(args.port)[0]
            ser = _open_serial(com, cfg, timeout=serial_timeout)
            try:
                yield cfg, com, ser
            finally:
                try:
                    ser.close()
                except Exception:
                    pass
        finally:
            if not args.keep:
                sess.disable_uart(args.port, pins)


def _check_monitor_send_args(args, status: dict) -> None:
    """Reject uart send parameters that differ from the running monitor."""
    mismatches = {}
    if int(args.baud) != int(status.get("baud") or 0):
        mismatches["baud"] = {"requested": int(args.baud), "monitor": status.get("baud")}
    if int(args.data_bits) != int(status.get("data_bits") or 0):
        mismatches["data_bits"] = {"requested": int(args.data_bits),
                                   "monitor": status.get("data_bits")}
    if str(args.parity) != str(status.get("parity") or ""):
        mismatches["parity"] = {"requested": args.parity, "monitor": status.get("parity")}
    if int(args.stop_bits) != int(status.get("stop_bits") or 0):
        mismatches["stop_bits"] = {"requested": int(args.stop_bits),
                                   "monitor": status.get("stop_bits")}
    if args.tx_pin:
        tx_pin = _parse_pin_or_raise(args.tx_pin)
        if tx_pin != int(status.get("tx_pin") or -1):
            mismatches["tx_pin"] = {"requested": tx_pin, "monitor": status.get("tx_pin")}
    if args.rx_pin:
        rx_pin = _parse_pin_or_raise(args.rx_pin)
        if rx_pin != int(status.get("rx_pin") or -1):
            mismatches["rx_pin"] = {"requested": rx_pin, "monitor": status.get("rx_pin")}
    if mismatches:
        raise CliError("EINVAL",
                       "uart send parameters do not match the running monitor",
                       {"port": args.port, "mismatches": mismatches})


def cmd_uart(args) -> dict:
    if args.uart_cmd == "monitor":
        return run_monitor(args)
    if args.uart_cmd == "monitor-clear":
        return cmd_monitor_clear(args.port)
    if args.uart_cmd == "monitor-status":
        return cmd_monitor_status(args.port)
    if args.uart_cmd == "monitor-stop":
        return cmd_monitor_stop(args.port, profile=getattr(args, "profile", None))

    if args.uart_cmd == "send":
        if args.hex is not None:
            h = "".join(args.hex.split())
            if h.lower().startswith("0x"):
                h = h[2:]
            try:
                payload = bytes.fromhex(h)
            except ValueError as e:
                raise CliError("EINVAL", f"invalid --hex: {e}") from e
        else:
            payload = args.data.encode("utf-8")
        nl = {"none": b"", "lf": b"\n", "crlf": b"\r\n", "cr": b"\r"}[args.newline]
        payload += nl
        if args.timeout_ms <= 0:
            raise CliError("EINVAL", "--timeout-ms must be > 0")
        mon = inspect_monitor(args.port)
        if mon["running"]:
            _check_monitor_send_args(args, mon["status"] or {})
            return send_via_monitor(args.port, payload, args.timeout_ms)
        if mon["stale"]:
            require_idle_or_raise(args.port)
        with _uart_link(args, args.timeout_ms / 1000.0) as (cfg, com, ser):
            try:
                written = ser.write(payload)
                ser.flush()
            except Exception as e:
                raise CliError("ETIMEDOUT", f"UART write failed on {com}: {e}", {"com": com}) from e
        data = {"port": args.port, "com": com, "uart": cfg, "bytes_sent": written,
                "hex": payload.hex(), "text": payload.decode("utf-8", errors="replace"),
                "kept": bool(args.keep)}
        if written != len(payload):
            checks = [check("write_complete", False, expected=len(payload), actual=written,
                            message="serial write was incomplete")]
        else:
            checks = [check("write_complete", True, expected=len(payload), actual=written)]
        return make_result("uart", data=data, checks=checks)

    if args.uart_cmd == "read":
        if args.timeout_ms <= 0:
            raise CliError("EINVAL", "--timeout-ms must be > 0")
        if args.max_bytes <= 0:
            raise CliError("EINVAL", "--max-bytes must be > 0")
        reject_read_if_monitoring(args.port)
        buf = bytearray()
        with _uart_link(args, 0.02) as (cfg, com, ser):
            deadline = time.monotonic() + args.timeout_ms / 1000.0
            idle_deadline = deadline
            while time.monotonic() < deadline and len(buf) < args.max_bytes:
                want = min(256, args.max_bytes - len(buf))
                chunk = ser.read(want)
                now = time.monotonic()
                if chunk:
                    buf.extend(chunk)
                    if args.idle_ms > 0:
                        idle_deadline = min(deadline, now + args.idle_ms / 1000.0)
                elif args.idle_ms > 0 and now >= idle_deadline:
                    break
        raw = bytes(buf)
        data = {"port": args.port, "com": com, "uart": cfg, "bytes_received": len(raw),
                "bytes": list(raw), "hex": raw.hex(),
                "text": raw.decode("utf-8", errors="replace"),
                "kept": bool(args.keep),
                "truncated": len(raw) >= args.max_bytes}
        return make_result("uart", data=data)

    if args.uart_cmd == "capture":
        pin = _parse_pin_or_raise(args.pin)
        baud = args.baud
        rd = args.profile["defaults"]
        rate = args.rate or max(
            int(rd["uart_capture_rate_min"]),
            min(int(rd["uart_capture_rate_max"]),
                int(round(baud * float(rd["uart_capture_rate_factor"])))),
        )
        window_us = int(round(args.window_ms * 1000.0))
        pre_us = int(round(args.pre_ms * 1000.0))
        if window_us <= 0:
            raise CliError("EINVAL", "--window-ms must be > 0")
        if pre_us < 0:
            raise CliError("EINVAL", "--pre-ms must be >= 0")
        trigger_pin = pin if args.trigger != "none" else None
        spec = resolve_decode_spec({
            "protocol": "uart", "pin": pin, "baud": baud,
            "data_bits": args.data_bits, "parity": args.parity,
            "stop_bits": args.stop_bits, "idle_level": 1,
        })
        try:
            in_mode = parse_mode(args.profile["capture"]["default_in_mode"], output=False)
        except ValueError as e:
            raise CliError("EINVAL", str(e)) from e
        device_info, cap, decoded, artifacts = _capture_and_decode(
            pins=[pin], rate_hz=rate, window_us=window_us,
            trigger=args.trigger, trigger_pin=trigger_pin,
            pretrigger_us=pre_us, in_mode=in_mode,
            timeout_ms=args.timeout_ms, keep_pins=False,
            save=args.save, vcd=args.vcd, csv=args.csv, decode_spec=spec,
            profile=args.profile,
        )
        data = {"device": device_info, "capture": cap.summary(), "decode_spec": spec}
        return make_result("uart", data=data, decoded=decoded, artifacts=artifacts)

    raise CliError("EINVAL",
                   "uart requires a subcommand: send / read / capture / monitor / "
                   "monitor-clear / monitor-status / monitor-stop")


def cmd_voltage(args) -> dict:
    with DeviceSession.open(profile=args.profile) as sess:
        res = sess.read_adc(args.ch, args.samples, args.interval_us, keep=args.keep)
    checks = []
    if args.min_v is not None or args.max_v is not None:
        mean_v = res.get("mean_v", 0.0)
        ok = True
        if args.min_v is not None:
            ok = ok and mean_v >= args.min_v
        if args.max_v is not None:
            ok = ok and mean_v <= args.max_v
        checks.append(check("voltage_range", ok,
                            expected={"min_v": args.min_v, "max_v": args.max_v},
                            actual={"mean_v": mean_v, "min_v": res.get("min_v"),
                                    "max_v": res.get("max_v")},
                            message="" if ok else "measured mean voltage outside expected range"))
    return make_result("voltage", data=res, checks=checks)


def cmd_run(args) -> dict:
    path = args.plan
    try:
        plan = load_yaml_file(path)
    except FileNotFoundError as e:
        raise CliError("ENOENT", f"plan file not found: {path}") from e
    except (YamlError, ValueError, OSError) as e:
        raise CliError("EINVAL", f"cannot parse plan {path}: {e}") from e
    if plan is None:
        raise CliError("EINVAL", f"plan file is empty: {path}")
    plan_dir = os.path.dirname(os.path.abspath(path))
    return execute_plan(plan, plan_path=path, plan_dir=plan_dir,
                        save_path=args.save, vcd_path=args.vcd, csv_path=args.csv,
                        profile=args.profile)


HANDLERS = {
    "scan": cmd_scan,
    "status": cmd_status,
    "wire": cmd_wire,
    "capture": cmd_capture,
    "analyze": cmd_analyze,
    "edges": cmd_edges,
    "decode": cmd_decode,
    "drive": cmd_drive,
    "uart": cmd_uart,
    "voltage": cmd_voltage,
    "run": cmd_run,
}


def _guess_command(argv: list[str]) -> str:
    for a in argv:
        if a in HANDLERS:
            return a
        if not a.startswith("-"):
            return a
    return ""


def _pop_option(argv: list[str], name: str):
    """Remove --name VALUE / --name=VALUE from anywhere in argv; return (argv, value)."""
    out, value, i = [], None, 0
    while i < len(argv):
        arg = argv[i]
        if arg == name:
            if i + 1 >= len(argv):
                raise CliError("EINVAL", f"{name} requires a value")
            value = argv[i + 1]
            i += 2
            continue
        if arg.startswith(name + "="):
            value = arg.split("=", 1)[1]
            i += 1
            continue
        out.append(arg)
        i += 1
    return out, value


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    compact = False
    debug = False
    parser = build_parser()
    args = None
    try:
        # Allow global options anywhere on the command line.
        compact = "--compact" in argv
        debug = "--debug" in argv
        argv = [a for a in argv if a not in ("--compact", "--debug")]
        argv, config_path = _pop_option(argv, "--config")
        args = parser.parse_args(argv)
        args.profile = load_profile(config_path)
        handler = HANDLERS.get(args.command)
        if handler is None:
            raise CliError("EINVAL", f"unknown command: {args.command!r}")
        result = handler(args)
    except CliError as e:
        result = error_result(getattr(args, "command", None) or _guess_command(argv),
                              e.code, e.message, e.details)
    except TimeoutError as e:
        result = error_result(getattr(args, "command", None) or _guess_command(argv),
                              "ETIMEDOUT", str(e))
    except OSError as e:
        result = error_result(getattr(args, "command", None) or _guess_command(argv),
                              "EIO", str(e), {"errno": getattr(e, "errno", None)})
    except ValueError as e:
        result = error_result(getattr(args, "command", None) or _guess_command(argv),
                              "EINVAL", str(e))
    except Exception as e:  # pragma: no cover - defensive
        result = error_result(getattr(args, "command", None) or _guess_command(argv),
                              "EINTERNAL", f"{type(e).__name__}: {e}")
        if debug:
            traceback.print_exc(file=sys.stderr)
    if debug and not result.get("ok"):
        print(json.dumps(result, ensure_ascii=False), file=sys.stderr)
    emit(result, compact=compact)
    return exit_code(result)
