# HW Nerve

[English](README.md) | 中文

面向 AI 辅助调试的**硬件神经末梢**：通过 USB 让 PC（及 AI Agent）读取被测板的电平、时序、电压，并输出电平、波形和协议时序。

基于 **Pico 2（RP2350A）**，裸机 Pico SDK，USB FS。

## 它用来做什么

给 PC 和 AI Agent 一副能直接操作硬件信号的"手脚"：

- **看**：抓测试点的电平/时序（旁听 SPI、UART、I2C、1-Wire 或自定义信号），在 PC 上解码
- **动**：输出电平/波形，模拟按键、复位、传感器或任意协议时序
- **测**：读取 3 路电压（ADC）
- **通**：2 路 UART 透传，收发目标板日志或命令
- **闭环**：抓取 → 解码 → 判断是否符合预期 → 调整激励/固件 → 再抓取

典型用法是让 AI 按测试计划驱动它：设定触发条件抓一段波形，比对时序和响应，不符合预期就换激励重试。

## 能力

- **采样**：1–32 引脚窗口，1 kS/s – 75 MS/s，边沿触发、预触发、最长时长
- **输出**：任意引脚（窗口对齐），`(pins_levels, duration)` 记录序列，支持推挽 / 开漏
- **UART**：2 路硬件 UART，通过 CDC 透传（收发数据不走二进制命令）
- **ADC**：3 路（GP26–28），12 位
- **GPIO**：电平读写、7 种电气模式、输出武装安全门
- **AI 接入**：主机侧 Python 库 / CLI / Skill，协议解码在 PC 完成
  - Skill + 内置 CLI：[../skills/hw-nerve-pico2/](../skills/hw-nerve-pico2/SKILL.md)（`scan / capture / decode / drive / uart / voltage / run plan.yaml`，输出 JSON + verdict）

## 硬件

Pico 2 + 电平前端（ESD、串阻、输入缓冲/比较器、输出电平转换、ADC 分压、UART 电平转换）。

### 引脚分配（Pico 2 / RP2350A）

| 功能 | 引脚 | 说明 |
|---|---|---|
| ADC0 / ADC1 / ADC2 | GP26 / GP27 / GP28 | `ADC_READ.ch = 0 / 1 / 2` |
| UART0 TX | GP18 | 接目标 UART RX |
| UART0 RX | GP19 | 接目标 UART TX |
| UART1 TX | GP20 | 接目标 UART RX |
| UART1 RX | GP21 | 接目标 UART TX |

- 其余引脚：GP0–GP17、GP22 用于 PIO 采样 / 输出 / GPIO；GP0/GP1 可作调试串口（默认关闭）
- UART 接线需交叉 TX↔RX，并与目标板共地
- ADC 输入范围 0–3.3 V，超出需外部分压

## 快速开始

### 构建

```bash
cmake -S . -B build -G Ninja
cmake --build build
```

产物：`build/hw_nerve.uf2`。

### 烧录

```bash
python tools/flash.py              # 编译 + 烧录
python tools/flash.py --no-build   # 只烧录现有 UF2
```

运行中的固件收到 `BOOTSEL` 命令会自动进入 USB 引导模式；固件不可用时按住 BOOT 键重新上电。

### 测试

```bash
python tools/test_loopback.py       # PIO 输出 -> 输入回环
python tools/test_protocol.py       # 协议帧测试
python tools/test_adc_loopback.py   # ADC 回环
python tools/test_uart_capture.py   # UART TX -> PIO 采样解码（需要 pyserial）
```

## 文档

- [docs/spec.md](docs/spec.md) — 协议规范：传输层、帧格式、枚举、命令、字段、示例
- [docs/architecture.md](docs/architecture.md) — 架构与设计决策（ADR、固件/主机架构、资源预算）

## 目录

```
src/          固件（board / core / engine / pio / transport）
tools/        主机侧 Python 客户端、烧录脚本、测试
docs/         协议规范与架构文档
../skills/hw-nerve-pico2/  AI 接入 Skill 与内置 CLI（离线测试：python skills/hw-nerve-pico2/tests/test_cli.py）
```

## 开源协议

Copyright (C) 2026 Xinkerr。采用 GPL-3.0-or-later。全文见 [../LICENSE](../LICENSE)。
