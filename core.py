#!/usr/bin/env python3
"""Nimbus Launcher core - offline Minecraft launching, Fabric, Nimbus and mod management.

Shared with the old Offline Launcher; this copy is what NimbusLauncher.exe runs.

Czyta wersje, biblioteki, assety i ustawienia z %APPDATA%\\.minecraft,
ale NIGDY tam nie zapisuje. Wszystko, co trzeba zapisac (pobrane pliki,
folder gry, swiaty, logi), laduje w data\\ obok tego pliku.
"""
import hashlib
import json
import os
import platform
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")
OS_NAME = "windows" if IS_WIN else ("osx" if IS_MAC else "linux")

FROZEN = getattr(sys, "frozen", False)
APP = Path(sys.executable).parent if FROZEN else Path(__file__).resolve().parent
BUNDLE = Path(getattr(sys, "_MEIPASS", APP))   # files packed into the exe
NIMBUS_HOME = Path.home() / ".nimbusclient"   # Nimbus's own folder, like .lunarclient
DATA = NIMBUS_HOME / "launcher"               # runtimes, libraries, assets, versions
GAME = DATA / "game"
NIMBUS_DIR = BUNDLE / "nimbus"                # nimbus-<mc>-*.jar builds shipped with the launcher
FABRIC_META = "https://meta.fabricmc.net/v2/versions/loader/"
FABRIC_API_META = "https://maven.fabricmc.net/net/fabricmc/fabric-api/fabric-api/maven-metadata.xml"
CONFIG = DATA / "launcher.json"
if IS_WIN:
    MC = (Path(os.environ.get("APPDATA", "")) / ".minecraft").resolve()
    MS_RUNTIME = (Path(os.environ.get("LOCALAPPDATA", ""))
                  / "Packages/Microsoft.4297127D64EC6_8wekyb3d8bbwe/LocalCache/Local/runtime")
elif IS_MAC:
    MC = (Path.home() / "Library/Application Support/minecraft").resolve()
    MS_RUNTIME = MC / "runtime"
else:
    MC = (Path.home() / ".minecraft").resolve()
    MS_RUNTIME = MC / "runtime"

MANIFEST_URL = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
JAVA_ALL_URL = ("https://launchermeta.mojang.com/v1/products/java-runtime/"
                "2ec0cc96c44e5a76b9c8b7c39df7210883d12871/all.json")
LIB_URL = "https://libraries.minecraft.net/"
RES_URL = "https://resources.download.minecraft.net/"
UA = "NimbusLauncher/1.0"
MODRINTH = "https://api.modrinth.com/v2"
FABRIC_API_PROJECT = "P7dR8mSH"

FEATURES = {
    "is_demo_user": False, "has_custom_resolution": False,
    "has_quick_plays_support": False, "is_quick_play_singleplayer": False,
    "is_quick_play_multiplayer": False, "is_quick_play_realms": False,
}

# Pliki z glownego folderu .minecraft, ktorych nie kopiujemy (launcher, logi, smieci).
SKIP_ROOT = re.compile(
    r"^(launcher_.*|.*\.log|.*\.lock|hs_err.*|replay_pid.*|.*\.corrupted|.*\.bak\d*|"
    r"optionsLC.*|clientId_v2\.txt|updateLog.*|treatment_tags\.json|software_index\.json|"
    r"version_index\.json|updateSourceCache\.json|servers\d+\.dat|.*_old|.*\.zip)$",
    re.IGNORECASE)
OPTION_FILES = ["options.txt", "optionsof.txt", "optionsshaders.txt"]

DEFAULT_CFG = {
    "username": "Gracz", "version": "", "ram": 4096, "jvm_args": "",
    "snapshots": False, "remote": True, "sync_options": True, "close_on_start": False,
    "imported": False, "pinned_servers": [], "profiles": [],
    "resolution": "default", "gc_preset": "default",
}


# ---------------------------------------------------------------- bezpieczenstwo

def w(p):
    """Zwraca sciezke do zapisu; rzuca blad, jesli lezy w .minecraft."""
    p = Path(os.path.abspath(p))
    for q in (p, p.resolve()):
        if q == MC or MC in q.parents:
            raise PermissionError(f"Zapis do .minecraft zablokowany: {q}")
    return p


def in_mc(p):
    p = Path(p).resolve()
    return p == MC or MC in p.parents


# ---------------------------------------------------------------- pliki i siec

def http_get(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def download(url, dest, sha1=None, size=None):
    dest = w(dest)
    if dest.is_file() and (size is None or dest.stat().st_size == size):
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + f".{threading.get_ident()}.part")
    last = None
    for _ in range(3):
        try:
            data = http_get(url)
            if sha1 and hashlib.sha1(data).hexdigest() != sha1:
                raise IOError("zla suma sha1")
            tmp.write_bytes(data)
            os.replace(tmp, dest)
            return dest
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1)
    raise IOError(f"Nie udalo sie pobrac {url}: {last}")


def find_existing(rel, bases, size=None):
    for base in bases:
        p = Path(base) / rel
        if p.is_file() and (size is None or p.stat().st_size == size):
            return p
    return None


def link_or_copy(src, dest):
    """Hardlink (zero miejsca, plik w .minecraft sie nie zmienia) albo kopia."""
    dest = w(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()
    try:
        os.link(src, dest)
    except FileExistsError:
        pass
    except OSError:
        shutil.copy2(src, dest)


def copy_tree(src, dest, link_ext=(), ignore=()):
    """Kopiuje drzewo; pliki z rozszerzeniem z link_ext sa hardlinkowane."""
    n = 0
    for root, dirs, files in os.walk(src):
        rel = Path(root).relative_to(src)
        for f in files:
            if f in ignore:
                continue
            s = Path(root) / f
            d = w(Path(dest) / rel / f)
            try:
                if s.suffix.lower() in link_ext:
                    link_or_copy(s, d)
                else:
                    d.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(s, d)
                n += 1
            except OSError:
                pass
    return n


def read_json(p):
    return json.loads(Path(p).read_text(encoding="utf-8-sig"))


# ---------------------------------------------------------------- server status

_SRV_CACHE = {}
_STATUS_CACHE = {}


def _resolve_srv(host):
    """Resolves _minecraft._tcp.<host> SRV record, returning (target, port) or None."""
    now = time.time()
    hit = _SRV_CACHE.get(host)
    if hit is not None and now - hit[1] < 600:
        return hit[0]
    if not IS_WIN:
        try:
            dig = shutil.which("dig")
            if dig:
                r = subprocess.run([dig, "+short", "SRV", f"_minecraft._tcp.{host}"],
                                   capture_output=True, text=True, timeout=3)
                cands = []
                for ln in (r.stdout or "").splitlines():
                    parts = ln.split()
                    if len(parts) >= 4 and parts[0].isdigit() and parts[2].isdigit():
                        cands.append((int(parts[0]), parts[3].rstrip("."), int(parts[2])))
                if cands:
                    cands.sort(key=lambda x: x[0])
                    res = (cands[0][1], cands[0][2])
                    _SRV_CACHE[host] = (res, now)
                    return res
        except Exception:  # noqa: BLE001
            pass
        _SRV_CACHE[host] = (None, now)
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class DNS_SRV_DATAW(ctypes.Structure):
            _fields_ = [("pNameTarget", wintypes.LPWSTR), ("wPriority", wintypes.WORD),
                        ("wWeight", wintypes.WORD), ("wPort", wintypes.WORD), ("Pad", wintypes.WORD)]

        class DNS_RECORDW(ctypes.Structure):
            _fields_ = [("pNext", ctypes.c_void_p), ("pName", wintypes.LPWSTR), ("wType", wintypes.WORD),
                        ("wDataLength", wintypes.WORD), ("Flags", wintypes.DWORD), ("dwTtl", wintypes.DWORD),
                        ("dwReserved", wintypes.DWORD), ("SRV", DNS_SRV_DATAW)]

        dnsapi = ctypes.windll.dnsapi
        dnsapi.DnsQuery_W.argtypes = [wintypes.LPCWSTR, wintypes.WORD, wintypes.DWORD,
                                      ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
        dnsapi.DnsQuery_W.restype = ctypes.c_long
        dnsapi.DnsRecordListFree.argtypes = [ctypes.c_void_p, ctypes.c_int]
        ptr = ctypes.c_void_p()
        if dnsapi.DnsQuery_W(f"_minecraft._tcp.{host}", 33, 0, None, ctypes.byref(ptr), None) != 0 or not ptr.value:
            _SRV_CACHE[host] = (None, now)
            return None
        try:
            best = None
            cur = ptr.value
            while cur:
                rec = ctypes.cast(cur, ctypes.POINTER(DNS_RECORDW)).contents
                if rec.wType == 33 and rec.SRV.pNameTarget and rec.SRV.wPort:
                    cand = (rec.SRV.wPriority, rec.SRV.pNameTarget.rstrip("."), int(rec.SRV.wPort))
                    if best is None or cand[0] < best[0]:
                        best = cand
                cur = rec.pNext
            res = (best[1], best[2]) if best else None
            _SRV_CACHE[host] = (res, now)
            return res
        finally:
            dnsapi.DnsRecordListFree(ptr, 1)
    except Exception:  # noqa: BLE001
        return None


def server_status(address, timeout=2.5, force=False):
    """Players and ping from a server-list ping, or None (offline, or skipped while the proxy is on for every server)."""
    import socket
    import struct
    if get_proxy().get("always"):
        return None   # never reveal the real address while everything should go through the proxy
    key = address.strip().lower()
    now = time.time()
    if not force:
        hit = _STATUS_CACHE.get(key)
        if hit and now - hit[1] < 60:
            return hit[0]
    raw = address.strip()
    has_port = raw.count(":") == 1
    host, _, port = raw.rpartition(":") if has_port else (raw, "", "")
    host = host or raw
    port = int(port) if port.isdigit() else 25565
    if not has_port:
        srv = _resolve_srv(host)
        if srv:
            host, port = srv

    def varint(n):
        out = b""
        n &= 0xFFFFFFFF
        while True:
            b = n & 0x7F
            n >>= 7
            out += bytes([b | (0x80 if n else 0)])
            if not n:
                return out

    def packet(body):
        return varint(len(body)) + body

    def read_varint(s):
        n = shift = 0
        while True:
            b = s.recv(1)
            if not b:
                raise OSError("closed")
            n |= (b[0] & 0x7F) << shift
            shift += 7
            if not b[0] & 0x80:
                return n

    try:
        start = time.time()
        with socket.create_connection((host, port), timeout=timeout) as s:
            s.settimeout(timeout)
            h = host.encode()
            s.sendall(packet(b"\x00" + varint(774) + varint(len(h)) + h + struct.pack(">H", port) + varint(1)))
            s.sendall(packet(b"\x00"))
            read_varint(s)
            read_varint(s)
            n = read_varint(s)
            data = b""
            while len(data) < n:
                chunk = s.recv(n - len(data))
                if not chunk:
                    break
                data += chunk
        ms = int((time.time() - start) * 1000)
        info = json.loads(data.decode("utf-8", "replace"))
        players = info.get("players") or {}
        res = {"online": True, "players": int(players.get("online", 0)), "max": int(players.get("max", 0)), "ms": ms}
    except Exception:  # noqa: BLE001
        res = {"online": False}
    _STATUS_CACHE[key] = (res, time.time())
    return res


def server_statuses(addresses, force=False):
    """Pings multiple servers concurrently and returns {address: status}."""
    if get_proxy().get("always"):
        return {a: None for a in addresses}
    unique = list(dict.fromkeys(a for a in addresses if a))[:24]
    if not unique:
        return {}
    with ThreadPoolExecutor(max_workers=min(8, len(unique))) as ex:
        results = list(ex.map(lambda ip: server_status(ip, timeout=2.5, force=force), unique))
    return dict(zip(unique, results))


# ---------------------------------------------------------------- screenshots

SHOTS = NIMBUS_HOME / "game" / "screenshots"
THUMBS = DATA / "thumbs"


def _shot(name):
    """A screenshot path, refusing anything outside the screenshots folder."""
    p = (SHOTS / name).resolve()
    if p.parent != SHOTS.resolve() or not p.is_file():
        raise FileNotFoundError(name)
    return p


def _data_url(path, mime):
    import base64
    return f"data:{mime};base64," + base64.b64encode(Path(path).read_bytes()).decode()


def _make_thumb(p, st):
    thumb = THUMBS / f"{p.stem}-{int(st.st_mtime)}.jpg"
    if not thumb.is_file():
        try:
            from PIL import Image
            with Image.open(p) as im:
                im = im.convert("RGB")
                im.thumbnail((480, 270))
                im.save(w(thumb), "JPEG", quality=82)
        except Exception:  # noqa: BLE001
            return ""
    return _data_url(thumb, "image/jpeg")


def screenshot_list(limit=240):
    """Newest first: name, time, size and a small JPEG thumbnail (cached by file time)."""
    out = []
    if not SHOTS.is_dir():
        return out
    THUMBS.mkdir(parents=True, exist_ok=True)
    files = sorted((p for p in SHOTS.iterdir() if p.suffix.lower() in (".png", ".jpg", ".jpeg")),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    for p in files[:max(1, int(limit))]:
        st = p.stat()
        out.append({"name": p.name, "time": st.st_mtime, "size": st.st_size, "thumb": _make_thumb(p, st)})
    return out


def screenshots_preview():
    """Fast Home preview: total screenshot count + only the newest thumbnail."""
    if not SHOTS.is_dir():
        return {"count": 0, "thumb": ""}
    files = [p for p in SHOTS.iterdir() if p.suffix.lower() in (".png", ".jpg", ".jpeg")]
    if not files:
        return {"count": 0, "thumb": ""}
    THUMBS.mkdir(parents=True, exist_ok=True)
    newest = max(files, key=lambda p: p.stat().st_mtime)
    return {"count": len(files), "thumb": _make_thumb(newest, newest.stat())}


def screenshot_full(name):
    return _data_url(_shot(name), "image/png")


def screenshot_copy(name):
    """Puts the image itself on the clipboard (pastes into Discord, Paint and so on)."""
    p = _shot(name)
    if IS_WIN:
        ps = ("Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
              "$img=[System.Drawing.Image]::FromFile($env:NIMBUS_SHOT);"
              "[System.Windows.Forms.Clipboard]::SetImage($img);$img.Dispose()")
        env = dict(os.environ, NIMBUS_SHOT=str(p))
        r = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", ps], env=env,
                           capture_output=True, timeout=20, creationflags=0x08000000)
        return r.returncode == 0
    if shutil.which("wl-copy") and os.environ.get("WAYLAND_DISPLAY"):
        with open(p, "rb") as f:
            r = subprocess.run(["wl-copy", "--type", "image/png"], stdin=f, capture_output=True, timeout=10)
        if r.returncode == 0:
            return True
    if shutil.which("xclip"):
        r = subprocess.run(["xclip", "-selection", "clipboard", "-t", "image/png", "-i", str(p)],
                           capture_output=True, timeout=10)
        return r.returncode == 0
    return False


def screenshot_delete(name):
    """Sends the file to Trash / Recycle Bin, so a wrong click can be undone."""
    p = _shot(name)
    if not IS_WIN:
        if shutil.which("gio"):
            r = subprocess.run(["gio", "trash", str(p)], capture_output=True, timeout=10)
            if r.returncode == 0 and not p.exists():
                return True
        p.unlink(missing_ok=True)
        return not p.exists()
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", ctypes.c_uint), ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]
    op = SHFILEOPSTRUCTW()
    op.wFunc = 3                       # FO_DELETE
    op.pFrom = str(p) + "\0"
    op.fFlags = 0x0040 | 0x0010 | 0x0004 | 0x0400   # ALLOWUNDO | NOCONFIRMATION | SILENT | NOERRORUI
    return ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) == 0 and not p.exists()


# ---------------------------------------------------------------- skin avatar (reads Nimbus SkinManager)

SKINS_DIR = NIMBUS_HOME / "game" / "config" / "nimbus" / "skins"
_AVATAR_CACHE = {}


def _skin_head_data_url(png_path):
    """Extracts the 8x8 face + hat overlay from a Minecraft skin PNG and returns a crisp 48x48 data URL."""
    import base64
    from io import BytesIO
    from PIL import Image
    p = Path(png_path)
    st = p.stat()
    key = (str(p), int(st.st_mtime), st.st_size)
    hit = _AVATAR_CACHE.get(key)
    if hit:
        return hit
    with Image.open(p) as im:
        im = im.convert("RGBA")
        w, h = im.size
        if w < 64 or h < 32:
            return ""
        s = max(1, w // 64)
        head = im.crop((8 * s, 8 * s, 16 * s, 16 * s)).copy()
        hat = im.crop((40 * s, 8 * s, 48 * s, 16 * s))
        # Composite hat overlay only if it has transparency (some old skins fill unused areas with solid black)
        alphas = [px[3] for px in hat.getdata()]
        if any(a > 0 for a in alphas) and not all(a == 255 for a in alphas):
            head.alpha_composite(hat)
        head = head.resize((48, 48), Image.Resampling.NEAREST)
        buf = BytesIO()
        head.save(buf, format="PNG")
        url = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
        _AVATAR_CACHE[key] = url
        return url


def player_avatar(username=""):
    """Returns {'url': ..., 'source': ...} preferring the skin chosen in Nimbus SkinManager."""
    uname = str(username or "").strip()
    try:
        skins_cfg = read_json(CLIENT_SETTINGS).get("modules", {}).get("skins", {}).get("settings", {})
    except Exception:  # noqa: BLE001
        skins_cfg = {}
    src = str(skins_cfg.get("source") or "Account")
    if src == "File":
        fn = str(skins_cfg.get("file") or "").strip()
        if fn:
            p = (SKINS_DIR / fn).resolve()
            if p.parent == SKINS_DIR.resolve() and p.is_file():
                try:
                    data = _skin_head_data_url(p)
                    if data:
                        return {"url": data, "source": "file"}
                except Exception:  # noqa: BLE001
                    pass
    if src == "Player":
        pname = str(skins_cfg.get("player") or "").strip()
        if pname:
            safe = re.sub(r"[^a-z0-9_]", "_", pname.lower())
            p = SKINS_DIR / "players" / f"{safe}.png"
            if p.is_file():
                try:
                    data = _skin_head_data_url(p)
                    if data:
                        return {"url": data, "source": "player"}
                except Exception:  # noqa: BLE001
                    pass
            return {"url": f"https://mc-heads.net/avatar/{urllib.parse.quote(pname)}/48", "source": "player"}
    if uname:
        safe = re.sub(r"[^a-z0-9_]", "_", uname.lower())
        p = SKINS_DIR / "players" / f"{safe}.png"
        if p.is_file():
            try:
                data = _skin_head_data_url(p)
                if data:
                    return {"url": data, "source": "account"}
            except Exception:  # noqa: BLE001
                pass
        return {"url": f"https://mc-heads.net/avatar/{urllib.parse.quote(uname)}/48", "source": "account"}
    return {"url": "", "source": "none"}


def get_skin_config(username=""):
    """Reads Nimbus SkinManager config and lists custom PNGs in config/nimbus/skins."""
    try:
        s = read_json(CLIENT_SETTINGS).get("modules", {}).get("skins", {}).get("settings", {})
    except Exception:  # noqa: BLE001
        s = {}
    files = []
    if SKINS_DIR.is_dir():
        files = sorted((p.name for p in SKINS_DIR.iterdir()
                        if p.is_file() and p.suffix.lower() == ".png"), key=str.lower)
    return {
        "source": str(s.get("source") or "Account"),
        "player": str(s.get("player") or ""),
        "file": str(s.get("file") or ""),
        "model": str(s.get("model") or "Auto"),
        "files": files,
        "avatar": player_avatar(username),
    }


def _fetch_player_skin_png(pname):
    """Downloads a premium player's skin PNG into SKINS_DIR/players/<name>.png; returns (real_name, slim_str) or None."""
    import base64
    pname = str(pname or "").strip()
    if not pname:
        return None
    real = pname
    slim = "classic"
    png_bytes = None
    try:
        prof = json.loads(http_get(f"https://api.mojang.com/users/profiles/minecraft/{urllib.parse.quote(pname)}", timeout=8))
        uid = prof.get("id")
        real = prof.get("name") or pname
        if uid:
            sess = json.loads(http_get(f"https://sessionserver.mojang.com/session/minecraft/profile/{uid}", timeout=8))
            for prop in sess.get("properties") or []:
                if prop.get("name") == "textures" and prop.get("value"):
                    tex = json.loads(base64.b64decode(prop["value"]).decode("utf-8", "replace")).get("textures") or {}
                    sk = tex.get("SKIN") or {}
                    url = str(sk.get("url") or "").replace("http://", "https://")
                    if (sk.get("metadata") or {}).get("model") == "slim":
                        slim = "slim"
                    if url:
                        png_bytes = http_get(url, timeout=10)
                    break
    except Exception:  # noqa: BLE001
        pass
    if not png_bytes:
        try:
            png_bytes = http_get(f"https://minotar.net/skin/{urllib.parse.quote(pname)}", timeout=8)
        except Exception:  # noqa: BLE001
            return None
    safe = re.sub(r"[^a-z0-9_]", "_", real.lower())
    dest = w(SKINS_DIR / "players" / f"{safe}.png")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(png_bytes)
    _AVATAR_CACHE.clear()
    return real, slim


def set_skin_config(source, player="", filename="", model="Auto", username=""):
    """Updates Nimbus SkinManager settings in client.json and pre-downloads player skin if needed."""
    src = source if source in ("Account", "Player", "File") else "Account"
    mdl = model if model in ("Auto", "Classic", "Slim") else "Auto"
    pname = str(player or "").strip()[:16]
    fname = Path(str(filename or "")).name if filename else ""
    player_model = None
    if src == "Player" and pname:
        fetched = _fetch_player_skin_png(pname)
        if fetched:
            pname, player_model = fetched
    try:
        data = read_json(CLIENT_SETTINGS)
    except Exception:  # noqa: BLE001
        data = {"version": 2, "modules": {}}
    mod = data.setdefault("modules", {}).setdefault("skins", {"enabled": True, "settings": {}})
    s = mod.setdefault("settings", {})
    s["source"] = src
    s["model"] = mdl
    if src == "Player":
        s["player"] = pname
        if player_model:
            s["player_model"] = player_model
    elif src == "File" and fname:
        s["file"] = fname
    CLIENT_SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    tmp = CLIENT_SETTINGS.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, CLIENT_SETTINGS)
    _AVATAR_CACHE.clear()
    return get_skin_config(username)


def import_skin_png(src_path, username=""):
    """Validates a 64x64 or 64x32 skin PNG, copies it into SKINS_DIR, and activates it."""
    from PIL import Image
    src = Path(src_path)
    if not src.is_file() or src.suffix.lower() != ".png":
        raise ValueError("Please pick a valid .png skin file.")
    with Image.open(src) as im:
        iw, ih = im.size
        if iw != 64 or ih not in (64, 32):
            raise ValueError(f"Skin must be 64x64 or 64x32 pixels (got {iw}x{ih}).")
    SKINS_DIR.mkdir(parents=True, exist_ok=True)
    name = re.sub(r'[<>:"/\\|?*]', "_", src.name).strip()
    dest = w(SKINS_DIR / name)
    if src.resolve() != dest.resolve():
        shutil.copy2(src, dest)
    _AVATAR_CACHE.clear()
    return set_skin_config("File", filename=name, username=username)


# ---------------------------------------------------------------- crash analyzer

def analyze_crash(exit_code, started_at=0):
    """Finds the newest crash report or extracts the failure reason from gra.log."""
    report_dirs = [NIMBUS_HOME / "game" / "crash-reports", DATA / "game" / "crash-reports"]
    van_root = NIMBUS_HOME / "vanilla"
    if van_root.is_dir():
        report_dirs += [d / "crash-reports" for d in van_root.iterdir() if d.is_dir()]
    cands = []
    for rdir in report_dirs:
        if rdir.is_dir():
            cands += [p for p in rdir.iterdir() if p.is_file() and p.suffix.lower() == ".txt"
                      and p.stat().st_mtime >= max(0, float(started_at) - 5)]
    report_path = max(cands, key=lambda p: p.stat().st_mtime) if cands else None

    summary = f"Minecraft exited unexpectedly (code {exit_code})."
    snippet = ""
    if report_path:
        try:
            txt = report_path.read_text(encoding="utf-8", errors="replace")
            desc = re.search(r"Description:\s*(.+)", txt)
            exc = re.search(r"^([A-Za-z0-9_.$]+(?:Exception|Error|Throwable)[^\r\n]*)", txt, re.M)
            if desc and exc:
                summary = f"{desc.group(1).strip()} — {exc.group(1).strip()}"
            elif desc:
                summary = desc.group(1).strip()
            elif exc:
                summary = exc.group(1).strip()
            snippet = "\n".join(txt.splitlines()[:45])
        except OSError:
            pass

    if not snippet:
        log_path = DATA / "logs" / "gra.log"
        try:
            raw = log_path.read_text(encoding="utf-8", errors="replace")
            # Strip log4j XML wrappers into plain lines
            if "<log4j:" in raw:
                ev = re.compile(r'<log4j:Event[^>]*level="(\w+)"[^>]*>\s*<log4j:Message><!\[CDATA\[(.*?)\]\]></log4j:Message>', re.S)
                lines = [f"[{m.group(1)}] {m.group(2).strip()}" for m in ev.finditer(raw)]
            else:
                lines = [ln.rstrip() for ln in raw.splitlines() if ln.strip()]
            # Look for clear causes
            joined = "\n".join(lines[-80:])
            for pat, label in (
                (r"Incompatible mods found!.*", None),
                (r"OutOfMemoryError.*", "Out of memory — try allocating more RAM in Settings."),
                (r"MixinApplyError[^\r\n]*", None),
                (r"EXCEPTION_ACCESS_VIOLATION.*", "Native graphics/driver crash (EXCEPTION_ACCESS_VIOLATION)."),
                (r"(?:FATAL|ERROR)\][^:\n]*:?[^\n]{6,}", None),
            ):
                m = re.search(pat, joined)
                if m:
                    summary = label or m.group(0).strip()[:220]
                    break
            snippet = "\n".join(lines[-45:])
        except OSError:
            snippet = "(No log output available.)"

    return {
        "code": int(exit_code),
        "summary": summary[:260],
        "report_path": str(report_path) if report_path else "",
        "snippet": snippet[:12000],
    }


# ---------------------------------------------------------------- proxy (shared with the in-game PROXY tab)

CLIENT_SETTINGS = NIMBUS_HOME / "game" / "config" / "nimbus" / "client.json"
PROXY_KEYS = {"always": False, "type": "SOCKS5", "host": "", "port": "1080", "user": "", "pass": ""}


def get_proxy():
    """The proxy the game uses, read from the game's own client.json."""
    out = dict(PROXY_KEYS)
    try:
        s = read_json(CLIENT_SETTINGS)["modules"]["proxy"]["settings"]
        for k in PROXY_KEYS:
            if k in s and s[k] is not None:
                out[k] = s[k]
    except Exception:  # noqa: BLE001
        pass
    out["ready"] = bool(str(out["host"]).strip()) and str(out["port"]).isdigit() and 0 < int(out["port"]) < 65536
    return out


def test_proxy():
    import base64
    import socket
    import struct
    import time
    p = get_proxy()
    if not p["ready"]:
        return "Fill in the host and port first."
    start = time.time()
    try:
        with socket.create_connection((p["host"].strip(), int(p["port"])), timeout=6) as s:
            s.settimeout(6)

            def need(n):
                b = b""
                while len(b) < n:
                    d = s.recv(n - len(b))
                    if not d:
                        raise OSError("the proxy closed the connection")
                    b += d
                return b
            host, port = b"one.one.one.one", 80
            user, pw = p["user"].encode(), p["pass"].encode()
            if p["type"] == "SOCKS5":
                s.sendall(b"\x05\x02\x00\x02" if user else b"\x05\x01\x00")
                _, m = need(2)
                if m == 2:
                    if not user:
                        return "Failed: the proxy needs a username and password."
                    s.sendall(bytes([1, len(user)]) + user + bytes([len(pw)]) + pw)
                    if need(2)[1] != 0:
                        return "Failed: wrong proxy username or password."
                elif m != 0:
                    return "Failed: the proxy refused every login method."
                s.sendall(b"\x05\x01\x00\x03" + bytes([len(host)]) + host + struct.pack(">H", port))
                r = need(4)
                if r[1] != 0:
                    return f"Failed: the proxy refused (code {r[1]})."
            elif p["type"] == "SOCKS4":
                s.sendall(b"\x04\x01" + struct.pack(">H", port) + b"\x00\x00\x00\x01" + user + b"\x00" + host + b"\x00")
                if need(8)[1] != 0x5A:
                    return "Failed: the SOCKS4 proxy refused."
            else:
                req = f"CONNECT {host.decode()}:{port} HTTP/1.1\r\nHost: {host.decode()}:{port}\r\n"
                if user:
                    req += "Proxy-Authorization: Basic " + base64.b64encode(user + b":" + pw).decode() + "\r\n"
                s.sendall((req + "\r\n").encode())
                head = b""
                while b"\r\n\r\n" not in head:
                    head += need(1)
                status = head.split(b"\r\n", 1)[0].decode("latin-1")
                if " 200" not in status:
                    return "Failed: the proxy said " + status
        return f"Works - tunnel open in {int((time.time() - start) * 1000)} ms."
    except socket.gaierror:
        return "Proxy host not found."
    except socket.timeout:
        return "No answer from the proxy (timed out)."
    except ConnectionRefusedError:
        return "Nothing is listening on that host and port."
    except OSError as e:
        return f"Failed: {e}."


def set_proxy(values):
    """Writes the proxy into client.json, keeping everything else the game stored there."""
    try:
        data = read_json(CLIENT_SETTINGS)
    except Exception:  # noqa: BLE001
        data = {"version": 2, "modules": {}}
    mod = data.setdefault("modules", {}).setdefault("proxy", {"enabled": True, "settings": {}})
    s = mod.setdefault("settings", {})
    for k, default in PROXY_KEYS.items():
        if k in values:
            v = values[k]
            s[k] = bool(v) if isinstance(default, bool) else str(v).strip()[:80]
    if s.get("type") not in ("SOCKS5", "SOCKS4", "HTTP"):
        s["type"] = "SOCKS5"
    if not str(s.get("port", "")).isdigit():
        s["port"] = "1080"
    CLIENT_SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    tmp = CLIENT_SETTINGS.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, CLIENT_SETTINGS)
    return get_proxy()


# ---------------------------------------------------------------- reguly i konto

def rules_ok(rules, features=None):
    if not rules:
        return True
    mach = platform.machine().lower()
    is_arm = mach in ("arm64", "aarch64")
    allow = False
    for r in rules:
        ok = True
        o = r.get("os") or {}
        if "name" in o and o["name"] != OS_NAME:
            ok = False
        if "arch" in o:
            want = o["arch"].lower()
            if is_arm and want not in ("arm64", "aarch64"):
                ok = False
            elif not is_arm and want not in ("x86_64", "amd64", "x64"):
                ok = False
        if "version" in o and not re.search(o["version"], platform.version()):
            ok = False
        for k, v in (r.get("features") or {}).items():
            if (features or FEATURES).get(k, False) != v:
                ok = False
        if ok:
            allow = r.get("action") == "allow"
    return allow


def offline_uuid(name):
    h = bytearray(hashlib.md5(("OfflinePlayer:" + name).encode("utf-8")).digest())
    h[6] = (h[6] & 0x0F) | 0x30
    h[8] = (h[8] & 0x3F) | 0x80
    return h.hex()


def maven_path(name):
    parts = name.split(":")
    g, a, v = parts[:3]
    cls = parts[3] if len(parts) > 3 else None
    ext = "jar"
    if "@" in v:
        v, ext = v.split("@", 1)
    if cls and "@" in cls:
        cls, ext = cls.split("@", 1)
    fn = f"{a}-{v}" + (f"-{cls}" if cls else "") + f".{ext}"
    return f"{g.replace('.', '/')}/{a}/{v}/{fn}"


# ---------------------------------------------------------------- wersje

def load_manifest(log=None):
    cache = DATA / "version_manifest_v2.json"
    try:
        data = http_get(MANIFEST_URL, timeout=15)
        w(cache).parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(data)
        return json.loads(data)
    except Exception as e:  # noqa: BLE001
        if log:
            log(f"Offline ({e}), using the saved version list.")
        for p in (cache, MC / "versions" / "version_manifest_v2.json"):
            if p.is_file():
                return read_json(p)
    return {"latest": {}, "versions": []}


def local_versions():
    out = {}
    for base in (MC / "versions", DATA / "versions"):
        if not base.is_dir():
            continue
        for d in base.iterdir():
            j = d / f"{d.name}.json"
            if j.is_file():
                try:
                    v = read_json(j)
                    out[d.name] = {"id": d.name, "type": v.get("type", "release"),
                                   "releaseTime": v.get("releaseTime", ""), "installed": True}
                except Exception:  # noqa: BLE001
                    pass
    return out


_NIMBUS_JARS_CACHE = None


def nimbus_jars():
    """{minecraft version: jar} for every Nimbus build next to the launcher."""
    global _NIMBUS_JARS_CACHE
    if _NIMBUS_JARS_CACHE is not None:
        return dict(_NIMBUS_JARS_CACHE)
    out = {}
    if NIMBUS_DIR.is_dir():
        for jar in sorted(NIMBUS_DIR.glob("nimbus-*.jar")):
            m = re.search(r"\+mc(.+)\.jar$", jar.name)
            if m:
                out[m.group(1)] = jar
    _NIMBUS_JARS_CACHE = out
    return dict(out)


def version_list(manifest, snapshots, remote):
    nimbus = [{"id": "nimbus:" + mc, "type": "nimbus", "releaseTime": "", "installed": True,
               "label": f"Nimbus Client {mc}"} for mc in sorted(nimbus_jars(), key=_mc_key, reverse=True)]
    others = _version_list(manifest, snapshots, remote)
    # Keep classic Vanilla 1.8.9 prominently featured right after Nimbus Client.
    classic_189 = next((v for v in others if v["id"] == "1.8.9"), None)
    if classic_189:
        others = [v for v in others if v["id"] != "1.8.9"]
        classic_189 = dict(classic_189, classic=True, label="Minecraft 1.8.9 (Vanilla)")
    else:
        inst = any((base / "1.8.9" / "1.8.9.json").is_file() for base in (DATA / "versions", MC / "versions"))
        classic_189 = {"id": "1.8.9", "type": "release", "releaseTime": "2015-12-09T08:24:23+00:00",
                       "installed": inst, "classic": True, "label": "Minecraft 1.8.9 (Vanilla)"}
    return nimbus + [classic_189] + others


def _mc_key(v):
    return [int(x) if x.isdigit() else 0 for x in re.split(r"[.\-]", v)]


def _version_list(manifest, snapshots, remote):
    vers = local_versions()
    if remote:
        for v in manifest.get("versions", []):
            if v["id"] not in vers:
                vers[v["id"]] = {"id": v["id"], "type": v["type"],
                                 "releaseTime": v.get("releaseTime", ""), "installed": False}
    shown = [v for v in vers.values()
             if v["type"] == "release" or (snapshots and v["type"] != "release")]
    shown.sort(key=lambda v: v["releaseTime"], reverse=True)
    return shown


def get_version_json(vid, manifest):
    for base in (DATA / "versions", MC / "versions"):
        p = base / vid / f"{vid}.json"
        if p.is_file():
            return read_json(p)
    entry = next((v for v in manifest.get("versions", []) if v["id"] == vid), None)
    if not entry:
        raise RuntimeError(f"Unknown version {vid}")
    p = download(entry["url"], DATA / "versions" / vid / f"{vid}.json", entry.get("sha1"))
    return read_json(p)


def resolve_version(vid, manifest):
    chain = [get_version_json(vid, manifest)]
    while chain[-1].get("inheritsFrom"):
        chain.append(get_version_json(chain[-1]["inheritsFrom"], manifest))
    merged = {}
    for v in reversed(chain):  # od bazowej do pochodnej
        for k, val in v.items():
            if k == "libraries":
                merged["libraries"] = list(val) + merged.get("libraries", [])
            elif k == "arguments":
                a = merged.setdefault("arguments", {})
                for kk in ("game", "jvm"):
                    a[kk] = a.get(kk, []) + list(val.get(kk, []))
            else:
                merged[k] = val
    merged["id"] = vid
    merged["_jar_id"] = next((v["id"] for v in chain
                              if "client" in (v.get("downloads") or {})), chain[-1]["id"])
    return merged


# ---------------------------------------------------------------- przygotowanie

class Launcher:
    def __init__(self, log, progress):
        self.log = log
        self.progress = progress

    def _pool(self, fn, items, label):
        items = list(items)
        if not items:
            return []
        done = [0]
        lock = threading.Lock()

        def run(x):
            r = fn(x)
            with lock:
                done[0] += 1
                if done[0] % 25 == 0 or done[0] == len(items):
                    self.progress(done[0], len(items), label)
            return r

        with ThreadPoolExecutor(16) as ex:
            return list(ex.map(run, items))

    def libraries(self, ver):
        cp_jobs, nat_jobs, seen = [], [], set()
        for lib in ver.get("libraries", []):
            if not rules_ok(lib.get("rules")):
                continue
            name = lib["name"]
            parts = name.split(":")
            dl = lib.get("downloads") or {}
            base_url = (lib.get("url") or LIB_URL).rstrip("/") + "/"
            nat = (lib.get("natives") or {}).get(OS_NAME)
            if nat:
                cls = nat.replace("${arch}", "64")
                info = (dl.get("classifiers") or {}).get(cls)
                if info:
                    nat_jobs.append((info["path"], info["url"], info.get("sha1"), info.get("size"),
                                     (lib.get("extract") or {}).get("exclude", [])))
                else:
                    rel = maven_path(name + ":" + cls)
                    nat_jobs.append((rel, base_url + rel, None, None,
                                     (lib.get("extract") or {}).get("exclude", [])))
            key = ":".join(parts[:2] + parts[3:])
            if key in seen:
                continue
            art = dl.get("artifact")
            if art and art.get("path"):
                seen.add(key)
                cp_jobs.append((art["path"], art.get("url"), art.get("sha1"), art.get("size")))
            elif not dl:
                seen.add(key)
                rel = maven_path(name)
                cp_jobs.append((rel, base_url + rel, None, None))

        def fetch(job):
            rel, url, sha1, size = job[:4]
            p = find_existing(rel, [DATA / "libraries", MC / "libraries"], size)
            if p:
                return p
            if not url:
                raise RuntimeError(f"Brak biblioteki {rel}")
            return download(url, DATA / "libraries" / rel, sha1, size)

        cp = self._pool(fetch, cp_jobs, "libraries")
        natives = [(p, job[4]) for p, job in zip(self._pool(fetch, nat_jobs, "natives"), nat_jobs)]
        return cp, natives

    def extract_natives(self, natives, ndir):
        ndir = w(ndir)
        shutil.rmtree(ndir, ignore_errors=True)
        ndir.mkdir(parents=True, exist_ok=True)
        for jar, exclude in natives:
            with zipfile.ZipFile(jar) as z:
                for n in z.namelist():
                    if n.endswith("/") or n.startswith("META-INF") or any(n.startswith(e) for e in exclude):
                        continue
                    t = w(ndir / n)
                    t.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        t.write_bytes(z.read(n))
                    except OSError:
                        pass

    def assets(self, ver):
        own = DATA / "assets"
        ai = ver.get("assetIndex")
        if not ai:
            return own, ver.get("assets", "legacy"), own
        rel = f"indexes/{ai['id']}.json"
        idx = w(own / rel)
        if not (idx.is_file() and idx.stat().st_size == ai.get("size", idx.stat().st_size)):
            src = find_existing(rel, [MC / "assets"], ai.get("size"))
            if src:
                idx.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, idx)
            else:
                download(ai["url"], idx, ai.get("sha1"))
        index = read_json(idx)
        objs = index.get("objects", {})
        todo = {}
        for name, o in objs.items():
            h = o["hash"]
            orel = f"objects/{h[:2]}/{h}"
            d = own / orel
            if h not in todo and not (d.is_file() and d.stat().st_size == o["size"]):
                todo[h] = (orel, h, o["size"])
        todo = list(todo.values())
        if todo:
            self.log(f"Assets: {len(todo)} files to fetch")

        def fetch(job):
            orel, h, size = job
            m = MC / "assets" / orel
            if m.is_file() and m.stat().st_size == size:
                link_or_copy(m, own / orel)
            else:
                download(RES_URL + f"{h[:2]}/{h}", own / orel, h, size)

        self._pool(fetch, todo, "assets")
        game_assets = own
        if index.get("virtual") or index.get("map_to_resources"):
            game_assets = own / "virtual" / ai["id"] if index.get("virtual") else GAME / "resources"
            for name, o in objs.items():
                t = w(game_assets / name)
                if not t.is_file():
                    t.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(own / f"objects/{o['hash'][:2]}/{o['hash']}", t)
        return own, ai["id"], game_assets

    def client_jar(self, ver):
        jid = ver["_jar_id"]
        client = (ver.get("downloads") or {}).get("client")
        rel = f"{jid}/{jid}.jar"
        if not client:
            p = find_existing(rel, [DATA / "versions", MC / "versions"])
            if not p:
                raise RuntimeError(f"Brak pliku {rel}")
            return p
        return (find_existing(rel, [DATA / "versions", MC / "versions"], client.get("size"))
                or download(client["url"], DATA / "versions" / rel, client.get("sha1"), client.get("size")))

    def logging_arg(self, ver):
        lg = ((ver.get("logging") or {}).get("client")) or None
        if not lg:
            return None
        f = lg["file"]
        rel = f"log_configs/{f['id']}"
        p = (find_existing(rel, [DATA / "assets", MC / "assets"], f.get("size"))
             or download(f["url"], DATA / "assets" / rel, f.get("sha1"), f.get("size")))
        return lg["argument"].replace("${path}", str(p))

    # ------------------------------------------------------------ java

    @staticmethod
    def _java_plat():
        if IS_WIN:
            return "windows-x64", "bin/javaw.exe"
        if IS_MAC:
            arm = platform.machine().lower() in ("arm64", "aarch64")
            return ("mac-os-arm64" if arm else "mac-os"), "jre.bundle/Contents/Home/bin/java"
        return "linux", "bin/java"

    def java(self, ver):
        jv = ver.get("javaVersion") or {"component": "jre-legacy", "majorVersion": 8}
        comp, major = jv.get("component", "jre-legacy"), jv.get("majorVersion", 8)
        plat, jbin = self._java_plat()
        own = DATA / "runtime" / comp / plat / comp
        if (own / ".ok").is_file() and (own / jbin).is_file():
            return own / jbin, major
        for base in (MS_RUNTIME, MC / "runtime"):
            exe = base / comp / plat / comp / jbin
            if exe.is_file():
                return exe, major
        try:
            self.log(f"Downloading Java {major} ({comp})...")
            return self.download_runtime(comp, own), major
        except Exception as e:  # noqa: BLE001
            self.log(f"Java download failed: {e}; looking for an installed one")
        exe = self.system_java(major)
        if exe:
            return exe, major
        raise RuntimeError(f"No Java {major} found")

    def download_runtime(self, comp, root):
        plat, jbin = self._java_plat()
        allj = json.loads(http_get(JAVA_ALL_URL))
        entries = (allj.get(plat) or {}).get(comp)
        if not entries:
            raise RuntimeError(f"Mojang has no {comp} runtime for {plat}")
        man = json.loads(http_get(entries[0]["manifest"]["url"]))
        files = []
        links = []
        for path, f in man["files"].items():
            ft = f.get("type")
            if ft == "directory":
                w(root / path).mkdir(parents=True, exist_ok=True)
            elif ft == "file":
                raw = f["downloads"]["raw"]
                files.append((path, raw["url"], raw["sha1"], raw["size"], bool(f.get("executable"))))
            elif ft == "link" and f.get("target"):
                links.append((path, f["target"]))

        def fetch_java(j):
            p = download(j[1], root / j[0], j[2], j[3])
            if not IS_WIN and (j[4] or j[0].startswith("bin/") or j[0].endswith("jspawnhelper")):
                try:
                    os.chmod(p, 0o755)
                except OSError:
                    pass
            return p

        self._pool(fetch_java, files, "java")
        if not IS_WIN:
            for path, target in links:
                dest = w(root / path)
                dest.parent.mkdir(parents=True, exist_ok=True)
                try:
                    if dest.is_symlink() or dest.exists():
                        dest.unlink()
                    os.symlink(target, dest)
                except OSError:
                    pass
            exe = root / jbin
            if exe.is_file():
                try:
                    os.chmod(exe, 0o755)
                except OSError:
                    pass
        w(root / ".ok").write_text("ok")
        return root / jbin

    @staticmethod
    def system_java(major):
        cands = []
        if IS_WIN:
            bases = (MC / "jre", Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Eclipse Adoptium",
                     Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Java")
            jbin = "bin/javaw.exe"
        else:
            bases = (MC / "jre", Path("/usr/lib/jvm"), Path("/usr/local/lib/jvm"))
            jbin = "bin/java"
        for base in bases:
            if base.is_dir():
                cands += [d for d in base.iterdir() if d.is_dir()]
        if os.environ.get("JAVA_HOME"):
            cands.append(Path(os.environ["JAVA_HOME"]))
        for d in cands:
            rel = d / "release"
            exe = d / jbin
            if not (rel.is_file() and exe.is_file()):
                continue
            m = re.search(r'JAVA_VERSION="([^"]+)"', rel.read_text(errors="ignore"))
            if not m:
                continue
            v = m.group(1)
            got = int(v.split(".")[1]) if v.startswith("1.") else int(re.split(r"[.+_-]", v)[0])
            if got == major:
                return exe
        return None

    # ------------------------------------------------------------ start

    def import_from_mc(self, root=True, config=True, packs=True, mods=False, worlds=(), target=None):
        GAME = target or globals()["GAME"]
        GAME.mkdir(parents=True, exist_ok=True)
        if root:
            n = 0
            for f in MC.iterdir():
                if f.is_file() and not SKIP_ROOT.match(f.name):
                    try:
                        shutil.copy2(f, w(GAME / f.name))
                        n += 1
                    except OSError as e:
                        self.log(f"  skipped {f.name}: {e}")
            self.log(f"  settings: {n} files (options.txt, servers.dat, ...)")
        dirs = []
        if config:
            dirs.append(("config", ()))
        if packs:
            dirs += [("resourcepacks", (".zip",)), ("shaderpacks", (".zip",))]
        if mods:
            dirs.append(("mods", ()))
        for d, link_ext in dirs:
            if (MC / d).is_dir():
                self.log(f"  {d}: {copy_tree(MC / d, GAME / d, link_ext)} files")
        for world in worlds:
            self.log(f"  world {world}...")
            n = copy_tree(MC / "saves" / world, GAME / "saves" / world, ignore=("session.lock",))
            self.log(f"  world {world}: {n} files")

    # ------------------------------------------------------------ Nimbus

    def fabric_profile(self, mc):
        """Id of a Fabric loader profile for this Minecraft version, installing one if needed."""
        local = []
        for base in (DATA / "versions", MC / "versions"):
            if base.is_dir():
                local += [d.name for d in base.iterdir() if d.name.startswith("fabric-loader-") and d.name.endswith("-" + mc)
                          and (d / f"{d.name}.json").is_file()]
        if local:
            return max(local, key=lambda n: _mc_key(n[len("fabric-loader-"):-len(mc) - 1]))
        self.log(f"Installing Fabric for {mc}...")
        loaders = json.loads(http_get(FABRIC_META + mc))
        if not loaders:
            raise RuntimeError(f"Fabric does not support {mc} yet")
        pick = next((l for l in loaders if l["loader"].get("stable")), loaders[0])["loader"]["version"]
        pid = f"fabric-loader-{pick}-{mc}"
        download(f"{FABRIC_META}{mc}/{pick}/profile/json", DATA / "versions" / pid / f"{pid}.json")
        return pid

    def fabric_api(self, mc, mods):
        update_fabric_api(mc, mods, self.log)

    def prepare_nimbus(self, mc, mods_dir=None):
        """Fabric + Fabric API + the Nimbus jar for this version.

        Settings, worlds and servers live in one shared ~/.nimbusclient/game for
        every version; each version's (or custom profile's) mods sit in its own
        folder and are handed to Fabric with -Dfabric.addMods, so they never mix.
        """
        jar = nimbus_jars().get(mc)
        if not jar:
            raise RuntimeError(f"No Nimbus build for {mc}")
        inst = NIMBUS_HOME / "game"
        mods = w(Path(mods_dir) if mods_dir else (NIMBUS_HOME / "mods" / mc))
        mods.mkdir(parents=True, exist_ok=True)
        for old in mods.glob("nimbus-*.jar"):
            if old.name != jar.name:
                old.unlink()
        dest = mods / jar.name
        if not dest.is_file() or dest.stat().st_size != jar.stat().st_size or dest.stat().st_mtime < jar.stat().st_mtime:
            shutil.copy2(jar, w(dest))
        self.fabric_api(mc, mods)
        return self.fabric_profile(mc), inst, mods

    def launch(self, cfg, manifest):
        vid = cfg["version"]
        name = cfg["username"].strip() or "Gracz"
        DATA.mkdir(parents=True, exist_ok=True)
        GAME = globals()["GAME"]
        first = not cfg.get("imported") and not GAME.exists()
        extra_jvm = []
        profile_ram = 0
        legacy_vanilla = False
        if vid.startswith("profile:"):
            pid = vid.split(":", 1)[1]
            prof = next((p for p in cfg.get("profiles", []) if p.get("id") == pid), None)
            if not prof:
                raise RuntimeError(f"Profile '{pid}' not found")
            mc_version = prof["mc"]
            profile_ram = int(prof.get("ram") or 0)
            target_dir = nimbus_mods_dir(vid)
            vid, GAME, mods_dir = self.prepare_nimbus(mc_version, mods_dir=target_dir)
            self.log(f"Checking performance mods ({prof.get('name', pid)})...")
            sync_default_mods(mc_version, cfg, self.log, mods_dir=mods_dir)
            first = not (GAME / "options.txt").exists()
            extra_jvm.append(f"-Dfabric.addMods={mods_dir}")
            extra_jvm.append("-Dnimbus.launcher=NimbusLauncher")
        elif vid.startswith("nimbus:"):
            mc_version = vid.split(":", 1)[1]
            vid, GAME, mods_dir = self.prepare_nimbus(mc_version)
            self.log("Checking performance mods...")
            sync_default_mods(mc_version, cfg, self.log, mods_dir=mods_dir)
            first = not (GAME / "options.txt").exists()
            extra_jvm.append(f"-Dfabric.addMods={mods_dir}")
            extra_jvm.append("-Dnimbus.launcher=NimbusLauncher")
        elif _mc_key(vid) < [1, 13]:
            # Isolate legacy Vanilla (e.g. 1.8.9) so modern 1.21+ options.txt / saves never clash with it.
            legacy_vanilla = True
            safe_vid = re.sub(r"[^A-Za-z0-9._-]", "_", vid)
            GAME = w(NIMBUS_HOME / "vanilla" / safe_vid)
            GAME.mkdir(parents=True, exist_ok=True)
            first = False
            srv_dest = GAME / "servers.dat"
            if not srv_dest.is_file():
                for src in (NIMBUS_HOME / "game" / "servers.dat", MC / "servers.dat"):
                    if src.is_file():
                        try:
                            shutil.copy2(src, w(srv_dest))
                        except OSError:
                            pass
                        break
        if first:
            self.log("First launch: importing your settings from .minecraft (read only)...")
            self.import_from_mc(target=GAME)
            cfg["imported"] = True
        GAME.mkdir(parents=True, exist_ok=True)
        # Nimbus keeps its own settings in ~/.nimbusclient after the first import; legacy vanilla stays isolated.
        if cfg.get("sync_options") and not extra_jvm and not legacy_vanilla:
            for f in OPTION_FILES:
                if (MC / f).is_file():
                    shutil.copy2(MC / f, w(GAME / f))
            self.log("Loaded options.txt from .minecraft")

        self.log(f"Preparing {vid}...")
        ver = resolve_version(vid, manifest)
        java, major = self.java(ver)
        self.log(f"Java: {java}")
        cp, natives = self.libraries(ver)
        cp.append(self.client_jar(ver))
        ndir = DATA / "natives" / vid
        self.extract_natives(natives, ndir)
        assets_root, asset_id, game_assets = self.assets(ver)
        log_arg = self.logging_arg(ver)

        res_cfg = str(cfg.get("resolution") or "default").strip().lower()
        res_w, res_h = "854", "480"
        custom_res = False
        m_res = re.fullmatch(r"(\d{3,4})x(\d{3,4})", res_cfg)
        if m_res:
            res_w, res_h = m_res.group(1), m_res.group(2)
            custom_res = True
        launch_features = dict(FEATURES, has_custom_resolution=custom_res)

        u = offline_uuid(name)
        vals = {
            "auth_player_name": name, "version_name": vid, "game_directory": str(GAME),
            "assets_root": str(assets_root), "assets_index_name": asset_id, "auth_uuid": u,
            "auth_access_token": "0", "auth_session": "0", "clientid": "0", "auth_xuid": "0",
            "user_type": "mojang" if "minecraftArguments" in ver else "msa", "version_type": ver.get("type", "release"), "user_properties": "{}",
            "game_assets": str(game_assets), "natives_directory": str(ndir),
            "launcher_name": "OfflineLauncher", "launcher_version": "1.0",
            "classpath": os.pathsep.join(str(p) for p in cp), "classpath_separator": os.pathsep,
            "library_directory": str(DATA / "libraries"),
            "resolution_width": res_w, "resolution_height": res_h,
        }

        def sub(s):
            return re.sub(r"\$\{(\w+)\}", lambda m: vals.get(m.group(1), m.group(0)), s)

        def expand(lst):
            out = []
            for a in lst:
                if isinstance(a, str):
                    out.append(sub(a))
                elif rules_ok(a.get("rules"), features=launch_features):
                    v = a["value"]
                    out += [sub(x) for x in (v if isinstance(v, list) else [v])]
            return out

        ram = profile_ram if profile_ram >= 1024 else int(cfg.get("ram") or 4096)
        jvm = [f"-Xmx{ram}M", f"-Xms{min(ram, 1024)}M"]
        gc = str(cfg.get("gc_preset") or "default").lower()
        if gc == "g1gc":
            jvm += ["-XX:+UseG1GC", "-XX:+ParallelRefProcEnabled", "-XX:MaxGCPauseMillis=50",
                    "-XX:+UnlockExperimentalVMOptions", "-XX:G1NewSizePercent=20",
                    "-XX:G1ReservePercent=20", "-XX:G1HeapRegionSize=16M"]
        elif gc == "zgc":
            if major >= 24:
                jvm += ["-XX:+UseZGC"]
            elif major >= 21:
                jvm += ["-XX:+UseZGC", "-XX:+ZGenerational"]
            else:
                jvm += ["-XX:+UseG1GC"]
        args = ver.get("arguments") or {}
        if "minecraftArguments" in ver:
            jvm += [f"-Djava.library.path={ndir}", "-cp", vals["classpath"]] + expand(args.get("jvm", []))
            game = [sub(x) for x in ver["minecraftArguments"].split()] + expand(args.get("game", []))
        else:
            jvm += expand(args.get("jvm", []))
            game = expand(args.get("game", []))
        if custom_res and "--width" not in game:
            game += ["--width", res_w, "--height", res_h]
        if res_cfg == "fullscreen" and "--fullscreen" not in game:
            game.append("--fullscreen")
        if log_arg:
            jvm.append(log_arg)
        if cfg.pop("proxy_join", False) and extra_jvm:
            extra_jvm.append("-Dnimbus.proxyJoin=true")
            self.log("Joining through your proxy")
        jvm += extra_jvm
        jvm += cfg.get("jvm_args", "").split()
        server = cfg.pop("quick_join", None)
        world = cfg.pop("quick_world", None)
        if server:
            if "minecraftArguments" in ver:   # 1.8-era: --server/--port
                host, _, port = server.partition(":")
                game += ["--server", host, "--port", port or "25565"]
            else:
                game += ["--quickPlayMultiplayer", server]
        elif world and "minecraftArguments" not in ver:
            game += ["--quickPlaySingleplayer", str(world)]
        cmd = [str(java)] + jvm + [ver["mainClass"]] + game

        if len(subprocess.list2cmdline(cmd)) > 30000 and major >= 9:
            af = w(DATA / "args.txt")
            af.write_text("\n".join('"' + a.replace("\\", "\\\\").replace('"', '\\"') + '"'
                                    for a in jvm + [ver["mainClass"]] + game), encoding="utf-8")
            cmd = [str(java), f"@{af}"]

        (DATA / "logs").mkdir(parents=True, exist_ok=True)
        with open(w(DATA / "logs" / "gra.log"), "w", encoding="utf-8", errors="replace") as logf:
            self.log(f"Starting as {name}, {ram} MB RAM")
            proc = subprocess.Popen(cmd, cwd=str(GAME), stdout=logf, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, start_new_session=(not IS_WIN))
        return proc


# ---------------------------------------------------------------- konfiguracja

def load_cfg():
    cfg = dict(DEFAULT_CFG)
    try:
        cfg.update(read_json(CONFIG))
    except Exception:  # noqa: BLE001
        pass
    return cfg


def save_cfg(cfg):
    w(CONFIG).parent.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")



# ---------------------------------------------------------------- mods (Modrinth)

# What Lunar ships on modern versions for performance, installed by default.
PERFORMANCE_MODS = [
    ("sodium", "Sodium", "Modern rendering engine, far higher FPS."),
    ("lithium", "Lithium", "Faster game logic: physics, AI, chunk ticking."),
    ("ferrite-core", "FerriteCore", "Lower memory use."),
    ("entityculling", "EntityCulling", "Skips drawing entities you cannot see."),
    ("moreculling", "MoreCulling", "Skips drawing hidden block faces."),
    ("immediatelyfast", "ImmediatelyFast", "Faster HUD, text and entity rendering."),
]
# Optional extras Lunar also integrates; off until switched on.
EXTRA_MODS = [
    ("betterf3", "BetterF3", "An editable, clearer debug HUD. Press F3 + M to configure the layout."),
    ("iris", "Iris Shaders", "Shader packs (needs Sodium)."),
    ("flashback", "Flashback", "Record and edit replays."),
    ("entitytexturefeatures", "Entity Texture Features", "Emissive and random mob textures from packs."),
    ("modmenu", "Mod Menu", "List of installed mods in the title screen."),
    ("e4mc", "e4mc (Host World)", "Friends join the world you host from anywhere, no router setup."),
]
EXTRAS_ON = {"e4mc", "betterf3"}   # extras switched on unless the player turns them off
STATE_FILE = ".nimbus-mods.json"


def modrinth(path, params=None):
    url = MODRINTH + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    return json.loads(http_get(url, timeout=30))


_ICON_CACHE = None


def mod_icons(keys):
    """Modrinth icon URLs for project slugs or ids, cached in memory and in the launcher folder."""
    global _ICON_CACHE
    cache_file = DATA / "mod-icons.json"
    if _ICON_CACHE is None:
        try:
            _ICON_CACHE = read_json(cache_file)
        except Exception:  # noqa: BLE001
            _ICON_CACHE = {}
    cache = _ICON_CACHE
    missing = [k for k in keys if k and k not in cache]
    if missing:
        try:
            res = json.loads(http_get(MODRINTH + "/projects?" + urllib.parse.urlencode({"ids": json.dumps(missing)}), timeout=8))
            for p in res:
                for k in (p.get("id"), p.get("slug")):
                    if k:
                        cache[k] = p.get("icon_url") or ""
            for k in missing:
                cache.setdefault(k, "")
            w(cache_file).parent.mkdir(parents=True, exist_ok=True)
            w(cache_file).write_text(json.dumps(cache), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass   # offline: generic icons this time
    return {k: cache.get(k, "") for k in keys}


def _state_file(mods_dir):
    mods_dir = Path(mods_dir)
    return mods_dir.parent / f"{mods_dir.name}.nimbus-mods.json"


def mod_state(mods_dir):
    old = Path(mods_dir) / STATE_FILE   # earlier builds kept it inside the folder
    new = _state_file(mods_dir)
    if old.is_file() and not new.is_file():
        try:
            w(new).parent.mkdir(parents=True, exist_ok=True)
            os.replace(old, new)
        except OSError:
            pass
    try:
        return read_json(new)
    except Exception:  # noqa: BLE001
        return {}


def held_mods(mods_dir):
    """Projects switched off because their newest build clashes on this version: {project: version id}."""
    mods_dir = Path(mods_dir)
    try:
        return read_json(mods_dir.parent / f"{mods_dir.name}.nimbus-held.json")
    except Exception:  # noqa: BLE001
        return {}


def save_held_mods(mods_dir, held):
    mods_dir = Path(mods_dir)
    f = w(mods_dir.parent / f"{mods_dir.name}.nimbus-held.json")
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(held, indent=2), encoding="utf-8")


def save_mod_state(mods_dir, state):
    f = w(_state_file(mods_dir))
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(state, indent=2), encoding="utf-8")


def best_version(project, mc, allow_beta=False):
    """Newest Fabric build of a Modrinth project for this Minecraft version, or None."""
    versions = modrinth(f"/project/{project}/version",
                        {"loaders": json.dumps(["fabric"]), "game_versions": json.dumps([mc])})
    if not versions:
        return None
    if allow_beta:
        return versions[0]
    releases = [v for v in versions if v.get("version_type") == "release"]
    return (releases or versions)[0]


def install_mod(project, mc, mods_dir, log=print, _seen=None, _parent=None, allow_beta=False):
    """Installs a project and its required dependencies; returns its state entry or None."""
    _seen = _seen if _seen is not None else set()
    mods_dir = w(Path(mods_dir))
    mods_dir.mkdir(parents=True, exist_ok=True)
    v = best_version(project, mc, allow_beta)
    if v is None:
        log(f"  {project}: no build for {mc}")
        return None
    pid = v["project_id"]
    if pid in _seen or pid == FABRIC_API_PROJECT:
        return None
    _seen.add(pid)
    state = mod_state(mods_dir)
    f = next((x for x in v["files"] if x.get("primary")), v["files"][0])
    current = state.get(pid)
    if current and current.get("version") == v["id"] and (mods_dir / current["file"]).is_file():
        return current
    if current and (mods_dir / current["file"]).is_file():
        (mods_dir / current["file"]).unlink()
    log(f"  downloading {f['filename']}")
    download(f["url"], mods_dir / f["filename"], f.get("hashes", {}).get("sha1"), f.get("size"))
    entry = {"project": project, "file": f["filename"], "version": v["id"], "name": v.get("name", project),
             "version_number": v.get("version_number", "")}
    if _parent:
        entry["dependency_of"] = _parent
    state = mod_state(mods_dir)
    state[pid] = entry
    save_mod_state(mods_dir, state)
    for dep in v.get("dependencies", []):
        if dep.get("dependency_type") == "required" and dep.get("project_id"):
            install_mod(dep["project_id"], mc, mods_dir, log, _seen, pid)
    return entry


_UPDATE_CHECK_CACHE = {}
_LOCAL_MOD_META_CACHE = {}


def check_mod_updates(target, mc=None, force=False):
    """Batch-checks installed Modrinth mods for updates via POST /v2/version_files/update."""
    game_mc = mc or target
    cache_key = f"{target}|{game_mc}"
    now = time.time()
    if not force:
        hit = _UPDATE_CHECK_CACHE.get(cache_key)
        if hit and now - hit[1] < 300:
            return hit[0]
    mods_dir = nimbus_mods_dir(target)
    state = mod_state(mods_dir)
    hash_to_info = {}
    for pid, entry in state.items():
        if entry.get("dependency_of"):
            continue
        fn = entry.get("file") or ""
        p = mods_dir / fn
        if not p.is_file():
            p = mods_dir / (fn + ".disabled")
        if not p.is_file():
            continue
        try:
            sha1 = hashlib.sha1(p.read_bytes()).hexdigest()
            hash_to_info[sha1] = (pid, entry.get("project") or pid, entry.get("version") or "")
        except OSError:
            continue
    outdated = []
    if hash_to_info:
        try:
            body = json.dumps({
                "hashes": list(hash_to_info.keys()),
                "algorithm": "sha1",
                "loaders": ["fabric"],
                "game_versions": [game_mc],
            }).encode("utf-8")
            req = urllib.request.Request(
                MODRINTH + "/version_files/update",
                data=body,
                headers={"User-Agent": UA, "Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=12) as r:
                res = json.loads(r.read().decode("utf-8"))
            for sha1, latest in (res or {}).items():
                info = hash_to_info.get(sha1)
                if not info or not isinstance(latest, dict):
                    continue
                pid, slug, cur_ver = info
                if latest.get("version_type") != "release":
                    continue
                if latest.get("id") and latest["id"] != cur_ver:
                    outdated.append({"id": pid, "slug": slug, "latest": latest.get("version_number") or ""})
        except Exception:  # noqa: BLE001
            pass
    out = {"count": len(outdated), "outdated": outdated}
    _UPDATE_CHECK_CACHE[cache_key] = (out, now)
    return out


def invalidate_update_cache(target=None):
    if target:
        for k in list(_UPDATE_CHECK_CACHE):
            if k.startswith(f"{target}|") or k == target:
                _UPDATE_CHECK_CACHE.pop(k, None)
    else:
        _UPDATE_CHECK_CACHE.clear()


def _read_local_jar_meta(jar_path):
    """Reads name, version, description, author and PNG icon from a Fabric mod jar (cached by mtime)."""
    import base64
    from io import BytesIO
    p = Path(jar_path)
    st = p.stat()
    ck = (str(p), int(st.st_mtime), st.st_size)
    if ck in _LOCAL_MOD_META_CACHE:
        return _LOCAL_MOD_META_CACHE[ck]
    base = p.name[:-9] if p.name.endswith(".disabled") else p.name
    meta = {"title": base[:-4] if base.endswith(".jar") else base, "version": "", "description": "", "author": "", "icon": ""}
    try:
        with zipfile.ZipFile(p) as z:
            if "fabric.mod.json" in z.namelist():
                d = json.loads(z.read("fabric.mod.json").decode("utf-8", "replace"), strict=False)
                if d.get("name"):
                    meta["title"] = str(d["name"])
                if d.get("version"):
                    meta["version"] = str(d["version"])
                if d.get("description"):
                    meta["description"] = str(d["description"]).splitlines()[0][:180]
                authors = d.get("authors") or []
                if authors:
                    first = authors[0]
                    meta["author"] = first.get("name", "") if isinstance(first, dict) else str(first)
                ico_path = d.get("icon")
                if isinstance(ico_path, dict):
                    ico_path = next(iter(ico_path.values()), "")
                if isinstance(ico_path, str) and ico_path in z.namelist():
                    raw_ico = z.read(ico_path)
                    try:
                        from PIL import Image
                        with Image.open(BytesIO(raw_ico)) as im:
                            im = im.convert("RGBA")
                            im.thumbnail((64, 64), Image.Resampling.LANCZOS)
                            buf = BytesIO()
                            im.save(buf, format="PNG")
                            raw_ico = buf.getvalue()
                    except Exception:  # noqa: BLE001
                        pass
                    meta["icon"] = "data:image/png;base64," + base64.b64encode(raw_ico).decode()
    except Exception:  # noqa: BLE001
        pass
    _LOCAL_MOD_META_CACHE[ck] = meta
    return meta


def local_mods(mc):
    """Unmanaged .jar and .jar.disabled files placed in ~/.nimbusclient/mods/<mc>."""
    mods_dir = nimbus_mods_dir(mc)
    if not mods_dir.is_dir():
        return []
    state = mod_state(mods_dir)
    managed = set()
    for e in state.values():
        fn = e.get("file") or ""
        if fn:
            managed.add(fn.lower())
            managed.add((fn + ".disabled").lower())
    out = []
    for p in sorted(mods_dir.iterdir(), key=lambda x: x.name.lower()):
        if not p.is_file():
            continue
        low = p.name.lower()
        if not (low.endswith(".jar") or low.endswith(".jar.disabled")):
            continue
        if low.startswith("nimbus-") or low.startswith("fabric-api-") or low in managed:
            continue
        meta = _read_local_jar_meta(p)
        out.append({
            "file": p.name,
            "enabled": low.endswith(".jar"),
            "title": meta["title"],
            "version": meta["version"],
            "author": meta["author"],
            "description": meta["description"] or p.name,
            "icon": meta["icon"],
        })
    return out


def toggle_mod_file(mc, filename, on):
    """Enables or disables a mod jar by toggling the .disabled suffix (works for Modrinth & local jars)."""
    mods_dir = nimbus_mods_dir(mc)
    name = Path(str(filename or "")).name
    if not name or not (name.lower().endswith(".jar") or name.lower().endswith(".jar.disabled")):
        return False
    base = name[:-9] if name.lower().endswith(".disabled") else name
    src = (mods_dir / name).resolve()
    if src.parent != mods_dir.resolve():
        return False
    if not src.is_file():
        alt = mods_dir / (base if name.lower().endswith(".disabled") else base + ".disabled")
        if alt.is_file():
            src = alt
        else:
            return False
    target = w(mods_dir / (base if on else base + ".disabled"))
    if src != target:
        os.replace(src, target)
    # Keep Modrinth state in sync if tracked there
    state = mod_state(mods_dir)
    changed = False
    for e in state.values():
        if (e.get("file") or "").lower() == base.lower():
            e["disabled"] = not bool(on)
            changed = True
    if changed:
        save_mod_state(mods_dir, state)
    return True


def import_mod_jar(mc, filename, b64_data):
    """Saves a dropped/picked .jar file into ~/.nimbusclient/mods/<mc> after validating it is a zip archive."""
    import base64
    from io import BytesIO
    name = re.sub(r'[<>:"/\\|?*]', "_", Path(str(filename or "")).name).strip()
    if not name.lower().endswith(".jar"):
        raise ValueError("Only .jar mod files can be imported.")
    if name.lower().startswith(("nimbus-", "fabric-api-")):
        raise ValueError("Core client/Fabric API jars are managed automatically.")
    raw = base64.b64decode(b64_data)
    if len(raw) > 150 * 1024 * 1024:
        raise ValueError("File is too large (max 150 MB).")
    if not zipfile.is_zipfile(BytesIO(raw)):
        raise ValueError("File is not a valid .jar archive.")
    mods_dir = w(nimbus_mods_dir(mc))
    mods_dir.mkdir(parents=True, exist_ok=True)
    dest = w(mods_dir / name)
    dest.write_bytes(raw)
    return _read_local_jar_meta(dest)


def delete_local_mod(mc, filename):
    mods_dir = nimbus_mods_dir(mc)
    name = Path(str(filename or "")).name
    p = (mods_dir / name).resolve()
    if p.parent != mods_dir.resolve() or not p.is_file():
        return False
    w(p).unlink()
    return True


def update_mods(mc, mods_dir, log=print):
    """Re-checks every installed mod against Modrinth; returns how many were updated."""
    state = mod_state(mods_dir)
    updated = 0
    for pid, entry in list(state.items()):
        if entry.get("dependency_of"):
            continue
        before = entry.get("version")
        try:
            after = install_mod(entry.get("project", pid), mc, mods_dir, log)
        except Exception as e:  # noqa: BLE001
            log(f"  {entry.get('name', pid)}: {e}")
            continue
        if after and after.get("version") != before:
            updated += 1
            log(f"  updated {after.get('name')} -> {after.get('version_number')}")
    resolve_conflicts(mc, mods_dir, log)
    invalidate_update_cache(mc)
    return updated


def remove_mod(pid, mods_dir):
    """Removes a mod and any dependency nothing else needs any more."""
    state = mod_state(mods_dir)
    entry = state.pop(pid, None)
    if entry:
        for cand in (Path(mods_dir) / entry["file"], Path(mods_dir) / (entry["file"] + ".disabled")):
            if cand.is_file():
                w(cand).unlink()
        for dep_id, dep in list(state.items()):
            if dep.get("dependency_of") == pid:
                still_needed = any(o.get("dependency_of") == dep_id for o in state.values())
                if not still_needed:
                    state.pop(dep_id)
                    df = Path(mods_dir) / dep["file"]
                    if df.is_file():
                        w(df).unlink()
        save_mod_state(mods_dir, state)
        invalidate_update_cache()
    return entry is not None


def search_mods(query, mc, limit=20, category="", sort="downloads", project_type="mod"):
    ptype = project_type if project_type in ("mod", "resourcepack", "shader") else "mod"
    facets = [[f"project_type:{ptype}"]]
    if ptype == "mod":
        facets.append(["categories:fabric"])
        facets.append([f"versions:{mc}"])
    elif ptype == "shader":
        facets.append(["categories:iris"])
        facets.append([f"versions:{mc}"])
    else:
        facets.append([f"versions:{mc}"])
    if category:
        facets.append([f"categories:{category}"])
    index = sort if sort in ("relevance", "downloads", "follows", "newest", "updated") else "downloads"
    params = {"query": query or "", "facets": json.dumps(facets), "limit": limit, "index": index}
    res = modrinth("/search", params)
    return [{"id": h["project_id"], "slug": h["slug"], "title": h["title"], "description": h["description"],
             "icon": h.get("icon_url") or "", "downloads": h.get("downloads", 0), "author": h.get("author", ""),
             "categories": [c for c in (h.get("display_categories") or h.get("categories") or []) if c not in ("fabric", "iris", "optifine")][:3],
             "date_modified": h.get("date_modified") or "", "project_type": ptype}
            for h in res.get("hits", [])]


_PACK_META_CACHE = {}


def _packs_dir(kind):
    folder = "shaderpacks" if kind == "shaderpacks" else "resourcepacks"
    return NIMBUS_HOME / "game" / folder


def _read_pack_meta(path, kind):
    """Reads pack.png + pack.mcmeta from a resource pack or shader pack zip (cached by mtime)."""
    import base64
    from io import BytesIO
    p = Path(path)
    st = p.stat()
    ck = (str(p), int(st.st_mtime), st.st_size)
    if ck in _PACK_META_CACHE:
        return _PACK_META_CACHE[ck]
    base = p.name[:-9] if p.name.lower().endswith(".disabled") else p.name
    title = base[:-4] if base.lower().endswith(".zip") else base
    meta = {"title": title, "description": "", "icon": ""}
    try:
        if p.is_file() and zipfile.is_zipfile(p):
            with zipfile.ZipFile(p) as z:
                names = set(z.namelist())
                if "pack.mcmeta" in names:
                    d = json.loads(z.read("pack.mcmeta").decode("utf-8", "replace"), strict=False)
                    desc = (d.get("pack") or {}).get("description", "")
                    if isinstance(desc, dict):
                        desc = desc.get("text") or ""
                    elif isinstance(desc, list):
                        desc = "".join(x.get("text", "") if isinstance(x, dict) else str(x) for x in desc)
                    meta["description"] = re.sub(r"§.", "", str(desc)).replace("\n", " ").strip()[:160]
                if "pack.png" in names:
                    raw = z.read("pack.png")
                    try:
                        from PIL import Image
                        with Image.open(BytesIO(raw)) as im:
                            im = im.convert("RGBA")
                            im.thumbnail((64, 64), Image.Resampling.LANCZOS)
                            buf = BytesIO()
                            im.save(buf, format="PNG")
                            raw = buf.getvalue()
                    except Exception:  # noqa: BLE001
                        pass
                    meta["icon"] = "data:image/png;base64," + base64.b64encode(raw).decode()
        elif p.is_dir():
            ico = p / "pack.png"
            if ico.is_file():
                meta["icon"] = _data_url(ico, "image/png")
            mcmeta = p / "pack.mcmeta"
            if mcmeta.is_file():
                d = json.loads(mcmeta.read_text(encoding="utf-8", errors="replace"), strict=False)
                desc = (d.get("pack") or {}).get("description", "")
                if isinstance(desc, dict):
                    desc = desc.get("text") or ""
                meta["description"] = re.sub(r"§.", "", str(desc)).replace("\n", " ").strip()[:160]
    except Exception:  # noqa: BLE001
        pass
    _PACK_META_CACHE[ck] = meta
    return meta


def pack_list(kind):
    """Lists installed resource packs or shader packs in ~/.nimbusclient/game/<kind>."""
    d = _packs_dir(kind)
    if not d.is_dir():
        return []
    out = []
    for p in sorted(d.iterdir(), key=lambda x: x.name.lower()):
        low = p.name.lower()
        if p.is_file() and (low.endswith(".zip") or low.endswith(".zip.disabled")):
            meta = _read_pack_meta(p, kind)
            out.append({
                "file": p.name, "title": meta["title"],
                "description": meta["description"] or p.name,
                "icon": meta["icon"], "enabled": low.endswith(".zip"),
                "size": p.stat().st_size, "is_dir": False, "kind": kind,
            })
        elif p.is_dir() and (p / "pack.mcmeta").is_file():
            meta = _read_pack_meta(p, kind)
            out.append({
                "file": p.name, "title": meta["title"],
                "description": meta["description"] or "Folder pack",
                "icon": meta["icon"], "enabled": True,
                "size": 0, "is_dir": True, "kind": kind,
            })
    return out


def toggle_pack(kind, filename, on):
    d = _packs_dir(kind)
    name = Path(str(filename or "")).name
    if not name or not (name.lower().endswith(".zip") or name.lower().endswith(".zip.disabled")):
        return False
    base = name[:-9] if name.lower().endswith(".disabled") else name
    src = (d / name).resolve()
    if src.parent != d.resolve() or not src.is_file():
        alt = d / (base if name.lower().endswith(".disabled") else base + ".disabled")
        if alt.is_file():
            src = alt
        else:
            return False
    target = w(d / (base if on else base + ".disabled"))
    if src != target:
        os.replace(src, target)
    return True


def delete_pack(kind, filename):
    d = _packs_dir(kind)
    name = Path(str(filename or "")).name
    p = (d / name).resolve()
    if p.parent != d.resolve():
        return False
    if p.is_file():
        w(p).unlink()
        return True
    if p.is_dir():
        shutil.rmtree(w(p), ignore_errors=True)
        return True
    return False


def install_pack(project_id, mc, project_type, log=print):
    """Downloads a Modrinth resourcepack or shader zip into ~/.nimbusclient/game/{resourcepacks|shaderpacks}."""
    kind = "shaderpacks" if project_type == "shader" else "resourcepacks"
    params = {"game_versions": json.dumps([mc])}
    if project_type == "shader":
        params["loaders"] = json.dumps(["iris"])
    versions = modrinth(f"/project/{project_id}/version", params)
    if not versions:
        # Many resourcepacks / shaders work across versions even if exact minor version isn't tagged.
        versions = modrinth(f"/project/{project_id}/version",
                            {"loaders": json.dumps(["iris"])} if project_type == "shader" else None)
    if not versions:
        return None
    releases = [v for v in versions if v.get("version_type") == "release"]
    v = (releases or versions)[0]
    f = next((x for x in v["files"] if x.get("primary")), v["files"][0])
    dest_dir = w(_packs_dir(kind))
    dest_dir.mkdir(parents=True, exist_ok=True)
    log(f"  downloading {f['filename']}")
    download(f["url"], dest_dir / f["filename"], f.get("hashes", {}).get("sha1"), f.get("size"))
    return {"file": f["filename"], "kind": kind}


def world_list():
    """Singleplayer worlds saved in ~/.nimbusclient/game/saves."""
    saves = NIMBUS_HOME / "game" / "saves"
    if not saves.is_dir():
        return []
    out = []
    for d in sorted(saves.iterdir(), key=lambda p: p.stat().st_mtime if p.is_dir() else 0, reverse=True):
        if not d.is_dir() or not (d / "level.dat").is_file():
            continue
        icon_path = d / "icon.png"
        icon = ""
        if icon_path.is_file():
            try:
                icon = _data_url(icon_path, "image/png")
            except Exception:  # noqa: BLE001
                icon = ""
        out.append({"name": d.name, "folder": d.name, "time": (d / "level.dat").stat().st_mtime, "icon": icon})
        if len(out) >= 40:
            break
    return out


def backup_world(world_name):
    """Creates a timestamped .zip backup of a singleplayer world in ~/.nimbusclient/backups."""
    saves = (NIMBUS_HOME / "game" / "saves").resolve()
    name = Path(str(world_name or "")).name
    src = (saves / name).resolve()
    if src.parent != saves or not src.is_dir() or not (src / "level.dat").is_file():
        raise FileNotFoundError(f"World '{name}' not found")
    backups = w(NIMBUS_HOME / "backups")
    backups.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r'[<>:"/\\|?*]+', "_", name).strip() or "world"
    stamp = time.strftime("%Y%m%d_%H%M%S")
    dest = w(backups / f"{safe}_{stamp}.zip")
    tmp = dest.with_suffix(".zip.part")
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for root, _, files in os.walk(src):
            for fn in files:
                if fn == "session.lock":
                    continue
                fp = Path(root) / fn
                try:
                    z.write(fp, fp.relative_to(src.parent).as_posix())
                except OSError:
                    pass
    os.replace(tmp, dest)
    return {"ok": True, "file": dest.name, "path": str(dest), "size": dest.stat().st_size}


def nimbus_mods_dir(target):
    t = str(target or "")
    if t.startswith("profile:"):
        pid = re.sub(r"[^a-zA-Z0-9_\-]", "", t.split(":", 1)[1])
        return NIMBUS_HOME / "profiles" / pid / "mods"
    return NIMBUS_HOME / "mods" / t


def sync_default_mods(mc, cfg, log=print, mods_dir=None):
    """Makes the per-version (or per-profile) mods folder match the switches in the launcher config."""
    mods_dir = Path(mods_dir) if mods_dir else nimbus_mods_dir(mc)
    wanted = cfg.setdefault("mods", {})
    for slug, _, _ in PERFORMANCE_MODS:
        wanted.setdefault(slug, True)
    for slug, _, _ in EXTRA_MODS:
        wanted.setdefault(slug, slug in EXTRAS_ON)
    state = mod_state(mods_dir)
    by_slug = {e.get("project"): pid for pid, e in state.items()}
    held = held_mods(mods_dir)
    for slug, on in wanted.items():
        if on and slug not in by_slug and slug in held:
            try:
                v = best_version(slug, mc, allow_beta=True)
            except Exception:  # noqa: BLE001
                continue   # offline: leave it held
            if v is None or v["id"] == held[slug]:
                continue   # still the build that clashed
            held.pop(slug)
            save_held_mods(mods_dir, held)
            log(f"  {slug}: a new build is out, trying it again")
        if on and slug not in by_slug:
            try:
                install_mod(slug, mc, mods_dir, log)
            except Exception as e:  # noqa: BLE001
                log(f"  {slug}: {e}")
        elif not on and slug in by_slug:
            remove_mod(by_slug[slug], mods_dir)
    resolve_conflicts(mc, mods_dir, log)


# ---------------------------------------------------------------- servers.dat (NBT)

def _read_nbt(data):
    """Minimal uncompressed NBT reader, enough for servers.dat."""
    import struct
    pos = 0

    def rd(fmt):
        nonlocal pos
        size = struct.calcsize(fmt)
        v = struct.unpack_from(">" + fmt, data, pos)
        pos += size
        return v[0]

    def string():
        nonlocal pos
        n = rd("H")
        s = data[pos:pos + n].decode("utf-8", "replace")
        pos += n
        return s

    def payload(t):
        nonlocal pos
        if t == 1: return rd("b")
        if t == 2: return rd("h")
        if t == 3: return rd("i")
        if t == 4: return rd("q")
        if t == 5: return rd("f")
        if t == 6: return rd("d")
        if t == 7:
            n = rd("i"); b = data[pos:pos + n]; pos += n; return b
        if t == 8: return string()
        if t == 9:
            et = rd("b"); n = rd("i")
            return [payload(et) for _ in range(max(0, n))]
        if t == 10:
            out = {}
            while True:
                ct = rd("b")
                if ct == 0:
                    return out
                name = string()
                out[name] = payload(ct)
        if t == 11:
            n = rd("i"); return [rd("i") for _ in range(n)]
        if t == 12:
            n = rd("i"); return [rd("q") for _ in range(n)]
        raise ValueError(f"NBT tag {t}")

    t = rd("b")
    if t != 10:
        return {}
    string()
    return payload(10)


def server_list():
    """Servers from Nimbus's servers.dat: name, address and the server icon (base64 PNG) if saved."""
    f = NIMBUS_HOME / "game" / "servers.dat"
    if not f.is_file():
        return []
    try:
        root = _read_nbt(f.read_bytes())
    except Exception:  # noqa: BLE001
        return []
    out = []
    for s in root.get("servers", []):
        if not isinstance(s, dict) or s.get("hidden"):
            continue
        out.append({"name": s.get("name", "Minecraft Server"), "ip": s.get("ip", ""), "icon": s.get("icon", "")})
    return out


# ---------------------------------------------------------------- compatibility

def _version_key(v):
    parts = re.split(r"[.+\-]", str(v))
    key = []
    for p in parts:
        if p.isdigit():
            key.append((1, int(p)))
        else:
            m = re.match(r"(\d+)", p)
            key.append((1, int(m.group(1))) if m else (0, p))
    return key


def _satisfies(version, predicate):
    """Fabric-style version predicate (subset: <, <=, >, >=, =, ~, ^, *, space-separated AND)."""
    predicate = str(predicate).strip()
    if predicate in ("", "*"):
        return True
    vk = _version_key(version)
    for part in predicate.split():
        m = re.match(r"(<=|>=|<|>|=|~|\^)?(.*)", part)
        op, target = m.group(1) or "=", m.group(2)
        tk = _version_key(target)
        if op == "<" and not vk < tk: return False
        if op == "<=" and not vk <= tk: return False
        if op == ">" and not vk > tk: return False
        if op == ">=" and not vk >= tk: return False
        if op in ("=", "~", "^") and op == "=" and vk[:len(tk)] != tk: return False
        if op in ("~", "^") and vk < tk: return False
    return True


def _jar_meta(jar):
    try:
        with zipfile.ZipFile(jar) as z:
            d = json.loads(z.read("fabric.mod.json").decode("utf-8", "replace"), strict=False)
            return d.get("id"), str(d.get("version", "")), d.get("breaks") or {}
    except Exception:  # noqa: BLE001
        return None, "", {}


def find_conflicts(mods_dir):
    """[(breaker_id, broken_id)] for every "breaks" rule an installed pair violates."""
    metas = {}
    for jar in Path(mods_dir).glob("*.jar"):
        mid, ver, breaks = _jar_meta(jar)
        if mid:
            metas[mid] = (ver, breaks, jar)
    out = []
    for mid, (ver, breaks, _) in metas.items():
        for other, pred in breaks.items():
            if other in metas:
                preds = pred if isinstance(pred, list) else [pred]
                if any(_satisfies(metas[other][0], p) for p in preds):
                    out.append((mid, other))
    return out


def update_fabric_api(mc, mods, log=print):
    """Installs Fabric API for this version, or swaps in a newer build when there is one."""
    mods = Path(mods)
    have = sorted(mods.glob("fabric-api-*.jar"))
    try:
        xml = http_get(FABRIC_API_META).decode("utf-8")
        versions = [v for v in re.findall(r"<version>([^<]+)</version>", xml) if v.endswith("+" + mc)]
    except Exception:  # noqa: BLE001
        if have:
            return False   # offline: keep what is there
        raise
    if not versions:
        if have:
            return False
        raise RuntimeError(f"No Fabric API for {mc}")
    newest = max(versions, key=_version_key)
    target = mods / f"fabric-api-{newest}.jar"
    if target.is_file():
        return False
    log(f"{'Updating' if have else 'Downloading'} Fabric API for {mc} ({newest})...")
    download(f"https://maven.fabricmc.net/net/fabricmc/fabric-api/fabric-api/{newest}/fabric-api-{newest}.jar", target)
    for old in have:
        try:
            old.unlink()
        except OSError:
            pass
    return True


def _pid_of(mods_dir, mod_id):
    state = mod_state(mods_dir)
    return next((k for k, e in state.items() if _jar_meta(Path(mods_dir) / e["file"])[0] == mod_id), None)


def resolve_conflicts(mc, mods_dir, log=print):
    """Updates (beta allowed) or switches off mods that would stop Fabric from starting."""
    api_checked = False
    for _ in range(3):
        conflicts = find_conflicts(mods_dir)
        if not conflicts:
            return []
        state = mod_state(mods_dir)
        for breaker, broken in conflicts:
            if broken == "fabric-api":
                if api_checked:
                    continue
                api_checked = True
                log(f"  {breaker} needs a newer Fabric API, checking...")
                try:
                    update_fabric_api(mc, mods_dir, log)
                except Exception as e:  # noqa: BLE001
                    log(f"  Fabric API update failed: {e}")
                continue
            pid = next((k for k, e in state.items()
                        if _jar_meta(Path(mods_dir) / e["file"])[0] == broken), None)
            if not pid:
                continue
            log(f"  {broken} clashes with {breaker}, trying a newer build...")
            entry = state[pid]
            remove_mod(pid, mods_dir)
            install_mod(entry.get("project", pid), mc, mods_dir, log, allow_beta=True)
    left = find_conflicts(mods_dir)
    for breaker, broken in left:
        # Switch off whichever side the launcher manages: the broken mod, or else the one that breaks it.
        pid, off, other = _pid_of(mods_dir, broken), broken, breaker
        if not pid:
            pid, off, other = _pid_of(mods_dir, breaker), breaker, broken
        if pid:
            entry = mod_state(mods_dir).get(pid, {})
            held = held_mods(mods_dir)
            held[entry.get("project", pid)] = entry.get("version", "")
            save_held_mods(mods_dir, held)
            remove_mod(pid, mods_dir)
            log(f"  {off} switched off for now: not compatible with {other} on {mc} yet. "
                "It comes back by itself when a fixed build is out.")
    return find_conflicts(mods_dir)
