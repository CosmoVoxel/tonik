# Changelog

All notable changes to `tonik` are documented here.

## [0.5.0-rc.9] - 2026-12-12

- Preserve the original opaque pill and scroll long captions with playback. Adapt repaint timing to the display and pause scrolling with audio.
- Handle cancellation while preparing audio, delayed queue callbacks, partial IPC messages, unconfirmed delivery and competing listeners.
- Share audio preparation between CLI and GUI, handle one-sample recordings and recognize Polish diacritics.
- Add opt-in asynchronous JSON diagnostics, rotation, privacy checks and request correlation.
- Defer busy updates, stage standalone files and attempt rollback on replacement failure.
- Add pytest coverage, artifact checks and WSLg verification. Native Linux desktop login and multi-monitor testing remain open.

## [0.5.0-rc.8] - 2026-12-09

### Added
- `tonik version` (`--version` / `-v`) command and unified `tonik update` self-updater (`--models` for Supertonic cache).
- App icon (`assets/icon.png` / `assets/icon.ico`) wired into Qt, Linux XDG `.desktop`, and PyInstaller releases.
- Containerized `gitleaks` secret-scan job in CI and standard `.pre-commit-config.yaml` (`gitleaks` + `detect-secrets`).

## [0.5.0-rc.7] - 2026-12-09

### Added
- `tonik play <path>` CLI command and `play(path, volume)` FastMCP tool to queue and play local audio files (`WAV`, `FLAC`, `OGG`, etc.) in the same FIFO pill queue.
- Updated `MCP_INSTRUCTIONS` with `play` and sequential `speak` + `play` chaining.

## [0.5.0-rc.6] - 2026-12-08

### Added
- `tonik upgrade`: stops running daemon, fetches latest GitHub release (`uv tool install` or binary self-replace), and restarts daemon.
- `tonik uninstall`: stops daemon and removes autostart, config directory, and `tonik` tool/binary.

## [0.5.0-rc.5] - 2026-12-08

### Fixed
- Use `pythonw.exe` and `CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP` (without `DETACHED_PROCESS`) so `tonik serve` spawns silently with zero console window on Windows.

## [0.5.0-rc.4] - 2026-12-08

### Added
- ITU-R BS.1770-4 LUFS loudness normalization (`-16.0 LUFS`, `-1.0 dBFS` peak ceiling) via `pyloudnorm`.
- Persistent volume control (`tonik volume show|up|down|set`) with live IPC updates to running `tonik serve` and `--volume` flag on `speak`.

## [0.5.0-rc.3] - 2026-12-08

### Changed
- `tonik serve` now detaches from the terminal by default on Windows and Linux (use `--foreground` / `-f` to stay attached).
- Fixed shorthand CLI flags before text (e.g. `tonik --no-ui "text"`).

## [0.4.0] - 2026-12-02

### Added
- User-session daemon (`tonik serve`, `status`, `stop`) with 3-state lifecycle (`off` -> `idle` -> `working`) and 0% CPU idle.
- Windows Startup integration (`tonik autostart install|uninstall|status`).
- Local IPC FIFO queue (`QLocalServer` / `QLocalSocket`) with `+N` queue badge on the pill.
- Minimal `FastMCP` server (`mcp_server.py`) exposing `speak` and `status` tools with built-in agent instructions.
- Detached PowerShell launcher (`tonik.ps1`).
- State pattern (`PillState` hierarchy in `states.py`), `typer` + `rich` CLI, and `PolyForm-Noncommercial-1.0.0` license.
