# Publishes a new Nimbus Launcher release on GitHub. Every launcher that has
# update-source.txt packed in checks the newest release when it starts and
# updates itself (the Nimbus mods are inside the exe, so they update too).
#
#   powershell -ExecutionPolicy Bypass -File publish.ps1 -Version 1.0.1 -Notes "What changed"
#   add -SkipMod to skip rebuilding the mod
param(
	[Parameter(Mandatory = $true)][string]$Version,
	[string]$Notes = "",
	[switch]$SkipMod
)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$utf8 = New-Object System.Text.UTF8Encoding $false

if (-not (Test-Path update-source.txt)) { throw "update-source.txt (owner/repo) is missing" }
$repo = (Get-Content update-source.txt -Raw).Trim()

$current = [regex]::Match((Get-Content updater.py -Raw), 'VERSION = "([^"]+)"').Groups[1].Value
if ([version]$Version -lt [version]$current) { throw "Version $Version must not be older than $current" }

# 1. Bump the version the launcher compares against.
$src = (Get-Content updater.py -Raw) -replace 'VERSION = "[^"]+"', "VERSION = `"$Version`""
[System.IO.File]::WriteAllText((Join-Path $PSScriptRoot "updater.py"), $src, $utf8)

# 2. Build Windows & Linux Mint (.deb + portable .tar.gz).
if ($SkipMod) { & .\build.ps1 -SkipMod } else { & .\build.ps1 }
python build_linux.py
if ($LASTEXITCODE -ne 0) { throw "build_linux.py failed" }

# 3. Manifest the launchers read.
$exe = Get-Item NimbusLauncher.exe
$hash = (Get-FileHash $exe.FullName -Algorithm SHA256).Hash.ToLower()
$deb = Get-Item NimbusLauncher.deb
$debHash = (Get-FileHash $deb.FullName -Algorithm SHA256).Hash.ToLower()
$tag = "v$Version"
$manifest = [ordered]@{
	version    = $Version
	url        = "https://github.com/$repo/releases/download/$tag/NimbusLauncher.exe"
	sha256     = $hash
	size       = $exe.Length
	deb_url    = "https://github.com/$repo/releases/download/$tag/NimbusLauncher.deb"
	deb_sha256 = $debHash
	deb_size   = $deb.Length
	notes      = $Notes
} | ConvertTo-Json
[System.IO.File]::WriteAllText((Join-Path $PSScriptRoot "latest.json"), $manifest, $utf8)

$sumFiles = @("NimbusSetup.exe", "NimbusLauncher.exe", "NimbusLauncher.deb", "NimbusLauncher-linux.tar.gz")
$sums = ($sumFiles | ForEach-Object {
	$h = (Get-FileHash (Join-Path $PSScriptRoot $_) -Algorithm SHA256).Hash.ToLower()
	"$h  $_"
}) -join "`n"
[System.IO.File]::WriteAllText((Join-Path $PSScriptRoot "SHA256SUMS.txt"), "$sums`n", $utf8)

# 4. Release (needs gh logged in).
if ($Notes -eq "") { $Notes = "Nimbus Launcher $Version" }
gh release create $tag NimbusSetup.exe NimbusLauncher.exe NimbusLauncher.deb NimbusLauncher-linux.tar.gz SHA256SUMS.txt latest.json --repo $repo --title "Nimbus Launcher $Version" --notes $Notes
if ($LASTEXITCODE -ne 0) { throw "gh release create failed" }
Write-Host "Published $Version. Launchers update on their next start."
