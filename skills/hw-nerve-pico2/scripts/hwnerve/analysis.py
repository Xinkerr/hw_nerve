# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Xinkerr

"""Generic waveform-level analysis: levels, edges, pulse widths, glitches.

Feeds AI with concrete timing/level evidence (sample and microsecond positions)
without dumping raw samples.
"""
from __future__ import annotations

import bisect
import heapq

from .protocol import parse_pin, pin_name


def _pulse_stats(acc: dict) -> dict | None:
    if not acc["count"]:
        return None
    return {
        "min": round(acc["min"], 3),
        "mean": round(acc["sum"] / acc["count"], 3),
        "max": round(acc["max"], 3),
        "count": acc["count"],
    }


def _pulse_item(width_us: float, sample: int, period_us: float, level: int) -> dict:
    return {
        "level": level,
        "width_us": round(width_us, 3),
        "sample": sample,
        "time_us": round(sample * period_us, 3),
    }


def analyze_capture(capture, *, pins: list[int] | None = None,
                    from_us: float | None = None, to_us: float | None = None,
                    glitch_us: float | None = None, include_edges: bool = False,
                    max_edges: int = 200) -> dict:
    if not capture.sample_rate_hz:
        raise ValueError("capture has no sample rate")
    period_us = 1_000_000.0 / capture.sample_rate_hz
    n = capture.sample_count
    if from_us is not None and from_us < 0:
        raise ValueError("from_us must be >= 0")
    if to_us is not None and from_us is not None and to_us <= from_us:
        raise ValueError("to_us must be > from_us")
    start = 0 if from_us is None else max(0, min(n, int(round(from_us / period_us))))
    end = n if to_us is None else max(start, min(n, int(round(to_us / period_us))))
    if n and end - start < 2:
        raise ValueError("analysis window contains fewer than 2 samples")

    selected = list(pins) if pins is not None else list(capture.pins)
    for pin in selected:
        if pin not in capture.pins:
            raise ValueError(
                f"pin {pin_name(pin)} not in capture pins "
                f"{[pin_name(p) for p in capture.pins]}")

    pins_out: dict[str, dict] = {}
    for pin in sorted(set(selected)):
        bits = capture.pin_bits(pin)[start:end]
        m = len(bits)
        rising = falling = 0
        first_edge_us = last_edge_us = None
        edges_out: list[dict] = []
        truncated = False

        stats_acc = {0: {"count": 0, "sum": 0.0, "min": float("inf"), "max": 0.0},
                     1: {"count": 0, "sum": 0.0, "min": float("inf"), "max": 0.0}}
        # bounded heaps: shortest (max-heap via negative width), longest (min-heap)
        shortest_heaps = {0: [], 1: []}
        longest_heaps = {0: [], 1: []}
        keep = 5
        glitches: list[dict] = []
        glitch_count = 0
        high_us_total = 0.0
        low_us_total = 0.0

        if m:
            run_level = bits[0]
            run_start = 0
            for i in range(1, m):
                if bits[i] != bits[i - 1]:
                    # close run [run_start, i)
                    length = i - run_start
                    width_us = length * period_us
                    if run_level == 1:
                        high_us_total += width_us
                    else:
                        low_us_total += width_us
                    acc = stats_acc[run_level]
                    acc["count"] += 1
                    acc["sum"] += width_us
                    acc["min"] = min(acc["min"], width_us)
                    acc["max"] = max(acc["max"], width_us)
                    sample_abs = start + run_start
                    item = (width_us, sample_abs, run_level)
                    h_short = shortest_heaps[run_level]
                    if len(h_short) < keep:
                        heapq.heappush(h_short, (-width_us, sample_abs, run_level))
                    elif width_us < -h_short[0][0]:
                        heapq.heapreplace(h_short, (-width_us, sample_abs, run_level))
                    h_long = longest_heaps[run_level]
                    if len(h_long) < keep:
                        heapq.heappush(h_long, (width_us, sample_abs, run_level))
                    elif width_us > h_long[0][0]:
                        heapq.heapreplace(h_long, (width_us, sample_abs, run_level))
                    if glitch_us is not None and width_us <= glitch_us:
                        glitch_count += 1
                        if len(glitches) < 50:
                            glitches.append({"level": run_level, "width_us": round(width_us, 3),
                                             "sample": sample_abs,
                                             "time_us": round(sample_abs * period_us, 3)})
                    # edge into new level at sample i
                    is_rising = bits[i] == 1
                    if is_rising:
                        rising += 1
                    else:
                        falling += 1
                    edge_time = round((start + i) * period_us, 3)
                    if first_edge_us is None:
                        first_edge_us = edge_time
                    last_edge_us = edge_time
                    if include_edges:
                        if len(edges_out) < max_edges:
                            edges_out.append({
                                "sample": start + i, "time_us": edge_time,
                                "dir": "rising" if is_rising else "falling",
                                "level": bits[i],
                            })
                        else:
                            truncated = True
                    run_level = bits[i]
                    run_start = i
            # final run [run_start, m)
            length = m - run_start
            width_us = length * period_us
            if run_level == 1:
                high_us_total += width_us
            else:
                low_us_total += width_us
            acc = stats_acc[run_level]
            acc["count"] += 1
            acc["sum"] += width_us
            acc["min"] = min(acc["min"], width_us)
            acc["max"] = max(acc["max"], width_us)
            sample_abs = start + run_start
            h_short = shortest_heaps[run_level]
            if len(h_short) < keep:
                heapq.heappush(h_short, (-width_us, sample_abs, run_level))
            elif width_us < -h_short[0][0]:
                heapq.heapreplace(h_short, (-width_us, sample_abs, run_level))
            h_long = longest_heaps[run_level]
            if len(h_long) < keep:
                heapq.heappush(h_long, (width_us, sample_abs, run_level))
            elif width_us > h_long[0][0]:
                heapq.heapreplace(h_long, (width_us, sample_abs, run_level))
            if glitch_us is not None and width_us <= glitch_us:
                glitch_count += 1
                if len(glitches) < 50:
                    glitches.append({"level": run_level, "width_us": round(width_us, 3),
                                     "sample": sample_abs,
                                     "time_us": round(sample_abs * period_us, 3)})

        shortest = []
        for level in (0, 1):
            for neg_width, sample_abs, lv in sorted(shortest_heaps[level]):
                shortest.append(_pulse_item(-neg_width, sample_abs, period_us, lv))
        shortest.sort(key=lambda p: p["width_us"])

        longest = []
        for level in (0, 1):
            for width_us, sample_abs, lv in sorted(longest_heaps[level], reverse=True):
                longest.append(_pulse_item(width_us, sample_abs, period_us, lv))
        longest.sort(key=lambda p: p["width_us"], reverse=True)

        total_us = high_us_total + low_us_total
        pin_info = {
            "pin": pin_name(pin),
            "initial_level": int(bits[0]) if m else None,
            "final_level": int(bits[-1]) if m else None,
            "edge_count": rising + falling,
            "rising_edges": rising,
            "falling_edges": falling,
            "first_edge_us": first_edge_us,
            "last_edge_us": last_edge_us,
            "high_us": round(high_us_total, 3),
            "low_us": round(low_us_total, 3),
            "duty_high": round(high_us_total / total_us, 4) if total_us else None,
            "high_pulse_us": _pulse_stats(stats_acc[1]),
            "low_pulse_us": _pulse_stats(stats_acc[0]),
            "shortest_pulses": shortest[:10],
            "longest_pulses": longest[:10],
            "glitch_count": glitch_count,
            "glitches": glitches,
        }
        if include_edges:
            pin_info["edges"] = edges_out
            pin_info["edges_truncated"] = truncated
        pins_out[pin_name(pin)] = pin_info

    return {
        "sample_rate_hz": capture.sample_rate_hz,
        "sample_count": n,
        "duration_ms": capture.duration_ms,
        "window": {
            "from_sample": start,
            "to_sample": end,
            "from_us": round(start * period_us, 3),
            "to_us": round(end * period_us, 3),
        },
        "glitch_threshold_us": glitch_us,
        "pins": pins_out,
    }


def _window_bounds(capture, from_us: float | None, to_us: float | None):
    period_us = 1_000_000.0 / capture.sample_rate_hz if capture.sample_rate_hz else 0.0
    n = capture.sample_count
    if from_us is not None and from_us < 0:
        raise ValueError("from_us must be >= 0")
    if to_us is not None and from_us is not None and to_us <= from_us:
        raise ValueError("to_us must be > from_us")
    start = 0 if from_us is None else max(0, min(n, int(round(from_us / period_us))))
    end = n if to_us is None else max(start, min(n, int(round(to_us / period_us))))
    return start, end, period_us


def _selected_pins(capture, pins: list[int] | None) -> list[int]:
    selected = list(pins) if pins is not None else list(capture.pins)
    for pin in selected:
        if pin not in capture.pins:
            raise ValueError(
                f"pin {pin_name(pin)} not in capture pins "
                f"{[pin_name(p) for p in capture.pins]}")
    return sorted(set(selected))


def edges_stream(capture, *, pins: list[int] | None = None,
                 from_us: float | None = None, to_us: float | None = None,
                 max_edges: int = 2000, mode: str = "events") -> dict:
    """Compact multi-pin edge/RLE representation of a capture (or time window).

    mode="events": delta-encoded unified edge stream
        events: [[delta_samples, levels_mask], ...]; bit k = pins[k];
        absolute_sample = window.from_sample + cumulative delta_samples.
    mode="rle": per-pin run-length encoding
        runs: [[level, duration_samples], ...].
    Both are lossless for the digital samples inside the window.
    """
    if not capture.sample_rate_hz:
        raise ValueError("capture has no sample rate")
    if max_edges <= 0:
        raise ValueError("max_edges must be > 0")
    mode = str(mode).lower()
    if mode not in ("events", "rle"):
        raise ValueError("mode must be events or rle")
    start, end, period_us = _window_bounds(capture, from_us, to_us)
    if capture.sample_count and end - start < 2:
        raise ValueError("window contains fewer than 2 samples")
    selected = _selected_pins(capture, pins)
    window = {
        "from_sample": start, "to_sample": end,
        "from_us": round(start * period_us, 3),
        "to_us": round(end * period_us, 3),
    }
    base = {
        "sample_rate_hz": capture.sample_rate_hz,
        "sample_count": end - start,
        "duration_us": round((end - start) * period_us, 3),
        "pins": [pin_name(p) for p in selected],
        "window": window,
    }

    if mode == "rle":
        out = {}
        all_truncated = False
        for pin in selected:
            bits = capture.pin_bits(pin)[start:end]
            runs: list[list[int]] = []
            total = 0
            if bits:
                level = bits[0]
                run_start = 0
                for i in range(1, len(bits)):
                    if bits[i] != level:
                        total += 1
                        if len(runs) < max_edges:
                            runs.append([int(level), i - run_start])
                        level = bits[i]
                        run_start = i
                total += 1
                if len(runs) < max_edges:
                    runs.append([int(level), len(bits) - run_start])
            truncated = total > max_edges
            all_truncated = all_truncated or truncated
            out[pin_name(pin)] = {
                "initial_level": int(bits[0]) if bits else None,
                "final_level": int(bits[-1]) if bits else None,
                "runs": runs,
                "run_count": total,
                "truncated": truncated,
            }
        return {**base, "mode": "rle", "encoding": "runs: [level, duration_samples]",
                "truncated": all_truncated, "pins_rle": out}

    # events mode
    bits_list = [capture.pin_bits(p)[start:end] for p in selected]
    m = end - start

    def mask_at(i: int) -> int:
        mask = 0
        for k, bits in enumerate(bits_list):
            mask |= (bits[i] & 1) << k
        return mask

    initial = mask_at(0) if m else 0
    final = initial
    events: list[list[int]] = []
    total = 0
    last_sample = 0
    if m:
        for i in range(1, m):
            new_mask = mask_at(i)
            if new_mask != final:
                total += 1
                if len(events) < max_edges:
                    events.append([i - last_sample, new_mask])
                last_sample = i
                final = new_mask
    return {
        **base,
        "mode": "events",
        "encoding": "events: [delta_samples, levels_mask]; bit k = pins[k]",
        "bit_map": {pin_name(p): 1 << k for k, p in enumerate(selected)},
        "initial_levels": initial,
        "final_levels": final,
        "events": events,
        "event_count": total,
        "truncated": total > max_edges,
    }


def _decoded_pin_ints(decoded: dict) -> list[int]:
    pins: set[int] = set()
    single = decoded.get("pin")
    if isinstance(single, str):
        try:
            pins.add(parse_pin(single))
        except ValueError:
            pass
    pin_map = decoded.get("pins")
    if isinstance(pin_map, dict):
        for name in pin_map.values():
            if isinstance(name, str):
                try:
                    pins.add(parse_pin(name))
                except ValueError:
                    pass
    return sorted(pins)


def add_violation_context(capture, decoded: dict, edges: int = 4,
                          max_context: int = 25) -> dict:
    """Attach a small edge snippet around each violation (returns decoded in place)."""
    violations = decoded.get("violations") if isinstance(decoded, dict) else None
    if not violations or edges <= 0 or not capture.sample_count:
        return decoded
    pins = [p for p in (_decoded_pin_ints(decoded) or capture.pins) if p in capture.pins]
    if not pins:
        return decoded
    period_us = 1_000_000.0 / capture.sample_rate_hz
    merged: list[dict] = []
    for pin in pins:
        for e in capture.pin_edges(pin, "any"):
            merged.append({"sample": e["sample"], "time_us": e["time_us"],
                           "pin": pin_name(pin), "pin_num": pin, "level": e["level"]})
    merged.sort(key=lambda e: (e["sample"], e["pin_num"]))
    keys = [e["sample"] for e in merged]
    bits_cache = {pin: capture.pin_bits(pin) for pin in pins}
    n = capture.sample_count

    enriched = 0
    for v in violations:
        if enriched >= max_context:
            break
        if not isinstance(v, dict) or v.get("sample") is None:
            continue
        try:
            target = int(v["sample"])
        except (TypeError, ValueError):
            continue
        target = max(0, min(n - 1, target))
        idx = bisect.bisect_left(keys, target)
        lo = max(0, idx - edges)
        hi = min(len(merged), idx + edges)
        snippet_edges = merged[lo:hi]
        from_sample = snippet_edges[0]["sample"] if snippet_edges else target
        to_sample = snippet_edges[-1]["sample"] if snippet_edges else target
        levels = {pin_name(p): int(bits_cache[p][from_sample]) for p in pins}
        v["context"] = {
            "from_sample": from_sample,
            "to_sample": to_sample,
            "from_us": round(from_sample * period_us, 3),
            "to_us": round(to_sample * period_us, 3),
            "initial_levels": levels,
            "edges": [{"sample": e["sample"], "time_us": e["time_us"],
                       "pin": e["pin"], "level": e["level"]} for e in snippet_edges],
        }
        enriched += 1
    return decoded
