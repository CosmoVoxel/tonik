param(
    [Parameter(Position = 0, ValueFromRemainingArguments = $true)]
    [string[]]$ArgsList
)

$ScriptPath = Join-Path $PSScriptRoot "tonik.py"
$UvArgs = @("run", "--no-project", $ScriptPath) + $ArgsList
$StartInfo = [System.Diagnostics.ProcessStartInfo]::new()
$StartInfo.FileName = "uv"
$StartInfo.UseShellExecute = $false
$StartInfo.CreateNoWindow = $true
if ($null -ne $StartInfo.ArgumentList) {
    foreach ($item in $UvArgs) { $StartInfo.ArgumentList.Add($item) }
} else {
    $StartInfo.Arguments = ($UvArgs | ForEach-Object {
        '"' + ($_ -replace '(\\*)"', '$1$1\"' -replace '(\\+)$', '$1$1') + '"'
    }) -join ' '
}
[void][System.Diagnostics.Process]::Start($StartInfo)
