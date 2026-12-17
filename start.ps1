[CmdletBinding()]
param(
    [ValidateRange(1, 65535)]
    [int]$Port = 8765,
    [switch]$AutoPort,
    [switch]$App,
    [switch]$Background,
    [switch]$NoBrowser,
    [switch]$Dev
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$PortWasSpecified = $PSBoundParameters.ContainsKey("Port")
Set-Location -LiteralPath $Root

# Installer builds carry their own Python and FFmpeg in runtime\; a developer
# checkout uses its .venv and the FFmpeg on PATH.
$BundledRuntime = Join-Path $Root "runtime"
$IsBundled = Test-Path -LiteralPath (Join-Path $BundledRuntime "python\python.exe")
$StanleyPython = if ($IsBundled) { Join-Path $BundledRuntime "python\python.exe" } else { Join-Path $Root ".venv\Scripts\python.exe" }
$StanleyPythonW = if ($IsBundled) { Join-Path $BundledRuntime "python\pythonw.exe" } else { Join-Path $Root ".venv\Scripts\pythonw.exe" }
if ($IsBundled) { $env:PATH = (Join-Path $BundledRuntime "ffmpeg") + ";" + $env:PATH }
# Bundled NVIDIA libraries let the speech model use a graphics card (see transcription.py).
if ($IsBundled -and (Test-Path -LiteralPath (Join-Path $BundledRuntime "cuda"))) { $env:STANLEY_CUDA_DLL_DIR = Join-Path $BundledRuntime "cuda" }

function Test-StanleyEndpoint {
    param([int]$CandidatePort)

    try {
        $Health = Invoke-RestMethod -Uri "http://127.0.0.1:$CandidatePort/api/health" -TimeoutSec 1
        return ($Health.status -eq "ok" -and $null -ne $Health.version -and $null -ne $Health.database -and
            ([IO.Path]::GetFullPath($Health.database) -eq $ExpectedDatabase))
    }
    catch {
        return $false
    }
}

function Test-NativeWindowRunning {
    # A second shortcut click should focus the existing window, not restart it.
    try {
        $WindowMutex = [Threading.Mutex]::OpenExisting($NativeMutexName)
        $WindowMutex.Dispose()
        return $true
    }
    catch [Threading.WaitHandleCannotBeOpenedException] { return $false }
    catch { return $true }
}

function Test-PortInUse {
    param([int]$CandidatePort)

    $Listener = Get-NetTCPConnection -State Listen -LocalPort $CandidatePort -ErrorAction SilentlyContinue |
        Where-Object { $_.LocalAddress -in @("127.0.0.1", "0.0.0.0", "::", "::1") } |
        Select-Object -First 1
    return $null -ne $Listener
}

function Get-StanleyDeploymentUpdatedAt {
    # A healthy process can still be running code from before Clipzzz was
    # updated. Compare the remembered server start with every shipped backend
    # module and built frontend asset before deciding it is safe to reuse.
    $Files = @(
        Get-ChildItem -LiteralPath (Join-Path $Root "backend\app") -Recurse -File -ErrorAction SilentlyContinue |
            Where-Object { $_.Extension -in @(".py", ".sql") }
        Get-ChildItem -LiteralPath (Join-Path $Root "frontend\dist") -Recurse -File -ErrorAction SilentlyContinue
        Get-Item -LiteralPath (Join-Path $Root "start.ps1") -ErrorAction SilentlyContinue
        Get-Item -LiteralPath (Join-Path $Root ".env") -ErrorAction SilentlyContinue
        Get-Item -LiteralPath (Join-Path $Root "backend\requirements.txt") -ErrorAction SilentlyContinue
    ) | Where-Object { $null -ne $_ }

    if (-not $Files) {
        return [DateTime]::MinValue
    }

    return ($Files | Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1).LastWriteTimeUtc
}

function Test-RememberedServerIsCurrent {
    param($Runtime)

    try {
        # ConvertFrom-Json may materialise ISO timestamps as DateTime objects,
        # so cast the value directly instead of formatting it through the
        # machine's regional date settings first.
        $StartedAt = ([DateTimeOffset]$Runtime.startedAt).UtcDateTime
        return $StartedAt -ge (Get-StanleyDeploymentUpdatedAt)
    }
    catch {
        return $false
    }
}

function Get-AvailablePort {
    # Port zero asks Windows to reserve an unused ephemeral port for us. The
    # listener is released immediately before Uvicorn claims the same port.
    for ($Attempt = 0; $Attempt -lt 10; $Attempt++) {
        $Listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
        try {
            $Listener.Start()
            $CandidatePort = ([System.Net.IPEndPoint]$Listener.LocalEndpoint).Port
        }
        finally {
            $Listener.Stop()
        }

        if ($CandidatePort -ge 49152 -and -not (Test-PortInUse $CandidatePort)) {
            return $CandidatePort
        }
    }

    throw "Windows could not allocate a free local port for Clipzzz."
}

function Open-StanleyWindow {
    param([string]$Target)

    if ($NoBrowser) {
        return
    }

    if ($App) {
        $NativeHost = Join-Path $Root $(if ($env:STANLEY_CHANNEL -eq "beta") { "Clipzzz BETA.exe" } else { "Clipzzz.exe" })
        if (Test-Path -LiteralPath $NativeHost) {
            $HostArguments = @(
                "--url", $Target,
                "--storage-path", "`"$NativeStorageRoot`"",
                "--runtime-path", "`"$RuntimeRoot`""
            )
            Start-Process -FilePath $NativeHost -ArgumentList $HostArguments -WorkingDirectory $Root -WindowStyle Normal
            return
        }
        $NativeApp = Join-Path $Root "native_app.py"
        $NativePython = $StanleyPythonW
        $NativeArguments = @(
            "`"$NativeApp`"",
            "--url", $Target,
            "--storage-path", "`"$NativeStorageRoot`"",
            "--runtime-path", "`"$RuntimeRoot`""
        )
        Start-Process -FilePath $NativePython -ArgumentList $NativeArguments -WorkingDirectory $Root -WindowStyle Normal
        return
    }

    Start-Process $Target
}

function Wait-ForStanley {
    param(
        [int]$CandidatePort,
        [int]$Attempts = 240
    )

    for ($Attempt = 0; $Attempt -lt $Attempts; $Attempt++) {
        if (Test-StanleyEndpoint $CandidatePort) {
            return $true
        }
        Start-Sleep -Milliseconds 250
    }

    return $false
}

$RuntimeRoot = if ($env:STANLEY_RUNTIME_DIR) {
    $env:STANLEY_RUNTIME_DIR
}
else {
    Join-Path $env:LOCALAPPDATA "Clipzzz\source-desktop"
}
# Source builds do not share browser preferences with other installations.
$NativeStorageRoot = if ($env:STANLEY_DESKTOP_STORAGE_DIR) { $env:STANLEY_DESKTOP_STORAGE_DIR }
elseif ($env:STANLEY_RUNTIME_DIR) { $RuntimeRoot }
else { Join-Path $env:LOCALAPPDATA "Clipzzz\source-window" }
$Hasher = [Security.Cryptography.SHA256]::Create()
try { $RuntimeHash = -join ($Hasher.ComputeHash([Text.Encoding]::UTF8.GetBytes([IO.Path]::GetFullPath($RuntimeRoot).ToLowerInvariant())) | ForEach-Object { $_.ToString("x2") }) }
finally { $Hasher.Dispose() }
$NativeMutexName = "Local\Clipzzz.NativeWindow-" + $RuntimeHash
$RuntimeFile = Join-Path $RuntimeRoot "runtime.json"
$LogRoot = Join-Path $RuntimeRoot "logs"
$env:STANLEY_DESKTOP_STORAGE_DIR = $NativeStorageRoot

# Serialize native close/reopen with server replacement. A second launcher
# must not pick another port while the original listener is restarting.
# Always use the 64-char SHA-256 hash so long/Unicode paths stay under Windows' 260-char mutex limit.
$LockName = "Local\StanleyLifecycle-" + $RuntimeHash
$env:PYTHONUTF8 = "1"
$LifecycleMutex = [Threading.Mutex]::new($false, $LockName)
$LifecycleLocked = $false
try {
try { $LifecycleLocked = $LifecycleMutex.WaitOne(90000) } catch [Threading.AbandonedMutexException] { $LifecycleLocked = $true }
if (-not $LifecycleLocked) { throw "Clipzzz is still restarting. Please try again in a moment." }

$VenvPython = $StanleyPython
$FrontendBuild = Join-Path $Root "frontend\dist\index.html"
$RuntimeReady = (Test-Path -LiteralPath $VenvPython) -and ($Dev -or (Test-Path -LiteralPath $FrontendBuild))
if ($RuntimeReady) {
    & $VenvPython -c "import fastapi, uvicorn, mcp, webview, openai_codex" *> $null
    $RuntimeReady = $LASTEXITCODE -eq 0
}
if (-not $RuntimeReady -and $IsBundled) {
    throw "Some of Clipzzz's files are missing or damaged. Please run the installer again."
}
if (-not $RuntimeReady) {
    Write-Host "Finishing the project-local first-run setup..." -ForegroundColor Cyan
    & (Join-Path $Root "setup.ps1")
}
if (-not (Test-Path -LiteralPath $VenvPython) -or (-not $Dev -and -not (Test-Path -LiteralPath $FrontendBuild))) {
    throw "Setup did not produce a runnable backend and frontend build. Rerun .\setup.ps1 to see the failing step."
}

$ExpectedDatabaseB64 = (& $VenvPython -c "import base64; from backend.app.config import AppConfig; print(base64.b64encode(str(AppConfig.from_env().database_path).encode('utf-8')).decode('ascii'))").Trim()
if ($LASTEXITCODE -ne 0 -or -not $ExpectedDatabaseB64) { throw "Could not identify this Clipzzz library." }
$ExpectedDatabase = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($ExpectedDatabaseB64))

# Recover this installation's live server when a legacy launcher overwrote the
# shared record, or after a crash. Never start a second worker against its DB.
if ($AutoPort -and -not $PortWasSpecified) {
    $Remembered = $null
    try { $Remembered = Get-Content -LiteralPath $RuntimeFile -Raw | ConvertFrom-Json } catch { }
    if (-not ($Remembered -and $Remembered.root -eq $Root -and (Test-StanleyEndpoint ([int]$Remembered.port)))) {
        $ExpectedExe = $StanleyPython
        $ExpectedHostExe = Join-Path $Root $(if ($env:STANLEY_CHANNEL -eq "beta") { "Clipzzz BETA.exe" } else { "Clipzzz.exe" })
        $ServerProcesses = @(Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='Clipzzz.exe' OR Name='Clipzzz BETA.exe'" | Where-Object {
            ($_.ExecutablePath -eq $ExpectedExe -or $_.ExecutablePath -eq $ExpectedHostExe) -and $_.CommandLine -match '(?:uvicorn backend\.app\.main:app|--server) .*--port (\d+)(?:\s|$)'
        })
        foreach ($Process in $ServerProcesses) {
            if ($Process.CommandLine -match '--port (\d+)(?:\s|$)' -and (Test-StanleyEndpoint ([int]$Matches[1]))) {
                $RecoveredPort = [int]$Matches[1]
                New-Item -ItemType Directory -Path $RuntimeRoot -Force | Out-Null
                [pscustomobject]@{port=$RecoveredPort;pid=$Process.ProcessId;root=$Root;startedAt=$Process.CreationDate.ToString("o")} |
                    ConvertTo-Json | Set-Content -LiteralPath $RuntimeFile -Encoding UTF8
                break
            }
        }
    }
}

# The day-to-day launcher remembers its background server. Reuse it only when
# it is healthy. An outdated server needs a deliberate restart, not another
# worker on a new port against the same database.
if ($AutoPort -and -not $PortWasSpecified -and (Test-Path -LiteralPath $RuntimeFile)) {
    try {
        $Runtime = Get-Content -LiteralPath $RuntimeFile -Raw | ConvertFrom-Json
        if (
            $Runtime.root -eq $Root -and
            (Test-StanleyEndpoint ([int]$Runtime.port))
        ) {
            $Port = [int]$Runtime.port
            if ($App -and -not (Test-NativeWindowRunning) -and (-not (Test-RememberedServerIsCurrent $Runtime) -or (Test-Path -LiteralPath (Join-Path $RuntimeRoot "restart-requested")))) {
                & (Join-Path $Root "restart-server.ps1") -RuntimeRoot $RuntimeRoot -ExpectedPid ([int]$Runtime.pid)
            }
        }
    }
    catch { }
}

$ExistingStanley = Test-StanleyEndpoint $Port
if (-not $ExistingStanley) {
    if (($AutoPort -and -not $PortWasSpecified) -or (Test-PortInUse $Port)) {
        $PreviousPort = $Port
        $Port = Get-AvailablePort
        if (Test-PortInUse $PreviousPort) {
            Write-Host "Port $PreviousPort belongs to another program; using free local port $Port." -ForegroundColor Yellow
        }
    }
}

$env:STANLEY_PORT = "$Port"
$Url = "http://127.0.0.1:$Port"

if ($ExistingStanley -or (Test-StanleyEndpoint $Port)) {
    Write-Host "Opening Clipzzz: $Url" -ForegroundColor Green
    Open-StanleyWindow $Url
    exit 0
}

if (Test-PortInUse $Port) {
    # Cover the small race between selecting an ephemeral port and starting the server.
    $Port = Get-AvailablePort
    $env:STANLEY_PORT = "$Port"
    $Url = "http://127.0.0.1:$Port"
}

# Explorer launches may only have the npm wrapper on PATH. Discover the
# registered desktop runtime at launch so Store updates need no path edits.
if (Get-Command Get-AppxPackage -ErrorAction SilentlyContinue) {
    $CodexPackage = Get-AppxPackage -Name OpenAI.Codex -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($CodexPackage.InstallLocation) {
        $DesktopCodex = Join-Path $CodexPackage.InstallLocation "app\resources\codex.exe"
        if (Test-Path -LiteralPath $DesktopCodex -PathType Leaf) {
            $env:STANLEY_DESKTOP_CODEX = $DesktopCodex
        }
    }
}

if ($Dev) {
    $env:STANLEY_API_ORIGIN = $Url
    $Backend = Start-Process -FilePath $VenvPython -ArgumentList "-m", "uvicorn", "backend.app.main:app", "--host", "127.0.0.1", "--port", "$Port", "--reload" -WorkingDirectory $Root -WindowStyle Hidden -PassThru
    try {
        Push-Location (Join-Path $Root "frontend")
        & npm run dev -- --host 127.0.0.1
        if ($LASTEXITCODE -ne 0) { throw "The Vite development server exited with code $LASTEXITCODE." }
    }
    finally {
        Pop-Location
        if (-not $Backend.HasExited) { Stop-Process -Id $Backend.Id }
    }
    exit
}

if ($Background) {
    New-Item -ItemType Directory -Path $LogRoot -Force | Out-Null
    $StdOutLog = Join-Path $LogRoot "server-$Port.log"
    $StdErrLog = Join-Path $LogRoot "server-$Port.error.log"
    $NativeHost = Join-Path $Root $(if ($env:STANLEY_CHANNEL -eq "beta") { "Clipzzz BETA.exe" } else { "Clipzzz.exe" })
    if (Test-Path -LiteralPath $NativeHost) {
        $Server = Start-Process -FilePath $NativeHost -ArgumentList "--server", "--host", "127.0.0.1", "--port", "$Port" -WorkingDirectory $Root -WindowStyle Hidden -RedirectStandardOutput $StdOutLog -RedirectStandardError $StdErrLog -PassThru
    }
    else {
        $Server = Start-Process -FilePath $VenvPython -ArgumentList "-m", "uvicorn", "backend.app.main:app", "--host", "127.0.0.1", "--port", "$Port" -WorkingDirectory $Root -WindowStyle Hidden -RedirectStandardOutput $StdOutLog -RedirectStandardError $StdErrLog -PassThru
    }

    if (-not (Wait-ForStanley $Port)) {
        if (-not $Server.HasExited) {
            Stop-Process -Id $Server.Id -ErrorAction SilentlyContinue
        }
        throw "Clipzzz did not become ready. Details are in $StdErrLog"
    }

    New-Item -ItemType Directory -Path $RuntimeRoot -Force | Out-Null
    [pscustomobject]@{
        port = $Port
        pid = $Server.Id
        root = $Root
        startedAt = (Get-Date).ToString("o")
    } | ConvertTo-Json | Set-Content -LiteralPath $RuntimeFile -Encoding UTF8

    Write-Host "Clipzzz: $Url" -ForegroundColor Green
    Open-StanleyWindow $Url
    exit 0
}

$NativeApp = Join-Path $Root "native_app.py"
$NativePython = $StanleyPythonW
if (-not $NoBrowser) {
    $BrowserJob = Start-Job -ScriptBlock {
        param($Target, $UseApp, $NativePythonPath, $NativeAppPath, $NativeStoragePath, $WorkingDirectory, $NativeRuntimePath)
        for ($Attempt = 0; $Attempt -lt 240; $Attempt++) {
            try {
                $Response = Invoke-RestMethod -Uri "$Target/api/health" -TimeoutSec 1
                if ($Response.status -eq "ok") {
                    if ($UseApp) {
                        $NativeHost = Join-Path $WorkingDirectory $(if ($env:STANLEY_CHANNEL -eq "beta") { "Clipzzz BETA.exe" } else { "Clipzzz.exe" })
                        if (Test-Path -LiteralPath $NativeHost) {
                            $HostArgs = @(
                                "--url", $Target,
                                "--storage-path", "`"$NativeStoragePath`"",
                                "--runtime-path", "`"$NativeRuntimePath`""
                            )
                            Start-Process -FilePath $NativeHost -ArgumentList $HostArgs -WorkingDirectory $WorkingDirectory -WindowStyle Normal
                        }
                        else {
                            $Arguments = @(
                                "`"$NativeAppPath`"",
                                "--url", $Target,
                                "--storage-path", "`"$NativeStoragePath`"",
                                "--runtime-path", "`"$NativeRuntimePath`""
                            )
                            Start-Process -FilePath $NativePythonPath -ArgumentList $Arguments -WorkingDirectory $WorkingDirectory -WindowStyle Normal
                        }
                    }
                    else {
                        Start-Process $Target
                    }
                    return
                }
            }
            catch { }
            Start-Sleep -Milliseconds 250
        }
    } -ArgumentList $Url, [bool]$App, $NativePython, $NativeApp, $NativeStorageRoot, $Root, $RuntimeRoot
}

Write-Host "Clipzzz: $Url" -ForegroundColor Green
Write-Host "Press Ctrl+C to stop it. Imported originals are never modified." -ForegroundColor DarkGray
# Release the startup lifecycle mutex before blocking on the foreground server so
# desktop shortcuts can immediately detect and connect to this running instance.
if ($LifecycleLocked) {
    $LifecycleMutex.ReleaseMutex()
    $LifecycleLocked = $false
}
try {
    & $VenvPython -m uvicorn backend.app.main:app --host 127.0.0.1 --port $Port
    if ($LASTEXITCODE -ne 0) { throw "Clipzzz exited with code $LASTEXITCODE." }
}
finally {
    if ($BrowserJob) {
        Stop-Job $BrowserJob -ErrorAction SilentlyContinue
        Remove-Job $BrowserJob -Force -ErrorAction SilentlyContinue
    }
}


} finally {
    if ($LifecycleLocked) { $LifecycleMutex.ReleaseMutex() }
    $LifecycleMutex.Dispose()
}
