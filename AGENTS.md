# AGENTS.md — Spoken Reports with `tonik`

Use `tonik` to deliver short spoken reports on Windows after finishing a substantial task, long summary, or multi-step run.

## Priority Order

1. **MCP server (preferred)**: Call `status()` on the `tonik` MCP server. If it is available and returns `idle` or `working`, compress and humanize your summary and call `speak(text=...)`.
2. **CLI fallback (`--no-ui`)**: If the MCP server is unavailable or `status()` returns `off`, run:
   ```powershell
   uv run --no-project tonik.py --no-ui "Fixed the token refresh race condition. All fourteen auth tests pass now."
   ```
3. **Text fallback (`caveman`)**: If audio fails or is unavailable, keep the written reply terse using `caveman` (`.agents/skills/caveman/SKILL.md`).

> [!IMPORTANT]
> **Desktop UI limitation**: Commands run by an agent execute inside an isolated Windows desktop (`exebox-...`), not the user's `Default` desktop. Audio still plays, **but the bottom-pill UI will not appear on the user's screen** unless the user runs `tonik serve` (or `tonik autostart install`) in their own `Default` desktop session first.

## Language Policy

Speak **only** in the language the user requested or is using, restricted to:
- **English** (`--lang en`)
- **Polish** (`--lang pl`)
- **Russian** (`--lang ru`)

Do not pass any other language code.

## Workflow: Compress, Humanize, Speak

1. **Compress the report** into 1 to 3 short spoken sentences (15–40 words). Lead with what you did or what failed, plus one concrete detail.
2. **Mandatory `humanizer` check**: If the `humanizer` skill (`.agents/skills/humanizer/SKILL.md`) is available, you **must** apply it in **Embedded mode** before generating audio:
   - Remove staging, `not X but Y` contrasts, one-line closers, triads, filler, and stock AI phrasing.
   - Strip markdown, backticks, file paths, underscores, URLs, and bullet points. Write numbers the way people say them aloud.
3. **Deliver** via `tonik` MCP `speak(text=..., lang="en"|"pl"|"ru")` (or `--no-ui` fallback).

### Examples

Raw AI draft (do not pass):
> I have successfully refactored `src/auth/token_refresh.py` and updated the test suite. It's not just a bug fix—it's a comprehensive improvement to session reliability. All 14 tests are now passing seamlessly!

Humanized spoken report (pass this):
> Fixed the token refresh race condition and updated the auth tests. All fourteen cases pass now.

Run the source commands from the repository root. Exclude local paths and speech content from shared reports.

## Diagnostics

```powershell
uv run --no-project tonik.py doctor
uv run --no-project tonik.py status
uv run --no-project tonik.py autostart install
```
