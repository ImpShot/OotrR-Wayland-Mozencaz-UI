@echo off
rem Builds the standalone portable Windows executable (shareable single .exe for the dev team):
rem   dist\OoTR-Logic-Debugger-windows\OoTR-Logic-Debugger.exe
setlocal
cd /d "%~dp0.."
if not exist build\venv-windows\Scripts\python.exe (
    python -m venv build\venv-windows || exit /b 1
)
set PY=build\venv-windows\Scripts\python.exe
%PY% -m pip install --disable-pip-version-check -q -c packaging\constraints.txt -r requirements.txt PyYAML pyinstaller || exit /b 1
%PY% -m PyInstaller --noconfirm --clean --distpath dist\OoTR-Logic-Debugger-windows --workpath build\pyinstaller-debugger-windows packaging\logic_debugger.spec || exit /b 1
echo.
echo Portable Windows Logic Debugger: dist\OoTR-Logic-Debugger-windows\OoTR-Logic-Debugger.exe
