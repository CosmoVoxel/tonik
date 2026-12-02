# Architecture

`tonik` is split into small, single-purpose modules with no external project virtual environment.

## Module Map

| File | Responsibility |
| :--- | :--- |
| `tonik.py` | PEP 723 CLI entry point (`typer` + `rich`): `speak`, `serve`, `status`, `stop`, `autostart`, `doctor`, `voices`, `devices`, `update`. |
| `ui.py` | `TonikPill` (`QWidget`) and `SynthWorker` (`QThread`). Handles slide animations, `deque` FIFO queue, and batch lifecycle. |
| `states.py` | State pattern hierarchy (`PillState` ABC -> `SynthesizingState`, `SpeakingState`, `PausedState`, `ErrorState`). |
| `audio.py` | `AudioPlayer` (`sounddevice.OutputStream` callback + real-time 18-bar RMS metering) and `detect_language`. |
| `ipc.py` | `SpeechQueueServer` and client helpers over Qt `QLocalServer` / `QLocalSocket` (Windows named pipe `tonik-tts-queue-v1`). |
| `mcp_server.py` | Minimal `FastMCP` (`mcp<2`) stdio server exposing `speak` and `status` tools to `tonik serve`. |
| `tonik.ps1` | Detached PowerShell launcher for `tonik.py`. |

## Daemon Lifecycle (3 States)

1. **`off`**: No `tonik serve` process running. `QLocalSocket` connection fails immediately.
2. **`idle`**: `tonik serve` is running in the user's `Default` desktop session. `QTimer` is stopped and the pill is hidden (`0%` CPU). Supertonic weights are lazy-loaded on first speech (unless `--warm` is passed).
3. **`working`**: A `SpeechRequest` arrives via CLI or `mcp_server.py`. `TonikPill` slides up, synthesizes in `SynthWorker`, plays via `AudioPlayer`, drains the FIFO queue, then slides out back to `idle`.

## Windows Desktop Isolation

Sandboxed agent shells often run on a separate Windows Desktop (e.g., `exebox-...`) rather than `WinSta0\Default`. A GUI spawned inside a sandboxed shell cannot appear on the user's screen, though session audio still plays. Running `tonik serve` (or `tonik autostart install`) in the user's own `Default` session keeps the UI visible while allowing CLI/MCP clients to enqueue speech over IPC.
