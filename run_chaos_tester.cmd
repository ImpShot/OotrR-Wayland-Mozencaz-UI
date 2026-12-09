@echo off
setlocal
set "ROOT=%~dp0"
set "PYTHONPATH=%ROOT%src;%PYTHONPATH%"
if exist "%ROOT%.venv\Scripts\python.exe" (
    "%ROOT%.venv\Scripts\python.exe" -m oot_rando.chaos_tester %*
    exit /b %ERRORLEVEL%
)
python -m oot_rando.chaos_tester %*
