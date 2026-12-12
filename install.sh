#!/usr/bin/env sh
set -eu

REPO="https://github.com/CosmoVoxel/tonik.git"
DIR="${XDG_DATA_HOME:-$HOME/.local/share}/tonik"

if [ -d "$DIR/.git" ]; then
  git -C "$DIR" pull --ff-only
else
  git clone --depth 1 --single-branch "$REPO" "$DIR"
fi

uv run --no-project "$DIR/tonik.py" doctor || true
printf '%s\n' 'Installed in the user data directory.' 'Start from the tonik checkout with uv run --no-project tonik.py serve' 'MCP server: mcp_server.py'
