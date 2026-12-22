# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Xinkerr

"""On-device protocol smoke test for HW Nerve (run after flashing firmware).

Usage: python tools/test_protocol.py
Requires the device to be enumerated with the WinUSB interface (PID 0x0002).
"""
import struct
import sys
import time
import traceback

from hn_host import (
    Nerve, STATUS, FLAG_EVENT, FLAG_RESPONSE,
    EP_CMD_OUT, EP_DATA_OUT,
    HELLO, GET_BOARD, GET_STATUS, RESET, GET_COUNTERS,
    SET_PIN, GET_PIN_STATE, GPIO_WRITE, OUT_ARM,
    PIO_IN_CFG, PIO_IN_CTRL, PIO_OUT_CFG, PIO_OUT_DATA, PIO_OUT_CTRL,
    UART_CFG, UART_CTRL, ADC_READ,
    STREAM_SAMPLE, STREAM_END, EVT_TRIGGER, EVT_ERROR, EVT_PLAY_DONE,
    FUNC_GPIO, FUNC_PIO_IN, FUNC_PIO_OUT, FUNC_ADC,
    FUNC_UART0_TX, FUNC_UART0_RX,
    MODE_IN_HIZ, MODE_IN_UP, MODE_IN_DOWN, MODE_OUT_STRONG, MODE_ANALOG,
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


def main():
    dev = Nerve()
    print("opened:", dev.path)

    # Start from a clean, freshly-rebooted device state (previous test scripts
    # may have left capture/output configuration behind).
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

    # ---------------- system -------------------------------------------
    print("[system]")
    st, body, _ = dev.request(HELLO, bytes([0x11]))
    check(st == 0 and len(body) == 5, f"HELLO OK ({st_name(st)})")
    proto_ver, max_payload = struct.unpack("<BI", body[:5])
    check(proto_ver == 0x11 and max_payload >= 512,
          f"HELLO proto_ver={proto_ver:#x} max_payload={max_payload}")

    st, _, _ = dev.request(HELLO, bytes([0x20]))
    check(st == 8, f"HELLO bad major -> EVER ({st_name(st)})")

    st, body, _ = dev.request(GET_BOARD)
    board_id, fw = struct.unpack("<HI", body[:6])
    check(st == 0 and board_id == 0x0001 and fw == 0x00010000,
          f"GET_BOARD board={board_id:#x} fw={fw:#x}")

    st, body, _ = dev.request(GET_STATUS)
    flags, free_sm, buf_used = struct.unpack("<BII", body[:9])
    check(st == 0 and free_sm == 12 and buf_used == 0,
          f"GET_STATUS flags={flags:#x} free_sm={free_sm} buf={buf_used}")

    st, body, _ = dev.request(GET_COUNTERS)
    check(st == 0 and len(body) == 18, f"GET_COUNTERS len={len(body) + 2}")

    st, _, _ = dev.request(0x7F)
    check(st == 4, f"unknown command -> EUNSUPPORTED ({st_name(st)})")

    # ---------------- GPIO / SET_PIN / OUT_ARM -------------------------
    print("[pin/gpio]")
    gp6 = 1 << 6
    st, _, _ = dev.request(SET_PIN, struct.pack("<IBBB", gp6, 1, FUNC_GPIO, MODE_OUT_STRONG))
    check(st == 0, f"SET_PIN GP6 GPIO strong ({st_name(st)})")

    st, _, _ = dev.request(SET_PIN, struct.pack("<IBBB", gp6, 1, FUNC_GPIO, MODE_OUT_STRONG))
    check(st == 2, f"SET_PIN conflict -> EBUSY ({st_name(st)})")

    st, _, _ = dev.request(GPIO_WRITE, struct.pack("<II", gp6, gp6))
    check(st == 11, f"GPIO_WRITE unarmed -> EPERM ({st_name(st)})")

    st, body, _ = dev.request(GET_PIN_STATE)
    levels, claimed = struct.unpack("<II", body[:8])
    check(st == 0 and (claimed & gp6), f"GET_PIN_STATE claimed={claimed:#x}")

    st, _, _ = dev.request(GPIO_WRITE, struct.pack("<II", 1 << 20, 0))
    check(st == 11, f"GPIO_WRITE unarmed -> EPERM before pin checks ({st_name(st)})")

    st, _, _ = dev.request(OUT_ARM, bytes([1]))
    check(st == 0, f"OUT_ARM(1) ({st_name(st)})")

    st, _, _ = dev.request(GPIO_WRITE, struct.pack("<II", 1 << 20, 0))
    check(st == 3, f"GPIO_WRITE unclaimed pin -> ENOTENABLED ({st_name(st)})")

    st, _, _ = dev.request(GPIO_WRITE, struct.pack("<II", gp6, gp6))
    check(st == 0, f"GPIO_WRITE GP6=1 ({st_name(st)})")
    st, body, _ = dev.request(GET_PIN_STATE)
    levels = struct.unpack("<II", body[:8])[0]
    check((levels & gp6) != 0, f"GP6 reads high (levels={levels:#x})")

    st, _, _ = dev.request(GPIO_WRITE, struct.pack("<II", gp6, 0))
    st, body, _ = dev.request(GET_PIN_STATE)
    levels = struct.unpack("<II", body[:8])[0]
    check(st == 0 and (levels & gp6) == 0, f"GPIO_WRITE GP6=0 reads low (levels={levels:#x})")

    st, body, _ = dev.request(GET_STATUS)
    flags = body[0]
    check(st == 0 and (flags & 0x01), f"GET_STATUS armed bit set (flags={flags:#x})")

    st, _, _ = dev.request(OUT_ARM, bytes([0]))
    st2, _, _ = dev.request(GPIO_WRITE, struct.pack("<II", gp6, gp6))
    check(st == 0 and st2 == 11, f"OUT_ARM(0) then GPIO_WRITE -> EPERM")

    st, _, _ = dev.request(SET_PIN, struct.pack("<IBBB", gp6, 0, 0, 0))
    check(st == 0, f"SET_PIN release GP6 ({st_name(st)})")

    # ---------------- ADC ---------------------------------------------
    print("[adc]")
    st, _, _ = dev.request(ADC_READ, struct.pack("<BBH", 0, 2, 10))
    check(st == 3, f"ADC_READ before SET_PIN -> ENOTENABLED ({st_name(st)})")

    st, _, _ = dev.request(SET_PIN, struct.pack("<IBBB", 1 << 26, 1, FUNC_ADC, 0))
    check(st == 0, f"SET_PIN GP26 ADC ({st_name(st)})")
    st, body, _ = dev.request(ADC_READ, struct.pack("<BBH", 0, 4, 10))
    ok = st == 0 and len(body) == 3 + 8
    if ok:
        vref, n = struct.unpack_from("<HB", body, 0)
        raw = struct.unpack_from("<4H", body, 3)
        check(vref == 3300 and n == 4 and all(v <= 4095 for v in raw),
              f"ADC_READ vref={vref} n={n} raw={raw}")
    else:
        check(False, f"ADC_READ failed st={st_name(st)} len={len(body)}")
    dev.request(SET_PIN, struct.pack("<IBBB", 1 << 26, 0, 0, 0))

    # ---------------- UART config -------------------------------------
    print("[uart]")
    st, body, _ = dev.request(UART_CFG, struct.pack("<BBBBI", 0, 8, 0, 1, 115200))
    actual = struct.unpack("<I", body[:4])[0] if len(body) >= 4 else 0
    check(st == 0 and 113000 <= actual <= 117000, f"UART_CFG actual_baud={actual}")

    st, _, _ = dev.request(UART_CTRL, bytes([0, 1]))
    check(st == 3, f"UART_CTRL enable without pins -> ENOTENABLED ({st_name(st)})")

    st, _, _ = dev.request(SET_PIN, struct.pack("<IBBB", (1 << 12) | (1 << 13), 1, FUNC_UART0_TX, 0))
    # note: both pins in one call must have the same function; do separately below
    dev.request(SET_PIN, struct.pack("<IBBB", (1 << 12) | (1 << 13), 0, 0, 0))
    st1, _, _ = dev.request(SET_PIN, struct.pack("<IBBB", 1 << 12, 1, FUNC_UART0_TX, 0))
    st2, _, _ = dev.request(SET_PIN, struct.pack("<IBBB", 1 << 13, 1, FUNC_UART0_RX, 0))
    check(st1 == 0 and st2 == 0, f"SET_PIN UART0 TX/RX ({st_name(st1)}/{st_name(st2)})")

    st, _, _ = dev.request(UART_CTRL, bytes([0, 1]))
    check(st == 0, f"UART_CTRL enable ({st_name(st)})")
    st, _, _ = dev.request(UART_CTRL, bytes([0, 0]))
    check(st == 0, f"UART_CTRL disable ({st_name(st)})")

    dev.request(SET_PIN, struct.pack("<IBBB", (1 << 12), 0, 0, 0))
    dev.request(SET_PIN, struct.pack("<IBBB", (1 << 13), 0, 0, 0))

    # ---------------- PIO output --------------------------------------
    print("[pio_out]")
    st, _, _ = dev.request(SET_PIN, struct.pack("<IBBB", gp6, 1, FUNC_PIO_OUT, MODE_OUT_STRONG))
    check(st == 0, f"SET_PIN GP6 PIO_OUT ({st_name(st)})")

    st, _, _ = dev.request(PIO_OUT_CTRL, bytes([1]))
    check(st == 1, f"PIO_OUT_CTRL before CFG -> EINVAL ({st_name(st)})")

    n_records = 3
    st, _, _ = dev.request(PIO_OUT_CFG, struct.pack("<BB I", 1, 6, n_records))
    check(st == 0, f"PIO_OUT_CFG pins=[6] records={n_records} ({st_name(st)})")

    # upload record 0 only -> start should EAGAIN
    rec0 = struct.pack("<II", 1, 15_000_000)  # high 100ms
    st, _, _ = dev.request(PIO_OUT_DATA, struct.pack("<IH", 0, 1) + rec0, ep=EP_DATA_OUT)
    check(st == 0, f"PIO_OUT_DATA offset=0 n=1 ({st_name(st)})")

    st, _, _ = dev.request(OUT_ARM, bytes([1]))
    st2, _, _ = dev.request(PIO_OUT_CTRL, bytes([1]))
    check(st == 0 and st2 == 9, f"PIO_OUT_CTRL incomplete upload -> EAGAIN ({st_name(st2)})")

    # bad levels outside selected mask -> EINVAL
    bad = struct.pack("<IH", 1, 1) + struct.pack("<II", 0x2, 100)
    st, _, _ = dev.request(PIO_OUT_DATA, bad, ep=EP_DATA_OUT)
    check(st == 1, f"PIO_OUT_DATA bad levels -> EINVAL ({st_name(st)})")

    rest = struct.pack("<II", 0, 15_000_000) + struct.pack("<II", 1, 7_500_000)
    st, _, _ = dev.request(PIO_OUT_DATA, struct.pack("<IH", 1, 2) + rest, ep=EP_DATA_OUT)
    check(st == 0, f"PIO_OUT_DATA offset=1 n=2 ({st_name(st)})")

    # data on command endpoint must be rejected
    st, _, _ = dev.request(PIO_OUT_DATA, struct.pack("<IH", 0, 1) + rec0, ep=EP_CMD_OUT)
    check(st == 1, f"PIO_OUT_DATA on EP 0x01 -> EINVAL ({st_name(st)})")

    st, _, _ = dev.request(PIO_OUT_CTRL, bytes([1]))
    check(st == 0, f"PIO_OUT_CTRL start ({st_name(st)})")

    st, body, _ = dev.request(GET_STATUS)
    check(st == 0 and (body[0] & 0x04), f"GET_STATUS playing bit set (flags={body[0]:#x})")

    time.sleep(0.02)
    st, body, _ = dev.request(GET_PIN_STATE)
    levels = struct.unpack("<II", body[:8])[0]
    check((levels & gp6) != 0, f"GP6 driven high during record 0 (levels={levels:#x})")

    done = None
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and done is None:
        for f in dev.poll_ctrl(30):
            if f["flags"] & FLAG_EVENT:
                dev.events.append(f)
        for f in dev.events:
            if f["type"] == EVT_PLAY_DONE:
                done = f
        if done:
            break
    check(done is not None and done["seq"] == 0,
          "EVT_PLAY_DONE received after 250ms playback")

    st, body, _ = dev.request(GET_STATUS)
    check(st == 0 and (body[0] & 0x04) == 0, f"playing bit cleared (flags={body[0]:#x})")

    dev.request(OUT_ARM, bytes([0]))
    dev.request(PIO_OUT_CTRL, bytes([0]))
    dev.request(SET_PIN, struct.pack("<IBBB", gp6, 0, 0, 0))

    # ---------------- PIO input (no trigger, static levels) -----------
    print("[pio_in]")
    gp7, gp8 = 1 << 7, 1 << 8
    st1, _, _ = dev.request(SET_PIN, struct.pack("<IBBB", gp7, 1, FUNC_PIO_IN, MODE_IN_UP))
    st2, _, _ = dev.request(SET_PIN, struct.pack("<IBBB", gp8, 1, FUNC_PIO_IN, MODE_IN_DOWN))
    check(st1 == 0 and st2 == 0, f"SET_PIN GP7 pull-up / GP8 pull-down PIO_IN")

    # 2 pins -> width=2 -> bps=1; 100 kS/s, 2 ms -> ~200 samples
    cfg = struct.pack("<BBBBBBIII", 2, 7, 8, 0, 0, 0, 0, 0, 0)
    # re-pack properly: n=2, pins=7,8, trig_type=0, trig_pin=0, pretrigger=0, max_dur=2000, rate=100000
    cfg = bytes([2, 7, 8, 0, 0]) + struct.pack("<III", 0, 2000, 100000)
    st, body, _ = dev.request(PIO_IN_CFG, cfg)
    actual = struct.unpack("<I", body[:4])[0] if len(body) >= 4 else 0
    check(st == 0 and actual == 100000, f"PIO_IN_CFG actual_rate={actual} ({st_name(st)})")

    st, _, _ = dev.request(PIO_IN_CTRL, bytes([1]))
    check(st == 0, f"PIO_IN_CTRL start ({st_name(st)})")

    samples = bytearray()
    seq_seen = []
    end_frame = None
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and end_frame is None:
        for f in dev.poll_stream(30):
            if f["type"] == STREAM_SAMPLE:
                samples.extend(f["payload"])
                seq_seen.append(f["seq"])
            elif f["type"] == STREAM_END:
                end_frame = f
            else:
                dev.events.append(f)
    if end_frame:
        status, total, dropped = struct.unpack("<HII", end_frame["payload"][:10])
        check(status == 0 and total == len(samples) and dropped == 0,
              f"STREAM_END status={st_name(status)} total={total} sent={len(samples)} dropped={dropped}")
    else:
        check(False, "STREAM_END not received")
    check(len(samples) == 200, f"captured {len(samples)} samples (expect 200)")
    check(all(b == 0x01 for b in samples),
          f"static levels sample=0x01 (first={samples[:4].hex()})")
    check(seq_seen == list(range(1, len(seq_seen) + 1)),
          f"stream SEQ contiguous 1..{len(seq_seen)}")
    check(len(seq_seen) == 1, f"200-byte burst coalesced into 1 frame (got {len(seq_seen)})")

    # slow rate path (1000 Hz -> 3-cycle program)
    cfg = bytes([1, 7, 0, 0]) + struct.pack("<III", 0, 5000, 1000)
    st, body, _ = dev.request(PIO_IN_CFG, cfg)
    actual = struct.unpack("<I", body[:4])[0] if len(body) >= 4 else 0
    check(st == 0 and actual == 1000, f"PIO_IN_CFG 1kS/s actual_rate={actual}")
    st, _, _ = dev.request(PIO_IN_CTRL, bytes([1]))
    samples_slow = bytearray()
    end_frame = None
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and end_frame is None:
        for f in dev.poll_stream(30):
            if f["type"] == STREAM_SAMPLE:
                samples_slow.extend(f["payload"])
            elif f["type"] == STREAM_END:
                end_frame = f
    check(st == 0 and end_frame is not None and len(samples_slow) == 5 and
          all(b == 0x01 for b in samples_slow),
          f"slow-rate capture samples={len(samples_slow)} {samples_slow.hex()}")

    # triggered capture, never triggered, then stop -> STREAM_END with 0 data
    cfg = bytes([1, 7, 1, 7]) + struct.pack("<III", 100, 0, 10000)
    st, body, _ = dev.request(PIO_IN_CFG, cfg)
    actual = struct.unpack("<I", body[:4])[0] if len(body) >= 4 else 0
    check(st == 0 and actual == 10000, f"PIO_IN_CFG trigger-armed ({st_name(st)})")
    st, _, _ = dev.request(PIO_IN_CTRL, bytes([1]))
    check(st == 0, f"PIO_IN_CTRL start waiting trigger ({st_name(st)})")
    time.sleep(0.05)
    st, _, _ = dev.request(PIO_IN_CTRL, bytes([0]))
    check(st == 0, f"PIO_IN_CTRL stop while waiting trigger ({st_name(st)})")
    end_frame = None
    data_while_wait = bytearray()
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline and end_frame is None:
        for f in dev.poll_stream(30):
            if f["type"] == STREAM_SAMPLE:
                data_while_wait.extend(f["payload"])
            elif f["type"] == STREAM_END:
                end_frame = f
    if end_frame:
        status, total, dropped = struct.unpack("<HII", end_frame["payload"][:10])
        check(status == 0 and total == 0 and len(data_while_wait) == 0,
              f"stop before trigger: total={total} dropped={dropped}")
    else:
        check(False, "stop before trigger: no STREAM_END")

    dev.request(SET_PIN, struct.pack("<IBBB", gp7, 0, 0, 0))
    dev.request(SET_PIN, struct.pack("<IBBB", gp8, 0, 0, 0))

    # ---------------- counters ----------------------------------------
    print("[counters]")
    st, body, _ = dev.request(GET_COUNTERS)
    crc_err, resyncs, dropped_total, usb_ovf, last_err = struct.unpack("<IIIIH", body[:18])
    check(st == 0 and crc_err == 0 and resyncs == 0,
          f"counters crc_errors={crc_err} resyncs={resyncs} dropped={dropped_total} usb_ovf={usb_ovf}")

    # ---------------- RESET (reboots device) --------------------------
    print("[reset]")
    try:
        dev.request(RESET, b"", timeout=0.5)
    except TimeoutError:
        pass  # device may reboot before the response is read
    dev.close()
    time.sleep(1.0)
    reconnected = False
    for _ in range(20):
        try:
            dev = Nerve()
            st, _, _ = dev.request(HELLO, bytes([0x11]))
            if st == 0:
                reconnected = True
                break
        except Exception:
            time.sleep(0.25)
    check(reconnected, "device rebooted and answers HELLO after RESET")
    if reconnected:
        st, body, _ = dev.request(GET_STATUS)
        check(st == 0 and body[0] == 0, f"state clean after RESET (flags={body[0]:#x})")
        st, body, _ = dev.request(GET_COUNTERS)
        crc_err, resyncs, dropped_total, usb_ovf, last_err = struct.unpack("<IIIIH", body[:18])
        check(crc_err == 0 and resyncs == 0 and dropped_total == 0 and usb_ovf == 0,
              "counters zero after RESET")
    dev.close()

    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
