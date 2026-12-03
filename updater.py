"""Auto-update from her GitHub page (the newest *release* of the repo in config.py).

Packaged app (Rexa.exe): the release needs a .zip asset with the built Rexa folder in it (build.bat makes
Rexa-windows.zip for you). Running from source: the repo's source zip is used instead.

How it applies an update: download -> check the sha256 GitHub gives for the asset -> unpack to a temp folder ->
a tiny .bat waits for Rexa to close, copies the new files over the old ones (your settings live in %APPDATA%,
so they are kept) and starts her again.
"""
from __future__ import annotations

import hashlib
import logging
import re
import shutil
import subprocess
import sys
import threading
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import httpx

from config import GITHUB_REPO, VERSION
from settings import DATA_DIR

log = logging.getLogger("rexa.updater")

FROZEN = bool(getattr(sys, "frozen", False))
APP_DIR = Path(sys.executable).parent if FROZEN else Path(__file__).resolve().parent
WORK = DATA_DIR / "update"
HEADERS = {"Accept": "application/vnd.github+json", "User-Agent": f"RexaDesktop/{VERSION}"}


def parse_version(text) -> tuple:
    nums = [int(n) for n in re.findall(r"\d+", str(text))[:4]]
    return tuple(nums) or (0,)


def is_newer(remote, local=VERSION) -> bool:
    a, b = list(parse_version(remote)), list(parse_version(local))
    n = max(len(a), len(b))
    a += [0] * (n - len(a))
    b += [0] * (n - len(b))
    return a > b


@dataclass
class Update:
    version: str
    tag: str
    notes: str
    url: str
    name: str
    sha256: str = ""
    page: str = ""


def can_self_apply() -> Optional[str]:
    """None if she may overwrite her own files, otherwise the reason she won't."""
    if sys.platform != "win32":
        return "automatic install only works on Windows"
    if not FROZEN and (APP_DIR / ".git").exists():
        return "this looks like a git checkout (pull it yourself so I don't overwrite your work)"
    return None


def check(repo: str = "") -> Optional[Update]:
    """Newest release if it is newer than this version, else None. Raises on network trouble."""
    repo = (repo or GITHUB_REPO).strip().strip("/")
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        raise ValueError(f"the update repo {repo!r} should look like owner/repo")
    r = httpx.get(f"https://api.github.com/repos/{repo}/releases/latest", headers=HEADERS, timeout=15,
                  follow_redirects=True)
    if r.status_code == 404:
        return None  # no release published yet
    r.raise_for_status()
    rel = r.json()
    tag = str(rel.get("tag_name") or "")
    if not tag or not is_newer(tag):
        return None
    url, name, digest = "", "", ""
    if FROZEN:
        zips = [a for a in rel.get("assets", []) if str(a.get("name", "")).lower().endswith(".zip")]
        zips.sort(key=lambda a: ("rexa" not in a["name"].lower(), "win" not in a["name"].lower()))
        if not zips:
            raise ValueError(f"release {tag} has no .zip file attached (build.bat makes Rexa-windows.zip)")
        url, name = zips[0]["browser_download_url"], zips[0]["name"]
        digest = str(zips[0].get("digest") or "").removeprefix("sha256:")
    else:
        url, name = rel.get("zipball_url") or "", f"{repo.replace('/', '-')}-{tag}.zip"
    if not url:
        raise ValueError("the release has nothing to download")
    return Update(version=".".join(map(str, parse_version(tag))), tag=tag, notes=str(rel.get("body") or "")[:600],
                  url=url, name=name, sha256=digest.lower(), page=str(rel.get("html_url") or ""))


def download(upd: Update, progress: Optional[Callable[[int], None]] = None) -> Path:
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True, exist_ok=True)
    dest = WORK / "download.zip"
    h = hashlib.sha256()
    with httpx.stream("GET", upd.url, headers={"User-Agent": HEADERS["User-Agent"]}, timeout=60,
                      follow_redirects=True) as r:
        r.raise_for_status()
        total = int(r.headers.get("content-length") or 0)
        got = 0
        with open(dest, "wb") as f:
            for chunk in r.iter_bytes(65536):
                f.write(chunk)
                h.update(chunk)
                got += len(chunk)
                if progress and total:
                    progress(int(got * 100 / total))
    if upd.sha256 and h.hexdigest() != upd.sha256:
        dest.unlink(missing_ok=True)
        raise ValueError("the download doesn't match the checksum GitHub published, so I threw it away")
    if not zipfile.is_zipfile(dest):
        raise ValueError("the download isn't a valid zip file")
    return dest


def stage(zip_path: Path) -> Path:
    """Unpack safely and return the folder that holds the new program files."""
    out = WORK / "new"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    base = out.resolve()
    with zipfile.ZipFile(zip_path) as z:
        for m in z.infolist():
            target = (out / m.filename).resolve()
            if base != target and base not in target.parents:
                raise ValueError("the update zip has an unsafe path in it, so I refused it")
        z.extractall(out)
    marker = "Rexa.exe" if FROZEN else "rexa.pyw"
    if (out / marker).exists():
        return out
    for p in out.rglob(marker):
        return p.parent
    raise ValueError(f"the update doesn't contain {marker}")


def apply(root: Path) -> None:
    """Start the helper that swaps the files after she quits. The caller must exit right afterwards."""
    reason = can_self_apply()
    if reason:
        raise RuntimeError(reason)
    if FROZEN:
        restart = f'start "" "{APP_DIR / "Rexa.exe"}"'
        wait_name = "Rexa.exe"
    else:
        py = Path(sys.executable)
        pyw = py.with_name("pythonw.exe")
        restart = f'start "" "{pyw if pyw.exists() else py}" "{APP_DIR / "rexa.pyw"}"'
        wait_name = ""
    bat = WORK / "apply_update.bat"
    log_file = DATA_DIR / "update.log"
    lines = [
        "@echo off",
        "setlocal",
        f'set "SRC={root}"',
        f'set "DST={APP_DIR}"',
        "set /a tries=0",
    ]
    if wait_name:
        lines += [
            ":wait",
            f'tasklist /fi "imagename eq {wait_name}" 2>nul | find /i "{wait_name}" >nul',
            "if not errorlevel 1 (",
            "  set /a tries+=1",
            f'  if %tries% gtr 30 taskkill /f /im {wait_name} >nul 2>&1',
            "  ping -n 2 127.0.0.1 >nul",
            "  goto wait",
            ")",
        ]
    else:
        lines.append("ping -n 4 127.0.0.1 >nul")
    lines += [
        'robocopy "%SRC%" "%DST%" /E /R:5 /W:1 /XD .git .github /NFL /NDL /NJH /NJS /NP >nul',
        f'if errorlevel 8 echo update copy failed (robocopy code %errorlevel%) > "{log_file}"',
        restart,
        f'rd /s /q "{WORK}" >nul 2>&1',
    ]
    bat.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
    flags = 0x08000000 | 0x00000008 | 0x00000200  # no window, detached, own process group
    subprocess.Popen(["cmd", "/c", str(bat)], creationflags=flags, close_fds=True)


class AutoUpdater:
    """Runs checks and installs on background threads and reports through plain callbacks."""

    def __init__(self, settings, on_found: Callable, on_note: Callable[[str], None], on_restart: Callable[[], None]):
        self.s = settings
        self.on_found, self.on_note, self.on_restart = on_found, on_note, on_restart
        self.busy = False
        self.pending: Optional[Update] = None

    def check(self, manual: bool = False):
        if self.busy:
            return
        self.busy = True
        threading.Thread(target=self._check, args=(manual,), daemon=True, name="rexa-update-check").start()

    def _check(self, manual: bool):
        try:
            repo = str(self.s["update_repo"] or "").strip() or GITHUB_REPO
            upd = check(repo)
            if upd is None:
                if manual:
                    self.on_note(f"you're on the newest version (v{VERSION}).")
                return
            self.pending = upd
            self.busy = False  # so the app can start the install straight from on_found
            self.on_found(upd)
        except Exception as e:
            log.warning("update check failed: %s", e)
            if manual:
                self.on_note(f"couldn't check for updates: {str(e)[:160]}")
        finally:
            self.busy = False

    def install(self, upd: Optional[Update] = None):
        upd = upd or self.pending
        if upd is None or self.busy:
            return
        self.busy = True
        threading.Thread(target=self._install, args=(upd,), daemon=True, name="rexa-update-install").start()

    def _install(self, upd: Update):
        try:
            reason = can_self_apply()
            if reason:
                self.on_note(f"v{upd.version} is out but I won't install it myself: {reason}. {upd.page}".strip())
                return
            self.on_note(f"downloading update v{upd.version}...")
            root = stage(download(upd))
            self.on_note(f"installing v{upd.version}. i'll restart in a moment.")
            apply(root)
            self.on_restart()
        except Exception as e:
            log.exception("update failed")
            self.on_note(f"the update failed: {str(e)[:200]}")
        finally:
            self.busy = False
