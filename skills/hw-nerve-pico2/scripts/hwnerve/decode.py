# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Xinkerr

"""Host-side native protocol decoders for captured logic waveforms.

No external decoding libraries (ADR-8). All decoders take uniform-rate 0/1 bit
sequences and return JSON-serializable dicts.
"""
from __future__ import annotations

import re

from .protocol import (
    PARITY_VALUES, parse_level, parse_parity, parse_rate, pin_name,
)

MAX_VIOLATION_ITEMS = 100


def _bytes_text(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


def _hex(data: bytes) -> str:
    return data.hex()


def _timing_stats(values: list[float]) -> dict | None:
    if not values:
        return None
    ordered = sorted(values)
    return {"min": round(ordered[0], 3), "mean": round(sum(values) / len(values), 3),
            "max": round(ordered[-1], 3), "count": len(values)}


# ---------------------------------------------------------------- UART

def decode_uart(levels: list[int], sample_rate_hz: float, baud: float, *,
                data_bits: int = 8, parity: str = "none", stop_bits: int = 1,
                idle_level: int = 1) -> dict:
    """NRZ UART decoder (LSB first) with mid-bit sampling, timing and violations."""
    if baud <= 0:
        raise ValueError("baud must be positive")
    if not 5 <= data_bits <= 8:
        raise ValueError("data_bits must be 5..8")
    if stop_bits not in (1, 2):
        raise ValueError("stop_bits must be 1 or 2")
    parity = str(parity).lower()
    if parity not in PARITY_VALUES:
        raise ValueError("parity must be none/even/odd")
    if idle_level not in (0, 1):
        raise ValueError("idle_level must be 0 or 1")

    spb = float(sample_rate_hz) / float(baud)
    us_per_sample = 1_000_000.0 / sample_rate_hz if sample_rate_hz else 0.0
    n = len(levels)
    parity_bits = 0 if parity == "none" else 1
    frame_bits = 1 + data_bits + parity_bits + stop_bits
    out = bytearray()
    start_samples: list[int] = []
    start_times_us: list[float] = []
    framing_errors = 0
    parity_errors = 0
    violations: list[dict] = []

    def violation(kind: str, start: int, **extra):
        item = {"type": kind, "sample": int(start),
                "time_us": round(start * us_per_sample, 3)}
        item.update(extra)
        violations.append(item)

    def sample_at(start: int, bit_pos: float):
        idx = int(round(start + bit_pos * spb))
        if idx < 0 or idx >= n:
            return None
        return levels[idx]

    pos = 0
    while pos < n:
        # Find next start edge: idle_level -> start level (not idle)
        i = pos
        while i + 1 < n and not (levels[i] == idle_level and levels[i + 1] == 1 - idle_level):
            i += 1
        if i + 1 >= n:
            break
        start = i + 1
        if sample_at(start, 0.5) != 1 - idle_level:
            pos = start + 1
            continue
        value = 0
        ok = True
        for k in range(data_bits):
            v = sample_at(start, 1.5 + k)
            if v is None:
                violation("truncated_frame", start, stage="data")
                ok = False
                break
            value |= (v << k)
        if not ok:
            break
        p_bit = None
        if parity != "none":
            p_bit = sample_at(start, 1.5 + data_bits)
            if p_bit is None:
                violation("truncated_frame", start, stage="parity")
                break
        stop_ok = True
        stop_truncated = False
        for s in range(stop_bits):
            stop = sample_at(start, 1.5 + data_bits + parity_bits + s)
            if stop is None:
                stop_truncated = True
                break
            if stop != idle_level:
                stop_ok = False
                break
        if stop_truncated:
            violation("truncated_frame", start, stage="stop")
            break
        if not stop_ok:
            framing_errors += 1
            violation("framing_error", start)
            pos = start + max(1, int(spb * 0.5))
            continue
        if parity != "none":
            want = (bin(value).count("1") & 1)
            expect_p = want if parity == "even" else want ^ 1
            if p_bit != expect_p:
                parity_errors += 1
                violation("parity_error", start, byte=value & 0xFF, parity_bit=p_bit)
                pos = start + max(1, int(spb * 0.5))
                continue
        out.append(value & 0xFF)
        start_samples.append(start)
        start_times_us.append(round(start * us_per_sample, 3))
        # Continue from the middle of the last stop bit (idle level), so the next
        # falling edge found is the next frame's start bit, not a data edge.
        pos = int(round(start + (frame_bits - 0.5) * spb))
        if pos <= start:
            pos = start + 1

    data = bytes(out)
    start_gaps_us = [round((b - a) * us_per_sample, 3)
                     for a, b in zip(start_samples, start_samples[1:])]
    result = {
        "protocol": "uart",
        "baud": baud,
        "data_bits": data_bits,
        "parity": parity,
        "stop_bits": stop_bits,
        "sample_rate_hz": sample_rate_hz,
        "samples_per_bit": round(spb, 4),
        "bytes": list(data),
        "length": len(data),
        "hex": _hex(data),
        "text": _bytes_text(data),
        "start_samples": start_samples,
        "start_times_us": start_times_us,
        "framing_errors": framing_errors,
        "parity_errors": parity_errors,
        "violations": violations,
        "bus": {
            "initial_level": int(levels[0]) if n else None,
            "final_level": int(levels[-1]) if n else None,
            "idle_at_start": bool(n and levels[0] == idle_level),
            "idle_at_end": bool(n and levels[-1] == idle_level),
        },
        "timing": {
            "baud": baud,
            "bit_us": round(1_000_000.0 / baud, 3),
            "samples_per_bit": round(spb, 4),
            "frame_bits": frame_bits,
            "start_count": len(start_samples),
            "start_gap_us": _timing_stats(start_gaps_us),
        },
    }
    if start_times_us:
        result["first_start_us"] = start_times_us[0]
        result["last_start_us"] = start_times_us[-1]
    if spb < 4:
        result["warning"] = "oversampling below 4 samples/bit; decode may be unreliable"
    return result


# ---------------------------------------------------------------- SPI

def decode_spi(sclk: list[int], mosi: list[int] | None, miso: list[int] | None,
               cs: list[int] | None = None, *, sample_rate_hz: float,
               cpol: int = 0, cpha: int = 0, bit_order: str = "msb",
               word_size: int = 8, cs_active: int = 0) -> dict:
    """SPI decoder with SCLK timing/frequency, CS setup/hold and violations."""
    if mosi is None and miso is None:
        raise ValueError("SPI decode needs at least one of mosi/miso")
    n = len(sclk)
    for name, arr in (("mosi", mosi), ("miso", miso), ("cs", cs)):
        if arr is not None and len(arr) != n:
            raise ValueError(f"{name} length {len(arr)} != sclk length {n}")
    if cpol not in (0, 1) or cpha not in (0, 1):
        raise ValueError("cpol/cpha must be 0 or 1")
    bit_order = str(bit_order).lower()
    if bit_order not in ("msb", "lsb"):
        raise ValueError("bit_order must be msb or lsb")
    if not 1 <= word_size <= 32:
        raise ValueError("word_size must be 1..32")
    cs_active = 1 if cs_active else 0
    period_us = 1_000_000.0 / sample_rate_hz if sample_rate_hz else 0.0

    leading_level = 1 - cpol
    sample_level = leading_level if cpha == 0 else cpol

    txns: list[dict] = []
    violations: list[dict] = []
    timing_acc = {"period_us": [], "freq_hz": [], "high_us": [], "low_us": [],
                  "cs_setup_us": [], "cs_hold_us": []}
    cur = None
    bit_count = 0
    wm = 0
    wmi = 0
    prev_sclk_edge: int | None = None
    txn_sample_edges: list[int] = []

    def t_us(sample: int) -> float:
        return round(sample * period_us, 3)

    def open_txn(start: int):
        nonlocal cur, bit_count, wm, wmi, prev_sclk_edge, txn_sample_edges
        cur = {"index": len(txns), "start_sample": start, "end_sample": None,
               "start_us": t_us(start), "end_us": None, "duration_us": None,
               "mosi_bytes": [], "miso_bytes": [], "bits": 0,
               "partial_mosi": None, "partial_miso": None,
               "_first_edge": None, "_last_edge": None,
               "_cs_assert": start if cs is not None else None}
        bit_count = 0
        wm = 0
        wmi = 0
        prev_sclk_edge = None
        txn_sample_edges = []

    def close_txn(end: int):
        nonlocal cur
        if cur is None:
            return
        txn_index = cur["index"]
        cur["end_sample"] = end
        cur["end_us"] = t_us(end)
        cur["duration_us"] = round((end - cur["start_sample"]) * period_us, 3)
        cur["partial_mosi"] = wm if bit_count else None
        cur["partial_miso"] = wmi if bit_count else None
        if bit_count:
            violations.append({"type": "partial_word", "transaction": txn_index,
                               "bits": bit_count, "word_size": word_size,
                               "sample": end, "time_us": t_us(end)})
        for a, b in zip(txn_sample_edges, txn_sample_edges[1:]):
            period = (b - a) * period_us
            if period > 0:
                timing_acc["period_us"].append(period)
                timing_acc["freq_hz"].append(1_000_000.0 / period)
        if cs is not None:
            if cur["_first_edge"] is not None:
                timing_acc["cs_setup_us"].append(
                    (cur["_first_edge"] - cur["_cs_assert"]) * period_us)
                timing_acc["cs_hold_us"].append(
                    (end - cur["_last_edge"]) * period_us)
            elif cur["bits"] == 0:
                violations.append({"type": "transaction_without_clock",
                                   "transaction": txn_index,
                                   "sample": cur["_cs_assert"],
                                   "time_us": t_us(cur["_cs_assert"])})
        cur.pop("_first_edge", None)
        cur.pop("_last_edge", None)
        cur.pop("_cs_assert", None)
        cur["mosi"] = list(cur.pop("mosi_bytes"))
        cur["miso"] = list(cur.pop("miso_bytes"))
        cur["mosi_hex"] = _hex(bytes(cur["mosi"]))
        cur["miso_hex"] = _hex(bytes(cur["miso"]))
        txns.append(cur)
        cur = None

    for i in range(n):
        active = True if cs is None else (cs[i] == cs_active)
        if cs is not None:
            if active and cur is None:
                open_txn(i)
            elif not active and cur is not None:
                close_txn(i)
        elif cur is None:
            open_txn(0)
        if not active or cur is None:
            continue
        # SCLK high/low widths from consecutive transitions within the transaction
        if i > 0 and sclk[i] != sclk[i - 1]:
            if prev_sclk_edge is not None:
                width = (i - prev_sclk_edge) * period_us
                if sclk[i - 1] == 1:
                    timing_acc["high_us"].append(width)
                else:
                    timing_acc["low_us"].append(width)
            prev_sclk_edge = i
        # Detect sample edge: transition into sample_level
        if i > 0 and sclk[i - 1] != sample_level and sclk[i] == sample_level:
            if cur["_first_edge"] is None:
                cur["_first_edge"] = i
            cur["_last_edge"] = i
            txn_sample_edges.append(i)
            mb = (mosi[i] if mosi is not None else 0) & 1
            mib = (miso[i] if miso is not None else 0) & 1
            if bit_order == "msb":
                wm = ((wm << 1) | mb) & ((1 << word_size) - 1)
                wmi = ((wmi << 1) | mib) & ((1 << word_size) - 1)
            else:
                wm |= mb << bit_count
                wmi |= mib << bit_count
            bit_count += 1
            cur["bits"] += 1
            if bit_count == word_size:
                cur["mosi_bytes"].append(wm)
                cur["miso_bytes"].append(wmi)
                wm = 0
                wmi = 0
                bit_count = 0
    if cur is not None:
        close_txn(n)

    result = {
        "protocol": "spi",
        "cpol": cpol,
        "cpha": cpha,
        "bit_order": bit_order,
        "word_size": word_size,
        "transactions": txns,
        "timing": {
            "sclk_period_us": _timing_stats(timing_acc["period_us"]),
            "sclk_frequency_hz": _timing_stats(timing_acc["freq_hz"]),
            "sclk_high_us": _timing_stats(timing_acc["high_us"]),
            "sclk_low_us": _timing_stats(timing_acc["low_us"]),
            "cs_setup_us": _timing_stats(timing_acc["cs_setup_us"]),
            "cs_hold_us": _timing_stats(timing_acc["cs_hold_us"]),
        },
        "violations": violations,
    }
    if len(txns) == 1:
        result["mosi"] = txns[0]["mosi"]
        result["miso"] = txns[0]["miso"]
        result["mosi_hex"] = txns[0]["mosi_hex"]
        result["miso_hex"] = txns[0]["miso_hex"]
        result["length"] = len(txns[0]["mosi"])
    return result


# ---------------------------------------------------------------- I2C



def decode_i2c(scl: list[int], sda: list[int], *, sample_rate_hz: float,
               sda_inactive_level: int = 1) -> dict:
    """I2C decoder with timing measurements and protocol anomaly reporting.

    Open-drain bus is expected to read 1 when released. Reports decoded bytes,
    SCL high/low/frequency statistics, SDA setup/hold on data transitions, bus
    idle levels, and violations (NACK, address NACK, incomplete byte, missing
    STOP, etc.) with sample/time locations.
    """
    n = len(scl)
    if len(sda) != n:
        raise ValueError("scl and sda lengths differ")
    inactive = 1 if sda_inactive_level else 0
    active = 1 - inactive
    period_us = 1_000_000.0 / sample_rate_hz if sample_rate_hz else 0.0

    txns: list[dict] = []
    cur = None
    bit_buf: list[int] = []
    next_repeated = False
    violations: list[dict] = []
    timing_acc: dict[str, list[float]] = {"high": [], "low": [], "setup": [],
                                          "hold": [], "freq": []}

    def t_us(sample: int) -> float:
        return round(sample * period_us, 3)

    def new_txn(start: int) -> dict:
        return {"start_sample": start, "end_sample": None, "stop_sample": None,
                "bytes": [], "repeated_start": False, "_edges": [],
                "_setup": [], "_hold": [], "_last_fall": None,
                "_last_sda_change": None, "_byte_start": None}

    def finalize(end_sample: int, *, stop: bool, eof: bool = False):
        nonlocal cur, bit_buf
        if cur is None:
            return
        txn_index = len(txns)
        if stop:
            cur["stop_sample"] = end_sample
        cur["end_sample"] = end_sample
        if bit_buf:
            # A normal STOP / repeated START raises SCL once more while SDA is
            # low/high (setup edge) without forming a data bit; ignore that
            # single trailing clock, but report real partial bytes.
            if len(bit_buf) <= 1 and not eof:
                bit_buf = []
            else:
                cur["incomplete_bits"] = list(bit_buf)
                violations.append({"type": "incomplete_byte", "transaction": txn_index,
                                   "bits": len(bit_buf), "sample": end_sample,
                                   "time_us": t_us(end_sample)})
        high: list[float] = []
        low: list[float] = []
        cycles: list[float] = []
        last_rise = last_fall = prev_rise = None
        for idx, kind in cur.pop("_edges"):
            if kind == "r":
                if last_fall is not None:
                    low.append((idx - last_fall) * period_us)
                if prev_rise is not None:
                    cycles.append((idx - prev_rise) * period_us)
                prev_rise = idx
                last_rise = idx
            else:
                if last_rise is not None:
                    high.append((idx - last_rise) * period_us)
                last_fall = idx
        setup = cur.pop("_setup")
        hold = cur.pop("_hold")
        cur.pop("_last_fall", None)
        cur.pop("_last_sda_change", None)
        cur.pop("_byte_start", None)
        timing_acc["high"].extend(high)
        timing_acc["low"].extend(low)
        timing_acc["setup"].extend(setup)
        timing_acc["hold"].extend(hold)
        timing_acc["freq"].extend(1_000_000.0 / c for c in cycles if c > 0)

        cur["closed"] = bool(stop)
        cur["start_us"] = t_us(cur["start_sample"])
        cur["end_us"] = t_us(end_sample)
        cur["duration_us"] = round((end_sample - cur["start_sample"]) * period_us, 3)
        cur["scl_high_us"] = _timing_stats(high)
        cur["scl_low_us"] = _timing_stats(low)
        cur["scl_cycles"] = len(cycles)

        bytes_ = cur["bytes"]
        if bytes_:
            addr_byte = bytes_[0]["value"]
            cur["address"] = addr_byte >> 1
            cur["rw"] = "read" if (addr_byte & 1) else "write"
            cur["address_hex"] = f"0x{addr_byte >> 1:02x}"
            cur["data"] = [b["value"] for b in bytes_[1:]]
            cur["data_hex"] = bytes(b["value"] for b in bytes_[1:]).hex()
            cur["acks"] = [b["ack"] for b in bytes_]
            for bi, b in enumerate(bytes_):
                if not b["ack"]:
                    violations.append({
                        "type": "address_nack" if bi == 0 else "nack",
                        "transaction": txn_index, "byte_index": bi,
                        "value": b["value"], "hex": b["hex"],
                        "sample": b.get("ack_sample"), "time_us": b.get("ack_time_us"),
                    })
        else:
            cur["address"] = None
            cur["rw"] = None
            cur["data"] = []
        cur["index"] = txn_index
        txns.append(cur)
        cur = None
        bit_buf = []

    for i in range(1, n):
        ps, s = scl[i - 1], scl[i]
        pd, d = sda[i - 1], sda[i]
        if ps == 1 and s == 1:
            if pd == inactive and d == active:  # START / repeated START
                if cur is not None:
                    finalize(i, stop=False)
                    next_repeated = True
                cur = new_txn(i)
                cur["repeated_start"] = next_repeated
                next_repeated = False
                bit_buf = []
            elif pd == active and d == inactive:  # STOP
                finalize(i, stop=True)
        elif ps == 0 and s == 1:  # SCL rising edge -> sample SDA
            if cur is not None:
                cur["_edges"].append((i, "r"))
                last_change = cur["_last_sda_change"]
                if last_change is not None:
                    cur["_setup"].append((i - last_change) * period_us)
                    cur["_last_sda_change"] = None
                if not bit_buf:
                    cur["_byte_start"] = i
                bit_buf.append(1 if d else 0)
                if len(bit_buf) == 9:
                    data_bits = bit_buf[:8]
                    val = 0
                    for b in data_bits:
                        val = (val << 1) | b
                    ack = (bit_buf[8] == 0)
                    start_sample = cur["_byte_start"] if cur["_byte_start"] is not None else i
                    entry = {"value": val, "hex": f"{val:02x}", "ack": ack,
                             "bits": data_bits, "ack_bit": bit_buf[8],
                             "sample": start_sample, "time_us": t_us(start_sample),
                             "ack_sample": i, "ack_time_us": t_us(i)}
                    cur["bytes"].append(entry)
                    bit_buf = []
        elif ps == 1 and s == 0:  # SCL falling edge
            if cur is not None:
                cur["_edges"].append((i, "f"))
                cur["_last_fall"] = i
        elif ps == 0 and s == 0:  # both low: data transitions (setup/hold)
            if cur is not None and pd != d:
                cur["_last_sda_change"] = i
                if cur["_last_fall"] is not None:
                    cur["_hold"].append((i - cur["_last_fall"]) * period_us)
    if cur is not None:
        finalize(n, stop=False, eof=True)
        violations.append({"type": "no_stop_in_capture",
                           "transaction": len(txns) - 1, "sample": n - 1 if n else 0,
                           "time_us": t_us(n - 1 if n else 0)})

    events = []
    for t in txns:
        kind = "repeated_start" if t.get("repeated_start") else "start"
        events.append({"type": kind, "sample": t["start_sample"],
                       "time_us": t["start_us"]})
        if t["address"] is not None:
            events.append({"type": t["rw"] or "write", "address": t["address"],
                           "bytes": t["data"], "hex": t["data_hex"],
                           "ack": t["acks"][0] if t["acks"] else None,
                           "time_us": t["start_us"]})
        if t.get("stop_sample") is not None:
            events.append({"type": "stop", "sample": t["stop_sample"],
                           "time_us": t_us(t["stop_sample"])})

    initial_idle = bool(n and scl[0] == 1 and sda[0] == inactive)
    final_idle = bool(n and scl[-1] == 1 and sda[-1] == inactive)
    result = {
        "protocol": "i2c",
        "sample_rate_hz": sample_rate_hz,
        "transactions": txns,
        "events": events,
        "bus": {
            "initial_levels": {"scl": int(scl[0]) if n else None,
                               "sda": int(sda[0]) if n else None},
            "final_levels": {"scl": int(scl[-1]) if n else None,
                             "sda": int(sda[-1]) if n else None},
            "idle_at_start": initial_idle,
            "idle_at_end": final_idle,
            "start_count": sum(1 for t in txns if not t.get("repeated_start")),
            "repeated_start_count": sum(1 for t in txns if t.get("repeated_start")),
            "stop_count": sum(1 for t in txns if t.get("stop_sample") is not None),
        },
        "timing": {
            "scl_high_us": _timing_stats(timing_acc["high"]),
            "scl_low_us": _timing_stats(timing_acc["low"]),
            "scl_frequency_hz": _timing_stats(timing_acc["freq"]),
            "sda_setup_us": _timing_stats(timing_acc["setup"]),
            "sda_hold_us": _timing_stats(timing_acc["hold"]),
        },
        "violations": violations,
    }
    # Convenience flat view for a single transaction
    if len(txns) == 1 and txns[0].get("address") is not None:
        t0 = txns[0]
        result["address"] = t0["address"]
        result["address_hex"] = t0["address_hex"]
        result["rw"] = t0["rw"]
        result["data"] = t0["data"]
        result["data_hex"] = t0["data_hex"]
    return result


# ---------------------------------------------------------------- 1-Wire

def decode_onewire(levels: list[int], *, sample_rate_hz: float) -> dict:
    """1-Wire timing decoder with pulse-width statistics and violations.

    Reset: low pulse >= 400 us. Presence: low pulse 20..300 us right after reset.
    Data slots: low pulse < 30 us = 1, 30..400 us = 0. Read/write direction is
    not distinguishable from the wire alone; bits are reported in LSB-first bytes.
    """
    n = len(levels)
    period_us = 1_000_000.0 / sample_rate_hz if sample_rate_hz else 0.0

    def t_us(sample: int) -> float:
        return round(sample * period_us, 3)

    low_pulses = []
    i = 0
    while i < n:
        if levels[i] == 0:
            j = i
            while j + 1 < n and levels[j + 1] == 0:
                j += 1
            low_pulses.append((i, j + 1))  # [start, end) sample indices
            i = j + 1
        else:
            i += 1

    slots: list[dict] = []
    bytes_out: list[dict] = []
    violations: list[dict] = []
    cur_bits: list[int] = []
    cur_bits_start: int | None = None
    expect_presence_after: int | None = None
    reset_us: list[float] = []
    presence_us: list[float] = []
    low_slot_us: list[float] = []
    bit1_low: list[float] = []
    bit0_low: list[float] = []

    def flush_bits():
        nonlocal cur_bits, cur_bits_start
        if cur_bits:
            full = len(cur_bits) // 8
            for k in range(full):
                chunk = cur_bits[k * 8:(k + 1) * 8]
                val = sum(b << idx for idx, b in enumerate(chunk))
                bytes_out.append({"value": val, "hex": f"{val:02x}", "bits": chunk,
                                  "incomplete": False})
            rem = cur_bits[full * 8:]
            if rem:
                val = sum(b << idx for idx, b in enumerate(rem))
                bytes_out.append({"value": val, "hex": f"{val:02x}", "bits": list(rem),
                                  "incomplete": True})
                start_sample = cur_bits_start if cur_bits_start is not None else 0
                violations.append({"type": "incomplete_byte", "bits": list(rem),
                                   "sample": start_sample, "time_us": t_us(start_sample)})
        cur_bits = []
        cur_bits_start = None

    def mark_no_presence():
        if slots and slots[-1]["type"] == "reset":
            slots[-1]["presence"] = False
            rs = slots[-1]["start_sample"]
            violations.append({"type": "no_presence", "reset_sample": rs,
                               "sample": rs, "time_us": t_us(rs)})

    for (start, end) in low_pulses:
        dur_us = (end - start) * period_us
        if dur_us >= 400.0:
            flush_bits()
            if expect_presence_after is not None:
                mark_no_presence()
                expect_presence_after = None
            slots.append({"type": "reset", "start_sample": start,
                          "duration_us": round(dur_us, 2), "presence": None,
                          "time_us": t_us(start)})
            reset_us.append(dur_us)
            expect_presence_after = end
            continue
        if expect_presence_after is not None:
            gap_us = (start - expect_presence_after) * period_us
            if gap_us <= 200.0 and dur_us >= 20.0:
                slots[-1]["presence"] = True
                slots[-1]["presence_us"] = round(dur_us, 2)
                presence_us.append(dur_us)
                expect_presence_after = None
                continue
            mark_no_presence()
            expect_presence_after = None
        bit = 0 if dur_us >= 30.0 else 1
        low_slot_us.append(dur_us)
        (bit1_low if bit else bit0_low).append(dur_us)
        if not cur_bits:
            cur_bits_start = start
        cur_bits.append(bit)
        slots.append({"type": "bit", "bit": bit, "start_sample": start,
                      "duration_us": round(dur_us, 2), "time_us": t_us(start)})
    flush_bits()
    if expect_presence_after is not None:
        mark_no_presence()

    resets = sum(1 for s in slots if s["type"] == "reset")
    return {
        "protocol": "onewire",
        "sample_rate_hz": sample_rate_hz,
        "resets": resets,
        "presence": any(s.get("presence") for s in slots if s["type"] == "reset"),
        "bits": [s["bit"] for s in slots if s["type"] == "bit"],
        "bytes": bytes_out,
        "slots": slots,
        "violations": violations,
        "bus": {
            "initial_level": int(levels[0]) if n else None,
            "final_level": int(levels[-1]) if n else None,
            "idle_at_start": bool(n and levels[0] == 1),
            "idle_at_end": bool(n and levels[-1] == 1),
        },
        "timing": {
            "reset_us": _timing_stats(reset_us),
            "presence_us": _timing_stats(presence_us),
            "low_pulse_us": _timing_stats(low_slot_us),
            "bit1_low_us": _timing_stats(bit1_low),
            "bit0_low_us": _timing_stats(bit0_low),
        },
    }


# ---------------------------------------------------------------- spec schema + registry

def _validate_uart(spec: dict) -> None:
    if not 5 <= spec["data_bits"] <= 8:
        raise ValueError("uart data_bits must be 5..8")
    if spec["stop_bits"] not in (1, 2):
        raise ValueError("uart stop_bits must be 1 or 2")


def _validate_spi(spec: dict) -> None:
    if spec["cpol"] not in (0, 1) or spec["cpha"] not in (0, 1):
        raise ValueError("spi cpol/cpha must be 0/1")
    if spec["bit_order"] not in ("msb", "lsb"):
        raise ValueError("spi bit_order must be msb or lsb")
    if not 1 <= spec["word_size"] <= 32:
        raise ValueError("spi word_size must be 1..32")


# Data-driven decode spec schema: adding a protocol = add schema + registered runner.
_DECODE_SCHEMAS = {
    "uart": {
        "required": ("pin", "baud"),
        "pin_fields": ("pin",),
        "defaults": {"data_bits": 8, "parity": "none", "stop_bits": 1, "idle_level": 1},
        "parsers": {"baud": parse_rate, "data_bits": int, "parity": parse_parity,
                    "stop_bits": int, "idle_level": parse_level},
        "validate": _validate_uart,
    },
    "spi": {
        "required": ("sclk",),
        "any_of": (("mosi", "miso"),),
        "pin_fields": ("sclk", "mosi", "miso", "cs"),
        "defaults": {"cpol": 0, "cpha": 0, "bit_order": "msb", "word_size": 8,
                     "cs_active": 0},
        "parsers": {"cpol": int, "cpha": int,
                    "bit_order": lambda v: str(v).lower(),
                    "word_size": int, "cs_active": parse_level},
        "validate": _validate_spi,
    },
    "i2c": {
        "required": ("scl", "sda"),
        "pin_fields": ("scl", "sda"),
        "defaults": {"sda_inactive_level": 1},
        "parsers": {"sda_inactive_level": parse_level},
    },
    "onewire": {
        "aliases": ("1wire", "1-wire"),
        "required": ("pin",),
        "pin_fields": ("pin",),
        "defaults": {},
        "parsers": {},
    },
}
_PROTOCOL_ALIASES = {
    alias: name for name, schema in _DECODE_SCHEMAS.items()
    for alias in schema.get("aliases", ())
}


def supported_protocols() -> list[str]:
    return list(_DECODE_SCHEMAS)


def normalize_decode_spec(raw, resolve_pin) -> dict:
    """Normalize/validate a decode spec using the schema; works for plan.yaml and CLI."""
    if not isinstance(raw, dict):
        raise ValueError("decode entry must be a mapping with 'protocol'")
    proto_raw = str(raw.get("protocol", "")).lower()
    proto = _PROTOCOL_ALIASES.get(proto_raw, proto_raw)
    schema = _DECODE_SCHEMAS.get(proto)
    if schema is None:
        raise ValueError(f"unsupported decode protocol: {proto_raw!r} "
                         f"(supported: {', '.join(_DECODE_SCHEMAS)})")
    for req in schema.get("required", ()):
        if raw.get(req) is None:
            raise ValueError(f"{proto} decode requires '{req}'")
    for group in schema.get("any_of", ()):
        if all(raw.get(k) is None for k in group):
            raise ValueError(f"{proto} decode requires {' and/or '.join(repr(k) for k in group)}")

    pin_fields = schema.get("pin_fields", ())
    defaults = schema.get("defaults", {})
    parsers = schema.get("parsers", {})
    spec = {"protocol": proto}
    for key in pin_fields:
        val = raw.get(key)
        spec[key] = resolve_pin(val) if val is not None else None
    for key in set(defaults) | set(parsers):
        if key in pin_fields:
            continue
        if key not in raw and key not in defaults:
            continue
        val = raw.get(key, defaults.get(key))
        if key in parsers and val is not None:
            try:
                val = parsers[key](val)
            except (TypeError, ValueError) as e:
                raise ValueError(f"{proto} {key}: {e}") from e
        spec[key] = val
    known = {"protocol", "input"} | set(pin_fields) | set(defaults) | set(parsers)
    for key, val in raw.items():
        if key not in known:
            spec[key] = val
    validate = schema.get("validate")
    if validate:
        validate(spec)
    return spec


# ---------------------------------------------------------------- capture runners

_DECODER_RUNNERS: dict[str, callable] = {}


def register_decoder(*names: str):
    def deco(fn):
        for n in names:
            _DECODER_RUNNERS[_PROTOCOL_ALIASES.get(n, n)] = fn
        return fn
    return deco


@register_decoder("uart")
def _run_uart(capture, spec: dict) -> dict:
    pin = spec["pin"]
    res = decode_uart(
        capture.pin_bits(pin), capture.sample_rate_hz, spec["baud"],
        data_bits=int(spec.get("data_bits", 8)),
        parity=spec.get("parity", "none"),
        stop_bits=int(spec.get("stop_bits", 1)),
        idle_level=int(spec.get("idle_level", 1)),
    )
    res["pin"] = pin_name(pin)
    return res


@register_decoder("spi")
def _run_spi(capture, spec: dict) -> dict:
    sclk_pin = spec["sclk"]
    mosi_pin = spec.get("mosi")
    miso_pin = spec.get("miso")
    cs_pin = spec.get("cs")
    res = decode_spi(
        capture.pin_bits(sclk_pin),
        capture.pin_bits(mosi_pin) if mosi_pin is not None else None,
        capture.pin_bits(miso_pin) if miso_pin is not None else None,
        capture.pin_bits(cs_pin) if cs_pin is not None else None,
        sample_rate_hz=capture.sample_rate_hz,
        cpol=int(spec.get("cpol", 0)),
        cpha=int(spec.get("cpha", 0)),
        bit_order=spec.get("bit_order", "msb"),
        word_size=int(spec.get("word_size", 8)),
        cs_active=int(spec.get("cs_active", 0)),
    )
    res["pins"] = {"sclk": pin_name(sclk_pin),
                   "mosi": pin_name(mosi_pin) if mosi_pin is not None else None,
                   "miso": pin_name(miso_pin) if miso_pin is not None else None,
                   "cs": pin_name(cs_pin) if cs_pin is not None else None}
    return res


@register_decoder("i2c")
def _run_i2c(capture, spec: dict) -> dict:
    scl_pin = spec["scl"]
    sda_pin = spec["sda"]
    res = decode_i2c(capture.pin_bits(scl_pin), capture.pin_bits(sda_pin),
                     sample_rate_hz=capture.sample_rate_hz,
                     sda_inactive_level=int(spec.get("sda_inactive_level", 1)))
    res["pins"] = {"scl": pin_name(scl_pin), "sda": pin_name(sda_pin)}
    return res


@register_decoder("onewire")
def _run_onewire(capture, spec: dict) -> dict:
    pin = spec["pin"]
    res = decode_onewire(capture.pin_bits(pin), sample_rate_hz=capture.sample_rate_hz)
    res["pin"] = pin_name(pin)
    return res


def decode_capture(capture, spec: dict) -> dict:
    """Run a registered protocol decoder on a Capture using normalized spec pins."""
    proto = str(spec.get("protocol", "")).lower()
    proto = _PROTOCOL_ALIASES.get(proto, proto)
    runner = _DECODER_RUNNERS.get(proto)
    if runner is None:
        raise ValueError(f"unsupported protocol: {proto!r} "
                         f"(supported: {', '.join(sorted(_DECODER_RUNNERS))})")
    res = runner(capture, spec)
    violations = res.get("violations")
    if isinstance(violations, list):
        res.setdefault("violation_count", len(violations))
        if len(violations) > MAX_VIOLATION_ITEMS:
            res["violations"] = violations[:MAX_VIOLATION_ITEMS]
            res["violations_truncated"] = True
    res["input"] = "capture"
    res["capture_duration_ms"] = capture.duration_ms
    return res


def text_or_hex_to_bytes(spec: dict) -> bytes | None:
    if "hex" in spec and spec["hex"] is not None:
        s = re.sub(r"\s+", "", str(spec["hex"]))
        if s.lower().startswith("0x"):
            s = s[2:]
        if len(s) % 2:
            raise ValueError("hex string must have an even number of digits")
        return bytes.fromhex(s)
    if "text" in spec and spec["text"] is not None:
        return str(spec["text"]).encode("utf-8")
    return None
