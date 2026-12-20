# HW Nerve

面向 AI 辅助调试的**硬件神经末梢**：Pico 2（RP2350A）USB 探针 + 主机侧 Python CLI + Claude Code Skill。  
像感觉神经一样"读"被测板（电平/时序/电压），像运动神经一样"写"被测板（电平/波形/协议），由 PC / AI Agent 完成协议解码、判定与闭环调试。

- 固件、协议规范与测试脚本：[pico2/](pico2/)（详见 [pico2/README.md](pico2/README.md)、[pico2/docs/spec.md](pico2/docs/spec.md)、[pico2/docs/architecture.md](pico2/docs/architecture.md)）
- AI Skill 与内置 CLI：[skills/hw-nerve-pico2/](skills/hw-nerve-pico2/)（详见 [skills/hw-nerve-pico2/SKILL.md](skills/hw-nerve-pico2/SKILL.md)）

## 目录结构

```
.
├── .claude-plugin/
│   ├── plugin.json          # Claude Code 插件清单（本仓库即单插件仓库）
│   └── marketplace.json     # Claude Code 插件市场清单（source = 仓库根目录）
├── skills/
│   └── hw-nerve-pico2/      # 自包含 Skill（Pico 2 板型）：SKILL.md + CLI + 文档 + 模板 + 测试
│       ├── SKILL.md
│       ├── scripts/         # hw_nerve_cli.py + hwnerve/ 包（WinUSB 零依赖；Linux/macOS 用 pyusb；UART 需 pyserial）
│       ├── references/      # CLI 参考、协议速查、扩展指南
│       ├── templates/       # plan.yaml / profile.json 示例
│       └── tests/           # 离线单元测试
└── pico2/                   # 固件源码、主机工具、协议/架构文档
```

## 通过 Claude Code 安装 Skill

仓库同时是 Claude Code 插件市场（`.claude-plugin/marketplace.json`）和单插件仓库（`.claude-plugin/plugin.json`）。

Skill 名：`hw-nerve-pico2`（本仓库为 Pico 2 板型；以后可并列 `hw-nerve-pico3` 等）。通过插件安装后，Claude Code 中的 Skill 调用名为 `/hw-nerve:hw-nerve-pico2`。

**方式 A：从市场安装（推荐，兼容性最好）**

在 Claude Code 中执行：

```text
/plugin marketplace add <GitHub用户名>/hw_nerve
/plugin install hw-nerve@hw-nerve
```

例如仓库地址为 `github.com/Xinkerr/hw_nerve` 时：

```text
/plugin marketplace add Xinkerr/hw_nerve
/plugin install hw-nerve@hw-nerve
```

**方式 B：直接从仓库安装（Claude Code v2.1.337+）**

```text
/plugin install <GitHub用户名>/hw_nerve
```

**方式 C：手动 / 让 AI 复制为个人 Skill（跨 AI 客户端通用）**

```text
git clone https://github.com/<GitHub用户名>/hw_nerve
# 将 skills/hw-nerve-pico2 复制或软链接到客户端 Skill 目录
# Claude Code: %USERPROFILE%\.claude\skills\hw-nerve-pico2 或 ~/.claude/skills/hw-nerve-pico2
# 其他支持 Agent Skills 规范的客户端可放到其 skills 目录（如 .agents/skills/hw-nerve-pico2）
```

也可以直接在 Claude / 其他 AI 客户端里说"把 github.com/&lt;用户名&gt;/hw_nerve 的 skills/hw-nerve-pico2 安装到我的 skills 目录"。
装好后新开会话生效，之后提到"抓波形/解码 UART/模拟按键/HW Nerve"等即可触发该 Skill。

> 说明：`skills/hw-nerve-pico2/SKILL.md` 使用 Agent Skills 规范组织；Claude Code 加载时会把 `${CLAUDE_SKILL_DIR}` 替换为本 Skill 的绝对路径；其他客户端不会替换该占位符时，用 Skill 所在目录的绝对路径替换即可，CLI 不依赖当前工作目录。
> 第三方工具 `npx skills add <owner>/hw_nerve --skill hw-nerve-pico2`（Vercel Labs，非 Anthropic 官方）也可用于安装到多种客户端。

## 使用要求

- **Windows 10/11**：Vendor 接口内置 WinUSB 后端，免驱
- **Linux / macOS**：`pip install pyusb`（libusb 后端，claim 厂商接口 0）；Linux 需授予 VID `1209` / PID `0002` 设备权限
- 已烧录 HW Nerve 固件的 Pico 2 探针及电平前端
- Python 3.10+；`uart send/read` 需要 `pyserial`（`pip install pyserial`）
- 可选：`--config profile.json` 或 `HW_NERVE_PROFILE` 覆盖默认引脚映射与安全上限（模板 [skills/hw-nerve-pico2/templates/profile.json](skills/hw-nerve-pico2/templates/profile.json)）；`HW_NERVE_USB_BACKEND=winusb|libusb` 可强制 USB 后端

## 直接运行 CLI（不通过 Claude）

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

固件构建、烧录与硬件回环测试见 [pico2/README.md](pico2/README.md)。
