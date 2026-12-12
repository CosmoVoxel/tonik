# /// script
# requires-python = ">=3.11,<3.15"
# dependencies = [
#   "loguru>=0.7.3",
#   "platformdirs>=4",
#   "packaging>=24",
#   "soundfile>=0.12",
#   "supertonic>=1.3.1",
#   "PySide6>=6.7.0",
#   "sounddevice>=0.5.0",
#   "numpy>=1.26.0",
#   "pyloudnorm>=0.1.1",
#   "typer>=0.15.0",
#   "rich>=13.9.0",
# ]
# ///
"""tonik — Minimal Windows bottom-pill TTS player powered by Supertonic."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Annotated, Optional

import typer
from rich.console import Console
from rich.table import Table

sys.path.insert(0, str(Path(__file__).resolve().parent))

from audio import AudioPlayer, _config_path, load_volume, prepare_audio, save_volume  # noqa: E402
from ipc import (  # noqa: E402
    DeliveryError,
    SpeechRequest,
    query_remote_status,
    set_remote_volume,
    stop_remote_daemon,
)
from tonik_log import VERSION as APP_VERSION
from tonik_log import configure, event, location
from ui import run_daemon, show_or_enqueue  # noqa: E402

APP_NAME = "tonik"
REPO_SLUG = "CosmoVoxel/tonik"
DEFAULT_VOICES = ["M1", "M2", "M3", "M4", "M5", "F1", "F2", "F3", "F4", "F5"]


def _autostart_target(warm: bool = False) -> tuple[Path, str]:
    """Return (startup_file_path, file_content) for Windows or Linux XDG."""
    warm_flag = " --warm" if warm else ""
    if getattr(sys, "frozen", False):
        launch = f'"{sys.executable}" serve --foreground{warm_flag}'
    else:
        launch = f'uv run --no-project "{Path(__file__).resolve()}" serve --foreground{warm_flag}'

    if not getattr(sys, "frozen", False) and not (Path(__file__).parent / ".git").exists():
        launch = f'"{sys.executable}" "{Path(__file__).resolve()}" serve --foreground{warm_flag}'

    if sys.platform == "win32":
        path = (
            Path(os.environ.get("APPDATA", ""))
            / "Microsoft/Windows/Start Menu/Programs/Startup/tonik-serve.vbs"
        )
        content = f'CreateObject("WScript.Shell").Run "{launch.replace(chr(34), chr(34) * 2)}", 0, False\n'
        return path, content
    if sys.platform.startswith("linux"):
        cfg = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        path = cfg / "autostart" / "tonik-serve.desktop"
        icon_line = f"Icon={Path(__file__).resolve().parent / 'assets' / 'icon.png'}\n"
        content = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=tonik\n"
            "Comment=Minimal Supertonic TTS daemon\n"
            f"Exec={launch}\n"
            f"{icon_line}"
            "Terminal=false\n"
            "X-GNOME-Autostart-enabled=true\n"
        )
        return path, content
    raise typer.BadParameter(f"Autostart not supported on {sys.platform}")


app = typer.Typer(
    name=APP_NAME,
    help="Minimal Windows/Linux bottom-pill TTS player powered by Supertonic.",
    add_completion=False,
    rich_markup_mode="rich",
)
console = Console()


def run_headless(req: SpeechRequest) -> int:
    player = None
    try:
        wav, rate = prepare_audio(req, {})
        player = AudioPlayer(wav, rate, device=req.device, volume=req.volume, request_id=req.request_id)
        player.start()
        while not player.is_finished:
            time.sleep(0.05)
        return 0
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        event("cli", "playback_failed", req.request_id, level="ERROR", error=type(exc).__name__)
        console.print("[red]Playback failed.[/] Check the file, model and output device with tonik doctor.")
        return 1
    finally:
        if player:
            player.stop()


def _play_request(req, no_ui):
    event("cli", "play" if req.audio_path else "speak", req.request_id, state="headless" if no_ui else "gui")
    return run_headless(req) if no_ui else show_or_enqueue(req)


@app.command()
def speak(
    text: Annotated[Optional[list[str]], typer.Argument(help="Text to speak (reads stdin if omitted)")] = None,
    voice: Annotated[str, typer.Option(help="Voice style (M1-M5, F1-F5)")] = "M1",
    lang: Annotated[Optional[str], typer.Option(help="ISO language code (auto-detected if omitted)")] = None,
    speed: Annotated[float, typer.Option(help="Speech speed multiplier")] = 1.05,
    steps: Annotated[int, typer.Option(help="Synthesis steps (5-12)")] = 8,
    model: Annotated[str, typer.Option(help="Supertonic model name")] = "supertonic-3",
    device: Annotated[Optional[int], typer.Option(help="Output audio device index")] = None,
    save: Annotated[Optional[str], typer.Option(help="Optional path to save WAV output")] = None,
    volume: Annotated[
        Optional[int], typer.Option(help="Volume percent (0-150); uses saved setting if omitted")
    ] = None,
    no_ui: Annotated[bool, typer.Option("--no-ui", help="Play audio without the popup UI")] = False,
) -> None:
    """Speak text aloud with the Windows bottom-pill UI (queues if daemon is running)."""
    joined = " ".join(text).strip() if text else ""
    if not joined and not sys.stdin.isatty():
        joined = sys.stdin.read().strip()
    if not joined:
        console.print("[red]No text provided.[/] Pass text or pipe via stdin.")
        raise typer.Exit(code=2)

    req = SpeechRequest(
        text=joined,
        voice=voice,
        lang=lang,
        speed=speed,
        steps=steps,
        model=model,
        device=device,
        save=save,
        volume=None if volume is None else volume / 100.0,
    )
    code = _play_request(req, no_ui)
    raise typer.Exit(code=code)


@app.command()
def play(
    path: Annotated[Path, typer.Argument(help="Audio file path (WAV, FLAC, OGG, etc.)")],
    device: Annotated[Optional[int], typer.Option(help="Output audio device index")] = None,
    volume: Annotated[
        Optional[int], typer.Option(help="Volume percent (0-150); uses saved setting if omitted")
    ] = None,
    no_ui: Annotated[bool, typer.Option("--no-ui", help="Play audio without the popup UI")] = False,
) -> None:
    """Queue and play an audio file with the bottom-pill UI."""
    resolved = path.expanduser().resolve()
    if not resolved.is_file():
        console.print("[red]File not found.[/]")
        raise typer.Exit(code=2)

    req = SpeechRequest(
        audio_path=str(resolved),
        device=device,
        volume=None if volume is None else volume / 100.0,
    )
    code = _play_request(req, no_ui)
    raise typer.Exit(code=code)


def _spawn_detached_serve(warm: bool, model: str, voice: str) -> None:
    """Spawn tonik serve silently in the background with no console window."""
    if getattr(sys, "frozen", False):
        base = [sys.executable]
    else:
        py = Path(sys.executable)
        pyw = py.with_name("pythonw.exe") if sys.platform == "win32" else py
        exe = str(pyw if pyw.exists() else py)
        base = [exe, str(Path(__file__).resolve())]

    cmd = [*base, "serve", "--foreground", "--model", model, "--voice", voice]
    if warm:
        cmd.append("--warm")

    kwargs: dict = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if sys.platform == "win32":
        # Never combine DETACHED_PROCESS with CREATE_NO_WINDOW; pythonw.exe + CREATE_NO_WINDOW avoids any console.
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    if getattr(sys, "frozen", False):
        kwargs["env"] = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    subprocess.Popen(cmd, **kwargs)


@app.command()
def serve(
    warm: Annotated[bool, typer.Option("--warm", help="Preload Supertonic model at startup")] = False,
    model: Annotated[str, typer.Option(help="Model to preload when --warm is set")] = "supertonic-3",
    voice: Annotated[str, typer.Option(help="Voice style to preload when --warm is set")] = "M1",
    foreground: Annotated[
        bool, typer.Option("--foreground", "-f", help="Run attached in the foreground")
    ] = False,
) -> None:
    """Run tonik as a low-overhead user-session daemon (detaches by default)."""
    if foreground:
        raise typer.Exit(code=run_daemon(warm=warm, model=model, voice=voice))

    from PySide6.QtWidgets import QApplication

    _qt = QApplication.instance() or QApplication(sys.argv)
    state = query_remote_status().get("state")
    if state == "unresponsive":
        raise DeliveryError("Daemon is not responding")
    if state != "off":
        console.print("[yellow]Daemon already running.[/]")
        return

    _spawn_detached_serve(warm=warm, model=model, voice=voice)
    for _ in range(300 if warm else 60):
        if query_remote_status(timeout_ms=150).get("state") in {"idle", "working"}:
            console.print("[green]Daemon started (detached).[/]")
            return
        time.sleep(0.1)
    console.print("[red]Daemon readiness timed out. Check tonik status.[/]")
    raise typer.Exit(1)


@app.command()
def status() -> None:
    """Show daemon state (off, idle, or working) and queued items."""
    from PySide6.QtWidgets import QApplication

    _app = QApplication.instance() or QApplication(sys.argv)
    info = query_remote_status()
    state = info.get("state", "off")
    color = {"off": "bright_black", "idle": "green", "working": "red"}.get(state, "white")
    if info.get("backend"):
        console.print(f"Backend: {info['backend']}  Log: {info.get('diagnostics', 'off')}")
    console.print(f"State: [{color} bold]{state}[/]  Queued: [bold]{info.get('queued', 0)}[/]")


@app.command()
def stop(
    only_idle: Annotated[bool, typer.Option("--only-idle", help="Refuse to stop a busy daemon")] = False,
) -> None:
    """Stop a running tonik serve daemon."""
    from PySide6.QtWidgets import QApplication

    _app = QApplication.instance() or QApplication(sys.argv)
    if stop_remote_daemon(only_idle=only_idle):
        event("cli", "stop_requested")
        console.print("[green]Daemon stopped.[/]")
    else:
        console.print("[yellow]Daemon is not running (off).[/]")


@app.command()
def autostart(
    action: Annotated[str, typer.Argument(help="install | uninstall | status")] = "status",
    warm: Annotated[bool, typer.Option("--warm", help="Preload model on login")] = False,
) -> None:
    """Manage login autostart for tonik serve (Windows Startup or Linux XDG)."""
    event("autostart", "command", state=action)
    target, content = _autostart_target(warm=warm)
    if action == "install":
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        console.print(f"[green]Installed:[/] {target.name}")
    elif action == "uninstall":
        if target.exists():
            target.unlink()
            console.print(f"[green]Removed:[/] {target.name}")
        else:
            console.print("[yellow]Not installed.[/]")
    else:
        exists = target.exists()
        console.print(
            f"Autostart: [{'green' if exists else 'bright_black'}]{'enabled' if exists else 'disabled'}[/] ({target.name})"
        )


@app.command()
def volume(
    action: Annotated[str, typer.Argument(help="show | up | down | set")] = "show",
    value: Annotated[
        Optional[int], typer.Argument(help="Step percent for up/down (default 10), or target for set (0-150)")
    ] = None,
) -> None:
    """Get or adjust output volume (0-150%)."""
    cur = load_volume()
    if action == "show":
        console.print(f"Volume: [bold]{round(cur * 100)}%[/]")
        return

    step = (10 if value is None else value) / 100.0
    if action == "up":
        new_vol = save_volume(cur + step)
    elif action == "down":
        new_vol = save_volume(cur - step)
    elif action == "set" and value is not None:
        new_vol = save_volume(value / 100.0)
    else:
        raise typer.BadParameter("Use: tonik volume [show | up [step] | down [step] | set <0-150>]")

    from PySide6.QtWidgets import QApplication

    _qt = QApplication.instance() or QApplication(sys.argv)
    live = set_remote_volume(new_vol)
    suffix = " [bright_black](applied live)[/]" if live else ""
    console.print(f"Volume: [bold]{round(new_vol * 100)}%[/]{suffix}")


@app.command()
def doctor(
    test_audio: Annotated[bool, typer.Option("--test-audio", help="Speak a short test phrase")] = False,
    voice: Annotated[str, typer.Option(help="Voice for --test-audio")] = "M1",
    no_ui: Annotated[bool, typer.Option("--no-ui", help="Run --test-audio without popup UI")] = False,
) -> None:
    """Check Python, audio devices, ONNX Runtime, and Supertonic."""
    table = Table(title=f"{APP_NAME} v{APP_VERSION} — environment check", border_style="bright_black")
    table.add_column("Component", style="bold white")
    table.add_column("Status")
    ok = True

    table.add_row("Diagnostics", location())
    if not test_audio or no_ui:
        from PySide6.QtCore import QCoreApplication

        _qt = QCoreApplication.instance() or QCoreApplication([])
        info = query_remote_status()
        table.add_row("Daemon", f"{info.get('state')} · log {info.get('diagnostics', 'off')}")
    table.add_row("Python", f"[green]{sys.version.split()[0]}[/]")
    for label, mod_name in [
        ("supertonic", "supertonic"),
        ("onnxruntime", "onnxruntime"),
        ("PySide6", "PySide6"),
    ]:
        try:
            mod = __import__(mod_name)
            extra = f" ({', '.join(mod.get_available_providers())})" if mod_name == "onnxruntime" else ""
            table.add_row(label, f"[green]{getattr(mod, '__version__', 'ok')}[/]{extra}")
        except Exception as exc:
            table.add_row(label, f"[red]ERROR:[/] {type(exc).__name__}")
            ok = False

    try:
        import sounddevice as sd

        idx = sd.default.device[1]
        devs = sd.query_devices()
        name = devs[idx]["name"] if idx is not None and idx >= 0 else "none"
        table.add_row("Audio out", f"[green]{name}[/] (index {idx})")
    except Exception as exc:
        table.add_row("Audio out", f"[red]ERROR:[/] {type(exc).__name__}")
        ok = False

    caches = list(Path.home().glob(".cache/supertonic*"))
    table.add_row(
        "Model cache",
        ", ".join(d.name for d in caches)
        if caches
        else "[yellow]not downloaded yet (downloads on first run)[/]",
    )
    event("doctor", "passed" if ok else "failed")
    console.print(table)

    if test_audio and ok:
        req = SpeechRequest(text="Tonik audio check complete.", voice=voice, lang="en")
        code = _play_request(req, no_ui)
        raise typer.Exit(code=code)

    if not ok:
        raise typer.Exit(code=1)


@app.command()
def voices() -> None:
    """List available models, voices, and languages."""
    import supertonic

    table = Table(title="Supertonic catalog", border_style="bright_black")
    table.add_column("Field", style="bold white")
    table.add_column("Values")
    table.add_row("Models", ", ".join(supertonic.AVAILABLE_MODELS))
    table.add_row("Voices", ", ".join(DEFAULT_VOICES))
    table.add_row("Languages", ", ".join(supertonic.AVAILABLE_LANGUAGES))
    console.print(table)


@app.command()
def devices() -> None:
    """List audio output devices."""
    import sounddevice as sd

    default_out = sd.default.device[1]
    table = Table(title="Audio outputs", border_style="bright_black")
    table.add_column("Default", justify="center", style="red bold")
    table.add_column("Index", justify="right")
    table.add_column("Device")
    table.add_column("Sample Rate", justify="right")

    for idx, dev in enumerate(sd.query_devices()):
        if dev["max_output_channels"] > 0:
            table.add_row(
                "*" if idx == default_out else "", str(idx), dev["name"], f"{int(dev['default_samplerate'])} Hz"
            )
    console.print(table)


@app.command()
def version() -> None:
    """Show installed tonik version."""
    console.print(f"{APP_NAME} [bold]{APP_VERSION}[/]")


def _version_callback(value: bool) -> None:
    if value:
        console.print(f"{APP_NAME} [bold]{APP_VERSION}[/]")
        raise typer.Exit()


@app.callback()
def _root_options(
    ctx: typer.Context,
    log_level: Annotated[
        Optional[str], typer.Option("--log-level", help="off | debug | info | warning | error")
    ] = None,
    log_file: Annotated[Optional[Path], typer.Option("--log-file", help="Local JSONL destination")] = None,
    _version: Annotated[
        bool,
        typer.Option(
            "--version", "-v", callback=_version_callback, is_eager=True, help="Show version and exit."
        ),
    ] = False,
) -> None:
    """Minimal Windows/Linux bottom-pill TTS player powered by Supertonic."""
    if log_level:
        if log_level.lower() not in ("off", "debug", "info", "warning", "error"):
            raise typer.BadParameter("Invalid log level")
        os.environ["TONIK_LOG_LEVEL"] = log_level
    if log_file:
        os.environ["TONIK_LOG_FILE"] = str(log_file.resolve())
    command = ctx.invoked_subcommand
    if command != "serve" or "--foreground" in sys.argv or "-f" in sys.argv:
        configure("daemon" if command == "serve" else "cli")
        event("cli", "command", state=command)


@app.command()
def update(
    stable_only: Annotated[bool, typer.Option("--stable", help="Ignore pre-releases")] = False,
    restart: Annotated[
        bool, typer.Option("--restart/--no-restart", help="Restart daemon if it was running")
    ] = True,
    models: Annotated[
        bool, typer.Option("--models", help="Only check Supertonic PyPI version and warm model cache")
    ] = False,
    model: Annotated[str, typer.Option(help="Model to verify when --models is set")] = "supertonic-3",
    voice: Annotated[str, typer.Option(help="Voice style when --models is set")] = "M1",
) -> None:
    """Check for an update and apply it when the daemon is idle."""
    if models:
        import supertonic

        local_ver = getattr(supertonic, "__version__", "unknown")
        console.print(f"Installed supertonic: [bold]{local_ver}[/]")
        with console.status(f"[bold white]Verifying model '{model}'...[/]", spinner="dots"):
            from supertonic import TTS

            tts = TTS(model=model, auto_download=True)
            _ = tts.get_voice_style(voice_name=voice)
        console.print("[green]Model cache ready.[/]")
        return

    upgrade(stable_only=stable_only, restart=restart)


def _latest_github_release(include_prerelease: bool = True) -> dict:
    url = (
        f"https://api.github.com/repos/{REPO_SLUG}/releases?per_page=1"
        if include_prerelease
        else f"https://api.github.com/repos/{REPO_SLUG}/releases/latest"
    )
    req = urllib.request.Request(url, headers={"User-Agent": f"{APP_NAME}/{APP_VERSION}"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if isinstance(data, list):
        if not data:
            raise RuntimeError("No GitHub releases found.")
        return data[0]
    return data


def _stage_binaries(release, folder):
    suffix = "windows-amd64.exe" if sys.platform == "win32" else "linux-amd64"
    exe = Path(sys.executable).resolve()
    files = {f"tonik-{suffix}": exe}
    for sibling in (f"tonik-mcp-{suffix}", "tonik-mcp" + exe.suffix):
        if exe.with_name(sibling).is_file():
            files[f"tonik-mcp-{suffix}"] = exe.with_name(sibling)
            break
    assets = {asset["name"]: asset for asset in release["assets"]}
    staged = {}
    for name, dest in files.items():
        asset = assets[name]
        path = folder / name
        urllib.request.urlretrieve(asset["browser_download_url"], path)
        if not asset.get("digest"):
            raise RuntimeError("Release asset has no digest")
        import hashlib

        with path.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if "sha256:" + actual != asset["digest"]:
            raise RuntimeError("Download digest mismatch")
        if path.stat().st_size != asset["size"] or not asset["size"]:
            raise RuntimeError("Incomplete download")
        if sys.platform != "win32":
            path.chmod(0o755)
        staged[dest] = path
    return staged


def _replace_binaries(staged, expected=None):
    backups = {}
    try:
        for dest, path in staged.items():
            previous = path.with_suffix(".previous")
            dest.rename(previous)
            backups[dest] = previous
            path.rename(dest)
        result = subprocess.run(
            [sys.executable, "version"],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
            env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"),
        )
        if expected:
            from packaging.version import Version

            if Version(result.stdout.strip().split()[-1]) != Version(expected):
                raise RuntimeError("Installed version mismatch")
    except Exception:
        for dest, previous in reversed(backups.items()):
            os.replace(previous, dest)
        event("update", "rollback")
        raise


def _wait_for_daemon(expected):
    for _ in range(80):
        if query_remote_status(150)["state"] in expected:
            return
        time.sleep(0.1)
    raise RuntimeError("Daemon transition timed out")


def _apply_update(install, restart):
    status = query_remote_status()
    if status["state"] not in ("idle", "off") or status.get("queued"):
        raise RuntimeError("Daemon busy")
    running = status["state"] == "idle"
    if running and not stop_remote_daemon(only_idle=True):
        raise RuntimeError("Stop failed")
    if running:
        _wait_for_daemon({"off"})
    try:
        install()
        event("update", "installed")
    finally:
        if running and restart:
            _spawn_detached_serve(False, "supertonic-3", "M1")
            _wait_for_daemon({"idle", "working"})
            event("update", "restarted")


@app.command()
def upgrade(
    stable_only: Annotated[bool, typer.Option("--stable", help="Ignore pre-releases")] = False,
    restart: Annotated[
        bool, typer.Option("--restart/--no-restart", help="Restart daemon if it was running")
    ] = True,
) -> None:
    """Check release availability before interrupting an idle service."""
    from packaging.version import Version
    from PySide6.QtWidgets import QApplication

    _qt = QApplication.instance() or QApplication(sys.argv)
    if query_remote_status()["state"] not in ("off", "idle"):
        console.print("Update deferred. Wait until the daemon is idle.")
        raise typer.Exit(1)
    try:
        event("update", "lookup")
        release = _latest_github_release(include_prerelease=not stable_only)
        tag = release["tag_name"]
        if Version(tag) <= Version(APP_VERSION):
            console.print("Already up to date.")
            return
        if getattr(sys, "frozen", False):
            # Windows keeps the previous executable mapped until we exit.
            with tempfile.TemporaryDirectory(
                dir=Path(sys.executable).resolve().parent, ignore_cleanup_errors=True
            ) as tmp:
                staged = _stage_binaries(release, Path(tmp))
                _apply_update(lambda: _replace_binaries(staged, tag), restart)
        elif (Path(__file__).resolve().parent / ".git").exists():
            console.print(f"Source checkout. Release {tag} available. Update this checkout with Git.")
            return
        else:
            tool_dir = Path(subprocess.check_output(["uv", "tool", "dir"], text=True).strip())
            if Path(sys.prefix).resolve() != (tool_dir / APP_NAME).resolve():
                console.print("Update this environment with its original package manager.")
                return
            cmd = ["uv", "tool", "install", "--force", f"git+https://github.com/{REPO_SLUG}.git@{tag}"]
            if sys.platform == "win32":
                # Wait until the running launcher has released its executable.
                from tonik_update import schedule

                schedule(cmd, restart, APP_VERSION)
                console.print("Update scheduled. Check tonik version and status after completion.")
                return
            from tonik_update import replace_tool

            _apply_update(lambda: replace_tool(cmd, APP_VERSION), restart)
        console.print(f"Updated to {tag}.")
    except Exception as exc:
        event("update", "failed", error=type(exc).__name__, level="ERROR")
        console.print("[red]Update failed. Check tonik version and status.[/]")
        raise typer.Exit(1) from None


@app.command()
def uninstall(
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Skip confirmation prompt")] = False,
) -> None:
    """Stop daemon and remove autostart, config, and installed tonik tool."""
    event("uninstall", "requested")
    if not yes:
        typer.confirm("Uninstall tonik (stops daemon and removes autostart/config/tool)?", abort=True)

    from PySide6.QtWidgets import QApplication

    _qt = QApplication.instance() or QApplication(sys.argv)
    if stop_remote_daemon():
        console.print("[green]Stopped running daemon.[/]")

    try:
        startup_file, _ = _autostart_target()
        if startup_file.exists():
            startup_file.unlink()
            console.print(f"[green]Removed autostart:[/] {startup_file.name}")
    except OSError as exc:
        event("uninstall", "autostart_failed", error=type(exc).__name__, level="WARNING")

    config = _config_path()
    if config.exists():
        config.unlink()
        event("uninstall", "config_removed")
        console.print(f"[green]Removed config:[/] {config.name}")

    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        if sys.platform == "win32":
            subprocess.Popen(
                ["cmd", "/c", "ping", "127.0.0.1", "-n", "2", ">", "nul", "&", "del", "/f", "/q", str(exe)],
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        else:
            exe.unlink(missing_ok=True)
        console.print(f"[green]Scheduled binary removal:[/] {exe.name}")
    else:
        if (Path(__file__).parent / ".git").exists():
            console.print("Source checkout retained.")
            return
        if sys.platform == "win32" and "uv\\tools\\tonik" in sys.executable.lower():
            subprocess.Popen(
                ["cmd", "/c", f"ping 127.0.0.1 -n 2 > nul && uv tool uninstall {APP_NAME}"],
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            console.print("[green]Scheduled uv tool 'tonik' removal.[/]")
            return
        res = subprocess.run(["uv", "tool", "uninstall", APP_NAME], check=False)
        if res.returncode == 0:
            console.print("[green]Uninstalled uv tool 'tonik'.[/]")
        else:
            console.print("[yellow]uv tool 'tonik' not installed (nothing else to remove).[/]")


def main() -> None:
    raw = sys.argv[1:]
    options = []
    rest = []
    args = iter(raw)
    for arg in args:
        if arg == "--":
            rest.extend([arg, *args])
            break
        if arg.partition("=")[0] in ("--log-level", "--log-file"):
            options.append(arg)
            if "=" not in arg:
                options.append(next(args, ""))
        else:
            rest.append(arg)
    raw = rest
    known = {
        "speak",
        "play",
        "serve",
        "status",
        "stop",
        "volume",
        "autostart",
        "doctor",
        "version",
        "update",
        "upgrade",
        "uninstall",
        "voices",
        "devices",
        "--help",
        "-h",
        "--version",
        "-v",
    }
    if not raw or (raw[0] not in known and raw[0] not in {"--help", "-h", "--version", "-v"}):
        raw.insert(0, "speak")
    sys.argv = [sys.argv[0], *options, *raw]
    try:
        app()
    except DeliveryError as exc:
        event("cli", "delivery_error", level="ERROR")
        console.print(f"[red]{exc}[/]")
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
