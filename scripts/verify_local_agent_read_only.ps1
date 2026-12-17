[CmdletBinding()]
param(
    [string]$BaseUrl,
    [string]$ProfileId,
    [ValidateRange(10, 600)]
    [int]$TimeoutSeconds = 180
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

$Url = Resolve-StanleyUrl
$Health = Invoke-RestMethod "$Url/api/health" -TimeoutSec 10
if ($Health.status -ne "ok" -or -not $Health.database) {
    throw "Clipzzz did not return a healthy local database boundary."
}

$Status = Invoke-RestMethod "$Url/api/agent/status?refresh=true" -TimeoutSec 15
if (-not $Status.ollama.available) {
    throw "The configured local Ollama planner is unavailable: $($Status.ollama.reason)"
}

$Bootstrap = Invoke-RestMethod "$Url/api/bootstrap" -TimeoutSec 15
if (-not $ProfileId) { $ProfileId = $Bootstrap.active_profile_id }
$Profile = @($Bootstrap.profiles | Where-Object id -eq $ProfileId) | Select-Object -First 1
if (-not $Profile) {
    throw "Page profile $ProfileId was not found."
}
$TemplateId = [string]$Profile.default_template_id
if (-not $TemplateId) {
    throw "Page profile $ProfileId does not have a default clip template."
}

$PendingBeforeResponse = Invoke-RestMethod "$Url/api/agent/plans/pending?profile_id=$([uri]::EscapeDataString($ProfileId))&limit=10" -TimeoutSec 15
$PendingBeforeCount = @($PendingBeforeResponse).Count
$DatabaseBefore = Get-DatabaseFingerprints -DatabasePath ([string]$Health.database)

$Body = @{
    text = "How many clips use the selected template?"
    use_ollama = $true
    source_ids = @()
    profile_id = $ProfileId
    template_id = $TemplateId
} | ConvertTo-Json

$Stopwatch = [Diagnostics.Stopwatch]::StartNew()
$Response = Invoke-RestMethod "$Url/api/agent/command" -Method Post -ContentType "application/json" -Body $Body -TimeoutSec $TimeoutSeconds
$Stopwatch.Stop()

if (-not $Response.ollama_used -or [string]$Response.planner_provider -notlike "ollama:*") {
    throw "The command did not use the configured local Ollama planner."
}
if ($Response.requires_confirmation) {
    throw "A read-only template-usage question unexpectedly requested confirmation."
}
if (-not $Response.template_usage.read_only) {
    throw "The returned template-usage projection was not explicitly marked read-only."
}
$ReturnedTemplate = @($Response.template_usage.templates | Where-Object template_id -eq $TemplateId) | Select-Object -First 1
if (-not $ReturnedTemplate) {
    throw "The response did not stay scoped to the page's selected default template."
}

$PendingAfterResponse = Invoke-RestMethod "$Url/api/agent/plans/pending?profile_id=$([uri]::EscapeDataString($ProfileId))&limit=10" -TimeoutSec 15
$PendingAfterCount = @($PendingAfterResponse).Count
$DatabaseAfter = Get-DatabaseFingerprints -DatabasePath ([string]$Health.database)
if ($PendingAfterCount -ne $PendingBeforeCount) {
    throw "The read-only command changed the number of pending Agent plans."
}
if (($DatabaseBefore | ConvertTo-Json -Compress) -ne ($DatabaseAfter | ConvertTo-Json -Compress)) {
    throw "The read-only command changed Clipzzz's SQLite database or WAL file."
}

[ordered]@{
    verified = $true
    base_url = $Url
    profile = $Profile.name
    template = $ReturnedTemplate.name
    planner = $Response.planner_provider
    elapsed_seconds = [math]::Round($Stopwatch.Elapsed.TotalSeconds, 2)
    effective_clips = $ReturnedTemplate.effective_clip_count
    saved_timelines = $ReturnedTemplate.saved_timeline_count
    assigned_not_opened = $ReturnedTemplate.assigned_only_count
    pending_plans_unchanged = $PendingAfterCount
    database_unchanged = $true
    message = $Response.message
} | ConvertTo-Json -Depth 6
