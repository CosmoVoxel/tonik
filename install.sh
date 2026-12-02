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
printf "\nInstalled in: %s\n" "$DIR"
printf "Start daemon: uv run --no-project \"%s/tonik.py\" serve\n" "$DIR"
printf "MCP path:     %s/mcp_server.py\n" "$DIR"
