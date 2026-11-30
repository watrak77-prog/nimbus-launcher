"""Nimbus Launcher - the window. HTML/JS UI (ui/index.html) over core.py via pywebview."""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import webview

import core
import updater


def _open_path(path):
    p = str(path)
    if core.IS_WIN:
        os.startfile(p)
        return True
    opener = "open" if core.IS_MAC else "xdg-open"
    subprocess.Popen([opener, p], start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True


class Api:
    """Everything the page can call (window.pywebview.api.*)."""

    def __init__(self):
        self._window = None
        self._cfg = core.load_cfg()
        self._cfg.setdefault("username", "Gracz")
        self._cfg.setdefault("version", "")
        self._manifest = {"versions": [], "latest": {}}
        self._busy = False
        self._game = None
        self._stopped_by_user = False
        self._mod_lock = threading.Lock()
        threading.Thread(target=self._load_manifest, daemon=True).start()

    # ------------------------------------------------------------ plumbing

    def _js(self, fn, *args):
        if self._window:
            try:
                self._window.evaluate_js(f"{fn}({','.join(json.dumps(a) for a in args)})")
            except Exception:  # noqa: BLE001
                pass

    def _log(self, msg):
        self._js("onLog", str(msg))

    def _progress(self, done, total, label):
        self._js("onProgress", done, total, label)

    def _load_manifest(self):
        self._manifest = core.load_manifest(self._log)
        self._js("onVersions", self.versions())

    def _save(self):
        core.save_cfg(self._cfg)

    # ------------------------------------------------------------ state

    def _target_mc(self, target):
        t = str(target or "")
        if t.startswith("profile:"):
            pid = t.split(":", 1)[1]
            prof = next((p for p in self._cfg.get("profiles", []) if p.get("id") == pid), None)
            if prof:
                return prof["mc"]
        if t.startswith("nimbus:"):
            return t.split(":", 1)[1]
        return t

    def versions(self):
        snapshots = bool(self._cfg.get("snapshots"))
        out = []
        valid_mc = set(core.nimbus_jars())
        for p in self._cfg.get("profiles", []):
            if p.get("id") and p.get("mc") in valid_mc:
                out.append({
                    "id": "profile:" + p["id"], "label": p.get("name") or p["id"],
                    "mc": p["mc"], "ram": int(p.get("ram") or 0),
                    "nimbus": True, "profile": True, "installed": True, "type": "profile",
                })
        for v in core.version_list(self._manifest, snapshots, bool(self._cfg.get("remote", True))):
            out.append({"id": v["id"], "label": v.get("label") or v["id"], "nimbus": v["id"].startswith("nimbus:"),
                        "classic": bool(v.get("classic")),
                        "profile": False, "installed": v.get("installed", False), "type": v.get("type", "release")})
        return out

    def state(self):
        versions = self.versions()
        if not self._cfg.get("version") and versions:
            self._cfg["version"] = versions[0]["id"]
        return {
            "username": self._cfg.get("username", "Gracz"),
            "avatar": core.player_avatar(self._cfg.get("username", "Gracz")),
            "accounts": self._accounts(),
            "seen_changelog": self._cfg.get("seen_changelog", ""),
            "version": self._cfg.get("version", ""),
            "ram": int(self._cfg.get("ram", 4096)),
            "jvm_args": self._cfg.get("jvm_args", ""),
            "resolution": self._cfg.get("resolution", "default"),
            "gc_preset": self._cfg.get("gc_preset", "default"),
            "pinned_servers": list(self._cfg.get("pinned_servers", [])),
            "profiles": list(self._cfg.get("profiles", [])),
            "close_on_start": bool(self._cfg.get("close_on_start", False)),
            "snapshots": bool(self._cfg.get("snapshots", False)),
            "remote": bool(self._cfg.get("remote", True)),
            "sync_options": bool(self._cfg.get("sync_options", True)),
            "versions": versions,
            "nimbus_versions": sorted(core.nimbus_jars(), key=core._mc_key, reverse=True),
            "busy": self._busy,
            "running": self._game is not None and self._game.poll() is None,
            "started_at": getattr(self, "_started", 0),
            "max_ram": self._max_ram(),
        }

    @staticmethod
    def _max_ram():
        if not core.IS_WIN:
            try:
                for ln in Path("/proc/meminfo").read_text(encoding="utf-8", errors="ignore").splitlines():
                    if ln.startswith("MemTotal:"):
                        return max(2048, int(ln.split()[1]) // 1024)
            except OSError:
                pass
            return 16384
        try:
            import ctypes

            class MEM(ctypes.Structure):
                _fields_ = [("len", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                            ("avail", ctypes.c_ulonglong), ("tp", ctypes.c_ulonglong), ("ap", ctypes.c_ulonglong),
                            ("tv", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong), ("ae", ctypes.c_ulonglong)]
            m = MEM()
            m.len = ctypes.sizeof(MEM)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return int(m.total // (1024 * 1024))
        except Exception:  # noqa: BLE001
            return 16384

    def _accounts(self):
        """Saved offline nicknames, current one first."""
        names = [n for n in self._cfg.get("accounts", []) if isinstance(n, str) and n]
        cur = self._cfg.get("username")
        if cur and cur not in names:
            names.insert(0, cur)
        return names[:12]

    def remove_account(self, name):
        names = [n for n in self._accounts() if n != name]
        if name == self._cfg.get("username"):
            return False   # switch to another one first
        self._cfg["accounts"] = names
        self._save()
        return True

    def set(self, key, value):
        if key == "username":
            value = str(value).strip()
            if not re.fullmatch(r"[A-Za-z0-9_]{3,16}", value):
                return False
            names = [n for n in self._accounts() if n != value]
            self._cfg["accounts"] = [value] + names
        if key in ("username", "version", "jvm_args", "seen_changelog", "resolution", "gc_preset"):
            value = str(value)
        elif key == "ram":
            value = int(value)
        elif key in ("close_on_start", "snapshots", "remote", "sync_options"):
            value = bool(value)
        else:
            return False
        self._cfg[key] = value
        self._save()
        return True

    # ------------------------------------------------------------ profiles & skins

    def create_profile(self, name, mc, ram=0):
        name = str(name or "").strip()[:32]
        mc = str(mc or "").strip()
        if not name:
            return {"ok": False, "error": "Enter a profile name."}
        if mc not in core.nimbus_jars():
            return {"ok": False, "error": f"Unsupported Nimbus version: {mc}"}
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "profile"
        existing = {p.get("id") for p in self._cfg.get("profiles", [])}
        pid = slug
        i = 2
        while pid in existing:
            pid = f"{slug}-{i}"
            i += 1
        prof = {"id": pid, "name": name, "mc": mc, "ram": max(0, int(ram or 0))}
        self._cfg.setdefault("profiles", []).append(prof)
        self._cfg["version"] = "profile:" + pid
        core.w(core.nimbus_mods_dir("profile:" + pid)).mkdir(parents=True, exist_ok=True)
        self._save()
        return {"ok": True, "profile": prof}

    def delete_profile(self, pid):
        pid = str(pid or "").strip()
        profs = self._cfg.get("profiles", [])
        kept = [p for p in profs if p.get("id") != pid]
        if len(kept) == len(profs):
            return False
        self._cfg["profiles"] = kept
        if self._cfg.get("version") == "profile:" + pid:
            vers = sorted(core.nimbus_jars(), key=core._mc_key, reverse=True)
            self._cfg["version"] = ("nimbus:" + vers[0]) if vers else ""
        self._save()
        pdir = core.NIMBUS_HOME / "profiles" / re.sub(r"[^a-zA-Z0-9_\-]", "", pid)
        if pdir.is_dir():
            shutil.rmtree(core.w(pdir), ignore_errors=True)
        return True

    def skin_config(self):
        return core.get_skin_config(self._cfg.get("username", "Gracz"))

    def set_skin(self, source, player="", filename="", model="Auto"):
        try:
            res = core.set_skin_config(source, player=player, filename=filename, model=model,
                                       username=self._cfg.get("username", "Gracz"))
            return {"ok": True, "skin": res}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    def pick_skin_file(self):
        try:
            paths = self._window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=False,
                                                    file_types=("Minecraft Skin PNG (*.png)",))
        except Exception:  # noqa: BLE001
            return {"ok": False, "error": "Could not open file dialog."}
        if not paths:
            return {"ok": False, "cancelled": True}
        try:
            res = core.import_skin_png(paths[0], username=self._cfg.get("username", "Gracz"))
            return {"ok": True, "skin": res}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    # ------------------------------------------------------------ launching

    def launch(self):
        if self._busy:
            return False
        name = self._cfg.get("username", "").strip()
        if not name:
            self._log("Enter a nickname first.")
            return False
        self._busy = True
        self._stopped_by_user = False

        def work():
            try:
                lch = core.Launcher(self._log, self._progress)
                self._js("onPhase", "Preparing")
                self._game = lch.launch(self._cfg, self._manifest)
                self._started = time.time()
                self._save()
                self._js("onPhase", "Running")
                self._log("Game started.")
                threading.Thread(target=self._tail_game_log, args=(self._game,), daemon=True).start()
                if self._cfg.get("close_on_start"):
                    time.sleep(2)
                    self._window.destroy()
                    return
                self._busy = False
                self._js("onState", self.state())
                code = self._game.wait()
                self._log(f"Game closed (exit code {code}).")
                if code != 0 and not self._stopped_by_user:
                    crash = core.analyze_crash(code, self._started)
                    self._js("onCrash", crash)
            except Exception as e:  # noqa: BLE001
                self._log("ERROR: " + str(e))
            finally:
                self._busy = False
                self._js("onPhase", "Idle")
                self._js("onState", self.state())

        threading.Thread(target=work, daemon=True).start()
        return True

    def stop_game(self):
        """Force-closes a game that hangs (the launch button shows STOP while it runs)."""
        g = self._game
        if g is None or g.poll() is not None:
            return False
        self._stopped_by_user = True
        self._log("Stopping the game...")
        try:
            if core.IS_WIN:
                subprocess.run(["taskkill", "/PID", str(g.pid), "/T", "/F"], capture_output=True, timeout=15,
                               creationflags=0x08000000)
            else:
                import signal
                try:
                    os.killpg(os.getpgid(g.pid), signal.SIGTERM)
                except OSError:
                    g.terminate()
                try:
                    g.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(os.getpgid(g.pid), signal.SIGKILL)
                    except OSError:
                        g.kill()
        except Exception:  # noqa: BLE001
            g.kill()
        return True

    def open_crash_report(self, path=""):
        try:
            p = Path(path).resolve() if path else (core.DATA / "logs" / "gra.log").resolve()
            if (p == core.NIMBUS_HOME.resolve() or core.NIMBUS_HOME.resolve() in p.parents) and p.is_file():
                _open_path(p)
                return True
        except Exception:  # noqa: BLE001
            pass
        return False

    def copy_text(self, text):
        try:
            if core.IS_WIN:
                subprocess.run(["clip"], input=str(text or "").encode("utf-16-le"), check=True,
                               creationflags=0x08000000, timeout=5)
                return True
            raw = str(text or "").encode("utf-8")
            for cmd in (["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
                if shutil.which(cmd[0]):
                    r = subprocess.run(cmd, input=raw, capture_output=True, timeout=5)
                    if r.returncode == 0:
                        return True
            return False
        except Exception:  # noqa: BLE001
            return False

    def _tail_game_log(self, proc):
        """Streams the game's own log into the LOG panel while it runs (log4j XML or plain text)."""
        import re
        path = core.DATA / "logs" / "gra.log"
        event = re.compile(r'<log4j:Event logger="([^"]*)" timestamp="(\d+)" level="(\w+)" thread="([^"]*)">\s*'
                           r'<log4j:Message><!\[CDATA\[(.*?)\]\]></log4j:Message>', re.S)
        pos, buf = 0, ""
        while True:
            alive = proc.poll() is None
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    f.seek(pos)
                    chunk = f.read()
                    pos = f.tell()
            except OSError:
                chunk = ""
            if chunk:
                buf += chunk
                if "<log4j:" in buf:
                    last = 0
                    for m in event.finditer(buf):
                        level, msg = m.group(3), m.group(5).strip()
                        last = m.end()
                        if level == "DEBUG" or not msg:
                            continue
                        stamp = time.strftime("%H:%M:%S", time.localtime(int(m.group(2)) / 1000))
                        first = msg.splitlines()[0][:300]
                        self._log(f"  {stamp} {'' if level == 'INFO' else level + ' '}{first}")
                    buf = buf[last:]
                else:
                    *lines, buf = buf.split("\n")
                    for line in lines:
                        if line.strip():
                            self._log("  " + line.rstrip()[:300])
            if not alive:
                return
            time.sleep(0.5)

    # ------------------------------------------------------------ servers

    def servers(self):
        return core.server_list()

    def server_status(self, address):
        return core.server_status(address)

    def server_statuses(self, addresses, force=False):
        return core.server_statuses(addresses or [], force=bool(force))

    def toggle_pin_server(self, ip):
        key = str(ip or "").strip().lower()
        if not key:
            return list(self._cfg.get("pinned_servers", []))
        pinned = [str(x).lower() for x in self._cfg.get("pinned_servers", []) if x]
        if key in pinned:
            pinned.remove(key)
        else:
            pinned.insert(0, key)
        self._cfg["pinned_servers"] = pinned[:40]
        self._save()
        return list(self._cfg["pinned_servers"])

    def join(self, address, via_proxy=False):
        """Launches the selected version straight onto a server, optionally through the proxy."""
        if self._busy:
            return False
        if via_proxy:
            ver = str(self._cfg.get("version", ""))
            if not (ver.startswith("nimbus:") or ver.startswith("profile:")):
                self._log("Joining through a proxy needs a Nimbus Client version.")
                return False
            if not core.get_proxy()["ready"]:
                self._log("Set up a proxy in Settings first.")
                return False
            self._cfg["proxy_join"] = True
        self._cfg["quick_join"] = address
        ok = self.launch()
        if not ok:
            self._cfg.pop("proxy_join", None)
        return ok

    def proxy(self):
        return core.get_proxy()

    def set_proxy(self, values):
        try:
            return core.set_proxy(values or {})
        except Exception as e:  # noqa: BLE001
            self._log("Could not save the proxy: " + str(e))
            return core.get_proxy()

    def test_proxy(self):
        """Opens a tunnel through the proxy to a well-known address; returns a short message."""
        return core.test_proxy()

    # ------------------------------------------------------------ mods

    def mods(self, mc):
        """Curated switches plus everything else installed for this Nimbus version."""
        mods_dir = core.nimbus_mods_dir(mc)
        state = core.mod_state(mods_dir)
        wanted = self._cfg.setdefault("mods", {})
        by_slug = {e.get("project"): e for e in state.values()}
        held = core.held_mods(mods_dir)

        curated_slugs = [s for s, _, _ in core.PERFORMANCE_MODS + core.EXTRA_MODS]
        icons = core.mod_icons(curated_slugs + [pid for pid, e in state.items() if not e.get("dependency_of")])

        def entry(slug, title, desc, default):
            return {"slug": slug, "title": title, "description": desc, "on": bool(wanted.get(slug, default)),
                    "icon": icons.get(slug, ""),
                    "installed": slug in by_slug, "held": slug in held and slug not in by_slug,
                    "version": by_slug.get(slug, {}).get("version_number", "")}

        curated = {s for s, _, _ in core.PERFORMANCE_MODS + core.EXTRA_MODS}
        others = []
        for pid, e in state.items():
            if e.get("project") in curated or e.get("dependency_of"):
                continue
            fn = e.get("file") or ""
            disabled = bool(e.get("disabled")) or (not (mods_dir / fn).is_file() and (mods_dir / (fn + ".disabled")).is_file())
            others.append({"id": pid, "title": e.get("title") or e.get("name") or e.get("project"),
                           "file": fn, "version": e.get("version_number", ""),
                           "enabled": not disabled,
                           "icon": e.get("icon") or icons.get(pid, "")})
        return {
            "performance": [entry(s, t, d, True) for s, t, d in core.PERFORMANCE_MODS],
            "extras": [entry(s, t, d, s in core.EXTRAS_ON) for s, t, d in core.EXTRA_MODS],
            "installed": others,
            "local": core.local_mods(mc),
        }

    def check_mod_updates(self, target, force=False):
        try:
            return core.check_mod_updates(target, mc=self._target_mc(target), force=bool(force))
        except Exception:  # noqa: BLE001
            return {"count": 0, "outdated": []}

    def toggle_mod_file(self, mc, filename, on):
        with self._mod_lock:
            ok = core.toggle_mod_file(mc, filename, bool(on))
        if ok:
            self._js("onModsChanged", mc)
        return ok

    def import_mod_jar(self, mc, filename, b64_data):
        with self._mod_lock:
            try:
                meta = core.import_mod_jar(mc, filename, b64_data)
                self._log(f"Imported custom mod: {meta['title']} ({filename})")
                self._js("onModsChanged", mc)
                return {"ok": True, "title": meta["title"]}
            except Exception as e:  # noqa: BLE001
                return {"ok": False, "error": str(e)}

    def pick_mod_jars(self, mc):
        try:
            paths = self._window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=True,
                                                    file_types=("Minecraft Mods (*.jar)",))
        except Exception:  # noqa: BLE001
            return {"ok": False, "count": 0}
        if not paths:
            return {"ok": True, "count": 0}
        added = 0
        mods_dir = core.w(core.nimbus_mods_dir(mc))
        mods_dir.mkdir(parents=True, exist_ok=True)
        with self._mod_lock:
            for p in paths:
                src = Path(p)
                if not src.is_file() or src.suffix.lower() != ".jar":
                    continue
                if src.name.lower().startswith(("nimbus-", "fabric-api-")):
                    continue
                shutil.copy2(src, core.w(mods_dir / src.name))
                added += 1
        if added:
            self._js("onModsChanged", mc)
        return {"ok": True, "count": added}

    def delete_local_mod(self, mc, filename):
        with self._mod_lock:
            ok = core.delete_local_mod(mc, filename)
        if ok:
            self._js("onModsChanged", mc)
        return ok

    def toggle_mod(self, slug, on):
        self._cfg.setdefault("mods", {})[slug] = bool(on)
        self._save()
        return True

    def apply_mods(self, target):
        """Installs or removes the curated mods right away, so the switch shows the real state."""
        mc = self._target_mc(target)
        mods_dir = core.nimbus_mods_dir(target)

        def work():
            with self._mod_lock:
                try:
                    core.sync_default_mods(mc, self._cfg, self._log, mods_dir=mods_dir)
                    self._save()
                except Exception as e:  # noqa: BLE001
                    self._log("Mods: " + str(e))
            self._js("onModsChanged", target)

        threading.Thread(target=work, daemon=True).start()
        return True

    def update_mods(self, target):
        mc = self._target_mc(target)
        mods_dir = core.nimbus_mods_dir(target)

        def work():
            with self._mod_lock:
                self._log(f"Checking mods for {target}...")
                try:
                    n = core.update_mods(mc, mods_dir, self._log)
                    core.invalidate_update_cache(target)
                    self._log(f"{n} mod(s) updated." if n else "All mods are up to date.")
                except Exception as e:  # noqa: BLE001
                    self._log("Mods: " + str(e))
            self._js("onModsChanged", target)

        threading.Thread(target=work, daemon=True).start()
        return True

    def search(self, query, target, category="", sort="downloads", project_type="mod"):
        try:
            return core.search_mods(query, self._target_mc(target), category=category, sort=sort, project_type=project_type)
        except Exception as e:  # noqa: BLE001
            self._log("Modrinth: " + str(e))
            return []

    def packs(self, kind):
        try:
            return core.pack_list(kind)
        except Exception:  # noqa: BLE001
            return []

    def toggle_pack(self, kind, filename, on):
        ok = core.toggle_pack(kind, filename, bool(on))
        if ok:
            self._js("onPacksChanged", kind)
        return ok

    def delete_pack(self, kind, filename):
        ok = core.delete_pack(kind, filename)
        if ok:
            self._js("onPacksChanged", kind)
        return ok

    def pick_packs(self, kind):
        label = "Shader Packs (*.zip)" if kind == "shaderpacks" else "Resource Packs (*.zip)"
        try:
            paths = self._window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=True, file_types=(label,))
        except Exception:  # noqa: BLE001
            return {"ok": False, "count": 0}
        if not paths:
            return {"ok": True, "count": 0}
        dest_dir = core.w(core._packs_dir(kind))
        dest_dir.mkdir(parents=True, exist_ok=True)
        added = 0
        for p in paths:
            src = Path(p)
            if src.is_file() and src.suffix.lower() == ".zip":
                shutil.copy2(src, core.w(dest_dir / src.name))
                added += 1
        if added:
            self._js("onPacksChanged", kind)
        return {"ok": True, "count": added}

    def install_pack(self, project_id, target, project_type, title):
        mc = self._target_mc(target)
        kind = "shaderpacks" if project_type == "shader" else "resourcepacks"

        def work():
            try:
                self._log(f"Installing {title}...")
                res = core.install_pack(project_id, mc, project_type, self._log)
                if res:
                    self._log(f"Installed {title} ({res['file']}).")
                else:
                    self._log(f"{title}: no matching file found.")
            except Exception as ex:  # noqa: BLE001
                self._log(f"Could not install {title}: {ex}")
            self._js("onPacksChanged", kind)

        threading.Thread(target=work, daemon=True).start()
        return True

    def worlds(self):
        try:
            return core.world_list()
        except Exception:  # noqa: BLE001
            return []

    def play_world(self, world_name):
        if self._busy:
            return False
        self._cfg["quick_world"] = str(world_name or "")
        ok = self.launch()
        if not ok:
            self._cfg.pop("quick_world", None)
        return ok

    def backup_world(self, world_name):
        try:
            res = core.backup_world(world_name)
            self._log(f"Backed up world '{world_name}' -> {res['file']}")
            return res
        except Exception as e:  # noqa: BLE001
            self._log(f"Backup failed: {e}")
            return {"ok": False, "error": str(e)}

    def open_url(self, url):
        import webbrowser
        url = str(url or "")
        if url.startswith("https://modrinth.com/"):
            webbrowser.open(url)
            return True
        return False

    def install(self, project_id, target, title, icon):
        mc = self._target_mc(target)
        mods_dir = core.nimbus_mods_dir(target)

        def work():
            with self._mod_lock:
                try:
                    self._log(f"Installing {title}...")
                    e = core.install_mod(project_id, mc, mods_dir, self._log)
                    if e:
                        state = core.mod_state(mods_dir)
                        for pid, entry in state.items():
                            if entry.get("file") == e["file"]:
                                entry["title"] = title
                                entry["icon"] = icon
                        core.save_mod_state(mods_dir, state)
                        self._log(f"Installed {title}.")
                    else:
                        self._log(f"{title}: no build for {mc}.")
                except Exception as ex:  # noqa: BLE001
                    self._log(f"Could not install {title}: {ex}")
            self._js("onModsChanged", target)

        threading.Thread(target=work, daemon=True).start()
        return True

    def remove(self, project_id, target):
        with self._mod_lock:
            ok = core.remove_mod(project_id, core.nimbus_mods_dir(target))
        self._js("onModsChanged", target)
        return ok

    # ------------------------------------------------------------ folders and tools

    def open_folder(self, kind, mc=""):
        path = {
            "game": core.NIMBUS_HOME / "game",
            "mods": core.nimbus_mods_dir(mc) if mc else core.NIMBUS_HOME / "mods",
            "screenshots": core.NIMBUS_HOME / "game" / "screenshots",
            "logs": core.DATA / "logs",
            "resourcepacks": core.NIMBUS_HOME / "game" / "resourcepacks",
            "shaderpacks": core.NIMBUS_HOME / "game" / "shaderpacks",
            "saves": core.NIMBUS_HOME / "game" / "saves",
            "backups": core.NIMBUS_HOME / "backups",
            "skins": core.SKINS_DIR,
        }.get(kind, core.NIMBUS_HOME)
        path.mkdir(parents=True, exist_ok=True)
        _open_path(path)
        return True

    def screenshots(self, limit=240):
        try:
            return core.screenshot_list(limit=limit)
        except Exception as e:  # noqa: BLE001
            self._log("Could not read screenshots: " + str(e))
            return []

    def screenshots_preview(self):
        try:
            return core.screenshots_preview()
        except Exception:  # noqa: BLE001
            return {"count": 0, "thumb": ""}

    def screenshot_full(self, name):
        try:
            return core.screenshot_full(name)
        except Exception:  # noqa: BLE001
            return ""

    def screenshot_open(self, name):
        try:
            _open_path(core._shot(name))
            return True
        except Exception:  # noqa: BLE001
            return False

    def screenshot_copy(self, name):
        try:
            return core.screenshot_copy(name)
        except Exception:  # noqa: BLE001
            return False

    def screenshot_delete(self, name):
        try:
            return core.screenshot_delete(name)
        except Exception as e:  # noqa: BLE001
            self._log("Could not delete: " + str(e))
            return False

    # ------------------------------------------------------------ self-update

    def version(self):
        return {"version": updater.VERSION, "source": updater.source() or "",
                "frozen": updater.FROZEN or core.IS_LINUX}

    def check_update(self):
        """A newer release's version and notes, or None."""
        m = updater.check()
        if not m:
            return None
        self._pending_update = m
        return {"version": m.get("version"), "notes": m.get("notes", "")}

    def run_update(self):
        """Downloads and installs the pending update, then restarts. Returns an error text on failure."""
        m = getattr(self, "_pending_update", None)
        if not m:
            return "No update pending."
        if core.IS_LINUX:
            try:
                deb = updater.download_linux_deb(m, lambda d, t: self._js("onUpdateProgress", d, t))
                self._log(f"Downloaded {deb.name} — opening package installer...")
                _open_path(deb)
                return ""
            except Exception as e:  # noqa: BLE001
                repo = updater.source()
                if repo:
                    import webbrowser
                    webbrowser.open(f"https://github.com/{repo}/releases/latest")
                self._log("Linux update download fallback: " + str(e))
                return str(e)
        if not updater.FROZEN:
            return "Updates only apply to NimbusLauncher.exe."
        try:
            new = updater.download(m, lambda d, t: self._js("onUpdateProgress", d, t))
            self._log(f"Updated to {m.get('version')}, restarting...")
            updater.install_and_restart(new)
        except Exception as e:  # noqa: BLE001
            self._log("Update failed: " + str(e))
            return str(e)
        return ""

    def reimport(self):
        def work():
            self._log("Importing settings from .minecraft (read only)...")
            core.Launcher(self._log, self._progress).import_from_mc(target=core.NIMBUS_HOME / "game")
            self._log("Done.")
        threading.Thread(target=work, daemon=True).start()
        return True

    def minimize(self):
        self._window.minimize()

    def _refocus(self):
        """Gives the page keyboard focus again: resizing the window takes it away, so a second F11 would do nothing."""
        form = getattr(self._window, "native", None)
        if form is None:
            return
        try:
            from System import Action  # pythonnet, there with pywebview on Windows

            def focus():
                form.Activate()
                form.browser.webview.Focus()
            time.sleep(0.05)
            form.Invoke(Action(focus))
        except Exception:  # noqa: BLE001
            pass

    def toggle_fullscreen(self):
        """F11: fullscreen on and off (Esc also leaves it)."""
        self._window.toggle_fullscreen()
        self._fullscreen = not getattr(self, "_fullscreen", False)
        self._refocus()
        return self._fullscreen

    def exit_fullscreen(self):
        if getattr(self, "_fullscreen", False):
            return self.toggle_fullscreen()
        return False

    def toggle_maximize(self):
        """The square button / double click on the bar: fill the desktop's work area (taskbar stays), or restore."""
        if getattr(self, "_fullscreen", False):
            return self.toggle_fullscreen()
        if not core.IS_WIN:
            try:
                if getattr(self, "_maximized", False):
                    self._window.restore()
                    self._maximized = False
                else:
                    self._window.maximize()
                    self._maximized = True
            except Exception as e:  # noqa: BLE001
                self._log("Could not resize the window: " + str(e))
            return getattr(self, "_maximized", False)
        form = getattr(self._window, "native", None)
        if form is None:
            return False
        try:
            from System import Action
            import System.Windows.Forms as WinForms

            def work():
                if getattr(self, "_maximized", False):
                    form.Bounds = self._saved_bounds
                    self._maximized = False
                else:
                    self._saved_bounds = form.Bounds
                    form.Bounds = WinForms.Screen.FromControl(form).WorkingArea
                    self._maximized = True
                try:
                    # Win11 otherwise rounds the corners of this borderless work-area window.
                    from webview.platforms.winforms import DwmSetWindowAttribute

                    DwmSetWindowAttribute(form.Handle.ToInt32(), 33, 1 if self._maximized else 0)
                    DwmSetWindowAttribute(form.Handle.ToInt32(), 34,
                                          0xFFFFFFFE if self._maximized else 0xFFFFFFFF)
                except Exception:  # noqa: BLE001
                    pass
            form.Invoke(Action(work))
        except Exception as e:  # noqa: BLE001
            self._log("Could not resize the window: " + str(e))
        self._refocus()
        return getattr(self, "_maximized", False)

    def focus_page(self):
        """Called when the page is ready, so the first F11 already works."""
        self._refocus()
        return True

    def close(self):
        self._window.destroy()


def run_uninstall():
    """Settings > Apps > Uninstall runs `NimbusLauncher.exe --uninstall`. The exe can't delete
    itself, so it hands over to a temp copy, which removes everything and is deleted after it exits."""
    import tempfile
    import installer
    import nimbus_setup
    exe = Path(sys.executable)
    if getattr(sys, "frozen", False) and exe.parent.resolve() == installer.install_dir().resolve():
        tmp = Path(tempfile.gettempdir()) / "NimbusUninstall.exe"
        shutil.copy2(exe, tmp)
        skip = ("_MEI", "_PYI", "PYTHONHOME", "PYTHONPATH", "PYTHONUSERBASE", "PYTHONSTARTUP", "TCL_LIBRARY", "TK_LIBRARY")
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(skip)}
        meipass = str(core.BUNDLE).lower()
        for pk in list(env):
            if pk.upper() == "PATH":
                parts = [p for p in env[pk].split(os.pathsep) if p and meipass not in p.lower() and "_mei" not in p.lower()]
                env[pk] = os.pathsep.join(parts)
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        subprocess.Popen([str(tmp), "--uninstall"], cwd=str(tmp.parent), env=env, close_fds=True,
                         creationflags=0x00000008 | 0x00000200)
        return
    temp_copy = getattr(sys, "frozen", False) and exe.name.lower() == "nimbusuninstall.exe"
    nimbus_setup.run("uninstall", updater.VERSION, core.BUNDLE / "ui",
                     on_closed=(lambda: installer.delete_after_exit(exe)) if temp_copy else None)


def main():
    if "--uninstall" in sys.argv and core.IS_WIN:
        run_uninstall()
        return
    updater.cleanup()
    x = y = None
    if core.IS_WIN:
        try:
            import installer
            installer.refresh_version(updater.VERSION)
            x, y = installer.centered_position(1240, 760)
        except Exception:  # noqa: BLE001
            pass
    else:
        os.environ.setdefault("WEBKIT_DISABLE_DMABUF_RENDERER", "1")
    api = Api()
    ui = core.BUNDLE / "ui" / "index.html"
    win_kwargs = dict(js_api=api, width=1280, height=780, min_size=(1060, 660),
                      frameless=True, easy_drag=False, background_color="#0d0e12")
    if x is not None and y is not None:
        win_kwargs["x"] = x
        win_kwargs["y"] = y
    url = str(ui) if core.IS_WIN else ui.as_uri()
    window = webview.create_window("Nimbus Launcher", url=url, **win_kwargs)
    api._window = window
    start_kwargs = dict(debug=bool(os.environ.get("NIMBUS_DEBUG")))
    if core.IS_WIN:
        start_kwargs["gui"] = "edgechromium"
    elif core.IS_LINUX:
        start_kwargs["gui"] = "gtk"
        icon_png = core.BUNDLE / "nimbus.png"
        if icon_png.is_file():
            start_kwargs["icon"] = str(icon_png)
    webview.start(**start_kwargs)


if __name__ == "__main__":
    main()
