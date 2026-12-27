@echo off
rem Creates the virtual environment and installs pinned dependencies. Needs internet once.
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (py -3.11 -m venv .venv || python -m venv .venv) || exit /b 1
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt || exit /b 1
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check --no-deps -e . || exit /b 1
