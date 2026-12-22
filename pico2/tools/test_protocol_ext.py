# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Xinkerr

"""Extended on-device protocol tests for HW Nerve.

Covers pin modes / validation, UART boundaries, PIO output multi-pin and
63-record max block, output timing measured via internal gap-pin capture,
trigger/pretrigger exactness, wide sample packing, sustained 500 kS/s and
10 MS/s 20 ms burst, overflow drop accounting, CRC/resync counters and RESET.

Usage: python tools/test_protocol_ext.py
"""
import struct
import sys
import time
import traceback

from hn_host import (
    Nerve, STATUS, FLAG_EVENT,
    EP_CMD_OUT, EP_DATA_OUT,
    HELLO, GET_STATUS, RESET, GET_COUNTERS,
    SET_PIN, GET_PIN_STATE, GPIO_WRITE, OUT_ARM,
    PIO_IN_CFG, PIO_IN_CTRL, PIO_OUT_CFG, PIO_OUT_DATA, PIO_OUT_CTRL,
    UART_CFG, UART_CTRL,
    STREAM_SAMPLE, STREAM_END, EVT_TRIGGER, EVT_ERROR, EVT_PLAY_DONE,
    FUNC_GPIO, FUNC_PIO_IN, FUNC_PIO_OUT, FUNC_ADC,
    FUNC_UART0_TX, FUNC_UART1_TX, FUNC_UART1_RX,
    MODE_IN_HIZ, MODE_IN_UP, MODE_IN_DOWN,
    MODE_OUT_WEAK, MODE_OUT_STRONG, MODE_OUT_OD, MODE_ANALOG,
    encode_frame,
)

PASS = 0
FAIL = 0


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


def collect_stream(dev, timeout=2.0, want_end=True):
    samples = bytearray()
    frames = []
    events = []
    end = None
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and (end is None or not want_end):
        got = dev.poll_stream(50)
        for f in got:
            if f["type"] == STREAM_SAMPLE:
                samples.extend(f["payload"])
                frames.append(f)
            elif f["type"] == STREAM_END:
                end = f
            else:
                events.append(f)
        if end is not None and not want_end:
            break
    return samples, frames, end, events


def wait_event(dev, typ, timeout=2.0):
    for f in dev.events:
        if f["type"] == typ:
            dev.events.remove(f)
            return f
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for f in dev.poll_ctrl(20):
            if f["flags"] & FLAG_EVENT:
                dev.events.append(f)
        for f in dev.events:
            if f["type"] == typ:
                dev.events.remove(f)
                return f
    return None


def main():
    dev = Nerve()
    print("opened:", dev.path)

    # Start from a clean, freshly-rebooted device state (RESET clears config).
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
        raise RuntimeError("device did not come back after initial RESET")
    req = dev.request

    # ---------------- 0. initial state / pre-config errors -------------
    print("[initial]")
    st, body, _ = req(HELLO, bytes([0x11]))
    check(st == 0 and struct.unpack("<BI", body[:5])[0] == 0x11, "HELLO v1.1 OK")
    st, _, _ = req(PIO_IN_CTRL, bytes([1]))
    check(st == 1, f"PIO_IN_CTRL start before CFG -> EINVAL ({st_name(st)})")
    st, _, _ = req(PIO_IN_CTRL, bytes([2]))
    check(st == 1, f"PIO_IN_CTRL invalid action -> EINVAL ({st_name(st)})")
    st, _, _ = req(PIO_OUT_CTRL, bytes([2]))
    check(st == 1, f"PIO_OUT_CTRL invalid action -> EINVAL ({st_name(st)})")

    # ---------------- 1. pin modes & validation ------------------------
    print("[pin modes / validation]")
    st, _, _ = req(SET_PIN, struct.pack("<IBBB", 0, 1, FUNC_GPIO, MODE_IN_HIZ))
    check(st == 1, f"SET_PIN mask=0 -> EINVAL ({st_name(st)})")
    st, _, _ = req(SET_PIN, struct.pack("<IBBB", 1 << 30, 1, FUNC_GPIO, MODE_IN_HIZ))
    check(st == 1, f"SET_PIN bit30 -> EINVAL ({st_name(st)})")
    st, _, _ = req(SET_PIN, struct.pack("<IBBB", 1 << 10, 2, FUNC_GPIO, MODE_IN_HIZ))
    check(st == 1, f"SET_PIN enable=2 -> EINVAL ({st_name(st)})")
    st, _, _ = req(SET_PIN, struct.pack("<IBBB", 1 << 10, 1, 8, MODE_IN_HIZ))
    check(st == 1, f"SET_PIN function=8 -> EINVAL ({st_name(st)})")
    st, _, _ = req(SET_PIN, struct.pack("<IBBB", 1 << 10, 1, FUNC_GPIO, 7))
    check(st == 1, f"SET_PIN mode=7 -> EINVAL ({st_name(st)})")
    st, _, _ = req(SET_PIN, struct.pack("<IBBB", 1 << 0, 1, FUNC_ADC, 0))
    check(st == 1, f"SET_PIN ADC on GP0 -> EINVAL ({st_name(st)})")
    st, _, _ = req(SET_PIN, struct.pack("<IBBB", 1 << 5, 1, FUNC_UART0_TX, 0))
    check(st == 1, f"SET_PIN UART0_TX on GP5 -> EINVAL ({st_name(st)})")
    st, _, _ = req(SET_PIN, struct.pack("<IBBB", 1 << 4, 1, FUNC_UART1_TX, 0))
    check(st == 0, f"SET_PIN UART1_TX on GP4 -> OK ({st_name(st)})")
    req(SET_PIN, struct.pack("<IBBB", 1 << 4, 0, 0, 0))
    st, _, _ = req(SET_PIN, struct.pack("<IBBB", 1 << 25, 0, 0, 0))
    check(st == 0, f"SET_PIN release unclaimed GP25 -> OK ({st_name(st)})")
    st, _, _ = req(OUT_ARM, bytes([2]))
    check(st == 1, f"OUT_ARM enable=2 -> EINVAL ({st_name(st)})")

    # Pull-up / pull-down inputs
    st1, _, _ = req(SET_PIN, struct.pack("<IBBB", 1 << 10, 1, FUNC_GPIO, MODE_IN_UP))
    st2, _, _ = req(SET_PIN, struct.pack("<IBBB", 1 << 11, 1, FUNC_GPIO, MODE_IN_DOWN))
    check(st1 == 0 and st2 == 0, "SET_PIN GP10 pull-up / GP11 pull-down")
    st, body, _ = req(GET_PIN_STATE)
    levels = struct.unpack("<II", body[:8])[0]
    check((levels & (1 << 10)) != 0 and (levels & (1 << 11)) == 0,
          f"pull-up reads high, pull-down reads low (levels={levels:#x})")

    # GPIO_WRITE on an input-mode claimed pin / invalid mask
    req(OUT_ARM, bytes([1]))
    st, _, _ = req(GPIO_WRITE, struct.pack("<II", 1 << 10, 0))
    check(st == 1, f"GPIO_WRITE on input-mode pin -> EINVAL ({st_name(st)})")
    st, _, _ = req(GPIO_WRITE, struct.pack("<II", 1 << 30, 0))
    check(st == 1, f"GPIO_WRITE mask bit30 -> EINVAL ({st_name(st)})")

    # weak push-pull GP14
    req(SET_PIN, struct.pack("<IBBB", 1 << 14, 1, FUNC_GPIO, MODE_OUT_WEAK))
    st, _, _ = req(GPIO_WRITE, struct.pack("<II", 1 << 14, 1 << 14))
    st2, body, _ = req(GET_PIN_STATE)
    lv1 = struct.unpack("<II", body[:8])[0]
    st3, _, _ = req(GPIO_WRITE, struct.pack("<II", 1 << 14, 0))
    st4, body, _ = req(GET_PIN_STATE)
    lv2 = struct.unpack("<II", body[:8])[0]
    check(st == 0 and (lv1 & (1 << 14)) != 0 and st3 == 0 and (lv2 & (1 << 14)) == 0,
          f"weak push-pull GP14 high/low (lv1={lv1:#x} lv2={lv2:#x})")

    # open-drain GP9: write 0 drives low
    req(SET_PIN, struct.pack("<IBBB", 1 << 9, 1, FUNC_GPIO, MODE_OUT_OD))
    st, _, _ = req(GPIO_WRITE, struct.pack("<II", 1 << 9, 0))
    st2, body, _ = req(GET_PIN_STATE)
    lv = struct.unpack("<II", body[:8])[0]
    check(st == 0 and (lv & (1 << 9)) == 0, f"open-drain GP9 write 0 drives low")
    st, _, _ = req(GPIO_WRITE, struct.pack("<II", 1 << 9, 1 << 9))
    check(st == 0, f"open-drain GP9 release write 1 ({st_name(st)})")

    req(OUT_ARM, bytes([0]))
    req(SET_PIN, struct.pack("<IBBB", 1 << 9, 0, 0, 0))
    req(SET_PIN, struct.pack("<IBBB", 1 << 10, 0, 0, 0))
    req(SET_PIN, struct.pack("<IBBB", 1 << 11, 0, 0, 0))
    req(SET_PIN, struct.pack("<IBBB", 1 << 14, 0, 0, 0))

    # ---------------- 2. UART validation -------------------------------
    print("[uart validation]")
    for label, port, bits, par, stop, baud in [
        ("port=2", 2, 8, 0, 1, 115200),
        ("data_bits=4", 0, 4, 0, 1, 115200),
        ("parity=3", 0, 8, 3, 1, 115200),
        ("stop_bits=3", 0, 8, 0,3, 115200),
        ("baud=0", 0, 8, 0, 1, 0),
        ("baud>3M", 0, 8, 0, 1, 3_000_001),
    ]:
        st, _, _ = req(UART_CFG, struct.pack("<BBBBI", port, bits, par, stop, baud))
        check(st == 1, f"UART_CFG {label} -> EINVAL ({st_name(st)})")

    for baud in (9600, 115200, 1_000_000, 3_000_000):
        st, body, _ = req(UART_CFG, struct.pack("<BBBBI", 0, 8, 0, 1, baud))
        actual = struct.unpack("<I", body[:4])[0] if len(body) >= 4 else 0
        ok = st == 0 and abs(actual - baud) <= max(baud * 0.01, 50)
        check(ok, f"UART_CFG baud={baud} actual={actual}")

    st, _, _ = req(UART_CTRL, bytes([2, 1]))
    check(st == 1, f"UART_CTRL port=2 -> EINVAL ({st_name(st)})")
    st, _, _ = req(UART_CTRL, bytes([0, 2]))
    check(st == 1, f"UART_CTRL enable=2 -> EINVAL ({st_name(st)})")

    # UART1 on GP4/GP5
    st1, _, _ = req(SET_PIN, struct.pack("<IBBB", 1 << 4, 1, FUNC_UART1_TX, 0))
    st2, _, _ = req(SET_PIN, struct.pack("<IBBB", 1 << 5, 1, FUNC_UART1_RX, 0))
    st3, body, _ = req(UART_CFG, struct.pack("<BBBBI", 1, 8, 0, 1, 115200))
    st4, _, _ = req(UART_CTRL, bytes([1, 1]))
    st5, _, _ = req(UART_CTRL, bytes([1, 0]))
    check(st1 == 0 and st2 == 0 and st3 == 0 and st4 == 0 and st5 == 0,
          f"UART1 GP4/GP5 cfg+enable+disable ({st_name(st1)}/{st_name(st4)}/{st_name(st5)})")
    req(SET_PIN, struct.pack("<IBBB", 1 << 4, 0, 0, 0))
    req(SET_PIN, struct.pack("<IBBB", 1 << 5, 0, 0, 0))

    # ---------------- 3. PIO_OUT validation + 63-record block ----------
    print("[pio_out ext]")
    gp6 = 1 << 6
    st, _, _ = req(PIO_OUT_CFG, struct.pack("<BB I", 1, 6, 1))
    check(st == 3, f"PIO_OUT_CFG unclaimed GP6 -> ENOTENABLED ({st_name(st)})")
    req(SET_PIN, struct.pack("<IBBB", gp6, 1, FUNC_PIO_OUT, MODE_OUT_STRONG))

    for label, payload in [
        ("n_pins=0", struct.pack("<B I", 0, 1)),
        ("n_pins=17", bytes([17]) + bytes(range(17)) + struct.pack("<I", 1)),
        ("descending pins", bytes([2, 8, 6]) + struct.pack("<I", 1)),
        ("n_records=0", struct.pack("<BB I", 1, 6, 0)),
        ("n_records=8193", struct.pack("<BB I", 1, 6, 8193)),
        ("truncated", bytes([1, 6, 0])),
    ]:
        st, _, _ = req(PIO_OUT_CFG, payload)
        check(st == 1, f"PIO_OUT_CFG {label} -> EINVAL ({st_name(st)})")

    # 63-record block, full 510-byte payload (multi-packet OUT transfer)
    nrec = 63
    st, _, _ = req(PIO_OUT_CFG, struct.pack("<BB I", 1, 6, nrec))
    check(st == 0, f"PIO_OUT_CFG 63 records ({st_name(st)})")
    recs = b"".join(struct.pack("<II", (i & 1), 100) for i in range(nrec))
    block = struct.pack("<IH", 0, nrec) + recs
    assert len(block) == 6 + 8 * 63
    st, _, _ = req(PIO_OUT_DATA, block, ep=EP_DATA_OUT)
    check(st == 0, f"PIO_OUT_DATA 63 records / 510 B frame ({st_name(st)})")
    st, _, _ = req(PIO_OUT_DATA, struct.pack("<IH", 0, 64) + (recs * 4)[:504], ep=EP_DATA_OUT)
    check(st == 1, f"PIO_OUT_DATA n=64 -> EINVAL ({st_name(st)})")
    st, _, _ = req(PIO_OUT_DATA, struct.pack("<IH", nrec, 1) + recs[:8], ep=EP_DATA_OUT)
    check(st == 1, f"PIO_OUT_DATA offset overflow -> EINVAL ({st_name(st)})")
    st, _, _ = req(PIO_OUT_DATA, struct.pack("<IH", 0, 1) + recs[:4], ep=EP_DATA_OUT)
    check(st == 1, f"PIO_OUT_DATA truncated -> EINVAL ({st_name(st)})")

    st, _, _ = req(PIO_OUT_CTRL, bytes([1]))
    check(st == 11, f"PIO_OUT_CTRL unarmed -> EPERM ({st_name(st)})")
    req(OUT_ARM, bytes([1]))
    dev.events.clear()
    st, _, _ = req(PIO_OUT_CTRL, bytes([1]))
    check(st == 0, f"PIO_OUT_CTRL 63-record start ({st_name(st)})")
    ev = wait_event(dev, EVT_PLAY_DONE, 1.0)
    check(ev is not None, "EVT_PLAY_DONE for 63-record playback")
    # manual stop must not emit EVT_PLAY_DONE
    req(OUT_ARM, bytes([0]))

    # multi-pin output window with a gap (GP6, GP8; gap GP7)
    gp8 = 1 << 8
    gp7 = 1 << 7
    req(SET_PIN, struct.pack("<IBBB", gp8, 1, FUNC_PIO_OUT, MODE_OUT_STRONG))
    req(SET_PIN, struct.pack("<IBBB", gp7, 1, FUNC_PIO_OUT, MODE_OUT_STRONG))
    st, _, _ = req(PIO_OUT_CFG, struct.pack("<BBB I", 2, 6, 8, 2))
    check(st == 1, f"PIO_OUT_CFG gap pin GP7 claimed PIO_OUT -> EINVAL ({st_name(st)})")
    req(SET_PIN, struct.pack("<IBBB", gp7, 0, 0, 0))
    st, _, _ = req(PIO_OUT_CFG, struct.pack("<BBB I", 2, 6, 8, 2))
    check(st == 0, f"PIO_OUT_CFG pins=[6,8] gap GP7 free ({st_name(st)})")
    # levels bitmap: bit0=GP6, bit1=GP7(gap, must 0), bit2=GP8
    st, _, _ = req(PIO_OUT_DATA, struct.pack("<IH", 0, 2) +
                   struct.pack("<II", 0b101, 15_000_000) +
                   struct.pack("<II", 0b000, 15_000_000), ep=EP_DATA_OUT)
    check(st == 0, f"PIO_OUT_DATA gap bitmap levels=0b101 ({st_name(st)})")

    # Timing verification via internal gap-pin capture:
    # GP7 is PIO_OUT; capture window [6,8] sees GP7 as bit1 without wiring.
    print("[pio_out timing via loopback capture]")
    req(SET_PIN, struct.pack("<IBBB", (1 << 6) | (1 << 8), 0, 0, 0))  # release PIO_OUT pins
    st1, _, _ = req(SET_PIN, struct.pack("<IBBB", 1 << 6, 1, FUNC_PIO_IN, MODE_IN_DOWN))
    st2, _, _ = req(SET_PIN, struct.pack("<IBBB", 1 << 8, 1, FUNC_PIO_IN, MODE_IN_DOWN))
    st3, _, _ = req(SET_PIN, struct.pack("<IBBB", gp7, 1, FUNC_PIO_OUT, MODE_OUT_STRONG))
    check(st1 == 0 and st2 == 0 and st3 == 0, "setup loopback capture GP6/GP8 + output GP7")
    cfg = bytes([2, 6, 8, 0, 0]) + struct.pack("<III", 0, 100_000, 100_000)
    st, body, _ = req(PIO_IN_CFG, cfg)
    actual = struct.unpack("<I", body[:4])[0]
    check(st == 0 and actual == 100_000, f"capture cfg 100kS/s 100ms actual={actual}")
    st, _, _ = req(PIO_OUT_CFG, struct.pack("<BB I", 1, 7, 5))
    recs = [
        (1, 1_500_000),   # high 10 ms
        (0, 3_000_000),   # low 20 ms
        (1, 4_500_000),   # high 30 ms
        (0, 1_500_000),   # low 10 ms
        (1, 750_000),     # high 5 ms
    ]
    payload = struct.pack("<IH", 0, len(recs)) + b"".join(struct.pack("<II", l, d) for l, d in recs)
    req(PIO_OUT_DATA, payload, ep=EP_DATA_OUT)
    req(OUT_ARM, bytes([1]))
    dev.events.clear()
    st, _, _ = req(PIO_IN_CTRL, bytes([1]))
    st2, _, _ = req(PIO_OUT_CTRL, bytes([1]))
    check(st == 0 and st2 == 0, f"start capture + playback ({st_name(st)}/{st_name(st2)})")
    samples, _, end, _ = collect_stream(dev, timeout=3.0)
    ev = wait_event(dev, EVT_PLAY_DONE, 1.0)
    check(end is not None and ev is not None, "STREAM_END and EVT_PLAY_DONE received")
    levels = [(b >> 1) & 1 for b in samples]
    edges = [i for i in range(1, len(levels)) if levels[i] != levels[i - 1]]
    diffs = [edges[i + 1] - edges[i] for i in range(len(edges) - 1)]
    expected = [1000, 2000, 3000, 1000]  # 10/20/30/10 ms at 100 kS/s
    ok = len(diffs) >= 4 and all(abs(diffs[i] - expected[i]) <= 3 for i in range(4))
    check(ok, f"record durations 10/20/30/10 ms at 100kS/s -> samples {diffs[:5]}")
    check(len(samples) == 10000 and end is not None, f"capture 100ms = {len(samples)} samples")

    # manual stop must not send EVT_PLAY_DONE (use long playback)
    req(PIO_OUT_CTRL, bytes([0]))
    req(OUT_ARM, bytes([0]))
    req(SET_PIN, struct.pack("<IBBB", 1 << 6, 0, 0, 0))
    req(SET_PIN, struct.pack("<IBBB", gp7, 0, 0, 0))
    req(SET_PIN, struct.pack("<IBBB", 1 << 8, 0, 0, 0))

    req(SET_PIN, struct.pack("<IBBB", 1 << 7, 1, FUNC_PIO_OUT, MODE_OUT_STRONG))
    req(PIO_OUT_CFG, struct.pack("<BB I", 1, 7, 2))
    req(PIO_OUT_DATA, struct.pack("<IH", 0, 2) +
        struct.pack("<II", 1, 15_000_000) + struct.pack("<II", 0, 15_000_000), ep=EP_DATA_OUT)
    req(OUT_ARM, bytes([1]))
    dev.events.clear()
    req(PIO_OUT_CTRL, bytes([1]))
    time.sleep(0.02)
    req(PIO_OUT_CTRL, bytes([0]))
    time.sleep(0.05)
    for f in dev.poll_ctrl(30):
        if f["flags"] & FLAG_EVENT:
            dev.events.append(f)
    check(all(f["type"] != EVT_PLAY_DONE for f in dev.events),
          "manual PIO_OUT_CTRL stop does not emit EVT_PLAY_DONE")
    req(OUT_ARM, bytes([0]))
    req(SET_PIN, struct.pack("<IBBB", gp7, 0, 0, 0))

    # ---------------- 4. trigger / pretrigger exactness ----------------
    print("[pio_in trigger]")
    gp7, gp8 = 1 << 7, 1 << 8
    req(SET_PIN, struct.pack("<IBBB", gp7, 1, FUNC_PIO_IN, MODE_IN_DOWN))
    req(SET_PIN, struct.pack("<IBBB", gp8, 1, FUNC_PIO_IN, MODE_IN_UP))

    # validation
    st, _, _ = req(PIO_IN_CFG, bytes([0]) + struct.pack("<BBIII", 0, 0, 0, 0, 1000))
    check(st == 1, f"PIO_IN_CFG n_pins=0 -> EINVAL ({st_name(st)})")
    st, _, _ = req(PIO_IN_CFG, bytes([2, 8, 7, 0, 0]) + struct.pack("<III", 0, 1000, 1000))
    check(st == 1, f"PIO_IN_CFG descending pins -> EINVAL ({st_name(st)})")
    st, _, _ = req(PIO_IN_CFG, bytes([2, 7, 8, 4, 7]) + struct.pack("<III", 0, 1000, 1000))
    check(st == 1, f"PIO_IN_CFG trigger_type=4 -> EINVAL ({st_name(st)})")
    st, _, _ = req(PIO_IN_CFG, bytes([2, 7, 8, 1, 9]) + struct.pack("<III", 0, 1000, 1000))
    check(st == 1, f"PIO_IN_CFG trigger_pin not in pins -> EINVAL ({st_name(st)})")
    st, _, _ = req(PIO_IN_CFG, bytes([1, 7, 3, 7]) + struct.pack("<III", 0, 1000, 10))
    check(st == 1, f"PIO_IN_CFG rate too low -> EINVAL ({st_name(st)})")
    st, _, _ = req(PIO_IN_CFG, bytes([1, 7, 0, 0]) + struct.pack("<III", 0, 1000, 80_000_000))
    check(st == 1, f"PIO_IN_CFG rate >75MS/s -> EINVAL ({st_name(st)})")

    # rising edge on GP7 with pretrigger 100 samples, post 100 samples
    cfg = bytes([2, 7, 8, 1, 7]) + struct.pack("<III", 1000, 1000, 100_000)
    st, body, _ = req(PIO_IN_CFG, cfg)
    actual = struct.unpack("<I", body[:4])[0]
    check(st == 0 and actual == 100_000, f"trigger CFG actual={actual}")
    st, _, _ = req(PIO_IN_CTRL, bytes([1]))
    check(st == 0, f"trigger wait start ({st_name(st)})")
    st, _, _ = req(PIO_IN_CFG, cfg)
    check(st == 2, f"PIO_IN_CFG while running -> EBUSY ({st_name(st)})")
    st, _, _ = req(PIO_IN_CTRL, bytes([1]))
    check(st == 2, f"PIO_IN_CTRL start while running -> EBUSY ({st_name(st)})")
    time.sleep(0.02)
    req(SET_PIN, struct.pack("<IBBB", gp7, 0, 0, 0))
    req(SET_PIN, struct.pack("<IBBB", gp7, 1, FUNC_PIO_IN, MODE_IN_UP))
    samples, _, end, stream_events = collect_stream(dev, timeout=2.0)
    ev = wait_event(dev, EVT_TRIGGER, 1.0)
    if ev is not None and end is not None and len(samples) == 200:
        pin, idx = struct.unpack("<BI", ev["payload"][:5])
        status, total, dropped = struct.unpack("<HII", end["payload"][:10])
        check(pin == 7 and idx == 100 and status == 0 and total == 200 and dropped == 0,
              f"rising trigger: pin={pin} index={idx} total={total} dropped={dropped}")
        check(samples[:100] == bytes([0x02]) * 100 and samples[100:] == bytes([0x03]) * 100,
              f"pretrigger/trigger sample boundary exact at index 100 ({samples[98:103].hex()})")
    else:
        check(False, f"rising trigger capture incomplete (ev={ev is not None}, end={end is not None}, n={len(samples)})")
    req(PIO_IN_CTRL, bytes([0]))

    # falling edge on GP8 (GP7 back to pull-down -> pre level 0x02)
    req(SET_PIN, struct.pack("<IBBB", gp7, 0, 0, 0))
    req(SET_PIN, struct.pack("<IBBB", gp7, 1, FUNC_PIO_IN, MODE_IN_DOWN))
    st, _, _ = req(PIO_IN_CFG, bytes([2, 7, 8, 2, 8]) + struct.pack("<III", 1000, 1000, 100_000))
    check(st == 0, f"falling trigger CFG ({st_name(st)})")
    req(PIO_IN_CTRL, bytes([1]))
    time.sleep(0.02)
    req(SET_PIN, struct.pack("<IBBB", gp8, 0, 0, 0))
    req(SET_PIN, struct.pack("<IBBB", gp8, 1, FUNC_PIO_IN, MODE_IN_DOWN))
    samples, _, end, _ = collect_stream(dev, timeout=2.0)
    ev = wait_event(dev, EVT_TRIGGER, 1.0)
    if ev is not None and end is not None and len(samples) == 200:
        pin, idx = struct.unpack("<BI", ev["payload"][:5])
        check(pin == 8 and idx == 100, f"falling trigger pin={pin} index={idx}")
        check(samples[:100] == bytes([0x02]) * 100 and samples[100:] == bytes([0x00]) * 100,
              "falling edge sample transition exact")
    else:
        check(False, f"falling trigger capture incomplete (ev={ev is not None}, end={end is not None}, n={len(samples)})")
    req(PIO_IN_CTRL, bytes([0]))

    # pretrigger=0 -> trigger_sample_index == 0 (GP7 is pull-down now)
    st, _, _ = req(PIO_IN_CFG, bytes([1, 7, 1, 7]) + struct.pack("<III", 0, 1000, 100_000))
    req(PIO_IN_CTRL, bytes([1]))
    time.sleep(0.01)
    req(SET_PIN, struct.pack("<IBBB", gp7, 0, 0, 0))
    req(SET_PIN, struct.pack("<IBBB", gp7, 1, FUNC_PIO_IN, MODE_IN_UP))
    samples, _, end, _ = collect_stream(dev, timeout=1.0)
    ev = wait_event(dev, EVT_TRIGGER, 1.0)
    if ev is not None and end is not None:
        pin, idx = struct.unpack("<BI", ev["payload"][:5])
        status, total, dropped = struct.unpack("<HII", end["payload"][:10])
        check(pin == 7 and idx == 0 and total == 100 and dropped == 0,
              f"pretrigger=0 -> index={idx} total={total}")
    else:
        check(False, "pretrigger=0 trigger failed")
    req(PIO_IN_CTRL, bytes([0]))

    req(SET_PIN, struct.pack("<IBBB", gp7, 0, 0, 0))
    req(SET_PIN, struct.pack("<IBBB", gp8, 0, 0, 0))

    # ---------------- 5. wide sample packing (width 11 -> 2 B) --------
    print("[pio_in wide window]")
    st1, _, _ = req(SET_PIN, struct.pack("<IBBB", 1 << 6, 1, FUNC_PIO_IN, MODE_IN_UP))
    st2, _, _ = req(SET_PIN, struct.pack("<IBBB", 1 << 16, 1, FUNC_PIO_IN, MODE_IN_UP))
    check(st1 == 0 and st2 == 0, "SET_PIN GP6 / GP16 pull-up PIO_IN")
    cfg = bytes([2, 6, 16, 0, 0]) + struct.pack("<III", 0, 10000, 100_000)
    st, body, _ = req(PIO_IN_CFG, cfg)
    actual = struct.unpack("<I", body[:4])[0]
    check(st == 0 and actual == 100_000, f"wide CFG width=11 bytes/sample=2 actual={actual}")
    req(PIO_IN_CTRL, bytes([1]))
    samples, frames, end, _ = collect_stream(dev, timeout=2.0)
    if end is not None:
        status, total, dropped = struct.unpack("<HII", end["payload"][:10])
        vals = [samples[i] | (samples[i + 1] << 8) for i in range(0, len(samples), 2)]
        ok = (len(samples) == 2000 and total == 1000 and dropped == 0 and
              all(len(f["payload"]) % 2 == 0 for f in frames) and
              all((v & 0x0401) == 0x0401 for v in vals))
        check(ok, f"wide samples 1000 x 2B, bits0/10 set ({len(samples)}B, total={total}, sample={vals[0]:#x})")
    else:
        check(False, "wide capture no STREAM_END")
    req(PIO_IN_CTRL, bytes([0]))
    req(SET_PIN, struct.pack("<IBBB", 1 << 6, 0, 0, 0))
    req(SET_PIN, struct.pack("<IBBB", 1 << 16, 0, 0, 0))

    # ---------------- 6. sustained 500 kS/s + 10 MS/s burst -----------
    print("[streaming throughput]")
    req(SET_PIN, struct.pack("<IBBB", 1 << 7, 1, FUNC_PIO_IN, MODE_IN_UP))

    cfg = bytes([1, 7, 0, 0]) + struct.pack("<III", 0, 300_000, 500_000)  # 300ms @ 500kS/s
    st, body, _ = req(PIO_IN_CFG, cfg)
    actual = struct.unpack("<I", body[:4])[0]
    check(st == 0 and actual == 500_000, f"500kS/s CFG actual={actual}")
    t0 = time.monotonic()
    req(PIO_IN_CTRL, bytes([1]))
    samples, frames, end, _ = collect_stream(dev, timeout=5.0)
    t1 = time.monotonic()
    if end is not None:
        status, total, dropped = struct.unpack("<HII", end["payload"][:10])
        check(total == 150_000 and dropped == 0 and len(samples) == 150_000 and all(b == 1 for b in samples),
              f"500kS/s 300ms: total={total} dropped={dropped} frames={len(frames)} in {t1 - t0:.2f}s")
    else:
        check(False, "500kS/s stream no STREAM_END")

    cfg = bytes([1, 7, 0, 0]) + struct.pack("<III", 0, 20_000, 10_000_000)  # 20ms @ 10MS/s
    st, body, _ = req(PIO_IN_CFG, cfg)
    actual = struct.unpack("<I", body[:4])[0]
    check(st == 0 and actual == 10_000_000, f"10MS/s CFG actual={actual}")
    t0 = time.monotonic()
    req(PIO_IN_CTRL, bytes([1]))
    samples, frames, end, _ = collect_stream(dev, timeout=5.0)
    t1 = time.monotonic()
    if end is not None:
        status, total, dropped = struct.unpack("<HII", end["payload"][:10])
        seqs = [f["seq"] for f in frames]
        check(total == 200_000 and dropped == 0 and len(samples) == 200_000,
              f"10MS/s 20ms burst: total={total} dropped={dropped} frames={len(frames)} in {t1 - t0:.2f}s")
        check(seqs == list(range(1, len(seqs) + 1)) and
              all(len(f["payload"]) == 512 for f in frames[:-1]),
              f"burst frames 512B (last {len(frames[-1]['payload'])}B), SEQ contiguous 1..{len(seqs)}")
    else:
        check(False, "10MS/s burst no STREAM_END")

    # ---------------- 7. overflow drop accounting ----------------------
    print("[overflow]")
    cfg = bytes([1, 7, 0, 0]) + struct.pack("<III", 0, 0, 5_000_000)  # unbounded 5MS/s
    req(PIO_IN_CFG, cfg)
    req(PIO_IN_CTRL, bytes([1]))
    time.sleep(0.25)  # do not read stream; > 256KB produced
    st, body, _ = req(GET_STATUS)
    flags = body[0]
    used = struct.unpack_from("<I", body, 5)[0] if len(body) >= 9 else 0
    check(flags & 0x02, f"GET_STATUS capture bit set during run (flags={flags:#x})")
    req(PIO_IN_CTRL, bytes([0]))
    samples, frames, end, stream_events = collect_stream(dev, timeout=6.0)
    ev = wait_event(dev, EVT_ERROR, 1.0)
    if end is not None:
        status, total, dropped = struct.unpack("<HII", end["payload"][:10])
        ev_ok = ev is not None and struct.unpack_from("<H", ev["payload"], 0)[0] == 5
        ev_detail = struct.unpack_from("<I", ev["payload"], 2)[0] if ev is not None else 0
        check(dropped > 0 and total - dropped == len(samples),
              f"overflow: total={total} dropped={dropped} received={len(samples)}")
        check(ev_ok and ev_detail > 0, f"EVT_ERROR EOVERFLOW detail={ev_detail}")
    else:
        check(False, "overflow stream no STREAM_END")
    st, body, _ = req(GET_COUNTERS)
    crc, resync, drop_cnt, ovf, last = struct.unpack("<IIIIH", body[:18])
    check(drop_cnt > 0 and ovf == 0,
          f"GET_COUNTERS samples_dropped={drop_cnt} usb_overflows={ovf}")
    req(SET_PIN, struct.pack("<IBBB", 1 << 7, 0, 0, 0))

    # ---------------- 8. CRC error / resync counters -------------------
    print("[crc / resync]")
    # start from clean counters? RESET would reboot; instead compare deltas
    st, body, _ = req(GET_COUNTERS)
    crc0, resync0 = struct.unpack("<II", body[:8])
    good = encode_frame(0x02, 0, 0x4321)
    dev.write(EP_CMD_OUT, good[:-1] + bytes([good[-1] ^ 0xFF]))
    time.sleep(0.05)
    st, body, _ = req(GET_COUNTERS)
    crc1, resync1, _, _, last1 = struct.unpack("<IIIIH", body[:18])
    check(crc1 == crc0 + 1 and resync1 > resync0 and last1 == 7,
          f"bad CRC: crc_errors {crc0}->{crc1}, resyncs {resync0}->{resync1}, last_error={last1}")

    frame = encode_frame(0x02, 0, 0x4322)
    dev.write(EP_CMD_OUT, b"\x11\x22\xA5\x00\x33" + frame)
    time.sleep(0.05)
    got = dev.poll_ctrl(100)
    resp = [f for f in got if f["type"] == 0x02 and f["seq"] == 0x4322]
    st, body, _ = req(GET_COUNTERS)
    crc2, resync2, _, _, _ = struct.unpack("<IIIIH", body[:18])
    check(len(resp) == 1 and resp[0]["flags"] == 1 and resync2 > resync1,
          f"garbage prefix resync: response ok, resyncs {resync1}->{resync2}")

    # ---------------- 9. RESET clears everything -----------------------
    print("[reset]")
    try:
        req(RESET, b"", timeout=0.5)
    except TimeoutError:
        pass
    dev.close()
    time.sleep(1.0)
    dev = None
    for _ in range(20):
        try:
            dev = Nerve()
            st, _, _ = dev.request(HELLO, bytes([0x11]))
            if st == 0:
                break
        except Exception:
            time.sleep(0.25)
    check(dev is not None, "device reconnected after RESET")
    if dev is not None:
        st, body, _ = dev.request(GET_COUNTERS)
        crc, resync, drop, ovf, last = struct.unpack("<IIIIH", body[:18])
        check(crc == 0 and resync == 0 and drop == 0 and ovf == 0 and last == 0,
              "counters zero after RESET")
        st, body, _ = dev.request(GET_STATUS)
        check(st == 0 and body[0] == 0, f"flags=0 after RESET ({body[0]:#x})")
        dev.close()

    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
