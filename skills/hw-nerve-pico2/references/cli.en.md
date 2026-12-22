# HW Nerve CLI reference

English | [中文](cli.md)

Entry: `python "<skill_dir>/scripts/hw_nerve_cli.py" [global options] <command> [options]`. `<skill_dir>` is the absolute path of the directory that contains this Skill's `SKILL.md`. Claude Code, Cursor, and Codex must all replace it before running. When running manually from the repo, you can use `skills/hw-nerve-pico2/scripts/hw_nerve_cli.py`.

## Global conventions

- Every command prints exactly one JSON document on stdout; logs / `--debug` tracebacks go to stderr.
- Global options: `--compact` (single-line JSON, allowed anywhere), `--debug`, `--version`, `--config FILE.json` (hardware profile, allowed anywhere; `HW_NERVE_PROFILE` can also be set).
- USB backend: Windows automatically uses the built-in WinUSB backend; Linux/macOS uses pyusb (libusb, `pip install pyusb`); `HW_NERVE_USB_BACKEND=winusb|libusb` can force a backend, and `HW_NERVE_USB_SERIAL=<serial>` can select among multiple devices.
- Decode protocol lists are generated dynamically from the decoder registry; expectation types are generated dynamically from the expectation registry (see [extending.en.md](extending.en.md) for how to extend them).
- Exit codes: `0` = `ok:true` and `verdict:"pass"`; `1` = `ok:true` and `verdict:"fail"`; `2` = `ok:false` (error).
- Success structure:

```json
{
  "ok": true,
  "verdict": "pass | fail",
  "command": "capture",
  "checks": [{"name": "...", "pass": true, "expected": ..., "actual": ..., "message": "..."}],
  "decoded": null,
  "artifacts": ["path.nrv"],
  "data": {}
}
```

- Error structure:

```json
{
  "ok": false,
  "verdict": "error",
  "command": "scan",
  "error": {"code": "ENODEV", "message": "...", "details": {}},
  "checks": [],
  "decoded": null,
  "artifacts": []
}
```

- Error codes: protocol status codes `EINVAL` `EBUSY` `ENOTENABLED` `EUNSUPPORTED` `EOVERFLOW` `ETIMEDOUT` `ECRC` `EVER` `EAGAIN` `EIO` `EPERM`; CLI-layer codes `ENODEV` `ENOENT` `EDECODE` `ENODATA` `EPROTOCOL` `EINTERNAL`.
- Pin syntax: `GP19` / `19` / `GPIO19`; multiple pins are comma-separated.
- Rate syntax: `1000000` / `500k` / `10M`. Duration syntax (`--pattern`/`duration`): `120ms` / `200us` / `1s`.

## `scan`

Discover the device and handshake (`HELLO` + `GET_BOARD` + `GET_STATUS`), and list CDC serial ports.

```bash
python "<skill_dir>/scripts/hw_nerve_cli.py" scan
```

`data`: `{found, interface, device:{proto_ver, max_payload, board_id, board, fw_version, fw_version_str, status:{flags, armed, capturing, playing, free_pio_sm, cap_buffer_used}}, uart_ports:[...]}`.

## `status`

Read `GET_STATUS`, `GET_COUNTERS`, and `GET_PIN_STATE`.

```bash
python "<skill_dir>/scripts/hw_nerve_cli.py" status
```

`data`: `{device, status, counters:{crc_errors, resyncs, samples_dropped, usb_overflows, last_error, last_error_name}, pins:{levels, claimed_mask, levels_by_pin, claimed_pins}, uart_ports}`.

## `wire`

Pre-debug wiring guide: generate the DUT ↔ Pico 2 pin assignment and step-by-step wiring instructions (does not access the device; planning only):

```bash
python "<skill_dir>/scripts/hw_nerve_cli.py" wire --protocol i2c
python "<skill_dir>/scripts/hw_nerve_cli.py" wire --protocol spi --omit MISO,CS
python "<skill_dir>/scripts/hw_nerve_cli.py" wire --protocol uart --mode bridge --port 0
python "<skill_dir>/scripts/hw_nerve_cli.py" wire --protocol custom --signal CLK:in --signal DATA:in
python "<skill_dir>/scripts/hw_nerve_cli.py" wire --protocol i2c --pin-map "SCL=GP4,SDA=GP5"
```

| Argument | Description |
|---|---|
| `--protocol` | `i2c` / `spi` / `uart` / `onewire` / `custom` |
| `--mode` | UART only: `observe` (default, listen to DUT TX) / `bridge` (probe UART pass-through TX/RX) |
| `--port` | `uart bridge` uses port 0/1 (default 0) |
| `--signal NAME[:in\|out\|bidir]` | `custom` signal list, repeatable |
| `--omit` | Signal names to omit, comma-separated (for example `MISO,CS`) |
| `--pin-map NAME=GPx,...` | Assign some or all pins; unspecified pins are auto-assigned from profile `pio_pins` |

`data`: `{protocol, mode, pin_map:{signal:GPn}, steps:[{step, dut_signal, pico_pin, function, direction, instruction, note}], warnings:[...], verify:{pins, rate, window_ms, in_mode, expect, command}}`.  
Pin assignment automatically avoids profile UART/ADC/debug pins. Duplicate pins, unknown signals, and occupying reserved pins return `EINVAL`.

AI behavior requirement: send `steps` to the user one at a time, wait for confirmation of each connection, then continue. After wiring, self-check with `verify.command`. Details are in [wiring.en.md](wiring.en.md).

Agent conventions before a formal test (the commands themselves are unchanged):

1. During wiring, confirm whether the DUT has reset and whether it prints on UART. The RST pin is specified by the user, and `wire` must include the user-confirmed `--pin-map`. Logs use UART0 CDC (GP18/GP19). Ask for the baud rate every time.
2. Before each formal test round, ask whether to reset. If the user agrees, run `drive level --pin <RST> --level low --hold-ms 100`. `scan` / `status` / wiring self-check / `uart monitor*` / the reset pulse itself do not trigger reset.
3. When the DUT prints on UART, first run `uart monitor` in the background; logs go to `uart0.log` or `uart1.log`. Each round: if reset, immediately `uart monitor-clear` after reset; if not resetting, still clear at the start of the round. During monitoring, read the log file and do not `uart read` that port. While monitoring is running, `uart send` is forwarded by the monitor process. After `uart monitor` starts it occupies only CDC and can run in parallel with one Vendor command.
4. During analysis, compare this round's log file with `verdict` / `checks[]` / waveform decode results. `run` does not reset automatically and does not collect logs automatically. A small number of boot bytes between reset and clear will be cleared.
5. For any UART, if TX/RX data is normal, do not capture waveforms for timing/level. Normal means the CLI succeeded and the content matches this session's expectation. For a CDC port, if monitor logs and `uart send` are normal, do not capture the corresponding pins. An observe port still does a short capture and decode; after a normal result, do not lengthen the window for a finer capture. Capture only when the CLI fails, there is no data, garbage, missing boot logs, unexpected reply, or obvious byte loss. Run `uart monitor-stop` before capturing CDC-corresponding pins.

## `capture`

```bash
python "<skill_dir>/scripts/hw_nerve_cli.py" capture --pins GP19 --rate 10M --window-ms 10 \
  [--trigger falling] [--trigger-pin GP19] [--pretrigger-us 300] \
  [--timeout-ms 3000] [--in-mode hiz|up|down] [--keep-pins] \
  [--save cap.nrv] [--vcd cap.vcd] [--csv cap.csv] \
  [--protocol uart --baud 115200 [--data-bits 8] [--parity none] [--stop-bits 1] [--pin GP19]]
```

Agent convention: GP19 above is only a syntax example. For CDC UART, do not `capture` the corresponding pins when `uart send/read` is normal; capture only when abnormal. An observe UART still does a short capture and decode first.

| Argument | Description |
|---|---|
| `--pins` | Capture pins (window-aligned: `base=pins[0]`, `width=pins[-1]-base+1`, `ceil(width/8)` bytes per sample) |
| `--rate` | Sample rate in Hz (1 kS/s – 75 MS/s; the device fills in the actual sample rate) |
| `--window-ms` / `--window-us` | Capture window; `--duration-ms` / `--duration-us` are aliases |
| `--trigger` | `none` (default) / `rising` / `falling` / `either` |
| `--trigger-pin` | Trigger pin, must be inside `--pins`; single-pin capture defaults to that pin |
| `--pretrigger-us` / `--pretrigger-ms` | Duration retained before the trigger |
| `--timeout-ms` | Overall timeout; default ≈ `max(2500 ms, pretrigger + window + 2000 ms)`. Missing trigger returns `ETIMEDOUT` |
| `--in-mode` | Input electrical mode: `hiz` (default) / `up` / `down` |
| `--keep-pins` | Do not release pins afterwards (released by default) |
| `--analyze` | Attach waveform-level analysis in `data.analysis` (same as the `analyze` command) |
| `--context-edges N` | Used with `--protocol`: attach ±N edge snippets to decode violations |
| `--save/--vcd/--csv` | Artifact files |
| `--protocol ...` | If provided, decode this capture immediately and put the result in top-level `decoded` (arguments same as `decode`) |

`data`: `{device, capture:{pins, base, width, bytes_per_sample, sample_rate_hz, requested_rate_hz, sample_count, duration_ms, trigger, trigger_event, stream_end, timed_out, errors, elapsed_ms}, decode_spec}`.

`trigger_event = {type:"trigger", pin, pin_name, sample_index, time_us}`; `stream_end = {status, status_name, total_samples, dropped_total}`.

## `analyze`

Waveform-level analysis of `.nrv`, giving the AI direct evidence for timing/level faults (no need to parse raw samples):

```bash
python "<skill_dir>/scripts/hw_nerve_cli.py" analyze cap.nrv \
  [--pins GP2,GP3] [--window-ms FROM TO | --window-us FROM TO] \
  [--glitch-us 0.5] [--edges] [--max-edges 200]
```

`data` structure:

```json
{
  "sample_rate_hz": 10000000,
  "sample_count": 100000,
  "duration_ms": 10.0,
  "window": {"from_sample": 0, "to_sample": 100000, "from_us": 0.0, "to_us": 10000.0},
  "glitch_threshold_us": 0.5,
  "pins": {
    "GP2": {
      "initial_level": 1, "final_level": 1,
      "edge_count": 42, "rising_edges": 21, "falling_edges": 21,
      "first_edge_us": 1.2, "last_edge_us": 9980.1,
      "high_us": 4812.3, "low_us": 5187.7, "duty_high": 0.4812,
      "high_pulse_us": {"min": 0.1, "mean": 2.3, "max": 5.0, "count": 21},
      "low_pulse_us": {"min": 0.1, "mean": 2.1, "max": 4.9, "count": 21},
      "shortest_pulses": [{"level": 1, "width_us": 0.1, "sample": 1234, "time_us": 123.4}],
      "longest_pulses": [...],
      "glitch_count": 1, "glitches": [{"level": 1, "width_us": 0.1, "sample": 1234, "time_us": 123.4}],
      "edges": [{"sample": 12, "time_us": 1.2, "dir": "falling", "level": 0}]   // printed only with --edges
    }
  }
}
```

- `--glitch-us`: pulses whose width is ≤ the threshold count as glitches (not counted by default).
- `--window-ms/--window-us`: analyze only the specified time window (relative to capture start), useful for zooming into an abnormal timing segment.
- Each pin reports min/mean/max pulse width, shortest/longest pulses, and exact sample/time positions, which can locate stuck levels, abnormally narrow pulses, and period/duty-cycle drift.
- Note: sampling is digital 0/1 (threshold decision) and cannot show analog rise-edge slope or exact voltage. Use `voltage` (GP26–28/ADC) to measure actual voltage.

## `edges`

Compact multi-pin edge stream / RLE encoding (lossless digital-sample representation; size grows only with transitions, usually hundreds of times smaller than raw samples):

```bash
python "<skill_dir>/scripts/hw_nerve_cli.py" edges cap.nrv \
  [--pins GP2,GP3] [--mode events|rle] \
  [--window-ms FROM TO | --window-us FROM TO] [--max-edges 2000]
```

**`events` mode (default)**: unified multi-pin delta edge stream

```json
{
  "mode": "events",
  "sample_rate_hz": 10000000,
  "sample_count": 100000,
  "duration_us": 10000.0,
  "pins": ["GP2", "GP3"],
  "bit_map": {"GP2": 1, "GP3": 2},
  "window": {"from_sample": 0, "to_sample": 100000, "from_us": 0.0, "to_us": 10000.0},
  "encoding": "events: [delta_samples, levels_mask]; bit k = pins[k]",
  "initial_levels": 3,
  "events": [[12, 2], [8, 3], [2, 1]],
  "event_count": 3,
  "final_levels": 1,
  "truncated": false
}
```

- Each event is `[delta_samples, levels_mask]`: the first delta is relative to the window start, later ones are relative to the previous event; bit k of `levels_mask` corresponds to `pins[k]` (`bit_map` gives the mapping).
- Absolute sample = `window.from_sample + accumulated delta_samples`; time in µs = absolute sample / `sample_rate_hz` × 1e6.
- `initial_levels` + `events` alone can losslessly reconstruct every sample of every pin in the window.

**`rle` mode**: per-pin `[level, duration_samples]`

```json
{
  "mode": "rle",
  "pins": ["GP2", "GP3"],
  "pins_rle": {
    "GP2": {
      "initial_level": 1, "final_level": 1,
      "runs": [[1, 5], [0, 2], [1, 2]],
      "run_count": 3, "truncated": false
    }
  },
  "truncated": false
}
```

- Each `[level, duration_samples]` in `runs` is how many samples that level lasted (integer, lossless).
- `--max-edges`: in events mode, limit the number of output events; in rle mode, limit the number of runs per pin. `event_count` / `run_count` always give the true totals; if truncated, `truncated: true`.

## `decode`

Offline decode of `.nrv`:

```bash
python "<skill_dir>/scripts/hw_nerve_cli.py" decode cap.nrv --protocol uart --baud 115200 \
  [--pin GP19] [--context-edges 4] [--vcd out.vcd] [--csv out.csv] [--out decoded.json]
```

- `--context-edges N`: attach a `context` field to each `violation` that has a `sample` position — a small snippet of up to N edges before and after the target sample (including `from/to_sample`, `from/to_us`, `initial_levels`, `edges:[{sample,time_us,pin,level}]`), so the AI can see what happened near the abnormal edge without pulling the whole raw waveform. To keep output size bounded, context is attached to at most the first 25 violations; the `violations` list keeps at most 100 entries, and the full count is in `violation_count` (`violations_truncated: true` when truncated).

If the capture window has only one pin, `--pin` can be omitted. Protocol-specific arguments:

- **uart**: `--pin`, `--baud`, `--data-bits 5..8`, `--parity none|even|odd`, `--stop-bits 1|2`
- **spi**: `--sclk`, `--mosi`, `--miso` (at least one data pin), `--cs` (optional), `--cs-active 0|1`, `--cpol 0|1`, `--cpha 0|1`, `--bit-order msb|lsb`, `--word-size N`
- **i2c**: `--scl`, `--sda`
- **onewire**: `--pin`

`decoded` fields:

- uart: `{protocol:"uart", pin, baud, data_bits, parity, stop_bits, samples_per_bit, bytes:[int], length, hex, text, start_samples, start_times_us, framing_errors, parity_errors, violations:[{type:"framing_error"|"parity_error"|"truncated_frame", sample, time_us, byte?, parity_bit?, stage?}], bus:{initial_level, final_level, idle_at_start, idle_at_end}, timing:{baud, bit_us, samples_per_bit, frame_bits, start_count, start_gap_us:{min,mean,max,count}}}`
- spi: `{protocol:"spi", cpol, cpha, bit_order, word_size, transactions:[{index, start_sample, start_us, end_sample, end_us, duration_us, mosi:[int], miso:[int], mosi_hex, miso_hex, bits, partial_*}], timing:{sclk_period_us, sclk_frequency_hz, sclk_high_us, sclk_low_us, cs_setup_us, cs_hold_us each with min/mean/max/count}, violations:[{type:"partial_word"|"transaction_without_clock", transaction, bits?, sample, time_us}]}` (for a single transaction, top-level also gives `mosi/miso/mosi_hex/miso_hex/length`)
- i2c: `{protocol:"i2c", transactions:[{index, start_sample, start_us, end_sample, end_us, duration_us, closed, stop_sample, repeated_start, address, address_hex, rw, bytes:[{value,hex,ack,bits,ack_bit,sample,time_us,ack_sample,ack_time_us}], data, data_hex, acks, scl_high_us, scl_low_us, scl_cycles, incomplete_bits}], events:[...including time_us], bus:{initial_levels, final_levels, idle_at_start, idle_at_end, start_count, repeated_start_count, stop_count}, timing:{scl_high_us, scl_low_us, scl_frequency_hz, sda_setup_us, sda_hold_us each with min/mean/max/count}, violations:[{type:"nack"|"address_nack"|"incomplete_byte"|"no_stop_in_capture", transaction, byte_index?, bits?, value?, sample, time_us}]}`
- onewire: `{protocol:"onewire", resets, presence, bits, bytes:[{value,hex,bits,incomplete}], slots:[{type:"reset"|"bit", start_sample, duration_us, time_us, bit?, presence?}], bus:{initial_level, final_level, idle_at_start, idle_at_end}, timing:{reset_us, presence_us, low_pulse_us, bit1_low_us, bit0_low_us}, violations:[{type:"no_presence"|"incomplete_byte", sample, time_us, ...}]}` (0/1 is decided from low-pulse width; read/write is not distinguished)

`.nrv` file format: `b"NRV1"` + `u32 LE header length` + UTF-8 JSON header (board, firmware, pin window, sample rate, trigger config/event, `stream_end`, events, `uart_logs`, `supplementary`) + raw sample bytes (little-endian bitmap).

## `drive`

```bash
# Single-pin level: pull GP6 low for 120 ms, then auto-release (and disarm)
python "<skill_dir>/scripts/hw_nerve_cli.py" drive level --pin GP6 --level low --hold-ms 120 \
  [--mode strong|weak|od] [--stay] [--max-ms 10000]

# Arbitrary output waveform (PIO + DMA record sequence)
python "<skill_dir>/scripts/hw_nerve_cli.py" drive play --pins GP6 --pattern "0@120ms,1@10ms,0@10ms" \
  [--mode strong|weak|od] [--stay] [--max-ms 5000] [--timeout-ms 3000]

python "<skill_dir>/scripts/hw_nerve_cli.py" drive play --pins GP6,GP7 \
  --records '[{"levels":{"GP6":1,"GP7":0},"duration":"5ms"},{"levels":{"GP6":0,"GP7":1},"duration_ms":2}]'
python "<skill_dir>/scripts/hw_nerve_cli.py" drive play --pins GP6,GP7 --records @pattern.json

# Stop output, disarm, release pins
python "<skill_dir>/scripts/hw_nerve_cli.py" drive release [--pin GP6]
```

- Modes: `strong` = strong push-pull 12 mA (default), `weak` = weak push-pull 2 mA, `od` = open-drain (write 1 = release, write 0 = pull low, no internal pull-up).
- `drive level` returns `data:{pins, requested_levels, observed_levels, held_ms, released}`, plus a `readback` check that verifies the read-back level.
- `drive play` records: `pins_levels` bitmap (bit k = pin `base+k`, unused bits must be 0) and `duration` (→ 150 MHz ticks, 1 tick ≈ 6.67 ns, each record ≤ 2³²−1 ticks). `--pattern` shorthand: single pin `level@duration`, multiple pins `bitmap@duration` (for example `0x1@5ms`).
- Safety cap: if `--hold-ms` / total pattern duration exceeds `--max-ms`, the command returns `EINVAL`; defaults are 10 s for level and 5 s for play. Playback waits for `EVT_PLAY_DONE`; timeout returns `ETIMEDOUT`.
- `data` (play): `{pins, records, duration_ms, play_done, elapsed_ms, released, total_duration_ms}`.

## `uart`

UART0 default pins GP18(TX)/GP19(RX), UART1 default GP20(TX)/GP21(RX); `--tx-pin/--rx-pin` can override. Pins must be crossed: probe TX ↔ target RX, common ground.

```bash
# Pass-through send
python "<skill_dir>/scripts/hw_nerve_cli.py" uart send --port 0 --baud 115200 \
  (--data "AT" [--newline crlf|lf|cr|none] | --hex "41 54") [--keep] [--timeout-ms 1000]

# Pass-through read (until overall timeout, idle timeout, or --max-bytes)
# Do not use this command while monitoring is running; read the log file instead
python "<skill_dir>/scripts/hw_nerve_cli.py" uart read --port 0 --baud 115200 \
  [--timeout-ms 1000] [--idle-ms 100] [--max-bytes 4096] [--keep]

# Continuous monitor: stays in the foreground; the Agent should run it in the background
python "<skill_dir>/scripts/hw_nerve_cli.py" uart monitor --port 0 --baud 115200 \
  [--out uart0.log] [--tx-pin GP18] [--rx-pin GP19] [--com /dev/ttyACM0]
python "<skill_dir>/scripts/hw_nerve_cli.py" uart monitor-status --port 0
python "<skill_dir>/scripts/hw_nerve_cli.py" uart monitor-clear --port 0
python "<skill_dir>/scripts/hw_nerve_cli.py" uart monitor-stop --port 0

# PIO-sample the UART TX line and decode (one command captures + decodes)
# Do not use this command to capture waveforms again when CDC TX/RX is normal; use it only for a short observe capture or CDC fault investigation
python "<skill_dir>/scripts/hw_nerve_cli.py" uart capture --pin GP19 --baud 115200 \
  [--rate 10M] [--pre-ms 0.3] [--window-ms 10] [--trigger falling|none|rising|either] \
  [--data-bits 8] [--parity none] [--stop-bits 1] \
  [--save cap.nrv] [--vcd cap.vcd] [--csv cap.csv] [--timeout-ms 3000]
```

- Common `uart send/read` arguments: `--data-bits 5..8`, `--parity none|even|odd`, `--stop-bits 1|2`, `--tx-pin`, `--rx-pin`, `--com` (manually specify the CDC serial port and skip auto-discovery), `--keep`.
- `uart send` `data` includes `port, com, uart:{port,tx_pin,rx_pin,actual_baud,baud,data_bits,parity,stop_bits}, bytes_sent, hex, text, kept`, plus a `write_complete` check. While monitoring is running, it also returns `via_monitor` and `log_path`, and reuses the baud and frame format from monitor start. If this call's `--baud` / `--data-bits` / `--parity` / `--stop-bits` / `--tx-pin` / `--rx-pin` does not match the monitor state, the command returns `EINVAL`.
- `uart read` `data` includes `port, com, uart, bytes_received, bytes:[int], hex, text, kept, truncated`. If monitoring is running on that port, the command returns `EBUSY`.
- `uart monitor` configures UART, opens CDC, releases Vendor, appends received raw bytes to the log file, and flushes immediately. Default logs are `uart0.log` / `uart1.log` in the current directory; status files are `uart0.monitor.json` / `uart1.monitor.json`. After a successful start, JSON is printed only when monitoring stops. Starting the same port again, or finding leftover state, returns `EBUSY`.
- `uart monitor-status` `data` includes `running`, `stale`, `log_path`, `log_size`.
- `uart monitor-clear` empties the log file and discards CDC data that has not yet been written.
- `uart monitor-stop` stops monitoring and releases UART pins; if the previous process exited abnormally and left leftover state, it also tries to clean that up.
- `uart capture` `decoded` is the UART decode result; default `rate` is `max(1M, min(10M, 20×baud))` (the actual sample rate is filled in by the device).
- Requires `pyserial` (missing / not installed returns `EUNSUPPORTED` / `ENODEV`).

## `voltage`

```bash
python "<skill_dir>/scripts/hw_nerve_cli.py" voltage --ch 0 [--samples 8] [--interval-us 100] \
  [--min-v 3.0] [--max-v 3.6] [--keep]
```

- Under the default profile, `ch 0..2` map to GP26/27/28 (ADC0/1/2); the actual mapping comes from profile `adc_pins`. 12-bit; the reference voltage is filled in by the device (typically 3300 mV).
- Returns `data:{channel, pin, vref_mv, n, raw:[...], mv:[...], volts:[...], mean_v, min_v, max_v}`.
- If `--min-v/--max-v` is provided, a `voltage_range` check is added (judged by `mean_v`).
- ADC pins are released afterwards by default; switching noise can affect readings while digital outputs are also active.

## `run`

```bash
python "<skill_dir>/scripts/hw_nerve_cli.py" run plan.yaml [--save out.nrv] [--vcd out.vcd] [--csv out.csv]
```

Plans support `.yaml` (built-in YAML subset parser, PyYAML not required) or `.json`.

### Plan structure

| Field | Description |
|---|---|
| `name` | Plan name (optional) |
| `target` | Optional: `{board: pico2 | board_id: 1, fw_version: "1.0.0"}`; generates `target_board` / `target_fw_version` checks |
| `signals` | Optional: `[{name, pin}]` or `{name: pin}` mapping; later pin fields can reference the names |
| `capture` | Capture config: `pins`, `rate_hz` (or `rate`), `window_ms`/`window_us`/`max_duration_us`/`duration_*`, `trigger` (string or `{type, pin, pretrigger_us|pretrigger_ms}`), `trigger_pin`, `pretrigger_us/ms`, `timeout_ms`, `in_mode`, `release`, `save` |
| `decode` | Single mapping or list: `{protocol, pin/..., input?, context_edges?}`; without `capture`, `input` points to a `.nrv` for offline decode (relative to the plan file directory); `context_edges: N` attaches ±N edge snippets to violations |
| `expect` | Expectation list (or a single mapping) |
| `artifacts` | Optional: `{nrv: path, vcd: path, csv: path}` (relative to the plan file directory; CLI arguments take priority) |

### Expectation types (`expect[]`)

Each expectation can have `name` (default `<type>[<index>]`); decode-related expectations can select with `decode: <index>` or `protocol: <protocol>` (omit when there is only one decode).

| type | Arguments | Verdict |
|---|---|---|
| `no_overflow` | — | `stream_end.status == OK`, `dropped_total == 0`, and received sample count equals `total_samples` |
| `trigger_seen` | — | `EVT_TRIGGER` was received |
| `decoded_contains` | `text` or `hex`, optional `case_insensitive` | Decode result contains the target text/bytes |
| `decoded_equals` | `text` or `hex` | Decode bytes are exactly equal |
| `decoded_regex` | `pattern`, optional `case_insensitive` | Regex search on decoded text |
| `decoded_length` | `equals` / `min` / `max` | Decoded byte count meets the condition |
| `decoded_clean` (alias `no_framing_errors`) | — | `framing_errors == 0`, `parity_errors == 0`, and `violations` is empty (I2C NACK / incomplete byte / missing STOP, etc.) |
| `pin_edges` | `pin`, `edge: any|rising|falling`, `equals`/`min`/`max` (default `min: 1`) | Edge count meets the condition |
| `pin_level` (alias `signal_level`) | `pin`, `level: high|low|1|0`, `at: start|end|trigger|<sample index>` | Level at the specified sample equals the expectation |
| `pin_pulse` | `pin`, `level`, `min_us`/`max_us` or `min_ms`/`max_ms` | At least one pulse of that level has a width in range |
| `voltage_between` | `ch`, `min_v` and/or `max_v`, optional `samples`, `interval_us` | ADC mean is in range (needs the device) |

### `run` output

- `checks`: target checks + all expectation checks.
- `decoded`: object for a single decode, array for multiple decodes, `null` when there is no decode.
- `data`: `{plan, plan_path, device, capture, decode_count, expectation_count}`.
- `verdict`: `pass` if every check passed, otherwise `fail`.

## Hardware profile (`--config` / `HW_NERVE_PROFILE`)

Used to override defaults for other probe boards / wiring; JSON is deep-merged with defaults (unspecified fields keep defaults). Template: `templates/profile.json`.

```json
{
  "name": "custom-probe",
  "gpio_count": 32,
  "adc_pins": [26, 27, 28],
  "uart_defaults": {
    "0": {"tx": 18, "rx": 19},
    "1": {"tx": 20, "rx": 21}
  },
  "drive": {"max_level_ms": 10000, "max_play_ms": 5000, "max_records": 100000},
  "capture": {
    "default_in_mode": "hiz",
    "trigger_timeout_margin_ms": 2000,
    "min_timeout_ms": 2500
  },
  "defaults": {
    "uart_capture_rate_factor": 20,
    "uart_capture_rate_min": 1000000,
    "uart_capture_rate_max": 10000000
  }
}
```

| Field | Role |
|---|---|
| `gpio_count` | Upper limit of usable GPIOs (1..32); operating an out-of-range pin returns `EINVAL` |
| `adc_pins` | ADC channel → pin mapping (`--ch 0` maps to `adc_pins[0]`) |
| `uart_defaults` | Default UART TX/RX pins (`uart` commands use these when `--tx-pin/--rx-pin` is omitted) |
| `drive.*` | Safety caps for `drive level/play`: hold milliseconds, total duration milliseconds, max record count (`--max-ms` can explicitly override the first two) |
| `capture.*` | Default input mode and capture-timeout calculation parameters |
| `defaults.*` | `uart capture` automatic sample rate (≈ `baud × factor`, clamped to min..max) |
