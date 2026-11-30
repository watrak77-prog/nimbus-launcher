#!/usr/bin/env python3
"""Builds Linux Mint / Ubuntu / Debian (.deb) and portable (.tar.gz) packages for Nimbus Launcher.

Zero external packaging tools required: constructs a standards-compliant deb(5) ar archive
(debian-binary + control.tar.gz + data.tar.gz) directly in Python, bundling pure-Python
pywebview dependencies so Linux Mint 21/22 (Ubuntu 22.04/24.04) users get 1-click install
via GDebi or `sudo apt install ./NimbusLauncher.deb` with zero pip/glibc issues.
"""
import hashlib
import inspect
import io
import os
import re
import tarfile
import time
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent
OUT_DEB = ROOT / "NimbusLauncher.deb"
OUT_TAR = ROOT / "NimbusLauncher-linux.tar.gz"
ICON_PNG = ROOT / "nimbus.png"

APP_FILES = ["app.py", "core.py", "updater.py", "update-source.txt"]
SKIP_DIRS = {"__pycache__", ".git", ".pytest_cache"}


def read_version():
    txt = (ROOT / "updater.py").read_text(encoding="utf-8")
    m = re.search(r'VERSION\s*=\s*"([^"]+)"', txt)
    if not m:
        raise RuntimeError("VERSION not found in updater.py")
    return m.group(1)


def ensure_icon_png():
    """Extracts a crisp 256x256 PNG app icon from nimbus.ico for Linux Mint / freedesktop menus."""
    ico = ROOT / "nimbus.ico"
    with Image.open(ico) as im:
        im = im.convert("RGBA")
        if im.size != (256, 256):
            im = im.resize((256, 256), Image.Resampling.LANCZOS)
        im.save(ICON_PNG, format="PNG")
    return ICON_PNG


def collect_vendor_files():
    """Collects pure-Python runtime dependencies of pywebview (Linux uses system GTK3/WebKit2 via GI)."""
    import bottle
    import proxy_tools
    import typing_extensions
    import webview

    files = []  # list of (rel_posix_path, bytes)

    def add_file(src: Path, rel: str):
        files.append((rel.replace("\\", "/"), src.read_bytes()))

    def add_pkg(pkg_init: Path, pkg_name: str, skip_subdirs=()):
        pkg_dir = pkg_init.parent
        for p in sorted(pkg_dir.rglob("*")):
            if not p.is_file():
                continue
            rel_parts = p.relative_to(pkg_dir).parts
            if any(part in SKIP_DIRS or part in skip_subdirs for part in rel_parts):
                continue
            if p.suffix.lower() in (".pyc", ".pyo", ".dll", ".pyd", ".exe", ".so", ".dylib"):
                continue
            add_file(p, f"{pkg_name}/" + "/".join(rel_parts))

    # Skip webview/lib (Windows WebView2/WinForms DLLs) and non-Linux platform backends if desired;
    # keeping pure-.py files is tiny (~350 KB total) and avoids any import issues.
    add_pkg(Path(inspect.getfile(webview)), "webview", skip_subdirs=("lib",))
    add_pkg(Path(inspect.getfile(proxy_tools)), "proxy_tools")
    add_file(Path(inspect.getfile(bottle)), "bottle.py")
    add_file(Path(inspect.getfile(typing_extensions)), "typing_extensions.py")
    return files


def collect_app_payload():
    """Returns list of (rel_path_under_app_dir, bytes, mode)."""
    items = []

    def add_bytes(rel: str, data: bytes, mode: int = 0o644):
        items.append((rel.replace("\\", "/"), data, mode))

    for name in APP_FILES:
        p = ROOT / name
        if p.is_file():
            data = p.read_bytes()
            if p.suffix in (".py", ".txt"):
                data = data.replace(b"\r\n", b"\n")
            add_bytes(name, data, 0o644)

    add_bytes("nimbus.png", ensure_icon_png().read_bytes(), 0o644)

    for folder in ("ui", "nimbus"):
        base = ROOT / folder
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*")):
            if not p.is_file():
                continue
            rel_parts = p.relative_to(base).parts
            if any(part in SKIP_DIRS for part in rel_parts):
                continue
            add_bytes(f"{folder}/" + "/".join(rel_parts), p.read_bytes(), 0o644)

    for rel, data in collect_vendor_files():
        add_bytes("vendor/" + rel, data, 0o644)

    return items


def _add_tar_dir(tf: tarfile.TarFile, path: str, mtime: int):
    ti = tarfile.TarInfo(name=path)
    ti.type = tarfile.DIRTYPE
    ti.mode = 0o755
    ti.uid = 0
    ti.gid = 0
    ti.uname = "root"
    ti.gname = "root"
    ti.mtime = mtime
    tf.addfile(ti)


def _add_tar_file(tf: tarfile.TarFile, path: str, data: bytes, mode: int, mtime: int):
    ti = tarfile.TarInfo(name=path)
    ti.type = tarfile.REGTYPE
    ti.mode = mode
    ti.size = len(data)
    ti.uid = 0
    ti.gid = 0
    ti.uname = "root"
    ti.gname = "root"
    ti.mtime = mtime
    tf.addfile(ti, io.BytesIO(data))


def _ensure_parent_dirs(tf: tarfile.TarFile, rel_path: str, seen_dirs: set, mtime: int):
    parts = rel_path.strip("/").split("/")[:-1]
    cur = "."
    if cur not in seen_dirs:
        _add_tar_dir(tf, "./", mtime)
        seen_dirs.add(cur)
    for part in parts:
        if not part or part == ".":
            continue
        cur = f"{cur}/{part}"
        if cur not in seen_dirs:
            _add_tar_dir(tf, cur + "/", mtime)
            seen_dirs.add(cur)


def _ar_entry(name: str, data: bytes, mtime: int) -> bytes:
    header = (
        f"{name:<16}"
        f"{mtime:<12}"
        f"{0:<6}"
        f"{0:<6}"
        f"{'100644':<8}"
        f"{len(data):<10}"
        "`\n"
    ).encode("ascii")
    assert len(header) == 60, f"bad ar header len {len(header)}"
    pad = b"\n" if (len(data) % 2 == 1) else b""
    return header + data + pad


def build_deb(version: str, payload: list, mtime: int):
    launcher_sh = (
        "#!/bin/sh\n"
        "set -e\n"
        'APP_DIR="/usr/share/nimbus-launcher"\n'
        'export PYTHONPATH="$APP_DIR/vendor${PYTHONPATH:+:$PYTHONPATH}"\n'
        'export WEBKIT_DISABLE_DMABUF_RENDERER="${WEBKIT_DISABLE_DMABUF_RENDERER:-1}"\n'
        'exec python3 "$APP_DIR/app.py" "$@"\n'
    ).encode("utf-8")

    desktop_entry = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Version=1.0\n"
        "Name=Nimbus Client\n"
        "GenericName=Minecraft Launcher\n"
        "Comment=The best non-premium Minecraft Fabric client & launcher\n"
        "Exec=/usr/bin/nimbus-launcher %U\n"
        "Icon=nimbus-launcher\n"
        "Terminal=false\n"
        "Categories=Game;\n"
        "Keywords=minecraft;fabric;nimbus;launcher;pvp;\n"
        "StartupNotify=true\n"
    ).encode("utf-8")

    icon_bytes = ICON_PNG.read_bytes()

    # Build data.tar.gz and collect md5sums + installed size
    data_files = []  # (path_no_leading_slash, bytes, mode)
    data_files.append(("usr/bin/nimbus-launcher", launcher_sh, 0o755))
    data_files.append(("usr/share/applications/nimbus-launcher.desktop", desktop_entry, 0o644))
    data_files.append(("usr/share/icons/hicolor/256x256/apps/nimbus-launcher.png", icon_bytes, 0o644))
    for rel, raw, mode in payload:
        data_files.append((f"usr/share/nimbus-launcher/{rel}", raw, mode))

    data_buf = io.BytesIO()
    seen_dirs = set()
    md5_lines = []
    total_bytes = 0
    with tarfile.open(fileobj=data_buf, mode="w:gz", format=tarfile.GNU_FORMAT) as tf:
        for path, raw, mode in sorted(data_files, key=lambda x: x[0]):
            _ensure_parent_dirs(tf, path, seen_dirs, mtime)
            _add_tar_file(tf, "./" + path, raw, mode, mtime)
            md5_lines.append(f"{hashlib.md5(raw).hexdigest()}  {path}")
            total_bytes += len(raw)
    data_tar_gz = data_buf.getvalue()

    installed_kb = max(1, (total_bytes + 1023) // 1024)
    control_txt = (
        f"Package: nimbus-launcher\n"
        f"Version: {version}\n"
        f"Section: games\n"
        f"Priority: optional\n"
        f"Architecture: all\n"
        f"Installed-Size: {installed_kb}\n"
        f"Maintainer: Nimbus Client <nimbus@nimbusclient.world>\n"
        f"Homepage: https://github.com/watrak77-prog/nimbus-launcher\n"
        f"Depends: python3 (>= 3.8), python3-gi, gir1.2-gtk-3.0, gir1.2-webkit2-4.1 | gir1.2-webkit2-4.0, python3-pil, xdg-utils\n"
        f"Recommends: xclip | wl-clipboard\n"
        f"Description: Nimbus Client - Non-Premium Minecraft Fabric Launcher\n"
        f" Free, ultra-fast non-premium Minecraft Fabric client & launcher with 60+\n"
        f" built-in PvP & HUD modules, automatic FPS stack, custom Skins & Capes,\n"
        f" Modrinth Explorer, and Classic Vanilla 1.8.9 support.\n"
        f" Native package for Linux Mint, Ubuntu, Debian, and derivatives.\n"
    ).encode("utf-8")

    postinst_sh = (
        "#!/bin/sh\n"
        "set -e\n"
        "if command -v update-desktop-database >/dev/null 2>&1; then\n"
        "    update-desktop-database -q /usr/share/applications || true\n"
        "fi\n"
        "if command -v gtk-update-icon-cache >/dev/null 2>&1; then\n"
        "    gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor || true\n"
        "fi\n"
        "exit 0\n"
    ).encode("utf-8")

    postrm_sh = postinst_sh
    md5sums_txt = ("\n".join(md5_lines) + "\n").encode("utf-8")

    ctrl_buf = io.BytesIO()
    with tarfile.open(fileobj=ctrl_buf, mode="w:gz", format=tarfile.GNU_FORMAT) as tf:
        _add_tar_dir(tf, "./", mtime)
        _add_tar_file(tf, "./control", control_txt, 0o644, mtime)
        _add_tar_file(tf, "./md5sums", md5sums_txt, 0o644, mtime)
        _add_tar_file(tf, "./postinst", postinst_sh, 0o755, mtime)
        _add_tar_file(tf, "./postrm", postrm_sh, 0o755, mtime)
    control_tar_gz = ctrl_buf.getvalue()

    deb_bytes = (
        b"!<arch>\n"
        + _ar_entry("debian-binary", b"2.0\n", mtime)
        + _ar_entry("control.tar.gz", control_tar_gz, mtime)
        + _ar_entry("data.tar.gz", data_tar_gz, mtime)
    )
    OUT_DEB.write_bytes(deb_bytes)
    return OUT_DEB


def build_portable_tar(version: str, payload: list, mtime: int):
    prefix = "nimbus-launcher-linux"
    run_sh = (
        "#!/bin/sh\n"
        "set -e\n"
        'DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"\n'
        'export PYTHONPATH="$DIR/vendor${PYTHONPATH:+:$PYTHONPATH}"\n'
        'export WEBKIT_DISABLE_DMABUF_RENDERER="${WEBKIT_DISABLE_DMABUF_RENDERER:-1}"\n'
        'exec python3 "$DIR/app.py" "$@"\n'
    ).encode("utf-8")

    install_sh = (
        "#!/bin/sh\n"
        "set -e\n"
        'DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"\n'
        'mkdir -p "$HOME/.local/share/applications" "$HOME/.local/share/icons/hicolor/256x256/apps"\n'
        'cp "$DIR/nimbus.png" "$HOME/.local/share/icons/hicolor/256x256/apps/nimbus-launcher.png"\n'
        'cat > "$HOME/.local/share/applications/nimbus-launcher.desktop" <<EOF\n'
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Version=1.0\n"
        "Name=Nimbus Client\n"
        "GenericName=Minecraft Launcher\n"
        "Comment=The best non-premium Minecraft Fabric client & launcher\n"
        "Exec=\"$DIR/nimbus-launcher\" %U\n"
        "Icon=nimbus-launcher\n"
        "Terminal=false\n"
        "Categories=Game;\n"
        "EOF\n"
        'command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database -q "$HOME/.local/share/applications" || true\n'
        'echo "Nimbus Client menu shortcut installed! Launch from your app menu or run: $DIR/nimbus-launcher"\n'
    ).encode("utf-8")

    readme_txt = (
        f"Nimbus Client {version} (Portable Linux Build)\n"
        "==============================================\n\n"
        "Requirements on Linux Mint / Ubuntu / Debian:\n"
        "  sudo apt install python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1 python3-pil\n"
        "  (on Linux Mint 21 / Ubuntu 22.04 use gir1.2-webkit2-4.0)\n\n"
        "Run directly:\n"
        "  ./nimbus-launcher\n\n"
        "Optional — add to your Start Menu:\n"
        "  ./install-desktop.sh\n"
    ).encode("utf-8")

    seen_dirs = set()
    with tarfile.open(OUT_TAR, mode="w:gz", format=tarfile.GNU_FORMAT) as tf:
        all_items = [
            (f"{prefix}/nimbus-launcher", run_sh, 0o755),
            (f"{prefix}/install-desktop.sh", install_sh, 0o755),
            (f"{prefix}/README-LINUX.txt", readme_txt, 0o644),
        ] + [(f"{prefix}/{rel}", raw, mode) for rel, raw, mode in payload]
        for path, raw, mode in sorted(all_items, key=lambda x: x[0]):
            parts = path.split("/")[:-1]
            cur = ""
            for part in parts:
                cur = f"{cur}/{part}" if cur else part
                if cur not in seen_dirs:
                    _add_tar_dir(tf, cur + "/", mtime)
                    seen_dirs.add(cur)
            _add_tar_file(tf, path, raw, mode, mtime)
    return OUT_TAR


def main():
    version = read_version()
    mtime = int(time.time())
    payload = collect_app_payload()
    deb = build_deb(version, payload, mtime)
    tar = build_portable_tar(version, payload, mtime)
    print(f"Built {deb.name} ({deb.stat().st_size / (1024 * 1024):.2f} MB) for Linux Mint/Ubuntu/Debian ({version})")
    print(f"Built {tar.name} ({tar.stat().st_size / (1024 * 1024):.2f} MB) portable Linux archive ({version})")


if __name__ == "__main__":
    main()
