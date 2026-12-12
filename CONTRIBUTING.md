# Contributing to tonik

Contributions—including AI-assisted code and pull requests—are welcome.

## Before You Contribute

1. Read [README.md](README.md), [ARCHITECTURE.md](ARCHITECTURE.md), and [AGENTS.md](AGENTS.md) so you understand the module boundaries, IPC queue, and Windows desktop isolation.
2. Check [CLAUDE.md](CLAUDE.md) / [LLM.txt](LLM.txt) if you are using an AI coding assistant.

## Guidelines

- **Keep it minimal**: No React/Electron, no heavy frameworks, no unnecessary abstractions.
- **PEP 723 standalone**: Keep `tonik.py` and `mcp_server.py` runnable directly via `uv run --no-project`.
- **Small functions & OOP states**: Split long methods into focused helpers; extend `PillState` in `states.py` instead of adding string state checks.
- **CLI standards**: Use `typer` for arguments and `rich` for terminal output.
- **AI disclosure**: AI-generated or AI-assisted PRs are allowed—just verify every change locally and note what was tested.

## Verification

Run these checks before committing:

```powershell
uv run --no-project tonik.py doctor
uv run --no-project tonik.py voices
uv run --no-project tonik.py devices
```

### Pytest

Create an isolated test environment once from the repository root. Repeat with Python 3.11 to cover the lower bound. On Linux, install PortAudio and the Qt runtime libraries listed in README.

```sh
uv venv --python 3.14 .test-env
uv pip install --python .test-env -r pyproject.toml --group test
uv run --no-project --python .test-env python -m pytest -q
uv run --no-project --with detect-secrets python scripts/check_repository.py
```

Tests use offscreen Qt, temporary configuration and unique IPC names. Keep the existing desktop daemon separate. Record the OS, display backend, build and test result when reporting a UI issue. Omit local paths, private utterances and complete log files.
