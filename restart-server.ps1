[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$RuntimeRoot, [int]$ExpectedPid = 0)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$RuntimeFile = Join-Path $RuntimeRoot "runtime.json"
$Marker = Join-Path $RuntimeRoot "restart-requested"
$Log = Join-Path $RuntimeRoot "logs\restart.log"
$Hasher = [Security.Cryptography.SHA256]::Create()
try { $RuntimeHash = -join ($Hasher.ComputeHash([Text.Encoding]::UTF8.GetBytes([IO.Path]::GetFullPath($RuntimeRoot).ToLowerInvariant())) | ForEach-Object { $_.ToString("x2") }) }
finally { $Hasher.Dispose() }
$LockName = "Local\StanleyLifecycle-" + $RuntimeHash
$Mutex = [Threading.Mutex]::new($false, $LockName)
$Locked = $false
try {
    try { $Locked = $Mutex.WaitOne(90000) } catch [Threading.AbandonedMutexException] { $Locked = $true }
    if (-not $Locked) { throw "Another Clipzzz restart is still finishing." }
    $Runtime = Get-Content -LiteralPath $RuntimeFile -Raw | ConvertFrom-Json
    if ([IO.Path]::GetFullPath($Runtime.root) -ne $Root) { throw "Library identity mismatch." }
    if ($ExpectedPid -and $Runtime.pid -ne $ExpectedPid) { return } # A newer server already won.
    $Port = [int]$Runtime.port
    $Status = Invoke-RestMethod "http://127.0.0.1:$Port/api/desktop/restart-readiness" -TimeoutSec 5
    if ($Status.safe -ne $true) {
        New-Item -ItemType File -Path $Marker -Force | Out-Null
        Write-Warning "Clipzzz will restart next time you open it after the current work finishes."
        return
    }
    $Parent = Get-CimInstance Win32_Process -Filter "ProcessId=$([int]$Runtime.pid)"
    $Listeners = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
    if ($Listeners.Count -ne 1) { throw "Cannot identify the Clipzzz listener." }
    $Worker = Get-CimInstance Win32_Process -Filter "ProcessId=$($Listeners[0].OwningProcess)"
    $Bundled = Join-Path $Root "runtime\python\python.exe"
    $ExpectedPython = if (Test-Path -LiteralPath $Bundled) { $Bundled } else { Join-Path $Root ".venv\Scripts\python.exe" }
    $ExpectedHost = Join-Path $Root $(if ($env:STANLEY_CHANNEL -eq "beta") { "Clipzzz BETA.exe" } else { "Clipzzz.exe" })
    $ParentOk = $Parent -and ($Parent.ExecutablePath -eq $ExpectedPython -or $Parent.ExecutablePath -eq $ExpectedHost)
    $CmdPattern = "(uvicorn backend\.app\.main:app|--server) .*--port $Port(?:\s|$)"
    if (-not $ParentOk -or -not $Worker -or
        $Parent.CommandLine -notmatch $CmdPattern -or
        $Worker.CommandLine -notmatch $CmdPattern -or
        ($Worker.ProcessId -ne $Parent.ProcessId -and $Worker.ParentProcessId -ne $Parent.ProcessId) -or
        $Worker.CreationDate -lt $Parent.CreationDate) { throw "Server process identity mismatch." }
    # Recheck after inspection: unknown/busy state always fails closed.
    if ((Invoke-RestMethod "http://127.0.0.1:$Port/api/desktop/restart-readiness" -TimeoutSec 5).safe -ne $true) { return }
    Stop-Process -Id $Worker.ProcessId
    if ($Worker.ProcessId -ne $Parent.ProcessId) { Stop-Process -Id $Parent.ProcessId -ErrorAction SilentlyContinue }
    Wait-Process -Id $Worker.ProcessId -Timeout 10 -ErrorAction SilentlyContinue
    if ($Worker.ProcessId -ne $Parent.ProcessId) { Wait-Process -Id $Parent.ProcessId -Timeout 10 -ErrorAction SilentlyContinue }
    # Same-thread nested launcher can re-enter this named mutex. Other launches
    # wait until the old listener is replaced, rather than choosing a new port.
    $env:STANLEY_RUNTIME_DIR = $RuntimeRoot
    & (Join-Path $Root "start.ps1") -Port $Port -Background -NoBrowser
    if (-not (Invoke-RestMethod "http://127.0.0.1:$Port/api/health" -TimeoutSec 5).status) { throw "Restart did not become healthy." }
    if (Test-Path -LiteralPath $Marker) { Remove-Item -LiteralPath $Marker }
} catch {
    New-Item -ItemType Directory -Path (Split-Path $Log) -Force | Out-Null
    "$(Get-Date -Format o) $($_.Exception.Message)" | Add-Content -LiteralPath $Log
    Write-Warning "Server restart deferred. Existing work has been left alone."
} finally {
    if ($Locked) { $Mutex.ReleaseMutex() }
    $Mutex.Dispose()
}
