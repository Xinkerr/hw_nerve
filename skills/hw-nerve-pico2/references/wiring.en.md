# Wiring guide (DUT ↔ Pico 2)

English | [中文](wiring.md)

The first debug step is not capturing a waveform; it is **connecting the DUT signals to the correct probe pins**. The recommended method is for the AI to generate the plan and **tell the user to wire one step at a time, waiting for confirmation after each step**.

## Interaction rules (the AI must follow)

1. First confirm DUT signal and electrical information: signal name/meaning, direction, logic level (1.8 / 2.5 / 3.3 / 5.0 V), open-drain / external pull-up needs, and whether the probe only listens or must drive. Also confirm whether the DUT has a reset pin and whether it prints on UART. If reset exists, the user specifies which Pico pin it connects to; there is no default pin. If UART logs exist, wire UART0 CDC and ask for the baud rate. If there is no reset or no UART, confirm with the user before skipping.
2. Run the `wire` command to generate the pin assignment and steps:
   ```bash
   python "<skill_dir>/scripts/hw_nerve_cli.py" wire --protocol <i2c|spi|uart|onewire|custom> [...]
   ```
3. **Tell the user only one step at a time** (GND first, then each signal wire), including: DUT signal name → Pico 2 pin (`GPn`), probe function/direction, and notes. After each step, wait for the user to confirm (for example "tell me when it is connected"). **Do not dump the whole table and start capture immediately.**
4. If the user reports a different actual pin or skipped a wire: follow the user's actual wiring and update `--pin-map` and later command arguments (`--pins` / `--scl --sda` / `--tx-pin --rx-pin`). Reconfirm after any rewiring.
5. After everything is wired, self-check first: capture 1–2 ms with `verify.command` to inspect idle levels / stuck signals, then start formal capture or drive.
6. For plans that include probe output (`drive`, UART bridge, custom `out`): first explain which pin the probe will drive and when it will be enabled, get user confirmation, then run `drive`/`uart send`.
7. Before a formal test starts: if reset is wired, ask the user whether to reset this time; if the user agrees, perform an active-low reset on the RST pin (pull low for 100 ms, then release). Wiring self-check, `scan`/`status`, and UART monitoring themselves do not reset. If the DUT prints on UART, start `uart monitor` in the background first. Each round: if reset, immediately clear the log file after reset; if not resetting, still clear at the start of the round. When logs are normal, do not capture GP18/GP19; only when logs are abnormal, stop monitoring first and then capture. During analysis, compare the log file with `verdict`; if a waveform was captured because of an abnormality, also compare the waveform. The 1–2 ms idle-level wiring self-check is not a formal test waveform capture.

## Default pin pool

- Auto-assignment pool: profile `pio_pins`, default `GP2–GP17, GP22` (avoids debug UART GP0/1)
- Reserved: `GP18/19` (UART0 TX/RX), `GP20/21` (UART1 TX/RX), `GP26/27/28` (ADC0/1/2)
- `--pin-map "SCL=GP4,SDA=GP5"` can lock any pin (must not duplicate another signal, must not occupy reserved pins; UART bridge is the exception)
- `--config profile.json` can change `pio_pins` / `uart_defaults` / `adc_pins`

## Protocol wiring templates

### I2C (listen)

| Step | DUT signal | Pico 2 | Probe function | Notes |
|---|---|---|---|---|
| 1 | GND | GND | Common ground | Required |
| 2 | SCL | GP2 (example) | PIO_IN high-Z listen | Bus needs an external pull-up; idle is high |
| 3 | SDA | GP3 (example) | PIO_IN high-Z listen (open-drain semantics) | Bus needs an external pull-up; idle is high |

Self-check: `python "<skill_dir>/scripts/hw_nerve_cli.py" capture --pins GP2,GP3 --rate 1M --window-ms 1 --in-mode up --analyze`. Both should be high when idle.

### SPI (listen)

SCK → GP2, MOSI → GP3, MISO → GP4, CS → GP5 (`--omit MISO,CS` as needed).  
Self-check: CS idle is the inactive level; SCK idle matches CPOL. If master/slave direction needs explanation, map the DUT MOSI/MISO names to the same probe nets (listen only, do not drive).

### UART

- **observe (default, listen only)**: DUT_TX → GP2 (PIO_IN high-Z listen). First do a short capture and decode; after the data is normal, do not lengthen or refine the timing waveform capture.
- **bridge (CDC pass-through TX/RX)**: use the profile UART port default pins:
  - DUT_RX ← Pico 2 GP18 (UART0_TX) / GP20 (UART1_TX) — probe output, TX↔RX crossed
  - DUT_TX → Pico 2 GP19 (UART0_RX) / GP21 (UART1_RX) — probe input
  - Bridge drives DUT_RX; user confirmation of level and direction safety is required before `uart send`
  - When monitor logs and `uart send` are normal and the content matches the expectation, do not capture the corresponding TX/RX pins
- **DUT log UART (default during testing)**: whenever the DUT prints on UART, UART0 CDC must be wired, and `python "<skill_dir>/scripts/hw_nerve_cli.py" uart monitor --port 0 --baud <baud>` must run in the background. Default DUT_RX ← GP18, DUT_TX → GP19. Ask the user for the baud rate every time. Logs default to `uart0.log` in the current directory. When logs are normal, do not capture GP18/GP19; only when logs are abnormal, run `uart monitor-stop` first and then capture those two pins. Monitoring occupies only CDC and can run in parallel with `capture` / `drive` / `voltage`; do not also `uart read` the same CDC port.

### 1-Wire

| Step | DUT signal | Pico 2 | Notes |
|---|---|---|---|
| 1 | GND | GND | Common ground |
| 2 | DQ | GP2 (example) | Open-drain bidirectional; needs an external pull-up to 3.3 V (typical 4.7 kΩ) |

### Reset pin RST

If the DUT has reset, it must be connected. The pin is specified by the user every time, for example:

```bash
python "<skill_dir>/scripts/hw_nerve_cli.py" wire --protocol custom --signal RST:out --pin-map "RST=<user-specified GPn>"
```

| Step | DUT signal | Pico 2 | Probe function | Notes |
|---|---|---|---|---|
| 1 | GND | GND | Common ground | Required; skip if already connected earlier |
| 2 | RST / nRESET | user-specified GPn | GPIO output | Default active-low reset; before testing, pull low for 100 ms, then release |

RST must not occupy UART0 GP18/GP19, and must not occupy a signal pin currently used by the test.

### Custom signals

```bash
python "<skill_dir>/scripts/hw_nerve_cli.py" wire --protocol custom --signal CLK:in --signal DATA:in --signal RST:out --pin-map "RST=<user-specified GPn>"
```

- role: `in` (probe listens) / `out` (probe drives) / `bidir` (open-drain bidirectional)
- Plans that include `out` produce a drive warning; confirm the corresponding target-board pin is an input or can be driven safely before using `drive`.

## Electrical and safety

- Digital input logic range **1.8–5.0 V** (threshold decision; analog slope / exact voltage not supported); **ADC GP26–28 is 0–3.3 V only**
- Out-of-range signals must use level shifting / a divider; differential buses (CAN/RS485, etc.) need an external transceiver
- Common ground is required (connect GND first); do not parallel the probe 3V3 with the target board supply
- Probe IO is Hi-Z by default; any output must explicitly use `drive`/`uart` and pass the arm interlock
- If level/direction is uncertain: connect only GND + high-Z listen first, capture idle levels to confirm, then wire or drive

## `wire` return structure

```json
{
  "protocol": "i2c",
  "mode": "observe",
  "pin_map": {"SCL": "GP2", "SDA": "GP3"},
  "steps": [
    {"step": 1, "dut_signal": "GND", "pico_pin": "GND", "function": "ground",
     "direction": "—", "instruction": "先将被调试设备的 GND 与 Pico 2 的 GND 连接（共地）", "note": "..."},
    {"step": 2, "dut_signal": "SCL", "pico_pin": "GP2", "function": "PIO_IN 高阻监听",
     "direction": "input", "instruction": "将被调试设备的 SCL 连接到 Pico 2 的 GP2（PIO_IN 高阻监听）", "note": "..."},
    {"step": 3, "dut_signal": "SDA", "pico_pin": "GP3", "function": "PIO_IN 高阻监听（开漏语义）",
     "direction": "bidir", "instruction": "将被调试设备的 SDA 连接到 Pico 2 的 GP3（PIO_IN 高阻监听（开漏语义））", "note": "..."}
  ],
  "warnings": ["...1.8–5.0 V 逻辑...", "..."],
  "verify": {
    "pins": ["GP2", "GP3"], "rate": "1M", "window_ms": 1, "in_mode": "up",
    "expect": "空闲时 SCL/SDA 均为高电平（若目标板无外部上拉）",
    "command": "capture --pins GP2,GP3 --rate 1M --window-ms 1 --in-mode up --analyze"
  }
}
```

The AI restates `steps` in order, one at a time, and waits for confirmation; later `capture` / `decode` use the same `pin_map`.
