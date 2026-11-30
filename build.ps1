# Rebuilds Nimbus for every version and packs it into NimbusLauncher.exe and NimbusSetup.exe.
#   powershell -ExecutionPolicy Bypass -File build.ps1          (full build)
#   powershell -ExecutionPolicy Bypass -File build.ps1 -SkipMod (launcher only)
# Optional Authenticode signing (for Windows Smart App Control / SmartScreen trust):
#   Set $env:NIMBUS_SIGN_PFX (+ $env:NIMBUS_SIGN_PASS) or $env:NIMBUS_SIGN_THUMBPRINT before building.
param([switch]$SkipMod)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$utf8 = New-Object System.Text.UTF8Encoding $false

# The Nimbus mod project: next to this folder, or in Desktop\ai\Mody\Nimbus (only needed without -SkipMod).
if (-not $SkipMod) {
	$mod = @((Join-Path $PSScriptRoot "..\Mody\Nimbus"), (Join-Path $PSScriptRoot "..\ai\Mody\Nimbus"),
		(Join-Path $env:USERPROFILE "Desktop\ai\Mody\Nimbus")) | Where-Object { Test-Path (Join-Path $_ "gradlew.bat") } | Select-Object -First 1
	if (-not $mod) { throw "Nimbus mod project not found" }
	& (Join-Path $mod "gradlew.bat") -p $mod collectJars --console=plain -q
	if ($LASTEXITCODE -ne 0) { throw "Nimbus build failed" }
	New-Item -ItemType Directory -Force nimbus | Out-Null
	Remove-Item nimbus\*.jar -ErrorAction SilentlyContinue
	Copy-Item (Join-Path $mod "build\dist\*.jar") nimbus\
}

$version = [regex]::Match((Get-Content updater.py -Raw), 'VERSION = "([^"]+)"').Groups[1].Value
$vparts = ($version -split '\.') | ForEach-Object { [int]($_ -replace '\D', '') }
while ($vparts.Count -lt 4) { $vparts += 0 }
$vtuple = "($($vparts[0]), $($vparts[1]), $($vparts[2]), $($vparts[3]))"
$vstr = "$($vparts[0]).$($vparts[1]).$($vparts[2]).$($vparts[3])"

function Write-VersionInfo([string]$OutPath, [string]$Desc, [string]$InternalName, [string]$OriginalName) {
	$content = @"
# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=$vtuple,
    prodvers=$vtuple,
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo(
      [
        StringTable(
          '040904B0',
          [
            StringStruct('CompanyName', 'Nimbus Client'),
            StringStruct('FileDescription', '$Desc'),
            StringStruct('FileVersion', '$vstr'),
            StringStruct('InternalName', '$InternalName'),
            StringStruct('LegalCopyright', 'Copyright (c) 2026 Nimbus Client'),
            StringStruct('OriginalFilename', '$OriginalName'),
            StringStruct('ProductName', 'Nimbus Client'),
            StringStruct('ProductVersion', '$vstr')
          ]
        )
      ]
    ),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"@
	New-Item -ItemType Directory -Force (Split-Path $OutPath) | Out-Null
	[System.IO.File]::WriteAllText($OutPath, $content, $utf8)
}

function Sign-Exe([string]$Path) {
	if (-not $env:NIMBUS_SIGN_PFX -and -not $env:NIMBUS_SIGN_THUMBPRINT) { return }
	$signtool = Get-Command signtool.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source
	if (-not $signtool) {
		$signtool = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin\*\x64\signtool.exe" -ErrorAction SilentlyContinue |
			Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName
	}
	if (-not $signtool) { throw "signtool.exe not found (install Windows SDK Signing Tools)" }
	$ts = if ($env:NIMBUS_SIGN_TIMESTAMP) { $env:NIMBUS_SIGN_TIMESTAMP } else { "http://timestamp.digicert.com" }
	$args = @("sign", "/fd", "SHA256", "/tr", $ts, "/td", "SHA256", "/d", "Nimbus Client", "/du", "https://github.com/watrak77-prog/nimbus-launcher")
	if ($env:NIMBUS_SIGN_PFX) {
		$args += @("/f", $env:NIMBUS_SIGN_PFX)
		if ($env:NIMBUS_SIGN_PASS) { $args += @("/p", $env:NIMBUS_SIGN_PASS) }
	} else {
		$args += @("/sha1", $env:NIMBUS_SIGN_THUMBPRINT)
	}
	$args += $Path
	& $signtool @args
	if ($LASTEXITCODE -ne 0) { throw "signtool failed for $Path" }
	Write-Host "Signed $Path"
}

$launcherVerFile = Join-Path $PSScriptRoot "build\version_launcher.txt"
$setupVerFile = Join-Path $PSScriptRoot "build\version_setup.txt"
Write-VersionInfo $launcherVerFile "Nimbus Client Launcher for Minecraft" "NimbusLauncher" "NimbusLauncher.exe"
Write-VersionInfo $setupVerFile "Nimbus Client Installer for Windows" "NimbusSetup" "NimbusSetup.exe"

# update-source.txt (owner/repo) turns on self-update from that repository's releases.
$extra = @()
if (Test-Path update-source.txt) { $extra = @("--add-data", "update-source.txt;.") }
python -m PyInstaller --noconfirm --noupx --onefile --windowed --name NimbusLauncher --icon nimbus.ico `
	--version-file $launcherVerFile --add-data "ui;ui" --add-data "nimbus;nimbus" @extra app.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
Copy-Item dist\NimbusLauncher.exe . -Force
Sign-Exe (Join-Path $PSScriptRoot "NimbusLauncher.exe")
Write-Host "NimbusLauncher.exe ready ($version)"

# NimbusSetup.exe: installs the launcher as a Windows app (Start menu, Settings > Apps, uninstaller).
New-Item -ItemType Directory -Force setup_payload | Out-Null
Copy-Item NimbusLauncher.exe setup_payload\ -Force
[System.IO.File]::WriteAllText((Join-Path $PSScriptRoot "setup_payload\version.txt"), $version, $utf8)
python -m PyInstaller --noconfirm --noupx --onefile --windowed --name NimbusSetup --icon nimbus.ico `
	--version-file $setupVerFile --add-data "setup_payload;payload" --add-data "ui\setup.html;ui" --add-data "ui\fonts;ui\fonts" nimbus_setup.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller (setup) failed" }
Copy-Item dist\NimbusSetup.exe . -Force
Sign-Exe (Join-Path $PSScriptRoot "NimbusSetup.exe")
Write-Host "NimbusSetup.exe ready ($version)"
