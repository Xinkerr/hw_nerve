# HW Nerve 协议速查（0x11 / v1.1）

中文 | [English](protocol.en.md)

完整规范见仓库 `pico2/docs/spec.md`。本文只列 CLI 用到的要点。

## 传输

| 端点 | 方向 | 用途 |
|---|---|---|
| Vendor `0x01` | OUT | 命令/配置 |
| Vendor `0x02` | OUT | PIO 输出记录 (`PIO_OUT_DATA`) |
| Vendor `0x81` | IN | 响应 / 事件 |
| Vendor `0x82` | IN | 采集数据流 (`STREAM_SAMPLE` / `STREAM_END`) |
| CDC0 / CDC1 | 双向 | UART0 / UART1 透传（接口字符串 `HW_NERVE UART0/1`） |

Vendor 接口 GUID `{A7E3C1D2-5B4F-4E6A-9C8D-1F2E3D4C5B6A}`，Windows 上通过 MS OS 2.0 WCID 自动绑定 WinUSB。

## 帧格式（小端）

`A5 5A | VER(1) | FLAGS(1) | TYPE(1) | SEQ(2) | LEN(2) | PAYLOAD(LEN) | CRC16(2)`

- `FLAGS`: bit0=响应，bit1=事件；请求 `0x00`、响应 `0x01`、事件 `0x02`、流数据 `0x00`（流内序号）。
- `CRC16`: CRC-16/CCITT-FALSE（poly `0x1021`，init `0xFFFF`），覆盖 `VER..PAYLOAD`。
- 响应载荷前 2 字节为 `status` (u16)；`LEN ≤ 512`；命令超时 1000 ms。
- 状态码：0 OK / 1 EINVAL / 2 EBUSY / 3 ENOTENABLED / 4 EUNSUPPORTED / 5 EOVERFLOW / 6 ETIMEDOUT / 7 ECRC / 8 EVER / 9 EAGAIN / 10 EIO / 11 EPERM。

## 命令与载荷

| 命令 | ID | 请求载荷 | 响应载荷（status 之后） |
|---|---|---|---|
| `HELLO` | 0x01 | `u8 host_proto_ver` | `u8 proto_ver, u32 max_payload` |
| `GET_BOARD` | 0x02 | — | `u16 board_id, u32 fw_version`（main<<16\|minor<<8\|patch） |
| `GET_STATUS` | 0x03 | — | `u8 flags(armed/capturing/playing), u32 free_pio_sm, u32 cap_buffer_used` |
| `RESET` | 0x04 | — | — |
| `BOOTSEL` | 0x05 | — | — |
| `GET_COUNTERS` | 0x09 | — | `u32 crc_errors, u32 resyncs, u32 samples_dropped, u32 usb_overflows, u16 last_error` |
| `SET_PIN` | 0x10 | `u32 pin_mask, u8 enable, u8 function, u8 mode` | — |
| `GET_PIN_STATE` | 0x11 | — | `u32 levels, u32 claimed_mask` |
| `GPIO_WRITE` | 0x12 | `u32 pin_mask, u32 values` | — |
| `OUT_ARM` | 0x13 | `u8 enable` | — |
| `PIO_IN_CFG` | 0x20 | `u8 n_pins, u8 in_pins[n], u8 trigger_type, u8 trigger_pin, u32 pretrigger_us, u32 max_duration_us, u32 sample_rate_hz` | `u32 actual_sample_rate` |
| `PIO_IN_CTRL` | 0x21 | `u8 action` (0 停 / 1 开始) | — |
| `PIO_OUT_CFG` | 0x22 | `u8 n_pins, u8 out_pins[n], u32 n_records` | — |
| `PIO_OUT_DATA` | 0x23 | `u32 offset, u16 n_records(≤63), {u32 pins_levels, u32 duration_ticks}×n` | — |
| `PIO_OUT_CTRL` | 0x24 | `u8 action` (0 停 / 1 开始) | — |
| `UART_CFG` | 0x30 | `u8 port, u8 data_bits, u8 parity, u8 stop_bits, u32 baud` | `u32 actual_baud` |
| `UART_CTRL` | 0x31 | `u8 port, u8 enable` | — |
| `ADC_READ` | 0x40 | `u8 ch, u8 n_samples(1..64), u16 interval_us` | `u16 vref_mv, u8 n, u16 raw[n]` |

枚举：

- `function`: 0 GPIO / 1 PIO_IN / 2 PIO_OUT / 3 ADC / 4 UART0_TX / 5 UART0_RX / 6 UART1_TX / 7 UART1_RX
- `mode`: 0 高阻输入 / 1 上拉输入 / 2 下拉输入 / 3 弱推挽 2mA / 4 强推挽 12mA / 5 开漏 / 6 模拟输入
- `trigger_type`: 0 无 / 1 上升沿 / 2 下降沿 / 3 任意沿
- `parity`: 0 none / 1 even / 2 odd

## 数据流与事件

- `STREAM_SAMPLE` (0x82)：载荷为样本字节，每样本 `ceil(width/8)` 字节，bit k = 引脚 `base+k`。
- `STREAM_END` (0x84)：`u16 status, u32 total_samples, u32 dropped_total`。
- `EVT_TRIGGER` (0x91)：`u8 trigger_pin, u32 trigger_sample_index`。
- `EVT_ERROR` (0x92)：`u16 code, u32 detail`。
- `EVT_PLAY_DONE` (0x93)：无载荷。

## 关键约束

- 采样率 1 kS/s – 75 MS/s（设备回填实际值）；连续流约 500 kS/s；突发 10–50 MS/s，256 KB 采集缓冲。
- 输入窗口 `base=pins[0]`、`width=pins[-1]-base+1 ≤ 32`；触发引脚必须在输入窗口内。
- 输出时间基 150 MHz（1 tick ≈ 6.67 ns）；`pins_levels` 位图 bit k = 引脚 `base+k`，空位必须为 0。
- 输出流程：`SET_PIN(PIO_OUT)` → `PIO_OUT_CFG` → 全部 `PIO_OUT_DATA` → `OUT_ARM(1)` → `PIO_OUT_CTRL(1)` → `EVT_PLAY_DONE`。
- 安全联锁：上电/复位/USB 断连全部 Hi-Z；未武装时 `GPIO_WRITE` / `PIO_OUT_CTRL(start)` 返回 `EPERM`；输出引脚始终可回读。
- 主机同一时刻只有一个未完成请求；禁止无限自动重试（`EAGAIN` 最多 1 次）。
