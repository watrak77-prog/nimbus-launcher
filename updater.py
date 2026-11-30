"""Self-update from GitHub Releases.

On start the launcher reads latest.json from the newest release of the
repository named in update-source.txt (packed into the exe by build.ps1).
When that version is newer it downloads NimbusLauncher.exe, checks its
SHA-256, renames the running exe out of the way (Windows allows renaming a
running program), puts the new one in its place and starts it.

publish.ps1 makes such a release: bumps VERSION here, builds, uploads the exe
and latest.json with `gh release create`.
"""
import hashlib
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

import core

VERSION = "1.0.17"
FROZEN = getattr(sys, "frozen", False)


def source():
    """owner/repo to update from, or None when this build has no update source."""
    for p in (core.BUNDLE / "update-source.txt", core.APP / "update-source.txt"):
        try:
            s = p.read_text(encoding="utf-8").strip()
            if s and "/" in s:
                return s
        except OSError:
            pass
    return None


def _key(v):
    out = []
    for part in str(v).lstrip("v").split("."):
        num = "".join(ch for ch in part if ch.isdigit())
        out.append(int(num) if num else 0)
    return tuple(out)


def check():
    """The release manifest when a newer version is out, else None (also when offline)."""
    repo = source()
    override = os.environ.get("NIMBUS_UPDATE_MANIFEST")   # for testing an update locally
    if not repo and not override:
        return None
    try:
        url = override or f"https://github.com/{repo}/releases/latest/download/latest.json"
        req = urllib.request.Request(url, headers={"User-Agent": core.UA})
        with urllib.request.urlopen(req, timeout=6) as r:
            manifest = json.loads(r.read().decode("utf-8-sig"))
    except Exception:  # noqa: BLE001
        return None
    if _key(manifest.get("version", "0")) <= _key(VERSION):
        return None
    if not manifest.get("url") or not manifest.get("sha256"):
        return None
    if recently_tried(manifest.get("version")):
        return None
    global _pending_version
    _pending_version = manifest.get("version")
    return manifest


def download(manifest, progress=lambda done, total: None):
    """Downloads the new exe next to the update folder and checks its hash; returns its path."""
    folder = core.DATA / "update"
    folder.mkdir(parents=True, exist_ok=True)
    part = folder / "NimbusLauncher.exe.part"
    req = urllib.request.Request(manifest["url"], headers={"User-Agent": core.UA})
    h = hashlib.sha256()
    with urllib.request.urlopen(req, timeout=30) as r, open(part, "wb") as f:
        total = int(r.headers.get("Content-Length") or manifest.get("size") or 0)
        done = 0
        while True:
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
            h.update(chunk)
            done += len(chunk)
            progress(done, total)
    if h.hexdigest().lower() != str(manifest["sha256"]).lower():
        part.unlink(missing_ok=True)
        raise RuntimeError("the download was damaged (hash mismatch)")
    new = folder / "NimbusLauncher.new.exe"
    new.unlink(missing_ok=True)
    os.replace(part, new)
    return new


def download_linux_deb(manifest, progress=lambda done, total: None):
    """Downloads the latest Linux .deb into ~/Downloads (checks sha256 if provided) and returns its path."""
    url = manifest.get("deb_url")
    if not url:
        repo = source()
        ver = str(manifest.get("version") or "").lstrip("v")
        if not repo or not ver:
            raise RuntimeError("Linux .deb package URL missing from update manifest")
        url = f"https://github.com/{repo}/releases/download/v{ver}/NimbusLauncher.deb"
    dl_dir = Path.home() / "Downloads"
    dl_dir.mkdir(parents=True, exist_ok=True)
    ver = str(manifest.get("version") or "latest").lstrip("v")
    dest = dl_dir / f"NimbusLauncher-{ver}.deb"
    part = dest.with_suffix(".deb.part")
    req = urllib.request.Request(url, headers={"User-Agent": core.UA})
    h = hashlib.sha256()
    with urllib.request.urlopen(req, timeout=30) as r, open(part, "wb") as f:
        total = int(r.headers.get("Content-Length") or manifest.get("deb_size") or 0)
        done = 0
        while True:
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
            h.update(chunk)
            done += len(chunk)
            progress(done, total)
    want_sha = str(manifest.get("deb_sha256") or "").lower()
    if want_sha and h.hexdigest().lower() != want_sha:
        part.unlink(missing_ok=True)
        raise RuntimeError("the Linux package download was damaged (hash mismatch)")
    os.replace(part, dest)
    return dest


def install_and_restart(new_exe):
    """Swaps the running exe for the new one and starts it. Only for the packed exe."""
    if not FROZEN:
        raise RuntimeError("updates only apply to NimbusLauncher.exe")
    exe = Path(sys.executable)
    old = exe.with_name(exe.stem + ".old.exe")
    old.unlink(missing_ok=True)
    os.replace(exe, old)
    try:
        os.replace(new_exe, exe)
    except OSError:
        os.replace(old, exe)   # put the working one back
        raise
    # The new exe must unpack itself fresh: without this it inherits PyInstaller's
    # variables, runs the OLD files from this process's temp folder, and this
    # process then fails to delete that folder ("Failed to remove temporary directory").
    skip = ("_MEI", "_PYI", "PYTHONHOME", "PYTHONPATH", "PYTHONUSERBASE", "PYTHONSTARTUP", "TCL_LIBRARY", "TK_LIBRARY")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(skip)}
    meipass = str(core.BUNDLE).lower()
    for pk in list(env):
        if pk.upper() == "PATH":
            parts = [p for p in env[pk].split(os.pathsep) if p and meipass not in p.lower() and "_mei" not in p.lower()]
            env[pk] = os.pathsep.join(parts)
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    _remember_attempt(new_version=None)
    subprocess.Popen([str(exe)], cwd=str(exe.parent), env=env, close_fds=True,
                     creationflags=0x00000008 | 0x00000200)   # DETACHED_PROCESS | NEW_PROCESS_GROUP
    os._exit(0)


_ATTEMPT = core.DATA / "update" / "last-attempt.json"


def _remember_attempt(new_version):
    try:
        _ATTEMPT.parent.mkdir(parents=True, exist_ok=True)
        _ATTEMPT.write_text(json.dumps({"version": new_version or _pending_version, "at": __import__("time").time()}),
                            encoding="utf-8")
    except OSError:
        pass


_pending_version = None


def recently_tried(version):
    """True when this exact version was installed a moment ago: never loop on an update that did not stick."""
    try:
        d = json.loads(_ATTEMPT.read_text(encoding="utf-8"))
        return d.get("version") == version and __import__("time").time() - float(d.get("at", 0)) < 180
    except (OSError, ValueError):
        return False


def cleanup():
    """Removes the previous exe left behind by an update (it may still be closing, so retry a while)."""
    if not FROZEN:
        return
    old = Path(sys.executable).with_name(Path(sys.executable).stem + ".old.exe")
    if not old.exists():
        return

    def work():
        import time
        for _ in range(60):
            try:
                old.unlink(missing_ok=True)
                return
            except OSError:
                time.sleep(1)
    import threading
    threading.Thread(target=work, daemon=True).start()
