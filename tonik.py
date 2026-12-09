# /// script
# requires-python = ">=3.11,<3.15"
# dependencies = [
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
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Annotated, Optional

import typer
from rich.console import Console
from rich.table import Table

sys.path.insert(0, str(Path(__file__).resolve().parent))

from audio import AudioPlayer, _config_path, detect_language, load_volume, save_volume  # noqa: E402
from ipc import SpeechRequest, query_remote_status, set_remote_volume, stop_remote_daemon  # noqa: E402
from ui import run_daemon, show_or_enqueue  # noqa: E402

APP_NAME = "tonik"
APP_VERSION = "0.5.0-rc.8"
REPO_SLUG = "CosmoVoxel/tonik"
DEFAULT_VOICES = ["M1", "M2", "M3", "M4", "M5", "F1", "F2", "F3", "F4", "F5"]


def _autostart_target(warm: bool = False) -> tuple[Path, str]:
    """Return (startup_file_path, file_content) for Windows or Linux XDG."""
    warm_flag = " --warm" if warm else ""
    if getattr(sys, "frozen", False):
        launch = f'"{sys.executable}" serve --foreground{warm_flag}'
    else:
        launch = f'uv run --no-project "{Path(__file__).resolve()}" serve --foreground{warm_flag}'

    if sys.platform == "win32":
        path = Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs/Startup/tonik-serve.vbs"
        content = f'CreateObject("WScript.Shell").Run "{launch.replace(chr(34), chr(34)*2)}", 0, False\n'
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
    help="Minimal Windows bottom-pill TTS player powered by Supertonic.",
    add_completion=False,
    rich_markup_mode="rich",
)
console = Console()


def run_headless(req: SpeechRequest) -> int:
    if req.audio_path:
        import soundfile as sf

        wav, sr = sf.read(req.audio_path, dtype="float32", always_2d=False)
        if getattr(wav, "ndim", 1) > 1:
            wav = wav.mean(axis=1)
        player = AudioPlayer(wav, int(sr), device=req.device, volume=req.volume)
    else:
        from supertonic import TTS

        with console.status("[bold white]Synthesizing audio...[/]", spinner="dots"):
            tts = TTS(model=req.model, auto_download=True)
            style = tts.get_voice_style(voice_name=req.voice)
            wav, _ = tts.synthesize(
                text=req.text,
                voice_style=style,
                total_steps=req.steps,
                speed=req.speed,
                lang=req.lang or detect_language(req.text),
            )
            if req.save:
                tts.save_audio(wav, req.save)
        player = AudioPlayer(wav, int(tts.sample_rate), device=req.device, volume=req.volume)
    player.start()
    try:
        while not player.is_finished:
            time.sleep(0.05)
    except KeyboardInterrupt:
        player.stop()
        return 130
    player.stop()
    return 0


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
    volume: Annotated[Optional[int], typer.Option(help="Volume percent (0-150); uses saved setting if omitted")] = None,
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
    code = run_headless(req) if no_ui else show_or_enqueue(req)
    raise typer.Exit(code=code)


@app.command()
def play(
    path: Annotated[Path, typer.Argument(help="Audio file path (WAV, FLAC, OGG, etc.)")],
    device: Annotated[Optional[int], typer.Option(help="Output audio device index")] = None,
    volume: Annotated[Optional[int], typer.Option(help="Volume percent (0-150); uses saved setting if omitted")] = None,
    no_ui: Annotated[bool, typer.Option("--no-ui", help="Play audio without the popup UI")] = False,
) -> None:
    """Queue and play an audio file with the bottom-pill UI."""
    resolved = path.expanduser().resolve()
    if not resolved.is_file():
        console.print(f"[red]File not found:[/] {resolved}")
        raise typer.Exit(code=2)

    req = SpeechRequest(
        audio_path=str(resolved),
        device=device,
        volume=None if volume is None else volume / 100.0,
    )
    code = run_headless(req) if no_ui else show_or_enqueue(req)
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
    subprocess.Popen(cmd, **kwargs)


@app.command()
def serve(
    warm: Annotated[bool, typer.Option("--warm", help="Preload Supertonic model at startup")] = False,
    model: Annotated[str, typer.Option(help="Model to preload when --warm is set")] = "supertonic-3",
    voice: Annotated[str, typer.Option(help="Voice style to preload when --warm is set")] = "M1",
    foreground: Annotated[bool, typer.Option("--foreground", "-f", help="Run attached in the foreground")] = False,
) -> None:
    """Run tonik as a low-overhead user-session daemon (detaches by default)."""
    if foreground:
        raise typer.Exit(code=run_daemon(warm=warm, model=model, voice=voice))

    from PySide6.QtWidgets import QApplication

    _qt = QApplication.instance() or QApplication(sys.argv)
    if query_remote_status().get("state") != "off":
        console.print("[yellow]Daemon already running.[/]")
        return

    _spawn_detached_serve(warm=warm, model=model, voice=voice)
    for _ in range(30):
        if query_remote_status(timeout_ms=150).get("state") != "off":
            console.print("[green]Daemon started (detached).[/]")
            return
        time.sleep(0.1)
    console.print("[green]Daemon launched in background.[/]")


@app.command()
def status() -> None:
    """Show daemon state (off, idle, or working) and queued items."""
    from PySide6.QtWidgets import QApplication

    _app = QApplication.instance() or QApplication(sys.argv)
    info = query_remote_status()
    state = info.get("state", "off")
    color = {"off": "bright_black", "idle": "green", "working": "red"}.get(state, "white")
    console.print(f"State: [{color} bold]{state}[/]  Queued: [bold]{info.get('queued', 0)}[/]")


@app.command()
def stop() -> None:
    """Stop a running tonik serve daemon."""
    from PySide6.QtWidgets import QApplication

    _app = QApplication.instance() or QApplication(sys.argv)
    if stop_remote_daemon():
        console.print("[green]Daemon stopped.[/]")
    else:
        console.print("[yellow]Daemon is not running (off).[/]")


@app.command()
def autostart(
    action: Annotated[str, typer.Argument(help="install | uninstall | status")] = "status",
    warm: Annotated[bool, typer.Option("--warm", help="Preload model on login")] = False,
) -> None:
    """Manage login autostart for tonik serve (Windows Startup or Linux XDG)."""
    target, content = _autostart_target(warm=warm)
    if action == "install":
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        console.print(f"[green]Installed:[/] {target}")
    elif action == "uninstall":
        if target.exists():
            target.unlink()
            console.print(f"[green]Removed:[/] {target}")
        else:
            console.print("[yellow]Not installed.[/]")
    else:
        exists = target.exists()
        console.print(f"Autostart: [{'green' if exists else 'bright_black'}]{'enabled' if exists else 'disabled'}[/] ({target})")


@app.command()
def volume(
    action: Annotated[str, typer.Argument(help="show | up | down | set")] = "show",
    value: Annotated[Optional[int], typer.Argument(help="Step percent for up/down (default 10), or target for set (0-150)")] = None,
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
    """Check Python, Windows audio devices, ONNX Runtime, and Supertonic."""
    table = Table(title=f"{APP_NAME} v{APP_VERSION} — environment check", border_style="bright_black")
    table.add_column("Component", style="bold white")
    table.add_column("Status")
    ok = True

    table.add_row("Python", f"[green]{sys.version.split()[0]}[/] ({sys.executable})")
    for label, mod_name in [("supertonic", "supertonic"), ("onnxruntime", "onnxruntime"), ("PySide6", "PySide6")]:
        try:
            mod = __import__(mod_name)
            extra = f" ({', '.join(mod.get_available_providers())})" if mod_name == "onnxruntime" else ""
            table.add_row(label, f"[green]{getattr(mod, '__version__', 'ok')}[/]{extra}")
        except Exception as exc:
            table.add_row(label, f"[red]ERROR:[/] {exc}")
            ok = False

    try:
        import sounddevice as sd

        idx = sd.default.device[1]
        devs = sd.query_devices()
        name = devs[idx]["name"] if idx is not None and idx >= 0 else "none"
        table.add_row("Audio out", f"[green]{name}[/] (index {idx})")
    except Exception as exc:
        table.add_row("Audio out", f"[red]ERROR:[/] {exc}")
        ok = False

    caches = list(Path.home().glob(".cache/supertonic*"))
    table.add_row(
        "Model cache",
        ", ".join(str(d) for d in caches) if caches else "[yellow]not downloaded yet (downloads on first run)[/]",
    )
    console.print(table)

    if test_audio and ok:
        req = SpeechRequest(text="Tonik audio check complete.", voice=voice, lang="en")
        code = run_headless(req) if no_ui else show_or_enqueue(req)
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
            table.add_row("*" if idx == default_out else "", str(idx), dev["name"], f"{int(dev['default_samplerate'])} Hz")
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
    _version: Annotated[
        bool,
        typer.Option("--version", "-v", callback=_version_callback, is_eager=True, help="Show version and exit."),
    ] = False,
) -> None:
    """Minimal Windows/Linux bottom-pill TTS player powered by Supertonic."""


@app.command()
def update(
    stable_only: Annotated[bool, typer.Option("--stable", help="Ignore pre-releases")] = False,
    restart: Annotated[bool, typer.Option("--restart/--no-restart", help="Restart daemon if it was running")] = True,
    models: Annotated[bool, typer.Option("--models", help="Only check Supertonic PyPI version and warm model cache")] = False,
    model: Annotated[str, typer.Option(help="Model to verify when --models is set")] = "supertonic-3",
    voice: Annotated[str, typer.Option(help="Voice style when --models is set")] = "M1",
) -> None:
    """Stop tonik, fetch the latest GitHub release, and reinstall cleanly."""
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


def _upgrade_frozen(release: dict) -> None:
    asset_name = "tonik-windows-amd64.exe" if sys.platform == "win32" else "tonik-linux-amd64"
    url = next((a["browser_download_url"] for a in release.get("assets", []) if a["name"] == asset_name), None)
    if not url:
        raise RuntimeError(f"Release asset '{asset_name}' not found.")

    exe = Path(sys.executable).resolve()
    tmp = exe.with_suffix(".new")
    old = exe.with_suffix(".old")
    old.unlink(missing_ok=True)
    urllib.request.urlretrieve(url, tmp)
    if sys.platform != "win32":
        tmp.chmod(0o755)
        os.replace(tmp, exe)
    else:
        exe.rename(old)
        tmp.rename(exe)


@app.command()
def upgrade(
    stable_only: Annotated[bool, typer.Option("--stable", help="Ignore pre-releases")] = False,
    restart: Annotated[bool, typer.Option("--restart/--no-restart", help="Restart daemon if it was running")] = True,
) -> None:
    """Stop tonik, fetch the latest GitHub release, and reinstall cleanly."""
    from PySide6.QtWidgets import QApplication

    _qt = QApplication.instance() or QApplication(sys.argv)
    was_running = query_remote_status().get("state") != "off"
    if was_running:
        stop_remote_daemon()
        console.print("[bright_black]Stopped running daemon.[/]")

    with console.status("[bold white]Checking latest GitHub release...[/]", spinner="dots"):
        rel = _latest_github_release(include_prerelease=not stable_only)
    tag = rel["tag_name"]
    console.print(f"Target release: [bold]{tag}[/] (current: {APP_VERSION})")

    if getattr(sys, "frozen", False):
        with console.status(f"[bold white]Downloading {tag} binary...[/]", spinner="dots"):
            _upgrade_frozen(rel)
    else:
        cmd = ["uv", "tool", "install", "--force", f"git+https://github.com/{REPO_SLUG}.git@{tag}"]
        if sys.platform == "win32" and "uv\\tools\\tonik" in sys.executable.lower():
            # Release running tonik.exe lock before uv replaces Scripts/tonik.exe.
            restart_part = " && tonik serve" if (was_running and restart) else ""
            shell_cmd = f'ping 127.0.0.1 -n 2 > nul && uv tool install --force "git+https://github.com/{REPO_SLUG}.git@{tag}"{restart_part}'
            subprocess.Popen(["cmd", "/c", shell_cmd], creationflags=subprocess.CREATE_NO_WINDOW)
            console.print(f"[green]Scheduled upgrade to {tag}.[/]")
            return
        res = subprocess.run(cmd, check=False)
        if res.returncode != 0:
            raise typer.Exit(code=res.returncode)

    console.print(f"[green]Upgraded to {tag}.[/]")
    if was_running and restart:
        _spawn_detached_serve(warm=False, model="supertonic-3", voice="M1")
        console.print("[green]Daemon restarted.[/]")


@app.command()
def uninstall(
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Skip confirmation prompt")] = False,
) -> None:
    """Stop daemon and remove autostart, config, and installed tonik tool."""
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
            console.print(f"[green]Removed autostart:[/] {startup_file}")
    except Exception:
        pass

    cfg_dir = _config_path().parent
    if cfg_dir.exists():
        shutil.rmtree(cfg_dir, ignore_errors=True)
        console.print(f"[green]Removed config:[/] {cfg_dir}")

    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        if sys.platform == "win32":
            subprocess.Popen(
                ["cmd", "/c", "ping", "127.0.0.1", "-n", "2", ">", "nul", "&", "del", "/f", "/q", str(exe)],
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        else:
            exe.unlink(missing_ok=True)
        console.print(f"[green]Scheduled binary removal:[/] {exe}")
    else:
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
        sys.argv = [sys.argv[0], "speak", *raw]
    app()


if __name__ == "__main__":
    main()
