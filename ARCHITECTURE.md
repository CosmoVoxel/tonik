# Architecture

`tonik` is split into small, single-purpose modules with no external project virtual environment.

## Module Map

| File | Responsibility |
| :--- | :--- |
| `tonik.py` | PEP 723 CLI entry point (`typer` + `rich`): `speak`, `play`, `volume`, `serve`, `status`, `stop`, `autostart`, `doctor`, `voices`, `devices`, `version`, `update`, `upgrade`, `uninstall`. |
| `ui.py` | `TonikPill` (`QWidget`) and `SynthWorker` (`QThread`). Handles slide animations, `deque` FIFO queue, and batch lifecycle. |
| `states.py` | State pattern hierarchy (`PillState` ABC -> `SynthesizingState`, `SpeakingState`, `PausedState`, `ErrorState`). |
| `audio.py` | `AudioPlayer` (`sounddevice.OutputStream` callback + real-time 18-bar RMS metering) and `detect_language`. |
| `ipc.py` | `SpeechQueueServer` and client helpers over Qt `QLocalServer` / `QLocalSocket` (Windows named pipe `tonik-tts-queue-v1`). |
| `mcp_server.py` | Minimal `FastMCP` (`mcp<2`) stdio server exposing `speak`, `play` and `status` tools to `tonik serve`. |
| `tonik_log.py` | Opt-in JSON diagnostics, a bounded queue and a Loguru background writer. |
| `tonik_update.py` | Windows uv tool update after the parent launcher exits. |
| `tonik.ps1` | Detached PowerShell launcher for `tonik.py`. |

## Daemon Lifecycle (3 States)

1. **`off`**: No `tonik serve` process running. `QLocalSocket` connection fails immediately.
2. **`idle`**: `tonik serve` is running in the user's `Default` desktop session. `QTimer` is stopped and the pill is hidden. Supertonic weights are lazy-loaded on first speech (unless `--warm` is passed).
3. **`working`**: A `SpeechRequest` arrives via CLI or `mcp_server.py`. `TonikPill` slides up, synthesizes in `SynthWorker`, plays via `AudioPlayer`, drains the FIFO queue, then slides out back to `idle`.

## Windows Desktop Isolation

Sandboxed agent shells often run on a separate Windows Desktop (e.g., `exebox-...`) rather than `WinSta0\Default`. A GUI spawned inside a sandboxed shell cannot appear on the user's screen, though session audio still plays. Running `tonik serve` (or `tonik autostart install`) in the user's own `Default` session keeps the UI visible while allowing CLI/MCP clients to enqueue speech over IPC.

## Delivery and cancellation

A lock serializes local listeners. QLocalSocket carries newline-delimited UTF-8 JSON. An accepted response confirms queue admission. A connected client with a missing response reports uncertain delivery and avoids replay. The status client reports `unresponsive` when a connection cannot return a usable response. This is a client observation, separate from the daemon lifecycle.

A single worker decodes sound files or synthesizes speech and prepares the audio player. The GUI receives completion through QThread.finished. After dismissal a new request waits for the old worker, whose output is discarded. The GUI owns one cancellable timer for advancing the queue. A second timer follows the current display refresh rate while active. Long captions use a cached text strip and a playback-based viewport.

CLI, MCP and daemon records share a request ID. The `speak/<id>` operation remains compatible with rc.8's default speech handler. File paths and speech travel to the local player for playback but are excluded from diagnostics. The writer uses a bounded queue of 256 records, drops excess under pressure, and drains at orderly shutdown.
