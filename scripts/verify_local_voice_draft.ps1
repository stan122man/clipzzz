[CmdletBinding()]
param(
    [string]$BaseUrl,
    [string]$ProfileId = "profile-comedy",
    [ValidateRange(30, 900)]
    [int]$TimeoutSeconds = 600
)

$ErrorActionPreference = "Stop"

function Resolve-StanleyUrl {
    if ($BaseUrl) {
        return $BaseUrl.TrimEnd("/")
    }
    $RuntimeFile = Join-Path $env:LOCALAPPDATA "Clipzzz\source-desktop\runtime.json"
    if (-not (Test-Path -LiteralPath $RuntimeFile)) {
        throw "Clipzzz's runtime file was not found. Open Clipzzz first or pass -BaseUrl."
    }
    $Runtime = Get-Content -LiteralPath $RuntimeFile -Raw | ConvertFrom-Json
    if (-not $Runtime.port) {
        throw "Clipzzz's runtime file does not contain a local port."
    }
    return "http://127.0.0.1:$([int]$Runtime.port)"
}

function Get-DatabaseFingerprints {
    param([string]$DatabasePath)

    $Files = @($DatabasePath, "$DatabasePath-wal")
    return @($Files | ForEach-Object {
        if (Test-Path -LiteralPath $_) {
            $Item = Get-Item -LiteralPath $_
            [ordered]@{
                name = $Item.Name
                size = $Item.Length
                modified_utc = $Item.LastWriteTimeUtc.ToString("o")
                sha256 = (Get-FileHash -LiteralPath $_ -Algorithm SHA256).Hash
            }
        }
    })
}

function Get-PendingPlanCount {
    param([string]$Url, [string]$PageId)

    $Response = Invoke-RestMethod "$Url/api/agent/plans/pending?profile_id=$([uri]::EscapeDataString($PageId))&limit=10" -TimeoutSec 15
    return @($Response).Count
}

$Url = Resolve-StanleyUrl
$Health = Invoke-RestMethod "$Url/api/health" -TimeoutSec 10
if ($Health.status -ne "ok" -or -not $Health.database) {
    throw "Clipzzz did not return a healthy local database boundary."
}
$Status = Invoke-RestMethod "$Url/api/agent/status?refresh=true" -TimeoutSec 15
if (-not $Status.transcription.local_only) {
    throw "Clipzzz's voice status is not marked local-only."
}

$VoiceDirectory = Join-Path (Split-Path -Parent ([string]$Health.database)) "cache\voice-commands"
$VoiceFilesBefore = @(Get-ChildItem -LiteralPath $VoiceDirectory -Filter "voice-*" -ErrorAction SilentlyContinue).Count
$PendingBefore = Get-PendingPlanCount -Url $Url -PageId $ProfileId
$DatabaseBefore = Get-DatabaseFingerprints -DatabasePath ([string]$Health.database)

$TempDirectory = Join-Path ([IO.Path]::GetTempPath()) "StanleyClipStudioVerification"
New-Item -ItemType Directory -Path $TempDirectory -Force | Out-Null
$WavePath = Join-Path $TempDirectory "voice-$([guid]::NewGuid().ToString('N')).wav"

try {
    Add-Type -AssemblyName System.Speech
    $Speaker = [System.Speech.Synthesis.SpeechSynthesizer]::new()
    try {
        $Speaker.Rate = -1
        $Speaker.SetOutputToWaveFile($WavePath)
        $Speaker.Speak("How many clips use the selected template?")
    }
    finally {
        $Speaker.Dispose()
    }

    $Stopwatch = [Diagnostics.Stopwatch]::StartNew()
    $Response = Invoke-RestMethod "$Url/api/agent/voice/transcribe" -Method Post -ContentType "audio/wav" -InFile $WavePath -TimeoutSec $TimeoutSeconds
    $Stopwatch.Stop()
}
finally {
    if (Test-Path -LiteralPath $WavePath) {
        [IO.File]::Delete($WavePath)
    }
}

if (-not $Response.local_only) {
    throw "The voice response was not explicitly marked local-only."
}
if ([string]$Response.model -ne [string]$Status.transcription.model) {
    throw "The voice response used $($Response.model), not the advertised $($Status.transcription.model) model."
}
if ([string]$Response.device -notin @("cuda", "cpu")) {
    throw "The voice response did not report a recognised local execution device."
}
$NormalisedText = ([string]$Response.text).ToLowerInvariant() -replace "[^a-z0-9 ]", ""
foreach ($Word in @("clips", "selected", "template")) {
    if ($NormalisedText -notmatch "\b$Word\b") {
        throw "The local voice draft was not useful enough: '$($Response.text)'"
    }
}

$PendingAfter = Get-PendingPlanCount -Url $Url -PageId $ProfileId
$DatabaseAfter = Get-DatabaseFingerprints -DatabasePath ([string]$Health.database)
$VoiceFilesAfter = @(Get-ChildItem -LiteralPath $VoiceDirectory -Filter "voice-*" -ErrorAction SilentlyContinue).Count
if ($PendingAfter -ne $PendingBefore) {
    throw "Voice transcription created or removed an Agent confirmation plan."
}
if (($DatabaseBefore | ConvertTo-Json -Compress) -ne ($DatabaseAfter | ConvertTo-Json -Compress)) {
    throw "Voice transcription changed Clipzzz's SQLite database or WAL file."
}
if ($VoiceFilesAfter -ne $VoiceFilesBefore) {
    throw "Voice transcription left a managed temporary recording behind."
}

[ordered]@{
    verified = $true
    base_url = $Url
    transcript = $Response.text
    language = $Response.language
    confidence = $Response.confidence
    word_count = $Response.word_count
    model = $Response.model
    device = $Response.device
    elapsed_seconds = [math]::Round($Stopwatch.Elapsed.TotalSeconds, 2)
    pending_plans_unchanged = $PendingAfter
    database_unchanged = $true
    voice_temporary_files_unchanged = $true
    transcript_was_not_executed = $true
} | ConvertTo-Json -Depth 6
