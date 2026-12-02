param(
    [Parameter(Position = 0, ValueFromRemainingArguments = $true)]
    [string[]]$ArgsList
)

$ScriptPath = Join-Path $PSScriptRoot "tonik.py"
$UvArgs = @("run", "--no-project", $ScriptPath) + $ArgsList
Start-Process -FilePath "uv" -ArgumentList $UvArgs -WindowStyle Hidden
