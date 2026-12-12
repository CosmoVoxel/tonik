$ErrorActionPreference = "Stop"
$Repo = "https://github.com/CosmoVoxel/tonik.git"
$Dir = Join-Path $env:LOCALAPPDATA "tonik"

if (Test-Path (Join-Path $Dir ".git")) {
    git -C $Dir pull --ff-only
} else {
    git clone --depth 1 --single-branch $Repo $Dir
}

uv run --no-project (Join-Path $Dir "tonik.py") doctor
if ($LASTEXITCODE -ne 0) { throw "Tonik diagnostics failed." }
Write-Host 'Installed in the local app data folder.'
Write-Host 'Start daemon: uv run --no-project "$env:LOCALAPPDATA\tonik\tonik.py" serve'
Write-Host 'MCP server: mcp_server.py in the same folder.'
