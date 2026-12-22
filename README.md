# HW Nerve

[![License: GPL-3.0-or-later](https://img.shields.io/badge/license-GPL--3.0--or--later-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
[![Board: Pico 2 (RP2350)](https://img.shields.io/badge/board-Pico%202%20(RP2350)-red.svg)](pico2/)
[![Skills: Claude Code · Cursor · Codex](https://img.shields.io/badge/skills-Claude%20Code%20%C2%B7%20Cursor%20%C2%B7%20Codex-7c3aed.svg)](skills/hw-nerve-pico2/)

English | [中文](README.zh.md)

A **hardware nerve ending** for AI-assisted debugging: a Pico 2 (RP2350A) USB probe + host-side Python CLI + Agent Skill.  
It **reads** the DUT like a sensory nerve (levels / timing / voltage) and **writes** like a motor nerve (levels / waveforms / protocols). Protocol decode, verdicts, and closed-loop debugging run on the PC / AI Agent.

- Firmware, protocol spec, and test scripts: [pico2/](pico2/) (see [pico2/README.md](pico2/README.md), [pico2/docs/spec.md](pico2/docs/spec.md), [pico2/docs/architecture.md](pico2/docs/architecture.md))
- AI Skill and built-in CLI: [skills/hw-nerve-pico2/](skills/hw-nerve-pico2/) (see [skills/hw-nerve-pico2/SKILL.en.md](skills/hw-nerve-pico2/SKILL.en.md); Chinese: [SKILL.md](skills/hw-nerve-pico2/SKILL.md))

## Directory layout

```
.
├── .claude-plugin/
│   ├── plugin.json          # Claude Code plugin manifest (this repo is a single-plugin repo; other clients can ignore it)
│   └── marketplace.json     # Claude Code / compatible marketplace manifest (source = repo root)
├── skills/
│   └── hw-nerve-pico2/      # Self-contained Skill (Pico 2): SKILL.md + CLI + docs + templates + tests
│       ├── SKILL.md
│       ├── SKILL.en.md
│       ├── scripts/         # hw_nerve_cli.py + hwnerve/ package (WinUSB needs no extra deps; Linux/macOS uses pyusb; UART needs pyserial)
│       ├── references/      # CLI reference, protocol cheat sheet, extension guide (plus *.en.md)
│       ├── templates/       # plan.yaml / plan.en.yaml / profile.json examples
│       └── tests/           # Offline unit tests
├── pico2/                   # Firmware sources, host tools, protocol/architecture docs
└── LICENSE                  # GNU GPL v3
```

## Install the Skill

Skill name: `hw-nerve-pico2` (this repo is the Pico 2 board type; later boards can sit beside it, such as `hw-nerve-pico3`).  
`skills/hw-nerve-pico2/` is self-contained. Claude Code, Cursor, and Codex can all install the same Skill.

### Generic method: copy into the current client's skills directory

```bash
git clone https://github.com/Xinkerr/hw_nerve
# Copy or symlink skills/hw-nerve-pico2 into the current client's Skill directory
```

| Client | Personal Skill directory |
|---|---|
| Claude Code | `~/.claude/skills/hw-nerve-pico2` (Windows: `%USERPROFILE%\.claude\skills\hw-nerve-pico2`) |
| Cursor | `~/.cursor/skills/hw-nerve-pico2` (Windows: `%USERPROFILE%\.cursor\skills\hw-nerve-pico2`) |
| Codex | `~/.codex/skills/hw-nerve-pico2` (Windows: `%USERPROFILE%\.codex\skills\hw-nerve-pico2`) |

You can also tell the current AI: "Install `skills/hw-nerve-pico2` from `github.com/Xinkerr/hw_nerve` into my skills directory."  
Start a new session after installation. Mentions of "capture waveform / decode UART / simulate a button / HW Nerve" can then trigger the Skill.

When calling the CLI, the Agent must replace `<skill_dir>` with the **absolute path of the directory that contains this `SKILL.md`**, for example:

```bash
python "<skill_dir>/scripts/hw_nerve_cli.py" scan
```

Do not execute `<skill_dir>` literally, and do not rely on a client-specific placeholder. The CLI entry point does not depend on the current working directory.

### Claude Code

The repo also provides a Claude Code marketplace manifest (`.claude-plugin/marketplace.json`) and a single-plugin manifest (`.claude-plugin/plugin.json`). After plugin install, the Skill invocation name is `/hw-nerve:hw-nerve-pico2`.

Install from the marketplace:

```text
/plugin marketplace add Xinkerr/hw_nerve
/plugin install hw-nerve@hw-nerve
```

For example, when the repo is `github.com/Xinkerr/hw_nerve`:

```text
/plugin marketplace add Xinkerr/hw_nerve
/plugin install hw-nerve@hw-nerve
```

Install directly from the repo (Claude Code v2.1.337+):

```text
/plugin install Xinkerr/hw_nerve
```

You can also copy it to `~/.claude/skills/hw-nerve-pico2` with the generic method above.

### Cursor

Copy into the personal Skill directory:

Linux / macOS:

```bash
git clone https://github.com/Xinkerr/hw_nerve
mkdir -p ~/.cursor/skills
cp -a hw_nerve/skills/hw-nerve-pico2 ~/.cursor/skills/hw-nerve-pico2
```

Windows PowerShell:

```powershell
git clone https://github.com/Xinkerr/hw_nerve
New-Item -ItemType Directory -Force -Path "$env:USERPROFILE\.cursor\skills" | Out-Null
Copy-Item -Recurse -Force hw_nerve\skills\hw-nerve-pico2 "$env:USERPROFILE\.cursor\skills\hw-nerve-pico2"
```

You can also add this repo as a Cursor plugin marketplace. `marketplace add` only registers the marketplace source. After that, confirm the Skill appears in Cursor's skills list; if it does not, use the copy method above.

```bash
cursor-agent plugin marketplace add https://github.com/Xinkerr/hw_nerve.git
```

For example:

```bash
cursor-agent plugin marketplace add https://github.com/Xinkerr/hw_nerve.git
```

### Codex

Copy into the personal Skill directory:

Linux / macOS:

```bash
git clone https://github.com/Xinkerr/hw_nerve
mkdir -p ~/.codex/skills
cp -a hw_nerve/skills/hw-nerve-pico2 ~/.codex/skills/hw-nerve-pico2
```

Windows PowerShell:

```powershell
git clone https://github.com/Xinkerr/hw_nerve
New-Item -ItemType Directory -Force -Path "$env:USERPROFILE\.codex\skills" | Out-Null
Copy-Item -Recurse -Force hw_nerve\skills\hw-nerve-pico2 "$env:USERPROFILE\.codex\skills\hw-nerve-pico2"
```

If the current Codex environment includes the official skill-installer, you can also call Codex's own script. Do not run the following command from the `hw_nerve` repo root:

```bash
python ~/.codex/skills/.system/skill-installer/scripts/install-skill-from-github.py --repo Xinkerr/hw_nerve --path skills/hw-nerve-pico2
```

Restart the Codex session after installation.

> The third-party tool `npx skills add <owner>/hw_nerve --skill hw-nerve-pico2` (Vercel Labs) can also install the Skill into multiple clients.

## Requirements

- **Windows 10/11**: built-in WinUSB backend for the Vendor interface, no extra driver
- **Linux / macOS**: `pip install pyusb` (libusb backend, claims vendor interface 0); Linux must grant access to VID `1209` / PID `0002`
- A Pico 2 probe with HW Nerve firmware flashed, plus the level front-end
- Python 3.10+; `uart send/read/monitor` needs `pyserial` (`pip install pyserial`)
- Optional: `--config profile.json` or `HW_NERVE_PROFILE` to override default pin maps and safety limits (template [skills/hw-nerve-pico2/templates/profile.json](skills/hw-nerve-pico2/templates/profile.json)); `HW_NERVE_USB_BACKEND=winusb|libusb` can force the USB backend

## Run the CLI directly (without an AI client)

```bash
python skills/hw-nerve-pico2/scripts/hw_nerve_cli.py scan
python skills/hw-nerve-pico2/scripts/hw_nerve_cli.py capture --pins GP19 --rate 10M --window-ms 10 --save cap.nrv
python skills/hw-nerve-pico2/scripts/hw_nerve_cli.py decode cap.nrv --protocol uart --baud 115200
python skills/hw-nerve-pico2/scripts/hw_nerve_cli.py run skills/hw-nerve-pico2/templates/plan.yaml
```

Every command prints structured JSON (`verdict` / `checks[]` / `decoded` / `artifacts` / `data`). Exit codes: `0` pass, `1` fail, `2` error.  
Protocol decoders and expectation types are registry-driven, so new protocols/checks do not require CLI core changes. Hardware default pins and safety limits can be overridden with a profile (see [references/extending.en.md](skills/hw-nerve-pico2/references/extending.en.md)).

## Tests

```bash
python skills/hw-nerve-pico2/tests/test_cli.py   # Offline Skill CLI unit tests (no hardware required)
```

Firmware build, flash, and hardware loopback tests are in [pico2/README.md](pico2/README.md).

## License

Copyright (C) 2026 Xinkerr

This project is licensed under the GNU General Public License v3.0 or later. See [LICENSE](LICENSE).
