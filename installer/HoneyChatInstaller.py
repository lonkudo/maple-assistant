"""Standalone TwistedGravity installer and updater.

The release archive is published to a netdisk share; this window downloads that
one archive and unpacks the whole of it into the selected folder, keeping the
user's ``助手配置``.  There is no activation server and no install manifest in the
flow: the share link is the only source, and it carries every file the install
needs.

It is intentionally not imported by the running game helper.  The install root is
remembered in a small LocalAppData pointer, never in the Windows Registry.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import logging
import math
import os
from pathlib import Path, PurePosixPath
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from datetime import datetime, timezone
from typing import Any

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from licensing import (  # noqa: E402
    ACTIVATION_SERVER_ENDPOINT,
    DeviceNotReadyError,
    activation_code,
    device_identity_for_request,
    machine_fingerprint_hash,
    remember_boot_identity,
    verify_document,
    verify_license,
    warm_device_identity,
)
from pinned_tls import PinnedTlsError, PinnedTlsResponseError, post_json  # noqa: E402


HERE = Path(__file__).resolve().parent
SOURCE_ROOT = HERE.parent
if str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))

# The activation-server pin lives beside the source files or the executable.  In
# a standalone installer Nuitka places it beside the executable; nothing is read
# from the Windows Registry.
_exe_root = Path(sys.argv[0]).resolve().parent
PIN_ROOT = next(
    (candidate for candidate in (HERE, _exe_root, SOURCE_ROOT)
     if (candidate / "activation_server_pin.json").is_file()),
    SOURCE_ROOT,
)
# Where an operator can drop installer_mirrors.json: beside the executable
# first, then the source tree.
CONFIG_ROOTS = (_exe_root, HERE)

# Share parsing and the shared update transport.  The download path lives in
# the application's ``update_core`` module so the installer and the desktop's
# update icon cannot drift apart; this file only owns the window and the install.
try:  # noqa: WPS229 - the installer must start even without the helper
    from update_core import (
        ReleaseInfo, ReleaseList, UpdateCoreError, VERSION_LIBRARY_DIRECTORY,
    archive_version, download_package, parse_release_list, verify_archive,
        parse_release,
    )
except Exception:  # pragma: no cover - reported when a download is attempted
    ReleaseInfo = None  # type: ignore[assignment]
    UpdateCoreError = RuntimeError  # type: ignore[assignment,misc]
    archive_version = None  # type: ignore[assignment]
    download_package = None  # type: ignore[assignment]
    parse_release = None  # type: ignore[assignment]


POINTER_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "TwistedGravityInstaller"
POINTER_FILE = POINTER_DIR / "last-install.json"
LEGACY_POINTER_FILE = (
    Path(os.environ.get("LOCALAPPDATA") or Path.home())
    / "HoneyChatInstaller" / "last-install.json"
)
CONFIG_DIRECTORY = "助手配置"
# A protected package carries this executable and its own Python runtime, so it
# needs neither a .venv nor 安装.bat.
PROTECTED_EXECUTABLE = "TwistedGravity.exe"
MAX_DOWNLOAD_WORKERS = 8
# Share links the operator can drop beside the installer, so a manual install
# works even when the activation server cannot be reached:
# {"shares": ["<分享链接>"]}.  There is no built-in link: the newest one is served
# by the activation server (see ``_activate``).
MIRRORS_FILE = "installer_mirrors.json"
# Folder created on the Desktop for a first install.
DEFAULT_FOLDER_NAME = "TwistedGravity"
# The bar is the download and nothing else: it fills from real socket bytes, and
# the phases after it (extraction, verification, the move) report their real
# counts in the status text without moving it.  A bar that slid on during
# verification claimed progress that no byte stream was making.
PROGRESS_UNITS = 1000
PROGRESS_DOWNLOAD_SHARE = 1.0
PROGRESS_LABELS = {"解压": "正在解压安装包", "校验": "正在校验文件", "安装": "正在安装文件"}


def _desktop_candidates() -> list[Path]:
    """Every place the user's Desktop plausibly lives, most authoritative first."""

    home = Path.home()
    found: list[Path] = []

    def add(value: Any) -> None:
        if isinstance(value, str) and value.strip():
            try:
                found.append(Path(os.path.expandvars(value.strip())))
            except (OSError, ValueError):
                pass

    # 1) The value the shell itself uses: %USERPROFILE%\Desktop normally,
    #    %OneDrive%\Desktop when redirected, 桌面 on a localized system.
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
        ) as key:
            add(winreg.QueryValueEx(key, "Desktop")[0])
    except (ImportError, OSError, ValueError):
        pass

    # 2) The known-folder API, for a machine whose registry value is missing.
    try:
        import ctypes
        from ctypes import wintypes

        class _GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        # FOLDERID_Desktop {B4BFCC3A-DB2C-424C-B029-7FE99A87C641}
        folder_id = _GUID(
            0xB4BFCC3A, 0xDB2C, 0x424C,
            (ctypes.c_ubyte * 8)(0xB0, 0x29, 0x7F, 0xE9, 0x9A, 0x87, 0xC6, 0x41),
        )
        buffer = ctypes.c_wchar_p()
        shell32 = ctypes.windll.shell32
        shell32.SHGetKnownFolderPath.argtypes = [
            ctypes.POINTER(_GUID), wintypes.DWORD, wintypes.HANDLE,
            ctypes.POINTER(ctypes.c_wchar_p),
        ]
        shell32.SHGetKnownFolderPath.restype = ctypes.c_long
        if shell32.SHGetKnownFolderPath(
            ctypes.byref(folder_id), 0, None, ctypes.byref(buffer)
        ) == 0:
            resolved = str(buffer.value or "")
            ctypes.windll.ole32.CoTaskMemFree(buffer)
            add(resolved)
    except Exception:  # noqa: BLE001 - a failed lookup just falls through
        pass

    # 3) Conventional names, including the localized folder of a redirected or
    #    renamed Desktop.
    add(str(home / "Desktop"))
    add(str(home / "桌面"))
    try:
        for child in home.iterdir():
            if child.is_dir() and child.name.strip().lower() in {"desktop", "桌面"}:
                add(str(child))
    except OSError:
        pass
    return found


def _desktop_directory() -> Path:
    """Return the user's real Desktop folder.

    ``Path.home() / "Desktop"`` is wrong often enough to matter: OneDrive
    redirects the folder to ``.../OneDrive/Desktop`` and a localized Windows
    names it 桌面.  Returning the profile root when both lookups failed used to
    install the whole app into ``C:\\Users\\<user>\\TwistedGravity``.
    """

    for candidate in _desktop_candidates():
        try:
            if candidate.is_dir():
                return candidate
        except OSError:
            continue
    # Nothing resolved: use the conventional path; the install creates it.
    return Path.home() / "Desktop"


def _configure_logging() -> Path:
    """Log to a file beside the install pointer and keep it small."""

    directory = POINTER_FILE.parent
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError:
        return POINTER_FILE
    target = directory / "installer.log"
    try:
        if target.is_file() and target.stat().st_size > 2 * 1024 * 1024:
            target.replace(directory / "installer.old.log")
    except OSError:
        pass
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.FileHandler(target, encoding="utf-8")],
        force=True,
    )
    logging.info("installer: start, executable %s", sys.argv[0])
    return target


def _pointer_root() -> Path | None:
    # A prior HoneyChat installer saved the same document in its old LocalAppData
    # directory.  Read it once as a fallback, then future installs save the new
    # TwistedGravity pointer without making the user select the folder again.
    for candidate in (POINTER_FILE, LEGACY_POINTER_FILE):
        try:
            payload = json.loads(candidate.read_text(encoding="utf-8"))
            root = Path(str(payload.get("install_root", ""))).resolve()
            if (root / PROTECTED_EXECUTABLE).is_file() or (root / "VERSION").is_file():
                return root
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            continue
    return None


def _save_pointer(root: Path) -> None:
    POINTER_DIR.mkdir(parents=True, exist_ok=True)
    temporary = POINTER_FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps({"install_root": str(root), "updated_at": int(time.time())}, ensure_ascii=False), encoding="utf-8")
    temporary.replace(POINTER_FILE)


def _safe_path(value: Any) -> Path:
    relative = PurePosixPath(str(value or "").replace("\\", "/"))
    if not relative.parts or relative.is_absolute() or ".." in relative.parts:
        raise ValueError("unsafe manifest path")
    return Path(*relative.parts)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(512 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _share_sources(manifest: dict[str, Any], release: Any = None) -> list[str]:
    """Share links the installer may fetch the whole package from.

    The newest 更新链接 record comes from the activation server, so a release no
    longer needs a new installer build.  Honoured, most authoritative first:

    1. the served ``release`` record (``link``, then ``extra_links``);
    2. ``manifest["mirrors"]`` / ``manifest["bundle"]["mirrors"]`` - a legacy
       server-side publish, still accepted when the operator uses one;
    3. ``installer_mirrors.json`` - ``{"shares": [...]}`` dropped next to the
       installer (or the app root), a manual escape hatch when the server is
       unreachable.

    There is deliberately no built-in link: a hardcoded address is one release
    stale the moment it ships.  Only ``http(s)`` URLs are accepted.
    """

    found: list[str] = []

    def add(values: Any) -> None:
        if isinstance(values, str):
            values = [values]
        if not isinstance(values, (list, tuple)):
            return
        for value in values:
            if isinstance(value, str):
                text = value.strip()
                if text.startswith("http://") or text.startswith("https://"):
                    if text not in found:
                        found.append(text)

    released = getattr(release, "links", None)
    if callable(released):
        add(list(released()))
    else:
        add(release)
    add(manifest.get("mirrors"))
    bundle = manifest.get("bundle")
    if isinstance(bundle, dict):
        add(bundle.get("mirrors"))
    for folder in CONFIG_ROOTS:
        candidate = folder / MIRRORS_FILE
        try:
            if not candidate.is_file():
                continue
            data = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            add(data.get("shares"))
    if found:
        # Host names only: a share URL is a capability, not a log line.
        logging.info(
            "installer: %d share source(s) available: %s",
            len(found), ", ".join(_link_host(item) for item in found),
        )
    return found


def _link_host(link: str) -> str:
    try:
        from urllib.parse import urlsplit

        return urlsplit(str(link)).hostname or ""
    except ValueError:
        return ""


def _archive_version(archive: Path) -> str:
    """The ``VERSION`` member of a release archive, or "" when absent."""

    return archive_version(archive)


def _profile_search_dirs(root: Path) -> list[Path]:
    """Every folder a licensed profile may live in, the correct one first.

    The CORRECT place is the selected root's ``助手配置``: the launcher sets
    ``HONEYCHAT_CONFIG_DIR=<selected>\\助手配置`` and the app reads its
    entitlement from there.  Older installations are searched too, because the
    operator's activated copies were created by both of them:

    * ``<selected>\\app\\助手配置`` - packages up to v1.2.284 kept everything in
      ``app\\``;
    * ``<parent of selected>\\助手配置`` - a ZIP-extracted package (e.g.
      ``Desktop\\HoneyChat-release-1.2.274(2)``) has no ``助手配置`` of its own,
      so the app's ``package_root.parent / 助手配置`` fallback made it read and
      activate into ``Desktop\\助手配置``.

    A profile found in either legacy place is copied into the selected root so
    the installed app - and the installer's own window - see one location.
    """

    dirs: list[Path] = [root / "助手配置"]
    candidates = [root / "app" / "助手配置", root.parent / "助手配置"]
    for directory in candidates:
        if directory in dirs:
            continue
        if directory.is_dir():
            dirs.append(directory)
    return dirs


def _profile_target(root: Path) -> Path:
    """Where the app expects its licensed profile document: the selected root."""

    return _profile_search_dirs(root)[0] / "auth.json"


def _relocate_profile_document(source: Path, root: Path) -> None:
    """Copy a profile document into the selected root's ``助手配置``.

    The profile keeps working whichever legacy folder it was found in, but the
    installed app must find it in the selected root.  An existing target
    document is never overwritten.

    The old copy is removed only when it sits inside the selected folder's own
    ``app\\`` tree (that tree is deleted by the install anyway).  A copy found
    one level up (``<parent>\\助手配置``) is shared with the operator's other
    installations on the Desktop and is therefore left alone.
    """

    target = _profile_target(root)
    try:
        if target.resolve() == source.resolve():
            return
    except OSError:
        return
    if target.exists():
        return
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    except OSError:
        logging.warning(
            "installer: could not copy %s to %s", source, target, exc_info=True
        )
        return
    if not target.is_file():
        logging.warning(
            "installer: the copied profile is missing at %s; keeping %s",
            target, source,
        )
        return
    try:
        inside_legacy_tree = (root / "app") in source.resolve().parents
    except OSError:
        inside_legacy_tree = False
    if inside_legacy_tree:
        source.unlink(missing_ok=True)
    logging.info(
        "installer: copied the activation profile %s -> %s", source, target
    )


def _legacy_app_dir(root: Path) -> Path | None:
    """The older layout's app folder (``<selected>\\app``) when it holds an install.

    Packages up to v1.2.284 kept every file under ``<selected>\\app``.  Selecting
    such a folder must be recognised as an EXISTING installation, not a new
    location.
    """

    app_dir = root / "app"
    if not app_dir.is_dir():
        return None
    if (
        (app_dir / CONFIG_DIRECTORY).is_dir()
        or (app_dir / PROTECTED_EXECUTABLE).is_file()
        or (app_dir / "VERSION").is_file()
    ):
        return app_dir
    return None


def _migrate_legacy_install(root: Path) -> None:
    """Adopt an old installation's profile into the selected root.

    The selected root is the folder the operator picks now, and the app reads its
    configuration and entitlement from ``<selected>\\助手配置``
    (``HONEYCHAT_CONFIG_DIR``).  Older installations kept it elsewhere, so
    every file of a legacy ``助手配置`` (``auth.json``, ``user_config.json``,
    saved maps) is copied into the root's ``助手配置``; an existing file is never
    overwritten.  The legacy folder may be ``<selected>\\app\\助手配置`` or, for
    a ZIP-extracted package like ``Desktop\\HoneyChat-release-1.2.274(2)``, the
    shared ``<parent>\\助手配置`` the old app fell back to.

    Nothing is shared away: a copy found one level up is never deleted (the
    operator's other installations use it), only an in-folder ``app\\`` copy is
    left for the install step's cleanup.
    """

    root.mkdir(parents=True, exist_ok=True)
    target = root / CONFIG_DIRECTORY
    for source in [root / "app" / CONFIG_DIRECTORY, root.parent / CONFIG_DIRECTORY]:
        if not source.is_dir():
            continue
        if source.resolve() == target.resolve():
            continue
        copied = 0
        for item in source.rglob("*"):
            if not item.is_file():
                continue
            destination = target / item.relative_to(source)
            if destination.exists():
                continue
            try:
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, destination)
                copied += 1
            except OSError:
                logging.warning(
                    "installer: could not migrate %s to %s", item, destination,
                    exc_info=True,
                )
        if copied:
            logging.info(
                "installer: migrated %d configuration file(s) %s -> %s",
                copied, source, target,
            )
    # The activation is NOT in 助手配置: a pre-1.2.285 layout keeps auth.json,
    # cim_identity.dat and license_settings.json at the app root, and this
    # installer deletes that app\ tree below.  Adopt them first, or an update
    # silently ends in "未授权" and the client has to activate again.
    _adopt_legacy_root_authorization(root)


# Authorization documents a pre-root-layout install keeps at the app root.
LEGACY_ROOT_AUTHORIZATION = (
    "auth.json", "cim_identity.dat", "license_settings.json", "license.json",
)


def _adopt_legacy_root_authorization(root: Path) -> list[str]:
    """Copy authorization documents out of a legacy ``app\\`` root.

    Returns the names that are now present at ``root`` (adopted or already there)
    so the cleanup can prove it is not about to destroy the activation.  An
    existing root document always wins: only a missing one is taken over.
    """

    legacy = root / "app"
    if not legacy.is_dir():
        return []
    adopted: list[str] = []
    for name in LEGACY_ROOT_AUTHORIZATION:
        source = legacy / name
        target = root / name
        if not source.is_file():
            continue
        if target.exists():
            adopted.append(name)
            continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            adopted.append(name)
            logging.info(
                "installer: adopted %s from the legacy app folder before cleanup", name
            )
        except OSError:
            logging.warning(
                "installer: could not adopt %s from %s", name, legacy, exc_info=True
            )
    return adopted


def _legacy_config_missing(root: Path) -> list[str]:
    """Legacy user data that is still absent from the selected root.

    Covers the legacy ``助手配置`` documents AND the authorization files a
    pre-1.2.285 layout keeps at the ``app\\`` root: the caller deletes that tree, and
    destroying an un-adopted ``auth.json`` means the client has to activate again.
    """

    app_dir = _legacy_app_dir(root)
    if app_dir is None:
        return []
    missing: list[str] = []
    source = app_dir / CONFIG_DIRECTORY
    if source.is_dir():
        target = root / CONFIG_DIRECTORY
        missing.extend(
            str(item.relative_to(source))
            for item in source.rglob("*")
            if item.is_file() and not (target / item.relative_to(source)).exists()
        )
    for name in LEGACY_ROOT_AUTHORIZATION:
        legacy_file = app_dir / name
        if legacy_file.is_file() and not (root / name).exists():
            missing.append(name)
    return missing


def _previous_install_profile_code(root: Path) -> str:
    """Activation code already stored in this installation's local profile.

    An existing installation keeps its licensed ``auth.json`` (the signed
    entitlement document) in the selected root's ``助手配置``, so the installer
    can reproduce the activation code from it and update the folder without
    asking the operator again.  Only a NEW folder, which has no profile, needs
    the code typed in.

    Two folders are searched (``_profile_search_dirs``): the CORRECT
    ``<selected>\\助手配置`` and the older build's ``<selected>\\app\\助手配置``.

    The code itself comes from, in order:

    1. ``license_settings.json``'s ``activation_code`` - exactly what was typed;
    2. the stored document's ``_local.activation_code`` - the code the app kept
       from the successful activation (a ``MAL-…`` server code);
    3. only as a last resort a token derived from the signed document.

    Deriving it was the original idea and it is WRONG: the stored code is a
    ``MAL-…`` server code while ``licensing.activation_code`` builds an
    ``MA1-…`` token from the whole document, and the server answered
    "设备未授权" for that ("authed but get 设备未授权", 0:24 field report).  The
    document is still moved to the selected root so the installed app keeps its
    activation.
    """

    dirs = _profile_search_dirs(root)
    for directory in dirs:
        settings = directory / "license_settings.json"
        try:
            data = json.loads(settings.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError, UnicodeDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        stored = "".join(str(data.get("activation_code") or "").split())
        if stored:
            logging.info(
                "installer: using the stored activation code from %s", settings
            )
            return stored

    target = _profile_target(root)
    # The correct location first, then the old build's folder, then the bare
    # names some older runs wrote beside the executable.
    candidates: list[Path] = [target]
    for directory in dirs:
        for name in ("auth.json", "license.json"):
            candidates.append(directory / name)
    for base in (root, root / "app"):
        for name in ("auth.json", "license.json"):
            candidates.append(base / name)
    seen: set[Path] = set()
    for candidate in candidates:
        try:
            key = candidate.resolve()
        except OSError:
            key = candidate
        if key in seen:
            continue
        seen.add(key)
        try:
            document = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError, UnicodeDecodeError):
            continue
        if not isinstance(document, dict) or "payload" not in document:
            continue
        _relocate_profile_document(candidate, root)
        local = document.get("_local")
        if isinstance(local, dict):
            stored = "".join(str(local.get("activation_code") or "").split())
            if stored:
                logging.info(
                    "installer: using the activation code the app stored in %s",
                    candidate,
                )
                return stored
        derived = activation_code(document)
        if derived:
            logging.warning(
                "installer: %s holds no activation code; falling back to a "
                "derived token the server may refuse", candidate,
            )
            return derived
    return ""


def _looks_like_install(folder: Path) -> bool:
    """A folder carrying an installation, judged only by what it contains."""

    try:
        if not folder.is_dir():
            return False
        has_version = (folder / "VERSION").is_file()
        has_entry = any(
            (folder / name).is_file()
            for name in (PROTECTED_EXECUTABLE, "HoneyChat.exe", "TodoHelper.exe",
                         "MoonEclipse.exe", "assistant.py")
        )
        return has_version and has_entry
    except OSError:
        return False


def _other_installs_on_this_machine(exclude_root: Path | None = None) -> list[tuple[Path, str]]:
    """Installations already present on this PC (path, version).

    Two passes, both bounded:

    * the installer's OWN folder chain (the exe directory, its parent, the current
      directory and their parents) - the installer is very often run from inside
      an activated copy, e.g. ``<install>\\release\\HoneyChatInstaller.exe``, and
      missing that made it ask for a code that then failed as expired;
    * the user's usual folders plus the immediate children of every drive, two
      levels deep, where a customer's second copy normally lands.
    """

    found: list[tuple[Path, str]] = []
    seen: set[str] = set()
    excluded = ""
    try:
        if exclude_root is not None:
            excluded = os.path.normcase(str(Path(exclude_root).resolve()))
    except OSError:
        excluded = ""

    def _key(path: Path) -> str:
        try:
            return os.path.normcase(str(path.resolve()))
        except OSError:
            return os.path.normcase(str(path))

    def _consider(path: Path) -> None:
        key = _key(path)
        if key in seen or key == excluded:
            return
        seen.add(key)
        if not _looks_like_install(path):
            return
        version = ""
        try:
            version = (path / "VERSION").read_text(
                encoding="utf-8-sig", errors="replace",
            ).strip().splitlines()[0].lstrip("\ufeff").strip()
        except Exception:  # noqa: BLE001 - an unreadable version is just ""
            version = ""
        found.append((path, version))

    # 1) the installer's own chain
    chain: list[Path] = []
    try:
        chain.append(Path.cwd())
        chain.append(Path(sys.executable).parent)
    except Exception:  # noqa: BLE001 - no cwd/exe means nothing to add
        pass
    try:
        chain.append(Path(sys.argv[0]).resolve().parent)
    except Exception:  # noqa: BLE001
        pass
    for base in list(chain):
        for candidate in (base, base.parent, base.parent.parent):
            try:
                _consider(candidate)
            except Exception:  # noqa: BLE001
                continue

    # 2) the user's folders and the drives, two levels deep
    bases: list[Path] = []
    try:
        home = Path.home()
        for name in ("Desktop", "Documents", "Downloads"):
            bases.append(home / name)
    except Exception:  # noqa: BLE001 - no home means nothing to scan
        pass
    for letter in "CDEFGH":
        drive = Path(f"{letter}:\\")
        try:
            if drive.is_dir():
                bases.append(drive)
        except OSError:
            continue
    for base in bases:
        try:
            entries = list(base.iterdir())
        except OSError:
            continue
        for entry in entries:
            try:
                if not entry.is_dir() or entry.name.startswith("."):
                    continue
            except OSError:
                continue
            _consider(entry)
            try:
                for nested in entry.iterdir():
                    if nested.is_dir() and not nested.name.startswith("."):
                        _consider(nested)
            except OSError:
                continue
    return found


def _code_from_other_installs(exclude_root: Path) -> tuple[str, str]:
    """The activation code another installation of this PC uses, if any.

    ``(code, source)``.  A new folder on an already-installed machine should not
    need the operator to type the code at all: the sibling installation holds the
    very code that works, and typing a stale one by hand is exactly how "授权已过期"
    appears out of nowhere (a missing licence file is ``missing``/"未授权：请激活授权码",
    never "expired").
    """

    try:
        candidates = _other_installs_on_this_machine(exclude_root)
    except Exception:  # noqa: BLE001 - the scan is best effort
        return "", ""
    for folder, _version in candidates:
        for base in (folder, folder / "助手配置", folder / "app", folder / "app" / "助手配置"):
            for name in ("auth.json", "license.json"):
                path = base / name
                try:
                    if not path.is_file():
                        continue
                    # utf-8-sig: a document written by an editor or by PowerShell
                    # carries a BOM, and a BOM must not make the code invisible.
                    document = json.loads(
                        path.read_text(encoding="utf-8-sig", errors="replace")
                    )
                except (OSError, ValueError):
                    continue
                local = document.get("_local") if isinstance(document, dict) else None
                code = ""
                if isinstance(local, dict):
                    code = "".join(str(local.get("activation_code") or "").split())
                if code:
                    logging.info(
                        "installer: reusing the activation code found in %s", path,
                    )
                    return code, str(folder)
    return "", ""


def _local_licence_state(root: Path) -> tuple[str, str]:
    """``(code, message)`` for the entitlement this folder actually holds.

    The operator's rule (2026-11-19): only a LICENSE FILE THAT EXISTS AND VERIFIES
    AS EXPIRED may be called 过期.  A folder without one is a NEW LOCATION and must
    be treated as such - never reported as expired, whatever the server says about
    a code somebody typed.
    """

    try:
        status = verify_license(root)
        return str(status.code or "?"), str(status.message or "")
    except Exception as exc:  # noqa: BLE001 - an unreadable profile is "missing"
        logging.exception("installer: local licence state could not be read")
        return "unreadable", str(exc)


def _is_previous_install(root: Path) -> bool:
    """Whether ``root`` already holds an installation.

    There is no install marker file to look for: every update ships the complete
    package from the netdisk, so a folder is judged only by what it contains.  An
    installation created by unzipping a release ZIP - a folder like
    ``Desktop\\HoneyChat-release-1.2.274(2)`` - is a perfectly normal activated
    installation.  Recognition therefore uses what an installation actually has:

    * the app executable or a ``VERSION`` file at the selected root;
    * the older layout under ``<selected>\\app`` (exe / config);
    * a real profile - ``auth.json`` or ``user_config.json`` - in any searched
      ``助手配置`` (selected root, ``app\\``, or the parent folder the old
      ZIP-extracted app fell back to).
    """

    if (root / PROTECTED_EXECUTABLE).is_file() or (root / "VERSION").is_file():
        return True
    if _legacy_app_dir(root) is not None:
        return True
    for directory in _profile_search_dirs(root):
        for name in ("auth.json", "license.json", "user_config.json"):
            if (directory / name).is_file():
                return True
    return False


def _activate(code: str) -> tuple[str, Any, Any]:
    """Validate this copy against the activation server.

    Returns ``(session_token, release, versions)``.  ``versions`` is the
    offered-version list (``update_core.ReleaseList``) the session reply now
    carries - the operator offers several versions at once, so the installer
    asks which one instead of always taking the newest.  It is ``None`` on an
    older server, and the caller then falls back to ``release``.

    Returns ``(session_token, release)``.  The token is only meaningful when the
    operator still publishes a server-side manifest, so it may be empty: the
    payload is fetched from the 更新链接 record's netdisk share, which is what the
    reply now carries.  ``release`` is a ``ReleaseInfo`` (or ``None`` when the
    server has published nothing).
    """

    # Send the composite AND the per-signal digests behind it: a PC that was
    # restored to an earlier disk state (rolled-back MachineGuid) or is still
    # bringing WMI online reports a different composite for the SAME hardware,
    # and the install must not be refused as "另一台设备" before the app that
    # would re-anchor it is even installed.
    fingerprint, components = device_identity_for_request()
    payload = {
        "activation_code": "".join(code.upper().split()),
        "fingerprint": fingerprint,
        "components": components,
    }
    try:
        answer = post_json(
            ACTIVATION_SERVER_ENDPOINT, "/api/v1/installer/session",
            payload, PIN_ROOT / "activation_server_pin.json",
        )
    except PinnedTlsResponseError as exc:
        server_code = str(getattr(exc, "code", ""))
        server_message = getattr(exc, "message", "") or str(exc)
        # The server's own code decides what the operator may do next, and the
        # message alone is ambiguous ("授权已过期" and "已绑定到另一台设备" both end
        # the install).  Record it, so a later report never has to guess which
        # branch fired.
        logging.warning(
            "installer: activation refused by the server code=%s message=%s",
            server_code or "?", server_message,
        )
        if server_code in ("BOUND_CODE", "DEVICE_MISMATCH"):
            # Not a dead end: the desktop answers the same refusal with the
            # transfer the operator confirms, and this installer offers it too.
            # DEVICE_MISMATCH is the same situation under the code the desktop
            # endpoint uses, and it used to fall through to a dead-end error.
            raise ActivationBoundElsewhereError(
                server_message or "该授权码已绑定到另一台设备。"
            ) from exc
        if server_code == "LICENSE_EXPIRED":
            raise ActivationExpiredError(server_message or "授权已过期。") from exc
        raise RuntimeError(f"授权失败：{server_message}") from exc
    except PinnedTlsError as exc:
        raise RuntimeError(f"授权失败：无法连接到授权服务器（{exc}）") from exc
    token = str((answer or {}).get("session_token") or "")
    release = parse_release((answer or {}).get("release")) if parse_release else None
    if release is None:
        manifest = (answer or {}).get("manifest")
        if isinstance(manifest, dict) and manifest.get("version"):
            # A legacy publish still names the version; the link then comes from
            # the manifest's mirrors through ``_share_sources``.
            release = ReleaseInfo(version=str(manifest["version"]))
    versions = parse_release_list(answer or {}) if parse_release_list else None
    if versions is not None and not versions.entries and release is not None:
        # An older server sends one record and no list: offer exactly that, so
        # the window always has something to show.
        versions = ReleaseList(entries=(release,), latest=release.version)
    if token or release is not None:
        logging.info(
            "installer: activation ok, session=%s release=%s offered=%s",
            "yes" if token else "no",
            getattr(release, "version", "") or "none",
            len(getattr(versions, "entries", ()) or ()),
        )
        return token, release, versions
    raise RuntimeError("授权失败：服务器未返回下载信息。")


def _activate_with_device_retry(code: str) -> tuple[str, Any, Any]:
    """``_activate`` with one extra chance when the DEVICE is the problem.

    A not-ready device is the one activation failure that heals by itself: WMI is
    still starting, or Defender is finishing the scan of the freshly extracted
    onefile.  The readiness wait in ``_prepare_worker`` covers the first 20 s; this
    second attempt covers the machine that needs a few more, instead of telling a
    customer whose code is perfectly valid to "retry later".  Every other failure
    propagates unchanged, so a refused code or an unreachable server is still
    reported immediately.
    """

    try:
        return _activate(code)
    except DeviceNotReadyError:
        logging.warning(
            "installer: device still not ready after the readiness wait; "
            "retrying activation once in %.0fs", DEVICE_RETRY_SLEEP_SECONDS,
        )
        time.sleep(max(0.0, DEVICE_RETRY_SLEEP_SECONDS))
        return _activate(code)


# The signed entitlement the desktop verifies, and the desktop's own record of
# the code it was activated with (both are the client's own file names).
ENTITLEMENT_FILE = "auth.json"
ENTITLEMENT_LOCAL_KEY = "_local"
LICENSE_SETTINGS_NAME = "license_settings.json"


def _acquire_entitlement(
    code: str,
) -> tuple[dict[str, Any], dict[str, Any], str]:
    """Bind this PC to the code and return its signed entitlement document.

    ``/api/v1/installer/session`` only proves the code so the download may start;
    it binds nothing and hands out no entitlement, which is why a freshly
    installed copy used to open unlicensed and ask for the same code again.  This
    second, mutating call performs the activation itself - the installer is the
    customer's first contact with the product, so it is also the right place to
    bind.

    Returns ``(document, reply, fingerprint)``.  The reply carries the equipment
    id for the window; the fingerprint is the composite this request proved, and
    the caller seals it as the desktop's boot identity exactly as the desktop
    would.  Raises ``DeviceNotReadyError`` when CIM/WMI is still starting, which
    the window reports as ``DEVICE_NOT_READY_HINT`` instead of retrying.
    """

    fingerprint, components = device_identity_for_request()
    payload = {
        "activation_code": "".join(code.upper().split()),
        "fingerprint": fingerprint,
        "components": components,
    }
    try:
        answer = post_json(
            ACTIVATION_SERVER_ENDPOINT, "/api/v1/activate",
            payload, PIN_ROOT / "activation_server_pin.json",
        )
    except PinnedTlsResponseError as exc:
        raise RuntimeError(getattr(exc, "message", str(exc))) from exc
    except PinnedTlsError as exc:
        raise RuntimeError(f"无法连接到授权服务器（{exc}）") from exc
    document = (answer or {}).get("license")
    if not isinstance(document, dict) or "payload" not in document:
        raise RuntimeError("授权服务器未返回授权文件。")
    return document, dict(answer or {}), fingerprint


def _local_state_seed(code: str, equipment_id: str = "") -> dict[str, Any]:
    """The ``_local`` block the desktop writes after its own activation.

    ``auth.json`` carries two different things: the signed entitlement the
    verifier checks, and an unsigned ``_local`` block that only feeds the
    window's 授权码 / 设备 / 备注 labels (see ``ui_worker._save_license_attempt``
    and ``config_store.DEFAULT_AUTH_CONFIG``).  The installer used to write the
    submitted code only into ``助手配置\\license_settings.json`` - a file no
    current build reads for that label - so a freshly installed client opened
    already licensed but displayed 授权码：未设置.
    """

    seed: dict[str, Any] = {}
    stored = "".join(str(code or "").upper().split())
    if stored:
        seed["activation_code"] = stored
        seed["last_validation_valid"] = True
        seed["last_validation_code"] = "ACTIVATED"
        seed["last_validation_message"] = "安装程序已自动授权。"
        seed["last_validation_at"] = datetime.now(timezone.utc).isoformat()
    equipment_id = str(equipment_id or "").strip()
    if len(equipment_id) == 8:
        seed["equipment_id"] = equipment_id
    return seed


def _write_entitlement(
    root: Path, document: dict[str, Any],
    code: str = "", equipment_id: str = "",
) -> Path:
    """Write the signed entitlement where the installed app reads it.

    Mirrors ``licensing._persist_document``: ``<root>/auth.json`` plus an atomic
    replace so a half-written document is never readable.  ``_local`` is the
    exception: the desktop's own state wins, and the installer's seed (the code
    the customer just typed, the server-issued device code) fills only the keys
    the existing document does not already carry - otherwise a fresh install
    opens with an empty 授权码 in the window.
    """

    target = Path(root) / ENTITLEMENT_FILE
    output = dict(document)
    local: dict[str, Any] = {}
    try:
        existing = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        existing = None
    if isinstance(existing, dict):
        candidate = existing.get(ENTITLEMENT_LOCAL_KEY, {})
        if isinstance(candidate, dict) and candidate:
            local = candidate
        elif "payload" not in existing:
            # Short-lived flat layout: keep the display fields as ``_local``.
            local = {
                key: value for key, value in existing.items()
                if key not in {"payload", "signature", ENTITLEMENT_LOCAL_KEY}
            }
    # The installer's seed must never overwrite what the desktop already keeps
    # (a memo, a newer validation record, an equipment id from a heartbeat).
    merged = _local_state_seed(code, equipment_id)
    merged.update(local)
    if merged:
        output[ENTITLEMENT_LOCAL_KEY] = merged
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=target.parent, delete=False,
    ) as handle:
        json.dump(output, handle, ensure_ascii=True, sort_keys=True, indent=2)
        handle.write("\n")
        temporary = Path(handle.name)
    os.replace(temporary, target)
    return target


def _write_license_settings(
    root: Path, code: str, reply: dict[str, Any], activated: bool = True,
) -> Path | None:
    """Record the submitted code the way the desktop does.

    A later run of this installer updates an existing folder without asking for
    the code again (``_previous_install_profile_code`` reads exactly this file),
    which only works while the code is stored beside the config.  The desktop
    also falls back to it for the 授权码 label (``ConfigStore.read_section``), so
    it is written even when automatic authorization failed: the customer should
    not have to type the same code twice.
    """

    target = _profile_search_dirs(root)[0] / LICENSE_SETTINGS_NAME
    data: dict[str, Any] = {}
    try:
        loaded = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            data = loaded
    except (OSError, ValueError):
        data = {}
    data["activation_code"] = "".join(str(code).upper().split())
    data["last_validation_valid"] = bool(activated)
    data["last_validation_code"] = "ACTIVATED" if activated else "PENDING"
    data["last_validation_message"] = (
        "安装程序已自动授权。" if activated
        else "安装程序已记录授权码，自动授权未完成。"
    )
    data["last_validation_at"] = datetime.now(timezone.utc).isoformat()
    equipment_id = str(reply.get("device", {}).get("equipment_id", "") if isinstance(
        reply.get("device"), dict) else "").strip()
    if len(equipment_id) == 8:
        data["equipment_id"] = equipment_id
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=target.parent, delete=False,
        ) as handle:
            json.dump(data, handle, ensure_ascii=True, sort_keys=True, indent=2)
            handle.write("\n")
            temporary = Path(handle.name)
        os.replace(temporary, target)
    except OSError:
        logging.warning("installer: could not store %s", target, exc_info=True)
        return None
    return target


# Windows can still be bringing CIM/WMI up when a brand-new PC runs this
# installer, and ``device_identity_for_request`` then refuses to report a partial
# device.  The operator's rule is explicit: say so and stop - do not sit in a
# retry loop before the customer has even seen the window work.  He runs it again.
#
# A short READINESS wait comes first (`warm_device_identity`): on a fresh PC the
# two CIM reads are PowerShell calls with a 4 s budget and the providers are still
# starting, so the single read reported 设备未就绪 and the install stopped on its
# very first step, every time.  Waiting a few seconds for the signals is not a
# retry of the activation - nothing is sent to the server - and it is what lets a
# new machine install on the first try.
DEVICE_NOT_READY_HINT = "设备未就绪，稍后重试"
# The wait covers SEVERAL reads of the hardware signals.  Each read is one
# bounded PowerShell call per signal, and on a cold start (right after UAC, with
# Defender scanning the freshly extracted onefile) the first call can hit its 4 s
# budget - so an 8 s wait was in practice a single attempt, and the installer
# stopped with "设备未就绪" while the same PC authenticates fine a minute later.
DEVICE_READY_WAIT_SECONDS = 20.0
# One more activation attempt after this pause when the first one still reports a
# not-ready device: the readiness wait above is the primary repair, this is the
# second chance a customer needs if WMI came up late.
DEVICE_RETRY_SLEEP_SECONDS = 5.0


class ActivationBoundElsewhereError(RuntimeError):
    """The submitted code is bound to another device.

    The desktop answers this with the two-phase transfer the operator confirms:
    ``/api/v1/activation-transfer/preview`` reports which device holds the code
    and issues a one-use token, and ``/api/v1/activation-transfer/confirm`` moves
    the binding.  The installer carries that refusal as its own type so
    ``_install_worker`` can ask the same question in the same order instead of
    printing 该授权码已绑定到另一台设备 at the end.
    """


class ActivationExpiredError(RuntimeError):
    """The server accepted this device but the code itself has expired.

    Deliberately separate from ``ActivationBoundElsewhereError``: an expired code
    cannot be moved by unbinding it, and telling the operator to "transfer" would
    send them in circles.  The message names the expiry and, when this PC already
    runs an installation, points at that one - the usual reason a second folder is
    being installed is that the operator forgot the first.
    """


# The activation server keeps a confirmation token valid for 90 seconds; starting
# the installer again re-runs the preview and issues a fresh one.
TRANSFER_CONFIRMATION_SECONDS = 90
# How many times the two binding steps may hand a fresh code to the server before
# the installer stops.  A refusal (expired, bound elsewhere, invalid) always leads
# back to those steps - it is never a dead-end message.
MAX_CODE_ATTEMPTS = 4
# How long a worker waits for the Tk thread to answer the two binding steps.
CODE_REQUEST_TIMEOUT_SECONDS = 600.0
# Nothing about a missing authorisation aborts an install: the worker waits for
# the authorisation to complete and then installs normally.  This is the pause
# between two rounds of asking while the window stays open.
AUTHORIZATION_WAIT_RETRY_SECONDS = 15.0


def _transfer_preview(code: str) -> dict[str, Any]:
    """Read-only: which device holds this code, and a one-use transfer token.

    Mirrors ``licensing.preview_activation_transfer_via_server``.  Nothing is
    moved here; only the confirmed second phase changes a binding.
    """

    fingerprint, components = device_identity_for_request()
    answer = post_json(
        ACTIVATION_SERVER_ENDPOINT, "/api/v1/activation-transfer/preview",
        {
            "activation_code": "".join(str(code).upper().split()),
            "fingerprint": fingerprint,
            "components": components,
        },
        PIN_ROOT / "activation_server_pin.json",
    )
    return dict(answer or {})


def _transfer_confirm(token: str) -> dict[str, Any]:
    """Consume a preview token and move the binding to this device."""

    fingerprint, components = device_identity_for_request()
    answer = post_json(
        ACTIVATION_SERVER_ENDPOINT, "/api/v1/activation-transfer/confirm",
        {
            "transfer_token": str(token),
            "fingerprint": fingerprint,
            "components": components,
        },
        PIN_ROOT / "activation_server_pin.json",
    )
    return dict(answer or {})


def authorize_installation(root: Path, code: str) -> str:
    """Make a finished installation licensed; return the note for the window.

    Never raises: the customer already has a complete install at this point, and
    a hiccup here must not turn it into a failed installation.  The returned text
    says either "ready" or exactly what to do next.  Everything the desktop's own
    first activation leaves behind is written here as well - the signed
    entitlement, the ``_local`` display state, and the sealed boot identity - so
    a fresh install opens licensed and with its 授权码 visible.
    """

    try:
        # The download can take minutes; re-read the signals first so a device that
        # cooled down mid-install (a laptop resume, a provider restart) is warmed
        # again before the entitlement is requested.
        try:
            warm_device_identity(DEVICE_READY_WAIT_SECONDS)
        except Exception:  # noqa: BLE001 - the request below reports the truth
            logging.debug("installer: readiness re-warm failed", exc_info=True)
        document, reply, fingerprint = _acquire_entitlement(code)
    except DeviceNotReadyError:
        logging.warning("installer: device fingerprint not ready at authorization")
        _write_license_settings(root, code, {}, activated=False)
        return DEVICE_NOT_READY_HINT
    except Exception as exc:  # noqa: BLE001 - reported to the window as a note
        logging.exception("installer: automatic authorization failed")
        # Remember the code anyway: the window's 授权码 label reads it, and the
        # next installer run then updates this folder without asking again.
        _write_license_settings(root, code, {}, activated=False)
        return f"自动授权未完成（{exc}）。请在助手窗口点「激活授权」输入同一授权码。"
    # The desktop never persists a document it has not verified itself; the
    # installer writes the very same file, so it runs the very same check.
    #
    # ONE exception, and it is the customer's first minute on a new PC: the check
    # needs the machine's own hardware signals, and ``device_not_ready`` means the
    # LOCAL read failed (CIM/WMI still warming up, Defender scanning the freshly
    # copied 339 MB vendor folder) - not that the document is wrong.  Refusing to
    # write in that window broke every fresh install with
    # "授权文件未通过本机校验（设备未就绪，稍后重试）", and because nothing is
    # written, every retry repeated it.  The server signed this document for the
    # very composite this process proved moments ago, so the entitlement is
    # written and the desktop re-verifies it on its first start (its own readiness
    # retry schedule covers the same window).
    status = verify_document(document, root)
    device_check_postponed = (not status.valid) and status.code == "device_not_ready"
    if device_check_postponed:
        logging.warning(
            "installer: local device check postponed (%s); writing the server-signed "
            "entitlement anyway - the desktop re-verifies it on first launch",
            status.message,
        )
    elif not status.valid:
        logging.error(
            "installer: entitlement rejected locally code=%s message=%s",
            status.code, status.message,
        )
        _write_license_settings(root, code, reply, activated=False)
        if status.code == "device_not_ready":
            # Safety net: whatever produced this verdict, the customer's sentence
            # is the plain one - never the 授权文件未通过本机校验 wrapper, which
            # reads like a rejected code when the code is in fact fine.
            return DEVICE_NOT_READY_HINT
        return (
            f"授权文件未通过本机校验（{status.message}）。"
            "请在助手窗口点「激活授权」输入同一授权码。"
        )
    equipment_id = ""
    device = reply.get("device")
    if isinstance(device, dict):
        equipment_id = str(device.get("equipment_id") or "")
    try:
        # ``code`` and the device id travel with the document: they are what the
        # window shows as 授权码 / 设备, and a licensed but "code-less" first
        # launch is exactly the report this signature exists to prevent.
        target = _write_entitlement(root, document, code, equipment_id)
    except OSError as exc:
        logging.exception("installer: could not write %s", ENTITLEMENT_FILE)
        _write_license_settings(root, code, reply, activated=False)
        return f"授权文件写入失败（{exc}）。请在助手窗口点「激活授权」输入同一授权码。"
    _write_license_settings(root, code, reply)
    # ``auth.json`` proves the entitlement; this DPAPI record proves the equipment
    # and is the desktop's boot bridge while CIM wakes up.  Activation writes it,
    # so an installation that skips the desktop must write it too.
    sealed = remember_boot_identity(fingerprint, status.license_id, root)
    logging.info(
        "installer: entitlement written to %s (equipment %s, boot identity %s)",
        target, equipment_id or "unknown", "sealed" if sealed else "not sealed",
    )
    if not sealed:
        logging.warning(
            "installer: could not seal the boot identity; the first start will "
            "wait for a live online validation instead of using the boot bridge"
        )
    if equipment_id:
        return f"本机已自动授权（设备码 {equipment_id}），启动后无需再次输入授权码。"
    return "本机已自动授权，启动后无需再次输入授权码。"


def _lens_outline(
    centre: float, radius: float, moon_x: float, steps: int = 36,
) -> list[float]:
    """Outline of two equal circles' overlap, as flat xy pairs for a canvas.

    Empty when the circles do not overlap (the moon has not reached the sun), the
    full circle when they coincide.  This is the only black ever drawn, so the
    moon cannot appear over the empty background.
    """

    distance = abs(moon_x - centre)
    if distance >= 2.0 * radius:
        return []
    if distance == 0.0:
        return [
            coordinate
            for index in range(steps * 2)
            for coordinate in (
                centre + radius * math.cos(math.pi * index / steps),
                centre + radius * math.sin(math.pi * index / steps),
            )
        ]
    spread = math.acos(distance / (2.0 * radius))
    to_moon = math.pi if moon_x < centre else 0.0
    points: list[float] = []
    # Arc of the sun facing the moon, then the matching arc of the moon.
    for index in range(steps + 1):
        angle = to_moon - spread + (2.0 * spread) * index / steps
        points.extend((
            centre + radius * math.cos(angle),
            centre + radius * math.sin(angle),
        ))
    for index in range(steps + 1):
        angle = to_moon + math.pi - spread + (2.0 * spread) * index / steps
        points.extend((
            moon_x + radius * math.cos(angle),
            centre + radius * math.sin(angle),
        ))
    return points


def _version_from_name(name: str) -> str:
    """``TwistedGravity-release-1.2.284.zip`` -> ``1.2.284``."""

    import re

    found = re.search(r"(\d+\.\d+\.\d+)", str(name or ""))
    return found.group(1) if found else ""


# Only these images are an assistant; a foreign python.exe under the install
# root would still be ours (the source layout runs ``startup_probe.py`` through
# ``.venv\Scripts\pythonw.exe``), which is why the image PATH is the filter, not
# the process name alone.
_ASSISTANT_IMAGE_NAMES = frozenset({
    "twistedgravity.exe", "honeychat.exe", "mooneclipse.exe", "todohelper.exe", "mapleassistant.exe",
    "pythonw.exe", "python.exe",
})
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_PROCESS_TERMINATE = 0x0001
_ERROR_ACCESS_DENIED = 5


def _iter_process_images() -> list[tuple[int, str]]:
    """``(pid, image path)`` for every process this account can name.

    Never raises: an enumeration failure returns what it managed to read.  Pure
    ``ctypes`` on purpose - spawning ``taskkill`` or PowerShell here would give
    the installer its own console window and a second copy of the same parsing
    the rest of this file avoids.
    """

    try:
        import ctypes
        from ctypes import wintypes
    except Exception:  # noqa: BLE001 - non-Windows or a stripped runtime
        return []
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel32.QueryFullProcessImageNameW.argtypes = (
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        )
        kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        psapi.EnumProcesses.argtypes = (
            ctypes.POINTER(wintypes.DWORD), wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        )
        psapi.EnumProcesses.restype = wintypes.BOOL

        capacity = 4096
        while True:
            buffer = (wintypes.DWORD * capacity)()
            used = wintypes.DWORD()
            if not psapi.EnumProcesses(buffer, ctypes.sizeof(buffer), ctypes.byref(used)):
                return []
            count = int(used.value) // ctypes.sizeof(wintypes.DWORD)
            if count < capacity:
                break
            capacity *= 2
            if capacity > 65536:
                return []

        images: list[tuple[int, str]] = []
        for index in range(count):
            pid = int(buffer[index])
            if pid <= 0:
                continue
            handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                continue
            try:
                size = wintypes.DWORD(32768)
                name = ctypes.create_unicode_buffer(int(size.value))
                if kernel32.QueryFullProcessImageNameW(
                    handle, 0, name, ctypes.byref(size)
                ):
                    images.append((pid, str(name.value)))
            finally:
                kernel32.CloseHandle(handle)
        return images
    except Exception:  # noqa: BLE001 - diagnostics only
        return []


def _instances_under(root: Path) -> list[tuple[int, str]]:
    """Assistant processes whose executable lives inside *root*."""

    try:
        prefix = str(Path(root).resolve()).rstrip("\\/").casefold() + "\\"
    except OSError:
        prefix = str(root).rstrip("\\/").casefold() + "\\"
    own = os.getpid()
    found: list[tuple[int, str]] = []
    for pid, image in _iter_process_images():
        if pid == own:
            continue
        folded = image.casefold()
        if not folded.startswith(prefix):
            continue
        if Path(image).name.casefold() not in _ASSISTANT_IMAGE_NAMES:
            continue
        found.append((pid, image))
    return found


def _stop_running_instances(
    root: Path,
    *,
    on_stage: Any = None,
    timeout_seconds: float = 20.0,
) -> list[int]:
    """Terminate every assistant instance rooted at *root* before unpacking.

    A live instance keeps ``endpoints_protected.pyd``, its ``.py`` modules and
    its own executable open, so unpacking the archive straight over the install
    folder fails with "Access is denied" (WinError 5) - the installer must not
    be the one that loses that race.  Only images under this install root are
    stopped: a second installation elsewhere, and every unrelated python
    process, keep running.

    Returns the pids that were asked to terminate (empty when nothing ran).
    """

    instances = _instances_under(root)
    if not instances:
        logging.info("installer: no assistant instance is running under %s", root)
        return []
    if on_stage is not None:
        on_stage("正在关闭已运行的助手…")
    logging.info(
        "installer: stopping %d assistant instance(s) under %s before unpacking: %s",
        len(instances), root, ", ".join(f"{pid}:{Path(image).name}"
                                        for pid, image in instances),
    )
    try:
        import ctypes
        from ctypes import wintypes
    except Exception:  # noqa: BLE001
        return []
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
    kernel32.TerminateProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL

    stopped: list[int] = []
    denied: list[int] = []
    for pid, image in instances:
        handle = kernel32.OpenProcess(_PROCESS_TERMINATE, False, pid)
        if not handle:
            denied.append(pid)
            logging.warning(
                "installer: cannot open pid %s (%s) to stop it - the assistant runs "
                "with higher rights than this installer", pid, image,
            )
            continue
        try:
            if kernel32.TerminateProcess(handle, 1):
                stopped.append(pid)
            else:
                denied.append(pid)
                logging.warning(
                    "installer: TerminateProcess failed for pid %s (error %s)",
                    pid, ctypes.get_last_error(),
                )
        finally:
            kernel32.CloseHandle(handle)

    # Windows releases the file handles of a terminated process asynchronously;
    # unpacking before that returns to the same WinError 5 the kill just avoided.
    deadline = time.monotonic() + max(0.0, float(timeout_seconds))
    while time.monotonic() < deadline:
        if not _instances_under(root):
            logging.info(
                "installer: assistant stopped (%s); the install folder is free",
                ", ".join(str(pid) for pid in stopped) or "no pid",
            )
            return stopped
        time.sleep(0.2)
    remaining = _instances_under(root)
    if remaining:
        # Unpacking now would fail with "Access is denied" half way, leaving a
        # mixed installation - the failure mode that makes the next start die at
        # import.  Refuse with one actionable sentence instead.
        names = "、".join(f"pid {pid}" for pid, _image in remaining)
        logging.error(
            "installer: %d assistant instance(s) still running under %s after %.0fs: %s",
            len(remaining), root, timeout_seconds,
            ", ".join(f"{pid}:{image}" for pid, image in remaining),
        )
        raise RuntimeError(
            f"助手仍在运行，无法安装：{names}。" + "\n"
            "请先关闭助手（右下角托盘/任务管理器结束 TwistedGravity），再重新安装；"
            "若助手以管理员身份运行，安装程序也需要以管理员身份运行。"
        )
    logging.info(
        "installer: assistant stopped (%s); the install folder is free",
        ", ".join(str(pid) for pid in stopped) or "no pid",
    )
    return stopped


def _version_tuple(value: str) -> tuple[int, ...]:
    """``"1.2.284"`` -> ``(1, 2, 284)`` for the downgrade guard."""

    parts = [int(chunk) for chunk in str(value or "").replace("-", ".").split(".") if chunk.isdigit()]
    return tuple(parts[:3]) or (0,)


def _fetch_package(
    update_dir: Path,
    target_root: Path,
    release: Any = None,
    *,
    on_bytes: Any,
    on_total: Any = None,
    on_stage: Any = None,
    on_files: Any = None,
    archive_name: str = "package.zip",
    keep_archive: bool = False,
) -> tuple[list[tuple[dict[str, Any], Path]], str, bool]:
    """Download the release archive into ``update_dir`` and unpack it into the root.

    Returns ``(entries, version, skipped)``.  The archive is unpacked straight
    over the selected folder - duplicate files are replaced, nothing is nested -
    and the entries describe what was written (path, size, SHA-256).  ``release``
    is the record the activation server served; its link is the only automatic
    source of the package.
    """

    if download_package is None:
        raise RuntimeError("安装包下载模块不可用，无法下载。")
    if release is None:
        release = ReleaseInfo(version="")
    shares = _share_sources({}, release)
    if not shares:
        raise RuntimeError(
            "无法从服务器获取最新下载地址；"
            "请确认网络与授权状态，或在 installer_mirrors.json 中手动配置。"
        )
    # The shared transport owns the mirrors loop, the progress callbacks and the
    # version check; this window only reports them.
    location = ReleaseInfo(
        version=getattr(release, "version", "") or "",
        info=getattr(release, "info", "") or "",
        link=shares[0],
        extra_links=tuple(shares[1:]),
    )

    def stage(text_value: str) -> None:
        if on_stage is not None:
            on_stage(text_value)

    def files(
        phase: str, done: int, total: int,
        done_bytes: int = 0, total_bytes: int = 0,
    ) -> None:
        if on_files is not None:
            on_files(phase, done, total, done_bytes, total_bytes)

    try:
        archive = download_package(
            location, update_dir,
            on_bytes=on_bytes, on_total=on_total, on_stage=on_stage,
            filename=archive_name,
        )
    except UpdateCoreError as exc:
        raise RuntimeError(str(exc)) from exc

    version = _archive_version(archive)
    if not version:
        raise RuntimeError("安装包里没有 VERSION 文件，无法确认版本。")
    if location.version and _version_tuple(location.version) != _version_tuple(version):
        # The version the operator PICKED is the authority now; a mismatch
        # means the link served a different package.  Comparing with ">="
        # instead would refuse the deliberate downgrade this window offers.
        raise RuntimeError(
            f"下载到的安装包是 {version}，与所选版本 {location.version} 不一致。"
        )
    # A running assistant holds endpoints_protected.pyd, its .py modules and its
    # own executable open.  Unpacking the archive over that folder fails with
    # "Access is denied" (WinError 5) and leaves a half-unpacked install, so the
    # installer closes the instance it is about to replace and waits for the
    # file handles to be released before the first byte is written.
    _stop_running_instances(target_root, on_stage=stage)
    stage("正在解压安装包…")
    _extract_bundle_transactionally(
        archive, target_root,
        on_entry=lambda done, total, done_bytes, total_bytes: files(
            "解压", done, total, done_bytes, total_bytes,
        ),
    )

    stage("正在校验文件…")
    with zipfile.ZipFile(archive) as bundle:
        members = [
            info.filename for info in bundle.infolist()
            if not info.is_dir()
            # User configuration is not managed by the installer: it is never
            # overwritten, never verified, never removed.
            and _safe_path(info.filename).parts[0] != CONFIG_DIRECTORY
        ]
    if not members:
        raise RuntimeError("安装包里没有文件。")
    counted = {"done": 0}
    counted_lock = threading.Lock()

    def describe(name: str) -> tuple[dict[str, Any], Path]:
        relative = _safe_path(name)
        target = target_root / relative
        item = {
            "path": relative.as_posix(),
            "size": target.stat().st_size,
            "sha256": _sha256(target),
        }
        with counted_lock:
            counted["done"] += 1
            current = counted["done"]
        if current % 32 == 0 or current == len(members):
            files("校验", current, len(members))
        return item, relative

    workers = max(1, min(MAX_DOWNLOAD_WORKERS, len(members)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        entries = list(pool.map(describe, members))
    if not keep_archive:
        archive.unlink(missing_ok=True)
    return entries, version, False


def _extract_bundle(
    archive: Path, target_root: Path, on_entry: Any = None,
    preserve: tuple[str, ...] = (CONFIG_DIRECTORY,),
) -> None:
    """Extract a version archive, refusing any path that escapes the root.

    ``preserve`` names top-level folders that are user data: their files are
    written only when missing, so shipping default configuration in the package
    cannot wipe a user's own.

    ``on_entry`` receives ``(done, total, done_bytes, total_bytes)``.  The byte
    pair is measured in the archive's own COMPRESSED bytes, so the extraction
    report is directly comparable with the download line the operator has just
    watched ("12.3/175.4 MB"): that total is the package, not the size the
    unpacked tree happens to occupy.
    """

    root = target_root.resolve()
    with zipfile.ZipFile(archive) as bundle:
        members = [info for info in bundle.infolist() if not info.is_dir()]
        total_bytes = sum(max(0, int(info.compress_size)) for info in members)
        done_bytes = 0
        for index, info in enumerate(members, start=1):
            try:
                relative = _safe_path(info.filename)
            except ValueError:
                raise RuntimeError(f"安装包内容无效：{info.filename}") from None
            destination = (root / relative).resolve()
            if root not in destination.parents:
                raise RuntimeError(f"安装包内容无效：{info.filename}")
            size = max(0, int(info.compress_size))
            if preserve and relative.parts and relative.parts[0] in preserve and destination.exists():
                done_bytes += size
                if on_entry is not None and (index % 32 == 0 or index == len(members)):
                    on_entry(index, len(members), done_bytes, total_bytes)
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(info) as source, destination.open("wb") as output:
                shutil.copyfileobj(source, output)
            done_bytes += size
            if on_entry is not None and (index % 32 == 0 or index == len(members)):
                on_entry(index, len(members), done_bytes, total_bytes)


def _extract_bundle_transactionally(
    archive: Path, target_root: Path, on_entry: Any = None,
    preserve: tuple[str, ...] = (CONFIG_DIRECTORY,),
) -> None:
    """Extract with a file-level rollback if the live folder rejects a write.

    The installer stops the old assistant before arriving here, but antivirus
    or a delayed file-handle release can still reject one member. Saving every
    replaced file first prevents one failure from leaving a mixed old/new tree
    that flash-closes on the next start.
    """

    root = target_root.resolve()
    backup_root = Path(tempfile.mkdtemp(prefix="honeychat-install-backup-"))
    replaced: list[tuple[Path, Path]] = []
    created: list[Path] = []
    try:
        with zipfile.ZipFile(archive) as bundle:
            for info in bundle.infolist():
                if info.is_dir():
                    continue
                relative = _safe_path(info.filename)
                if preserve and relative.parts and relative.parts[0] in preserve:
                    continue
                destination = (root / relative).resolve()
                if root not in destination.parents:
                    raise RuntimeError(f"安装包内容无效：{info.filename}")
                if destination.is_file():
                    saved = backup_root / relative
                    saved.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(destination, saved)
                    replaced.append((destination, saved))
                elif not destination.exists():
                    created.append(destination)
        _extract_bundle(archive, root, on_entry=on_entry, preserve=preserve)
    except Exception:
        logging.exception("installer: extraction failed; restoring previous files")
        for destination in reversed(created):
            try:
                destination.unlink(missing_ok=True)
            except OSError:
                logging.warning("installer: rollback could not remove %s", destination)
        for destination, saved in reversed(replaced):
            try:
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(saved, destination)
            except OSError:
                logging.warning("installer: rollback could not restore %s", destination)
        raise
    finally:
        shutil.rmtree(backup_root, ignore_errors=True)



def _installed_version(root: Path) -> str:
    """The version of the copy in ``root``, from the app's own VERSION file.

    The installer keeps no manifest any more: the netdisk package carries every
    file, so the only thing worth reading from an existing folder is its version
    (the downgrade guard).
    """

    try:
        return (root / "VERSION").read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return ""


def _start_first_install_setup(app_root: Path) -> bool:
    """Start the existing dependency setup only when this is a fresh install.

    Updates never recreate or replace ``.venv``.  A new installation keeps the
    familiar elevated setup window because it may need to install Python.

    A protected package ships the compiled executable and a bundled runtime, so
    it has no ``安装.bat`` and needs no ``.venv`` at all; requiring one there
    turned every fresh protected install into 安装包缺少首次安装程序。
    """

    if (app_root / PROTECTED_EXECUTABLE).is_file():
        return False
    if (app_root / ".venv311" / "Scripts" / "pythonw.exe").is_file():
        return False
    setup = app_root / "安装.bat"
    if not setup.is_file():
        raise RuntimeError("安装包缺少首次安装程序。")
    subprocess.Popen(
        ["cmd.exe", "/c", str(setup)],
        cwd=str(app_root),
        shell=False,
    )
    return True


class InstallerWindow:
    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.title("TwistedGravity 安装与更新")
        self.root.resizable(False, False)
        self.events: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.running = False
        # The activation-transfer confirmation is a Tk question: the install
        # worker blocks on this event while the operator answers in the window.
        self._transfer_event: threading.Event | None = None
        self._transfer_answer: bool | None = None
        # The version step: what the server offers (``ReleaseList``), which row
        # is selected, and the code/root the install will need afterwards.
        self._versions: Any = None
        self._version_choice = tk.IntVar(value=0)
        self._version_rows: list[dict[str, Any]] = []
        self._pending_code = ""
        self._pending_root: Path | None = None
        self._transfer_note = ""
        # Set when this install takes the activation over from another folder of
        # this same machine (see _confirm_rebind / _finish_rebind).
        self._rebind_from = ""
        # The local entitlement verdict for the selected folder: "missing" means a
        # new location, "expired" means a real expired licence file.
        self._local_licence_code = ""
        # Two-step binding question asked from a worker thread (the Tk thread owns
        # the dialogs and answers through this event).
        self._code_request_event: threading.Event | None = None
        self._code_request_answer = ""
        self._code_request_has_other = False
        # The install thread waits for authorisation instead of aborting, so it
        # needs a way to learn that the window is gone.
        self.closed = threading.Event()
        # The VERSION already in the chosen folder, shown as (已安装).
        self._installed_version_text = ""
        self.progress_value = 0.0
        # 0 = "the total is not known yet".  It is filled by the share's own
        # size report (``scale``) before the first byte, so the status line can
        # always say "downloaded / total" instead of only how much arrived.
        self._total_bytes = 0
        self._stage_text = "准备就绪"
        self._phase_started: float | None = None
        # An existing install stays where it is; a first install defaults to
        # Desktop\TwistedGravity.
        default_root = _pointer_root() or (_desktop_directory() / DEFAULT_FOLDER_NAME)

        outer = ttk.Frame(self.root, padding=18)
        outer.grid(sticky="nsew")
        ttk.Label(outer, text="TwistedGravity", font=("Microsoft YaHei UI", 18, "bold")).grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(outer, text="安装位置").grid(row=2, column=0, sticky="w", pady=(16, 0))
        self.install_root = tk.StringVar(value=str(default_root))
        ttk.Entry(outer, textvariable=self.install_root, width=42).grid(row=2, column=1, sticky="ew", padx=(8, 6), pady=(16, 0))
        ttk.Button(outer, text="选择…", command=self._choose_root).grid(row=2, column=2, pady=(16, 0))

        # #f0f0f0 matches the window face, so the glyph has no white square
        # behind it.  The canvas keeps focus off itself to avoid a border.
        self.eclipse = tk.Canvas(
            outer, width=52, height=52, highlightthickness=0,
            background="#f0f0f0", borderwidth=0,
        )
        self.eclipse.grid(row=3, column=0, pady=(18, 0), sticky="w")
        self.progress = ttk.Progressbar(outer, mode="determinate", length=340)
        self.progress.grid(row=3, column=1, columnspan=2, pady=(18, 0), sticky="ew")
        self.status = ttk.Label(outer, text="准备就绪")
        self.status.grid(row=4, column=0, columnspan=3, sticky="w", pady=(8, 0))
        # 选择版本: one row per version the operator offers.  Kept out of the
        # grid until the activation reply says what is available, so the
        # window does not grow an empty box on a server that still serves one
        # record.
        self.versions_panel = ttk.Frame(outer)
        self.versions_panel.grid(row=6, column=0, columnspan=3, sticky="ew", pady=(10, 0))
        self.versions_panel.columnconfigure(0, weight=1)
        self.install = ttk.Button(outer, text="开始安装 / 更新", command=self._start)
        self.install.grid(row=5, column=2, sticky="e", pady=(16, 0))
        self._paint_eclipse(0.0)
        self.root.after(50, self._drain_events)
        try:
            self.root.protocol("WM_DELETE_WINDOW", self._on_window_closed)
        except Exception:  # noqa: BLE001 - a missing protocol only loses the flag
            logging.debug("installer: close protocol could not be installed")

    def _on_window_closed(self) -> None:
        """Stop the install thread's authorisation wait, then close the window."""

        self.closed.set()
        try:
            event = self._code_request_event
            if event is not None:
                self._code_request_answer = ""
                event.set()
        except Exception:  # noqa: BLE001 - closing must never fail
            pass
        try:
            self.root.destroy()
        except Exception:  # noqa: BLE001
            pass

    def _ask_activation_code(self) -> str:
        """Second of the two binding steps: take the activation code.

        An installation that already holds its licensed profile never reaches this
        dialog: its code is taken from ``auth.json`` (see
        ``_previous_install_profile_code``), so updating an existing folder never
        asks the operator to retype it.

        Customer wording only.  When another folder of this PC already carries an
        entitlement, its code is pre-filled, so the client confirms twice instead
        of hunting for a code that may long be expired.
        """

        answer = {"code": ""}
        suggestion, _suggestion_source = _code_from_other_installs(Path.cwd())
        dialog = tk.Toplevel(self.root)
        dialog.title("绑定授权")
        dialog.transient(self.root)
        dialog.resizable(False, False)
        frame = ttk.Frame(dialog, padding=16)
        frame.grid(sticky="nsew")
        prompt = "请输入授权码以完成绑定："
        ttk.Label(
            frame, text=prompt, justify="left",
        ).grid(row=0, column=0, columnspan=2, sticky="w")
        value = tk.StringVar(value=suggestion)
        entry = ttk.Entry(frame, textvariable=value, width=52)
        entry.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        entry.focus_set()
        entry.select_range(0, "end")

        def confirm(_event: object = None) -> None:
            answer["code"] = value.get().strip()
            dialog.destroy()

        def cancel() -> None:
            answer["code"] = ""
            dialog.destroy()

        ttk.Button(frame, text="取消", command=cancel).grid(
            row=2, column=0, sticky="w", pady=(14, 0)
        )
        ttk.Button(frame, text="确定", command=confirm).grid(
            row=2, column=1, sticky="e", pady=(14, 0)
        )
        entry.bind("<Return>", confirm)
        dialog.bind("<Escape>", lambda _event: cancel())
        dialog.grab_set()
        self.root.wait_window(dialog)
        return answer["code"]

    def _choose_root(self) -> None:
        chosen = filedialog.askdirectory(parent=self.root, title="选择 TwistedGravity 安装位置", initialdir=self.install_root.get() or str(Path.home()))
        if chosen:
            self.install_root.set(chosen)

    def _paint_eclipse(self, fraction: float) -> None:
        """The moon travels in from outside and covers the sun.

        Two wrong shapes to avoid: a disc that grows out of the sun's centre (an
        iris, not an eclipse) and a disc that keeps sliding after it has covered
        the sun (a transit).  The moon here is the sun's own size, starts fully
        outside the visible zone, and stops exactly on the sun: at 1.0 the visible
        result is a single black circle.
        """

        self.eclipse.delete("all")
        fraction = max(0.0, min(1.0, fraction))
        centre, radius = 26.0, 20.0
        self.eclipse.create_oval(
            centre - radius, centre - radius, centre + radius, centre + radius,
            fill="#f4d35e", outline="",
        )
        # The moon starts exactly touching the sun's left edge (nothing visible)
        # and ends exactly on it; only the overlap with the sun is painted.
        moon_x = centre - 2.0 * radius * (1.0 - fraction)
        outline = _lens_outline(centre, radius, moon_x)
        if outline:
            self.eclipse.create_polygon(
                outline, fill="#202b3c", outline="",
            )

    def _start(self) -> None:
        if self.running:
            return
        root = Path(self.install_root.get()).expanduser()
        # What THIS folder actually holds decides the wording further down: no
        # licence file is a NEW LOCATION (never "expired"), an existing file that
        # verifies as past its date is a real expiry.
        self._local_licence_code, local_message = _local_licence_state(root)
        logging.info(
            "installer: local licence state at %s = %s (%s)",
            root, self._local_licence_code, local_message or "no message",
        )
        # An old-layout installation (everything under app\) is adopted into the
        # selected root first: its marker makes the folder an existing install
        # and its 助手配置 (user_config.json, auth.json, saved maps) is copied to
        # the root before anything else touches the folder.
        try:
            _migrate_legacy_install(root)
        except Exception:  # noqa: BLE001 - a migration failure must not block
            logging.exception("installer: legacy install migration failed")
        # An existing installation carries its licensed profile: update it with
        # the stored code and never ask again.  Only a NEW folder (no install
        # marker, no profile) needs the code from somewhere else.
        code = ""
        if _is_previous_install(root):
            code = _previous_install_profile_code(root)
            if not code:
                logging.warning(
                    "installer: %s looks installed but holds no usable profile; "
                    "asking for the activation code", root,
                )
        if not code:
            # A folder without a licence is a NEW location: the install thread
            # runs the two customer steps and WAITS for the authorisation to
            # complete instead of aborting (see _await_authorisation).
            logging.info(
                "installer: %s holds no licence; the authorisation will be "
                "requested before the install starts", root,
            )
        self.running = True
        self.install.state(["disabled"])
        self.status.configure(
            text="正在验证授权码并获取可安装版本…"
        )
        self._pending_code = code
        self._pending_root = root
        self._build_version_panel(clear=True)
        threading.Thread(
            target=self._prepare_worker, args=(code, root),
            name="installer-prepare", daemon=True,
        ).start()

    def _prepare_worker(self, code: str, root: Path) -> None:
        """Worker: authenticate, then hand the offered versions to the window.

        Nothing is downloaded here: the operator picks a version first, and only
        that package is fetched.  The activation-transfer flow stays exactly where
        it was - it is part of authenticating, not of choosing.
        """

        transfer_note = ""
        try:
            try:
                device_ready = bool(warm_device_identity(DEVICE_READY_WAIT_SECONDS))
            except Exception:  # noqa: BLE001 - a readiness check never fails an install
                logging.exception("installer: device readiness wait failed")
                device_ready = False
            if not device_ready:
                logging.warning(
                    "installer: device fingerprint still unavailable after %.0fs",
                    DEVICE_READY_WAIT_SECONDS,
                )
                self.events.put(("hint", DEVICE_NOT_READY_HINT))
                return
            # Activation, with the customer's two binding steps for EVERY refusal.
            # An expired code is not a dead end: it is exactly the moment to ask
            # "bind the licence to this new folder?" and take another code.  And
            # nothing here aborts an install: while the window is open the worker
            # waits for the authorisation to complete and then installs normally.
            attempts = 0
            versions = None
            while not self.closed.is_set():
                if not code:
                    code = self._await_authorisation(root)
                    if not code:
                        return
                    self._pending_code = code
                    attempts = 0
                    continue
                attempts += 1
                try:
                    _token, release, versions = _activate_with_device_retry(code)
                    break
                except DeviceNotReadyError:
                    logging.warning("installer: device fingerprint not ready")
                    self.events.put(("hint", DEVICE_NOT_READY_HINT))
                    return
                except ActivationBoundElsewhereError as exc:
                    logging.warning("installer: code bound elsewhere (%s)", exc)
                    transferred, note = self._offer_activation_transfer(code)
                    if transferred:
                        transfer_note = note
                        if attempts <= MAX_CODE_ATTEMPTS:
                            continue
                    failure = f"该授权码已绑定到其他设备"
                except ActivationExpiredError as exc:
                    logging.warning("installer: activation code expired (%s)", exc)
                    failure = "该授权码已过期"
                except Exception as exc:  # noqa: BLE001 - any other refusal
                    logging.warning("installer: activation refused (%s)", exc)
                    failure = str(exc) or "授权码未通过验证"

                logging.info(
                    "installer: authorisation not ready yet (%s, attempt %d)",
                    failure, attempts,
                )
                if attempts >= MAX_CODE_ATTEMPTS:
                    # Never a dead end: pause, then ask again from a clean slate.
                    self.events.put(("status", f"{failure}。等待授权完成…"))
                    attempts = 0
                else:
                    self.events.put(("status", "等待授权完成…"))
                if self.closed.wait(AUTHORIZATION_WAIT_RETRY_SECONDS):
                    return
                code = ""
            if versions is None or not getattr(versions, "entries", ()):
                if self.closed.is_set():
                    logging.info(
                        "installer: the window closed while the authorisation "
                        "was still pending; nothing was installed"
                    )
                    return
                self.events.put((
                    "hint",
                    "服务器当前没有开放的版本，无法安装。\n"
                    "请在管理端把要提供的版本开关打开后重试。",
                ))
                return
            installed = ""
            try:
                root.mkdir(parents=True, exist_ok=True)
                installed = _installed_version(root.resolve())
            except Exception:  # noqa: BLE001 - an unreadable VERSION means "none"
                logging.exception("installer: installed version could not be read")
            self._installed_version_text = installed
            self._transfer_note = transfer_note
            self.events.put(("versions", (versions, installed)))
        except Exception as exc:  # noqa: BLE001 - reported in the window
            logging.exception("installer: preparing the version list failed")
            self.events.put(("error", str(exc)))

    def _build_version_panel(self, *, clear: bool = False) -> None:
        """Render (or clear) the 选择版本 area above the progress row."""

        panel = getattr(self, "versions_panel", None)
        if clear:
            if panel is not None:
                for child in panel.winfo_children():
                    child.destroy()
                self._version_rows = []
                self._versions = None
            return
        if panel is None:
            return
        for child in panel.winfo_children():
            child.destroy()
        self._version_rows = []
        versions = self._versions
        if versions is None or not getattr(versions, "entries", ()):
            return
        installed = getattr(self, "_installed_version_text", "")
        for index, entry in enumerate(versions.entries):
            row = ttk.Frame(panel)
            row.grid(row=index, column=0, sticky="ew", pady=(0, 2))
            row.columnconfigure(2, weight=1)
            markers: list[str] = []
            if versions.is_latest(entry.version):
                markers.append("(最新)")
            if installed and entry.version == installed:
                markers.append("(已安装)")
            ttk.Radiobutton(
                row, variable=self._version_choice, value=index, text="",
            ).grid(row=0, column=0, sticky="w")
            ttk.Label(
                row, text=f"v{entry.version} " + " ".join(markers),
                width=24, anchor="w",
            ).grid(row=0, column=1, sticky="w")
            summary = entry.summary() or "（无更新说明）"
            if len(summary) > 40:
                summary = summary[:39] + "…"
            ttk.Label(row, text=summary, anchor="w").grid(
                row=0, column=2, sticky="ew", padx=(8, 8),
            )
            ttk.Button(
                row, text="安装此版本",
                command=lambda entry=entry: self._choose_version(entry, "install"),
            ).grid(row=0, column=3, sticky="e")
            ttk.Button(
                row, text="仅下载保存",
                command=lambda entry=entry: self._choose_version(entry, "download"),
            ).grid(row=0, column=4, sticky="e", padx=(6, 0))
            self._version_rows.append({"entry": entry, "row": row})
        # The newest offered version is the default choice.
        try:
            latest_index = next(
                index for index, entry in enumerate(versions.entries)
                if versions.is_latest(entry.version)
            )
        except StopIteration:
            latest_index = 0
        self._version_choice.set(latest_index)
        selected = versions.entries[latest_index]
        self._status_hint(
            f"当前已安装 {installed or '（无）'}，请选择要安装的版本"
            f"（默认 v{selected.version}）。"
        )

    def _choose_version(self, entry: Any, mode: str) -> None:
        """Start the install or the download for one chosen version."""

        if self.running:
            return
        root = self._pending_root
        if root is None:
            return
        installed = getattr(self, "_installed_version_text", "")
        if mode == "install" and installed and entry.version != installed:
            if _version_tuple(entry.version) < _version_tuple(installed):
                if not messagebox.askyesno(
                    "安装旧版本",
                    f"v{entry.version} 比当前安装的 v{installed} 旧。\n\n"
                    "这是降级安装；设置文件不会被回退，安装后由旧版本读取。\n"
                    "确定要继续吗？",
                    parent=self.root,
                ):
                    return
        self.running = True
        self.install.state(["disabled"])
        self._stage_text = (
            f"正在下载 v{entry.version}…" if mode == "install"
            else f"正在下载 v{entry.version}（仅保存）…"
        )
        self.status.configure(text=self._stage_text)
        threading.Thread(
            target=self._install_worker, args=(self._pending_code, root, entry, mode),
            name="installer-download", daemon=True,
        ).start()

    def _status_hint(self, text: str) -> None:
        self.status.configure(text=text)

    def _install_worker(
        self, code: str, root: Path, entry: Any = None, mode: str = "install",
    ) -> None:
        transfer_note = getattr(self, "_transfer_note", "")
        try:
            if entry is None:
                raise RuntimeError("没有选择版本，安装未开始。")
            root = root.resolve()
            root.mkdir(parents=True, exist_ok=True)
            # An older layout keeps 助手配置 elsewhere (inside app\, or the shared
            # parent folder a ZIP-extracted app fell back to).  Adopt it into the
            # selected root before anything else.
            _migrate_legacy_install(root)
            installed_version = _installed_version(root)
            self._installed_version_text = installed_version
            # Every package the operator takes lands in <root>\版本 and is KEPT
            # there: 仅下载保存 exists precisely because the file is worth having,
            # and an install must not consume the copy the operator may want again.
            library = root / VERSION_LIBRARY_DIRECTORY
            try:
                library.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise RuntimeError(f"无法创建版本目录：{exc}") from exc
            shares = _share_sources({}, entry)
            if not shares:
                raise RuntimeError(
                    "服务器没有提供该版本的下载地址；"
                    "请稍后重试，或在 installer_mirrors.json 中手动配置。"
                )
            archive_name = f"TwistedGravity-{entry.version}.zip"
            if mode == "download":
                self.events.put(("plan", (1, 1)))
                archive = download_package(
                    ReleaseInfo(
                        version=entry.version, info=entry.info,
                        link=shares[0], extra_links=tuple(shares[1:]),
                    ),
                    library,
                    on_bytes=lambda position: self.events.put(("bytes", int(position))),
                    on_total=lambda size: self.events.put(("scale", int(size))),
                    on_stage=lambda line: self.events.put(("stage", str(line))),
                    filename=archive_name,
                )
                verify_archive(archive, entry)
                logging.info(
                    "installer: v%s saved to %s (download only)",
                    entry.version, archive,
                )
                self.events.put(("downloaded", (entry.version, archive)))
                return
            self.events.put(("plan", (1, 1)))
            # The netdisk package is complete: download it and extract it over the
            # folder.  No local manifest, no per-file diff - user data (助手配置) is
            # preserved by _extract_bundle, and the archive stays in 版本.
            entries, version, _skipped = _fetch_package(
                library, root, entry,
                on_bytes=lambda position: self.events.put(("bytes", int(position))),
                on_total=lambda size: self.events.put(("scale", int(size))),
                on_stage=lambda line: self.events.put(("stage", str(line))),
                # Five arguments, not three: the extraction phase reports the
                # package bytes it has unpacked as well (that is what makes the
                # status line say "12.3/175.4 MB" instead of a bare file counter).
                on_files=lambda phase, done, total, done_bytes=0, total_bytes=0:
                    self.events.put(("files", (
                        str(phase), int(done), int(total),
                        int(done_bytes), int(total_bytes),
                    ))),
                archive_name=archive_name,
                keep_archive=True,
            )
            installed = len(entries)
            self.events.put(("stage", f"正在完成安装（{installed} 个文件）…"))

            (root / CONFIG_DIRECTORY).mkdir(parents=True, exist_ok=True)

            # Version 1.2.284 and older installs kept everything under app/;
            # that tree is duplicated at the root now, so drop it - but only
            # after the migration above put every legacy config file at the
            # root.  A file that could not be migrated keeps the old tree
            # alive instead of being destroyed with it.
            missing = _legacy_config_missing(root)
            legacy = root / "app"
            if missing:
                logging.warning(
                    "installer: keeping the legacy app/ folder; %d "
                    "configuration file(s) are not migrated yet: %s",
                    len(missing), ", ".join(missing[:6]),
                )
            elif legacy.is_dir():
                shutil.rmtree(legacy, ignore_errors=True)
                logging.info("installer: removed the legacy app/ folder")

            _save_pointer(root)
            # The old flow downloaded into <root>\update and removed that scratch
            # directory here.  The selected-version flow downloads into
            # <root>\版本 and KEEPS the archive (仅下载保存 exists for the same
            # file), so there is nothing to clean up - and the removal that was
            # left behind referenced ``update_dir``, which no longer exists in
            # this scope: it raised NameError *after* the files were unpacked,
            # aborting the authorization and first-install setup below.
            # Authorize the finished installation: the customer typed the code
            # once, at the start, so the client must open already licensed
            # instead of asking for the same code again.
            self.events.put(("stage", "正在写入授权信息…"))
            authorization_note = authorize_installation(root, code)
            if transfer_note:
                # The customer moved the code from another PC during this run;
                # the window must say so rather than present a plain activation.
                authorization_note = f"{transfer_note}\n{authorization_note}"
            first_setup = _start_first_install_setup(root)
            self.events.put(
                ("done", (root, first_setup, installed, version, authorization_note))
            )
        except Exception as exc:  # noqa: BLE001 - reported in the window
            logging.exception("installer: install failed")
            self.events.put(("error", str(exc)))

    def _offer_activation_transfer(self, code: str) -> tuple[bool, str]:
        """Offer the desktop's 更换授权 flow; return ``(moved, note)``.

        Phase one is the server's read-only preview: it names the device that
        currently holds the code.  Phase two runs only after the operator has
        confirmed in a dialog, and only it moves the binding.  A cancel or a
        refusal returns ``(False, note)`` and nothing is installed.
        """

        try:
            preview = _transfer_preview(code)
        except Exception as exc:  # noqa: BLE001 - reported in the window
            logging.exception("installer: activation transfer preview failed")
            message = getattr(exc, "message", "") or str(exc)
            return False, (
                "该授权码已绑定到另一台设备，且无法读取其绑定信息（"
                f"{message}）。请稍后再试，或在助手窗口点「激活授权」。"
            )
        if not preview.get("ok"):
            return False, str(
                preview.get("message") or "该授权码无法激活。"
            )
        token = str(preview.get("transfer_token") or "")
        if not preview.get("bound_elsewhere") or not token:
            # The preview does not see a foreign binding, so there is nothing to
            # confirm; report the refusal the customer actually hit.
            return False, "该授权码已绑定到另一台设备，且服务器未提供更换确认。"
        old_id = str(preview.get("bound_equipment_id") or "").strip() or "未知设备"
        if not self._ask_transfer_permission(old_id):
            logging.info("installer: operator cancelled the activation transfer")
            return False, "已取消更换授权，安装未开始。"
        try:
            _transfer_confirm(token)
        except Exception as exc:  # noqa: BLE001 - reported in the window
            logging.exception("installer: activation transfer confirmation failed")
            message = getattr(exc, "message", "") or str(exc)
            return False, (
                f"更换授权失败（{message}）。请重新点击「开始安装 / 更新」再试。"
            )
        logging.info(
            "installer: activation transferred from device %s to this PC", old_id
        )
        return True, f"已将授权从设备 {old_id} 更换到本机。"

    def _request_code_from_operator(self, has_other_install: bool) -> str:
        """Worker-side: run the two customer steps on Tk and return the code.

        Tk widgets may only be touched from their own thread, so the worker parks
        on an event and the drain handler asks the two questions in order.  An
        empty result means the operator cancelled either step.
        """

        event = threading.Event()
        self._code_request_event = event
        self._code_request_answer = ""
        self._code_request_rebind = False
        self._code_request_has_other = bool(has_other_install)
        self.events.put(("code-ask", bool(has_other_install)))
        deadline = time.monotonic() + CODE_REQUEST_TIMEOUT_SECONDS
        answered = False
        while not answered:
            answered = event.wait(0.25)
            if answered:
                break
            if self.closed.is_set():
                # The window is gone: the question can never be answered.
                logging.info("installer: the window closed during the code question")
                self._code_request_event = None
                self._code_request_answer = ""
                self._code_request_rebind = False
                return ""
            if time.monotonic() >= deadline:
                logging.warning("installer: the code question timed out")
                self._code_request_event = None
                return ""
        answer = str(getattr(self, "_code_request_answer", "") or "").strip()
        self._code_request_event = None
        self._code_request_answer = ""
        return answer

    def _await_authorisation(self, root: Path) -> str:
        """Ask for the binding until a code is given; wait, never abort.

        Called from the install thread: the two customer steps run on the Tk
        thread through ``_request_code_from_operator``.  A cancelled question
        only means "not yet" - the window keeps the run alive, the status line
        says ``等待授权完成…``, and after a short pause the steps are asked again.
        An empty result means the window was closed.
        """

        while not self.closed.is_set():
            siblings = _other_installs_on_this_machine(root)
            source = siblings[0] if siblings else None
            if siblings:
                logging.info(
                    "installer: %d other installation(s) on this PC; first=%s (%s)",
                    len(siblings), source[0], source[1] or "?",
                )
            candidate = self._request_code_from_operator(bool(siblings))
            if candidate:
                logging.info(
                    "installer: activation code received (%d characters, rebind=%s)",
                    len(candidate), bool(getattr(self, "_code_request_rebind", False)),
                )
                if source is not None and getattr(self, "_code_request_rebind", False):
                    # Step 1 was accepted: the existing licence moves here.
                    self._rebind_from = str(source[0])
                    logging.info(
                        "installer: binding moves from %s to %s", source[0], root,
                    )
                else:
                    self._rebind_from = ""
                return candidate
            if self.closed.is_set():
                break
            logging.info(
                "installer: no authorisation yet; waiting for it to complete"
            )
            self.events.put(("status", "等待授权完成…"))
            if self.closed.wait(AUTHORIZATION_WAIT_RETRY_SECONDS):
                break
        logging.info("installer: the window closed before authorisation completed")
        return ""

    def _ask_transfer_permission(self, old_id: str) -> bool:
        """Ask on the Tk thread; the worker blocks until the answer arrives."""

        event = threading.Event()
        self._transfer_event = event
        self._transfer_answer = None
        self.events.put(("transfer-ask", old_id))
        # The server keeps the confirmation token valid for 90 seconds, so a
        # longer wait can only end in an expired confirmation; say so instead.
        if not event.wait(TRANSFER_CONFIRMATION_SECONDS + 30.0):
            logging.warning("installer: activation transfer question timed out")
            self._transfer_event = None
            self._transfer_answer = None
            return False
        answer = bool(self._transfer_answer)
        self._transfer_event = None
        self._transfer_answer = None
        return answer

    def _confirm_activation_transfer(self, old_id: str) -> bool:
        """The 更换授权 question, worded exactly as the desktop asks it.

        Runs on the Tk thread from ``_drain_events``; a nested event loop (the
        modal dialog itself) can re-enter the drain, which only ever processes
        other queued progress events, never this question twice.
        """

        try:
            return bool(messagebox.askyesno(
                "更换授权",
                f"该授权码当前绑定设备：{old_id}。\n\n"
                "确认后将解绑该设备并绑定到当前设备。\n"
                "原设备将在下一次授权校验时停止运行。\n\n"
                "确定要更换授权吗？",
                parent=self.root,
            ))
        except Exception:  # noqa: BLE001 - a dialog failure must not hang the worker
            logging.exception("installer: transfer confirmation dialog failed")
            return False

    def _set_progress(self, fraction: float) -> None:
        fraction = max(0.0, min(1.0, fraction))
        self.progress_value = fraction
        self.progress.configure(maximum=PROGRESS_UNITS, value=fraction * PROGRESS_UNITS)
        self._paint_eclipse(fraction)

    def _download_text(self, position: int) -> str:
        """The download line: downloaded / total (+percent) and nothing invented.

        A share always reports its size (the CDN probe or a range request proves
        it), so the operator sees ``45.2/175.4 MB (26%)``; when a location does
        not report one the downloaded figure stands alone rather than
        ``45.2/0.0 MB``, which read like a missing total.
        """

        done = max(0, int(position)) / 1048576
        total = max(0, int(self._total_bytes))
        if total <= 0:
            return f"{self._stage_text} {done:.1f} MB"
        ratio = min(1.0, max(0.0, float(position) / float(total)))
        return (
            f"{self._stage_text} {done:.1f}/{total / 1048576:.1f} MB "
            f"({ratio * 100:.0f}%)"
        )

    def _drain_events(self) -> None:
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "plan":
                    count, total = value
                    # The package is downloaded WHOLE, so the plan's byte figure
                    # is not a real total any more: 0 means "not known yet" and
                    # the share's own ``scale`` report supplies it.
                    self._total_bytes = max(0, int(total))
                    self._stage_text = (
                        "正在下载更新安装包…" if count <= 1
                        else f"正在下载 {count} 个已更新文件…"
                    )
                    self._phase_started = None
                    self._set_progress(0.0)
                    self.status.configure(text=self._stage_text)
                elif kind == "scale":
                    # The parsed share reports its own size: restart the bar on
                    # that and show the total at once, before the first byte.
                    self._total_bytes = max(0, int(value))
                    self._phase_started = None
                    self._set_progress(0.0)
                    self.status.configure(text=self._download_text(0))
                elif kind == "bytes":
                    position = max(0, int(value))
                    now = time.monotonic()
                    if position == 0 or self._phase_started is None:
                        self._phase_started = now
                        self._set_progress(0.0)
                        self.status.configure(text=self._download_text(position))
                        continue
                    total = max(1, int(self._total_bytes))
                    # Real bytes: what the sockets actually delivered, with the
                    # bar reserving the last fifth of the scale for the install.
                    self._set_progress(
                        PROGRESS_DOWNLOAD_SHARE * min(1.0, position / total)
                    )
                    elapsed = max(1e-6, now - self._phase_started)
                    self.status.configure(text=(
                        f"{self._download_text(position)}"
                        f" · {position / 1048576 / elapsed:.1f} MB/s"
                    ))
                elif kind == "stage":
                    self._stage_text = str(value)
                    self.status.configure(text=self._stage_text)
                elif kind == "status":
                    # A plain line in the status row: no dialog, no failure.  It
                    # is how the window says 等待授权完成… while the install
                    # thread waits for the authorisation instead of aborting.
                    self.status.configure(text=str(value))
                elif kind == "transfer-ask":
                    # The worker is blocked on ``_transfer_event``; answer it with
                    # the operator's choice and nothing else.  A question whose
                    # worker already gave up (timeout) is dropped unseen.
                    event = self._transfer_event
                    if event is None:
                        continue
                    self._transfer_answer = self._confirm_activation_transfer(
                        str(value)
                    )
                    event.set()
                elif kind == "code-ask":
                    # The worker is blocked on ``_code_request_event``.  Two
                    # customer steps, in this order: bind the licence to this new
                    # folder, then take the activation code.  An empty answer is
                    # NOT a stop: the worker waits, says 等待授权完成… and asks
                    # again, so the install continues once the code is in place.
                    event = self._code_request_event
                    if event is None:
                        continue
                    entered = ""
                    rebind = False
                    try:
                        verdict = self._confirm_rebind(bool(value))
                        if verdict is not False:
                            entered = self._ask_activation_code()
                        rebind = verdict is True
                    except Exception:  # noqa: BLE001 - never leave the worker parked
                        logging.exception("installer: the code question failed")
                        entered = ""
                    self._code_request_rebind = bool(rebind and entered)
                    self._code_request_answer = entered
                    event.set()
                elif kind == "versions":
                    versions, installed = value
                    self._versions = versions
                    self._installed_version_text = installed
                    self.running = False
                    self.install.state(["!disabled"])
                    self._build_version_panel()
                    logging.info(
                        "installer: %d version(s) offered, installed=%s",
                        len(getattr(versions, "entries", ()) or ()),
                        installed or "none",
                    )
                elif kind == "downloaded":
                    version, archive = value
                    self.running = False
                    self.install.state(["!disabled"])
                    self._set_progress(1.0)
                    self.status.configure(text=f"已保存：{archive}")
                    messagebox.showinfo(
                        "下载完成",
                        f"v{version} 已保存到\n{archive}\n\n没有安装。",
                        parent=self.root,
                    )
                elif kind == "hint":
                    # A plain hint, not a failure: the install has not started.
                    self.running = False
                    self.install.state(["!disabled"])
                    self.status.configure(text=str(value))
                    messagebox.showinfo("提示", str(value), parent=self.root)
                elif kind == "files":
                    # Text only: the bar belongs to the byte stream, and these
                    # phases have none, so they must not move it.  The extraction
                    # phase reports the package bytes it has unpacked, so the
                    # line keeps saying "done/total" instead of a bare counter.
                    phase, done, total, *sizes = value
                    done_bytes = int(sizes[0]) if len(sizes) > 0 else 0
                    total_bytes = int(sizes[1]) if len(sizes) > 1 else 0
                    total = max(1, int(total))
                    label = PROGRESS_LABELS.get(str(phase), "正在处理文件")
                    if total_bytes > 0:
                        ratio = min(1.0, max(0.0, done_bytes / total_bytes))
                        self.status.configure(text=(
                            f"{label} {done_bytes / 1048576:.1f}/"
                            f"{total_bytes / 1048576:.1f} MB "
                            f"({ratio * 100:.0f}%)"
                        ))
                    else:
                        self.status.configure(text=f"{label} {done}/{total}…")
                elif kind == "done":
                    self.running = False
                    self.install.state(["!disabled"])
                    self._set_progress(1.0)
                    root, first_setup, changed, version, authorization_note = value
                    if changed == 0:
                        self.status.configure(text=f"已是最新版本：{version}")
                        messagebox.showinfo(
                            "已是最新",
                            f"当前安装已经是 {version}，无需更新。\n\n{authorization_note}",
                            parent=self.root,
                        )
                    else:
                        self.status.configure(text=f"安装完成：{root}（{version}）")
                        message = (
                            "程序文件已就绪。首次环境安装窗口已打开；完成后可双击安装目录里的“启动助手.bat”启动。"
                            if first_setup
                            else f"更新完成（{version}，{changed} 个文件）。可双击安装目录里的“启动助手.bat”启动。"
                        )
                        rebind_note = self._finish_rebind(root)
                        if rebind_note:
                            message = f"{message}\n\n{rebind_note}"
                        messagebox.showinfo(
                            "完成", f"{message}\n\n{authorization_note}", parent=self.root,
                        )
                elif kind == "error":
                    self.running = False
                    self.install.state(["!disabled"])
                    self.status.configure(text="安装失败")
                    messagebox.showerror("安装失败", str(value), parent=self.root)
        except queue.Empty:
            pass
        self.root.after(50, self._drain_events)

    def _confirm_rebind(self, has_other_install: bool) -> bool | None:
        """First of the two binding steps, worded for the customer.

        ``True`` = bind here, ``False`` = cancel, ``None`` = the question could not
        be shown (the caller then still asks for the code instead of dead-ending).
        No paths, versions or log jargon: this dialog is what a client reads.
        """

        if has_other_install:
            body = "本机已有其他文件夹正在使用。\n\n是否将授权绑定到新的位置？"
        else:
            body = "这个文件夹还没有授权。\n\n是否现在绑定授权到新的位置？"
        try:
            return bool(messagebox.askyesno("绑定授权", body, parent=self.root))
        except Exception:  # noqa: BLE001 - report "could not ask"
            logging.exception("installer: binding confirmation dialog failed")
            return None

    def _finish_rebind(self, root: Path) -> str:
        """Move the activation away from the previous folder after a success.

        Only the ENTITLEMENT document moves (``auth.json`` / ``license.json``): the
        old folder keeps its程序 and its 助手配置, so nothing is destroyed and the
        move is reversible by renaming the file back.
        """

        source = str(getattr(self, "_rebind_from", "") or "")
        if not source:
            return ""
        self._rebind_from = None
        moved: list[str] = []
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        base = Path(source)
        for folder in (base, base / "助手配置"):
            for name in ("auth.json", "license.json"):
                path = folder / name
                try:
                    if not path.is_file():
                        continue
                    target = path.with_name(f"{name}.rebound-{stamp}")
                    path.replace(target)
                    moved.append(str(target))
                except OSError:
                    logging.exception("installer: could not move %s", path)
        if moved:
            logging.info(
                "installer: activation moved from %s (kept as %s); it now lives in %s",
                source, ", ".join(moved), root,
            )
            return "授权已绑定到当前位置。"
        logging.warning(
            "installer: the previous folder %s held no entitlement to move", source,
        )
        return "授权已绑定到当前位置。"

    def run(self) -> None:
        self.root.mainloop()


if __name__ == "__main__":
    _configure_logging()
    InstallerWindow().run()
