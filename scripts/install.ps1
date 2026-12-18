# install.ps1 — Install ai-memory Hermes plugin on Windows
#
# Works when run:
#   • locally from a cloned repo (scripts\install.ps1)
#   • via the iex one-liner: iex ((Invoke-WebRequest -Uri '.../install.ps1').Content)
#
# Options:
#   -DryRun     Show what would be done without making changes
#   -Yes        Skip confirmation prompts
#   -ServerUrl  Server URL written to a new config (default: AI_MEMORY_SERVER_URL,
#               else http://127.0.0.1:49374)
#
# Env vars:
#   FORCE=true            Skip confirmation prompts (same as -Yes)
#   HERMES_HOME           Hermes profile directory (default: %LOCALAPPDATA%\hermes)
#   AI_MEMORY_SERVER_URL  Default for -ServerUrl (default: http://127.0.0.1:49374)
#   AI_MEMORY_PLUGIN_REF  Release tag to install (same as -Ref)
#   REPO_TARBALL_URL      Override the download URL (https only; needs REPO_SHA256)
#   REPO_SHA256           Expected sha256 of the REPO_TARBALL_URL archive
#
# More options:
#   -Ref TAG              Install release TAG (default: the latest release)
#   -InsecureSkipVerify   Allow REPO_TARBALL_URL without REPO_SHA256
param(
    [string]$ServerUrl = $(if ($env:AI_MEMORY_SERVER_URL) { $env:AI_MEMORY_SERVER_URL } else { "http://127.0.0.1:49374" }),
    [switch]$DryRun,
    [switch]$Yes,
    [string]$Ref = "",
    [switch]$InsecureSkipVerify
)

$ErrorActionPreference = "Stop"
$Host.UI.RawUI.WindowTitle = "ai-memory Hermes plugin installer"

# --- Flag resolution ---
$Script:DoDryRun = $DryRun -or ($env:DRY_RUN -eq "true")
$Script:DoYes = $Yes -or ($env:FORCE -eq "true")

$Script:PluginRef = if ($Ref) { $Ref } elseif ($env:AI_MEMORY_PLUGIN_REF) { $env:AI_MEMORY_PLUGIN_REF } else { "latest" }
$Script:InsecureSkipVerify = [bool]$InsecureSkipVerify

# --- Helper functions ---
function Write-Info  { param([string]$Msg) Write-Host "  $Msg" -ForegroundColor Cyan }
function Write-Ok    { param([string]$Msg) Write-Host "  OK: $Msg" -ForegroundColor Green }
function Write-Warn  { param([string]$Msg) Write-Host "  WARNING: $Msg" -ForegroundColor Yellow }
function Write-Err   { param([string]$Msg) Write-Host "ERROR: $Msg" -ForegroundColor Red }

# GitHub archives extract to a single folder named after the ref
# (ai-memory-hermes-plugin-main, ai-memory-hermes-plugin-0.1.3, ...), so find
# it instead of assuming the main branch. Falls back to the download dir,
# which makes the source check below fail with its usual message.
function Get-ArchiveRoot {
    param([string]$Dir)
    $roots = @(Get-ChildItem -LiteralPath $Dir -Directory -ErrorAction SilentlyContinue)
    if ($roots.Count -eq 1) { return $roots[0].FullName }
    return $Dir
}

function Invoke-OrDryRun {
    param([scriptblock]$Action, [string]$Description)
    if ($Script:DoDryRun) {
        Write-Info "[DRY RUN] $Description"
    }
    else {
        & $Action
    }
}

function Confirm-Action {
    param([string]$Message)
    if ($Script:DoDryRun) { return $true }
    if ($Script:DoYes) { return $true }
    if (-not [Console]::IsInputRedirected) {
        Write-Host ""
        Write-Host $Message
        $answer = Read-Host "  Proceed? [y/N]"
        if ($answer -match '^[yY]') { return $true }
        Write-Info "Aborted."
        exit 0
    }
    Write-Host ""
    Write-Host "  NOTE: non-interactive mode detected (piped input)."
    Write-Host "  To skip this prompt, pass -Yes or set FORCE=true."
    Write-Host "  Proceeding with install..."
    return $true
}

# --- Verified download ---
# The plugin comes from a GitHub *release*, not from the main branch: the
# release workflow publishes ai-memory-hermes-plugin.zip with a SHA256SUMS
# file, and the archive is checked against it before anything is unpacked.
# The checksum proves the download is the file the release published; it
# cannot protect against a compromised repository account.
$RepoReleases = "https://github.com/MrLuciano/ai-memory-hermes-plugin/releases"
$ReleaseAsset = "ai-memory-hermes-plugin.zip"

function Get-ReleaseUrl {
    param([string]$Name)
    if ($Script:PluginRef -eq "latest") { return "$RepoReleases/latest/download/$Name" }
    return "$RepoReleases/download/$($Script:PluginRef)/$Name"
}

# Download, verify and unpack the plugin into "$Dest\src". Returns $true on success.
function Get-VerifiedPlugin {
    param([string]$Dest)
    $archive = Join-Path $Dest "plugin.zip"
    if ($env:REPO_TARBALL_URL) {
        if (-not $env:REPO_TARBALL_URL.StartsWith("https://", [System.StringComparison]::OrdinalIgnoreCase)) {
            Write-Err "REPO_TARBALL_URL must be an https:// URL."
            return $false
        }
        $url = $env:REPO_TARBALL_URL
        $expected = "$env:REPO_SHA256".Trim()
        if (-not $expected -and -not $Script:InsecureSkipVerify) {
            Write-Err "REPO_TARBALL_URL needs REPO_SHA256=<sha256 of the archive>,"
            Write-Err "or -InsecureSkipVerify to install it unchecked."
            return $false
        }
    }
    else {
        $url = Get-ReleaseUrl $ReleaseAsset
        $sumsFile = Join-Path $Dest "SHA256SUMS"
        try {
            Invoke-WebRequest -Uri (Get-ReleaseUrl "SHA256SUMS") -OutFile $sumsFile -UseBasicParsing
        }
        catch {
            Write-Err "could not download SHA256SUMS for release '$($Script:PluginRef)': $_"
            return $false
        }
        $expected = ""
        foreach ($line in Get-Content -LiteralPath $sumsFile) {
            $parts = @($line.Trim() -split '\s+')
            if ($parts.Count -eq 2 -and $parts[1].TrimStart('*') -eq $ReleaseAsset) {
                $expected = $parts[0]
                break
            }
        }
        if (-not $expected) {
            Write-Err "SHA256SUMS lists no checksum for $ReleaseAsset."
            return $false
        }
    }
    Write-Info "Downloading: $url"
    try {
        Invoke-WebRequest -Uri $url -OutFile $archive -UseBasicParsing
    }
    catch {
        Write-Err "download failed: $url ($_)"
        return $false
    }
    if ($expected) {
        $actual = (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($actual -ne $expected.ToLowerInvariant()) {
            Write-Err "checksum mismatch for $url"
            Write-Err "  expected $expected"
            Write-Err "  got      $actual"
            return $false
        }
        Write-Info "Verified:    sha256 $actual"
    }
    else {
        Write-Warn "installing an UNVERIFIED archive (-InsecureSkipVerify)."
    }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::ExtractToDirectory($archive, (Join-Path $Dest "src"))
    return $true
}

# Remove the installed plugin path. A junction or symlink is removed as a
# link: Remove-Item -Recurse on a junction deletes the TARGET's contents
# under Windows PowerShell 5.1 - the user's checkout, for a local install.
function Remove-PluginPath {
    param([string]$Path)
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
        $item.Delete()
    }
    else {
        Remove-Item -LiteralPath $Path -Recurse -Force
    }
}

# --- Pre-flight checks ---
function Invoke-Preflight {
    Write-Host ""
    Write-Host "==> Pre-flight checks" -ForegroundColor Cyan
    Write-Host ""

    # 1. HERMES_HOME
    Write-Info "HERMES_HOME:  $HermesHome"
    if (-not (Test-Path $HermesHome)) {
        Write-Warn "$HermesHome does not exist — will be created."
    }

    # 2. Write permissions
    # plugins\ if it exists, else the nearest existing folder on the way up:
    # New-Item -Force would create a missing folder, even in a dry run.
    $checkDir = Join-Path $HermesHome "plugins"
    while ($checkDir -and -not (Test-Path -LiteralPath $checkDir -PathType Container)) {
        $checkDir = Split-Path -Parent $checkDir
    }
    try {
        $testFile = Join-Path $checkDir ".ai-memory-write-test"
        New-Item -ItemType File -Path $testFile -Force | Out-Null
        Remove-Item -Force $testFile
        Write-Ok "Write permissions to $checkDir"
    }
    catch {
        Write-Warn "No write permissions to $checkDir — install may fail."
    }

    # 3. Existing plugin
    if (Test-Path (Join-Path $PluginDir "__init__.py")) {
        Write-Warn "Plugin already installed at $PluginDir"
        Write-Info "This will overwrite all plugin files."
        Write-Info "Config ($ConfigFile) will NOT be touched."
    }
    else {
        Write-Ok "No existing plugin at $PluginDir (fresh install)"
    }

    # 4. Hermes CLI
    $hermes = Get-Command hermes -ErrorAction SilentlyContinue
    if ($hermes) {
        Write-Ok "Hermes CLI found: $($hermes.Source)"
    }
    else {
        Write-Warn "Hermes CLI not found — you will need to enable the plugin manually."
    }

    # 5. Hermes process
    $hermesProc = Get-Process -Name "hermes*" -ErrorAction SilentlyContinue
    if ($hermesProc) {
        Write-Warn "Hermes process appears to be running."
        Write-Info "You will need to restart Hermes after install."
    }

    # 6. ai-memory server
    Write-Info "Checking ai-memory server at $ServerUrl ..."
    try {
        $response = Invoke-WebRequest -Uri "$ServerUrl/admin/status" -TimeoutSec 3 -UseBasicParsing -ErrorAction Stop
        Write-Ok "ai-memory server is reachable"
    }
    catch {
        Write-Warn "ai-memory server at $ServerUrl is not reachable."
        Write-Info "The plugin will install but will not function until the server is running."
    }

    Write-Host ""
    Write-Host "  All pre-flight checks complete." -ForegroundColor Cyan
}

# --- Main ---
Write-Host "==> ai-memory Hermes plugin installer" -ForegroundColor Cyan
Write-Host ""
if ($Script:DoDryRun) {
    Write-Host "  *** DRY RUN MODE — no changes will be made ***" -ForegroundColor Yellow
}

# Locate the script directory
$ScriptPath = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectDir = Split-Path -Parent $ScriptPath
$PluginSrc = Join-Path $ProjectDir "plugins\memory\ai-memory"
$DownloadDir = $null

# If the local repo isn't present (e.g. iex one-liner), download from GitHub.
if (-not (Test-Path (Join-Path $PluginSrc "__init__.py"))) {
    $DownloadDir = Join-Path ([System.IO.Path]::GetTempPath()) ([System.Guid]::NewGuid().ToString())
    if ($Script:DoDryRun) {
        Write-Info "[DRY RUN] Would download and verify release '$($Script:PluginRef)'"
    }
    else {
        $null = New-Item -ItemType Directory -Force -Path $DownloadDir
        if (-not (Get-VerifiedPlugin $DownloadDir)) {
            Remove-Item -Recurse -Force $DownloadDir -ErrorAction SilentlyContinue
            exit 1
        }
    }
    $PluginSrc = Join-Path (Get-ArchiveRoot (Join-Path $DownloadDir "src")) "plugins\memory\ai-memory"

    if (-not $Script:DoDryRun -and -not (Test-Path (Join-Path $PluginSrc "__init__.py"))) {
        Write-Err "downloaded plugin source not found at $PluginSrc"
        if ($DownloadDir) { Remove-Item -Recurse -Force $DownloadDir -ErrorAction SilentlyContinue }
        exit 1
    }
}

# Resolve HERMES_HOME
# Hermes' default home on Windows is %LOCALAPPDATA%\hermes (hermes_constants.py,
# _platform_default_hermes_home, since Hermes 0.22); HERMES_HOME overrides it.
# Up to plugin 0.3.2 these scripts defaulted to %USERPROFILE%\.hermes, which Hermes
# never reads by default, so a plugin found only there is reported.
function Resolve-HermesHome {
    if ($env:HERMES_HOME) { return $env:HERMES_HOME }
    $base = if ($env:LOCALAPPDATA) { $env:LOCALAPPDATA } else { Join-Path $env:USERPROFILE "AppData\Local" }
    $current = Join-Path $base "hermes"
    $legacy = Join-Path $env:USERPROFILE ".hermes"
    if ((Test-Path -LiteralPath (Join-Path $legacy "plugins\ai-memory")) -and
        -not (Test-Path -LiteralPath (Join-Path $current "plugins\ai-memory"))) {
        Write-Warn "Found an old plugin under $legacy, which Hermes does not read unless HERMES_HOME points there."
        Write-Warn "Installing to $current, Hermes' default home. Remove the old copy with uninstall.ps1 and HERMES_HOME=$legacy."
    }
    return $current
}
$HermesHome = Resolve-HermesHome
$PluginDir = Join-Path $HermesHome "plugins\ai-memory"
$ConfigFile = Join-Path $HermesHome "ai-memory.json"

Write-Host "  Source:      $PluginSrc"
Write-Host "  Target:      $PluginDir"
Write-Host "  Server URL:  $ServerUrl"

# Run pre-flight
Invoke-Preflight

# Show planned actions
Write-Host ""
Write-Host "==> Planned actions" -ForegroundColor Cyan
Write-Host ""
Write-Info "1. Create $HermesHome\plugins\ (if needed)"
if ($DownloadDir) {
    Write-Info "2. Copy plugin files from downloaded source -> $PluginDir"
}
else {
    Write-Info "2. Create junction: $PluginSrc -> $PluginDir"
}
if (-not (Test-Path $ConfigFile)) {
    Write-Info "3. Create config: $ConfigFile"
}
else {
    Write-Info "3. Config: $ConfigFile (already exists, untouched)"
}

# Confirmation
$confirmMsg = @"
This will install the ai-memory plugin to:
  $PluginDir

Config file ($ConfigFile) will not be modified if it already exists.
"@
if (-not (Confirm-Action $confirmMsg)) { exit 0 }

# --- Install ---
Write-Host ""
Write-Host "==> Installing" -ForegroundColor Cyan

# Create target directory
Invoke-OrDryRun -Description "Create $HermesHome\plugins\" -Action {
    $null = New-Item -ItemType Directory -Force -Path (Join-Path $HermesHome "plugins")
}

# Create junction (NTFS symlink) or copy
if ($DownloadDir) {
    # Downloaded source lives in a temp dir; copy it so the plugin survives cleanup.
    Invoke-OrDryRun -Description "Remove and copy plugin to $PluginDir" -Action {
        if (Test-Path $PluginDir) { Remove-PluginPath $PluginDir }
        Copy-Item -Recurse -Force $PluginSrc $PluginDir
    }
    Write-Info "Install:     copy (from downloaded source)"
}
elseif ((Get-Command New-Item -ErrorAction SilentlyContinue) -and (Get-PSDrive -PSProvider FileSystem).Count -gt 0) {
    Invoke-OrDryRun -Description "Create junction $PluginDir -> $PluginSrc" -Action {
        if (Test-Path $PluginDir) { Remove-PluginPath $PluginDir }
        New-Item -ItemType Junction -Path $PluginDir -Target $PluginSrc | Out-Null
    }
    Write-Info "Install:     junction"
}
else {
    Invoke-OrDryRun -Description "Copy plugin to $PluginDir" -Action {
        Copy-Item -Recurse -Force $PluginSrc $PluginDir
    }
    Write-Info "Install:     copy"
}

# Write initial config if none exists
if (-not (Test-Path $ConfigFile)) {
    if ($Script:DoDryRun) {
        Write-Info "[DRY RUN] Would create $ConfigFile with server_url=$ServerUrl"
    }
    else {
        $Config = @{
            server_url = $ServerUrl
            search_scope = "project"
        }
        $Config | ConvertTo-Json | Set-Content -Path $ConfigFile -Encoding UTF8
    }
    Write-Info "Config:      $ConfigFile (created)"
}
else {
    Write-Info "Config:      $ConfigFile (exists, untouched)"
}

# Cleanup temp download if used
if ($DownloadDir) {
    Invoke-OrDryRun -Description "Remove temporary download" -Action {
        Remove-Item -Recurse -Force $DownloadDir -ErrorAction SilentlyContinue
    }
    Write-Info "Cleanup:     removed temporary download"
}

# Verify install
if (-not $Script:DoDryRun -and -not (Test-Path (Join-Path $PluginDir "__init__.py"))) {
    Write-Host ""
    Write-Err "install verification failed — $PluginDir\__init__.py is missing."
    exit 1
}

Write-Host ""
if ($Script:DoDryRun) {
    Write-Host "==> Dry run complete. No changes were made." -ForegroundColor Cyan
    Write-Host "    Re-run without -DryRun to apply."
}
else {
    Write-Host "==> Done. Run these commands to enable:" -ForegroundColor Cyan
    Write-Host ""
    Write-Host "    hermes plugins enable ai-memory"
    Write-Host "    hermes memory setup"
    Write-Host "    hermes memory status"
}
