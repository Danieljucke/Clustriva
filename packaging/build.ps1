# Builds the Windows release candidate from one version source: src/__init__.py.
#
# Usage (PowerShell, from the repository root):
#   .\packaging\build.ps1 -OutDir "D:\clustriva-release\0.6.0" -BuildPython "<venv>\Scripts\python.exe"
#
# -OutDir must not exist yet: an existing release folder is never overwritten.
# The output folder receives the portable ZIP, the installer, THIRD_PARTY_NOTICES.md and SHA256SUMS.txt.
param(
    [Parameter(Mandatory = $true)][string]$OutDir,
    [Parameter(Mandatory = $true)][string]$BuildPython,
    [string]$Iscc = 'C:\Program Files (x86)\Inno Setup 6\ISCC.exe'
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$icon = Join-Path $root 'packaging\Clustriva.ico'
$versionLine = Select-String -Path (Join-Path $root 'src\__init__.py') -Pattern "__version__\s*=\s*'([^']+)'"
if (-not $versionLine) { throw 'src/__init__.py does not define __version__' }
$version = $versionLine.Matches[0].Groups[1].Value
$parts = $version.Split('.')
if ($parts.Count -ne 3) { throw "Version must be MAJOR.MINOR.PATCH, found '$version'" }

if (Test-Path $OutDir) { throw "Output folder already exists and will not be overwritten: $OutDir" }
if (-not (Test-Path $BuildPython)) { throw "Build interpreter not found: $BuildPython" }
if (-not (Test-Path $Iscc)) { throw "Inno Setup compiler not found: $Iscc" }
if (-not (Test-Path $icon)) { throw "Application icon not found: $icon" }

$work = Join-Path ([IO.Path]::GetTempPath()) ("clustriva-build-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $work | Out-Null
New-Item -ItemType Directory -Path $OutDir | Out-Null

# Executable metadata generated from the same version.
$versionFile = Join-Path $work 'version_info.txt'
@"
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=($($parts[0]),$($parts[1]),$($parts[2]),0),
    prodvers=($($parts[0]),$($parts[1]),$($parts[2]),0),
    mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([
      StringTable('040904B0', [
        StringStruct('CompanyName', 'Mélo Technology'),
        StringStruct('FileDescription', 'Clustriva local file organizer'),
        StringStruct('FileVersion', '$version'),
        StringStruct('InternalName', 'Clustriva'),
        StringStruct('OriginalFilename', 'Clustriva.exe'),
        StringStruct('ProductName', 'Clustriva'),
        StringStruct('ProductVersion', '$version')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"@ | Set-Content -Path $versionFile -Encoding utf8

$env:CLUSTRIVA_VERSION_FILE = $versionFile
$distDir = Join-Path $work 'dist'
# Native tools write progress to stderr; check the exit code instead of letting PowerShell treat that as an error.
$ErrorActionPreference = 'Continue'
& $BuildPython -m PyInstaller --noconfirm --distpath $distDir --workpath (Join-Path $work 'build') (Join-Path $PSScriptRoot 'clustriva.spec') 2>&1 | Out-Host
$pyinstallerExit = $LASTEXITCODE
$ErrorActionPreference = 'Stop'
Remove-Item Env:\CLUSTRIVA_VERSION_FILE
if ($pyinstallerExit -ne 0) { throw "PyInstaller failed with exit code $pyinstallerExit" }

$appDir = Join-Path $distDir 'Clustriva'
if (-not (Test-Path (Join-Path $appDir 'Clustriva.exe'))) { throw 'Clustriva.exe was not produced' }

$portable = Join-Path $OutDir "Clustriva-$version-portable.zip"
Compress-Archive -Path $appDir -DestinationPath $portable

$installer = Join-Path $root 'packaging\installer.iss'
& $Iscc "/DAppVersion=$version" "/DSourceDir=$appDir" "/DOutputDir=$OutDir" "/DNoticesFile=$(Join-Path $root 'THIRD_PARTY_NOTICES.md')" "/DIconFile=$icon" $installer
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed with exit code $LASTEXITCODE" }
Copy-Item (Join-Path $root 'THIRD_PARTY_NOTICES.md') $OutDir
Copy-Item (Join-Path $root 'LICENSE') $OutDir

$sums = Get-ChildItem $OutDir -File | Where-Object { $_.Extension -in '.exe', '.zip', '.md' } | Sort-Object Name | ForEach-Object {
    '{0}  {1}' -f (Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLower(), $_.Name
}
$sums | Set-Content -Path (Join-Path $OutDir 'SHA256SUMS.txt') -Encoding ascii
Write-Output "Version $version built into $OutDir"
Get-Content (Join-Path $OutDir 'SHA256SUMS.txt')
Remove-Item -Recurse -Force $work
