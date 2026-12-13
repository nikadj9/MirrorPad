# Сборка MirrorPad.exe (PyInstaller, onedir).
# Запуск:  powershell -ExecutionPolicy Bypass -File build-exe.ps1
# Результат: портативная папка dist\MirrorPad (exe + engine + MirrorPad.cmd).
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# 1. Виртуальное окружение для сборки (отдельное от usb-venv).
if (-not (Test-Path "build-venv\Scripts\python.exe")) {
    Write-Host "Создаю build-venv…"
    python -m venv build-venv
}

# 2. PyInstaller в build-venv (идемпотентно).
$pyi = "build-venv\Scripts\pyinstaller.exe"
if (-not (Test-Path $pyi)) {
    Write-Host "Ставлю pyinstaller…"
    & build-venv\Scripts\pip.exe install pyinstaller
    if ($LASTEXITCODE -ne 0) { throw "pip install pyinstaller завершился с ошибкой" }
}

# 3. Сборка onedir (оконное приложение, engine не бандлим).
Write-Host "Собираю MirrorPad…"
& $pyi --noconfirm --windowed --name MirrorPad --icon mirrorpad.ico --distpath dist --workpath build mirrorpad.pyw
if ($LASTEXITCODE -ne 0) { throw "pyinstaller завершился с ошибкой" }

# 4. Копирую движок и .cmd-лаунчер рядом с exe (если ещё нет).
if (-not (Test-Path "dist\MirrorPad\engine")) {
    Write-Host "Копирую engine… (может занять пару минут)"
    Copy-Item -Recurse "engine" "dist\MirrorPad\engine"
}
Copy-Item -Force "MirrorPad.cmd" "dist\MirrorPad\MirrorPad.cmd"
Copy-Item -Force "mirrorpad.ico" "dist\MirrorPad\mirrorpad.ico"

# 5. Итог.
$size = (Get-ChildItem -Recurse "dist\MirrorPad" | Measure-Object -Property Length -Sum).Sum
Write-Host ""
Write-Host "Готово: $(Join-Path $PWD 'dist\MirrorPad\MirrorPad.exe')"
Write-Host ("Размер папки: {0:N1} МБ" -f ($size / 1MB))