@echo off
rem Запуск MirrorPad без окна консоли.
cd /d "%~dp0"
start "" pythonw.exe "%~dp0mirrorpad.pyw"
