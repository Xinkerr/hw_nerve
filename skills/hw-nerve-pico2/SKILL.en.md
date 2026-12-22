---
name: hw-nerve-pico2
description: Use HW Nerve (Pico 2 USB hardware probe) for embedded black-box debugging: scan the device, capture digital waveforms, decode UART/SPI/I2C/1-Wire on the PC, drive levels or arbitrary timing (button/reset/protocol stimulus), UART CDC bridge TX/RX, ADC voltage measurement, and run plan.yaml test plans that emit JSON + verdict. Use when the user needs to capture or decode hardware signals, verify timing/boot logs, simulate a button or reset, read voltage, or run a capture-decode-verdict-retry loop.
allowed-tools: Bash(python *hw_nerve_cli.py *)
---

# HW Nerve — hardware nerve-ending debug Skill

English | [中文](SKILL.md)

HW Nerve is a USB probe driven by a PC / AI Agent: **see** (digital sampling + PC-side protocol decode), **act** (GPIO / PIO waveform output), **measure** (ADC voltage), and **talk** (2 UART bridges).

This Skill ships a self-contained Python CLI (`scripts/hw_nerve_cli.py`; Windows needs no third-party packages, Linux/macOS USB transport needs `pyusb`, and `uart send/read/monitor` needs `pyserial`). **The Agent calls this CLI only through Bash and does not parse raw sample data.** The Agent may read UART log files as text.

## Step 1: wiring guide (required, before any capture/output)

Before the first `capture` / `uart` / `drive` / `voltage`, finish the **DUT ↔ Pico 2 wiring guide**. The default and recommended method: **the AI assigns pins and tells the user, one wire at a time, which Pico 2 pin each DUT signal goes to, waiting for confirmation after every step.**

Flow:

1. **Confirm DUT signal information** (infer from the user description first; ask if unsure): signal name and meaning (SCL/SDA, TX/RX, SCK/MOSI/MISO/CS), direction, logic level (1.8/2.5/3.3/5V), open-drain / pull-up needs, and whether the probe only listens or must drive. Also confirm two things: whether the DUT has a **reset** pin, and whether the DUT **prints on UART**. If reset exists, ask the user which Pico pin it connects to; there is no default pin. If UART logs exist, logs use Pico 2 UART CDC, default UART0: DUT_RX ← GP18, DUT_TX → GP19, and ask for this session's baud rate. If there is no reset or no UART, confirm with the user before skipping that step.
2. **Generate the wiring plan**: call `wire` to get the pin map and step-by-step wiring instructions (UART/ADC/debug pins are avoided automatically; custom `--pin-map` can lock pins). If reset exists, include `RST:out` in the plan. If UART logs exist, add a separate UART0 bridge wiring plan and do not occupy the user-specified reset pin:
   ```bash
   python "<skill_dir>/scripts/hw_nerve_cli.py" wire --protocol i2c
   python "<skill_dir>/scripts/hw_nerve_cli.py" wire --protocol custom --signal SCL:in --signal SDA:in --signal RST:out --pin-map "RST=<user-specified GPn>"
   python "<skill_dir>/scripts/hw_nerve_cli.py" wire --protocol uart --mode bridge --port 0
   ```
   (`--protocol uart` can add `--mode bridge` for UART pass-through; `spi` / `onewire` / `custom --signal CLK:in --signal DATA:in`)
3. **Guide wiring one step at a time**: send the returned `steps` **one at a time** (GND first, then each signal), stating "DUT X → Pico 2 GPn, function/direction, notes". **Stop after each step and wait for the user to confirm / say it is connected.** Do not dump the whole table and start capture immediately. Example wording:
   > Step 1: Connect the DUT GND to Pico 2 GND (common ground is required). Tell me when it is connected.
   > Step 2: Connect the DUT SCL to Pico 2 GP2 (PIO high-Z listen; I2C needs an external pull-up). Tell me when it is connected, then we will do the next wire.
4. **Follow the user's actual wiring**: if the user used a different pin or skipped a wire, update later command arguments (`--pins` / `--scl --sda` / `--tx-pin --rx-pin`) or rerun `wire --pin-map "SCL=GP4,SDA=GP5"`. Reconfirm after any rewiring.
5. **Self-check after wiring**: follow `verify.command` from `wire` (or `scan`/`status`) and capture 1–2 ms of idle levels to confirm nothing is stuck, reversed, or at the wrong level. This is a wiring check, not a formal timing test. If CDC UART logs are normal, do not `capture` those pins for timing after the self-check.
6. **Safety notes**: 1.8–5.0 V logic range (ADC GP26–28 is 0–3.3 V only; over-voltage needs a divider / level shifter); common ground is required; do not parallel the probe 3V3 with the target board supply; plans that include probe output wires (`drive` / UART bridge) need user confirmation before arming outputs.

Detailed wiring templates and electrical notes are in [references/wiring.en.md](references/wiring.en.md).

## Runtime environment

- **Windows 10/11**: built-in WinUSB backend (ctypes), no extra driver
- **Linux / macOS**: `pip install pyusb` (libusb backend); Linux must grant read/write access to VID `1209` / PID `0002` (for example udev rule `SUBSYSTEM=="usb", ATTR{idVendor}=="1209", ATTR{idProduct}=="0002", MODE="0666"`)
- Python 3.10+; `uart send/read/monitor` also needs `pyserial` (`pip install pyserial`)
- `HW_NERVE_USB_BACKEND=winusb|libusb` can force the USB backend; with multiple devices, use `HW_NERVE_USB_SERIAL=<serial>` to select one
- **Runtime path (generic across AI clients)**: replace `<skill_dir>` in commands with the absolute path of this Skill's `SKILL.md` directory, then run `python "<skill_dir>/scripts/hw_nerve_cli.py" <command> ...`. Claude Code, Cursor, and Codex all follow this rule. Do not execute `<skill_dir>` literally, and do not rely on a client-specific placeholder. The CLI entry point does not depend on the current working directory. `uart monitor` default log and status files are written in the current working directory; related commands in the same test round must run from the same directory, or pass `--out` explicitly.
- **Hardware profile (generic configuration)**: defaults match standard Pico 2 wiring. For other boards/wiring, use `--config profile.json` or `HW_NERVE_PROFILE` to override ADC/UART default pins, GPIO count, drive safety limits, and default sample parameters (template `templates/profile.json`). Any command can still override with explicit `--pin/--tx-pin/--rx-pin` arguments.

## Core rules (must follow)

1. **`scan` first to confirm the device**: if no device is present, the CLI returns `ok:false, error.code:"ENODEV"` (exit code 2). Do not blindly retry flashing or change wiring.
2. **Run only one Vendor command at a time**: `scan` / `capture` / `drive` / `voltage` / `run` occupy the Vendor USB interface; two such CLIs must not access the same probe at once. After `uart monitor` starts it occupies only CDC and can stay in the background; one Vendor command can still run at the same time. The same CDC port must not also be opened by `uart read` or an external serial tool.
3. **Closed-loop order**: SPI/I2C/1-Wire still follow `capture` → `decode` → `analyze` if needed → inspect `verdict` / `checks[]` → adjust and capture again. For UART, look at TX/RX data first: CDC ports use the `uart monitor` log file and `uart send`; observe ports still do a short capture and decode. If the data is normal, do not add a timing/level waveform capture; capture only when abnormal. Do not parse `.nrv` raw bytes yourself.
4. **All output is JSON**: exit code `0` = pass, `1` = verdict fail (the command itself succeeded but an expectation was not met), `2` = error (argument/device/timeout). Always check `ok`, `verdict`, `checks[]`, and `error.code`.
5. **Safe defaults** (firmware-enforced interlocks):
   - Power-up / disconnect / reset leave all pins Hi-Z; a pin must be `SET_PIN` first; outputs must `OUT_ARM` first.
   - `drive level` / `drive play` release pins and disarm after the operation by default, and have a `--max-ms` safety cap (level default 10 s, play default 5 s). Exceeding the cap returns `EINVAL` unless `--max-ms` is raised explicitly.
   - `uart send/read` disable UART and release pins when finished (`--keep` can leave them enabled). `uart monitor` keeps UART enabled until `uart monitor-stop`.
   - Capture failure/timeout tries to stop the session and release pins.
6. **Timeout semantics**: every command has a timeout. Triggered capture returns `ETIMEDOUT` if the requested edge is not seen in time, and includes the trigger config and timeout value.
7. **Sample-rate rule of thumb**: sample rate ≥ 10× the signal fundamental is stable. UART recommends ≈ 20× baud (`uart capture` defaults to 1–10 MS/s automatically). SPI/I2C use 10–50 MS/s short windows (256 KB buffer limit, 5–25 ms windows).
8. **Pin priority** (default profile, Pico 2 / RP2350A): ADC0/1/2 = GP26/27/28; UART0 TX/RX = GP18/19; UART1 TX/RX = GP20/21; remaining pins can be PIO input/output/GPIO. Other boards/wiring override defaults with `--config`. One pin can belong to only one function at a time (conflict returns `EBUSY`).
9. **Ask whether to reset the DUT at the start of every formal test round**: after conversation and wiring, before each formal test round, ask the user whether to reset this time. If the user agrees and the reset pin is wired, perform an active-low reset on the user-specified RST pin: pull low for 100 ms, then release. If there is no reset pin, confirm with the user before skipping. These actions do not trigger reset: `scan`, `status`, wiring self-check, `uart monitor` / `monitor-status` / `monitor-clear` / `monitor-stop`, and the reset pulse `drive` itself. Mid-test `drive` / `voltage` / `capture` also must not reset again unless the user asks to start a new test round.
10. **Always monitor logs when the DUT prints on UART**: logs use Pico 2 UART CDC. UART0 defaults to GP18/GP19, UART1 defaults to GP20/GP21. Ask for the baud rate every time. After wiring and baud confirmation, run `uart monitor` for that port in the background. Logs default to `uart0.log` / `uart1.log` in the current working directory. Keep monitoring across rounds, and run `uart monitor-stop` only after all testing ends. Each round: if the user agrees to reset, reset first, then immediately `uart monitor-clear`; if this round does not reset, still clear the log file at the start of the round. Then read the log file for boot logs. During monitoring, inspect the log file and do not `uart read` that port. To send, still use `uart send`; the CLI forwards the data to the monitor process.
11. **Analysis must include UART logs**: when giving a conclusion, inspect `verdict` / `checks[]` together with this round's log file. If a waveform was actually captured this round, also compare `decode` / `analyze`. If UART data was normal and no waveform was captured, use the UART logs and `verdict`. Use boot messages, errors, and asserts in the logs to decide whether the failure is reset, boot, protocol, or timing. If no UART logs were collected, say so explicitly.
12. **Do not capture UART waveforms when UART data is normal**: for any UART, if TX/RX data is normal, do not capture waveforms for timing/level. Normal means the CLI succeeded and the content matches this session's expectation: boot logs present, replies correct, no garbage or obvious byte loss. For a CDC port, if monitor logs and `uart send` are normal, do not capture the corresponding TX/RX pins at all. An observe UART still needs a short `capture` + `decode`, because otherwise the data cannot be seen; after a normal decode, do not lengthen the window or raise the sample rate for a finer timing look. Capture only when abnormal: CLI failure, no data, garbage, missing boot logs, unexpected reply, obvious byte loss. For a CDC port, run `uart monitor-stop` first to release UART, then capture the corresponding pins.

## Command cheat sheet

| Command | Purpose | Typical call |
|---|---|---|
| `scan` | Discover the device, handshake, board/firmware/status, CDC serial ports | `python "<skill_dir>/scripts/hw_nerve_cli.py" scan` |
| `status` | Status, counters, pin levels/claims | `python "<skill_dir>/scripts/hw_nerve_cli.py" status` |
| `wire` | Pre-debug wiring guide: DUT↔Pico2 pin assignment and step-by-step wiring | `python "<skill_dir>/scripts/hw_nerve_cli.py" wire --protocol i2c` |
| `capture` | Capture a digital waveform at a sample rate/window; optionally save `.nrv` and decode/analyze immediately | `python "<skill_dir>/scripts/hw_nerve_cli.py" capture --pins GP19 --rate 10M --window-ms 10 --save cap.nrv` (use for UART only when abnormal or for a short observe capture) |
| `analyze` | Waveform-level analysis of `.nrv`: initial/final level, edge times, high/low pulse stats, shortest/longest pulses, glitches | `python "<skill_dir>/scripts/hw_nerve_cli.py" analyze cap.nrv --glitch-us 0.5 --edges` |
| `edges` | Compact multi-pin edge stream / RLE: `events` are delta samples + bitmap, `rle` is per-pin `[level, samples]` | `python "<skill_dir>/scripts/hw_nerve_cli.py" edges cap.nrv --pins GP2,GP3 --mode rle` |
| `decode` | Offline decode of `.nrv` (all four protocols include `timing` and `violations`; `--context-edges N` attaches nearby edge snippets) | `python "<skill_dir>/scripts/hw_nerve_cli.py" decode cap.nrv --protocol uart --baud <baud> --context-edges 4` |
| `drive` | Output GPIO level / PIO waveform sequence / release | `python "<skill_dir>/scripts/hw_nerve_cli.py" drive level --pin GP6 --level low --hold-ms 120` |
| `uart` | CDC send/read/continuous monitor, PIO sample UART TX and decode | `python "<skill_dir>/scripts/hw_nerve_cli.py" uart monitor --port 0 --baud <baud>` (keep in background when the DUT prints; do not use `uart capture` again when CDC TX/RX is normal) |
| `voltage` | ADC voltage measurement (GP26–28) | `python "<skill_dir>/scripts/hw_nerve_cli.py" voltage --ch 0 --samples 8 --min-v 3.0 --max-v 3.6` |
| `run` | Execute a `plan.yaml` test plan and judge | `python "<skill_dir>/scripts/hw_nerve_cli.py" run plan.yaml` |

Global options: `--compact` (single-line JSON, allowed anywhere), `--debug` (print traceback on stderr on error), `--version`.

## Reset and UART logs before testing (required)

After conversation and wiring, the Agent starts a formal test in this order. `scan` / `status` / wiring self-check are excluded.

1. Confirm whether the DUT has reset and whether it prints on UART. If not, ask the user and skip only after confirmation.
2. If reset exists: confirm which Pico pin RST is connected to. Ask whether to reset this time.
3. If UART logs exist: confirm UART0 is crossed (DUT_RX ← GP18, DUT_TX → GP19) and ask for the baud rate. If UART1 is also used, confirm GP20/GP21 and baud the same way.
4. If UART logs exist, start monitoring in the background first. `uart monitor` prints JSON only after it stops; do not wait for it in the foreground. Confirm `uart monitor-status` shows `running:true` before starting this round:
   ```bash
   # Run in the background; do not block the foreground
   python "<skill_dir>/scripts/hw_nerve_cli.py" uart monitor --port 0 --baud <baud> --out uart0.log
   python "<skill_dir>/scripts/hw_nerve_cli.py" uart monitor-status --port 0
   ```
5. If the user agrees to reset, reset first, then immediately clear the log file. If this round does not reset, still clear at the start of the round. Then read `uart0.log` for boot logs before running this test. The `drive` below runs only if the user agreed to reset:
   ```bash
   python "<skill_dir>/scripts/hw_nerve_cli.py" drive level --pin <RST> --level low --hold-ms 100
   python "<skill_dir>/scripts/hw_nerve_cli.py" uart monitor-clear --port 0
   ```
   `<RST>` and `<baud>` must be replaced with user-confirmed values. Do not treat example pins or baud as defaults.
6. Keep monitoring while later test steps run. Read the log file when logs are needed. After all testing, read the log file once more, then `uart monitor-stop --port 0`. While monitoring is running, do not `uart read` that port and do not open an external serial tool.
7. If CDC logs are normal, do not `capture` GP18/GP19 this round. Only if logs are abnormal, run `uart monitor-stop` first, then capture those two pins for the waveform.
8. During analysis, inspect this round's log file together with `verdict` / `checks[]`. If a waveform was captured because of an abnormality, also compare the decode result. A small number of boot bytes between reset completion and `monitor-clear` will be cleared; mention that in the conclusion if needed.

### Typical closed-loop example

```bash
# 0. Wiring guide (required): generate the pin plan, then have the AI tell the user to connect DUT → Pico 2 one step at a time
#    Also confirm the reset pin and UART log wires; if UART logs exist, add UART0 bridge wiring
python "<skill_dir>/scripts/hw_nerve_cli.py" wire --protocol i2c
python "<skill_dir>/scripts/hw_nerve_cli.py" wire --protocol uart --mode bridge --port 0
# → Send the returned steps one at a time, wait for the user to confirm each wire, then self-check with verify.command

# 1. Confirm the device
python "<skill_dir>/scripts/hw_nerve_cli.py" scan

# 1b. If UART logs exist, start background monitoring first, then ask whether to reset
#     uart monitor must run in the background; do not wait for it in the foreground
python "<skill_dir>/scripts/hw_nerve_cli.py" uart monitor --port 0 --baud <baud> --out uart0.log
python "<skill_dir>/scripts/hw_nerve_cli.py" uart monitor-status --port 0
# Run the drive below only if the user agreed to reset
# python "<skill_dir>/scripts/hw_nerve_cli.py" drive level --pin <RST> --level low --hold-ms 100
# Clear immediately after reset; if this round does not reset, still clear at the start
python "<skill_dir>/scripts/hw_nerve_cli.py" uart monitor-clear --port 0
# Then read uart0.log for boot logs. RST/baud must be replaced with user-confirmed values
# If boot logs are normal (expected boot print, no garbage / obvious byte loss), do not capture GP18/GP19

# 2. Only if UART logs are abnormal, stop monitoring first and then run the next three steps. If logs are normal, skip this whole block and do not capture GP18/GP19
# python "<skill_dir>/scripts/hw_nerve_cli.py" uart monitor-stop --port 0
# python "<skill_dir>/scripts/hw_nerve_cli.py" capture --pins GP18,GP19 --rate 10M --window-ms 10 --save boot.nrv
# python "<skill_dir>/scripts/hw_nerve_cli.py" decode boot.nrv --protocol uart --baud <baud> --pin GP19 --vcd boot.vcd --out boot.decode.json
# python "<skill_dir>/scripts/hw_nerve_cli.py" analyze boot.nrv --pins GP18,GP19 --glitch-us 0.5 --edges
# I2C fault location: decode results include transactions + timing (SCL frequency / high-low / setup-hold) + bus (idle levels / start-stop counts) + violations (NACK/incomplete/no_stop, with sample/time)
# --context-edges 4 attaches a small snippet of 4 edges before and after each violation (does not pull the whole raw waveform)
python "<skill_dir>/scripts/hw_nerve_cli.py" decode i2c.nrv --protocol i2c --scl GP2 --sda GP3 --context-edges 4

# Compact edges/RLE (size grows only with transitions): events = unified multi-pin delta stream; rle = per-pin [level, duration_samples]
python "<skill_dir>/scripts/hw_nerve_cli.py" edges i2c.nrv --pins GP2,GP3
python "<skill_dir>/scripts/hw_nerve_cli.py" edges i2c.nrv --pins GP2,GP3 --mode rle --window-us 4200 4350

# 4. Simulate a button: pull GP6 low for 120 ms, then release (auto-release / disarm by default)
python "<skill_dir>/scripts/hw_nerve_cli.py" drive level --pin GP6 --level low --hold-ms 120

# 5. Output a custom waveform: GP6 low 1 ms → high 1 ms → low 1 ms
python "<skill_dir>/scripts/hw_nerve_cli.py" drive play --pins GP6 --pattern "0@1ms,1@1ms,0@1ms"

# 6. Read voltage
python "<skill_dir>/scripts/hw_nerve_cli.py" voltage --ch 0 --samples 8 --min-v 3.0 --max-v 3.6

# 7. Sending is still allowed while monitoring; echo and later prints go to uart0.log
python "<skill_dir>/scripts/hw_nerve_cli.py" uart send --port 0 --baud <baud> --data "AT" --newline crlf

# 8. After testing, read uart0.log, compare with waveform/verdict during analysis, then stop monitoring
python "<skill_dir>/scripts/hw_nerve_cli.py" uart monitor-stop --port 0
```

## Test plan `plan.yaml`

One `run` does: target checks → capture → one or more decodes → multiple expectation checks, and prints `verdict` plus per-item `checks[]`. `run` itself does not reset or collect UART logs. If the DUT prints on UART, `uart monitor` must already be running in the background before this round starts. If this `run` is the start of a formal test round, the Agent must first follow "Reset and UART logs before testing" and ask whether to reset; reset only if the user agrees and this round has not already been reset, then immediately `uart monitor-clear`. During analysis, compare this round's log file. Later `run`s in the same round must not reset again unless the user asks to start a new test round. When CDC log data is normal, do not `run` a UART waveform plan that captures GP18/GP19; that plan is only for after CDC logs are abnormal and `uart monitor-stop` has already run. Observe-UART short capture/decode is separate, uses the actual observe pin, and is not skipped by the "CDC logs normal" rule.

```yaml
name: uart-boot-check
target:
  board: pico2                 # optional: check board_id; board_id: 1 or fw_version: "1.0.0" also work
signals:
  - {name: target_tx, pin: GP19}  # use only when CDC logs are abnormal; do not run this plan when logs are normal
  - {name: btn, pin: GP6}
capture:
  pins: [target_tx]
  rate_hz: 10M
  window_ms: 10
  trigger: {type: falling, pin: target_tx, pretrigger_us: 300}
decode:
  protocol: uart
  pin: target_tx
  baud: 115200                   # example baud; must be replaced with the user-confirmed value
expect:
  - {type: no_overflow}
  - {type: trigger_seen}
  - {type: decoded_clean}
  - {type: decoded_contains, text: "boot ok"}
  - {type: pin_level, pin: target_tx, level: high, at: end}
```

- `signals` can map names to pins; `pins` / `trigger.pin` / `decode.pin` / `expect[].pin` can all reference signal names.
- `decode` can be a single mapping or a list; with multiple decodes, select in an expectation with `decode: <index>` or `protocol: <protocol>`.
- Common expectation types:
  - Capture: `no_overflow`, `trigger_seen`
  - Decode: `decoded_contains` (`text`/`hex`), `decoded_equals`, `decoded_regex`, `decoded_length`, `decoded_clean`
  - Waveform: `pin_edges` (`min`/`max`/`equals`, `edge`), `pin_level` (`level`, `at: start|end|trigger|<index>`), `pin_pulse` (`level`, `min_us`/`max_us` or `min_ms`/`max_ms`)
  - Voltage: `voltage_between` (`ch`, `min_v`/`max_v`)
- Offline replay: remove `capture` and set `input: some.nrv` in `decode` (relative to the plan file path).
- Artifacts: CLI `--save/--vcd/--csv` or `artifacts: {nrv: ..., vcd: ..., csv: ...}` in the plan; returned `artifacts` lists generated files.

Full fields and output JSON are in [references/cli.en.md](references/cli.en.md); wiring templates and electrical notes are in [references/wiring.en.md](references/wiring.en.md); protocol command/field cheat sheet is in [references/protocol.en.md](references/protocol.en.md); extending protocol decoders / expectation types / hardware profiles is in [references/extending.en.md](references/extending.en.md); example plan is [templates/plan.en.yaml](templates/plan.en.yaml); hardware profile template is [templates/profile.json](templates/profile.json).

## Verdict and output conventions

```json
{
  "ok": true,
  "verdict": "pass",
  "command": "run",
  "checks": [
    {"name": "decoded_contains[3]", "pass": true, "expected": "boot ok", "actual": "..."}
  ],
  "decoded": { "protocol": "uart", "bytes": [..], "text": "...", "hex": "...", "framing_errors": 0 },
  "artifacts": ["boot.nrv"],
  "data": { "capture": { "sample_count": 100000, "sample_rate_hz": 10000000, ... } }
}
```

- `verdict`: `pass` (all checks passed, or the command has no checks and succeeded), `fail` (command succeeded but a check failed), `error` (`ok:false`; inspect `error.code` / `error.message` / `error.details`).
- Error codes include protocol status codes (`EINVAL`, `EBUSY`, `EPERM`, `EOVERFLOW`, `ETIMEDOUT`…) and CLI-layer codes: `ENODEV`, `ENOENT`, `EDECODE`, `ENODATA`, `EIO`, `EUNSUPPORTED`, `EPROTOCOL`, `EINTERNAL`.

## Common troubleshooting

- `scan` returns `ENODEV`: confirm firmware is running (`pico2/README.md`) and USB is connected; flash with `pico2/tools/flash.py` if needed.
- `SET_PIN` returns `EBUSY`: the pin is claimed by another function; run `drive release --pin GPx` first, or wait for the session to end / reset the device.
- `GPIO_WRITE` / output returns `EPERM`: not armed; the CLI `drive` command runs `OUT_ARM` automatically and disarms afterwards.
- Triggered capture returns `ETIMEDOUT`: the target signal did not show the requested edge; check wiring/trigger polarity, or set `--trigger none` and capture a fixed window to inspect levels.
- Decode is empty: sample rate too low (raise `--rate`), wrong baud/polarity, or wrong pin (confirm in-window bit mapping: `bit = pin - pins[0]`).
- DUT does not respond after reset: confirm RST pin, active-low polarity, and 100 ms pulse width; check whether UART boot logs appear after reset.
- UART logs are empty: confirm UART crossed wiring, baud rate, and whether the DUT is actually printing; if `uart monitor` returns `EUNSUPPORTED`, check `pyserial`. If `uart monitor-status` shows `stale:true`, run `uart monitor-stop` first to clean leftover claims. If logs are abnormal, stop monitoring, release UART, and capture the corresponding TX/RX pins for the waveform.
- UART TX/RX is normal: do not capture that UART's waveform just to inspect timing.
- While monitoring is running, `uart read` returns `EBUSY`: read the matching `uart0.log` / `uart1.log` instead.
- Waveform looks normal but the function fails: first compare UART errors, asserts, and boot-stage logs from the same time window.
