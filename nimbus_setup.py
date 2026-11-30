"""NimbusSetup.exe: installs Nimbus Launcher as a Windows app (see installer.py).

The launcher exe is packed inside (payload/NimbusLauncher.exe). The same window
(ui/setup.html) is also used by the launcher for --uninstall.
"""
import os
import subprocess
import sys
import threading
from pathlib import Path

import webview

import installer

BUNDLE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


def payload_version():
    try:
        return (BUNDLE / "payload" / "version.txt").read_text(encoding="utf-8").strip()
    except OSError:
        return "?"


class SetupApi:
    """Calls from ui/setup.html. mode is "install" (NimbusSetup.exe) or "uninstall" (the launcher)."""

    def __init__(self, mode, version):
        self._mode = mode
        self._version = version
        self._window = None

    def _progress(self, pct, text):
        try:
            self._window.evaluate_js(f"onProgress({int(pct)}, {text!r})")
        except Exception:  # noqa: BLE001
            pass

    def info(self):
        return {"mode": self._mode, "version": self._version, "installed": installer.installed_version(),
                "dir": str(installer.install_dir())}

    def running(self):
        return bool(installer.launcher_running())

    def close_launcher(self):
        installer.close_launcher()
        return True

    def install(self, opts):
        try:
            installer.install(BUNDLE / "payload" / installer.EXE_NAME, self._version,
                              desktop=bool(opts.get("desktop")), start_menu=bool(opts.get("start_menu")),
                              progress=self._progress)
            return {"ok": True}
        except RuntimeError as e:
            return {"ok": False, "error": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": "Could not install: " + str(e)}

    def uninstall(self, opts):
        try:
            installer.uninstall(bool(opts.get("data")), progress=self._progress)
            return {"ok": True}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": "Could not uninstall: " + str(e)}

    def launch(self):
        exe = installer.installed_exe()
        if exe.exists():
            # A fresh unpack: never let the launcher inherit this process's PyInstaller folder.
            env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("_MEI", "_PYI"))}
            env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
            subprocess.Popen([str(exe)], cwd=str(exe.parent), env=env, close_fds=True,
                             creationflags=0x00000008 | 0x00000200)
        self.quit()

    def minimize(self):
        self._window.minimize()

    def quit(self):
        threading.Timer(0.05, self._window.destroy).start()


def run(mode, version, ui_dir, on_closed=None):
    api = SetupApi(mode, version)
    x, y = installer.centered_position(480, 560)
    window = webview.create_window("Nimbus Launcher Setup" if mode == "install" else "Uninstall Nimbus Launcher",
                                   url=str(ui_dir / "setup.html"), js_api=api, width=480, height=560,
                                   x=x, y=y,
                                   resizable=False, frameless=True, easy_drag=False, background_color="#0d0e12")
    api._window = window
    webview.start(gui="edgechromium")
    if on_closed:
        on_closed()


if __name__ == "__main__":
    run("install", payload_version(), BUNDLE / "ui")
