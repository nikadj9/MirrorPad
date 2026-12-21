# Windows x64, Python 3.14 x64. Result: dist\MirrorPad.
param([ValidatePattern('^MirrorPad(?:-[A-Za-z0-9]+)*$')] [string]$OutputName = 'MirrorPad')

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Invoke-Checked {
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program завершился с кодом $LASTEXITCODE" }
}

function Get-Archive {
    param([string]$Url, [string]$Name, [string]$Sha256)
    $path = Join-Path $cache $Name
    if ((Test-Path $path) -and (Get-FileHash $path).Hash -ne $Sha256) {
        Remove-Item -LiteralPath $path
    }
    if (-not (Test-Path $path)) {
        Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $path
    }
    if ((Get-FileHash $path).Hash -ne $Sha256) {
        throw "Контрольная сумма архива $Name не совпадает"
    }
    return $path
}

$cache = Join-Path $PSScriptRoot 'build\downloads'
New-Item -ItemType Directory -Force $cache | Out-Null
$buildPython = Join-Path $PSScriptRoot 'build-venv\Scripts\python.exe'
if (-not (Test-Path $buildPython)) {
    Invoke-Checked python @('-m', 'venv', 'build-venv')
}
Invoke-Checked $buildPython @('-c', "import sys, sysconfig; sys.exit(0 if sys.version_info[:2] == (3, 14) and sysconfig.get_platform() == 'win-amd64' else 'MirrorPad requires Python 3.14 x64 to build')")

$pythonVersion = '3.14.3'
$pythonArchive = "python-$pythonVersion-embeddable-amd64.zip"
$pythonZip = Get-Archive "https://www.python.org/ftp/python/$pythonVersion/$pythonArchive" $pythonArchive 'E69D3609130B1C06948620651D0F0AB2183FF978C2B174DDF3D3CAE7FF226B89'
$scrcpyVersion = '3.3.4'
$scrcpyArchive = "scrcpy-win64-v$scrcpyVersion.zip"
$scrcpyZip = Get-Archive "https://github.com/Genymobile/scrcpy/releases/download/v$scrcpyVersion/$scrcpyArchive" $scrcpyArchive 'D8A155B7C180B7CA4CDADD40712B8750B63F3AAB48CB5B8A2A39AC2D0D4C5D38'
$scrcpyLicense = Get-Archive "https://raw.githubusercontent.com/Genymobile/scrcpy/v$scrcpyVersion/LICENSE" "scrcpy-v$scrcpyVersion-LICENSE" '5E6597827749877CCA06765747BF29ED9205ED5021C6AEC1AD42373711BCDA05'

Invoke-Checked $buildPython @('-m', 'pip', 'install', 'pyinstaller==6.19.0')

$staging = Join-Path $PSScriptRoot 'build\release'
New-Item -ItemType Directory -Force $staging | Out-Null
Invoke-Checked $buildPython @('-m', 'PyInstaller', '--noconfirm', '--windowed',
    '--name', 'MirrorPad', '--icon', (Join-Path $PSScriptRoot 'mirrorpad.ico'), '--distpath', $staging,
    '--specpath', 'build', '--workpath', 'build\pyinstaller', 'mirrorpad.pyw')

$package = Join-Path $staging 'MirrorPad'
$runtime = Join-Path $package 'usb-runtime'
Expand-Archive -LiteralPath $pythonZip -DestinationPath $runtime
@('python314.zip', '.', 'Lib\site-packages', 'import site') |
    Set-Content -Encoding Ascii -LiteralPath (Join-Path $runtime 'python314._pth')
$packages = Join-Path $runtime 'Lib\site-packages'
Invoke-Checked $buildPython @('-m', 'pip', 'install', '--no-compile', '--target', $packages, 'pymobiledevice3==11.75.0')
Invoke-Checked (Join-Path $runtime 'python.exe') @('-B', '-m', 'pymobiledevice3', '--help') | Out-Null

Expand-Archive -LiteralPath $scrcpyZip -DestinationPath $package
Rename-Item -LiteralPath (Join-Path $package "scrcpy-win64-v$scrcpyVersion") -NewName 'android-tools'
Copy-Item -LiteralPath $scrcpyLicense -Destination (Join-Path $package 'android-tools\LICENSE-scrcpy.txt')
Invoke-Checked (Join-Path $package 'android-tools\scrcpy.exe') @('--version') | Out-Null

Copy-Item -Recurse 'engine' $package
Copy-Item 'MirrorPad.cmd', 'mirrorpad.ico', 'mirrorpad.png', 'LICENSE' $package

# Preserve user data from the previous build. Keep the previous package until
# the new one has passed the runtime checks and has been moved into place.
$dist = Join-Path $PSScriptRoot 'dist'
New-Item -ItemType Directory -Force $dist | Out-Null
$destination = Join-Path $dist $OutputName
$backup = Join-Path $staging ('previous-' + [guid]::NewGuid().ToString('N'))
if (Test-Path $destination) {
    foreach ($name in 'settings.json', 'screenshots', 'mirrorpad-events.log', 'usb-mode.log', 'android-mode.log') {
        $saved = Join-Path $destination $name
        if (Test-Path $saved) { Copy-Item -Recurse -LiteralPath $saved -Destination $package }
    }
    Move-Item -LiteralPath $destination -Destination $backup
}
try {
    Move-Item -LiteralPath $package -Destination $destination
} catch {
    if (Test-Path $backup) { Move-Item -LiteralPath $backup -Destination $destination }
    throw
}
if (Test-Path $backup) { Write-Host "Предыдущая сборка сохранена: $backup" }
Write-Host "Готово: $(Join-Path $destination 'MirrorPad.exe')"
