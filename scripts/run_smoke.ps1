#requires -Version 5.1

[CmdletBinding()]
param(
    [string]$BaseUrl = $(if ($env:STANLEY_BASE_URL) { $env:STANLEY_BASE_URL } else { "http://127.0.0.1:8765" }),
    [string]$Database = $env:STANLEY_DATABASE,
    [string]$OutputDirectory = "",
    [string]$Python = "",
    [string]$Ffmpeg = "ffmpeg",
    [string]$Ffprobe = "ffprobe",
    [ValidateRange(1, 86400)]
    [int]$TimeoutSeconds = 900,
    [ValidateRange(2, 20)]
    [int]$MinimumCandidates = 2,
    [switch]$AllowExisting,
    [switch]$SkipDatabaseReopen
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$scriptDirectory = Split-Path -Parent $MyInvocation.MyCommand.Path
$repoRoot = Split-Path $scriptDirectory -Parent
if ([string]::IsNullOrWhiteSpace($OutputDirectory)) {
    $OutputDirectory = Join-Path $repoRoot "fixtures\generated"
}
$runId = Get-Date -Format "yyyyMMdd-HHmmss-fff"
$fixtureName = "stanley-smoke-$runId"
$windowsPowerShell = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
if (-not (Test-Path -LiteralPath $windowsPowerShell -PathType Leaf)) {
    throw "Windows PowerShell 5.1 was not found at $windowsPowerShell."
}

if ([string]::IsNullOrWhiteSpace($Python)) {
    $venvPython = Join-Path $repoRoot ".venv\Scripts\python.exe"
    if (Test-Path -LiteralPath $venvPython -PathType Leaf) {
        $Python = $venvPython
    }
    else {
        $pythonCommand = Get-Command python -CommandType Application -ErrorAction SilentlyContinue
        if ($null -eq $pythonCommand) {
            throw "Python was not found. Pass -Python with the project interpreter path."
        }
        $Python = $pythonCommand.Source
    }
}

Write-Host "[smoke] Generating a fresh synthetic fixture variant $runId"
$generatorOutput = & $windowsPowerShell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $scriptDirectory "generate_fixture.ps1") `
    -OutputDirectory $OutputDirectory `
    -Name $fixtureName `
    -Variant $runId `
    -Ffmpeg $Ffmpeg `
    -Ffprobe $Ffprobe
if ($LASTEXITCODE -ne 0) {
    throw "Fixture generator failed with exit code $LASTEXITCODE."
}
$fixture = ($generatorOutput | Out-String) | ConvertFrom-Json

$arguments = @(
    (Join-Path $scriptDirectory "smoke_test.py"),
    "--fixture", [string]$fixture.video_path,
    "--base-url", $BaseUrl,
    "--ffprobe", $Ffprobe,
    "--timeout", [string]$TimeoutSeconds,
    "--min-candidates", [string]$MinimumCandidates
)
if (-not [string]::IsNullOrWhiteSpace($Database)) {
    $arguments += @("--database", $Database)
}
if ($AllowExisting) {
    $arguments += "--allow-existing"
}
if ($SkipDatabaseReopen) {
    $arguments += "--skip-db-reopen"
}

Write-Host "[smoke] Running vertical-slice verification against $BaseUrl"
& $Python @arguments
if ($LASTEXITCODE -ne 0) {
    throw "Smoke test failed with exit code $LASTEXITCODE. Fixture retained at $($fixture.video_path)."
}
