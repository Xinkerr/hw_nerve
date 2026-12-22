# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Xinkerr

"""Physical closed-loop tests for HW Nerve (requires jumper wires).

Pin allocation follows docs/architecture.md (ADC GP26-28, UART GP18-21 priority).

All pins except ADC (GP26-28), UART (GP18-21) and spare GP22 are used for PIO:
    outputs GP0..GP8 -> inputs GP9..GP17 (9 pairs, one-to-one)
    input window = GP9..GP17 (width 9 -> 2 bytes/sample, bits 0..8 used)
UART cross wiring:
    GP18 (UART0_TX) <-> GP21 (UART1_RX)
    GP20 (UART1_TX) <-> GP19 (UART0_RX)
    (PC side: UART0 = COM12 / MI_01, UART1 = COM13 / MI_03)

Usage: python tools/test_loopback.py
"""
import struct
import sys
import time
import traceback

import serial
import serial.tools.list_ports

from hn_host import (
    Nerve, STATUS,
    EP_DATA_OUT,
    HELLO, RESET,
    SET_PIN, GET_PIN_STATE, OUT_ARM,
    PIO_IN_CFG, PIO_IN_CTRL, PIO_OUT_CFG, PIO_OUT_DATA, PIO_OUT_CTRL,
    UART_CFG, UART_CTRL,
    STREAM_SAMPLE, STREAM_END, EVT_TRIGGER, EVT_PLAY_DONE,
    FUNC_PIO_IN, FUNC_PIO_OUT,
    FUNC_UART0_TX, FUNC_UART0_RX, FUNC_UART1_TX, FUNC_UART1_RX,
    MODE_IN_DOWN, MODE_OUT_STRONG,
)

PASS = 0
FAIL = 0

OUT_PINS = [0, 1, 2, 3, 4, 5, 6, 7, 8]
IN_PINS = [9, 10, 11, 12, 13, 14, 15, 16, 17]
IN_MASK = 0x1FF  # GP9..GP17 -> bits 0..8; 2 bytes/sample (window width 9)
OUT_MASK = 0x1FF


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


def map_out_to_in(out_bits):
    """Output bit j = GPj (j=0..8) -> input bit j = GP(9+j)."""
    return out_bits & OUT_MASK


def decode_samples(raw: bytes):
    return [((raw[i] | (raw[i + 1] << 8)) & IN_MASK) for i in range(0, len(raw), 2)]


def collect_stream(dev, timeout=3.0):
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
    for f in dev.poll_ctrl(1):
        if f["flags"] & 0x02:
            events.append(f)
    return raw, end, events


def wait_play_done(dev, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for f in dev.poll_ctrl(20):
            if f["flags"] & 0x02 and f["type"] == EVT_PLAY_DONE:
                return f
            if f["flags"] & 0x02:
                dev.events.append(f)
    return None


def find_com_ports():
    ports = [p for p in serial.tools.list_ports.comports() if "1209:0002" in (p.hwid or "").upper()]
    ports.sort(key=lambda p: p.location or "")
    if len(ports) < 2:
        return "COM12", "COM13"
    return ports[0].device, ports[1].device


def setup_pio_pins(dev):
    req = dev.request
    # Inputs pull-down (safe when outputs Hi-Z)
    for pin in IN_PINS:
        st, _, _ = req(SET_PIN, struct.pack("<IBBB", 1 << pin, 1, FUNC_PIO_IN, MODE_IN_DOWN))
        if st != 0:
            raise RuntimeError(f"SET_PIN IN GP{pin} failed: {st_name(st)}")
    for pin in OUT_PINS:
        st, _, _ = req(SET_PIN, struct.pack("<IBBB", 1 << pin, 1, FUNC_PIO_OUT, MODE_OUT_STRONG))
        if st != 0:
            raise RuntimeError(f"SET_PIN OUT GP{pin} failed: {st_name(st)}")


def teardown_pio_pins(dev):
    req = dev.request
    req(PIO_OUT_CTRL, bytes([0]))
    req(OUT_ARM, bytes([0]))
    req(PIO_IN_CTRL, bytes([0]))
    mask = 0
    for p in IN_PINS + OUT_PINS:
        mask |= 1 << p
    req(SET_PIN, struct.pack("<IBBB", mask, 0, 0, 0))


def pio_test_no_trigger(dev):
    print("[pio loopback: 9-channel waveform / timing]")
    req = dev.request
    # 6 records x 5 ms = 30 ms; capture 45 ms @ 100 kS/s
    records = [0x000, 0x1FF, 0x155, 0x0AA, 0x100, 0x001]
    dur = 750_000  # 5 ms = 750000 ticks
    payload = struct.pack("<IH", 0, len(records)) + b"".join(
        struct.pack("<II", v, dur) for v in records)
    st, _, _ = req(PIO_OUT_CFG, bytes([len(OUT_PINS)]) + bytes(OUT_PINS) + struct.pack("<I", len(records)))
    st2, _, _ = req(PIO_OUT_DATA, payload, ep=EP_DATA_OUT)
    cfg = bytes([len(IN_PINS)]) + bytes(IN_PINS) + bytes([0, 0]) + struct.pack("<III", 0, 45000, 100_000)
    st3, body, _ = req(PIO_IN_CFG, cfg)
    actual = struct.unpack("<I", body[:4])[0]
    check(st == 0 and st2 == 0 and st3 == 0 and actual == 100_000,
          f"configure 9ch out + 9ch in cfg ({st_name(st)}/{st_name(st2)}/{st_name(st3)} actual={actual})")
    req(OUT_ARM, bytes([1]))
    req(PIO_IN_CTRL, bytes([1]))
    st, _, _ = req(PIO_OUT_CTRL, bytes([1]))
    raw, end, events = collect_stream(dev, timeout=3.0)
    done = next((e for e in events if e["type"] == EVT_PLAY_DONE), None)
    if done is None:
        done = wait_play_done(dev, 0.5)
    samples = decode_samples(raw)
    check(st == 0 and end is not None and done is not None,
          f"capture/playback completed (samples={len(samples)}, done={done is not None})")
    if len(samples) != 4500:
        check(False, f"expected 4500 samples (45ms), got {len(samples)}")
        return

    # Find transitions on the mapped output bitmap
    out_seq = [s & OUT_MASK for s in samples]
    # Run-length encode the output bitmap, ignoring short (<10 samples)
    # physical transition transients when pins are released to Hi-Z.
    runs = []
    start = 0
    for i in range(1, len(out_seq) + 1):
        if i == len(out_seq) or out_seq[i] != out_seq[start]:
            runs.append((out_seq[start], i - start))
            start = i
    segs = [(v, n) for v, n in runs if n >= 10]
    states = [v for v, _ in segs]
    # initial idle 0 and record 0 (0x000) have no transition between them
    expected_states = [records[0]] + records[1:] + [0x000]
    ok_states = states == expected_states
    check(ok_states, f"9-bit channel states in order {[hex(x) for x in states]}")
    data_len = {v: n for v, n in segs}
    durations = [data_len[r] for r in records[1:]]
    # first 4 data records are exact 5ms; the last includes playback-end
    # detection + pins-to-Hi-Z latency
    ok_dur = (len(durations) == len(records) - 1 and
              all(abs(x - 500) <= 3 for x in durations[:-1]) and
              500 <= durations[-1] <= 560)
    check(ok_dur, f"5 ms record durations at 100kS/s -> samples {durations}")
    # Ensure every channel was seen high and low
    all_high = 0
    all_low = OUT_MASK
    for v in states:
        all_high |= v
        all_low &= v
    check(all_high == OUT_MASK and all_low == 0x00, "all 9 channels toggled high and low")


def pio_test_trigger(dev):
    print("[pio loopback: triggered capture]")
    req = dev.request
    # record 0 low 5ms, record 1 only GP0 high 5ms, record 2 only GP1 high 5ms
    recs = [(0x000, 750_000), (0x001, 750_000), (0x002, 750_000)]
    req(PIO_OUT_CFG, bytes([len(OUT_PINS)]) + bytes(OUT_PINS) + struct.pack("<I", len(recs)))
    payload = struct.pack("<IH", 0, len(recs)) + b"".join(struct.pack("<II", v, d) for v, d in recs)
    req(PIO_OUT_DATA, payload, ep=EP_DATA_OUT)
    # trigger rising on GP9 (wired to GP0), pre 2ms (200), post 3ms (300) @100k
    cfg = bytes([len(IN_PINS)]) + bytes(IN_PINS) + bytes([1, 9]) + struct.pack("<III", 2000, 3000, 100_000)
    st, body, _ = req(PIO_IN_CFG, cfg)
    actual = struct.unpack("<I", body[:4])[0]
    check(st == 0 and actual == 100_000, f"trigger capture cfg ({st_name(st)} actual={actual})")
    req(OUT_ARM, bytes([1]))
    req(PIO_IN_CTRL, bytes([1]))
    st, _, _ = req(PIO_OUT_CTRL, bytes([1]))
    raw, end, events = collect_stream(dev, timeout=3.0)
    samples = decode_samples(raw)
    trig = next((e for e in events if e["type"] == EVT_TRIGGER), None)
    if trig is None:
        # event may have arrived on control endpoint during streaming loop
        deadline = time.monotonic() + 0.5
        while time.monotonic() < deadline and trig is None:
            for f in dev.poll_ctrl(10):
                if f["flags"] & 0x02 and f["type"] == EVT_TRIGGER:
                    trig = f
    done = wait_play_done(dev, 1.0)
    check(st == 0 and end is not None and done is not None, "triggered capture completed")
    if trig is not None and end is not None and len(samples) == 500:
        pin, idx = struct.unpack("<BI", trig["payload"][:5])
        exp_out = map_out_to_in(0x001)
        ok = (pin == 9 and idx == 200 and
              all(s == map_out_to_in(0x000) for s in samples[:200]) and
              all(s == exp_out for s in samples[200:])
            )
        check(ok, f"trigger pin={pin} idx={idx}; 200 pre low + 300 post high (0x{exp_out:x})")
    else:
        check(False, f"triggered capture mismatch (trig={trig is not None}, end={end is not None}, n={len(samples)})")


def pio_test_fast(dev):
    print("[pio loopback: 10 MS/s high-speed trigger]")
    req = dev.request
    # 100 us per record, walking one-hot across 9 outputs (rec0 low, then GP0..GP8)
    seq = [0x000] + [1 << i for i in range(9)]
    dur = 15_000  # 100 us
    payload = struct.pack("<IH", 0, len(seq)) + b"".join(struct.pack("<II", v, dur) for v in seq)
    req(PIO_OUT_CFG, bytes([len(OUT_PINS)]) + bytes(OUT_PINS) + struct.pack("<I", len(seq)))
    req(PIO_OUT_DATA, payload, ep=EP_DATA_OUT)
    # trigger rising GP9 (wired to GP0), pre 200us, post 900us @10MS/s
    cfg = bytes([len(IN_PINS)]) + bytes(IN_PINS) + bytes([1, 9]) + struct.pack("<III", 200, 900, 10_000_000)
    st, body, _ = req(PIO_IN_CFG, cfg)
    actual = struct.unpack("<I", body[:4])[0]
    check(st == 0 and actual == 10_000_000, f"10MS/s capture cfg ({st_name(st)} actual={actual})")
    req(OUT_ARM, bytes([1]))
    req(PIO_IN_CTRL, bytes([1]))
    st, _, _ = req(PIO_OUT_CTRL, bytes([1]))
    raw, end, events = collect_stream(dev, timeout=3.0)
    samples = decode_samples(raw)
    done = next((e for e in events if e["type"] == EVT_PLAY_DONE), None)
    if done is None:
        done = wait_play_done(dev, 0.5)
    if end is not None and len(samples) == 11000:
        # pre 200us (2000 samples) + post 900us (9000 samples = 9 x 100us one-hot)
        pre_ok = all(s == map_out_to_in(0x000) for s in samples[:2000])
        seq_ok = True
        for i in range(9):
            exp = map_out_to_in(1 << i)
            seg = samples[2000 + i * 1000: 2000 + (i + 1) * 1000]
            if seg != [exp] * 1000:
                seq_ok = False
                break
        check(pre_ok and seq_ok, "10MS/s trigger: pre low + 9 x 100us one-hot GP0..GP8 exact")
    else:
        check(False, f"10MS/s capture mismatch (end={end is not None}, n={len(samples)})")


def pio_test_gp0_gp1(dev):
    print("[pio loopback: GP0 <-> GP1 (debug UART disabled)]")
    req = dev.request
    # Same single jumper is tested in both directions: output -> input.
    for out_pin, in_pin, label in [(0, 1, "GP0->GP1"), (1, 0, "GP1->GP0")]:
        st1, _, _ = req(SET_PIN, struct.pack("<IBBB", 1 << out_pin, 1, FUNC_PIO_OUT, MODE_OUT_STRONG))
        st2, _, _ = req(SET_PIN, struct.pack("<IBBB", 1 << in_pin, 1, FUNC_PIO_IN, MODE_IN_DOWN))
        st3, _, _ = req(PIO_OUT_CFG, bytes([1, out_pin]) + struct.pack("<I", 2))
        # high 10ms, low 10ms
        data = struct.pack("<IH", 0, 2) + struct.pack("<II", 1, 1_500_000) + struct.pack("<II", 0, 1_500_000)
        st4, _, _ = req(PIO_OUT_DATA, data, ep=EP_DATA_OUT)
        cfg = bytes([1, in_pin, 0, 0]) + struct.pack("<III", 0, 25000, 100_000)
        st5, body, _ = req(PIO_IN_CFG, cfg)
        actual = struct.unpack("<I", body[:4])[0]
        req(OUT_ARM, bytes([1]))
        req(PIO_IN_CTRL, bytes([1]))
        st6, _, _ = req(PIO_OUT_CTRL, bytes([1]))
        raw, end, events = collect_stream(dev, timeout=2.0)
        done = next((e for e in events if e["type"] == EVT_PLAY_DONE), None)
        if done is None:
            done = wait_play_done(dev, 0.5)
        ok_cfg = all(x == 0 for x in (st1, st2, st3, st4, st5, st6)) and actual == 100_000
        check(ok_cfg, f"{label} configure ({st1}/{st2}/{st3}/{st4}/{st5}/{st6}, actual={actual})")
        samples = [b & 1 for b in raw]
        edges = [i for i in range(1, len(samples)) if samples[i] != samples[i - 1]]
        runs = []
        start = 0
        for i in range(1, len(samples) + 1):
            if i == len(samples) or samples[i] != samples[start]:
                runs.append((samples[start], i - start))
                start = i
        high_runs = [n for v, n in runs if v == 1 and n >= 10]
        ok = (end is not None and done is not None and len(high_runs) == 1 and
              abs(high_runs[0] - 1000) <= 5)
        check(ok, f"{label} 10ms high pulse captured ({len(raw)} samples, high runs={high_runs}, edges={edges[:4]})")
        req(PIO_OUT_CTRL, bytes([0]))
        req(OUT_ARM, bytes([0]))
        req(PIO_IN_CTRL, bytes([0]))
        req(SET_PIN, struct.pack("<IBBB", (1 << out_pin) | (1 << in_pin), 0, 0, 0))


def uart_test_gp0_gp1(dev, com0):
    print("[uart self-loopback on GP0/GP1]")
    req = dev.request
    st1, _, _ = req(SET_PIN, struct.pack("<IBBB", 1 << 0, 1, FUNC_UART0_TX, 0))
    st2, _, _ = req(SET_PIN, struct.pack("<IBBB", 1 << 1, 1, FUNC_UART0_RX, 0))
    st3, _, _ = req(UART_CFG, struct.pack("<BBBBI", 0, 8, 0, 1, 115200))
    st4, _, _ = req(UART_CTRL, bytes([0, 1]))
    check(st1 == 0 and st2 == 0 and st3 == 0 and st4 == 0,
          f"UART0 on GP0(TX)/GP1(RX) enable ({st1}/{st2}/{st3}/{st4})")
    try:
        ser = serial.Serial(com0, 115200, timeout=0.5)
        try:
            msg = bytes([(i * 17 + 5) & 0xFF for i in range(512)])
            ser.reset_input_buffer()
            ser.write(msg); ser.flush()
            got = ser.read(len(msg))
            check(got == msg, f"UART0 GP0->GP1 self-loop 512B ({len(got)}B)")
        finally:
            ser.close()
    except Exception as e:
        check(False, f"UART0 GP0/GP1 test error: {e}")
    req(UART_CTRL, bytes([0, 0]))
    req(SET_PIN, struct.pack("<IBBB", (1 << 0) | (1 << 1), 0, 0, 0))


def uart_test(dev, com0, com1):
    print(f"[uart cross loopback: UART0={com0} <-> UART1={com1}]")
    req = dev.request
    # configure pins (GP4/5/12/13 reserved for UART)
    for pin, fn in [(18, FUNC_UART0_TX), (19, FUNC_UART0_RX), (20, FUNC_UART1_TX), (21, FUNC_UART1_RX)]:
        st, _, _ = req(SET_PIN, struct.pack("<IBBB", 1 << pin, 1, fn, 0))
        if st != 0:
            check(False, f"SET_PIN UART pin GP{pin} failed: {st_name(st)}")
            return

    def cfg_both(baud, bits=8, parity=0, stop=1):
        st0, b0, _ = req(UART_CFG, struct.pack("<BBBBI", 0, bits, parity, stop, baud))
        st1, b1, _ = req(UART_CFG, struct.pack("<BBBBI", 1, bits, parity, stop, baud))
        a0 = struct.unpack("<I", b0[:4])[0] if len(b0) >= 4 else 0
        a1 = struct.unpack("<I", b1[:4])[0] if len(b1) >= 4 else 0
        return st0 == 0 and st1 == 0, a0, a1

    ok, a0, a1 = cfg_both(115200)
    st0, _, _ = req(UART_CTRL, bytes([0, 1]))
    st1, _, _ = req(UART_CTRL, bytes([1, 1]))
    check(ok and st0 == 0 and st1 == 0, f"UART0/1 cfg 115200 ({a0}/{a1}) + enable ({st0}/{st1})")

    for baud, size in [(115200, 256), (115200, 2048), (1_000_000, 4096), (3_000_000, 4096)]:
        s0 = serial.Serial(com0, baud, timeout=1.0, write_timeout=2.0)
        s1 = serial.Serial(com1, baud, timeout=1.0, write_timeout=2.0)
        try:
            msg01 = bytes([(i * 13 + 7) & 0xFF for i in range(size)])
            msg10 = bytes([(i * 29 + 3) & 0xFF for i in range(size)])
            s0.reset_input_buffer(); s1.reset_input_buffer()
            t0 = time.monotonic()
            s0.write(msg01); s0.flush()
            g1 = s1.read(size)
            dt1 = time.monotonic() - t0
            t0 = time.monotonic()
            s1.write(msg10); s1.flush()
            g0 = s0.read(size)
            dt0 = time.monotonic() - t0
            check(g1 == msg01 and g0 == msg10,
                  f"UART cross {baud} baud {size}B bidirectional: U0->U1 {len(g1)}B {dt1*1000:.0f}ms, U1->U0 {len(g0)}B {dt0*1000:.0f}ms")
        finally:
            s0.close(); s1.close()

    # Line coding: 8E1 on both sides
    ok, _, _ = cfg_both(115200, 8, 1, 1)
    s0 = serial.Serial(com0, 115200, parity=serial.PARITY_EVEN, timeout=0.5)
    s1 = serial.Serial(com1, 115200, parity=serial.PARITY_EVEN, timeout=0.5)
    try:
        msg = b"EVEN PARITY 12345"
        s0.reset_input_buffer(); s1.reset_input_buffer()
        s0.write(msg); s0.flush()
        got = s1.read(len(msg))
        check(ok and got == msg, f"UART 8E1 cross (got {got!r})")
    finally:
        s0.close(); s1.close()

    # Last-writer-wins: CDC line coding (9600) vs UART_CFG override (115200)
    ok, _, _ = cfg_both(115200)
    s0 = serial.Serial(com0, 9600, timeout=0.5)
    s1 = serial.Serial(com1, 9600, timeout=0.5)
    try:
        time.sleep(0.05)
        # Both CDC opens set both UARTs to 9600 -> should pass
        s0.reset_input_buffer(); s1.reset_input_buffer()
        m = b"sync-9600"
        s0.write(m); s0.flush()
        g = s1.read(len(m))
        check(g == m, f"CDC SET_LINE_CODING 9600 applied to both UARTs (got {g!r})")
        # UART_CFG overrides port0 only -> mismatch, should garble
        st, body, _ = req(UART_CFG, struct.pack("<BBBBI", 0, 8, 0, 1, 115200))
        s0.reset_input_buffer(); s1.reset_input_buffer()
        s0.write(b"\x55" * 64); s0.flush()
        time.sleep(0.1)
        garbled = s1.read(64)
        check(st == 0 and garbled != b"\x55" * 64, f"UART_CFG override port0 -> baud mismatch garbled ({len(garbled)}B)")
        # Override port1 too -> restores
        st, _, _ = req(UART_CFG, struct.pack("<BBBBI", 1, 8, 0, 1, 115200))
        time.sleep(0.05)
        s0.reset_input_buffer(); s1.reset_input_buffer()
        m = b"restored-115200"
        s0.write(m); s0.flush()
        g = s1.read(len(m))
        check(st == 0 and g == m, f"UART_CFG override port1 restores 115200 (got {g!r})")
    finally:
        s0.close(); s1.close()

    req(UART_CTRL, bytes([1, 0]))
    req(UART_CTRL, bytes([0, 0]))
    req(SET_PIN, struct.pack("<IBBB", (1 << 18) | (1 << 19) | (1 << 20) | (1 << 21), 0, 0, 0))


def main():
    com0, com1 = find_com_ports()
    print(f"COM ports: UART0={com0}, UART1={com1}")
    dev = Nerve()
    print("opened:", dev.path)
    # Clean start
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
    st, body, _ = dev.request(HELLO, bytes([0x11]))
    check(st == 0, "HELLO OK after reset")

    # --- PIO closed loop ---
    setup_pio_pins(dev)
    pio_test_no_trigger(dev)
    pio_test_trigger(dev)
    pio_test_fast(dev)
    teardown_pio_pins(dev)

    # --- UART cross loopback ---
    uart_test(dev, com0, com1)

    dev.close()
    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
