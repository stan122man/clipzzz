$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$LogRoot = if ($env:STANLEY_RUNTIME_DIR) { Join-Path $env:STANLEY_RUNTIME_DIR "logs" } else { Join-Path $env:LOCALAPPDATA "Clipzzz\source-desktop\logs" }

try {
    & (Join-Path $Root "start.ps1") -AutoPort -App -Background @args
}
catch {
    New-Item -ItemType Directory -Path $LogRoot -Force | Out-Null
    $Message = $_.Exception.Message
    $Message | Set-Content -LiteralPath (Join-Path $LogRoot "launcher-error.log") -Encoding UTF8

    Add-Type -AssemblyName PresentationFramework
    [System.Windows.MessageBox]::Show(
        "$Message`n`nA diagnostic was saved in $LogRoot",
        "Clipzzz",
        [System.Windows.MessageBoxButton]::OK,
        [System.Windows.MessageBoxImage]::Error
    ) | Out-Null
    exit 1
}
