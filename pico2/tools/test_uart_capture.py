# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Xinkerr

"""UART TX -> PIO capture closed-loop analysis.

Wiring:
    GP20 (UART1_TX) -> GP11 (PIO_IN, window bit 0)
    GP18 (UART0_TX) -> GP15 (PIO_IN, window bit 4)
Input window: GP11..GP15 (width 5 -> 1 byte/sample, bit0=GP11, bit4=GP15).

The script sends a UART message through CDC (COM13=UART1, COM12=UART0),
captures the physical TX line with PIO at 10 MS/s, then decodes the captured
waveform on the PC and compares it byte-for-byte with what was sent.

Usage: python tools/test_uart_capture.py
"""
import struct
import sys
import time
import traceback

import serial
import serial.tools.list_ports

from hn_host import (
    Nerve, STATUS,
    HELLO, RESET,
    SET_PIN, PIO_IN_CFG, PIO_IN_CTRL,
    UART_CFG, UART_CTRL,
    STREAM_SAMPLE, STREAM_END, EVT_TRIGGER,
    FUNC_PIO_IN, FUNC_UART0_TX, FUNC_UART1_TX,
    MODE_IN_HIZ,
)

PASS = 0
FAIL = 0

IN_PINS = [11, 15]      # base=11, width=5, bps=1
BIT_GP11 = 0
BIT_GP15 = 4


def check(cond, msg):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {msg}")
    else:
        FAIL += 1
        print(f"  FAIL  {msg}")


def st_name(s):
    return STATUS.get(s, f"?{s}")


def find_com_ports():
    ports = [p for p in serial.tools.list_ports.comports() if "1209:0002" in (p.hwid or "").upper()]
    ports.sort(key=lambda p: p.location or "")
    if len(ports) < 2:
        return "COM12", "COM13"
    return ports[0].device, ports[1].device


def decode_uart(samples, sample_rate, baud, bit):
    """Decode 8N1 UART from a list of sample bit values (bit index)."""
    spb = sample_rate / baud
    levels = [(s >> bit) & 1 for s in samples]
    n = len(levels)
    out = bytearray()
    pos = 0
    start_edges = []

    def at(start, off_bits):
        idx = int(round(start + off_bits * spb))
        if idx < 0 or idx >= n:
            return None
        return levels[idx]

    while pos < n - 1:
        # find next falling edge (idle high -> start bit low)
        i = pos
        while i + 1 < n and not (levels[i] == 1 and levels[i + 1] == 0):
            i += 1
        if i + 1 >= n:
            break
        start = i + 1  # first low sample
        if at(start, 0.5) != 0:
            pos = start + 1
            continue
        value = 0
        ok = True
        for k in range(8):
            v = at(start, 1.5 + k)
            if v is None:
                ok = False
                break
            value |= (v << k)
        stop = at(start, 9.5)
        if not ok or stop != 1:
            pos = start + max(1, int(spb * 0.5))
            continue
        out.append(value)
        start_edges.append(start)
        pos = int(round(start + 9.2 * spb))
    return bytes(out), start_edges, spb


def collect_capture(dev, timeout=3.0):
    raw = bytearray()
    end = None
    events = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and end is None:
        for f in dev.poll_stream(100):
            if f["type"] == STREAM_SAMPLE:
                raw.extend(f["payload"])
            elif f["type"] == STREAM_END:
                end = f
            else:
                events.append(f)
    for f in dev.poll_ctrl(2):
        if f["flags"] & 0x02:
            events.append(f)
    return bytes(raw), end, events


def setup(dev):
    req = dev.request
    for pin in IN_PINS:
        st, _, _ = req(SET_PIN, struct.pack("<IBBB", 1 << pin, 1, FUNC_PIO_IN, MODE_IN_HIZ))
        if st != 0:
            raise RuntimeError(f"SET_PIN GP{pin} PIO_IN failed: {st_name(st)}")
    st1, _, _ = req(SET_PIN, struct.pack("<IBBB", 1 << 20, 1, FUNC_UART1_TX, 0))
    st2, _, _ = req(SET_PIN, struct.pack("<IBBB", 1 << 18, 1, FUNC_UART0_TX, 0))
    if st1 != 0 or st2 != 0:
        raise RuntimeError(f"SET_PIN UART TX failed: {st1}/{st2}")


def teardown(dev):
    req = dev.request
    req(PIO_IN_CTRL, bytes([0]))
    req(UART_CTRL, bytes([0, 0]))
    req(UART_CTRL, bytes([1, 0]))
    req(SET_PIN, struct.pack("<IBBB", (1 << 11) | (1 << 15) | (1 << 18) | (1 << 20), 0, 0, 0))


def run_case(dev, label, port_name, uart_port, tx_pin, bit, baud, msg,
             pre_us, dur_us, sample_rate=10_000_000):
    global PASS, FAIL
    req = dev.request
    print(f"[{label}] {port_name} UART{uart_port} GP{tx_pin} -> bit{bit}, {baud} baud, {len(msg)}B")
    st, body, _ = req(UART_CFG, struct.pack("<BBBBI", uart_port, 8, 0, 1, baud))
    actual_baud = struct.unpack("<I", body[:4])[0] if len(body) >= 4 else 0
    st2, _, _ = req(UART_CTRL, bytes([uart_port, 1]))
    check(st == 0 and st2 == 0, f"UART{uart_port} cfg actual_baud={actual_baud} enable ({st_name(st)}/{st_name(st2)})")

    trig_pin = 11 if bit == BIT_GP11 else 15
    cfg = (bytes([len(IN_PINS)]) + bytes(IN_PINS) + bytes([2, trig_pin]) +
           struct.pack("<III", pre_us, dur_us, sample_rate))
    st, body, _ = req(PIO_IN_CFG, cfg)
    actual_rate = struct.unpack("<I", body[:4])[0]
    check(st == 0 and actual_rate == sample_rate,
          f"PIO_IN_CFG trigger=falling GP{trig_pin} pre={pre_us}us dur={dur_us}us rate={actual_rate}")

    ser = serial.Serial(port_name, baud, timeout=0.5, write_timeout=1.0)
    try:
        st, _, _ = req(PIO_IN_CTRL, bytes([1]))
        check(st == 0, f"capture started ({st_name(st)})")
        time.sleep(0.002)  # let pretrigger history fill
        ser.reset_input_buffer()
        ser.write(msg)
        ser.flush()
    finally:
        ser.close()

    samples, end, events = collect_capture(dev, timeout=3.0)
    trig = next((e for e in events if e["type"] == EVT_TRIGGER), None)
    if trig is None:
        deadline = time.monotonic() + 0.5
        while time.monotonic() < deadline and trig is None:
            for f in dev.poll_ctrl(10):
                if f["flags"] & 0x02 and f["type"] == EVT_TRIGGER:
                    trig = f
    check(end is not None and trig is not None, "capture complete + EVT_TRIGGER received")
    if end is None or trig is None:
        return

    end_status, total, dropped = struct.unpack("<HII", end["payload"][:10])
    pin, trig_idx = struct.unpack("<BI", trig["payload"][:5])
    check(pin == trig_pin and dropped == 0,
          f"EVT_TRIGGER pin={pin} idx={trig_idx}, STREAM_END total={total} dropped={dropped}")

    decoded, edges, spb = decode_uart(samples, actual_rate, actual_baud, bit)
    ok = decoded == msg
    check(ok, f"decoded {len(decoded)} bytes == sent {len(msg)} bytes")
    if not ok:
        print(f"    sent   : {msg!r}")
        print(f"    decoded: {decoded!r}")
    # Report measured start-edge spacing (bit timing sanity check)
    if len(edges) >= 2:
        gaps = [edges[i + 1] - edges[i] for i in range(len(edges) - 1)]
        print(f"    samples/bit={spb:.3f}; start-edge gaps (samples)={gaps[:6]} (1 byte = {10*spb:.1f})")
    else:
        print(f"    samples/bit={spb:.3f}; start edges={len(edges)}")
    # Also check idle/stop levels: stop bit high already validated in decoder
    req(PIO_IN_CTRL, bytes([0]))


def main():
    com0, com1 = find_com_ports()
    print(f"COM ports: UART0={com0}, UART1={com1}")
    dev = Nerve()
    try:
        dev.request(RESET, b"", timeout=0.5)
    except TimeoutError:
        pass
    dev.close()
    time.sleep(1.0)
    dev = None
    for _ in range(20):
        try:
            dev = Nerve()
            break
        except Exception:
            time.sleep(0.25)
    if dev is None:
        raise RuntimeError("device did not reconnect after RESET")
    st, _, _ = dev.request(HELLO, bytes([0x11]))
    check(st == 0, "HELLO OK after reset")

    setup(dev)
    # 115200 baud: UART1 (GP20->GP11) and UART0 (GP18->GP15)
    msg1 = b"HW Nerve UART1 probe @115200\r\n"
    run_case(dev, "capture 1", com1, 1, 20, BIT_GP11, 115200, msg1,
             pre_us=300, dur_us=6000)
    msg0 = b"HW Nerve UART0 probe @115200\r\n"
    run_case(dev, "capture 2", com0, 0, 18, BIT_GP15, 115200, msg0,
             pre_us=300, dur_us=6000)
    # 1 Mbaud: UART1 (GP20->GP11)
    msg_fast = bytes([(i * 7 + 0x30) & 0xFF for i in range(32)])
    run_case(dev, "capture 3", com1, 1, 20, BIT_GP11, 1_000_000, msg_fast,
             pre_us=100, dur_us=900)

    teardown(dev)
    dev.close()
    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
