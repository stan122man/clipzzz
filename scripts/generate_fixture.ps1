#requires -Version 5.1

[CmdletBinding()]
param(
    [string]$OutputDirectory = "",
    [string]$Name = "stanley-synthetic-comedy",
    [string]$Ffmpeg = "ffmpeg",
    [string]$Ffprobe = "ffprobe",
    [ValidatePattern("^[A-Za-z0-9._-]*$")]
    [string]$Variant = "",
    [ValidateRange(-10, 10)]
    [int]$SpeechRate = -1,
    [switch]$NoSidecar,
    [switch]$KeepWave,
    [switch]$Force
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$scriptDirectory = Split-Path -Parent $MyInvocation.MyCommand.Path
if ([string]::IsNullOrWhiteSpace($OutputDirectory)) {
    $OutputDirectory = Join-Path (Split-Path $scriptDirectory -Parent) "fixtures\generated"
}

function Resolve-Executable {
    param([Parameter(Mandatory = $true)][string]$Value)

    if (Test-Path -LiteralPath $Value -PathType Leaf) {
        return (Resolve-Path -LiteralPath $Value).Path
    }

    $command = Get-Command $Value -CommandType Application -ErrorAction SilentlyContinue
    if ($null -eq $command) {
        throw "Required executable '$Value' was not found. Pass its path explicitly."
    }
    return $command.Source
}

function Invoke-Checked {
    param(
        [Parameter(Mandatory = $true)][string]$Executable,
        [Parameter(Mandatory = $true)][string[]]$Arguments
    )

    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed with exit code $LASTEXITCODE`: $Executable"
    }
}

if ($Name.IndexOfAny([System.IO.Path]::GetInvalidFileNameChars()) -ge 0) {
    throw "Name contains characters that are not valid in a Windows filename."
}

$ffmpegPath = Resolve-Executable $Ffmpeg
$ffprobePath = Resolve-Executable $Ffprobe
$outputRoot = [System.IO.Path]::GetFullPath($OutputDirectory)
[System.IO.Directory]::CreateDirectory($outputRoot) | Out-Null

$videoPath = Join-Path $outputRoot "$Name.mp4"
$wavePath = Join-Path $outputRoot "$Name.speech.wav"
$sidecarPath = Join-Path $outputRoot "$Name.transcript.json"

foreach ($path in @($videoPath, $wavePath, $sidecarPath)) {
    if ((Test-Path -LiteralPath $path) -and -not $Force) {
        throw "Fixture artifact already exists: $path. Pass -Force to replace generated fixture artifacts."
    }
}

$segments = @(
    "Here is the strange thing about a comedy club: the quietest person in the room always believes they could handle the microphone better than the comic.",
    "At our imaginary Open Mic rehearsal, Jamie Winter watched a confident volunteer walk on stage and announce that no roast could possibly upset him. Alex Rivers smiled, which should have been the first warning.",
    "The volunteer delivered a very long setup about being fearless. Jamie waited through every detail, looked at the stopwatch, and said the brave part was making the audience live through the setup.",
    "The room laughed, the volunteer laughed last, and that reaction was the real payoff. This synthetic story ends with a generous pause so an editor can keep the audience reaction instead of cutting on the final spoken word."
)
if (-not [string]::IsNullOrWhiteSpace($Variant)) {
    $segments += "This is synthetic fixture variant $Variant."
}
$speechText = $segments -join " "

try {
    Add-Type -AssemblyName System.Speech -ErrorAction Stop
}
catch {
    throw "Windows System.Speech is unavailable. Run this script in Windows PowerShell 5.1 or install no dependencies and pass the fixture generation to a Windows machine. Details: $($_.Exception.Message)"
}

$synthesizer = [System.Speech.Synthesis.SpeechSynthesizer]::new()
try {
    $synthesizer.Rate = $SpeechRate
    $synthesizer.Volume = 100
    $synthesizer.SetOutputToWaveFile($wavePath)
    $synthesizer.Speak($speechText)
}
finally {
    $synthesizer.Dispose()
}

$durationText = $null
for ($probeAttempt = 0; $probeAttempt -lt 5; $probeAttempt++) {
    $durationText = (& $ffprobePath -v error -show_entries format=duration -of "default=noprint_wrappers=1:nokey=1" $wavePath | Select-Object -First 1)
    if ($LASTEXITCODE -eq 0 -and -not [string]::IsNullOrWhiteSpace($durationText)) {
        break
    }
    Start-Sleep -Milliseconds 200
}
if ([string]::IsNullOrWhiteSpace($durationText)) {
    throw "ffprobe could not read the generated speech WAV."
}
$durationSeconds = [double]::Parse($durationText.Trim(), [System.Globalization.CultureInfo]::InvariantCulture)
if ($durationSeconds -lt 20) {
    throw "Generated speech was unexpectedly short ($durationSeconds seconds); at least 20 seconds is required for candidate generation."
}

$encoderListing = (& $ffmpegPath -hide_banner -encoders 2>&1 | Out-String)
if ($encoderListing -match "\blibx264\b") {
    $videoEncoderArguments = @("-c:v", "libx264", "-preset", "veryfast", "-crf", "20")
    $videoEncoder = "libx264"
}
elseif ($encoderListing -match "\bh264_nvenc\b") {
    $videoEncoderArguments = @("-c:v", "h264_nvenc", "-preset", "p4", "-cq", "20", "-b:v", "0")
    $videoEncoder = "h264_nvenc"
}
elseif ($encoderListing -match "\bh264_mf\b") {
    $videoEncoderArguments = @("-c:v", "h264_mf", "-b:v", "4M")
    $videoEncoder = "h264_mf"
}
else {
    throw "FFmpeg has no supported H.264 encoder (libx264, h264_nvenc, or h264_mf)."
}

$ffmpegArguments = @(
    "-hide_banner", "-loglevel", "error", "-y",
    "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30",
    "-i", $wavePath,
    "-map", "0:v:0", "-map", "1:a:0",
    "-shortest"
) + $videoEncoderArguments + @(
    "-pix_fmt", "yuv420p",
    "-c:a", "aac", "-b:a", "128k",
    "-movflags", "+faststart",
    $videoPath
)
Invoke-Checked -Executable $ffmpegPath -Arguments $ffmpegArguments

$probeJson = (& $ffprobePath -v error -show_streams -show_format -of json $videoPath | Out-String)
if ($LASTEXITCODE -ne 0) {
    throw "ffprobe could not inspect the generated MP4."
}
$probe = $probeJson | ConvertFrom-Json
$videoStream = $probe.streams | Where-Object { $_.codec_type -eq "video" } | Select-Object -First 1
$audioStream = $probe.streams | Where-Object { $_.codec_type -eq "audio" } | Select-Object -First 1
if ($null -eq $videoStream -or $videoStream.codec_name -ne "h264") {
    throw "Generated fixture does not contain H.264 video."
}
if ($null -eq $audioStream -or $audioStream.codec_name -ne "aac") {
    throw "Generated fixture does not contain AAC audio."
}

if (-not $NoSidecar) {
    $allTokens = [System.Collections.Generic.List[object]]::new()
    $segmentTokenCounts = [System.Collections.Generic.List[int]]::new()
    foreach ($segment in $segments) {
        $tokens = [regex]::Matches($segment, "\S+") | ForEach-Object { $_.Value }
        $segmentTokenCounts.Add($tokens.Count)
        foreach ($token in $tokens) {
            $allTokens.Add($token)
        }
    }

    $paddingSeconds = 0.25
    $usableSeconds = [Math]::Max(0.1, $durationSeconds - (2 * $paddingSeconds))
    $slotSeconds = $usableSeconds / $allTokens.Count
    $wordObjects = [System.Collections.Generic.List[object]]::new()
    for ($index = 0; $index -lt $allTokens.Count; $index++) {
        $token = [string]$allTokens[$index]
        $startMs = [int][Math]::Round(($paddingSeconds + ($index * $slotSeconds)) * 1000)
        $endMs = [int][Math]::Round(($paddingSeconds + (($index + 0.84) * $slotSeconds)) * 1000)
        $normalized = ([regex]::Replace($token, "(^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$)", "")).ToLowerInvariant()
        $wordObjects.Add([pscustomobject]@{
            ordinal = $index
            start_ms = $startMs
            end_ms = [Math]::Max($startMs, $endMs)
            text = $token
            normalized_text = $normalized
            speaker_label = "SPEAKER_00"
            confidence = 1.0
        })
    }

    $segmentObjects = [System.Collections.Generic.List[object]]::new()
    $wordOffset = 0
    for ($segmentIndex = 0; $segmentIndex -lt $segments.Count; $segmentIndex++) {
        $wordCount = $segmentTokenCounts[$segmentIndex]
        $firstWord = $wordObjects[$wordOffset]
        $lastWord = $wordObjects[$wordOffset + $wordCount - 1]
        $segmentObjects.Add([pscustomobject]@{
            ordinal = $segmentIndex
            start_ms = $firstWord.start_ms
            end_ms = $lastWord.end_ms
            text = $segments[$segmentIndex]
            speaker_label = "SPEAKER_00"
            confidence = 1.0
        })
        $wordOffset += $wordCount
    }

    $sidecar = [ordered]@{
        schema_version = 1
        fixture = $true
        variant = if ([string]::IsNullOrWhiteSpace($Variant)) { $null } else { $Variant }
        language = "en"
        engine = "deterministic-sidecar"
        text = $speechText
        duration_ms = [int][Math]::Round($durationSeconds * 1000)
        segments = $segmentObjects
        words = $wordObjects
    }
    $sidecarJson = $sidecar | ConvertTo-Json -Depth 8
    $utf8WithoutBom = [System.Text.UTF8Encoding]::new($false)
    [System.IO.File]::WriteAllText($sidecarPath, $sidecarJson, $utf8WithoutBom)
}

$hash = (Get-FileHash -LiteralPath $videoPath -Algorithm SHA256).Hash.ToLowerInvariant()
$result = [ordered]@{
    video_path = $videoPath
    transcript_sidecar = if ($NoSidecar) { $null } else { $sidecarPath }
    duration_seconds = [Math]::Round($durationSeconds, 3)
    sha256 = $hash
    video_encoder = $videoEncoder
    variant = if ([string]::IsNullOrWhiteSpace($Variant)) { $null } else { $Variant }
    synthetic = $true
}

if (-not $KeepWave) {
    Remove-Item -LiteralPath $wavePath -Force
}

$result | ConvertTo-Json -Depth 4
