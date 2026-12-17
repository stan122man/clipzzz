#requires -Version 5.1

[CmdletBinding()]
param(
    [string]$Python = "",
    [string]$Ffmpeg = "ffmpeg",
    [string]$Ffprobe = "ffprobe"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$scriptDirectory = Split-Path -Parent $MyInvocation.MyCommand.Path
$repoRoot = Split-Path $scriptDirectory -Parent

if ([string]::IsNullOrWhiteSpace($Python)) {
    $Python = Join-Path $repoRoot ".venv\Scripts\python.exe"
}
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    throw "Clipzzz's Python environment was not found at $Python. Run .\setup.ps1 first or pass -Python."
}

Push-Location $repoRoot
try {
    & $Python -m scripts.verify_seeded_template_renders --ffmpeg $Ffmpeg --ffprobe $Ffprobe
    if ($LASTEXITCODE -ne 0) {
        throw "Seeded template render verification failed with exit code $LASTEXITCODE."
    }
}
finally {
    Pop-Location
}
