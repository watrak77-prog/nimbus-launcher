"""Installing Nimbus Launcher as a Windows app, per user (no administrator rights).

- the exe goes to %LOCALAPPDATA%\\Programs\\Nimbus Launcher
- shortcuts in the Start menu (and on the desktop, if wanted)
- an entry in Settings > Apps whose Uninstall runs `NimbusLauncher.exe --uninstall`

Used by nimbus_setup.py (the installer) and by the launcher itself, which keeps
the version shown in Settings > Apps current after it updates, and does the
uninstalling.
"""
import ctypes
import os
import shutil
import subprocess
import sys
import time
import winreg
from pathlib import Path

APP_NAME = "Nimbus Launcher"
EXE_NAME = "NimbusLauncher.exe"
PUBLISHER = "Nimbus Client"
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\NimbusLauncher"
NO_WINDOW = 0x08000000


def install_dir():
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Programs" / APP_NAME


def centered_position(width, height):
    """Position a pywebview window in the center of the primary display."""
    try:
        user32 = ctypes.windll.user32
        screen_width = user32.GetSystemMetrics(0)
        screen_height = user32.GetSystemMetrics(1)
        return max(0, (screen_width - width) // 2), max(0, (screen_height - height) // 2)
    except Exception:  # noqa: BLE001
        return None, None


def installed_exe():
    return install_dir() / EXE_NAME


def _known_folder(csidl):
    buf = ctypes.create_unicode_buffer(260)
    if ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf) == 0:
        return Path(buf.value)
    return None


def start_menu_shortcut():
    base = _known_folder(0x0002) or Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    return base / (APP_NAME + ".lnk")


def desktop_shortcut():
    base = _known_folder(0x0010) or Path.home() / "Desktop"   # CSIDL_DESKTOPDIRECTORY (follows OneDrive)
    return base / (APP_NAME + ".lnk")


def make_shortcut(lnk, target):
    """A .lnk through the Windows Script Host, which every Windows has."""
    lnk.parent.mkdir(parents=True, exist_ok=True)
    q = lambda s: "'" + str(s).replace("'", "''") + "'"   # noqa: E731
    script = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut({q(lnk)});"
              f"$s.TargetPath={q(target)};$s.WorkingDirectory={q(Path(target).parent)};"
              f"$s.IconLocation={q(str(target) + ',0')};$s.Description={q(APP_NAME)};$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                   check=True, capture_output=True, creationflags=NO_WINDOW, timeout=30)


def installed_version():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as k:
            return winreg.QueryValueEx(k, "DisplayVersion")[0]
    except OSError:
        return None


def launcher_running():
    """Process ids of running NimbusLauncher.exe, except this process."""
    try:
        out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {EXE_NAME}", "/FO", "CSV", "/NH"],
                             capture_output=True, text=True, creationflags=NO_WINDOW, timeout=10).stdout
    except Exception:  # noqa: BLE001
        return []
    pids = []
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) > 1 and parts[0].lower() == EXE_NAME.lower() and parts[1].isdigit():
            if int(parts[1]) != os.getpid():
                pids.append(int(parts[1]))
    return pids


def close_launcher():
    for pid in launcher_running():
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, creationflags=NO_WINDOW)
    time.sleep(1)


def register(version, exe):
    """The Settings > Apps entry (per user)."""
    exe = Path(exe)
    size_kb = int(exe.stat().st_size / 1024) if exe.exists() else 0
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as k:
        for name, value in (("DisplayName", APP_NAME), ("DisplayVersion", version), ("Publisher", PUBLISHER),
                            ("DisplayIcon", f"{exe},0"), ("InstallLocation", str(exe.parent)),
                            ("UninstallString", f'"{exe}" --uninstall'),
                            ("QuietUninstallString", f'"{exe}" --uninstall'),
                            ("URLInfoAbout", "https://github.com/watrak77-prog/nimbus-launcher")):
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)
        winreg.SetValueEx(k, "EstimatedSize", 0, winreg.REG_DWORD, size_kb)
        winreg.SetValueEx(k, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(k, "NoRepair", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(k, "InstallDate", 0, winreg.REG_SZ, time.strftime("%Y%m%d"))


def refresh_version(version):
    """Called by the launcher on start: after a self-update Settings > Apps shows the new version."""
    try:
        if not getattr(sys, "frozen", False):
            return
        exe = Path(sys.executable)
        if exe.parent.resolve() != install_dir().resolve() or installed_version() == version:
            return
        register(version, exe)
    except Exception:  # noqa: BLE001
        pass


def install(payload, version, desktop=True, start_menu=True, progress=lambda pct, text: None):
    """Copies the launcher in, makes the shortcuts and the Apps entry. Returns the installed exe."""
    progress(5, "Preparing...")
    if launcher_running():
        raise RuntimeError("running")
    target = install_dir()
    target.mkdir(parents=True, exist_ok=True)
    exe = target / EXE_NAME
    part = target / (EXE_NAME + ".part")
    total = os.path.getsize(payload)
    done = 0
    with open(payload, "rb") as src, open(part, "wb") as dst:
        while True:
            chunk = src.read(1 << 20)
            if not chunk:
                break
            dst.write(chunk)
            done += len(chunk)
            progress(5 + int(75 * done / max(1, total)), "Copying Nimbus Launcher...")
    for _ in range(20):
        try:
            os.replace(part, exe)
            break
        except PermissionError:
            time.sleep(0.25)
    else:
        raise RuntimeError("Could not replace the old Nimbus Launcher. Close it and try again.")
    for leftover in ("NimbusLauncher.old.exe",):
        try:
            (target / leftover).unlink(missing_ok=True)
        except OSError:
            pass
    progress(85, "Adding shortcuts...")
    if start_menu:
        make_shortcut(start_menu_shortcut(), exe)
    else:
        start_menu_shortcut().unlink(missing_ok=True)
    if desktop:
        make_shortcut(desktop_shortcut(), exe)
    progress(95, "Registering the app...")
    register(version, exe)
    progress(100, "Done")
    return exe


def uninstall(delete_data=False, progress=lambda pct, text: None):
    progress(10, "Closing Nimbus Launcher...")
    close_launcher()
    progress(30, "Removing shortcuts...")
    for lnk in (start_menu_shortcut(), desktop_shortcut()):
        try:
            lnk.unlink(missing_ok=True)
        except OSError:
            pass
    progress(50, "Removing the app...")
    for _ in range(20):
        try:
            if install_dir().exists():
                shutil.rmtree(install_dir())
            break
        except OSError:
            time.sleep(0.25)
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY)
    except OSError:
        pass
    if delete_data:
        progress(75, "Deleting game data...")
        shutil.rmtree(Path.home() / ".nimbusclient", ignore_errors=True)
    progress(100, "Done")


def delete_after_exit(path):
    """This uninstaller runs from a temp copy; Windows deletes that copy a few seconds after it exits."""
    subprocess.Popen(f'cmd /c ping 127.0.0.1 -n 7 >nul & del /f /q "{path}"', shell=True,
                     creationflags=NO_WINDOW | 0x00000008, close_fds=True)
