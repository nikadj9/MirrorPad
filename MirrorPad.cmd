@echo off
rem Запуск MirrorPad без окна консоли.
cd /d "%~dp0"
if exist "%~dp0MirrorPad.exe" (
    start "" "%~dp0MirrorPad.exe"
) else (
    start "" pythonw.exe "%~dp0mirrorpad.pyw"
)
