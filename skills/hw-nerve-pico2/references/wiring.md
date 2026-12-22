# 接线引导（DUT ↔ Pico 2）

中文 | [English](wiring.en.md)

调试的第一步不是抓波形，而是**把被调试设备（DUT）的信号接到探针的正确引脚**。推荐由 AI 生成方案，并**一步一步提示用户接线，每步等待确认**。

## 交互规则（AI 必须遵守）

1. 先确认 DUT 的信号与电气信息：信号名/含义、方向、逻辑电平（1.8 / 2.5 / 3.3 / 5.0 V）、是否开漏/需要外部上拉、探针只旁听还是需要驱动。同时确认 DUT 是否有 reset 脚、是否有串口打印。有 reset 时由用户指定接到哪一个 Pico 脚，不设默认脚。有串口打印时按 UART0 CDC 接线，并询问波特率。没有 reset 或没有串口时，先向用户确认再跳过。
2. 运行 `wire` 命令生成引脚分配与步骤：
   ```bash
   python "<skill_dir>/scripts/hw_nerve_cli.py" wire --protocol <i2c|spi|uart|onewire|custom> [...]
   ```
3. **一次只向用户说一步**（先 GND，然后每根信号线），包含：DUT 信号名 → Pico 2 引脚（`GPn`）、探针功能/方向、注意点。每步结束等待用户确认（如"接好后告诉我"），**不要一次性丢完整表格后直接开始 capture**。
4. 用户报告实际引脚不同或省略某根线：以用户实际接线为准，更新 `--pin-map` 和后续命令参数（`--pins` / `--scl --sda` / `--tx-pin --rx-pin`）。改线后重新确认。
5. 全部接好后先自检：按 `verify.command` 抓 1–2 ms 检查空闲电平/是否 stuck，再开始正式采集或驱动。
6. 涉及探针输出的方案（`drive`、UART bridge、custom 的 `out`）：先说明探针将驱动哪个引脚、何时使能，得到用户确认后再执行 `drive`/`uart send`。
7. 正式测试开始前：若已接 reset，询问用户这次要不要复位；同意后对 RST 脚做低有效复位（拉低 100 ms 后释放）。接线自检、`scan`/`status`、串口监测本身不复位。若 DUT 有串口打印，先在后台启动 `uart monitor`。每轮若复位，复位后立刻清空日志文件；不复位也要在本轮开始时清空。日志正常时不要采集 GP18/GP19；只有日志异常时才先停监测再采集。分析时对照日志文件和 `verdict`；若因异常抓了波形再对照波形。接线自检的 1–2 ms 空闲电平检查不算正式测试抓波形。

## 默认引脚池

- 自动分配池：profile `pio_pins`，默认 `GP2–GP17, GP22`（避开调试串口 GP0/1）
- 保留：`GP18/19`（UART0 TX/RX）、`GP20/21`（UART1 TX/RX）、`GP26/27/28`（ADC0/1/2）
- 可用 `--pin-map "SCL=GP4,SDA=GP5"` 固定任意引脚（不能与其他信号重复，不能占用保留引脚；UART bridge 除外）
- 可通过 `--config profile.json` 修改 `pio_pins` / `uart_defaults` / `adc_pins`

## 协议接线模板

### I2C（监听）

| 步骤 | DUT 信号 | Pico 2 | 探针功能 | 说明 |
|---|---|---|---|---|
| 1 | GND | GND | 共地 | 必须 |
| 2 | SCL | GP2（示例） | PIO_IN 高阻监听 | 总线需外部上拉，空闲为高 |
| 3 | SDA | GP3（示例） | PIO_IN 高阻监听（开漏语义） | 总线需外部上拉，空闲为高 |

自检：`python "<skill_dir>/scripts/hw_nerve_cli.py" capture --pins GP2,GP3 --rate 1M --window-ms 1 --in-mode up --analyze`，空闲应都为高。

### SPI（监听）

SCK → GP2、MOSI → GP3、MISO → GP4、CS → GP5（可按需 `--omit MISO,CS`）。  
自检：CS 空闲无效电平，SCK 空闲符合 CPOL。需要主从方向说明时，把 DUT 的 MOSI/MISO 名称对应到探针同一网络（只监听，不驱动）。

### UART

- **observe（默认，只旁听）**：DUT_TX → GP2（PIO_IN 高阻监听）。先短抓并解码；数据正常后不再加长或加细抓时序波形。
- **bridge（CDC 透传收发）**：使用 profile 的 UART 端口默认引脚：
  - DUT_RX ← Pico 2 GP18（UART0_TX）/ GP20（UART1_TX）——探针输出，TX↔RX 交叉
  - DUT_TX → Pico 2 GP19（UART0_RX）/ GP21（UART1_RX）——探针输入
  - bridge 会驱动 DUT_RX，执行 `uart send` 前需用户确认电平与方向安全
  - 监测日志和 `uart send` 正常且内容符合预期时，不要再 capture 对应 TX/RX 脚
- **DUT 日志串口（测试时默认）**：只要 DUT 有串口打印，就必须接 UART0 CDC，并在后台运行 `python "<skill_dir>/scripts/hw_nerve_cli.py" uart monitor --port 0 --baud <baud>`。默认 DUT_RX ← GP18，DUT_TX → GP19。波特率每次询问用户。日志默认写入当前目录 `uart0.log`。日志正常时不要采集 GP18/GP19；只有日志异常时才先 `uart monitor-stop` 再采集这两脚。监测只占 CDC，可与 `capture` / `drive` / `voltage` 并行；同一 CDC 口不要再 `uart read`。

### 1-Wire

| 步骤 | DUT 信号 | Pico 2 | 说明 |
|---|---|---|---|
| 1 | GND | GND | 共地 |
| 2 | DQ | GP2（示例） | 开漏双向；需外部上拉到 3.3V（典型 4.7kΩ） |

### 复位脚 RST

DUT 有 reset 时必须接入，脚位每次由用户指定，例如：

```bash
python "<skill_dir>/scripts/hw_nerve_cli.py" wire --protocol custom --signal RST:out --pin-map "RST=<用户指定的GPn>"
```

| 步骤 | DUT 信号 | Pico 2 | 探针功能 | 说明 |
|---|---|---|---|---|
| 1 | GND | GND | 共地 | 必须，若前面已接可跳过 |
| 2 | RST / nRESET | 用户指定的 GPn | GPIO 输出 | 默认按低有效复位；测试前拉低 100 ms 后释放 |

RST 不要占用 UART0 的 GP18/GP19，也不要占用当前测试正在用的信号脚。

### 自定义信号

```bash
python "<skill_dir>/scripts/hw_nerve_cli.py" wire --protocol custom --signal CLK:in --signal DATA:in --signal RST:out --pin-map "RST=<用户指定的GPn>"
```

- role：`in`（探针监听）/ `out`（探针驱动）/ `bidir`（开漏双向）
- 含 `out` 时会有驱动警告；确认目标板对应引脚为输入或可安全驱动后再用 `drive`。

## 电气与安全

- 数字输入逻辑范围 **1.8–5.0 V**（阈值判决，不支持模拟斜率/精确电压）；**ADC GP26–28 仅 0–3.3 V**
- 超出范围必须使用电平转换/分压；差分总线（CAN/RS485 等）需要外部收发器
- 必须共地（GND 先接）；不要将探针 3V3 与目标板电源直接并联
- 探针 IO 默认 Hi-Z；任何输出必须显式 `drive`/`uart` 并经过武装联锁
- 不确定电平/方向时：先只接 GND + 高阻监听，抓空闲电平确认后再接线或驱动

## `wire` 返回结构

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

AI 按 `steps` 顺序逐条转述并等待确认；后续 `capture` / `decode` 使用同一套 `pin_map`。
