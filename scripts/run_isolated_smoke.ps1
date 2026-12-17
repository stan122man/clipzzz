#requires -Version 5.1

[CmdletBinding()]
param(
    [string]$Python = "",
    [string]$Ffmpeg = "ffmpeg",
    [string]$Ffprobe = "ffprobe",
    [ValidateRange(1, 86400)]
    [int]$TimeoutSeconds = 900,
    [ValidateRange(2, 20)]
    [int]$MinimumCandidates = 2
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$scriptDirectory = Split-Path -Parent $MyInvocation.MyCommand.Path
$repoRoot = Split-Path $scriptDirectory -Parent
$runId = Get-Date -Format "yyyyMMdd-HHmmss-fff"
$runRoot = Join-Path $repoRoot "artifacts\isolated-smoke-$runId"
$fixtureDirectory = Join-Path $runRoot "fixture"
$database = Join-Path $runRoot "stanley.db"
$stdout = Join-Path $runRoot "server.out.log"
$stderr = Join-Path $runRoot "server.err.log"
New-Item -ItemType Directory -Path $fixtureDirectory -Force | Out-Null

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

$listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
$listener.Start()
$port = ([System.Net.IPEndPoint]$listener.LocalEndpoint).Port
$listener.Stop()
$baseUrl = "http://127.0.0.1:$port"

$extraEnvironment = @{}
foreach ($setting in "STANLEY_RETIRE_DEMO", "STANLEY_ALLOW_SIDECAR_TRANSCRIPTS", "STANLEY_SETUP_WIZARD", "STANLEY_EPISODE_LIBRARY_DIR", "STANLEY_OUTPUT_DIR", "STANLEY_CACHE_DIR") {
    $extraEnvironment[$setting] = [Environment]::GetEnvironmentVariable($setting, "Process")
}
$previousDataDirectory = $env:STANLEY_DATA_DIR
$previousDatabase = $env:STANLEY_DATABASE
$server = $null
try {
    $env:STANLEY_RETIRE_DEMO = "0"
    $env:STANLEY_ALLOW_SIDECAR_TRANSCRIPTS = "1"
    $env:STANLEY_SETUP_WIZARD = "0"
    $env:STANLEY_EPISODE_LIBRARY_DIR = Join-Path $runRoot "episodes"
    $env:STANLEY_OUTPUT_DIR = Join-Path $runRoot "exports"
    $env:STANLEY_CACHE_DIR = Join-Path $runRoot "cache"
    $env:STANLEY_DATA_DIR = $runRoot
    $env:STANLEY_DATABASE = $database
    Write-Host "[isolated-smoke] Starting a temporary Clipzzz server at $baseUrl"
    $server = Start-Process -FilePath $Python `
        -ArgumentList @("-m", "uvicorn", "backend.app.main:app", "--host", "127.0.0.1", "--port", [string]$port) `
        -WorkingDirectory $repoRoot `
        -WindowStyle Hidden `
        -RedirectStandardOutput $stdout `
        -RedirectStandardError $stderr `
        -PassThru

    $ready = $false
    for ($attempt = 0; $attempt -lt 80; $attempt++) {
        if ($server.HasExited) {
            throw "The isolated server exited before becoming ready. Review $stderr."
        }
        try {
            $health = Invoke-RestMethod -Uri "$baseUrl/api/health" -TimeoutSec 2
            if ($health.status -eq "ok" -and $health.database -eq $database) {
                $ready = $true
                break
            }
        }
        catch {
            Start-Sleep -Milliseconds 250
        }
    }
    if (-not $ready) {
        throw "The isolated server did not become ready. Review $stderr."
    }

    Write-Host "[isolated-smoke] Personal Clipzzz data is not in scope; all state stays below $runRoot"
    & (Join-Path $scriptDirectory "run_smoke.ps1") `
        -BaseUrl $baseUrl `
        -Database $database `
        -OutputDirectory $fixtureDirectory `
        -Python $Python `
        -Ffmpeg $Ffmpeg `
        -Ffprobe $Ffprobe `
        -TimeoutSeconds $TimeoutSeconds `
        -MinimumCandidates $MinimumCandidates
    if ($LASTEXITCODE -ne 0) {
        throw "The isolated smoke test failed with exit code $LASTEXITCODE. Artifacts were retained at $runRoot."
    }
    Write-Host "[isolated-smoke] Passed. Evidence retained at $runRoot"
}
finally {
    if ($null -ne $server -and -not $server.HasExited) {
        Stop-Process -Id $server.Id -Force -ErrorAction SilentlyContinue
        $server.WaitForExit(5000) | Out-Null
    }
    foreach ($setting in $extraEnvironment.Keys) {
        [Environment]::SetEnvironmentVariable($setting, $extraEnvironment[$setting], "Process")
    }
    $env:STANLEY_DATA_DIR = $previousDataDirectory
    $env:STANLEY_DATABASE = $previousDatabase
}
