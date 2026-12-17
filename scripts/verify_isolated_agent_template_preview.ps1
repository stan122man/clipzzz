#requires -Version 5.1

[CmdletBinding()]
param(
    [string]$Python = "",
    [ValidateRange(10, 300)]
    [int]$TimeoutSeconds = 120
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Get-Fingerprints {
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

$ScriptDirectory = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Split-Path $ScriptDirectory -Parent
$RunId = Get-Date -Format "yyyyMMdd-HHmmss-fff"
$RunRoot = Join-Path $RepoRoot "artifacts\isolated-agent-template-preview-$RunId"
$Database = Join-Path $RunRoot "stanley.db"
$Stdout = Join-Path $RunRoot "server.out.log"
$Stderr = Join-Path $RunRoot "server.err.log"
$Manifest = Join-Path $RunRoot "verification.json"
New-Item -ItemType Directory -Path $RunRoot -Force | Out-Null

if ([string]::IsNullOrWhiteSpace($Python)) {
    $VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $VenvPython -PathType Leaf)) {
        throw "Clipzzz's project-local Python was not found. Run setup.ps1 or pass -Python."
    }
    $Python = $VenvPython
}

$Listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
$Listener.Start()
$Port = ([System.Net.IPEndPoint]$Listener.LocalEndpoint).Port
$Listener.Stop()
$BaseUrl = "http://127.0.0.1:$Port"

$PersonalDatabase = Join-Path $env:LOCALAPPDATA "Clipzzz\source-data\stanley.db"
$PersonalBefore = Get-Fingerprints -DatabasePath $PersonalDatabase
$PreviousEnvironment = @{
    STANLEY_RETIRE_DEMO = $env:STANLEY_RETIRE_DEMO
    STANLEY_EPISODE_LIBRARY_DIR = $env:STANLEY_EPISODE_LIBRARY_DIR
    STANLEY_SETUP_WIZARD = $env:STANLEY_SETUP_WIZARD
    STANLEY_DATA_DIR = $env:STANLEY_DATA_DIR
    STANLEY_DATABASE = $env:STANLEY_DATABASE
    STANLEY_CACHE_DIR = $env:STANLEY_CACHE_DIR
    STANLEY_OUTPUT_DIR = $env:STANLEY_OUTPUT_DIR
    STANLEY_AUTOMATIC_BACKUP_HOURS = $env:STANLEY_AUTOMATIC_BACKUP_HOURS
}
$Server = $null
$Verification = $null
try {
    $env:STANLEY_RETIRE_DEMO = "0"
    $env:STANLEY_SETUP_WIZARD = "0"
    $env:STANLEY_EPISODE_LIBRARY_DIR = Join-Path $RunRoot "episodes"
    $env:STANLEY_DATA_DIR = $RunRoot
    $env:STANLEY_DATABASE = $Database
    $env:STANLEY_CACHE_DIR = Join-Path $RunRoot "cache"
    $env:STANLEY_OUTPUT_DIR = Join-Path $RunRoot "outputs"
    $env:STANLEY_AUTOMATIC_BACKUP_HOURS = "0"

    $Server = Start-Process -FilePath $Python `
        -ArgumentList @("-m", "uvicorn", "backend.app.main:app", "--host", "127.0.0.1", "--port", [string]$Port) `
        -WorkingDirectory $RepoRoot `
        -WindowStyle Hidden `
        -RedirectStandardOutput $Stdout `
        -RedirectStandardError $Stderr `
        -PassThru

    $Ready = $false
    for ($Attempt = 0; $Attempt -lt 100; $Attempt++) {
        if ($Server.HasExited) {
            throw "The isolated Clipzzz server exited before becoming ready. Review $Stderr."
        }
        try {
            $Health = Invoke-RestMethod "$BaseUrl/api/health" -TimeoutSec 2
            if ($Health.status -eq "ok" -and [IO.Path]::GetFullPath([string]$Health.database) -eq [IO.Path]::GetFullPath($Database)) {
                $Ready = $true
                break
            }
        }
        catch {
            Start-Sleep -Milliseconds 250
        }
    }
    if (-not $Ready) {
        throw "The isolated Clipzzz server did not become ready. Review $Stderr."
    }

    $Status = Invoke-RestMethod "$BaseUrl/api/agent/status?refresh=true" -TimeoutSec 15
    if (-not $Status.ollama.available) {
        throw "The configured local Ollama planner is unavailable: $($Status.ollama.reason)"
    }

    $Bootstrap = Invoke-RestMethod "$BaseUrl/api/bootstrap" -TimeoutSec 15
    $Profile = @($Bootstrap.profiles | Where-Object id -eq "profile-stories") | Select-Object -First 1
    if (-not $Profile -or -not $Profile.default_template_id) {
        throw "The isolated database did not seed the Stories page and its default template."
    }
    $TemplateId = [string]$Profile.default_template_id
    $TemplatesBefore = Invoke-RestMethod "$BaseUrl/api/templates?profile_id=profile-stories" -TimeoutSec 15
    $TemplateBefore = @($TemplatesBefore | Where-Object id -eq $TemplateId) | Select-Object -First 1
    if (-not $TemplateBefore) {
        throw "The seeded Stories template was not returned by the isolated API."
    }
    $RevisionsBefore = @(Invoke-RestMethod "$BaseUrl/api/templates/$([uri]::EscapeDataString($TemplateId))/revisions" -TimeoutSec 15)

    $Command = 'Customize the selected template: use Arial Black font, font size 82, word pop captions, text colour #F4F4F4, highlight colour #4AC7FF, outline colour #111111, outline width 7, uppercase captions, 4:5 format, wide with background layout, 25 fps, export quality 21, export folder "Stories/{source}", filename "{candidate}-story.mp4".'
    $Body = @{
        text = $Command
        use_ollama = $true
        source_ids = @()
        profile_id = "profile-stories"
        template_id = $TemplateId
    } | ConvertTo-Json

    $Stopwatch = [Diagnostics.Stopwatch]::StartNew()
    $Response = Invoke-RestMethod "$BaseUrl/api/agent/command" -Method Post -ContentType "application/json" -Body $Body -TimeoutSec $TimeoutSeconds
    $Stopwatch.Stop()

    if (-not $Response.ollama_used -or [string]$Response.planner_provider -notlike "ollama:*") {
        throw "The real local planner was not attributed on the template preview."
    }
    if (-not $Response.requires_confirmation -or -not $Response.plan_id) {
        throw "The reusable template change did not stop at a confirmation preview."
    }
    if ([string]$Response.template_update.phase -ne "preview") {
        throw "The returned reusable template summary was not a preview."
    }
    if ([int]$Response.template_update.existing_clips_changed -ne 0) {
        throw "The preview claimed that existing clips changed."
    }

    $Proposed = $Response.template_update.template.config
    $Expected = [ordered]@{
        font = [string]$Proposed.captions.font_family -eq "Arial Black"
        font_size = [double]$Proposed.captions.font_size -eq 82
        animation = [string]$Proposed.captions.animation -eq "pop"
        text_colour = [string]$Proposed.captions.primary_color -eq "#F4F4F4"
        highlight_colour = [string]$Proposed.captions.highlight_color -eq "#4AC7FF"
        outline_colour = [string]$Proposed.captions.outline_color -eq "#111111"
        outline_width = [double]$Proposed.captions.outline_width -eq 7
        uppercase = [bool]$Proposed.captions.uppercase
        format = [string]$Proposed.output.format -eq "portrait_4_5"
        layout = [string]$Proposed.layout.mode -eq "background"
        frame_rate = [int]$Proposed.output.fps -eq 25
        quality = [int]$Proposed.export.quality_crf -eq 21
        folder = [string]$Proposed.export.folder_template -eq "Stories/{source}"
        filename = [string]$Proposed.export.filename_template -eq "{candidate}-story.mp4"
    }
    $Missing = @($Expected.GetEnumerator() | Where-Object { -not $_.Value } | ForEach-Object Key)
    if ($Missing.Count) {
        throw "The preview omitted or altered requested settings: $($Missing -join ', ')"
    }

    $TemplatesAfter = Invoke-RestMethod "$BaseUrl/api/templates?profile_id=profile-stories" -TimeoutSec 15
    $TemplateAfter = @($TemplatesAfter | Where-Object id -eq $TemplateId) | Select-Object -First 1
    $RevisionsAfter = @(Invoke-RestMethod "$BaseUrl/api/templates/$([uri]::EscapeDataString($TemplateId))/revisions" -TimeoutSec 15)
    if (($TemplateBefore | ConvertTo-Json -Depth 20 -Compress) -ne ($TemplateAfter | ConvertTo-Json -Depth 20 -Compress)) {
        throw "The saved Stories template changed before confirmation."
    }
    if ($RevisionsAfter.Count -ne $RevisionsBefore.Count) {
        throw "The template gained an immutable revision before confirmation."
    }

    $Pending = Invoke-RestMethod "$BaseUrl/api/agent/plans/pending?profile_id=profile-stories&limit=10" -TimeoutSec 15
    if (@($Pending).Count -ne 1 -or [string]$Pending[0].plan_id -ne [string]$Response.plan_id) {
        throw "The isolated database did not contain exactly the reviewed confirmation plan."
    }
    Invoke-RestMethod "$BaseUrl/api/agent/plans/$([uri]::EscapeDataString([string]$Response.plan_id))/dismiss" -Method Post -TimeoutSec 15 | Out-Null

    $PersonalAfter = Get-Fingerprints -DatabasePath $PersonalDatabase
    if (($PersonalBefore | ConvertTo-Json -Compress) -ne ($PersonalAfter | ConvertTo-Json -Compress)) {
        throw "The isolated verifier changed Clipzzz's personal SQLite database or WAL."
    }

    $Verification = [ordered]@{
        verified = $true
        artifact_root = $RunRoot
        profile = $Profile.name
        template = $TemplateBefore.name
        planner = $Response.planner_provider
        elapsed_seconds = [math]::Round($Stopwatch.Elapsed.TotalSeconds, 2)
        proposed_change_count = [int]$Response.template_update.change_count
        requested_settings_verified = @($Expected.Keys)
        requires_confirmation = $true
        saved_template_unchanged = $true
        template_history_unchanged = $true
        existing_clips_changed = 0
        personal_database_unchanged = $true
        plan_dismissed_without_confirmation = $true
    }
    $Verification | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $Manifest -Encoding UTF8
    $Verification | ConvertTo-Json -Depth 8
}
finally {
    if ($null -ne $Server -and -not $Server.HasExited) {
        Stop-Process -Id $Server.Id -Force -ErrorAction SilentlyContinue
        $Server.WaitForExit(5000) | Out-Null
    }
    foreach ($Name in $PreviousEnvironment.Keys) {
        [Environment]::SetEnvironmentVariable($Name, $PreviousEnvironment[$Name], "Process")
    }
}
