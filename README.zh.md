# HW Nerve

[![License: GPL-3.0-or-later](https://img.shields.io/badge/license-GPL--3.0--or--later-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
[![Board: Pico 2 (RP2350)](https://img.shields.io/badge/%E5%BC%80%E5%8F%91%E6%9D%BF-Pico%202%20(RP2350)-red.svg)](pico2/)
[![Skills: Claude Code · Cursor · Codex](https://img.shields.io/badge/skills-Claude%20Code%20%C2%B7%20Cursor%20%C2%B7%20Codex-7c3aed.svg)](skills/hw-nerve-pico2/)

[English](README.md) | 中文

面向 AI 辅助调试的**硬件神经末梢**：Pico 2（RP2350A）USB 探针 + 主机侧 Python CLI + Agent Skill。  
像感觉神经一样"读"被测板（电平/时序/电压），像运动神经一样"写"被测板（电平/波形/协议），由 PC / AI Agent 完成协议解码、判定与闭环调试。

- 固件、协议规范与测试脚本：[pico2/](pico2/)（详见 [pico2/README.zh.md](pico2/README.zh.md)、[pico2/docs/spec.md](pico2/docs/spec.md)、[pico2/docs/architecture.md](pico2/docs/architecture.md)）
- AI Skill 与内置 CLI：[skills/hw-nerve-pico2/](skills/hw-nerve-pico2/)（详见 [skills/hw-nerve-pico2/SKILL.md](skills/hw-nerve-pico2/SKILL.md)；英文：[SKILL.en.md](skills/hw-nerve-pico2/SKILL.en.md)）

## 目录结构

```
.
├── .claude-plugin/
│   ├── plugin.json          # Claude Code 插件清单（本仓库即单插件仓库；其他客户端可忽略）
│   └── marketplace.json     # Claude Code / 兼容市场清单（source = 仓库根目录）
├── skills/
│   └── hw-nerve-pico2/      # 自包含 Skill（Pico 2 板型）：SKILL.md + CLI + 文档 + 模板 + 测试
│       ├── SKILL.md
│       ├── SKILL.en.md
│       ├── scripts/         # hw_nerve_cli.py + hwnerve/ 包（WinUSB 零依赖；Linux/macOS 用 pyusb；UART 需 pyserial）
│       ├── references/      # CLI 参考、协议速查、扩展指南（另有 *.en.md）
│       ├── templates/       # plan.yaml / plan.en.yaml / profile.json 示例
│       └── tests/           # 离线单元测试
├── pico2/                   # 固件源码、主机工具、协议/架构文档
└── LICENSE                  # GNU GPL v3
```

## 安装 Skill

Skill 名：`hw-nerve-pico2`（本仓库为 Pico 2 板型；以后可并列 `hw-nerve-pico3` 等）。  
`skills/hw-nerve-pico2/` 是自包含目录，Claude Code、Cursor、Codex 都可以安装同一份 Skill。

### 通用方法：复制到当前客户端的 skills 目录

```bash
git clone https://github.com/Xinkerr/hw_nerve
# 把 skills/hw-nerve-pico2 复制或软链接到当前客户端的 Skill 目录
```

| 客户端 | 个人 Skill 目录 |
|---|---|
| Claude Code | `~/.claude/skills/hw-nerve-pico2`（Windows：`%USERPROFILE%\.claude\skills\hw-nerve-pico2`） |
| Cursor | `~/.cursor/skills/hw-nerve-pico2`（Windows：`%USERPROFILE%\.cursor\skills\hw-nerve-pico2`） |
| Codex | `~/.codex/skills/hw-nerve-pico2`（Windows：`%USERPROFILE%\.codex\skills\hw-nerve-pico2`） |

也可以直接对当前 AI 说：“把 `github.com/Xinkerr/hw_nerve` 的 `skills/hw-nerve-pico2` 安装到我的 skills 目录。”  
装好后新开会话生效。之后提到“抓波形 / 解码 UART / 模拟按键 / HW Nerve”即可触发该 Skill。

调用 CLI 时，Agent 必须把 `<skill_dir>` 换成**当前这份 `SKILL.md` 所在目录的绝对路径**，例如：

```bash
python "<skill_dir>/scripts/hw_nerve_cli.py" scan
```

不要把 `<skill_dir>` 原样拿去执行，也不要依赖某个客户端专用占位符。CLI 入口不依赖当前工作目录。

### Claude Code

仓库同时提供 Claude Code 插件市场清单（`.claude-plugin/marketplace.json`）和单插件清单（`.claude-plugin/plugin.json`）。通过插件安装后，调用名为 `/hw-nerve:hw-nerve-pico2`。

从市场安装：

```text
/plugin marketplace add Xinkerr/hw_nerve
/plugin install hw-nerve@hw-nerve
```

例如仓库地址为 `github.com/Xinkerr/hw_nerve` 时：

```text
/plugin marketplace add Xinkerr/hw_nerve
/plugin install hw-nerve@hw-nerve
```

直接从仓库安装（Claude Code v2.1.337+）：

```text
/plugin install Xinkerr/hw_nerve
```

也可以按上面的通用方法，复制到 `~/.claude/skills/hw-nerve-pico2`。

### Cursor

推荐复制到个人 Skill 目录：

Linux / macOS：

```bash
git clone https://github.com/Xinkerr/hw_nerve
mkdir -p ~/.cursor/skills
cp -a hw_nerve/skills/hw-nerve-pico2 ~/.cursor/skills/hw-nerve-pico2
```

Windows PowerShell：

```powershell
git clone https://github.com/Xinkerr/hw_nerve
New-Item -ItemType Directory -Force -Path "$env:USERPROFILE\.cursor\skills" | Out-Null
Copy-Item -Recurse -Force hw_nerve\skills\hw-nerve-pico2 "$env:USERPROFILE\.cursor\skills\hw-nerve-pico2"
```

也可以把该仓库加为 Cursor 插件市场。`marketplace add` 只登记市场源，装好后仍建议确认 Skill 已出现在 Cursor 的 skills 列表中；如果没有出现，改用上面的复制方法。

```bash
cursor-agent plugin marketplace add https://github.com/Xinkerr/hw_nerve.git
```

例如：

```bash
cursor-agent plugin marketplace add https://github.com/Xinkerr/hw_nerve.git
```

### Codex

推荐复制到个人 Skill 目录：

Linux / macOS：

```bash
git clone https://github.com/Xinkerr/hw_nerve
mkdir -p ~/.codex/skills
cp -a hw_nerve/skills/hw-nerve-pico2 ~/.codex/skills/hw-nerve-pico2
```

Windows PowerShell：

```powershell
git clone https://github.com/Xinkerr/hw_nerve
New-Item -ItemType Directory -Force -Path "$env:USERPROFILE\.codex\skills" | Out-Null
Copy-Item -Recurse -Force hw_nerve\skills\hw-nerve-pico2 "$env:USERPROFILE\.codex\skills\hw-nerve-pico2"
```

若当前 Codex 环境带有官方 skill-installer，也可以调用 Codex 自带脚本，不要在 `hw_nerve` 仓库根目录执行下面这条：

```bash
python ~/.codex/skills/.system/skill-installer/scripts/install-skill-from-github.py --repo Xinkerr/hw_nerve --path skills/hw-nerve-pico2
```

装好后重启 Codex 会话。

> 第三方工具 `npx skills add <owner>/hw_nerve --skill hw-nerve-pico2`（Vercel Labs）也可用于安装到多种客户端。

## 使用要求

- **Windows 10/11**：Vendor 接口内置 WinUSB 后端，免驱
- **Linux / macOS**：`pip install pyusb`（libusb 后端，claim 厂商接口 0）；Linux 需授予 VID `1209` / PID `0002` 设备权限
- 已烧录 HW Nerve 固件的 Pico 2 探针及电平前端
- Python 3.10+；`uart send/read/monitor` 需要 `pyserial`（`pip install pyserial`）
- 可选：`--config profile.json` 或 `HW_NERVE_PROFILE` 覆盖默认引脚映射与安全上限（模板 [skills/hw-nerve-pico2/templates/profile.json](skills/hw-nerve-pico2/templates/profile.json)）；`HW_NERVE_USB_BACKEND=winusb|libusb` 可强制 USB 后端

## 直接运行 CLI（不通过 AI 客户端）

```bash
python skills/hw-nerve-pico2/scripts/hw_nerve_cli.py scan
python skills/hw-nerve-pico2/scripts/hw_nerve_cli.py capture --pins GP19 --rate 10M --window-ms 10 --save cap.nrv
python skills/hw-nerve-pico2/scripts/hw_nerve_cli.py decode cap.nrv --protocol uart --baud 115200
python skills/hw-nerve-pico2/scripts/hw_nerve_cli.py run skills/hw-nerve-pico2/templates/plan.yaml
```

所有命令输出结构化 JSON（`verdict` / `checks[]` / `decoded` / `artifacts` / `data`），退出码：`0` pass、`1` fail、`2` error。  
协议解码器与期望类型均为注册表驱动，新增协议/检查无需改 CLI 核心；硬件默认引脚与安全上限可用 profile 覆盖（见 [references/extending.md](skills/hw-nerve-pico2/references/extending.md)）。

## 测试

```bash
python skills/hw-nerve-pico2/tests/test_cli.py   # Skill CLI 离线单元测试（无需硬件）
```

固件构建、烧录与硬件回环测试见 [pico2/README.zh.md](pico2/README.zh.md)。

## 开源协议

Copyright (C) 2026 Xinkerr

本项目采用 GNU General Public License v3.0 或更高版本。全文见 [LICENSE](LICENSE)。
