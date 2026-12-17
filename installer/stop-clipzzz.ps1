# Only the installed runtime under this directory belongs to this copy.
[CmdletBinding()]
param([switch]$RequireIdle)

$ErrorActionPreference = "Stop"
$Runtime = Join-Path $PSScriptRoot "runtime"
$Processes = @(Get-CimInstance Win32_Process |
    Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($Runtime + "\", [StringComparison]::OrdinalIgnoreCase) })

if ($RequireIdle) {
    # An in-app update is allowed to stop the idle server only. Never close a
    # reopened window, interrupt another worker, or guess if our state is stale.
    if (-not $env:STANLEY_RUNTIME_DIR) { exit 2 }
    $Record = Get-Content -LiteralPath (Join-Path $env:STANLEY_RUNTIME_DIR "runtime.json") -Raw | ConvertFrom-Json
    $Port = [int]$Record.port
    if ($Record.root -ne $PSScriptRoot -or $Port -lt 1 -or $Port -gt 65535) { exit 2 }
    if ($Processes.Count -ne 1 -or $Processes[0].ProcessId -ne [int]$Record.pid -or
        $Processes[0].ExecutablePath -ne (Join-Path $Runtime "python\python.exe") -or
        $Processes[0].CommandLine -notmatch "uvicorn backend\.app\.main:app .*--port $Port(?:\s|$)") { exit 2 }
    $Status = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/desktop/restart-readiness" -TimeoutSec 5 -MaximumRedirection 0
    if ($Status.safe -ne $true) { exit 3 }
}
foreach ($Process in $Processes) {
    $Target = Get-Process -Id $Process.ProcessId -ErrorAction SilentlyContinue
    if ($null -ne $Target -and $Target.Path -eq $Process.ExecutablePath) {
        Stop-Process -InputObject $Target -Force
        if (-not $Target.WaitForExit(10000)) { exit 4 }
    }
}
exit 0
