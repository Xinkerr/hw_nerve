---
name: hw-nerve-pico2
description: 使用 HW Nerve（Pico 2 USB 硬件探针）做嵌入式黑盒调试：扫描设备、采集数字波形、在 PC 端解码 UART/SPI/I2C/1-Wire、输出电平或任意时序激励（按键/复位/协议模拟）、UART CDC 透传收发、ADC 电压测量，并用 plan.yaml 测试计划输出 JSON + verdict 判定。当用户需要抓取或解码硬件信号、验证时序/启动日志、模拟按键或复位、读取电压、或做"抓取-解码-判定-重试"闭环调试时使用。
allowed-tools: Bash(python "${CLAUDE_SKILL_DIR}/scripts/hw_nerve_cli.py" *)
---

# HW Nerve — 硬件神经末梢调试 Skill

HW Nerve 是一块由 PC / AI Agent 驱动的 USB 探针：**看**（数字采样 + PC 端协议解码）、**动**（GPIO / PIO 波形输出）、**测**（ADC 电压）、**通**（2 路 UART 透传）。

本 Skill 自带一个自包含的 Python CLI（`scripts/hw_nerve_cli.py`；Windows 下零第三方依赖，Linux/macOS 的 USB 传输需要 `pyusb`，`uart send/read` 需要 `pyserial`）。**Agent 只通过 Bash 调用这个 CLI，不直接解析原始采样数据。**

## 第一步：接线引导（必须，优先于任何采集/输出）

在第一次 `capture` / `uart` / `drive` / `voltage` 之前，先完成**被调试设备（DUT）↔ Pico 2 的接线引导**。默认、也是推荐的方式：**由 AI 给出引脚分配，并一步一步提示用户把 DUT 的每根线接到 Pico 2 的具体引脚，每步等用户确认后再继续。**

流程：

1. **确认 DUT 信号信息**（可先从用户描述推断，不确定就问）：信号名与含义（如 SCL/SDA、TX/RX、SCK/MOSI/MISO/CS）、方向、逻辑电平（1.8/2.5/3.3/5V）、是否开漏/需要上拉、探针是只旁听还是需要主动输出。
2. **生成接线方案**：调用 `wire` 命令获取规范的引脚映射和逐条接线步骤（自动避开 UART/ADC/调试引脚；自定义 `--pin-map` 可固定引脚）：
   ```bash
   python "${CLAUDE_SKILL_DIR}/scripts/hw_nerve_cli.py" wire --protocol i2c
   ```
   （`--protocol uart` 可加 `--mode bridge` 做 UART 透传；`spi` / `onewire` / `custom --signal CLK:in --signal DATA:in`）
3. **一步一步提示用户接线**：把返回的 `steps` **一次只发一条**（先 GND 共地，然后每根信号线），说明"DUT 的 X → Pico 2 的 GPn、功能/方向、注意点"；**每发一步就停下来等用户确认/说"接好了"**，不要一次把整张表丢给用户后直接开始抓取。示例话术：
   > 第 1 步：先把被调试设备的 GND 接到 Pico 2 的 GND（必须共地）。接好后告诉我。
   > 第 2 步：把被调试设备的 SCL 接到 Pico 2 的 GP2（PIO 高阻监听，I2C 需要外部上拉）。接好后告诉我，我们再接下一根。
4. **以用户实际接线为准**：用户说接在别的引脚或跳过了某根线时，更新后续命令参数（`--pins` / `--scl --sda` / `--tx-pin --rx-pin`）或重新 `wire --pin-map "SCL=GP4,SDA=GP5"`；任何改线后重新确认。
5. **接完先自检**：按 `wire` 返回的 `verify.command`（或 `scan`/`status`）抓 1–2 ms 看空闲电平，确认没有 stuck、反接、电平异常，再进行正式 `capture`。
6. **安全提示**：1.8–5.0V 逻辑范围（ADC GP26–28 仅 0–3.3V，超压必须分压/电平转换）；必须共地；不要将探针 3V3 与目标板电源直接并联；包含探针输出线的方案（`drive`/UART bridge）要先得到用户确认再武装输出。

详细接线模板和电气注意事项见 [references/wiring.md](references/wiring.md)。

## 运行环境

- **Windows 10/11**：内置 WinUSB 后端（ctypes），免驱
- **Linux / macOS**：`pip install pyusb`（libusb 后端）；Linux 需给予 VID `1209` / PID `0002` 设备读写权限（如 udev 规则 `SUBSYSTEM=="usb", ATTR{idVendor}=="1209", ATTR{idProduct}=="0002", MODE="0666"`）
- Python 3.10+；`uart send/read` 还需要 `pyserial`（`pip install pyserial`）
- 可用环境变量 `HW_NERVE_USB_BACKEND=winusb|libusb` 强制指定 USB 后端；多设备时用 `HW_NERVE_USB_SERIAL=<序列号>` 选择设备
- **运行路径（跨 AI 客户端通用）**：命令中的 `${CLAUDE_SKILL_DIR}` 在 Claude Code 中会自动替换为本 Skill 的绝对路径；其他 AI 客户端（Codex / Cursor 等）请用"本 SKILL.md 所在目录"替换它（仓库中为 `skills/hw-nerve-pico2`），或直接写绝对路径 `python <skill_dir>/scripts/hw_nerve_cli.py <command> ...`。**不依赖当前工作目录**
- **硬件 profile（通用化配置）**：默认值对应标准 Pico 2 接线；不同板型/接线用 `--config profile.json` 或环境变量 `HW_NERVE_PROFILE` 覆盖 ADC/UART 默认引脚、GPIO 数量、驱动安全上限和默认采样参数（模板 `templates/profile.json`）。任意命令仍可用 `--pin/--tx-pin/--rx-pin` 等显式参数覆盖

## 核心规则（必须遵守）

1. **先 `scan` 确认设备**：没有设备时返回 `ok:false, error.code:"ENODEV"`（退出码 2），不要盲目重试烧录或改接线。
2. **一次只运行一个设备命令**：两个 CLI 进程同时访问同一探针会抢占 USB 接口导致超时或丢帧。
3. **闭环顺序**：`capture`（或 `uart capture`）抓波形 → `decode` 解码（UART/SPI/I2C/1-Wire 都带 `timing` 时序统计与 `violations` 异常定位）→ 必要时 `analyze` 看电平/边沿/脉宽/毛刺 → 看 `verdict` / `checks[]` → 调整激励或固件 → 再抓取。不要自己读 `.nrv` 原始字节。
4. **所有输出都是 JSON**：退出码 `0` = pass，`1` = verdict fail（命令本身成功但期望未满足），`2` = error（参数/设备/超时）。始终检查 `ok`、`verdict`、`checks[]`、`error.code`。
5. **安全默认值**（固件强制的联锁）：
   - 上电/断连/复位全部 Hi-Z；引脚必须先 `SET_PIN`；输出前必须 `OUT_ARM`。
   - `drive level` / `drive play` 默认在操作后释放引脚并解除武装，且带 `--max-ms` 安全上限（level 默认 10 s，play 默认 5 s）；超过上限直接报 `EINVAL`，除非显式调大 `--max-ms`。
   - `uart` 默认结束后禁用 UART 并释放引脚（`--keep` 可保留）。
   - 采集失败/超时会尽量停止会话并释放引脚。
6. **超时语义**：所有命令有超时；触发式采集在超时内没看到指定边沿会返回 `ETIMEDOUT`，并附上触发配置和超时值。
7. **采样率经验值**：采样率 ≥ 10× 信号基频才稳。UART 推荐 ≈ 20× 波特率（`uart capture` 默认自动取 1–10 MS/s）；SPI/I2C 用 10–50 MS/s 短窗口（受 256 KB 缓冲限制，窗口 5–25 ms）。
8. **引脚优先级**（默认 profile，Pico 2 / RP2350A）：ADC0/1/2 = GP26/27/28；UART0 TX/RX = GP18/19；UART1 TX/RX = GP20/21；其余引脚可用于 PIO 输入/输出/GPIO。不同板型/接线用 `--config` 覆盖默认值。同一引脚同一时刻只能属于一个功能（冲突返回 `EBUSY`）。

## 命令速查

| 命令 | 用途 | 典型调用 |
|---|---|---|
| `scan` | 发现设备、握手、板型/固件/状态、CDC 串口 | `python "${CLAUDE_SKILL_DIR}/scripts/hw_nerve_cli.py" scan` |
| `status` | 状态、计数器、引脚电平/占用 | `python "${CLAUDE_SKILL_DIR}/scripts/hw_nerve_cli.py" status` |
| `wire` | 调试前接线引导：生成 DUT↔Pico2 引脚分配与逐条接线步骤 | `wire --protocol i2c` |
| `capture` | 按采样率/窗口抓数字波形，可存 `.nrv` 并直接解码/分析 | `capture --pins GP19 --rate 10M --window-ms 10 --save cap.nrv` |
| `analyze` | 波形级分析 `.nrv`：每脚初始/结束电平、边沿时间、高低脉宽统计、最短/最长脉冲、毛刺 | `analyze cap.nrv --glitch-us 0.5 --edges` |
| `edges` | 多引脚紧凑边沿流/RLE：`events` 为 delta 采样+位图，`rle` 为每脚 `[level, samples]` | `edges cap.nrv --pins GP2,GP3 --mode rle` |
| `decode` | 离线解码 `.nrv`（四种协议均含 `timing` 时序与 `violations` 异常；`--context-edges N` 附异常附近边沿片段） | `decode cap.nrv --protocol uart --baud 115200 --context-edges 4` |
| `drive` | 输出 GPIO 电平 / PIO 波形序列 / 释放 | `drive level --pin GP6 --level low --hold-ms 120` |
| `uart` | CDC 发送/读取、PIO 采样 UART TX 并解码 | `uart capture --pin GP19 --baud 115200` |
| `voltage` | ADC 电压测量（GP26–28） | `voltage --ch 0 --samples 8 --min-v 3.0 --max-v 3.6` |
| `run` | 执行 `plan.yaml` 测试计划并判定 | `run plan.yaml` |

全局选项：`--compact`（单行 JSON，可放在任意位置）、`--debug`（错误时 stderr 打印堆栈）、`--version`。

### 典型闭环示例

```bash
# 0. 接线引导（必须）：生成引脚方案，并由 AI 一步步提示用户连接 DUT → Pico 2
python "${CLAUDE_SKILL_DIR}/scripts/hw_nerve_cli.py" wire --protocol i2c
# → 按返回的 steps 一次一条发给用户，等用户确认每根线接好；再按 verify.command 自检

# 1. 确认设备
python "${CLAUDE_SKILL_DIR}/scripts/hw_nerve_cli.py" scan

# 2. 抓目标 UART TX（GP19）在下降沿触发后 10ms 的波形，采样率 10MS/s，同时保存
python "${CLAUDE_SKILL_DIR}/scripts/hw_nerve_cli.py" capture --pins GP19 --rate 10M --window-ms 10 \
    --trigger falling --trigger-pin GP19 --pretrigger-us 300 --save boot.nrv

# 3. 离线解码，或者 capture 时直接加 --protocol uart --baud 115200
python "${CLAUDE_SKILL_DIR}/scripts/hw_nerve_cli.py" decode boot.nrv --protocol uart --baud 115200 \
    --vcd boot.vcd --out boot.decode.json

# 3b. 波形级证据（定位时序/电平异常）：电平、边沿时间、脉宽统计、毛刺、时间窗口
python "${CLAUDE_SKILL_DIR}/scripts/hw_nerve_cli.py" analyze boot.nrv --pins GP19 --glitch-us 0.5 --edges
# I2C 异常定位：decode 结果包含 transactions + timing(SCL 频率/高低温/建立保持) + bus(空闲电平/起止计数) + violations(NACK/incomplete/no_stop，带 sample/time)
# --context-edges 4 为每个 violation 附带前后各 4 个边沿的小片段（不拉整段原始波形）
python "${CLAUDE_SKILL_DIR}/scripts/hw_nerve_cli.py" decode i2c.nrv --protocol i2c --scl GP2 --sda GP3 --context-edges 4

# 紧凑边沿/RLE（体积只随跳变数增长）：events=多脚统一 delta 流；rle=每脚 [level, duration_samples]
python "${CLAUDE_SKILL_DIR}/scripts/hw_nerve_cli.py" edges i2c.nrv --pins GP2,GP3
python "${CLAUDE_SKILL_DIR}/scripts/hw_nerve_cli.py" edges i2c.nrv --pins GP2,GP3 --mode rle --window-us 4200 4350

# 4. 模拟按键：GP6 拉低 120ms 后释放（默认自动释放/解除武装）
python "${CLAUDE_SKILL_DIR}/scripts/hw_nerve_cli.py" drive level --pin GP6 --level low --hold-ms 120

# 5. 输出一段自定义波形：GP6 低 1ms → 高 1ms → 低 1ms
python "${CLAUDE_SKILL_DIR}/scripts/hw_nerve_cli.py" drive play --pins GP6 --pattern "0@1ms,1@1ms,0@1ms"

# 6. 读电压
python "${CLAUDE_SKILL_DIR}/scripts/hw_nerve_cli.py" voltage --ch 0 --samples 8 --min-v 3.0 --max-v 3.6

# 7. 发 UART 并读回日志（CDC 透传）
python "${CLAUDE_SKILL_DIR}/scripts/hw_nerve_cli.py" uart send --port 0 --baud 115200 --data "AT" --newline crlf
python "${CLAUDE_SKILL_DIR}/scripts/hw_nerve_cli.py" uart read --port 0 --baud 115200 --timeout-ms 500 --idle-ms 100
```

## 测试计划 `plan.yaml`

一次 `run` 完成：目标检查 → 采集 → 一个或多个解码 → 多条期望判定，输出 `verdict` 与逐条 `checks[]`。

```yaml
name: uart-boot-check
target:
  board: pico2                 # 可选：校验 board_id；也可写 board_id: 1 或 fw_version: "1.0.0"
signals:
  - {name: target_tx, pin: GP19}
  - {name: btn, pin: GP6}
capture:
  pins: [target_tx]
  rate_hz: 10M
  window_ms: 10
  trigger: {type: falling, pin: target_tx, pretrigger_us: 300}
decode:
  protocol: uart
  pin: target_tx
  baud: 115200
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

- `scan` 返回 `ENODEV`：确认固件正在运行（`pico2/README.md`）、USB 已连接；需要烧录时用 `pico2/tools/flash.py`。
- `SET_PIN` 返回 `EBUSY`：引脚被别的功能占用；先 `drive release --pin GPx` 或等待会话结束/复位设备。
- `GPIO_WRITE`/输出返回 `EPERM`：未武装；CLI 的 `drive` 命令会自动 `OUT_ARM` 并在结束后解除。
- 触发采集返回 `ETIMEDOUT`：目标信号没有出现指定边沿；确认接线/触发极性，或把 `--trigger none` 并直接抓固定窗口看电平。
- 解码为空：采样率过低（提高 `--rate`）、波特率/极性不对、或选错引脚（确认窗口内 bit 映射：`bit = pin - pins[0]`）。
