# HW Nerve

English | [中文](README.zh.md)

A **hardware nerve ending** for AI-assisted debugging: over USB, a PC (and an AI Agent) can read DUT levels, timing, and voltage, and can output levels, waveforms, and protocol timing.

Based on **Pico 2 (RP2350A)**, bare-metal Pico SDK, USB FS.

## What it is for

Give the PC and AI Agent hands that can operate hardware signals directly:

- **See**: capture test-point levels/timing (listen to SPI, UART, I2C, 1-Wire, or custom signals) and decode on the PC
- **Act**: output levels/waveforms to simulate buttons, reset, sensors, or arbitrary protocol timing
- **Measure**: read 3 voltage channels (ADC)
- **Talk**: 2 UART bridges for DUT logs or commands
- **Close the loop**: capture → decode → check against expectations → adjust stimulus/firmware → capture again

A typical use is to let the AI drive it from a test plan: capture a waveform with a trigger, compare timing and response, and retry with a different stimulus if the result is not as expected.

## Capabilities

- **Sampling**: 1–32 pin window, 1 kS/s – 75 MS/s, edge trigger, pre-trigger, max duration
- **Output**: any pins (window-aligned), `(pins_levels, duration)` record sequences, push-pull / open-drain
- **UART**: 2 hardware UARTs bridged over CDC (payload does not go through the binary command path)
- **ADC**: 3 channels (GP26–28), 12-bit
- **GPIO**: level read/write, 7 electrical modes, output-arm safety gate
- **AI access**: host-side Python library / CLI / Skill; protocol decode runs on the PC
  - Skill + built-in CLI: [../skills/hw-nerve-pico2/](../skills/hw-nerve-pico2/SKILL.en.md) (`scan / capture / decode / drive / uart / voltage / run plan.yaml`, JSON + verdict output)

## Hardware

Pico 2 + level front-end (ESD, series resistors, input buffers/comparators, output level shifting, ADC divider, UART level shifting).

### Pin assignment (Pico 2 / RP2350A)

| Function | Pins | Notes |
|---|---|---|
| ADC0 / ADC1 / ADC2 | GP26 / GP27 / GP28 | `ADC_READ.ch = 0 / 1 / 2` |
| UART0 TX | GP18 | Connect to target UART RX |
| UART0 RX | GP19 | Connect to target UART TX |
| UART1 TX | GP20 | Connect to target UART RX |
| UART1 RX | GP21 | Connect to target UART TX |

- Remaining pins: GP0–GP17 and GP22 are used for PIO sampling / output / GPIO; GP0/GP1 can be a debug UART (disabled by default)
- UART wiring must cross TX↔RX and share ground with the target board
- ADC input range is 0–3.3 V; higher voltages need an external divider

## Quick start

### Build

```bash
cmake -S . -B build -G Ninja
cmake --build build
```

Artifact: `build/hw_nerve.uf2`.

### Flash

```bash
python tools/flash.py              # build + flash
python tools/flash.py --no-build   # flash the existing UF2 only
```

Running firmware enters USB boot mode automatically when it receives a `BOOTSEL` command. If the firmware is not usable, hold BOOT and power-cycle.

### Tests

```bash
python tools/test_loopback.py       # PIO output -> input loopback
python tools/test_protocol.py       # protocol frame tests
python tools/test_adc_loopback.py   # ADC loopback
python tools/test_uart_capture.py   # UART TX -> PIO sample decode (needs pyserial)
```

## Docs

- [docs/spec.md](docs/spec.md) — protocol spec: transport, frame format, enums, commands, fields, examples
- [docs/architecture.md](docs/architecture.md) — architecture and design decisions (ADR, firmware/host architecture, resource budget)

## Layout

```
src/          firmware (board / core / engine / pio / transport)
tools/        host-side Python client, flash script, tests
docs/         protocol spec and architecture docs
../skills/hw-nerve-pico2/  AI Skill and built-in CLI (offline tests: python skills/hw-nerve-pico2/tests/test_cli.py)
```

## License

Copyright (C) 2026 Xinkerr. Licensed under GPL-3.0-or-later. See [../LICENSE](../LICENSE).
