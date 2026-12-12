# Tonik roadmap

**Baseline** · 12 December 2026 · [v0.5.0-rc.8](https://github.com/CosmoVoxel/tonik/tree/v0.5.0-rc.8) · `1f1418b`

**Goal for 0.5.0** — make spoken reports reliable, easy to follow and easy to diagnose. Keep the compact black, red and white pill, local playback, the standalone scripts and the existing CLI and MCP interfaces. Windows is the first stable target. Track WSL 2 with WSLg and native Linux separately.

| Order | Work | Evidence needed |
|---|---|---|
| 1 · P0 | Fix cancellation, queue acknowledgements and update recovery | Reproducible regression tests for all three failures |
| 2 · P1 | Add asynchronous diagnostics across the application | One request trace from client to playback, including failures |
| 3 · P1 | Make speech readable and retain the original opaque pill | Visible Windows and WSLg demos, pause and fallback checks |
| 4 · P1 | Verify audio, language selection and library reuse | Matching headless and GUI results, measured trade-offs |
| 5 · Release | Validate installation and distribution | Clean installs, binary smoke tests and a platform report |

Run the visible desktop checks before and after each UI change. Each checkbox describes planned work. The baseline below records tests already run.

## RC.9 validation

Windows and WSLg passed the pytest suite. Wayland and X11 were tested under WSLg. A mixed queue recovered after a damaged WAV. Native Linux desktop login and multi-monitor verification remain open. The original opaque pill is retained without platform labels.

## Baseline and reproduced failures

On Windows with Python 3.14.10, PySide6 6.12.1 and Supertonic 1.3.1, all six modules compiled. CLI help, version, doctor, voices, devices, state checks and registration of the three MCP tools passed. Russian speech with `--no-ui` exited successfully. A pyloudnorm warning occurred before peak limiting. Measure the final signal before drawing conclusions about clipping.

| Priority | Observed on rc.8 | Reproduction |
|---|---|---|
| P0 | An old timer interrupts a new batch in [ui.py](ui.py). | With an offscreen Qt test and fake worker, fail A, dismiss it and start B. Leave B preparing. After 2.95 seconds the pill is idle although B never finished. |
| P0 | [ipc.py](ipc.py) acknowledges a failed enqueue. | Send a valid speak request through a fake socket and raise in the queue handler. The server already wrote `{"ok": true}`. |
| P0 | [tonik.py](tonik.py) leaves the daemon down when release lookup fails. | Mock an idle daemon and raise OSError during release lookup. The upgrade calls stop once and restart zero times. |
| P1 | [audio.py](audio.py) loses the sample dimension. | `normalize_loudness(np.array([0.1]), 24000)` raises IndexError after squeeze. |
| P1 | Polish detection differs from the README. | `detect_language("Cześć")` returns en. Explicit pl is available. |
| P1 | Long text stays truncated throughout playback. | The widget capture from WSLg shows an ellipsis. The rc.8 paint path uses elidedText on each frame. |
| P1 | Qt Wayland warns throughout the window fade. | During show and hide, Qt reports “This plugin does not support setting window opacity”. |

### WSL 2 and WSLg run on 12 December 2026

- **Environment.** Ubuntu 26.04.1 LTS on WSL 2, WSLg 1.0.79, Qt Wayland, 2560 × 1440, Python 3.14.4. The first doctor run found no PortAudio. The successful run used temporary PortAudio, JACK and ALSA PulseAudio libraries, a process-local ALSA configuration and the existing Supertonic 3 model cache.
- **Visible GUI.** The real Qt widget reported an exposed 420 × 58 window and produced a capture during a 10.1-second Russian utterance. Simulated Space presses paused and resumed playback. Position reported by Qt was (1070, 1364). The test exited with code 0.
- **Queue.** An isolated daemon accepted two silent WAVs. Status showed working with one waiting item, returned to idle, then off after stop.
- **Limits.** The capture shows the widget contents. Desktop placement, foreground stacking, perceived audio quality and compositor effects still need human observation. The temporary setup does not establish that a fresh Ubuntu install works. Native X11 and Wayland remain open in [issue #1](https://github.com/CosmoVoxel/tonik/issues/1).

## 1. Reliability first

### First PR · cancellation and immediate replay

- [x] Add `tests/test_queue.py` using pytest and pytest-mock, Qt offscreen and fake playback. Capture callbacks and trigger them deterministically. Run in [CI](.github/workflows/ci.yml) on Windows and Linux.
- [x] Cancel both delayed advances on dismiss and shutdown, including the 2,600 ms error timer and the 220 ms playback timer.
- [x] Ignore stale ready and failed signals. Keep a running QThread alive until it finishes and prevent concurrent use of the same model.
- [x] Reopen while the hide animation is active. Its old completion handler must leave the new batch visible.

**Pass condition.** Cancel A and submit B and C immediately. Only B and C play, once each, in order. While B prepares, status is working with one waiting item. After C it is idle. Exiting during synthesis leaves no live worker behind.

### Queue delivery and daemon startup

- [x] Remove the duplicate voice field. Buffer incomplete newline-delimited messages on both ends. Test fragmented and coalesced messages.
- [x] Acknowledge only after the in-memory queue accepts the request. Return a reason on rejection and check the response value on the client. Keep `queued` and `daemon` in [MCP responses](mcp_server.py). Acceptance and playback completion are distinct events.
- [x] Distinguish an absent daemon, a rejection and an unknown outcome after sending. Only an absent daemon should trigger local GUI playback. Avoid automatic replay after a timeout.
- [ ] Check listen results and startup readiness, including slow `--warm`, simultaneous launches, foreground autostart and repeated serve commands.

**Pass condition.** A mixed speak, play, speak batch uses one FIFO queue. Both clients surface rejection. A slow reply creates no second player. Test the old client against the new daemon because rc.8 treats any reply as success.

### Update recovery

- [x] Resolve the release and verify artifact availability before stopping the daemon. Defer updates by default while work is pending.
- [x] Check stop, replacement and restart outcomes. Recover the previous installation on failure. Respect an initially stopped daemon and `--no-restart`.
- [ ] Separate source checkouts, uv tools and standalone binaries. The installers clone source while upgrade currently installs a global tool for non-frozen builds. Verify which copy starts at login. Keep tonik and tonik-mcp compatible.
- [ ] Exercise paths containing spaces and non-ASCII characters in [tonik.ps1](tonik.ps1), both installers and autostart. Use disposable installations for update and uninstall tests.

**Pass condition.** Simulate network failure, missing assets and replacement failure from off, idle and working states. The previous installation remains usable and no active batch is silently discarded.

## 2. Asynchronous file logging and diagnosis

**Operator experience.** Make file logging opt-in. CLI example: `tonik serve --log-level debug --log-file <path>`. Support the same options for standalone playback and environment settings for MCP and autostart. Show the effective level and file location in `doctor`. A detached child must inherit the chosen settings.

- [x] Use Loguru with a bounded background queue, explicit JSON fields and disabled exception diagnostics. Configure once per process. Let a background writer handle disk I/O. Drain pending records on orderly exit with `logger.complete()`.
- [x] Write UTF-8 JSON Lines. Include UTC time, level, component, event, version, platform, process ID, session ID, request ID, elapsed time and outcome where applicable. Propagate one request ID through CLI or MCP, IPC, worker and player. Test protocol compatibility before adding fields.
- [x] Use per-user log directories and separate files for independent writers. Start with 5 MB rotation and seven-day retention. Make the active daemon file easy to find. Reserve MCP stdout for protocol messages.
- [x] Exclude speech text, audio bytes, full input paths, environment dumps and local variables. Sanitize exception messages too. Keep diagnostics local.
- [x] Exercise unwritable directories, disk pressure, slow writers, simultaneous clients and shutdown. Surface logging failure once, continue playback and bound diagnostic overhead.

| Component | Events to capture |
|---|---|
| CLI, configuration and lifecycle | Launch mode, options applied, configuration fallback, serve readiness, stop, autostart, doctor, update, rollback and uninstall outcomes |
| MCP and IPC | Tool name, connect time, timeout, acceptance, rejection, queue depth and disconnect |
| Queue, UI and [states](states.py) | Enqueue, dequeue, state change, cancel, stale callback, display backend, monitor refresh rate, fallback reason |
| Synthesis and file decoding | Model cache hit or load, language choice, voice, synthesis duration, decode, export and errors |
| [Audio](audio.py) | Device open, sample rate, normalization summary, volume, start, pause, resume, completion and stream errors |

**Pass condition.** Trace a failed and a successful request across processes using only their IDs. Confirm rotation, readable JSON, clean MCP output and no test phrase in logs. Keep logging out of the audio callback, paint loop and animation ticks. Sample counters outside those paths.

## 3. A readable pill on Windows and WSLg

### Follow long speech

- [x] Keep the 420 × 58 footprint, dark surface, white text and red accents. Preserve the original layout and reserve space for elapsed time, the queue badge and close button.
- [x] Measure the rendered text with Qt font metrics. Keep short text still. Clip only the text viewport and scroll overflow smoothly from the first phrase to the last. Hold both ends briefly. Keep the final phrase visible until playback ends.
- [x] Drive position from playback progress so pauses freeze the text, resume continues at the same spot and the next item starts at the beginning. Avoid jumps when the queue count changes. Progress gives approximate alignment. Use phrase timestamps for tighter synchronization only if available.
- [x] Provide reduced motion and a way to read the full text on demand. Check keyboard access, hover, pause, error and close states. Keep current Space, Esc and drag behavior.
- [ ] Test short and long English, Polish and Russian reports, long filenames, punctuation, mixed scripts, scaling from 100% to 200% and large queue counts. Compare captures at the start, middle, pause and end. Stop animation timers while idle.

### Classic appearance

- [x] Keep the original opaque black fill, dark outline, white waveform and red accents. Preserve clear corners outside the rounded shape. The Windows material experiments were retired after desktop testing.
- [x] Use a precise timer based on the active screen refresh rate and smooth the playback position between audio callbacks.
- [ ] Compare desktop placement, readability and animation across monitors and display scales.

### Repeatable visible desktop tests

1. Check `wsl.exe --list --verbose` and `wsl.exe --version` in Windows. In Ubuntu, record the distro, Qt backend, display, PulseAudio endpoint and `tonik doctor` output. Document the minimal installation for a fresh distro, including PortAudio and the audio bridge.
2. Run the Linux build from the checkout in WSL 2 through WSLg with a real display. From the project root in Ubuntu, use the commands below once dependencies and audio are ready. Keep the native Windows build available for comparison.
3. Identify the operating system and build in the test report only. Keep the original pill free of platform labels and request IDs.
4. Observe on the Windows desktop, check actual sound, pause, resume, drag, dismiss, immediately replay and test a mixed file/speech queue. Record a widget capture and a short desktop observation for each backend. Verify that only the test instance exits.
5. Repeat with Qt xcb under WSLg where available. Run native Linux X11 and Wayland separately for login autostart, stacking and audio. Keep offscreen CI for automated regressions.

```bash
uv run --no-project tonik.py doctor
QT_QPA_PLATFORM=wayland uv run --no-project tonik.py speak --lang en \
  "This report is long enough to check scrolling, pause, resume and the final words on screen."
```

## 4. Audio quality, languages and library reuse

### Playback and language tests

- [x] Cover empty input, one sample, silence, stereo, a short WAV, a long file and decoder or device errors. Compare `run_headless` and `SynthWorker` before sharing their file decoding and synthesis code.
- [x] Measure peaks before and after normalization and at 0%, 100% and 150% volume. Count samples affected by the final clip on a synthetic signal. Check live volume changes, pause and resume.
- [x] Prioritize explicit CLI and MCP language selection. Test Polish diacritics, Russian, English and mixed input. Document the English default for ambiguous Latin text and explicit pl selection.
- [x] Verify a bad file yields an actionable CLI error and the daemon continues with the next item. Declare soundfile directly where imported instead of relying on the Supertonic dependency chain.

### Replace duplicated work with maintained components

| Current code | First candidate | Decision test |
|---|---|---|
| Custom text measurement, clipping and animation | PySide6 QFontMetrics, QTextLayout and Qt animation tools | Correct mixed-script layout and smooth motion with no extra idle work |
| Scattered diagnostics and swallowed errors | Loguru with queued sinks | Correlated events without blocking audio or corrupting MCP output |
| Manual configuration and state paths | platformdirs or Qt QStandardPaths | Preserve existing volume settings and support portable builds |
| Manual IPC message splitting | QIODevice line reading on QLocalSocket | Pass split and combined message tests with the existing protocol |
| Release version handling | packaging.version | Compare RC and stable versions consistently across CLI and package metadata |

- [ ] For each replacement, write a behavior test first. Prefer existing Qt and Python facilities when they cover the case. Evaluate maintenance, adoption, license, cold start, binary size and Windows/Linux support before adding a package.
- [ ] Change one component per PR. Remove superseded code, verify standalone PEP 723 scripts, wheel and PyInstaller builds, and record the reason for keeping or rejecting the dependency.
- [x] Turn reported instability into reproducible cases. Record build, backend, source, steps, expected result, observed result and a sanitized request ID. Add a regression test when possible.

## 5. Stable release checklist

| Area | Evidence before release |
|---|---|
| CI | Run model-free tests without audio hardware or a user daemon. Isolate IPC names. Cover Python 3.11 and 3.14. |
| Windows | Real desktop, login startup, cold and warm synthesis, multiple clients, pause, cancellation, classic appearance, no extra console. |
| WSLg and native Linux | Publish separate results by backend, including limitations and outstanding work from issue #1. |
| Installation | Verify checkout, uv tool and binary installs in clean environments. Test MCP, icon, WAV playback and offline reuse of a cached model. |
| Releases | Smoke-test artifacts in [release.yml](.github/workflows/release.yml). New releases currently always receive the prerelease flag. Distinguish RC and stable tags, reconcile CLI, package and changelog versions and test `update --stable`. |
| Documentation | Align README, ARCHITECTURE, LLM.txt and AGENTS with CLI and MCP. Include play, correct the foreground example to `serve --warm --foreground`, and document fallback paths, initial downloads, logs and WSLg setup. |

Release when P0 tests pass, Windows installation and the required UI and audio checks are verified, and limitations are documented in the changelog. Keep native Linux experimental until verified on a real desktop.

## After 0.5.0

Measure cold and warm time to first audio, gaps between items and memory use on long files with fixed text, voice, model and device. Choose the next improvement from the evidence.

- If gaps are disruptive, prepare one upcoming item and test cancellation.
- If agents need playback outcomes, expose request IDs and completion lookup while preserving existing MCP fields.
- If users need to skip a single report, add a separate action and keep Esc for clearing the whole queue.
