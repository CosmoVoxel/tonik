$ErrorActionPreference = "Stop"
$Repo = "https://github.com/CosmoVoxel/tonik.git"
$Dir = Join-Path $env:LOCALAPPDATA "tonik"

if (Test-Path (Join-Path $Dir ".git")) {
    git -C $Dir pull --ff-only
} else {
    git clone --depth 1 --single-branch $Repo $Dir
}

uv run --no-project (Join-Path $Dir "tonik.py") doctor
Write-Host "`nInstalled in: $Dir"
Write-Host "Start daemon: powershell -ExecutionPolicy Bypass -File `"$Dir\tonik.ps1`" serve"
Write-Host "MCP path:     $($Dir.Replace('\', '\\'))\\mcp_server.py"
