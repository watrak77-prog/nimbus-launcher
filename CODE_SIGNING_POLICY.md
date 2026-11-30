# Code Signing Policy

Free code signing provided by [SignPath.io](https://signpath.io), certificate by [SignPath Foundation](https://signpath.org).

## Roles & Approval Process

- **Committers & Reviewers:** Repository maintainers of `watrak77-prog/nimbus-launcher` (`watrak77-prog`).
- **Build & Signing:** Release artifacts (`NimbusLauncher.exe` and `NimbusSetup.exe`) are built exclusively from tagged commits on `main` via GitHub Actions (`.github/workflows/release.yml`) and submitted to SignPath for Authenticode signing before being published to GitHub Releases.
- **No unsigned local releases:** Official signed Windows binaries are produced only through the automated GitHub Actions release pipeline.

## Privacy Policy

Nimbus Launcher runs strictly locally on the user's computer:

- This program **does not** collect, store, or transmit any personal data, analytics, or telemetry.
- Network requests are made solely to official game/mod infrastructure at the user's request:
  - Mojang / Piston Meta APIs (Minecraft manifests, Java runtimes, libraries, assets)
  - Fabric Meta & Maven (Fabric Loader and Fabric API)
  - Modrinth API (browsing and installing mods, resource packs, and shaders)
  - GitHub Releases (`watrak77-prog/nimbus-launcher`) for launcher update checks
- The user's existing `.minecraft` directory is strictly read-only; Nimbus stores all of its own files inside `~/.nimbusclient`.
