@echo off
rem Launches the OoTR Live Logic & Memory Debugger GUI on Windows.
rem For a zero-Python shareable .exe, run packaging\build_logic_debugger_windows.cmd
cd /d "%~dp0"
set PYTHONPATH=%~dp0src
if exist "build\venv-windows\Scripts\python.exe" (
    "build\venv-windows\Scripts\python.exe" -m oot_rando.debugger %*
) else (
    python -m oot_rando.debugger %*
)
if errorlevel 1 pause
