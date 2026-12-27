@echo off
rem Runs the pipeline CLI inside the project's own Python environment.
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" call setup.cmd || exit /b 1
".venv\Scripts\python.exe" -m selfheal %*
