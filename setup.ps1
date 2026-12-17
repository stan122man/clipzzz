[CmdletBinding()]
param(
    [switch]$SkipWhisper
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $Root

function Assert-Command([string]$Name, [string]$Help) {
    if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) {
        throw "$Name was not found. $Help"
    }
}

function Invoke-Checked([string]$Command, [string[]]$ArgumentList) {
    & $Command @ArgumentList
    if ($LASTEXITCODE -ne 0) {
        throw "$Command failed with exit code $LASTEXITCODE."
    }
}

Assert-Command "node" "Install a current Node.js release, then rerun this script."
Assert-Command "npm" "npm is normally included with Node.js."
Assert-Command "ffmpeg" "Install an FFmpeg Windows build and ensure it is on PATH."
Assert-Command "ffprobe" "ffprobe is normally included with FFmpeg."

$NodeVersion = (& node -p "process.versions.node").Trim()
$Node = [version]$NodeVersion
if ($LASTEXITCODE -ne 0 -or -not (
    ($Node.Major -eq 20 -and $Node.Minor -ge 19) -or
    ($Node.Major -eq 22 -and $Node.Minor -ge 13) -or $Node.Major -ge 24
)) {
    throw "Use Node.js 24, 22.13+ (22.x) or 20.19+ (20.x); found '$NodeVersion'."
}
$FfmpegVersion = (& ffmpeg -version | Select-Object -First 1)
if ($FfmpegVersion -notmatch "^ffmpeg version (?:n)?8\.") {
    throw "Install FFmpeg 8.x with libass for this release (found '$FfmpegVersion')."
}
$FfmpegFilters = (& ffmpeg -hide_banner -filters 2>&1 | Out-String)
if ($LASTEXITCODE -ne 0 -or $FfmpegFilters -notmatch "(?m)^ .. ass\s" -or $FfmpegFilters -notmatch "(?m)^ .. subtitles\s") {
    throw "This FFmpeg build must include the ass and subtitles (libass) filters."
}

$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $VenvPython)) {
    $InstalledPython = $null
    if (Get-Command "py" -ErrorAction SilentlyContinue) {
        $Candidate = (& py -3.10 -c "import sys; print(sys.executable)" 2>$null)
        if ($LASTEXITCODE -eq 0) { $InstalledPython = $Candidate.Trim() }
    }
    if (-not $InstalledPython -and (Get-Command "python" -ErrorAction SilentlyContinue)) {
        $Candidate = (& python -c "import sys; assert sys.version_info[:2] == (3, 10); print(sys.executable)" 2>$null)
        if ($LASTEXITCODE -eq 0) { $InstalledPython = $Candidate.Trim() }
    }
    if (-not $InstalledPython -and (Get-Command "uv" -ErrorAction SilentlyContinue)) {
        $Candidate = (& uv python find 3.10 --system 2>$null)
        if ($LASTEXITCODE -eq 0) { $InstalledPython = $Candidate.Trim() }
    }
    if (-not $InstalledPython) {
        throw "An installed Python 3.10 interpreter is required. Install it locally, then rerun setup."
    }
    if (Get-Command "uv" -ErrorAction SilentlyContinue) {
        Invoke-Checked "uv" @("venv", "--python", $InstalledPython, "--seed", ".venv")
    } else {
        Invoke-Checked $InstalledPython @("-m", "venv", ".venv")
    }
}

$VenvVersion = (& $VenvPython -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')").Trim()
if ($LASTEXITCODE -ne 0 -or $VenvVersion -ne "3.10") {
    throw "The project environment must use Python 3.10 (found '$VenvVersion'). Remove only .venv and rerun setup to rebuild it."
}

# Older uv-created environments can intentionally omit pip unless seeded.
& $VenvPython -m pip --version *> $null
if ($LASTEXITCODE -ne 0) {
    Invoke-Checked $VenvPython @("-m", "ensurepip", "--upgrade")
}

# Resolve the same runtime versions as the Windows installer in a single pass.
$Dependencies = @(
    "-m", "pip", "install", "--disable-pip-version-check",
    "-c", (Join-Path $Root "installer\windows-constraints.txt"),
    "-r", (Join-Path $Root "backend\requirements-dev.txt")
)
if (-not $SkipWhisper) {
    $Dependencies += @("-r", (Join-Path $Root "backend\requirements-whisper.txt"))
}
Invoke-Checked $VenvPython $Dependencies

Push-Location (Join-Path $Root "frontend")
try {
    Invoke-Checked "npm" @("ci")
    Invoke-Checked "npm" @("run", "build")
}
finally {
    Pop-Location
}

if (-not (Test-Path -LiteralPath (Join-Path $Root ".env"))) {
    Copy-Item -LiteralPath (Join-Path $Root ".env.example") -Destination (Join-Path $Root ".env")
}

Write-Host ""
Write-Host "Clipzzz is ready. Start it with: .\start.ps1 -App" -ForegroundColor Green
