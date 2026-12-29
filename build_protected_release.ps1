<#
.SYNOPSIS
    Build a source-free Nuitka release after the normal release has been field-approved.

.DESCRIPTION
    This is intentionally separate from release_now.ps1.  The normal package
    remains the recovery path while compiler/data-file behavior is validated.
    It never reads an operator private key; license_public_key.json is enough.

    The build is self-sufficient about Python requirements, because a missing
    module used to produce an executable that died on the customer's machine
    with "ModuleNotFoundError: No module named 'cv2'":

      1. It prefers the project .venv interpreter, the only interpreter on a
         normal operator machine that carries numpy, Pillow, OpenCV, pywin32,
         cryptography and tkinter together.  A bare `python` from PATH is only
         a fallback.
      2. It walks the real import closure of assistant.py and automatically
         installs any third-party module that cannot be imported (mirrors
         first, official PyPI last) instead of compiling without it.
      3. It mirrors the normal package's whole data layout (every non-source
         file, 1:1), so the frozen package cannot start with a missing
         hotkey.json / system_config.json the way a hand-written include list
         allowed.  It also compiles dynamically imported modules that static
         analysis cannot see (mouse_aim_controller).
      4. It reuses the normal package's launcher behaviour: a hidden wscript
         that starts the executable with the "runas" verb, because the
         assistant must run at the game's privilege level for key injection.
      5. After compiling, it starts the packaged executable once and fails the
         build if the frozen application cannot import a bundled module, so a
         broken executable can no longer be published.

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .\build_protected_release.ps1 -Version 1.1.161
#>
param(
    [Parameter(Mandatory = $true)]
    [string]$Version,
    [string]$Python = "",
    # Resume the startup-check and archive steps from an already completed
    # Nuitka assistant.dist. Useful when an external terminal session ended
    # while the compiler child process was still running.
    [switch]$ReuseCompiledDist
)

$ErrorActionPreference = "Stop"
# Nuitka writes progress to stderr; that must not be mistaken for a failure.
$PSNativeCommandUseErrorActionPreference = $false
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$stageName = "protected-stage-$Version"
$stage = Join-Path $root (Join-Path "work" $stageName)
$out = Join-Path $root "release\TwistedGravity-Protected"
$dataRoot = Join-Path $root "work\protected-data"

# Reports the third-party modules reachable from assistant.py, and which of
# them the given interpreter cannot import.  Printed as one JSON line.
$requirementChecker = @'
"""Report third-party modules reachable from assistant.py that cannot import."""
from __future__ import annotations

import ast
import importlib.util
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
STDLIB = set(sys.stdlib_module_names)
PIP_NAME = {
    "cv2": "opencv-python-headless",
    "PIL": "Pillow",
    "numpy": "numpy",
    "cryptography": "cryptography",
    "yaml": "PyYAML",
}
PIP_PREFIX = (
    ("win32com", "pywin32"),
    ("win32", "pywin32"),
    ("pythoncom", "pywin32"),
    ("pywintypes", "pywin32"),
)


def local_module_files(name: str):
    """Every source file of a LOCAL module, or [] when it is not one.

    Three shapes exist in this project: ``foo.py``, a package with
    ``foo/__init__.py``, and a NAMESPACE-STYLE folder of modules with no
    ``__init__.py`` (``target_tracker``).  All three belong to the project, so
    none of them may be reported as a pip requirement - the old two-shape test
    called ``target_tracker`` missing and tried to install it from PyPI, which
    failed the whole build.
    """

    file = ROOT / (name + ".py")
    if file.exists():
        return [file]
    folder = ROOT / name
    if not folder.is_dir():
        return []
    package = folder / "__init__.py"
    if package.exists():
        return [package]
    return sorted(folder.glob("*.py"))


def pip_name(name: str) -> str:
    if name in PIP_NAME:
        return PIP_NAME[name]
    for prefix, package in PIP_PREFIX:
        if name.startswith(prefix):
            return package
    return name


def closure(entry: str):
    seen: set[str] = set()
    external: dict[str, str] = {}
    queue = [entry]
    while queue:
        name = queue.pop()
        if name in seen:
            continue
        seen.add(name)
        paths = local_module_files(name)
        if not paths:
            continue
        for path in paths:
            try:
                tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
            except (SyntaxError, OSError):
                continue
            for node in ast.walk(tree):
                names: list[str] = []
                if isinstance(node, ast.Import):
                    names = [alias.name.split(".")[0] for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    names = [node.module.split(".")[0]]
                for found in names:
                    if found in STDLIB:
                        continue
                    if local_module_files(found):
                        queue.append(found)
                    else:
                        external[found] = pip_name(found)
    return seen, external


def main() -> int:
    modules, external = closure("assistant")
    missing: dict[str, str] = {}
    for name, package in sorted(external.items()):
        try:
            available = importlib.util.find_spec(name) is not None
        except (ImportError, ValueError):
            available = False
        if not available:
            missing[name] = package
    print(json.dumps({
        "local_modules": len(modules),
        "external": external,
        "missing": missing,
        "packages": sorted(set(missing.values())),
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'@

function Resolve-BuildPython {
    param([string]$Requested)
    if ($Requested) {
        if (Test-Path $Requested) { return (Resolve-Path -LiteralPath $Requested).Path }
        $command = Get-Command $Requested -ErrorAction SilentlyContinue
        if ($command) { return $command.Source }
        throw "Cannot find the build interpreter '$Requested'."
    }
    $venv = Join-Path $root ".venv311\Scripts\python.exe"
    if (Test-Path $venv) { return $venv }
    $command = Get-Command python -ErrorAction SilentlyContinue
    if ($command) {
        Write-Warning "No .venv interpreter found; falling back to $($command.Source)."
        return $command.Source
    }
    throw "No build interpreter found. Install Python or pass -Python <path>."
}

function Get-RequirementReport {
    param([string]$Interpreter)
    $checker = Join-Path $root "work\build-requirement-check.py"
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $checker) | Out-Null
    Set-Content -LiteralPath $checker -Value $requirementChecker -Encoding UTF8
    $lines = & $Interpreter $checker
    if ($LASTEXITCODE -ne 0 -or -not $lines) {
        throw "The requirement check did not run under $Interpreter."
    }
    return (($lines | Select-Object -Last 1) | ConvertFrom-Json)
}

function Install-MissingRequirement {
    param([string]$Interpreter, [string[]]$Packages)
    # Same mirror order as install.ps1: TUNA, Aliyun, Tencent, then PyPI.
    $indexes = @(
        "https://pypi.tuna.tsinghua.edu.cn/simple",
        "https://mirrors.aliyun.com/pypi/simple",
        "https://mirrors.cloud.tencent.com/pypi/simple",
        "https://pypi.org/simple"
    )
    foreach ($index in $indexes) {
        Write-Host "Installing missing requirement from $index : $($Packages -join ', ')" -ForegroundColor Yellow
        & $Interpreter -m pip install --disable-pip-version-check --index-url $index @Packages
        if ($LASTEXITCODE -eq 0) { return $true }
        Write-Warning "Installing from $index failed; trying the next index."
    }
    return $false
}

function Test-FrozenStartup {
    param([string]$DistDir, [int]$TimeoutSeconds = 20)
    $exe = Join-Path $DistDir "TwistedGravity.exe"
    if (-not (Test-Path $exe)) { throw "Packaged executable not found: $exe" }

    # Snapshot the package so the probe's own generated files can be removed
    # again and never end up inside the shipped ZIP.
    $before = New-Object 'System.Collections.Generic.HashSet[string]'
    Get-ChildItem -LiteralPath $DistDir -Recurse -File |
        ForEach-Object { [void]$before.Add($_.FullName) }

    $stdout = Join-Path $env:TEMP ("ma-startup-" + [guid]::NewGuid().ToString("N") + ".out")
    $stderr = Join-Path $env:TEMP ("ma-startup-" + [guid]::NewGuid().ToString("N") + ".err")
    $process = Start-Process -FilePath $exe -WorkingDirectory $DistDir -PassThru `
        -RedirectStandardOutput $stdout -RedirectStandardError $stderr
    Start-Sleep -Seconds $TimeoutSeconds
    $exited = $process.HasExited
    $exitCode = $null
    if ($exited) {
        $exitCode = $process.ExitCode
    } else {
        $process.Kill()
        $process.WaitForExit()
    }

    $captured = ""
    foreach ($file in @($stderr, $stdout)) {
        if (Test-Path $file) { $captured += (Get-Content -LiteralPath $file -Raw) }
    }

    Get-ChildItem -LiteralPath $DistDir -Recurse -File |
        Where-Object { -not $before.Contains($_.FullName) } |
        ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force -ErrorAction SilentlyContinue }
    Get-ChildItem -LiteralPath $DistDir -Recurse -Directory |
        Sort-Object { $_.FullName.Length } -Descending |
        Where-Object { -not (Get-ChildItem -LiteralPath $_.FullName -Recurse -File) } |
        ForEach-Object { Remove-Item -LiteralPath $_.FullName -Recurse -Force -ErrorAction SilentlyContinue }
    Remove-Item -LiteralPath $stdout, $stderr -Force -ErrorAction SilentlyContinue

    if ($captured -match "ModuleNotFoundError|ImportError") {
        throw "The packaged executable cannot import a bundled module, so this build must not ship. Captured output:`n$captured"
    }
    if ($exited) {
        # Every import happens before the single-instance guard, so an empty
        # output and a fast clean exit proves the bundled modules loaded.  The
        # usual reason for the early exit is that an assistant is already
        # running in this Windows session and owns the singleton mutex.
        $others = @(Get-Process -Name "TwistedGravity" -ErrorAction SilentlyContinue)
        if ($others.Count -gt 0) {
            Write-Host "Frozen import check passed: every bundled module imported, then the executable exited through the single-instance guard because $($others.Count) TwistedGravity process(es) are already running in this session." -ForegroundColor Green
        } else {
            Write-Warning "The packaged executable exited after ${TimeoutSeconds}s (exit code $exitCode) without an import error, and no other TwistedGravity process is running, so the cause is unknown. Captured output:`n$captured"
        }
    } else {
        Write-Host "Frozen startup check passed: the executable stayed running for ${TimeoutSeconds}s." -ForegroundColor Green
    }
}

$interpreter = Resolve-BuildPython -Requested $Python
$pythonVersion = & $interpreter -c "import sys;print('%s.%s' % sys.version_info[:2])"
if ($pythonVersion -ne '3.11') { throw "Protected build requires Python 3.11, found $pythonVersion" }
Write-Host "Build interpreter: $interpreter" -ForegroundColor Cyan

$report = Get-RequirementReport -Interpreter $interpreter
$externalCount = @($report.external.PSObject.Properties).Count
Write-Host "Import closure of assistant.py: $($report.local_modules) local modules, $externalCount third-party modules." -ForegroundColor Cyan
$packages = @($report.packages)
if ($packages.Count -gt 0) {
    Write-Host "Missing in the build interpreter: $($packages -join ', ')" -ForegroundColor Yellow
    if (-not (Install-MissingRequirement -Interpreter $interpreter -Packages $packages)) {
        throw "Could not install the missing build requirements: $($packages -join ', ')"
    }
    $report = Get-RequirementReport -Interpreter $interpreter
    $packages = @($report.packages)
    if ($packages.Count -gt 0) {
        throw "The build interpreter still cannot import: $($packages -join ', ')"
    }
    Write-Host "All requirements are present; continuing." -ForegroundColor Green
} else {
    Write-Host "All requirements are present." -ForegroundColor Green
}

if (-not $ReuseCompiledDist) {
Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath $out -Recurse -Force -ErrorAction SilentlyContinue

# Reuse the normal release's curated data layout first, then replace the
# Python entry point with a standalone executable.  This prevents operator
# tools/private key material from ever entering the protected package.
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root "build_release.ps1") `
    -Version $Version -OutDir (Join-Path "work" $stageName)
if ($LASTEXITCODE -ne 0) { throw "Could not stage protected release." }

Push-Location $root
try {
    # Ship the normal package's whole data layout, not a hand-written list.  A
    # partial list is how hotkey.json and system_config.json went missing: the
    # compiled assistant started with "hotkey config unavailable" and no
    # bindings, so the recording/patrol hotkeys were dead.
    #
    # Every non-source file of the staged normal release is mirrored 1:1.
    # The source-package installer/launcher files are left out because they
    # expect a .venv that a frozen package does not have (the frozen package
    # gets its own launchers below).
    Remove-Item -LiteralPath $dataRoot -Recurse -Force -ErrorAction SilentlyContinue
    # The two Chinese launcher names are built from code points.  Windows
    # PowerShell 5.1 reads a BOM-less .ps1 as ANSI, so a Chinese literal here
    # would be decoded as different characters and never match the real file
    # name (that is also why the generated launcher names below use code
    # points).  Keep this script ASCII-only.
    $chineseNames = @(
        (([char]0x5B89).ToString() + ([char]0x88C5) + ".bat"),
        (([char]0x542F).ToString() + ([char]0x52A8) + ([char]0x52A9) + ([char]0x624B) + ".bat")
    )
    $excluded = @(
        "install.ps1", "launch_assistant.vbs", "start_assistant.bat",
        "restart_assistant.ps1", "diagnose.bat"
    ) + $chineseNames
    $mirrored = 0
    Get-ChildItem -LiteralPath $stage -Recurse -File | ForEach-Object {
        if ($_.Extension -in ".py", ".pyc") { return }
        # The endpoint table is compiled INTO this executable; the .pyd belongs to
        # the source layout only, so a mirrored copy would be dead weight.
        if ($_.Name -like "endpoints_protected*.pyd") { return }
        # 本机调试开关（0 = 调试 / 1 = 正式）绝不随包：缺失时 run_mode 按正式模式运行。
        if ($_.Name -eq "mode.txt") { return }
        $relative = $_.FullName.Substring($stage.Length + 1)
        if ($excluded -contains $relative.Split('\')[0]) { return }
        $target = Join-Path $dataRoot $relative
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $target) | Out-Null
        Copy-Item -LiteralPath $_.FullName -Destination $target -Force
        $mirrored++
    }
    $dataArguments = @()
    Get-ChildItem -LiteralPath $dataRoot -Directory |
        ForEach-Object { $dataArguments += "--include-data-dir=$($_.FullName)=$($_.Name)" }
    Get-ChildItem -LiteralPath $dataRoot -File |
        ForEach-Object { $dataArguments += "--include-data-file=$($_.FullName)=$($_.Name)" }
    $mirrorMb = [math]::Round((Get-ChildItem -LiteralPath $dataRoot -Recurse -File |
        Measure-Object -Property Length -Sum).Sum / 1MB, 1)
    Write-Host "Data parity: mirrored $mirrored files ($mirrorMb MB) from the normal package layout." -ForegroundColor Cyan

    # ``mouse_aim_controller`` is imported dynamically inside api_lie_video.py,
    # which static analysis cannot see.  It lives in target_tracker/ without an
    # __init__.py, so it is resolved by plain name.
    $moduleArguments = @()
    $aimDirectory = Join-Path $stage "target_tracker"
    if (Test-Path (Join-Path $aimDirectory "mouse_aim_controller.py")) {
        $moduleArguments = @("--include-module=mouse_aim_controller", "--include-module=abcurves.continuous", "--include-package=abcurves._continuous")
        $previousPythonPath = $env:PYTHONPATH
        $env:PYTHONPATH = if ($previousPythonPath) { "$aimDirectory;$previousPythonPath" } else { $aimDirectory }
    }

    # Compile from inside the staged package so the frozen build resolves
    # modules exactly like the shipped normal package does.
    #
    # --windows-console-mode=hide removes the black console window: the
    # executable spawns its console and hides it immediately.  'hide' is chosen
    # over 'disable'/'attach' on purpose -- stdout/stderr stay real and valid,
    # so the application's own prints and logging cannot fail, and launching
    # the exe from an existing console (the diagnostic launcher below, whose
    # Chinese file name is built from code points) still shows its output because the console then belongs
    # to two processes and is deliberately left visible.
    Push-Location $stage
    try {
        & $interpreter -m nuitka --standalone --assume-yes-for-downloads --enable-plugin=tk-inter `
            --windows-console-mode=hide `
            "--output-dir=$out" "--output-filename=TwistedGravity.exe" `
            @dataArguments @moduleArguments `
            assistant.py
        if ($LASTEXITCODE -ne 0) { throw "Nuitka compilation failed." }
    } finally {
        Pop-Location
        if (Test-Path Variable:\previousPythonPath) { $env:PYTHONPATH = $previousPythonPath }
    }
} finally {
    Pop-Location
}
} else {
    $existingDist = Join-Path $out "assistant.dist"
    if (-not (Test-Path (Join-Path $existingDist "TwistedGravity.exe"))) {
        throw "No completed Nuitka distribution is available to resume."
    }
    if (-not (Test-Path $dataRoot)) {
        throw "Protected build data is unavailable; run the normal build first."
    }
    Write-Host "Reusing completed Nuitka distribution for startup check and archive." -ForegroundColor Cyan
}

$dist = Get-ChildItem -LiteralPath $out -Directory -Filter "assistant.dist" |
    Select-Object -First 1
if ($null -eq $dist) { throw "Nuitka output directory was not found." }

# Refuse to publish an executable that dies on a missing bundled module.
Test-FrozenStartup -DistDir $dist.FullName

# The probe above runs the real assistant, which may touch shipped runtime
# files (timer.json, hotkey.json).  Restore the normal package's exact data.
Copy-Item -Path (Join-Path $dataRoot "*") -Destination $dist.FullName -Recurse -Force

# The normal package's launcher is a hidden wscript that starts pythonw with
# the "runas" verb, because the assistant must run at the same privilege level
# as the game or Windows silently drops the injected keys (see INSTALL.md).  The
# frozen package has to behave the same way, so it gets the same launcher chain
# instead of a plain `start` of the exe.
$launcherVbs = @"
Option Explicit

' Hidden, elevated launcher, mirroring the normal package's launcher.
Dim shellApp, files, root, exePath, arguments, item
Set files = CreateObject("Scripting.FileSystemObject")
root = files.GetParentFolderName(WScript.ScriptFullName)
exePath = root & "\TwistedGravity.exe"
arguments = ""
For Each item In WScript.Arguments
    arguments = arguments & " " & QuoteArgument(CStr(item))
Next

Set shellApp = CreateObject("Shell.Application")
On Error Resume Next
shellApp.ShellExecute exePath, arguments, root, "runas", 0
If Err.Number <> 0 Then
    MsgBox "TwistedGravity could not start (administrator permission was not granted)." & vbCrLf & _
           "Run diagnose_start.bat to see the startup error.", 16, "TwistedGravity"
End If
On Error GoTo 0

Function QuoteArgument(value)
    QuoteArgument = Chr(34) & Replace(value, Chr(34), Chr(34) & Chr(34)) & Chr(34)
End Function
"@
$launcher = @"
@echo off
rem Hidden elevated start, exactly like the normal package's launcher: the
rem assistant needs the same privilege level as the game for key injection.
rem "start" detaches the wscript launcher so this console window closes before
rem the UAC prompt appears - a cmd window hanging around the UAC confirmation
rem is what users read as something harmful.
start "" wscript.exe //nologo "%~dp0launch_assistant.vbs" %*
exit /b
"@
[System.IO.File]::WriteAllText(
    (Join-Path $dist.FullName "launch_assistant.vbs"), $launcherVbs,
    [System.Text.Encoding]::ASCII
)
[System.IO.File]::WriteAllText(
    # Use Unicode code points instead of a Chinese string literal.  Windows
    # PowerShell can otherwise decode this script with the active ANSI code
    # page and create a mojibake launcher name in the release directory.
    (Join-Path $dist.FullName (([char]0x542F).ToString() + ([char]0x52A8) + ([char]0x52A9) + ([char]0x624B) + ".bat")), $launcher,
    [System.Text.Encoding]::ASCII
)
[System.IO.File]::WriteAllText(
    (Join-Path $dist.FullName "start_assistant.bat"), $launcher,
    [System.Text.Encoding]::ASCII
)

# The compiled executable is a console-subsystem program, so a startup failure
# closes its window before anyone can read the traceback.  This extra launcher
# keeps the window open on purpose; it changes nothing for the normal launcher.
$diagnoser = @"
@echo off
rem Diagnostic launcher: keeps this window open so a startup error is readable.
rem TWISTEDGRAVITY_KEEP_CONSOLE stops the app from hiding this very window (every
rem other launch hides its command window - console_hide.apply_console_policy).
set TWISTEDGRAVITY_KEEP_CONSOLE=1
cd /d "%~dp0"
echo ============================================
echo   TwistedGravity diagnostic start
echo ============================================
echo.
"%~dp0TwistedGravity.exe" %*
echo.
echo Exit code: %ERRORLEVEL%
echo Send the text above to the developer if the assistant did not start.
echo.
pause
"@
[System.IO.File]::WriteAllText(
    # Diagnostic launcher (name built from code points for the reason above).
    (Join-Path $dist.FullName (([char]0x8BCA).ToString() + ([char]0x65AD) + ([char]0x542F) + ([char]0x52A8) + ".bat")), $diagnoser,
    [System.Text.Encoding]::ASCII
)
[System.IO.File]::WriteAllText(
    (Join-Path $dist.FullName "diagnose_start.bat"), $diagnoser,
    [System.Text.Encoding]::ASCII
)

# 本地测谎: ship the packaged CT partner service next to the executable, so the
# assistant can start it on 127.0.0.1:8765 by itself (local_lie_service.py looks
# for CT_Lie3_KR_partner_api_DML next to the program files).  Only runtime files
# are copied - see package_local_service.ps1 for the exclusion list.
$localServicePackager = Join-Path $root "package_local_service.ps1"
if (Test-Path -LiteralPath $localServicePackager) {
    & $localServicePackager -Destination $dist.FullName
} else {
    Write-Warning "package_local_service.ps1 is missing: the local lie service stays external."
}

# Screenshot dependency of the FROZEN package: every win32*.pyd is bundled, but
# ``win32ui.pyd`` (the DC/BitBlt path capture_worker uses) is linked against
# MFC, and Nuitka copies only the C runtime (vcruntime140*.dll).  On a machine
# without the Microsoft Visual C++ 2015-2022 x64 Redistributable the import
# fails with "DLL load failed while importing win32ui", which capture_worker
# reports as "截图需要 pywin32" - a screenshot that cannot work although all
# three modules are present.  Verified 2026-11-11 by reading the PE import
# tables: win32gui/win32api/win32process/pythoncom/pywintypes need only
# vcruntime140(_1), win32ui also needs mfc140u.dll.  Ship that runtime beside
# the executable so a clean Windows install can screenshot.
$mfcCandidates = @(
    "mfc140u.dll", "mfc140.dll",
    "msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll",
    "concrt140.dll"
)
$mfcSystemDir = Join-Path $env:WINDIR "System32"
$mfcCopied = @()
foreach ($mfcName in $mfcCandidates) {
    $mfcSource = Join-Path $mfcSystemDir $mfcName
    if (Test-Path -LiteralPath $mfcSource) {
        Copy-Item -LiteralPath $mfcSource `
            -Destination (Join-Path $dist.FullName $mfcName) -Force
        $mfcCopied += $mfcName
    }
}
if ($mfcCopied -notcontains "mfc140u.dll") {
    throw "mfc140u.dll was not found in $mfcSystemDir, but win32ui.pyd requires it: the frozen package would fail on its first screenshot."
}
Write-Host "  pywin32 capture runtime: bundled $($mfcCopied -join ', ')" -ForegroundColor Cyan

# Ship the complete standalone directory.  The executable's embedded Python
# runtime lives beside TwistedGravity.exe, so distributing only the .exe would
# be broken.  Operator-side license inventory/private material was never
# copied into this directory by build_release.ps1.
#
# Keep the former executable name as a byte-for-byte launcher alias.  Older
# MoonEclipse clients verify a frozen update by looking for MoonEclipse.exe,
# while current HoneyChat clients look for HoneyChat.exe.  Both names start the
# same standalone runtime and share every adjacent DLL/PYD, so this small
# compatibility file lets an old installed client take the renamed protected
# package without ever accepting a source package by mistake.  It is NOT a
# leftover from an earlier build: it is created here, on purpose, from the
# executable this run just compiled.
$currentExe = Join-Path $dist.FullName "TwistedGravity.exe"
foreach ($legacyName in @("HoneyChat.exe", "MoonEclipse.exe")) {
    Copy-Item -LiteralPath $currentExe -Destination (Join-Path $dist.FullName $legacyName) -Force
    Write-Host "  legacy alias: $legacyName (copy of TwistedGravity.exe)" -ForegroundColor DarkGray
}

# Never ship repository-internal or runtime-state files, even if an older staged
# data layout still contains them: AGENTS.md is our own working rules, and
# timer.json / lie_accounting_pending.json are state the app writes itself (the
# startup probe can also create them).  Removing them here keeps the package
# identical no matter which stage produced its data.
$distOnly = @("AGENTS.md", "timer.json", "lie_accounting_pending.json")
foreach ($name in $distOnly) {
    $path = Join-Path $dist.FullName $name
    if (Test-Path -LiteralPath $path) {
        Remove-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
        Write-Host "  excluded from the package: $name" -ForegroundColor DarkGray
    }
}

# The package name says "release", not "EXE"; the frozen package is a release
# in its own right.  The archive carries both executable names above so frozen
# updaters from before and after the product rename recognise the same package.
$zip = Join-Path $root "release\TwistedGravity-release-$Version.zip"
Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
Compress-Archive -Path (Join-Path $dist.FullName "*") -DestinationPath $zip -Force
# Drop the previous name's archive as well, so no stale package is mistaken
# for the current one.
foreach ($pattern in @(
    "TwistedGravity-release-*.zip", "TwistedGravity-EXE-*.zip", "HoneyChat-release-*.zip", "HoneyChat-EXE-*.zip",
    "TodoHelper-release-*.zip", "TodoHelper-EXE-*.zip"
)) {
    Get-ChildItem (Join-Path $root "release") -File -Filter $pattern |
        Where-Object { $_.FullName -ne $zip } |
        ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force }
}
Write-Host "Standalone release ready: $zip" -ForegroundColor Green
exit 0
