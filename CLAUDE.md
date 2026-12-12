# CLAUDE.md

Read [README.md](README.md), [ARCHITECTURE.md](ARCHITECTURE.md), and [AGENTS.md](AGENTS.md) before working in this repository.

## Development Rules

- Run scripts with `uv run --no-project` (`requires-python = ">=3.11,<3.15"`). Never create a local `.venv` in the repo.
- Keep functions small and single-purpose. Use `PillState` subclasses in `states.py` instead of string state flags.
- Use `typer` and `rich` for all CLI commands and output; avoid raw `argparse` or plain `print()`.
- Verify changes with:
  ```powershell
  uv run --no-project tonik.py doctor
  uv run --no-project --with "mcp>=1.0.0,<2" --with PySide6 --python 3.13 python -c "import mcp_server"
  uv run --no-project --python .test-env python -m pytest -q  # see CONTRIBUTING.md
  ```

## Spoken Reports

Follow [AGENTS.md](AGENTS.md): check `tonik` MCP `status()` -> humanize to 1–3 short spoken sentences -> call `speak()`, or fall back to `uv run --no-project tonik.py --no-ui` / `caveman` text.
