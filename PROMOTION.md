# HW Nerve 推广素材包 / Launch Pack

Repo: https://github.com/Xinkerr/hw_nerve

---

## 0. GitHub 仓库主页设置（先做，转化率最高）

**About 描述（英文，建议直接填）：**

> Give your AI agent a hardware nerve ending: a Pico 2 (RP2350) USB probe + Python CLI + Agent Skill to capture/decode UART·SPI·I2C·1-Wire, drive GPIO/PIO waveforms, read ADC, bridge 2 UARTs, and run plan.yaml with JSON verdicts.

**Topics（GitHub 标签）：**

```
pico2 rp2350 raspberry-pi-pico usb-probe logic-analyzer waveform-capture
uart spi i2c onewire gpio pio adc claude-code cursor codex agent-skill
hardware-debugging embedded ai-agent
```

**Release：** 打一个 `v0.1.0` tag 并写 Release Notes（GitHub 会推送给关注者，也方便别人引用版本）。

**社交预览图：** 仓库 Settings → Social preview 上传一张图（建议：Pico 2 + 接线照片 + 一句 "Give your AI hands for hardware"）。

---

## 1. 一句话卖点（Slogan 备选）

- EN: **Give your AI agent hands for hardware — see signals, drive pins, close the debug loop.**
- EN: **A Pico 2 USB probe + Agent Skill: capture → decode → verdict → retry, all from your AI coding agent.**
- CN: **给 AI Agent 装一根"硬件神经末梢"：Pico 2 探针 + Skill，抓波形、解协议、打时序、量电压，闭环调试。**
- CN: **不用再手动翻示波器：让 Claude Code / Cursor / Codex 直接看电平、抓 UART、驱动 GPIO。**

---

## 2. Hacker News — Show HN

**Title:**
`Show HN: HW Nerve – a Pico 2 USB probe that gives AI agents hands for hardware`

**Body:**
```
I've been building a hardware debugging probe around the Pico 2 (RP2350) and wanted to share it.

HW Nerve is three things in one repo:
- Bare-metal RP2350 firmware over USB FS: 1–32 pin sampling at 1 kS/s–75 MS/s with edge trigger
  and pre-trigger, PIO waveform output on any pins, 3× 12-bit ADC channels, 2 UART CDC bridges.
- A Python CLI (Windows uses built-in WinUSB, no driver; Linux/macOS via pyusb) with a single
  JSON output contract: capture / decode / analyze / drive / uart / voltage / run.
- An Agent Skill (works with Claude Code, Cursor, Codex) that teaches the model to wire the DUT
  guide-style, capture, decode UART/SPI/I2C/1-Wire, check expectations, and retry — a
  capture → decode → verdict → retry loop driven from a plan.yaml test plan.

Safety is firmware-enforced: pins stay Hi-Z until claimed, outputs must be explicitly armed,
and every drive command has a max-duration cap.

Protocol decode runs on the PC so adding decoders/checks doesn't touch firmware or CLI core.

Repo (GPL-3.0): https://github.com/Xinkerr/hw_nerve
I'd love feedback on the protocol spec, the Skill flow, and what decoders/boards to add next.
```

**发帖建议：** 周二至周四美国东部时间 8–10 AM 发。标题不加感叹号，回复每条评论要快。准备一个 20–30 秒 GIF 放在评论区或 README 顶部。

---

## 3. Reddit — r/embedded（也可改编发 r/raspberry_pi / r/ECE / r/AskElectronics）

**Title:**
`HW Nerve: open-source Pico 2 (RP2350) USB probe + Agent Skill for AI-assisted hardware debugging`

**Body:**
```
Sharing an open-source project I've been working on: HW Nerve.

It turns a Pico 2 into a USB "nerve ending" for a PC / AI Agent:
- See: 1–32 pin digital capture, 1 kS/s–75 MS/s, edge trigger + pre-trigger; decode UART / SPI / I2C / 1-Wire on the PC
- Act: GPIO level + PIO arbitrary waveform output (simulate button / reset / protocol timing)
- Measure: 3× 12-bit ADC channels
- Talk: 2 hardware UARTs bridged over CDC
- Close the loop: plan.yaml → capture → decode → checks[] → verdict (JSON, exit code 0/1/2) → retry

It ships with a Skill so Claude Code / Cursor / Codex can drive the CLI, including a step-by-step
wiring guide before it touches anything. Firmware interlocks keep pins Hi-Z until claimed and
cap output duration.

Firmware is bare-metal Pico SDK; CLI is stdlib-only on Windows (WinUSB via ctypes), pyusb on Linux/macOS.

Repo + protocol spec + architecture docs: https://github.com/Xinkerr/hw_nerve

Feedback welcome — especially on the protocol frame design and which decoders you'd want next.
```

---

## 4. X / Twitter thread（EN）

```
1/ Your AI coding agent can write firmware… but it can't see a single signal.

HW Nerve gives it a hardware nerve ending: a Pico 2 USB probe + Skill.
See levels/timing, drive pins, read voltage, close the loop. 🧵
https://github.com/Xinkerr/hw_nerve

2/ What's in the box (literally one board):
• 1–32 pin capture @ 1 kS/s–75 MS/s, edge trigger + pre-trigger
• PIO waveform output on any pins
• 3× 12-bit ADC
• 2 UART CDC bridges
Bare-metal RP2350 firmware, USB FS.

3/ The Agent Skill is the fun part:
capture → decode → checks[] → verdict (JSON) → retry.
Works with Claude Code, Cursor, Codex.
Decoders live on the PC, so adding UART/SPI/I2C/1-Wire/custom protocols is a registry change.

4/ It won't fry your board:
• Pins Hi-Z until claimed
• Outputs must be explicitly armed
• Every drive has a max-duration cap
• Step-by-step wiring guide before first capture

5/ Install (Claude Code):
/plugin marketplace add Xinkerr/hw_nerve
/plugin install hw-nerve@hw-nerve

Or drop skills/hw-nerve-pico2 into ~/.cursor/skills or ~/.codex/skills.
GPL-3.0, PRs and feedback welcome: https://github.com/Xinkerr/hw_nerve
```

---

## 5. Mastodon / Fosstodon（EN 短帖）

```
HW Nerve — open-source hardware nerve ending for AI-assisted debugging.

Pico 2 (RP2350) USB probe: 1–32 pin capture up to 75 MS/s, PIO waveform output, 3× 12-bit ADC,
2 UART CDC bridges. Pair it with the Agent Skill (Claude Code / Cursor / Codex) and let your
agent run capture → decode → verdict → retry loops.

Windows: zero deps (WinUSB). Linux/macOS: pyusb. GPL-3.0.
https://github.com/Xinkerr/hw_nerve
#embedded #rp2350 #raspberrypipico #opensource #AIagents
```

---

## 6. V2EX（中文，节点：分享创造 / 硬件）

**标题：** `开源了一个给 AI Agent 用的硬件探针：Pico 2 + CLI + Skill，让 Claude Code 能抓波形解协议`

**正文：**
```
最近做了一个小硬件项目 HW Nerve，Pico 2（RP2350）USB 探针 + 主机 Python CLI + Agent Skill。

想法很简单：AI 写嵌入式代码很在行，但它"看不到"板子上的信号。HW Nerve 给它一根神经末梢：

读（感觉神经）
- 1–32 脚数字采样，1 kS/s–75 MS/s，边沿触发 + 预触发
- PC 端解码 UART / SPI / I2C / 1-Wire（解码器注册表驱动，加新协议不用改 CLI 核心）

写（运动神经）
- GPIO 电平 + PIO 任意时序波形输出（模拟按键 / 复位 / 协议时序）
- 上电默认 Hi-Z，输出必须显式 arm，且有时长上限，降低烧板风险

量 + 说
- 3 路 12 位 ADC
- 2 路硬件 UART 经 CDC 桥接

闭环
- plan.yaml 测试计划 → capture → decode → checks[] → verdict，全程 JSON 输出
- Skill 会先一步步带你接线（GND 先接，每根线等确认），再开始采集
- 支持 Claude Code / Cursor / Codex

Windows 10/11 用内置 WinUSB，不用装驱动；Linux/macOS 需要 pyusb。

仓库（GPL-3.0）：https://github.com/Xinkerr/hw_nerve
协议规范：pico2/docs/spec.md

欢迎拍砖，尤其是协议帧设计和接下来该支持什么解码器 / 什么开发板。
```

---

## 7. 掘金 / 知乎 / 少数派（长文框架，标题）

- 掘金标题：`给 AI Agent 装一根"硬件神经末梢"：我用 Pico 2 做了一个 AI 闭环调试探针`
- 知乎标题：`AI 能写固件，却看不到信号——于是我做了个 Pico 2 USB 探针`
- 少数派标题：`HW Nerve：一块 Pico 2，让你的 AI 助手能抓波形、解协议、点引脚`

长文结构（把 README 里的表搬过来即可）：
1. 痛点：AI 调试嵌入式靠"猜"，没有观测手段
2. 方案总览：读 / 写 / 量 / 说 / 闭环（一张架构图）
3. 硬件能力表（采样、输出、ADC、UART、GPIO 模式）
4. Demo：一段真实对话 + plan.yaml + JSON verdict 截图
5. 安全设计：Hi-Z、OUT_ARM、max-ms 上限、接线确认流程
6. 架构亮点：解码在 PC 侧、注册表驱动、协议帧格式、ADR 文档
7. 怎么装：Claude Code / Cursor / Codex 三种方式
8. 路线图 + 求 Star / 求 PR

---

## 8. 即刻 / 朋友圈 / 小红书（短）

```
给 AI 装了一根"硬件神经末梢"。

Pico 2 做 USB 探针 + 一个 Agent Skill，Claude Code 可以自己抓波形、解 UART/SPI/I2C、
驱动 GPIO 打时序、量电压，再按 plan.yaml 跑"采集→解码→判定→重试"的闭环。

开源了（GPL-3.0）：github.com/Xinkerr/hw_nerve
求个 Star ⭐
```

---

## 9. Demo 素材怎么拍（最影响点击率）

1. **30 秒 GIF/视频**（放 README 顶部 + 帖子里）：
   - 0–5s：接线镜头（Pico 2 插 USB，几根杜邦线到目标板）
   - 5–10s：对 AI 说 "帮我抓一下 UART 日志，115200，看看有没有启动失败"
   - 10–20s：AI 输出 `wire` 接线步骤 → `capture` + `decode` → JSON `verdict` 高亮
   - 20–30s：改一个条件再 `run plan.yaml`，verdict 变 pass
2. **静态截图**：终端里 `decode` 出的 SPI/UART 时序 + JSON verdict 一屏，比纯文字有说服力。
3. **对比图**：左边"以前：示波器 + 手动读", 右边"现在：一句话 + Agent 闭环"。

---

## 10. 发布顺序 & 清单

- [ ] GitHub About / topics / `v0.1.0` Release / Social preview（见第 0 节）
- [ ] README 顶部加 demo GIF（转化第一要素）
- [ ] 先发英文：Show HN → X thread → r/embedded（隔天发，避免刷屏）
- [ ] 再发中文：V2EX → 掘金 / 知乎长文 → 即刻 / 朋友圈
- [ ] 提交到 awesome 列表（搜 `awesome-embedded`、`awesome-claude-code`、`awesome-mcp` 相关仓库发 PR）
- [ ] Hackaday.io 建项目页（贴标题图 + 链接）
- [ ] 给 2–3 个嵌入式 / AI 博主发一句私信介绍（直接给链接 + 一句它解决什么）
- [ ] 发完后 24h 内回复所有评论；把高频问题补进 README FAQ
