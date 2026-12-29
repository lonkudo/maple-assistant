<#
.SYNOPSIS
    One-command full checkpoint: optionally run tests, then rebuild the
    the distributable folder and its versioned zip (1.0.0 style).

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File release_now.ps1
    powershell -ExecutionPolicy Bypass -File release_now.ps1 -SkipTests
    powershell -ExecutionPolicy Bypass -File release_now.ps1 -SkipTests -Version 1.0.0
    powershell -ExecutionPolicy Bypass -File release_now.ps1 -SkipTests -Minor
#>
param(
    [switch]$SkipTests,
    # 默认只增加最后一段（补丁号）；只有明确要求时才用这两个开关移动第二段或第一段。
    [switch]$Minor,
    [switch]$Major,
    # 明确指定要发布的版本号（例如第一次改用 1.0.0 时），此时不自动加一。
    [string]$Version = ""
)

# Continue: the game workers log to stderr during tests, and Windows
# PowerShell 5.1 surfaces native stderr lines as non-terminating errors.
# Each step gates on $LASTEXITCODE instead, so that noise cannot abort the
# release pipeline.
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path

$python = Join-Path $root ".venv311\Scripts\python.exe"
if (-not (Test-Path $python)) {
    throw "Python 3.11 build environment .venv311 is missing."
}

$tempLog = Join-Path $root "work\release_gate.log"
New-Item -ItemType Directory -Path (Join-Path $root "work") -Force | Out-Null

if (-not $SkipTests) {
    Write-Host "== 1/2 release-gate tests ==" -ForegroundColor Cyan
    Push-Location $root
    & $python -u -m unittest `
        test_movement_worker test_ui_worker test_status_worker `
        test_character_worker test_config_store test_countdown_worker `
        test_lie_detector_worker test_screen_blinker `
        test_minimap_detector test_assistant test_single_instance `
        test_capture_worker test_map_identity test_map_structure_tracker `
        test_versioning test_installer_scripts test_focus_worker `
        test_telegram_notifier `
        test_hotkey_worker test_random_jump_worker `
        *> $tempLog 2>&1
    $testExit = $LASTEXITCODE
    Pop-Location
    if ($testExit -ne 0) {
        Write-Host "release-gate tests FAILED - see $tempLog" -ForegroundColor Red
        exit 1
    }
    Write-Host "release-gate tests OK" -ForegroundColor Green
}

Write-Host "== 2/2 build + zip ==" -ForegroundColor Cyan
$versionPath = Join-Path $root "VERSION"
$hadVersion = Test-Path -LiteralPath $versionPath
$previousVersion = if ($hadVersion) {
    Get-Content -LiteralPath $versionPath -Raw
} else { $null }
$versionPart = if ($Major) { "--major" } elseif ($Minor) { "--minor" } else { "--patch" }
if ([string]::IsNullOrWhiteSpace($Version)) {
    $versionOutput = @(& $python -u (Join-Path $root "versioning.py") `
        next $versionPath $versionPart 2>&1)
    if ($LASTEXITCODE -ne 0 -or $versionOutput.Count -eq 0) {
        $versionOutput | ForEach-Object { Write-Host $_ -ForegroundColor Red }
        exit 1
    }
    $version = $versionOutput[-1].ToString().Trim()
} else {
    $version = $Version.Trim()
}
if ($version -notmatch '^\d+\.\d+\.\d+$') {
    Write-Host "invalid next release version: $version" -ForegroundColor Red
    exit 1
}
[System.IO.File]::WriteAllText(
    $versionPath, "$version`n", [System.Text.Encoding]::ASCII
)
function Restore-VersionFile {
    if ($hadVersion) {
        [System.IO.File]::WriteAllText(
            $versionPath, $previousVersion, [System.Text.Encoding]::ASCII
        )
    } elseif (Test-Path -LiteralPath $versionPath) {
        Remove-Item -LiteralPath $versionPath -Force
    }
}
Write-Host "release version: v$version" -ForegroundColor Green
# Scripts with Chinese text must stay UTF-8 WITH BOM - Windows PowerShell 5.1
# decodes a BOM-less file with the ANSI code page, which can eat the quote that
# follows a Chinese string and turn the script into a parse error at run time.
# Some editors (and patch tools) strip the BOM, so repair automatically: the
# one-command flow must never ship an installer that 安装.bat cannot parse.
foreach ($scriptName in @("build_release.ps1", "install.ps1")) {
    $scriptPath = Join-Path $root $scriptName
    if (-not (Test-Path -LiteralPath $scriptPath)) { continue }
    $bytes = [System.IO.File]::ReadAllBytes($scriptPath)
    if ($bytes.Length -lt 3 -or $bytes[0] -ne 0xEF -or $bytes[1] -ne 0xBB -or $bytes[2] -ne 0xBF) {
        $text = [System.IO.File]::ReadAllText($scriptPath, [System.Text.Encoding]::UTF8)
        [System.IO.File]::WriteAllText(
            $scriptPath, $text, (New-Object System.Text.UTF8Encoding $true)
        )
        Write-Host "$scriptName BOM re-added (UTF-8 with BOM)" -ForegroundColor Yellow
    }
}
$zips = @()
# One package only: no CPU/CUDA split (the API does the work, there is no local model).
Write-Host "building the TwistedGravity package..." -ForegroundColor Cyan
$buildScript = Join-Path $root "build_release.ps1"
& powershell -NoProfile -ExecutionPolicy Bypass `
    -File $buildScript -Version $version -Zip 2>&1
if ($LASTEXITCODE -ne 0) {
    Restore-VersionFile
    Write-Host "build_release.ps1 FAILED" -ForegroundColor Red
    exit 1
}
$zip = Get-Item -LiteralPath (
    Join-Path $root "release\TwistedGravity-$version.zip"
) -ErrorAction SilentlyContinue
if ($null -eq $zip) {
    Restore-VersionFile
    Write-Host "no zip was produced under release\" -ForegroundColor Red
    exit 1
}
$zips += $zip

$zips | ForEach-Object {
    Write-Host ("release ready: " + $_.FullName) -ForegroundColor Green
}

# Keep only the just-created package.  Cleanup happens after the build succeeded, so a failed
# release never destroys the last usable zip.
$keep = @{}
$zips | ForEach-Object { $keep[$_.FullName] = $true }
Get-ChildItem (Join-Path $root "release") -File |
    Where-Object { $_.Name -like "TwistedGravity-*.zip" -or $_.Name -like "HoneyChat-*.zip" -or $_.Name -like "TodoHelper-*.zip" } |
    Where-Object { -not $keep.ContainsKey($_.FullName) } |
    ForEach-Object {
        try {
            Remove-Item -LiteralPath $_.FullName -Force -ErrorAction Stop
            Write-Host ("removed previous package: " + $_.Name) -ForegroundColor DarkGray
        } catch {
            Write-Warning ("could not remove previous package (it may be open): " + $_.Name)
        }
    }
exit 0
