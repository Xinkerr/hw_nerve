# HW Nerve protocol cheat sheet (0x11 / v1.1)

English | [中文](protocol.md)

The full spec is in repo `pico2/docs/spec.md`. This document lists only the points used by the CLI.

## Transport

| Endpoint | Direction | Purpose |
|---|---|---|
| Vendor `0x01` | OUT | Command / configuration |
| Vendor `0x02` | OUT | PIO output records (`PIO_OUT_DATA`) |
| Vendor `0x81` | IN | Response / event |
| Vendor `0x82` | IN | Capture data stream (`STREAM_SAMPLE` / `STREAM_END`) |
| CDC0 / CDC1 | Bidirectional | UART0 / UART1 pass-through (interface strings `HW_NERVE UART0/1`) |

Vendor interface GUID `{A7E3C1D2-5B4F-4E6A-9C8D-1F2E3D4C5B6A}`; on Windows it auto-binds WinUSB through MS OS 2.0 WCID.

## Frame format (little-endian)

`A5 5A | VER(1) | FLAGS(1) | TYPE(1) | SEQ(2) | LEN(2) | PAYLOAD(LEN) | CRC16(2)`

- `FLAGS`: bit0=response, bit1=event; request `0x00`, response `0x01`, event `0x02`, stream data `0x00` (in-stream sequence number).
- `CRC16`: CRC-16/CCITT-FALSE (poly `0x1021`, init `0xFFFF`), covering `VER..PAYLOAD`.
- The first 2 bytes of a response payload are `status` (u16); `LEN ≤ 512`; command timeout 1000 ms.
- Status codes: 0 OK / 1 EINVAL / 2 EBUSY / 3 ENOTENABLED / 4 EUNSUPPORTED / 5 EOVERFLOW / 6 ETIMEDOUT / 7 ECRC / 8 EVER / 9 EAGAIN / 10 EIO / 11 EPERM.

## Commands and payloads

| Command | ID | Request payload | Response payload (after status) |
|---|---|---|---|
| `HELLO` | 0x01 | `u8 host_proto_ver` | `u8 proto_ver, u32 max_payload` |
| `GET_BOARD` | 0x02 | — | `u16 board_id, u32 fw_version` (main<<16\|minor<<8\|patch) |
| `GET_STATUS` | 0x03 | — | `u8 flags(armed/capturing/playing), u32 free_pio_sm, u32 cap_buffer_used` |
| `RESET` | 0x04 | — | — |
| `BOOTSEL` | 0x05 | — | — |
| `GET_COUNTERS` | 0x09 | — | `u32 crc_errors, u32 resyncs, u32 samples_dropped, u32 usb_overflows, u16 last_error` |
| `SET_PIN` | 0x10 | `u32 pin_mask, u8 enable, u8 function, u8 mode` | — |
| `GET_PIN_STATE` | 0x11 | — | `u32 levels, u32 claimed_mask` |
| `GPIO_WRITE` | 0x12 | `u32 pin_mask, u32 values` | — |
| `OUT_ARM` | 0x13 | `u8 enable` | — |
| `PIO_IN_CFG` | 0x20 | `u8 n_pins, u8 in_pins[n], u8 trigger_type, u8 trigger_pin, u32 pretrigger_us, u32 max_duration_us, u32 sample_rate_hz` | `u32 actual_sample_rate` |
| `PIO_IN_CTRL` | 0x21 | `u8 action` (0 stop / 1 start) | — |
| `PIO_OUT_CFG` | 0x22 | `u8 n_pins, u8 out_pins[n], u32 n_records` | — |
| `PIO_OUT_DATA` | 0x23 | `u32 offset, u16 n_records(≤63), {u32 pins_levels, u32 duration_ticks}×n` | — |
| `PIO_OUT_CTRL` | 0x24 | `u8 action` (0 stop / 1 start) | — |
| `UART_CFG` | 0x30 | `u8 port, u8 data_bits, u8 parity, u8 stop_bits, u32 baud` | `u32 actual_baud` |
| `UART_CTRL` | 0x31 | `u8 port, u8 enable` | — |
| `ADC_READ` | 0x40 | `u8 ch, u8 n_samples(1..64), u16 interval_us` | `u16 vref_mv, u8 n, u16 raw[n]` |

Enums:

- `function`: 0 GPIO / 1 PIO_IN / 2 PIO_OUT / 3 ADC / 4 UART0_TX / 5 UART0_RX / 6 UART1_TX / 7 UART1_RX
- `mode`: 0 high-Z input / 1 pull-up input / 2 pull-down input / 3 weak push-pull 2 mA / 4 strong push-pull 12 mA / 5 open-drain / 6 analog input
- `trigger_type`: 0 none / 1 rising / 2 falling / 3 either
- `parity`: 0 none / 1 even / 2 odd

## Streams and events

- `STREAM_SAMPLE` (0x82): payload is sample bytes, `ceil(width/8)` bytes per sample, bit k = pin `base+k`.
- `STREAM_END` (0x84): `u16 status, u32 total_samples, u32 dropped_total`.
- `EVT_TRIGGER` (0x91): `u8 trigger_pin, u32 trigger_sample_index`.
- `EVT_ERROR` (0x92): `u16 code, u32 detail`.
- `EVT_PLAY_DONE` (0x93): no payload.

## Key constraints

- Sample rate 1 kS/s – 75 MS/s (device fills in the actual value); continuous stream about 500 kS/s; burst 10–50 MS/s, 256 KB capture buffer.
- Input window `base=pins[0]`, `width=pins[-1]-base+1 ≤ 32`; the trigger pin must be inside the input window.
- Output time base 150 MHz (1 tick ≈ 6.67 ns); `pins_levels` bitmap bit k = pin `base+k`, unused bits must be 0.
- Output flow: `SET_PIN(PIO_OUT)` → `PIO_OUT_CFG` → all `PIO_OUT_DATA` → `OUT_ARM(1)` → `PIO_OUT_CTRL(1)` → `EVT_PLAY_DONE`.
- Safety interlock: power-up / reset / USB disconnect leave all pins Hi-Z; `GPIO_WRITE` / `PIO_OUT_CTRL(start)` return `EPERM` when not armed; output pins can always be read back.
- The host has only one outstanding request at a time; unbounded automatic retries are forbidden (`EAGAIN` at most once).
