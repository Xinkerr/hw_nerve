---
name: hw-nerve-pico2
description: 使用 HW Nerve（Pico 2 USB 硬件探针）做嵌入式黑盒调试：扫描设备、采集数字波形、在 PC 端解码 UART/SPI/I2C/1-Wire、输出电平或任意时序激励（按键/复位/协议模拟）、UART CDC 透传收发、ADC 电压测量，并用 plan.yaml 测试计划输出 JSON + verdict 判定。当用户需要抓取或解码硬件信号、验证时序/启动日志、模拟按键或复位、读取电压、或做"抓取-解码-判定-重试"闭环调试时使用。
allowed-tools: Bash(python *hw_nerve_cli.py *)
---

# HW Nerve — 硬件神经末梢调试 Skill

中文 | [English](SKILL.en.md)

HW Nerve 是一块由 PC / AI Agent 驱动的 USB 探针：**看**（数字采样 + PC 端协议解码）、**动**（GPIO / PIO 波形输出）、**测**（ADC 电压）、**通**（2 路 UART 透传）。

本 Skill 自带一个自包含的 Python CLI（`scripts/hw_nerve_cli.py`；Windows 下零第三方依赖，Linux/macOS 的 USB 传输需要 `pyusb`，`uart send/read/monitor` 需要 `pyserial`）。**Agent 只通过 Bash 调用这个 CLI，不直接解析原始采样数据。** 串口日志文件可以由 Agent 按文本读取。

## 第一步：接线引导（必须，优先于任何采集/输出）

在第一次 `capture` / `uart` / `drive` / `voltage` 之前，先完成**被调试设备（DUT）↔ Pico 2 的接线引导**。默认、也是推荐的方式：**由 AI 给出引脚分配，并一步一步提示用户把 DUT 的每根线接到 Pico 2 的具体引脚，每步等用户确认后再继续。**

流程：

1. **确认 DUT 信号信息**（可先从用户描述推断，不确定就问）：信号名与含义（如 SCL/SDA、TX/RX、SCK/MOSI/MISO/CS）、方向、逻辑电平（1.8/2.5/3.3/5V）、是否开漏/需要上拉、探针是只旁听还是需要主动输出。同时必须确认两件事：DUT 是否有 **reset** 脚；DUT 是否有 **串口打印**。有 reset 时让用户指定接到哪一个 Pico 脚，不设默认脚。有串口打印时，日志走 Pico 2 UART CDC，默认 UART0：DUT_RX ← GP18，DUT_TX → GP19，并询问本次波特率。没有 reset 或没有串口时，先向用户确认后再跳过对应步骤。
2. **生成接线方案**：调用 `wire` 命令获取规范的引脚映射和逐条接线步骤（自动避开 UART/ADC/调试引脚；自定义 `--pin-map` 可固定引脚）。有 reset 时把 `RST:out` 一并纳入方案；有串口打印时另做 UART0 bridge 接线，不要占用用户指定的复位脚：
   ```bash
   python "<skill_dir>/scripts/hw_nerve_cli.py" wire --protocol i2c
   python "<skill_dir>/scripts/hw_nerve_cli.py" wire --protocol custom --signal SCL:in --signal SDA:in --signal RST:out --pin-map "RST=<用户指定的GPn>"
   python "<skill_dir>/scripts/hw_nerve_cli.py" wire --protocol uart --mode bridge --port 0
   ```
   （`--protocol uart` 可加 `--mode bridge` 做 UART 透传；`spi` / `onewire` / `custom --signal CLK:in --signal DATA:in`）
3. **一步一步提示用户接线**：把返回的 `steps` **一次只发一条**（先 GND 共地，然后每根信号线），说明"DUT 的 X → Pico 2 的 GPn、功能/方向、注意点"；**每发一步就停下来等用户确认/说"接好了"**，不要一次把整张表丢给用户后直接开始抓取。示例话术：
   > 第 1 步：先把被调试设备的 GND 接到 Pico 2 的 GND（必须共地）。接好后告诉我。
   > 第 2 步：把被调试设备的 SCL 接到 Pico 2 的 GP2（PIO 高阻监听，I2C 需要外部上拉）。接好后告诉我，我们再接下一根。
4. **以用户实际接线为准**：用户说接在别的引脚或跳过了某根线时，更新后续命令参数（`--pins` / `--scl --sda` / `--tx-pin --rx-pin`）或重新 `wire --pin-map "SCL=GP4,SDA=GP5"`；任何改线后重新确认。
5. **接完先自检**：按 `wire` 返回的 `verify.command`（或 `scan`/`status`）抓 1–2 ms 看空闲电平，确认没有 stuck、反接、电平异常。这是接线确认，不是正式测试查时序。CDC UART 日志正常时，自检之后不要再为查时序去 `capture` 对应脚。
6. **安全提示**：1.8–5.0V 逻辑范围（ADC GP26–28 仅 0–3.3V，超压必须分压/电平转换）；必须共地；不要将探针 3V3 与目标板电源直接并联；包含探针输出线的方案（`drive`/UART bridge）要先得到用户确认再武装输出。

详细接线模板和电气注意事项见 [references/wiring.md](references/wiring.md)。

## 运行环境

- **Windows 10/11**：内置 WinUSB 后端（ctypes），免驱
- **Linux / macOS**：`pip install pyusb`（libusb 后端）；Linux 需给予 VID `1209` / PID `0002` 设备读写权限（如 udev 规则 `SUBSYSTEM=="usb", ATTR{idVendor}=="1209", ATTR{idProduct}=="0002", MODE="0666"`）
- Python 3.10+；`uart send/read/monitor` 还需要 `pyserial`（`pip install pyserial`）
- 可用环境变量 `HW_NERVE_USB_BACKEND=winusb|libusb` 强制指定 USB 后端；多设备时用 `HW_NERVE_USB_SERIAL=<序列号>` 选择设备
- **运行路径（跨 AI 客户端通用）**：命令里的 `<skill_dir>` 必须换成本 Skill 的 `SKILL.md` 所在目录的绝对路径，然后执行 `python "<skill_dir>/scripts/hw_nerve_cli.py" <command> ...`。Claude Code、Cursor、Codex 都按这个规则替换，不要把 `<skill_dir>` 原样执行，也不要依赖某个客户端专用占位符。CLI 入口不依赖当前工作目录。`uart monitor` 的默认日志和状态文件写在当前工作目录，同一轮测试里相关命令要在同一目录执行，或显式给出 `--out`。
- **硬件 profile（通用化配置）**：默认值对应标准 Pico 2 接线；不同板型/接线用 `--config profile.json` 或环境变量 `HW_NERVE_PROFILE` 覆盖 ADC/UART 默认引脚、GPIO 数量、驱动安全上限和默认采样参数（模板 `templates/profile.json`）。任意命令仍可用 `--pin/--tx-pin/--rx-pin` 等显式参数覆盖

## 核心规则（必须遵守）

1. **先 `scan` 确认设备**：没有设备时返回 `ok:false, error.code:"ENODEV"`（退出码 2），不要盲目重试烧录或改接线。
2. **Vendor 命令一次只跑一个**：`scan` / `capture` / `drive` / `voltage` / `run` 等会占用 Vendor USB 接口，两个这类 CLI 不能同时访问同一探针。`uart monitor` 启动后只占用 CDC，可以在后台保持运行；此时仍可再跑一个 Vendor 命令。同一 CDC 口不能再被 `uart read` 或外部串口工具打开。
3. **闭环顺序**：SPI/I2C/1-Wire 仍按 `capture` → `decode` → 必要时 `analyze` → 看 `verdict` / `checks[]` → 调整后再抓。UART 先看收发数据：CDC 口用 `uart monitor` 日志文件和 `uart send`，旁听口先短抓并解码。数据正常就不再为查时序/电平加抓波形；只有异常时才抓。不要自己读 `.nrv` 原始字节。
4. **所有输出都是 JSON**：退出码 `0` = pass，`1` = verdict fail（命令本身成功但期望未满足），`2` = error（参数/设备/超时）。始终检查 `ok`、`verdict`、`checks[]`、`error.code`。
5. **安全默认值**（固件强制的联锁）：
   - 上电/断连/复位全部 Hi-Z；引脚必须先 `SET_PIN`；输出前必须 `OUT_ARM`。
   - `drive level` / `drive play` 默认在操作后释放引脚并解除武装，且带 `--max-ms` 安全上限（level 默认 10 s，play 默认 5 s）；超过上限直接报 `EINVAL`，除非显式调大 `--max-ms`。
   - `uart send/read` 默认结束后禁用 UART 并释放引脚（`--keep` 可保留）。`uart monitor` 会保持 UART 使能，直到 `uart monitor-stop`。
   - 采集失败/超时会尽量停止会话并释放引脚。
6. **超时语义**：所有命令有超时；触发式采集在超时内没看到指定边沿会返回 `ETIMEDOUT`，并附上触发配置和超时值。
7. **采样率经验值**：采样率 ≥ 10× 信号基频才稳。UART 推荐 ≈ 20× 波特率（`uart capture` 默认自动取 1–10 MS/s）；SPI/I2C 用 10–50 MS/s 短窗口（受 256 KB 缓冲限制，窗口 5–25 ms）。
8. **引脚优先级**（默认 profile，Pico 2 / RP2350A）：ADC0/1/2 = GP26/27/28；UART0 TX/RX = GP18/19；UART1 TX/RX = GP20/21；其余引脚可用于 PIO 输入/输出/GPIO。不同板型/接线用 `--config` 覆盖默认值。同一引脚同一时刻只能属于一个功能（冲突返回 `EBUSY`）。
9. **每轮正式测试开始前先询问是否复位 DUT**：对话和接线完成后，每一轮正式测试开始前先问用户这次要不要复位。用户同意且复位脚已接好时，对用户指定的 RST 脚执行低有效复位：拉低 100 ms 后释放。没有复位脚时先向用户确认再跳过。下列动作不触发复位：`scan`、`status`、接线自检、`uart monitor` / `monitor-status` / `monitor-clear` / `monitor-stop`、复位脉冲本身的 `drive`。测试中途的 `drive` / `voltage` / `capture` 也不要再次复位，除非用户要求开始新一轮测试。
10. **DUT 有串口打印时始终监测日志**：日志走 Pico 2 UART CDC。UART0 默认 GP18/GP19，UART1 默认 GP20/GP21。波特率每次询问用户。接线完成并确认波特率后，把对应端口的 `uart monitor` 放到后台运行，日志默认写到当前工作目录的 `uart0.log` / `uart1.log`。监测跨轮保持运行，全部测试结束再 `uart monitor-stop`。每轮：若用户同意复位，先复位，再立刻 `uart monitor-clear`；若本轮不复位，也要在本轮开始时清空日志文件。然后读日志文件收取启动日志。监测期间用日志文件看输出，不要再对该端口 `uart read`。需要发送时仍用 `uart send`，CLI 会把数据交给监测进程。
11. **分析必须结合串口日志**：给出结论时同时看 `verdict` / `checks[]`，以及本轮日志文件。若本轮实际抓了波形，再对照 `decode` / `analyze`。UART 数据正常因而未抓波形时，以串口日志和 `verdict` 为准。用日志里的启动信息、报错、断言定位是复位失败、启动失败、协议错误还是时序问题。没有串口日志时要明确说明本次未采集到日志。
12. **UART 数据正常就不抓波形**：无论哪路 UART，收发数据正常时不再为查时序/电平抓波形。正常指 CLI 成功，且内容符合本次预期：有启动日志、应答正确、无乱码或明显丢字节。CDC 口在监测日志和 `uart send` 正常时完全不采对应 TX/RX 脚。旁听 UART 仍先短窗口 `capture` + `decode`，因为不抓就看不到数据；解码正常后不再加长窗口或提高采样率做时序细看。异常时才抓：CLI 失败、无数据、乱码、缺启动日志、应答不符、明显丢字节。CDC 口先 `uart monitor-stop` 释放 UART，再采对应脚。

## 命令速查

| 命令 | 用途 | 典型调用 |
|---|---|---|
| `scan` | 发现设备、握手、板型/固件/状态、CDC 串口 | `python "<skill_dir>/scripts/hw_nerve_cli.py" scan` |
| `status` | 状态、计数器、引脚电平/占用 | `python "<skill_dir>/scripts/hw_nerve_cli.py" status` |
| `wire` | 调试前接线引导：生成 DUT↔Pico2 引脚分配与逐条接线步骤 | `python "<skill_dir>/scripts/hw_nerve_cli.py" wire --protocol i2c` |
| `capture` | 按采样率/窗口抓数字波形，可存 `.nrv` 并直接解码/分析 | `python "<skill_dir>/scripts/hw_nerve_cli.py" capture --pins GP19 --rate 10M --window-ms 10 --save cap.nrv`（UART 仅异常或旁听短抓时使用） |
| `analyze` | 波形级分析 `.nrv`：每脚初始/结束电平、边沿时间、高低脉宽统计、最短/最长脉冲、毛刺 | `python "<skill_dir>/scripts/hw_nerve_cli.py" analyze cap.nrv --glitch-us 0.5 --edges` |
| `edges` | 多引脚紧凑边沿流/RLE：`events` 为 delta 采样+位图，`rle` 为每脚 `[level, samples]` | `python "<skill_dir>/scripts/hw_nerve_cli.py" edges cap.nrv --pins GP2,GP3 --mode rle` |
| `decode` | 离线解码 `.nrv`（四种协议均含 `timing` 时序与 `violations` 异常；`--context-edges N` 附异常附近边沿片段） | `python "<skill_dir>/scripts/hw_nerve_cli.py" decode cap.nrv --protocol uart --baud <baud> --context-edges 4` |
| `drive` | 输出 GPIO 电平 / PIO 波形序列 / 释放 | `python "<skill_dir>/scripts/hw_nerve_cli.py" drive level --pin GP6 --level low --hold-ms 120` |
| `uart` | CDC 发送/读取/持续监测、PIO 采样 UART TX 并解码 | `python "<skill_dir>/scripts/hw_nerve_cli.py" uart monitor --port 0 --baud <baud>`（有串口打印时后台常驻；CDC 收发正常时不要再用 `uart capture` 抓波形） |
| `voltage` | ADC 电压测量（GP26–28） | `python "<skill_dir>/scripts/hw_nerve_cli.py" voltage --ch 0 --samples 8 --min-v 3.0 --max-v 3.6` |
| `run` | 执行 `plan.yaml` 测试计划并判定 | `python "<skill_dir>/scripts/hw_nerve_cli.py" run plan.yaml` |

全局选项：`--compact`（单行 JSON，可放在任意位置）、`--debug`（错误时 stderr 打印堆栈）、`--version`。

## 测试前复位与串口日志（必须）

对话和接线完成后，Agent 开始正式测试时按下面顺序做。`scan` / `status` / 接线自检除外。

1. 确认 DUT 是否有 reset、是否有串口打印。没有则先问用户，得到确认后再跳过。
2. 有 reset：确认 RST 接到哪一个 Pico 脚。询问这次要不要复位。
3. 有串口打印：确认 UART0 已交叉接好（DUT_RX ← GP18，DUT_TX → GP19），并询问波特率。若还要用 UART1，同样确认 GP20/GP21 和波特率。
4. 有串口打印时，先把监测放到后台。`uart monitor` 成功后直到停止才输出 JSON，不要前台等待它结束。确认 `uart monitor-status` 显示 `running:true` 后再开始本轮测试：
   ```bash
   # 后台运行，不要前台阻塞
   python "<skill_dir>/scripts/hw_nerve_cli.py" uart monitor --port 0 --baud <baud> --out uart0.log
   python "<skill_dir>/scripts/hw_nerve_cli.py" uart monitor-status --port 0
   ```
5. 用户同意复位时，先复位，再立刻清空日志文件。本轮不复位时，也要在本轮开始时清空。然后读 `uart0.log` 收取启动日志，再做本次测试。下面的 `drive` 仅在用户同意复位时执行：
   ```bash
   python "<skill_dir>/scripts/hw_nerve_cli.py" drive level --pin <RST> --level low --hold-ms 100
   python "<skill_dir>/scripts/hw_nerve_cli.py" uart monitor-clear --port 0
   ```
   `<RST>` 和 `<baud>` 必须换成用户确认值，不能把示例脚位或波特率当成默认。
6. 后续测试步骤进行时监测保持运行。需要看日志时直接读日志文件。全部测试结束后再读一次日志文件，然后 `uart monitor-stop --port 0`。监测运行期间不要对该端口 `uart read`，也不要另开外部串口工具。
7. 若 CDC 日志正常，本轮不要 `capture` GP18/GP19。只有日志异常时，才先 `uart monitor-stop`，再采集这两脚查波形。
8. 分析时把本轮日志文件和 `verdict` / `checks[]` 放在一起看；若本轮因异常抓了波形，再对照解码结果。复位完成到 `monitor-clear` 之间的少量启动字节会被清掉，结论里如有必要可注明。

### 典型闭环示例

```bash
# 0. 接线引导（必须）：生成引脚方案，并由 AI 一步步提示用户连接 DUT → Pico 2
#    同时确认 reset 脚和串口日志线；有串口时再做 UART0 bridge 接线
python "<skill_dir>/scripts/hw_nerve_cli.py" wire --protocol i2c
python "<skill_dir>/scripts/hw_nerve_cli.py" wire --protocol uart --mode bridge --port 0
# → 按返回的 steps 一次一条发给用户，等用户确认每根线接好；再按 verify.command 自检

# 1. 确认设备
python "<skill_dir>/scripts/hw_nerve_cli.py" scan

# 1b. 有串口打印时先后台启动监测，再询问是否复位
#     uart monitor 要后台运行，不要前台等待它结束
python "<skill_dir>/scripts/hw_nerve_cli.py" uart monitor --port 0 --baud <baud> --out uart0.log
python "<skill_dir>/scripts/hw_nerve_cli.py" uart monitor-status --port 0
# 仅当用户同意复位时才执行下面的 drive
# python "<skill_dir>/scripts/hw_nerve_cli.py" drive level --pin <RST> --level low --hold-ms 100
# 复位后立刻清空；本轮不复位也要在开始时清空
python "<skill_dir>/scripts/hw_nerve_cli.py" uart monitor-clear --port 0
# 然后读取 uart0.log 看启动日志。RST/baud 必须换成用户确认值
# 若启动日志正常（有预期启动打印、无乱码/明显丢字节），不要 capture GP18/GP19

# 2. 仅当串口日志异常时，才先停监测再执行下面三步。日志正常则整段跳过，不要抓 GP18/GP19
# python "<skill_dir>/scripts/hw_nerve_cli.py" uart monitor-stop --port 0
# python "<skill_dir>/scripts/hw_nerve_cli.py" capture --pins GP18,GP19 --rate 10M --window-ms 10 --save boot.nrv
# python "<skill_dir>/scripts/hw_nerve_cli.py" decode boot.nrv --protocol uart --baud <baud> --pin GP19 --vcd boot.vcd --out boot.decode.json
# python "<skill_dir>/scripts/hw_nerve_cli.py" analyze boot.nrv --pins GP18,GP19 --glitch-us 0.5 --edges
# I2C 异常定位：decode 结果包含 transactions + timing(SCL 频率/高低温/建立保持) + bus(空闲电平/起止计数) + violations(NACK/incomplete/no_stop，带 sample/time)
# --context-edges 4 为每个 violation 附带前后各 4 个边沿的小片段（不拉整段原始波形）
python "<skill_dir>/scripts/hw_nerve_cli.py" decode i2c.nrv --protocol i2c --scl GP2 --sda GP3 --context-edges 4

# 紧凑边沿/RLE（体积只随跳变数增长）：events=多脚统一 delta 流；rle=每脚 [level, duration_samples]
python "<skill_dir>/scripts/hw_nerve_cli.py" edges i2c.nrv --pins GP2,GP3
python "<skill_dir>/scripts/hw_nerve_cli.py" edges i2c.nrv --pins GP2,GP3 --mode rle --window-us 4200 4350

# 4. 模拟按键：GP6 拉低 120ms 后释放（默认自动释放/解除武装）
python "<skill_dir>/scripts/hw_nerve_cli.py" drive level --pin GP6 --level low --hold-ms 120

# 5. 输出一段自定义波形：GP6 低 1ms → 高 1ms → 低 1ms
python "<skill_dir>/scripts/hw_nerve_cli.py" drive play --pins GP6 --pattern "0@1ms,1@1ms,0@1ms"

# 6. 读电压
python "<skill_dir>/scripts/hw_nerve_cli.py" voltage --ch 0 --samples 8 --min-v 3.0 --max-v 3.6

# 7. 监测运行时仍可发送；回显和后续打印都在 uart0.log
python "<skill_dir>/scripts/hw_nerve_cli.py" uart send --port 0 --baud <baud> --data "AT" --newline crlf

# 8. 测试结束后读 uart0.log，分析时与波形/verdict 对照，然后停止监测
python "<skill_dir>/scripts/hw_nerve_cli.py" uart monitor-stop --port 0
```

## 测试计划 `plan.yaml`

一次 `run` 完成：目标检查 → 采集 → 一个或多个解码 → 多条期望判定，输出 `verdict` 与逐条 `checks[]`。`run` 本身不负责复位和收串口日志。若 DUT 有串口打印，本轮开始前就要让 `uart monitor` 在后台运行。若这次 `run` 是本轮正式测试的开始，Agent 必须先按“测试前复位与串口日志”询问是否复位；仅当用户同意且本轮尚未复位时才执行复位，然后立刻 `uart monitor-clear`。分析时对照本轮日志文件。测试中途的后续 `run` 不要再次复位，除非用户要求开始新一轮测试。CDC 日志口数据正常时，不要 `run` 一份采集 GP18/GP19 的 UART 波形计划；那种计划只在 CDC 日志异常后、并且已经 `uart monitor-stop` 时使用。旁听 UART 的短抓解码另做，脚位用实际旁听脚，不受“CDC 日志正常”跳过条件影响。

```yaml
name: uart-boot-check
target:
  board: pico2                 # 可选：校验 board_id；也可写 board_id: 1 或 fw_version: "1.0.0"
signals:
  - {name: target_tx, pin: GP19}  # 仅 CDC 日志异常时使用；日志正常则不要跑本计划
  - {name: btn, pin: GP6}
capture:
  pins: [target_tx]
  rate_hz: 10M
  window_ms: 10
  trigger: {type: falling, pin: target_tx, pretrigger_us: 300}
decode:
  protocol: uart
  pin: target_tx
  baud: 115200                   # 示例波特率，必须换成用户确认值
expect:
  - {type: no_overflow}
  - {type: trigger_seen}
  - {type: decoded_clean}
  - {type: decoded_contains, text: "boot ok"}
  - {type: pin_level, pin: target_tx, level: high, at: end}
```

- `signals` 可把名字映射到引脚，`pins` / `trigger.pin` / `decode.pin` / `expect[].pin` 都可引用信号名。
- `decode` 可以是单个映射或列表；多条解码时在期望里用 `decode: <索引>` 或 `protocol: <协议>` 选择。
- 常用期望类型：
  - 采集：`no_overflow`、`trigger_seen`
  - 解码：`decoded_contains`（`text`/`hex`）、`decoded_equals`、`decoded_regex`、`decoded_length`、`decoded_clean`
  - 波形：`pin_edges`（`min`/`max`/`equals`、`edge`）、`pin_level`（`level`、`at: start|end|trigger|<索引>`）、`pin_pulse`（`level`、`min_us`/`max_us` 或 `min_ms`/`max_ms`）
  - 电压：`voltage_between`（`ch`、`min_v`/`max_v`）
- 离线复现：去掉 `capture`，在 `decode` 里写 `input: some.nrv`（相对 plan 文件路径）。
- 产物：CLI `--save/--vcd/--csv` 或计划里的 `artifacts: {nrv: ..., vcd: ..., csv: ...}`；返回的 `artifacts` 列出生成的文件。

完整字段与输出 JSON 结构见 [references/cli.md](references/cli.md)；接线步骤模板与电气注意事项见 [references/wiring.md](references/wiring.md)；协议命令/字段速查见 [references/protocol.md](references/protocol.md)；扩展协议解码器/期望类型/硬件 profile 见 [references/extending.md](references/extending.md)；示例计划见 [templates/plan.yaml](templates/plan.yaml)，硬件 profile 模板见 [templates/profile.json](templates/profile.json)。

## 判定与输出约定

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

- `verdict`: `pass`（全部 checks 通过或命令无检查且成功）、`fail`（命令成功但有 check 未通过）、`error`（`ok:false`，看 `error.code`/`error.message`/`error.details`）。
- 错误码包括协议状态码（`EINVAL`、`EBUSY`、`EPERM`、`EOVERFLOW`、`ETIMEDOUT`…）以及 CLI 层：`ENODEV`、`ENOENT`、`EDECODE`、`ENODATA`、`EIO`、`EUNSUPPORTED`、`EPROTOCOL`、`EINTERNAL`。

## 常见排查

- `scan` 返回 `ENODEV`：确认固件正在运行（`pico2/README.zh.md`）、USB 已连接；需要烧录时用 `pico2/tools/flash.py`。
- `SET_PIN` 返回 `EBUSY`：引脚被别的功能占用；先 `drive release --pin GPx` 或等待会话结束/复位设备。
- `GPIO_WRITE`/输出返回 `EPERM`：未武装；CLI 的 `drive` 命令会自动 `OUT_ARM` 并在结束后解除。
- 触发采集返回 `ETIMEDOUT`：目标信号没有出现指定边沿；确认接线/触发极性，或把 `--trigger none` 并直接抓固定窗口看电平。
- 解码为空：采样率过低（提高 `--rate`）、波特率/极性不对、或选错引脚（确认窗口内 bit 映射：`bit = pin - pins[0]`）。
- 复位后 DUT 无反应：确认 RST 脚、低有效极性和 100 ms 脉宽；看复位后串口是否出现启动日志。
- 串口日志为空：确认 UART 交叉接线、波特率、DUT 是否真的在打印；`uart monitor` 返回 `EUNSUPPORTED` 时检查 `pyserial`。`uart monitor-status` 若 `stale:true`，先 `uart monitor-stop` 清理残留占用。日志异常时再停监测并释放 UART，采集对应 TX/RX 脚看波形。
- UART 收发正常：不要再为查时序去抓该路 UART 波形。
- 监测运行中 `uart read` 返回 `EBUSY`：改读对应的 `uart0.log` / `uart1.log`。
- 波形正常但功能失败：优先对照同一时间段的串口报错、断言和启动阶段日志。
