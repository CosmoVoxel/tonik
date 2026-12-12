<div align="center">

# tonik

**Let your AI agents speak short status summaries aloud — queued and played offline in a minimal bottom-screen pill, so you don't have to read walls of logs.**

[![Python 3.11-3.14](https://img.shields.io/badge/python-3.11--3.14-0A0A0A?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![uv](https://img.shields.io/badge/uv-PEP%20723-EF4444?style=flat-square)](https://docs.astral.sh/uv/)
[![Supertonic TTS](https://img.shields.io/badge/TTS-Supertonic%20ONNX-0A0A0A?style=flat-square)](https://pypi.org/project/supertonic/)
[![FastMCP](https://img.shields.io/badge/MCP-FastMCP-EF4444?style=flat-square)](https://modelcontextprotocol.io/)
[![License: PolyForm-NC-1.0.0](https://img.shields.io/badge/license-PolyForm--NC--1.0.0-0A0A0A?style=flat-square)](LICENSE)

<br />

<img src="assets/demo.gif" alt="tonik bottom-pill demo" width="560" />

</div>

---

## Why tonik

- **No Electron, no bloat** — pure Python + PySide6 frameless pill (`420 × 58`) in matte black, red, and white.
- **Zero `.venv` pollution** — PEP 723 inline dependencies runnable anywhere with `uv run --no-project`.
- **Idle daemon** — `tonik serve` sleeps in your Windows `Default` desktop, slides up on speech, and drains a FIFO queue (`+N`).
- **Agent-native via FastMCP** — `mcp_server.py` exposes `speak`, `play` and `status` tools so AI agents deliver short, humanized spoken reports.
- **Offline & fast** — runs locally on CPU via Supertonic ONNX (`en`, `pl`, `ru` and 28 more languages).

## Platform Support

| Platform | Status | Notes |
| :--- | :--- | :--- |
| **Windows 10/11** | Verified | Bottom pill UI, audio, `Startup` `.vbs`, and FastMCP verified. |
| **Linux (X11/Wayland)** | Experimental (RC) | Headless CI verified (`autostart` `.desktop`, `serve`/`status`/`stop`); live desktop UI &amp; PulseAudio/PipeWire pending verification. |
| **macOS** | Untested | Not tested; `autostart` not implemented yet. |

## Quick Start

### Option 1: Install as global CLI tools via `uv` (recommended)

```powershell
uv tool install git+https://github.com/CosmoVoxel/tonik.git
```

This installs two global commands on your `PATH` (`tonik` and `tonik-mcp`):

```powershell
tonik "Build finished. Three files updated."
tonik serve
tonik autostart install
tonik doctor
```

### Option 2: Standalone binaries (no Python or `uv` required)

Download the prebuilt executables from [GitHub Releases](https://github.com/CosmoVoxel/tonik/releases):
- **Windows**: `tonik-windows-amd64.exe` and `tonik-mcp-windows-amd64.exe`
- **Linux**: `tonik-linux-amd64` and `tonik-mcp-linux-amd64`

### Option 3: One-line script installer (`uv run`)

**Windows (PowerShell):**
```powershell
irm https://raw.githubusercontent.com/CosmoVoxel/tonik/main/install.ps1 | iex
```

**Linux (sh):**
```sh
curl -fsSL https://raw.githubusercontent.com/CosmoVoxel/tonik/main/install.sh | sh
```

**Common commands:**
```powershell
# Pipe multi-line text from stdin
"Build finished." | uv run --no-project tonik.py

# Start user-session daemon in background (recommended for MCP + desktop UI)
powershell -ExecutionPolicy Bypass -File tonik.ps1 serve

# Auto-start daemon on Windows/Linux login
uv run --no-project tonik.py autostart install
```

## Daemon Lifecycle

```mermaid
stateDiagram-v2
    [*] --> off
    off --> idle: tonik serve
    idle --> working: speak() / CLI request
    working --> working: queued (+N)
    working --> idle: queue empty
    idle --> off: tonik stop
```

## Controls & CLI

| Action / Flag | Behavior |
| :--- | :--- |
| `Space` | Pause / resume playback |
| `Esc` or red `✕` | Stop playback and clear queue |
| Drag pill | Reposition anywhere on screen |
| `--voice` | `M1`–`M5` (male), `F1`–`F5` (female) |
| `--lang` | Explicit language takes priority. Cyrillic and distinctive Polish letters help detection. Ambiguous Latin text defaults to English. |
| `--speed` / `--no-ui` / `--save` | Rate multiplier, headless audio, or WAV export |

<details>
<summary>All CLI commands &amp; MCP configuration</summary>

```powershell
uv run --no-project tonik.py play path/to/audio.wav # Queue & play an audio file
uv run --no-project tonik.py volume up             # Adjust volume (show | up | down | set)
uv run --no-project tonik.py serve --foreground --warm          # Foreground daemon with preloaded model
uv run --no-project tonik.py status                # Check state: off | idle | working
uv run --no-project tonik.py stop                  # Stop running daemon
uv run --no-project tonik.py autostart status      # Check Windows/Linux Startup entry
uv run --no-project tonik.py doctor --test-audio
uv run --no-project tonik.py version               # Show installed version (--version / -v)
uv run --no-project tonik.py update                # Self-update tonik from latest GitHub release
uv run --no-project tonik.py uninstall             # Remove daemon, autostart, config, and tool
uv run --no-project tonik.py voices
uv run --no-project tonik.py devices
```

Add to `~/.gemini/config/mcp_config.json` (using `tonik-mcp` from Option 1/2, or `uv run`):

```json
{
  "mcpServers": {
    "tonik": {
      "command": "tonik-mcp"
    }
  }
}
```

> **Windows Desktop Isolation**: Sandboxed agent shells run on a hidden desktop (`exebox-...`), so GUI windows spawned from inside an agent shell do not appear on your screen. Start `tonik serve` (or `autostart install`) in your own `Default` desktop session so MCP calls pop up the pill.

</details>

## Playback and diagnostics

Long text scrolls across the original 420 × 58 pill. Scrolling follows estimated playback progress and freezes on pause. Hover to read the full text. Set `TONIK_REDUCED_MOTION=1` before launch to disable scrolling and sliding. The daemon reads these options at startup.

File logging is off by default. From the repository root, start a new daemon with:

```powershell
uv run --no-project tonik.py serve --log-level debug --log-file tonik.jsonl
uv run --no-project tonik.py status
```

A running daemon keeps its current settings. Use `stop --only-idle` before restarting it. CLI playback and `--no-ui` accept the same logging flags. For MCP or login startup, set `TONIK_LOG_LEVEL` and optionally `TONIK_LOG_FILE` in the launch environment. Levels are off, debug, info, warning and error. The default destination is the per-user Tonik log folder. Use a distinct file for each independent writer. MCP appends a process suffix. Status and doctor show the file name without the parent directories.

Loguru writes JSON Lines on a background thread. Files rotate at 5 MB with a seven-day retention policy for rotated files. A full queue can drop diagnostics so playback can continue. Records include timings and request IDs. Speech, raw input paths, audio samples and exception messages are excluded. Review any logs before sharing.

### Linux and WSL 2

Install uv and the Linux audio and display libraries in the distro. On Ubuntu with WSLg:

```bash
sudo apt install libportaudio2 libasound2-plugins libegl1 libxkbcommon0 libdbus-1-3
uv run --no-project tonik.py doctor
uv run --no-project tonik.py devices
QT_QPA_PLATFORM=wayland uv run --no-project tonik.py speak --lang en "Checking the desktop player."
```

If no default device appears, check the WSLg PulseAudio connection and the ALSA PulseAudio plugin. Use `--device` with an available output index. X11 via `QT_QPA_PLATFORM=xcb` may need additional xcb libraries. Run the daemon and its clients inside the same OS. The first synthesis downloads model files unless already cached. Linux login startup needs a desktop session.

### Updates

The updater defers while the queue is active. `update --stable` ignores prereleases. A Git checkout reports available releases and stays under Git control. A uv tool installation updates through uv. Standalone updates stage the CLI and an adjacent MCP binary when present. Close clients using the old MCP binary first. On Windows, scheduled uv tool updates finish after the launcher exits. Check `version` and `status` afterwards.

## Documentation

| Doc | Purpose |
| :--- | :--- |
| [ROADMAP.md](ROADMAP.md) | Development priorities and validation results |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Module layout, `PillState` classes, `QLocalServer` IPC, and desktop isolation |
| [AGENTS.md](AGENTS.md) | Agent workflow: MCP `status` -> `speak`, `humanizer`, `en`/`pl`/`ru` policy |
| [CLAUDE.md](CLAUDE.md) | Quick rules and verification commands for AI coding assistants |
| [LLM.txt](LLM.txt) | Compact machine-readable project index |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Contribution guidelines (AI-assisted PRs welcome) |
| [LICENSE](LICENSE) | PolyForm Noncommercial 1.0.0 (free to use, no resale/commercial use) |
