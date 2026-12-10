@echo off
cd /d "%~dp0"
if not exist .venv (
  python -m venv .venv || exit /b 1
  .venv\Scripts\pip install --upgrade pip
  .venv\Scripts\pip install -r requirements.txt || exit /b 1
)
.venv\Scripts\python main.py %*
