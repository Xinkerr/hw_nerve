# HW Nerve CLI 参考

中文 | [English](cli.en.md)

入口：`python "<skill_dir>/scripts/hw_nerve_cli.py" [全局选项] <command> [options]`。`<skill_dir>` 是当前这份 Skill 的 `SKILL.md` 所在目录的绝对路径；Claude Code、Cursor、Codex 都要先替换再执行。手动在仓库中运行时可用 `skills/hw-nerve-pico2/scripts/hw_nerve_cli.py`。

## 全局约定

- 所有命令 stdout 只输出一个 JSON 文档；日志/`--debug` 堆栈在 stderr。
- 全局选项：`--compact`（单行 JSON，可放在命令任意位置）、`--debug`、`--version`、`--config FILE.json`（硬件 profile，可放在任意位置；也可设环境变量 `HW_NERVE_PROFILE`）。
- USB 后端：Windows 自动使用内置 WinUSB；Linux/macOS 使用 pyusb（libusb，`pip install pyusb`）；`HW_NERVE_USB_BACKEND=winusb|libusb` 可强制指定，`HW_NERVE_USB_SERIAL=<serial>` 可在多设备中选择。
- 解码协议列表由解码器注册表动态生成；期望类型由期望注册表动态生成（扩展方式见 [extending.md](extending.md)）。
- 退出码：`0` = `ok:true` 且 `verdict:"pass"`；`1` = `ok:true` 且 `verdict:"fail"`；`2` = `ok:false`（错误）。
- 成功结构：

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

- 错误结构：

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

- 错误码：协议状态码 `EINVAL` `EBUSY` `ENOTENABLED` `EUNSUPPORTED` `EOVERFLOW` `ETIMEDOUT` `ECRC` `EVER` `EAGAIN` `EIO` `EPERM`；CLI 层 `ENODEV` `ENOENT` `EDECODE` `ENODATA` `EPROTOCOL` `EINTERNAL`。
- 引脚写法：`GP19` / `19` / `GPIO19`；多引脚用逗号分隔。
- 速率写法：`1000000` / `500k` / `10M`。时长写法（`--pattern`/`duration`）：`120ms` / `200us` / `1s`。

## `scan`

发现设备并握手（`HELLO` + `GET_BOARD` + `GET_STATUS`），列出 CDC 串口。

```bash
python "<skill_dir>/scripts/hw_nerve_cli.py" scan
```

`data`：`{found, interface, device:{proto_ver, max_payload, board_id, board, fw_version, fw_version_str, status:{flags, armed, capturing, playing, free_pio_sm, cap_buffer_used}}, uart_ports:[...]}`。

## `status`

读取 `GET_STATUS`、`GET_COUNTERS`、`GET_PIN_STATE`。

```bash
python "<skill_dir>/scripts/hw_nerve_cli.py" status
```

`data`：`{device, status, counters:{crc_errors, resyncs, samples_dropped, usb_overflows, last_error, last_error_name}, pins:{levels, claimed_mask, levels_by_pin, claimed_pins}, uart_ports}`。

## `wire`

调试前接线引导：生成 DUT ↔ Pico 2 的引脚分配与逐条接线步骤（不访问设备，纯规划）：

```bash
python "<skill_dir>/scripts/hw_nerve_cli.py" wire --protocol i2c
python "<skill_dir>/scripts/hw_nerve_cli.py" wire --protocol spi --omit MISO,CS
python "<skill_dir>/scripts/hw_nerve_cli.py" wire --protocol uart --mode bridge --port 0
python "<skill_dir>/scripts/hw_nerve_cli.py" wire --protocol custom --signal CLK:in --signal DATA:in
python "<skill_dir>/scripts/hw_nerve_cli.py" wire --protocol i2c --pin-map "SCL=GP4,SDA=GP5"
```

| 参数 | 说明 |
|---|---|
| `--protocol` | `i2c` / `spi` / `uart` / `onewire` / `custom` |
| `--mode` | 仅 `uart`：`observe`（默认，旁听 DUT TX）/ `bridge`（探针 UART 透传收发） |
| `--port` | `uart bridge` 使用端口 0/1（默认 0） |
| `--signal NAME[:in\|out\|bidir]` | `custom` 信号列表，可重复 |
| `--omit` | 省略的信号名，逗号分隔（如 `MISO,CS`） |
| `--pin-map NAME=GPx,...` | 指定部分/全部引脚；未指定的自动从 profile `pio_pins` 分配 |

`data`：`{protocol, mode, pin_map:{signal:GPn}, steps:[{step, dut_signal, pico_pin, function, direction, instruction, note}], warnings:[...], verify:{pins, rate, window_ms, in_mode, expect, command}}`。  
引脚分配自动避开 profile 的 UART/ADC/调试引脚；重复引脚、未知信号、占用保留引脚返回 `EINVAL`。

AI 行为要求：把 `steps` 一次一条发给用户，等用户确认每步连接后再继续；接完按 `verify.command` 自检。详见 [wiring.md](wiring.md)。

正式测试前的 Agent 约定（命令本身不变）：

1. 接线时确认 DUT 是否有 reset、是否有串口打印。RST 脚由用户指定，`wire` 必须带用户确认的 `--pin-map`；日志走 UART0 CDC（GP18/GP19）；波特率每次询问。
2. 每一轮正式测试开始前询问是否复位。同意后执行 `drive level --pin <RST> --level low --hold-ms 100`。`scan` / `status` / 接线自检 / `uart monitor*` / 复位脉冲本身不触发复位。
3. 有串口打印时，先在后台运行 `uart monitor`，日志写入 `uart0.log` 或 `uart1.log`。每轮若复位，复位后立刻 `uart monitor-clear`；不复位也要在本轮开始时清空。监测期间读日志文件，不要对该端口 `uart read`。`uart send` 在监测运行时由监测进程代发。`uart monitor` 启动后只占 CDC，可与一个 Vendor 命令并行。
4. 分析时把本轮日志文件与 `verdict` / `checks[]` / 波形解码结果对照。`run` 不会自动复位，也不会自动收日志。复位到清空之间的少量启动字节会被清掉。
5. 无论哪路 UART，收发数据正常就不再为查时序/电平抓波形。正常指 CLI 成功，且内容符合本次预期。CDC 口监测日志和 `uart send` 正常时不采对应脚；旁听口仍先短抓解码，正常后不再加长细抓。只有 CLI 失败、无数据、乱码、缺启动日志、应答不符或明显丢字节时才抓波形。抓 CDC 对应脚前先 `uart monitor-stop`。

## `capture`

```bash
python "<skill_dir>/scripts/hw_nerve_cli.py" capture --pins GP19 --rate 10M --window-ms 10 \
  [--trigger falling] [--trigger-pin GP19] [--pretrigger-us 300] \
  [--timeout-ms 3000] [--in-mode hiz|up|down] [--keep-pins] \
  [--save cap.nrv] [--vcd cap.vcd] [--csv cap.csv] \
  [--protocol uart --baud 115200 [--data-bits 8] [--parity none] [--stop-bits 1] [--pin GP19]]
```

Agent 约定：上面 GP19 只是语法示例。CDC UART 在 `uart send/read` 正常时不要 `capture` 对应脚；仅异常时才采。旁听 UART 仍先短抓解码。

| 参数 | 说明 |
|---|---|
| `--pins` | 采集引脚（窗口对齐：`base=pins[0]`，`width=pins[-1]-base+1`，每样本 `ceil(width/8)` 字节） |
| `--rate` | 采样率 Hz（1 kS/s – 75 MS/s；设备回填实际采样率） |
| `--window-ms` / `--window-us` | 采集窗口；`--duration-ms` / `--duration-us` 为别名 |
| `--trigger` | `none`（默认）/ `rising` / `falling` / `either` |
| `--trigger-pin` | 触发引脚，必须在 `--pins` 内；单引脚采集默认取该引脚 |
| `--pretrigger-us` / `--pretrigger-ms` | 触发前保留时长 |
| `--timeout-ms` | 整体超时；缺省 ≈ `max(2500 ms, 触发前 + 窗口 + 2000 ms)`。触发未出现返回 `ETIMEDOUT` |
| `--in-mode` | 输入电气模式：`hiz`（默认）/ `up` / `down` |
| `--keep-pins` | 结束后不释放引脚（默认释放） |
| `--analyze` | 在 `data.analysis` 附带波形级分析（同 `analyze` 命令） |
| `--context-edges N` | 与 `--protocol` 联用：为解码 violation 附加 ±N 边沿片段 |
| `--save/--vcd/--csv` | 产物文件 |
| `--protocol ...` | 提供时立即对本次采集解码，结果放在顶层 `decoded`（参数同 `decode`） |

`data`：`{device, capture:{pins, base, width, bytes_per_sample, sample_rate_hz, requested_rate_hz, sample_count, duration_ms, trigger, trigger_event, stream_end, timed_out, errors, elapsed_ms}, decode_spec}`。

`trigger_event = {type:"trigger", pin, pin_name, sample_index, time_us}`；`stream_end = {status, status_name, total_samples, dropped_total}`。

## `analyze`

对 `.nrv` 做波形级分析，给 AI 提供定位时序/电平异常的直接证据（无需解析原始样本）：

```bash
python "<skill_dir>/scripts/hw_nerve_cli.py" analyze cap.nrv \
  [--pins GP2,GP3] [--window-ms FROM TO | --window-us FROM TO] \
  [--glitch-us 0.5] [--edges] [--max-edges 200]
```

`data` 结构：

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
      "edges": [{"sample": 12, "time_us": 1.2, "dir": "falling", "level": 0}]   // 仅在 --edges 时输出
    }
  }
}
```

- `--glitch-us`：宽度 ≤ 阈值的脉冲计为毛刺（默认不统计）。
- `--window-ms/--window-us`：只分析指定时间窗口（相对采集起点），便于放大某段异常时序。
- 每个引脚统计最小/均值/最大脉宽、最短/最长脉冲及精确 sample/time 位置，可直接定位 stuck level、异常窄脉冲、周期/占空比偏移。
- 注意：采样是数字 0/1（阈值判决），无法看到模拟上升沿斜率/精确电压；需要测实际电压用 `voltage`（GP26–28/ADC）。

## `edges`

多引脚紧凑边沿流 / RLE 编码（数字采样的无损表示，体积只随跳变数增长，通常比原始采样小数百倍）：

```bash
python "<skill_dir>/scripts/hw_nerve_cli.py" edges cap.nrv \
  [--pins GP2,GP3] [--mode events|rle] \
  [--window-ms FROM TO | --window-us FROM TO] [--max-edges 2000]
```

**`events` 模式（默认）**：多引脚统一 delta 边沿流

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

- 每个事件 `[delta_samples, levels_mask]`：第一个 delta 相对窗口起点，之后相对上一个事件；`levels_mask` 的 bit k 对应 `pins[k]`（`bit_map` 给出对应关系）。
- 绝对采样点 = `window.from_sample + 累加 delta_samples`；时间 µs = 绝对采样点 / `sample_rate_hz` × 1e6。
- 只需 `initial_levels` + `events` 就能无损重建窗口内所有引脚的全部采样点。

**`rle` 模式**：每引脚 `[level, duration_samples]`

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

- `runs` 中每个 `[level, duration_samples]` 表示该电平持续多少个采样点（整数、无损）。
- `--max-edges`：events 模式限制输出事件数；rle 模式限制每脚输出 run 数。`event_count` / `run_count` 始终给出真实总数，超出时 `truncated: true`。

## `decode`

离线解码 `.nrv`：

```bash
python "<skill_dir>/scripts/hw_nerve_cli.py" decode cap.nrv --protocol uart --baud 115200 \
  [--pin GP19] [--context-edges 4] [--vcd out.vcd] [--csv out.csv] [--out decoded.json]
```

- `--context-edges N`：为每个带 `sample` 位置的 `violation` 附加 `context` 字段——目标 sample 前后各最多 N 个边沿的小片段（含 `from/to_sample`、`from/to_us`、`initial_levels`、`edges:[{sample,time_us,pin,level}]`），用于直接看出异常边沿附近发生了什么，避免拉取整段原始波形。为保证输出体积，最多为前 25 个 violation 附加 context；`violations` 列表最多保留 100 条，完整数量见 `violation_count`（截断时 `violations_truncated: true`）。

若采集窗口只有一个引脚，`--pin` 可省略。协议专用参数：

- **uart**：`--pin`、`--baud`、`--data-bits 5..8`、`--parity none|even|odd`、`--stop-bits 1|2`
- **spi**：`--sclk`、`--mosi`、`--miso`（至少一个数据脚）、`--cs`（可选）、`--cs-active 0|1`、`--cpol 0|1`、`--cpha 0|1`、`--bit-order msb|lsb`、`--word-size N`
- **i2c**：`--scl`、`--sda`
- **onewire**：`--pin`

`decoded` 字段：

- uart：`{protocol:"uart", pin, baud, data_bits, parity, stop_bits, samples_per_bit, bytes:[int], length, hex, text, start_samples, start_times_us, framing_errors, parity_errors, violations:[{type:"framing_error"|"parity_error"|"truncated_frame", sample, time_us, byte?, parity_bit?, stage?}], bus:{initial_level, final_level, idle_at_start, idle_at_end}, timing:{baud, bit_us, samples_per_bit, frame_bits, start_count, start_gap_us:{min,mean,max,count}}}`
- spi：`{protocol:"spi", cpol, cpha, bit_order, word_size, transactions:[{index, start_sample, start_us, end_sample, end_us, duration_us, mosi:[int], miso:[int], mosi_hex, miso_hex, bits, partial_*}], timing:{sclk_period_us, sclk_frequency_hz, sclk_high_us, sclk_low_us, cs_setup_us, cs_hold_us 各含 min/mean/max/count}, violations:[{type:"partial_word"|"transaction_without_clock", transaction, bits?, sample, time_us}]}`（单事务时顶层也给出 `mosi/miso/mosi_hex/miso_hex/length`）
- i2c：`{protocol:"i2c", transactions:[{index, start_sample, start_us, end_sample, end_us, duration_us, closed, stop_sample, repeated_start, address, address_hex, rw, bytes:[{value,hex,ack,bits,ack_bit,sample,time_us,ack_sample,ack_time_us}], data, data_hex, acks, scl_high_us, scl_low_us, scl_cycles, incomplete_bits}], events:[...含 time_us], bus:{initial_levels, final_levels, idle_at_start, idle_at_end, start_count, repeated_start_count, stop_count}, timing:{scl_high_us, scl_low_us, scl_frequency_hz, sda_setup_us, sda_hold_us 各含 min/mean/max/count}, violations:[{type:"nack"|"address_nack"|"incomplete_byte"|"no_stop_in_capture", transaction, byte_index?, bits?, value?, sample, time_us}]}`
- onewire：`{protocol:"onewire", resets, presence, bits, bytes:[{value,hex,bits,incomplete}], slots:[{type:"reset"|"bit", start_sample, duration_us, time_us, bit?, presence?}], bus:{initial_level, final_level, idle_at_start, idle_at_end}, timing:{reset_us, presence_us, low_pulse_us, bit1_low_us, bit0_low_us}, violations:[{type:"no_presence"|"incomplete_byte", sample, time_us, ...}]}`（依据低脉冲宽度判断 0/1，不区分读/写）

`.nrv` 文件格式：`b"NRV1"` + `u32 LE 头长度` + UTF-8 JSON 头（板型、固件、引脚窗口、采样率、触发配置/事件、`stream_end`、事件、`uart_logs`、`supplementary`）+ 原始样本字节（小端位图）。

## `drive`

```bash
# 单点电平：GP6 拉低 120ms 后自动释放（并 disarm）
python "<skill_dir>/scripts/hw_nerve_cli.py" drive level --pin GP6 --level low --hold-ms 120 \
  [--mode strong|weak|od] [--stay] [--max-ms 10000]

# 任意输出波形（PIO + DMA 记录序列）
python "<skill_dir>/scripts/hw_nerve_cli.py" drive play --pins GP6 --pattern "0@120ms,1@10ms,0@10ms" \
  [--mode strong|weak|od] [--stay] [--max-ms 5000] [--timeout-ms 3000]

python "<skill_dir>/scripts/hw_nerve_cli.py" drive play --pins GP6,GP7 \
  --records '[{"levels":{"GP6":1,"GP7":0},"duration":"5ms"},{"levels":{"GP6":0,"GP7":1},"duration_ms":2}]'
python "<skill_dir>/scripts/hw_nerve_cli.py" drive play --pins GP6,GP7 --records @pattern.json

# 停止输出、解除武装、释放引脚
python "<skill_dir>/scripts/hw_nerve_cli.py" drive release [--pin GP6]
```

- 模式：`strong`=强推挽 12mA（默认）、`weak`=弱推挽 2mA、`od`=开漏（写 1=释放，写 0=拉低，无内部上拉）。
- `drive level` 返回 `data:{pins, requested_levels, observed_levels, held_ms, released}`，并带 `readback` check 校验回读电平。
- `drive play` 记录：`pins_levels` 位图（bit k = 引脚 `base+k`，空位必须为 0）与 `duration`（→ 150 MHz tick，1 tick ≈ 6.67 ns，单条 ≤ 2³²−1 tick）。`--pattern` 简写：单引脚 `level@duration`，多引脚 `bitmap@duration`（如 `0x1@5ms`）。
- 安全上限：`--hold-ms`/pattern 总时长超过 `--max-ms` 时直接 `EINVAL`；默认 level 10 s、play 5 s。播放等待 `EVT_PLAY_DONE`，超时返回 `ETIMEDOUT`。
- `data`（play）：`{pins, records, duration_ms, play_done, elapsed_ms, released, total_duration_ms}`。

## `uart`

UART0 默认引脚 GP18(TX)/GP19(RX)，UART1 默认 GP20(TX)/GP21(RX)；可用 `--tx-pin/--rx-pin` 覆盖。引脚需交叉：探针 TX ↔ 目标 RX，共地。

```bash
# 透传发送
python "<skill_dir>/scripts/hw_nerve_cli.py" uart send --port 0 --baud 115200 \
  (--data "AT" [--newline crlf|lf|cr|none] | --hex "41 54") [--keep] [--timeout-ms 1000]

# 透传读取（直到总超时或空闲超时或达到 --max-bytes）
# 监测运行时不要用本命令，改读日志文件
python "<skill_dir>/scripts/hw_nerve_cli.py" uart read --port 0 --baud 115200 \
  [--timeout-ms 1000] [--idle-ms 100] [--max-bytes 4096] [--keep]

# 持续监测：前台常驻，Agent 应放到后台运行
python "<skill_dir>/scripts/hw_nerve_cli.py" uart monitor --port 0 --baud 115200 \
  [--out uart0.log] [--tx-pin GP18] [--rx-pin GP19] [--com /dev/ttyACM0]
python "<skill_dir>/scripts/hw_nerve_cli.py" uart monitor-status --port 0
python "<skill_dir>/scripts/hw_nerve_cli.py" uart monitor-clear --port 0
python "<skill_dir>/scripts/hw_nerve_cli.py" uart monitor-stop --port 0

# PIO 采样 UART TX 线并解码（单条命令完成抓取+解码）
# CDC 收发正常时不要用本命令再抓波形；旁听口短抓或 CDC 异常排查时才用
python "<skill_dir>/scripts/hw_nerve_cli.py" uart capture --pin GP19 --baud 115200 \
  [--rate 10M] [--pre-ms 0.3] [--window-ms 10] [--trigger falling|none|rising|either] \
  [--data-bits 8] [--parity none] [--stop-bits 1] \
  [--save cap.nrv] [--vcd cap.vcd] [--csv cap.csv] [--timeout-ms 3000]
```

- `uart send/read` 通用参数：`--data-bits 5..8`、`--parity none|even|odd`、`--stop-bits 1|2`、`--tx-pin`、`--rx-pin`、`--com`（手动指定 CDC 串口，跳过自动发现）、`--keep`。
- `uart send` 的 `data` 包含 `port, com, uart:{port,tx_pin,rx_pin,actual_baud,baud,data_bits,parity,stop_bits}, bytes_sent, hex, text, kept`，并带 `write_complete` check。监测运行时额外给出 `via_monitor` 和 `log_path`，并沿用监测启动时的波特率和帧格式；本次 `--baud` / `--data-bits` / `--parity` / `--stop-bits` / `--tx-pin` / `--rx-pin` 若与监测状态不一致，返回 `EINVAL`。
- `uart read` 的 `data` 包含 `port, com, uart, bytes_received, bytes:[int], hex, text, kept, truncated`。对应端口监测运行时返回 `EBUSY`。
- `uart monitor` 启动后配置 UART、打开 CDC、释放 Vendor，把收到的原始字节追加到日志文件并立即 flush。默认日志为当前目录 `uart0.log` / `uart1.log`，状态文件为 `uart0.monitor.json` / `uart1.monitor.json`。成功启动后直到停止才输出 JSON。同一端口重复启动或发现残留状态返回 `EBUSY`。
- `uart monitor-status` 的 `data` 包含 `running`、`stale`、`log_path`、`log_size`。
- `uart monitor-clear` 清空日志文件，并丢掉当时尚未写入的 CDC 数据。
- `uart monitor-stop` 停止监测并释放 UART 脚；若上次异常退出留下残留状态，也会尝试清理。
- `uart capture` 的 `decoded` 为 UART 解码结果；`rate` 缺省 `max(1M, min(10M, 20×baud))`（实际采样率以设备回填为准）。
- 依赖 `pyserial`（找不到/未安装返回 `EUNSUPPORTED` / `ENODEV`）。

## `voltage`

```bash
python "<skill_dir>/scripts/hw_nerve_cli.py" voltage --ch 0 [--samples 8] [--interval-us 100] \
  [--min-v 3.0] [--max-v 3.6] [--keep]
```

- 默认 profile 下 `ch 0..2` 对应 GP26/27/28（ADC0/1/2）；实际映射由 profile 的 `adc_pins` 决定。12 位，参考电压由设备回填（通常 3300 mV）。
- 返回 `data:{channel, pin, vref_mv, n, raw:[...], mv:[...], volts:[...], mean_v, min_v, max_v}`。
- 提供 `--min-v/--max-v` 时增加 `voltage_range` check（按 `mean_v` 判定）。
- 默认结束后释放 ADC 引脚；数字输出同时工作时开关噪声会影响读数。

## `run`

```bash
python "<skill_dir>/scripts/hw_nerve_cli.py" run plan.yaml [--save out.nrv] [--vcd out.vcd] [--csv out.csv]
```

计划支持 `.yaml`（内置 YAML 子集解析，无需 PyYAML）或 `.json`。

### plan 结构

| 字段 | 说明 |
|---|---|
| `name` | 计划名（可选） |
| `target` | 可选：`{board: pico2 | board_id: 1, fw_version: "1.0.0"}`，生成 `target_board` / `target_fw_version` check |
| `signals` | 可选：`[{name, pin}]` 或 `{name: pin}` 映射，后续引脚字段可引用名字 |
| `capture` | 采集配置：`pins`、`rate_hz`（或 `rate`）、`window_ms`/`window_us`/`max_duration_us`/`duration_*`、`trigger`（字符串或 `{type, pin, pretrigger_us|pretrigger_ms}`）、`trigger_pin`、`pretrigger_us/ms`、`timeout_ms`、`in_mode`、`release`、`save` |
| `decode` | 单个映射或列表：`{protocol, pin/..., input?, context_edges?}`；没有 `capture` 时用 `input` 指向 `.nrv` 做离线解码（相对 plan 文件目录）；`context_edges: N` 为 violation 附加 ±N 边沿片段 |
| `expect` | 期望列表（也可单个映射） |
| `artifacts` | 可选：`{nrv: path, vcd: path, csv: path}`（相对 plan 文件目录；CLI 参数优先） |

### 期望类型（`expect[]`）

每个期望可带 `name`（默认 `<type>[<index>]`）；涉及解码的可用 `decode: <索引>` 或 `protocol: <协议>` 选择（只有一条解码时可省略）。

| type | 参数 | 判定 |
|---|---|---|
| `no_overflow` | — | `stream_end.status == OK`、`dropped_total == 0` 且收到的样本数等于 `total_samples` |
| `trigger_seen` | — | 收到了 `EVT_TRIGGER` |
| `decoded_contains` | `text` 或 `hex`，可选 `case_insensitive` | 解码结果包含目标文本/字节 |
| `decoded_equals` | `text` 或 `hex` | 解码字节完全相等 |
| `decoded_regex` | `pattern`，可选 `case_insensitive` | 对解码文本做正则搜索 |
| `decoded_length` | `equals` / `min` / `max` | 解码字节数满足条件 |
| `decoded_clean`（别名 `no_framing_errors`） | — | `framing_errors == 0`、`parity_errors == 0` 且 `violations` 为空（I2C NACK/不完整字节/缺 STOP 等） |
| `pin_edges` | `pin`、`edge: any|rising|falling`、`equals`/`min`/`max`（缺省 `min: 1`） | 边沿计数满足条件 |
| `pin_level`（别名 `signal_level`） | `pin`、`level: high|low|1|0`、`at: start|end|trigger|<样本索引>` | 指定样本处电平等于期望 |
| `pin_pulse` | `pin`、`level`、`min_us`/`max_us` 或 `min_ms`/`max_ms` | 至少存在一个该电平的脉冲宽度在范围内 |
| `voltage_between` | `ch`、`min_v` 和/或 `max_v`，可选 `samples`、`interval_us` | ADC 均值在范围内（需要设备） |

### `run` 输出

- `checks`：目标检查 + 所有期望检查。
- `decoded`：单条解码时为对象，多条时为数组，没有解码时为 `null`。
- `data`：`{plan, plan_path, device, capture, decode_count, expectation_count}`。
- `verdict`：所有 check 通过为 `pass`，否则 `fail`。

## 硬件 Profile（`--config` / `HW_NERVE_PROFILE`）

用于不同探针板型/接线的默认值覆盖；JSON 与默认值做深合并（未写的字段保持默认）。模板：`templates/profile.json`。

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

| 字段 | 作用 |
|---|---|
| `gpio_count` | 可用 GPIO 数上限（1..32），操作超范围引脚返回 `EINVAL` |
| `adc_pins` | ADC 通道 → 引脚映射（`--ch 0` 对应 `adc_pins[0]`） |
| `uart_defaults` | UART 端口默认 TX/RX 引脚（`uart` 命令未给 `--tx-pin/--rx-pin` 时使用） |
| `drive.*` | `drive level/play` 的安全上限：保持毫秒、总时长毫秒、最大记录数（`--max-ms` 可显式覆盖前两项） |
| `capture.*` | 默认输入模式、采集超时计算参数 |
| `defaults.*` | `uart capture` 自动采样率（≈ `baud × factor`，钳位到 min..max） |
