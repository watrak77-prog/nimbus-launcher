# Nimbus Launcher

Open-source, non-premium Minecraft Fabric client & launcher for **Windows 10/11** and **Linux Mint / Ubuntu / Debian**.

## Highlights

- **Launchpad** — pick Nimbus Client (`1.21.11`, `26.1`, `26.1.1`, `26.1.2`, `26.2`, `26.3`), **Classic Vanilla 1.8.9** (isolated Java 8 profile), or any Fabric/Vanilla release.
- **Performance Stack** — auto-managed Sodium, Lithium, FerriteCore, EntityCulling, MoreCulling, ImmediatelyFast, plus optional Iris Shaders & Flashback.
- **Modrinth Explorer** — search and install Fabric mods, resource packs, and shaders in 1 click, with automatic dependency resolution and conflict checking.
- **Custom Profiles, Worlds & Servers** — isolated mod profiles, singleplayer quick-play + `.zip` backups, pinned servers, skin preview/changer, and built-in proxy settings.
- **Read-Only `.minecraft`** — `~/.minecraft` is never modified; Nimbus stores all data cleanly in `~/.nimbusclient`.

## Building from Source

### Windows
```powershell
pip install -r requirements.txt
powershell -ExecutionPolicy Bypass -File build.ps1 -SkipMod
```

### Linux Mint / Ubuntu / Debian (`.deb` & `.tar.gz`)
```bash
python3 build_linux.py
sudo apt install ./NimbusLauncher.deb
```

## Code Signing & Security

Free code signing provided by [SignPath.io](https://signpath.io), certificate by [SignPath Foundation](https://signpath.org).

See [CODE_SIGNING_POLICY.md](CODE_SIGNING_POLICY.md) for our signing workflow, approval roles, and privacy policy (no telemetry or personal data is collected).

## License

Released under the [MIT License](LICENSE).
