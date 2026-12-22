# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Xinkerr

"""Offline unit tests for the HW Nerve skill CLI (no hardware required)."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from hwnerve.capture import Capture, export_csv, export_vcd  # noqa: E402
from hwnerve.cli import main  # noqa: E402
from hwnerve.config import load_profile  # noqa: E402
from hwnerve.decode import (  # noqa: E402
    decode_capture, decode_i2c, decode_onewire, decode_spi, decode_uart,
    normalize_decode_spec, register_decoder, supported_protocols,
)
from hwnerve.plan import (  # noqa: E402
    evaluate_check, execute_plan, register_expectation, supported_expectations,
)
from hwnerve.transport import LibusbClient  # noqa: E402
from hwnerve.protocol import (  # noqa: E402
    PROTO_VER, crc16, encode_frame, FrameParser, parse_pin, parse_pins, parse_rate,
    parse_duration_us, duration_us_to_ticks,
)
from hwnerve.result import exit_code  # noqa: E402
from hwnerve.yaml_lite import loads as yaml_loads, YamlError  # noqa: E402


# ---------------------------------------------------------------- waveform builders

def uart_wave(data: bytes, rate: int = 1_000_000, baud: int = 115200) -> list[int]:
    spb = rate / baud
    total = int(spb * (2 + len(data) * 10 + 2))
    out = []
    for i in range(total):
        t = i / spb - 2.0  # 2 idle bits first
        if t < 0:
            out.append(1)
            continue
        frame = int(t // 10)
        if frame >= len(data):
            out.append(1)
            continue
        pos = t - frame * 10
        if pos < 1:
            out.append(0)
        elif pos < 9:
            out.append((data[frame] >> int(pos - 1)) & 1)
        else:
            out.append(1)
    return out


def spi_wave(mosi_byte: int, miso_byte: int, bits: int = 8, half: int = 4):
    sclk, mosi, miso, cs = [], [], [], []
    n = bits
    for _ in range(half):
        sclk.append(0); mosi.append(0); miso.append(0); cs.append(0)
    for k in range(n):
        mb = (mosi_byte >> (n - 1 - k)) & 1
        sib = (miso_byte >> (n - 1 - k)) & 1
        for _ in range(half):
            sclk.append(0); mosi.append(mb); miso.append(sib); cs.append(0)
        for _ in range(half):
            sclk.append(1); mosi.append(mb); miso.append(sib); cs.append(0)
    for _ in range(half):
        sclk.append(0); mosi.append(0); miso.append(0); cs.append(1)
    return sclk, mosi, miso, cs


def i2c_wave(bytes_sent: list[int], half: int = 4, nack_after: int | None = None):
    scl, sda = [], []

    def hold(s, d, count=half):
        for _ in range(count):
            scl.append(s); sda.append(d)

    hold(1, 1)
    # START: SDA falls while SCL high
    hold(1, 0)
    for bi, b in enumerate(bytes_sent):
        for k in range(8):
            bit = (b >> (7 - k)) & 1
            hold(0, bit)
            hold(1, bit)
            hold(0, bit)
        # ACK: SDA low on 9th clock; NACK: SDA stays high
        ack_level = 1 if nack_after == bi else 0
        hold(0, ack_level)
        hold(1, ack_level)
        hold(0, ack_level)
    # STOP: SDA rises while SCL high
    hold(0, 0)
    hold(1, 0)
    hold(1, 1)
    hold(1, 1)
    return scl, sda


def onewire_wave(dout: bytes, rate: int = 1_000_000, final_reset: bool = True):
    """Rate 1_000_000 -> 1 sample = 1 us."""
    bits = []

    def level(v, us):
        bits.extend([v] * int(us))

    level(1, 20)
    level(0, 500)   # reset pulse
    level(1, 50)
    level(0, 100)   # presence
    level(1, 50)
    for byte in dout:
        for k in range(8):
            bit = (byte >> k) & 1
            level(0, 5 if bit else 70)
            level(1, 60)
    if final_reset:
        level(1, 50)
        level(0, 500)   # final reset to flush
        level(1, 50)
    return bits


# ---------------------------------------------------------------- tests

class TestProtocol(unittest.TestCase):
    def test_crc_and_frame_roundtrip(self):
        payload = b"hello"
        frame = encode_frame(0x23, 0, 7, payload)
        self.assertEqual(len(frame), 9 + len(payload) + 2)
        parser = FrameParser()
        # feed garbage + split frame to test resync
        frames = parser.feed(b"\x00\xA5\x11" + frame[:5])
        self.assertEqual(frames, [])
        frames = parser.feed(frame[5:])
        self.assertEqual(len(frames), 1)
        f = frames[0]
        self.assertEqual((f["type"], f["seq"], f["payload"], f["ver"]), (0x23, 7, payload, PROTO_VER))
        self.assertEqual(crc16(frame[2:9 + len(payload)]), int.from_bytes(frame[-2:], "little"))

    def test_parsers(self):
        self.assertEqual(parse_pin("GP19"), 19)
        self.assertEqual(parse_pin("gpio0"), 0)
        self.assertEqual(parse_pin(26), 26)
        self.assertEqual(parse_pins("GP9, GP10  GP11"), [9, 10, 11])
        self.assertEqual(parse_rate("10M"), 10_000_000)
        self.assertEqual(parse_rate("500k"), 500_000)
        self.assertEqual(parse_rate(115200), 115200)
        self.assertAlmostEqual(parse_duration_us("120ms"), 120_000.0)
        self.assertEqual(duration_us_to_ticks(120_000), 18_000_000)
        with self.assertRaises(ValueError):
            parse_pin("GP99")


class TestYamlLite(unittest.TestCase):
    def test_plan_yaml(self):
        text = """
# test plan
name: boot-check
signals:
  - {name: target_tx, pin: GP19}
capture:
  pins: [target_tx]
  rate_hz: 10M
  window_ms: 12
  trigger:
    type: falling
    pin: target_tx
    pretrigger_us: 300
decode:
  protocol: uart
  pin: target_tx
  baud: 115200
expect:
- type: decoded_contains
  text: "boot ok"
- type: pin_edges
  pin: target_tx
  min: 1
"""
        plan = yaml_loads(text)
        self.assertEqual(plan["name"], "boot-check")
        self.assertEqual(plan["signals"], [{"name": "target_tx", "pin": "GP19"}])
        self.assertEqual(plan["capture"]["pins"], ["target_tx"])
        self.assertEqual(plan["capture"]["trigger"]["pretrigger_us"], 300)
        self.assertEqual(plan["decode"]["protocol"], "uart")
        self.assertEqual(len(plan["expect"]), 2)
        self.assertEqual(plan["expect"][0]["text"], "boot ok")

    def test_errors(self):
        with self.assertRaises(YamlError):
            yaml_loads("a: 1\na: 2\n")


class TestDecoders(unittest.TestCase):
    def test_uart(self):
        msg = b"HW Nerve OK\r\n"
        bits = uart_wave(msg)
        res = decode_uart(bits, 1_000_000, 115200)
        self.assertEqual(res["bytes"], list(msg))
        self.assertEqual(res["text"], msg.decode())
        self.assertEqual(res["framing_errors"], 0)
        self.assertEqual(res["parity_errors"], 0)

    def test_uart_parity_error(self):
        # even parity on 'A' (0x41, two ones -> parity 0)
        bits = uart_wave(b"A")
        res = decode_uart(bits, 1_000_000, 115200, parity="even")
        self.assertEqual(res["bytes"], [])
        self.assertGreaterEqual(res["framing_errors"] + res["parity_errors"], 1)
        self.assertTrue(any(v["type"] == "parity_error" for v in res["violations"]))

    def test_uart_timing_and_framing_violation(self):
        msg = b"OK"
        res = decode_uart(uart_wave(msg), 1_000_000, 115200)
        self.assertEqual(res["violations"], [])
        self.assertEqual(res["timing"]["start_count"], 2)
        self.assertEqual(res["timing"]["start_gap_us"]["count"], 1)
        self.assertAlmostEqual(res["timing"]["start_gap_us"]["mean"],
                               10 * 1_000_000 / 115200, delta=1.0)
        self.assertTrue(res["bus"]["idle_at_start"])
        # Force the stop bit of a single frame low -> framing error with location
        bits = uart_wave(b"A")
        spb = 1_000_000 / 115200
        start = int(2 * spb)
        for i in range(int(start + 9.1 * spb), min(len(bits), int(start + 9.9 * spb))):
            bits[i] = 0
        bad = decode_uart(bits, 1_000_000, 115200)
        self.assertGreaterEqual(bad["framing_errors"], 1)
        self.assertTrue(any(v["type"] == "framing_error" for v in bad["violations"]))

    def test_spi(self):
        sclk, mosi, miso, cs = spi_wave(0xA5, 0x3C)
        res = decode_spi(sclk, mosi, miso, cs, sample_rate_hz=1_000_000)
        self.assertEqual(len(res["transactions"]), 1)
        self.assertEqual(res["mosi"], [0xA5])
        self.assertEqual(res["miso"], [0x3C])
        self.assertEqual(res["violations"], [])
        self.assertIsNotNone(res["timing"]["sclk_frequency_hz"])
        self.assertGreater(res["timing"]["sclk_frequency_hz"]["mean"], 0)
        self.assertIsNotNone(res["timing"]["cs_setup_us"])
        self.assertIsNotNone(res["timing"]["cs_hold_us"])
        self.assertIsNotNone(res["transactions"][0]["start_us"])

    def test_spi_partial_word_violation(self):
        sclk, mosi, miso, cs = spi_wave(0xA5, 0x3C, bits=5)
        res = decode_spi(sclk, mosi, miso, cs, sample_rate_hz=1_000_000)
        self.assertEqual([v["type"] for v in res["violations"]], ["partial_word"])
        self.assertEqual(res["violations"][0]["bits"], 5)
        self.assertEqual(res["transactions"][0]["miso"], [])

    def test_i2c(self):
        scl, sda = i2c_wave([0xA0, 0x01, 0x02])
        res = decode_i2c(scl, sda, sample_rate_hz=1_000_000)
        self.assertEqual(len(res["transactions"]), 1)
        t = res["transactions"][0]
        self.assertEqual(t["address"], 0x50)
        self.assertEqual(t["rw"], "write")
        self.assertEqual(t["data"], [0x01, 0x02])
        self.assertTrue(all(t["acks"]))
        self.assertEqual(res["violations"], [])
        self.assertTrue(res["bus"]["idle_at_start"])
        self.assertTrue(res["bus"]["idle_at_end"])
        self.assertEqual(res["bus"]["start_count"], 1)
        self.assertEqual(res["bus"]["stop_count"], 1)
        self.assertIsNotNone(res["timing"]["scl_frequency_hz"])
        self.assertGreater(res["timing"]["scl_frequency_hz"]["mean"], 0)
        self.assertIsNotNone(res["timing"]["scl_high_us"])
        self.assertIsNotNone(res["timing"]["sda_setup_us"])

    def test_i2c_nack_and_incomplete(self):
        scl, sda = i2c_wave([0xA0, 0x01], nack_after=1)
        res = decode_i2c(scl, sda, sample_rate_hz=1_000_000)
        self.assertEqual(res["transactions"][0]["acks"], [True, False])
        self.assertEqual([v["type"] for v in res["violations"]], ["nack"])
        self.assertEqual(res["violations"][0]["byte_index"], 1)
        # Timeout the capture in the middle of a byte -> incomplete_byte + no_stop
        scl2, sda2 = i2c_wave([0xA0, 0x01])
        cut = 28  # after start + partial address bits
        res2 = decode_i2c(scl2[:cut], sda2[:cut], sample_rate_hz=1_000_000)
        kinds = {v["type"] for v in res2["violations"]}
        self.assertIn("incomplete_byte", kinds)
        self.assertIn("no_stop_in_capture", kinds)

    def test_onewire(self):
        bits = onewire_wave(b"\xCC\x44")
        res = decode_onewire(bits, sample_rate_hz=1_000_000)
        self.assertGreaterEqual(res["resets"], 1)
        self.assertTrue(res["presence"])
        vals = [b["value"] for b in res["bytes"] if not b["incomplete"]]
        self.assertEqual(vals[:2], [0xCC, 0x44])
        self.assertIsNotNone(res["timing"]["reset_us"])
        self.assertIsNotNone(res["timing"]["presence_us"])
        self.assertIsNotNone(res["timing"]["bit1_low_us"])
        self.assertIsNotNone(res["timing"]["bit0_low_us"])
        self.assertTrue(res["bus"]["idle_at_start"])

    def test_onewire_clean_and_no_presence(self):
        clean = decode_onewire(onewire_wave(b"\xCC", final_reset=False),
                               sample_rate_hz=1_000_000)
        self.assertEqual(clean["violations"], [])
        # Reset pulse without presence pulse
        levels = [1] * 20 + [0] * 500 + [1] * 100
        res = decode_onewire(levels, sample_rate_hz=1_000_000)
        self.assertEqual(res["resets"], 1)
        self.assertFalse(res["presence"])
        self.assertEqual([v["type"] for v in res["violations"]], ["no_presence"])


class FakeSession:
    def __init__(self, bits, pins=(19,)):
        self.info = {"proto_ver": PROTO_VER, "board_id": 1, "board": "pico2",
                     "fw_version": 0x10000, "fw_version_str": "1.0.0"}
        self._bits = bits
        self._pins = list(pins)
        self.last_kwargs = None

    def close(self):
        pass

    def capture(self, pins, rate_hz, **kwargs):
        self.last_kwargs = dict(kwargs, pins=pins, rate_hz=rate_hz)
        bits = self._bits
        raw = bytes((bits[i] << (self._pins[0] - min(pins))) for i in range(len(bits)))
        trig_idx = next((i for i in range(1, len(bits)) if bits[i - 1] == 1 and bits[i] == 0), None)
        trig_ev = None
        if kwargs.get("trigger_type") != "none" and trig_idx is not None:
            trig_ev = {"type": "trigger", "pin": self._pins[0], "sample_index": trig_idx,
                       "time_us": round(trig_idx * 1e6 / rate_hz, 3)}
        return Capture(
            pins=self._pins, sample_rate_hz=rate_hz, raw=raw, bytes_per_sample=1,
            requested_rate_hz=rate_hz,
            trigger={"type": kwargs.get("trigger_type", "none")},
            trigger_event=trig_ev,
            stream_end={"status": 0, "status_name": "OK",
                        "total_samples": len(bits), "dropped_total": 0},
            device=dict(self.info),
        )


class TestCaptureAndPlan(unittest.TestCase):
    def test_nrv_export_roundtrip(self):
        bits = [0, 1, 1, 0, 1, 0, 0, 1]
        cap = Capture(pins=[9, 10], sample_rate_hz=1_000_000,
                      raw=bytes(((bits[i] << 0) | ((1 - bits[i]) << 1)) for i in range(len(bits))),
                      bytes_per_sample=1, device={"board_id": 1})
        with tempfile.TemporaryDirectory() as tmp:
            nrv = os.path.join(tmp, "x.nrv")
            cap.save_nrv(nrv)
            cap2 = Capture.from_nrv(nrv)
            self.assertEqual(cap2.raw, cap.raw)
            self.assertEqual(cap2.pins, [9, 10])
            self.assertEqual(cap2.sample_rate_hz, 1_000_000)
            self.assertEqual(cap2.pin_bits(9), bits)
            self.assertEqual(cap2.pin_bits(10), [1 - b for b in bits])
            vcd = export_vcd(cap, os.path.join(tmp, "x.vcd"))
            csvp = export_csv(cap, os.path.join(tmp, "x.csv"))
            with open(vcd, encoding="utf-8") as f:
                self.assertIn("$var wire 1 p0 GP9 $end", f.read())
            with open(csvp, encoding="utf-8") as f:
                self.assertIn("GP9,GP10", f.read())

    def test_execute_plan_pass_and_artifacts(self):
        msg = b"boot ok\r\n"
        bits = uart_wave(msg)
        fake = FakeSession(bits)
        plan = {
            "name": "uart-boot",
            "target": {"board": "pico2"},
            "signals": [{"name": "tx", "pin": "GP19"}],
            "capture": {"pins": ["tx"], "rate_hz": "1M", "window_ms": 12,
                        "trigger": {"type": "falling", "pin": "tx", "pretrigger_us": 300}},
            "decode": {"protocol": "uart", "pin": "tx", "baud": 115200},
            "expect": [
                {"type": "no_overflow"},
                {"type": "trigger_seen"},
                {"type": "decoded_clean"},
                {"type": "decoded_contains", "text": "boot ok"},
                {"type": "decoded_regex", "pattern": r"boot\s+ok"},
                {"type": "decoded_length", "min": 7},
                {"type": "pin_edges", "pin": "tx", "min": 1},
                {"type": "pin_level", "pin": "tx", "level": "high", "at": "end"},
                {"type": "pin_pulse", "pin": "tx", "level": 0, "min_us": 7, "max_us": 10},
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            res = execute_plan(plan, plan_path=os.path.join(tmp, "plan.yaml"),
                               plan_dir=tmp, device=fake,
                               save_path=os.path.join(tmp, "cap.nrv"),
                               vcd_path=os.path.join(tmp, "cap.vcd"))
            self.assertTrue(res["ok"])
            self.assertEqual(res["verdict"], "pass", json.dumps(res, ensure_ascii=False, indent=2))
            self.assertEqual(exit_code(res), 0)
            self.assertEqual(res["decoded"]["text"], msg.decode())
            self.assertTrue(all(c["pass"] for c in res["checks"]))
            self.assertEqual(len(res["artifacts"]), 2)
            self.assertTrue(os.path.exists(os.path.join(tmp, "cap.nrv")))
            self.assertTrue(os.path.exists(os.path.join(tmp, "cap.vcd")))
            self.assertEqual(fake.last_kwargs["trigger_type"], "falling")

    def test_execute_plan_fail(self):
        bits = uart_wave(b"nope\r\n")
        fake = FakeSession(bits)
        plan = {
            "capture": {"pins": ["GP19"], "rate_hz": 1_000_000, "window_ms": 10},
            "decode": {"protocol": "uart", "pin": "GP19", "baud": 115200},
            "expect": [{"type": "decoded_contains", "text": "boot ok"}],
        }
        res = execute_plan(plan, device=fake)
        self.assertTrue(res["ok"])
        self.assertEqual(res["verdict"], "fail")
        self.assertEqual(exit_code(res), 1)
        self.assertFalse(res["checks"][0]["pass"])

    def test_offline_plan_from_nrv(self):
        msg = b"OK\r\n"
        bits = uart_wave(msg)
        cap = Capture(pins=[19], sample_rate_hz=1_000_000,
                      raw=bytes(bits), bytes_per_sample=1)
        with tempfile.TemporaryDirectory() as tmp:
            nrv = os.path.join(tmp, "cap.nrv")
            cap.save_nrv(nrv)
            plan = {
                "decode": {"protocol": "uart", "pin": "GP19", "baud": 115200, "input": "cap.nrv"},
                "expect": [{"type": "decoded_contains", "text": "OK"},
                           {"type": "decoded_equals", "text": "OK\r\n"}],
            }
            res = execute_plan(plan, plan_path=os.path.join(tmp, "plan.yaml"), plan_dir=tmp)
            self.assertEqual(res["verdict"], "pass", json.dumps(res, ensure_ascii=False, indent=2))
            self.assertEqual(res["decoded"]["text"], "OK\r\n")


class TestCli(unittest.TestCase):
    def _run(self, argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(argv)
        return code, json.loads(buf.getvalue())

    def test_decode_command_offline(self):
        msg = b"hello"
        bits = uart_wave(msg)
        cap = Capture(pins=[19], sample_rate_hz=1_000_000, raw=bytes(bits), bytes_per_sample=1)
        with tempfile.TemporaryDirectory() as tmp:
            nrv = os.path.join(tmp, "c.nrv")
            cap.save_nrv(nrv)
            code, res = self._run(["decode", nrv, "--protocol", "uart", "--baud", "115200"])
            self.assertEqual(code, 0)
            self.assertTrue(res["ok"])
            self.assertEqual(res["decoded"]["text"], "hello")

    def test_bad_args_are_json_errors(self):
        code, res = self._run(["voltage", "--ch", "9"])
        self.assertEqual(code, 2)
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "EINVAL")

    def test_drive_play_safety_limit_without_device(self):
        code, res = self._run(["drive", "play", "--pins", "GP6",
                               "--pattern", "1@9999ms", "--max-ms", "5000"])
        self.assertEqual(code, 2)
        self.assertFalse(res["ok"])
        self.assertIn("safety limit", res["error"]["message"])

    def test_drive_records_validation(self):
        from hwnerve.cli import _normalize_play_records
        recs = _normalize_play_records([6], pattern="0@120ms,high@10ms")
        self.assertEqual([r["value"] for r in recs], [0, 1])
        self.assertEqual(recs[0]["duration_ticks"], 18_000_000)
        recs2 = _normalize_play_records(
            [6, 7],
            records_text='[{"levels":{"GP6":1,"GP7":0},"duration":"5ms"},'
                         '{"levels":{"GP6":0,"GP7":1},"duration_ms":2}]')
        self.assertEqual([r["value"] for r in recs2], [1, 2])
        with self.assertRaises(Exception):
            _normalize_play_records([6, 7], pattern="0x8@1ms")


class TestGenericity(unittest.TestCase):
    def test_decode_schema_driven(self):
        self.assertEqual(set(supported_protocols()), {"uart", "spi", "i2c", "onewire"})
        spec = normalize_decode_spec(
            {"protocol": "uart", "pin": "GP19", "baud": "115200"}, parse_pin)
        self.assertEqual(spec["pin"], 19)
        self.assertEqual(spec["baud"], 115200)
        self.assertEqual(spec["data_bits"], 8)
        alias = normalize_decode_spec(
            {"protocol": "1-wire", "pin": "GP5"}, parse_pin)
        self.assertEqual(alias, {"protocol": "onewire", "pin": 5})
        spi = normalize_decode_spec(
            {"protocol": "spi", "sclk": "GP2", "mosi": "GP3", "bit_order": "LSB",
             "word_size": 16}, parse_pin)
        self.assertEqual(spi["bit_order"], "lsb")
        self.assertEqual(spi["word_size"], 16)
        with self.assertRaises(ValueError):
            normalize_decode_spec({"protocol": "spi", "sclk": "GP2"}, parse_pin)
        with self.assertRaises(ValueError):
            normalize_decode_spec({"protocol": "uart", "pin": "GP1", "baud": 0}, parse_pin)
        with self.assertRaises(ValueError):
            normalize_decode_spec({"protocol": "nope"}, parse_pin)

    def test_decoder_registry_extension(self):
        def run_dummy(capture, spec):
            return {"protocol": "dummy", "value": spec.get("n", 0)}
        register_decoder("dummy")(run_dummy)
        cap = Capture(pins=[19], sample_rate_hz=1_000_000, raw=b"\x00\x01", bytes_per_sample=1)
        res = decode_capture(cap, {"protocol": "dummy", "n": 7})
        self.assertEqual(res["value"], 7)
        self.assertEqual(res["input"], "capture")

    def test_expectation_registry_and_aliases(self):
        self.assertIn("pin_edges", supported_expectations())
        self.assertIn("signal_level", supported_expectations())
        self.assertIn("no_framing_errors", supported_expectations())

        def always_ok(spec, name, ctx):
            return {"name": name, "pass": True}
        register_expectation("always_ok")(always_ok)
        res = evaluate_check({"type": "always_ok"}, 3, capture=None, decodes=[],
                             device=None, signals={})
        self.assertTrue(res["pass"])
        self.assertEqual(res["name"], "always_ok[3]")
        with self.assertRaises(Exception):
            evaluate_check({"type": "definitely_unknown"}, 0, capture=None, decodes=[],
                           device=None, signals={})

    def test_profile_overlay_and_validation(self):
        base = load_profile()
        self.assertEqual(base["uart_defaults"]["0"], {"tx": 18, "rx": 19})
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "profile.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"name": "board-b", "adc_pins": ["GP27", 28],
                           "drive": {"max_level_ms": 50},
                           "uart_defaults": {"0": {"tx": 6, "rx": 7}}}, f)
            prof = load_profile(path)
            self.assertEqual(prof["name"], "board-b")
            self.assertEqual(prof["adc_pins"], [27, 28])
            self.assertEqual(prof["drive"]["max_level_ms"], 50.0)
            self.assertEqual(prof["drive"]["max_play_ms"], 5000.0)  # merged default
            self.assertEqual(prof["uart_defaults"]["0"], {"tx": 6, "rx": 7})
            self.assertEqual(prof["uart_defaults"]["1"], {"tx": 20, "rx": 21})
            # profile safety limit is enforced by the CLI before touching hardware
            code, res = self._run(["drive", "level", "--pin", "GP6", "--level", "high",
                                   "--hold-ms", "100", "--config", path])
            self.assertEqual(code, 2)
            self.assertIn("safety limit", res["error"]["message"])
            self.assertIn("50.0", res["error"]["message"])
            # invalid profile values are rejected with JSON error
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"adc_pins": []}, f)
            with self.assertRaises(Exception):
                load_profile(path)

    def _run(self, argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(argv)
        return code, json.loads(buf.getvalue())

    def test_waveform_analysis_and_cli(self):
        from hwnerve.analysis import analyze_capture
        bits = [1, 1, 0, 0, 0, 1, 1, 1, 1]
        cap = Capture(pins=[9], sample_rate_hz=1_000_000, raw=bytes(bits),
                      bytes_per_sample=1)
        res = analyze_capture(cap, glitch_us=2.5, include_edges=True)
        p = res["pins"]["GP9"]
        self.assertEqual(p["initial_level"], 1)
        self.assertEqual(p["final_level"], 1)
        self.assertEqual((p["rising_edges"], p["falling_edges"]), (1, 1))
        self.assertEqual(p["high_pulse_us"]["min"], 2.0)
        self.assertEqual(p["high_pulse_us"]["max"], 4.0)
        self.assertEqual(p["low_pulse_us"]["max"], 3.0)
        self.assertEqual(p["glitch_count"], 1)
        self.assertEqual(p["glitches"][0]["width_us"], 2.0)
        self.assertEqual(len(p["edges"]), 2)
        self.assertEqual(p["edges"][0]["dir"], "falling")
        # windowed analysis
        sub = analyze_capture(cap, from_us=2.0, to_us=6.0)
        p2 = sub["pins"]["GP9"]
        self.assertEqual(p2["initial_level"], 0)
        self.assertEqual(p2["final_level"], 1)
        self.assertEqual(p2["edge_count"], 1)
        # CLI command
        with tempfile.TemporaryDirectory() as tmp:
            nrv = os.path.join(tmp, "w.nrv")
            cap.save_nrv(nrv)
            code, out = self._run(["analyze", nrv, "--pins", "GP9", "--glitch-us", "2.5",
                                   "--edges", "--compact"])
            self.assertEqual(code, 0)
            self.assertTrue(out["ok"])
            self.assertEqual(out["data"]["pins"]["GP9"]["glitch_count"], 1)

    def test_edges_stream_and_rle(self):
        from hwnerve.analysis import edges_stream
        gp9 = [1, 1, 0, 0, 0, 1, 1, 1, 1]
        gp10 = [0, 0, 0, 1, 1, 1, 0, 0, 0]
        raw = bytes(gp9[i] | (gp10[i] << 1) for i in range(len(gp9)))
        cap = Capture(pins=[9, 10], sample_rate_hz=1_000_000, raw=raw, bytes_per_sample=1)
        ev = edges_stream(cap)
        self.assertEqual(ev["pins"], ["GP9", "GP10"])
        self.assertEqual(ev["bit_map"], {"GP9": 1, "GP10": 2})
        self.assertEqual(ev["initial_levels"], 1)
        self.assertEqual(ev["final_levels"], 1)
        self.assertEqual(ev["events"], [[2, 0], [1, 2], [2, 3], [1, 1]])
        self.assertEqual(ev["event_count"], 4)
        self.assertFalse(ev["truncated"])
        # window: samples 2..5
        sub = edges_stream(cap, from_us=2.0, to_us=6.0)
        self.assertEqual(sub["events"], [[1, 2], [2, 3]])
        self.assertEqual(sub["initial_levels"], 0)
        self.assertEqual(sub["final_levels"], 3)
        # truncation keeps count but caps list
        trunc = edges_stream(cap, max_edges=2)
        self.assertEqual(len(trunc["events"]), 2)
        self.assertEqual(trunc["event_count"], 4)
        self.assertTrue(trunc["truncated"])
        # per-pin RLE: [level, duration_samples]
        rle = edges_stream(cap, mode="rle")
        self.assertEqual(rle["pins_rle"]["GP9"]["runs"], [[1, 2], [0, 3], [1, 4]])
        self.assertEqual(rle["pins_rle"]["GP10"]["runs"], [[0, 3], [1, 3], [0, 3]])
        # CLI
        with tempfile.TemporaryDirectory() as tmp:
            nrv = os.path.join(tmp, "e.nrv")
            cap.save_nrv(nrv)
            code, out = self._run(["edges", nrv, "--pins", "GP9,GP10", "--compact"])
            self.assertEqual(code, 0)
            self.assertEqual(out["data"]["events"], [[2, 0], [1, 2], [2, 3], [1, 1]])
            code, out = self._run(["edges", nrv, "--mode", "rle", "--compact"])
            self.assertEqual(code, 0)
            self.assertEqual(out["data"]["pins_rle"]["GP9"]["runs"], [[1, 2], [0, 3], [1, 4]])

    def test_violation_context_snippets(self):
        scl, sda = i2c_wave([0xA0], nack_after=0)
        raw = bytes(scl[i] | (sda[i] << 1) for i in range(len(scl)))
        cap = Capture(pins=[2, 3], sample_rate_hz=1_000_000, raw=raw, bytes_per_sample=1)
        with tempfile.TemporaryDirectory() as tmp:
            nrv = os.path.join(tmp, "i2c.nrv")
            cap.save_nrv(nrv)
            code, out = self._run(["decode", nrv, "--protocol", "i2c",
                                   "--scl", "GP2", "--sda", "GP3",
                                   "--context-edges", "3", "--compact"])
            self.assertEqual(code, 0)
            viols = out["decoded"]["violations"]
            self.assertEqual([v["type"] for v in viols], ["address_nack"])
            ctx = viols[0]["context"]
            self.assertIsNotNone(ctx)
            self.assertLessEqual(len(ctx["edges"]), 6)
            self.assertGreater(len(ctx["edges"]), 0)
            self.assertEqual(set(ctx["initial_levels"]), {"GP2", "GP3"})
            self.assertLessEqual(ctx["from_us"], viols[0]["time_us"])
            self.assertGreaterEqual(ctx["to_us"], viols[0]["time_us"])
            # plan decode supports context_edges too (offline .nrv)
            plan = {
                "decode": {"protocol": "i2c", "scl": "GP2", "sda": "GP3",
                           "input": "i2c.nrv", "context_edges": 2},
                "expect": [],
            }
            res = execute_plan(plan, plan_path=os.path.join(tmp, "plan.yaml"), plan_dir=tmp)
            self.assertEqual(res["verdict"], "pass")
            self.assertIsNotNone(res["decoded"]["violations"][0]["context"])

    def test_violation_output_caps(self):
        from hwnerve.analysis import add_violation_context
        from hwnerve.decode import _DECODER_RUNNERS

        def many_violations(capture, spec):
            return {"protocol": "dummy",
                    "violations": [{"type": "v", "sample": i} for i in range(150)]}
        register_decoder("many_viol")(many_violations)
        cap = Capture(pins=[9], sample_rate_hz=1_000_000,
                      raw=bytes([0, 1] * 50), bytes_per_sample=1)
        res = decode_capture(cap, {"protocol": "many_viol"})
        self.assertEqual(res["violation_count"], 150)
        self.assertEqual(len(res["violations"]), 100)
        self.assertTrue(res["violations_truncated"])
        dec = {"protocol": "dummy", "pins": {"a": "GP9"},
               "violations": [{"type": "v", "sample": i} for i in range(40)]}
        add_violation_context(cap, dec, edges=1)
        self.assertEqual(sum(1 for v in dec["violations"] if "context" in v), 25)
        # sample_values is cached (used by analyze/decode/context)
        self.assertIs(cap.sample_values(), cap.sample_values())

    def test_plan_decoded_clean_checks_i2c_violations(self):
        dec = {"protocol": "i2c", "bytes": [0xA0], "framing_errors": 0,
               "parity_errors": 0, "violations": [{"type": "nack", "byte_index": 0}]}
        res = evaluate_check({"type": "decoded_clean"}, 0, capture=None, decodes=[dec],
                             device=None, signals={})
        self.assertFalse(res["pass"])
        self.assertEqual(res["actual"]["violation_count"], 1)

    def test_wire_planner_and_cli(self):
        from hwnerve.wiring import plan_wiring
        prof = load_profile()
        w = plan_wiring(protocol="i2c", profile=prof)
        self.assertEqual(w["pin_map"], {"SCL": "GP2", "SDA": "GP3"})
        self.assertEqual([s["pico_pin"] for s in w["steps"]], ["GND", "GP2", "GP3"])
        self.assertEqual(w["steps"][0]["dut_signal"], "GND")
        self.assertIn("共地", w["steps"][0]["instruction"])
        self.assertTrue(any("1.8" in x for x in w["warnings"]))
        self.assertEqual(w["verify"]["pins"], ["GP2", "GP3"])
        # explicit pin-map + auto assign remainder
        w2 = plan_wiring(protocol="spi", profile=prof, pin_map_text="SCK=GP6")
        self.assertEqual(w2["pin_map"]["SCK"], "GP6")
        self.assertEqual(w2["pin_map"]["MOSI"], "GP2")
        self.assertEqual(w2["pin_map"]["MISO"], "GP3")
        # omit signals
        w3 = plan_wiring(protocol="spi", profile=prof, omit="MISO,CS")
        self.assertEqual(set(w3["pin_map"]), {"SCK", "MOSI"})
        # uart observe vs bridge
        u1 = plan_wiring(protocol="uart", profile=prof)
        self.assertEqual(u1["pin_map"], {"DUT_TX": "GP2"})
        u2 = plan_wiring(protocol="uart", profile=prof, mode="bridge", port=1)
        self.assertEqual(u2["pin_map"], {"DUT_RX": "GP20", "DUT_TX": "GP21"})
        self.assertIn("UART1 TX", u2["steps"][1]["function"])
        # custom with output
        c = plan_wiring(protocol="custom", profile=prof,
                        raw_signals=["CLK:in", "RST:out"])
        self.assertEqual(c["pin_map"], {"CLK": "GP2", "RST": "GP3"})
        self.assertTrue(any("输出" in x for x in c["warnings"]))
        # errors: reserved pin, duplicate pin, unknown signal
        with self.assertRaises(Exception):
            plan_wiring(protocol="i2c", profile=prof, pin_map_text="SCL=GP18")
        with self.assertRaises(Exception):
            plan_wiring(protocol="i2c", profile=prof, pin_map_text="SCL=GP4,SDA=GP4")
        with self.assertRaises(Exception):
            plan_wiring(protocol="i2c", profile=prof, pin_map_text="NOPE=GP4")
        # profile pio_pins override
        custom_prof = json.loads(json.dumps(prof))
        custom_prof["pio_pins"] = [8, 9]
        w4 = plan_wiring(protocol="i2c", profile=custom_prof)
        self.assertEqual(w4["pin_map"], {"SCL": "GP8", "SDA": "GP9"})
        # CLI
        code, out = self._run(["wire", "--protocol", "i2c", "--compact"])
        self.assertEqual(code, 0)
        self.assertEqual(out["data"]["pin_map"], {"SCL": "GP2", "SDA": "GP3"})

    def test_libusb_backend_with_fake_pyusb(self):
        import types

        class FakeTimeout(Exception):
            pass

        class FakeDev:
            def __init__(self):
                self.bus = 1
                self.address = 2
                self.writes = []
                self.reads = []
                self.claimed = False
                self.read_result = b""
            def set_configuration(self):
                pass
            def is_kernel_driver_active(self, iface):
                return False
            def write(self, ep, data, timeout=None):
                n = min(2, len(data))  # exercise partial-write loop
                self.writes.append((ep, bytes(data[:n])))
                return n
            def read(self, ep, maxlen, timeout=None):
                self.reads.append((ep, maxlen, timeout))
                if isinstance(self.read_result, Exception):
                    raise self.read_result
                return self.read_result[:maxlen]

        fake_dev = FakeDev()
        fake_core = types.ModuleType("usb.core")
        fake_core.find = lambda **kw: [fake_dev]
        fake_core.USBTimeoutError = FakeTimeout
        fake_util = types.ModuleType("usb.util")
        fake_util.claim_interface = lambda dev, iface: setattr(dev, "claimed", True)
        fake_util.release_interface = lambda dev, iface: setattr(dev, "claimed", False)
        fake_util.dispose_resources = lambda dev: None
        fake_usb = types.ModuleType("usb")
        fake_usb.core = fake_core
        fake_usb.util = fake_util
        import sys
        saved = {k: sys.modules.get(k) for k in ("usb", "usb.core", "usb.util")}
        sys.modules["usb"] = fake_usb
        sys.modules["usb.core"] = fake_core
        sys.modules["usb.util"] = fake_util
        try:
            client = LibusbClient()
            self.assertTrue(fake_dev.claimed)
            client.write(0x01, b"abcdef")
            self.assertEqual(b"".join(d for ep, d in fake_dev.writes if ep == 0x01), b"abcdef")
            fake_dev.read_result = b"\xA5\x5A"
            self.assertEqual(client.read_some(0x81, 4096, 20), b"\xA5\x5A")
            fake_dev.read_result = FakeTimeout("timeout")
            self.assertEqual(client.read_some(0x81, 4096, 20), b"")
            client.close()
            self.assertFalse(fake_dev.claimed)
        finally:
            for k, v in saved.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v


class TestUartMonitorOffline(unittest.TestCase):
    def _run(self, argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(argv)
        return code, json.loads(buf.getvalue())

    def test_default_paths(self):
        from hwnerve.uart_monitor import default_log_path, default_status_path
        self.assertEqual(default_log_path(0), "uart0.log")
        self.assertEqual(default_log_path(1), "uart1.log")
        self.assertTrue(default_status_path(0).endswith("uart0.monitor.json"))
        self.assertTrue(default_status_path(1).endswith("uart1.monitor.json"))

    def test_monitor_requires_baud(self):
        code, res = self._run(["uart", "monitor", "--port", "0"])
        self.assertEqual(code, 2)
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "EINVAL")

    def test_monitor_status_idle(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = os.getcwd()
            try:
                os.chdir(tmp)
                code, res = self._run(["uart", "monitor-status", "--port", "0"])
            finally:
                os.chdir(old)
        self.assertEqual(code, 0)
        self.assertTrue(res["ok"])
        self.assertFalse(res["data"]["running"])
        self.assertFalse(res["data"]["stale"])

    def test_monitor_clear_when_idle(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = os.getcwd()
            try:
                os.chdir(tmp)
                code, res = self._run(["uart", "monitor-clear", "--port", "0"])
            finally:
                os.chdir(old)
        self.assertEqual(code, 2)
        self.assertEqual(res["error"]["code"], "ENOENT")

    def test_uart_read_rejected_while_monitor_status_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = os.getcwd()
            try:
                os.chdir(tmp)
                status = {
                    "port": 0,
                    "pid": os.getpid(),
                    "log_path": os.path.join(tmp, "uart0.log"),
                    "control_host": "127.0.0.1",
                    "control_port": 1,
                }
                with open("uart0.monitor.json", "w", encoding="utf-8") as fh:
                    json.dump(status, fh)
                code, res = self._run(["uart", "read", "--port", "0", "--baud", "115200"])
            finally:
                os.chdir(old)
        self.assertEqual(code, 2)
        self.assertEqual(res["error"]["code"], "EBUSY")
        self.assertIn("stale", res["error"]["message"])

    def test_dead_pid_is_stale(self):
        from hwnerve.uart_monitor import inspect_monitor
        with tempfile.TemporaryDirectory() as tmp:
            old = os.getcwd()
            try:
                os.chdir(tmp)
                status = {"port": 0, "pid": 999999, "control_port": 1}
                with open("uart0.monitor.json", "w", encoding="utf-8") as fh:
                    json.dump(status, fh)
                info = inspect_monitor(0)
            finally:
                os.chdir(old)
        self.assertFalse(info["running"])
        self.assertTrue(info["stale"])

    def test_corrupt_status_is_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = os.getcwd()
            try:
                os.chdir(tmp)
                with open("uart0.monitor.json", "w", encoding="utf-8") as fh:
                    fh.write("{not-json")
                code, res = self._run(["uart", "monitor-status", "--port", "0"])
            finally:
                os.chdir(old)
        self.assertEqual(code, 0)
        self.assertTrue(res["data"]["stale"])
        self.assertFalse(res["data"]["running"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
