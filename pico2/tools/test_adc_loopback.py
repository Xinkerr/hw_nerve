# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Xinkerr

"""ADC loopback test using digital outputs as known voltage levels.

Wiring:
    GP15 -> GP26 (ADC0, ADC_READ ch=0)
    GP13 -> GP27 (ADC1, ADC_READ ch=1)
    GP11 -> GP28 (ADC2, ADC_READ ch=2)

Drives GP11/GP13/GP15 as 3.3 V push-pull GPIO outputs (0 V / 3.3 V) and
checks ADC_READ readings and channel mapping.

Usage: python tools/test_adc_loopback.py
"""
import struct
import sys
import time
import traceback

from hn_host import (
    Nerve, STATUS,
    HELLO, RESET,
    SET_PIN, GPIO_WRITE, OUT_ARM, ADC_READ,
    FUNC_ADC, FUNC_GPIO, MODE_OUT_STRONG,
)

PASS = 0
FAIL = 0

OUT_MASK = (1 << 15) | (1 << 13) | (1 << 11)
# ADC channel -> driving GPIO
DRIVE_PIN = {0: 15, 1: 13, 2: 11}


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
    req = dev.request
    st, _, _ = req(HELLO, bytes([0x11]))
    check(st == 0, "HELLO OK after reset")

    # Configure ADC pins (GP26/27/28) and digital drivers (GP15/13/11)
    st_adc = 0
    for pin in (26, 27, 28):
        s, _, _ = req(SET_PIN, struct.pack("<IBBB", 1 << pin, 1, FUNC_ADC, 0))
        st_adc |= s
    st_out, _, _ = req(SET_PIN, struct.pack("<IBBB", OUT_MASK, 1, FUNC_GPIO, MODE_OUT_STRONG))
    st_arm, _, _ = req(OUT_ARM, bytes([1]))
    check(st_adc == 0 and st_out == 0 and st_arm == 0,
          f"configure ADC GP26-28 + drivers GP11/13/15 + arm ({st_adc}/{st_out}/{st_arm})")

    def read_ch(ch, n=8, interval=50):
        st, body, _ = req(ADC_READ, struct.pack("<BBH", ch, n, interval))
        if st != 0:
            return st, None, None, None
        vref, nn = struct.unpack_from("<HB", body, 0)
        raw = struct.unpack_from(f"<{nn}H", body, 3)
        return st, vref, nn, raw

    def drive(value_bits):
        st, _, _ = req(GPIO_WRITE, struct.pack("<II", OUT_MASK, value_bits))
        return st

    LOW_MAX = 100
    HIGH_MIN = 4050

    # 1. All low / all high on every channel
    check(drive(0) == 0, "drive all outputs low")
    time.sleep(0.002)
    for ch in range(3):
        st, vref, nn, raw = read_ch(ch)
        avg = sum(raw) / len(raw) if raw else 0
        check(st == 0 and vref == 3300 and nn == 8 and max(raw) <= LOW_MAX,
              f"ADC{ch} all-low: vref={vref}mV avg={avg:.1f} max={max(raw)} (expect <= {LOW_MAX})")

    check(drive(OUT_MASK) == 0, "drive all outputs high")
    time.sleep(0.002)
    for ch in range(3):
        st, vref, nn, raw = read_ch(ch)
        avg = sum(raw) / len(raw) if raw else 0
        check(st == 0 and vref == 3300 and nn == 8 and min(raw) >= HIGH_MIN,
              f"ADC{ch} all-high: vref={vref}mV avg={avg:.1f} min={min(raw)} (expect >= {HIGH_MIN})")

    # 2. Per-channel mapping: only one driver high at a time
    for high_ch in range(3):
        val = 1 << DRIVE_PIN[high_ch]
        check(drive(val) == 0, f"drive only GP{DRIVE_PIN[high_ch]} high")
        time.sleep(0.002)
        for ch in range(3):
            st, vref, nn, raw = read_ch(ch, n=16, interval=20)
            avg = sum(raw) / len(raw) if raw else 0
            if ch == high_ch:
                ok = st == 0 and min(raw) >= HIGH_MIN
                check(ok, f"  GP{DRIVE_PIN[high_ch]}->ADC{high_ch} high: avg={avg:.1f} min={min(raw)}")
            else:
                ok = st == 0 and max(raw) <= LOW_MAX
                check(ok, f"  ADC{ch} stays low: avg={avg:.1f} max={max(raw)}")

    # 3. Alternating pattern: ch0 high, ch1 low, ch2 high
    val = (1 << DRIVE_PIN[0]) | (1 << DRIVE_PIN[2])
    check(drive(val) == 0, "drive alternating pattern (ch0/ch2 high, ch1 low)")
    time.sleep(0.002)
    expect_high = {0, 2}
    for ch in range(3):
        st, vref, nn, raw = read_ch(ch, n=32, interval=10)
        avg = sum(raw) / len(raw) if raw else 0
        if ch in expect_high:
            ok = st == 0 and min(raw) >= HIGH_MIN
        else:
            ok = st == 0 and max(raw) <= LOW_MAX
        check(ok, f"  ADC{ch} alternating: avg={avg:.1f} min={min(raw)} max={max(raw)}")

    # 4. Max sample count / interval parameter path (64 samples)
    check(drive(OUT_MASK) == 0, "drive all high for 64-sample burst")
    time.sleep(0.002)
    st, vref, nn, raw = read_ch(0, n=64, interval=10)
    check(st == 0 and nn == 64 and len(raw) == 64 and min(raw) >= HIGH_MIN,
          f"ADC0 64-sample burst: n={nn} avg={sum(raw)/len(raw):.1f} min={min(raw)}")

    # Cleanup
    req(OUT_ARM, bytes([0]))
    req(SET_PIN, struct.pack("<IBBB", OUT_MASK | (1 << 26) | (1 << 27) | (1 << 28), 0, 0, 0))
    dev.close()
    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
