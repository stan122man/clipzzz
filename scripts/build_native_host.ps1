[CmdletBinding()]
param(
    [switch]$Beta
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Csc = Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path -LiteralPath $Csc)) {
    throw "64-bit .NET Framework csc.exe not found at $Csc"
}

$Source = Join-Path $Root "desktop\ClipzzzHost.cs"
$Manifest = Join-Path $Root "desktop\ClipzzzHost.manifest"
$Icon = Join-Path $Root ("assets\branding\" + $(if ($Beta) { "clipzzz-beta.ico" } else { "stanley-clip-studio-crab.ico" }))
$OutExe = Join-Path $Root $(if ($Beta) { "Clipzzz BETA.exe" } else { "Clipzzz.exe" })

if (-not (Test-Path -LiteralPath $Source)) { throw "Missing source: $Source" }
if (-not (Test-Path -LiteralPath $Icon)) { throw "Missing icon: $Icon" }

$CscArgs = @("/nologo", "/target:winexe", "/platform:x64", "/optimize+", "/win32icon:$Icon", "/out:$OutExe")
if (Test-Path -LiteralPath $Manifest) {
    $CscArgs += "/win32manifest:$Manifest"
}
$CscArgs += $Source
& $Csc @CscArgs
if ($LASTEXITCODE -ne 0) {
    throw "csc.exe failed with exit code $LASTEXITCODE"
}
Write-Host "Built $OutExe with embedded icon $(Split-Path -Leaf $Icon)" -ForegroundColor Green
