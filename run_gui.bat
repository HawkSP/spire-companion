@echo off
rem Spire Companion: opens the app in its own window. First run sets up the Python environment.
rem   run_gui.bat          your own saves
rem   run_gui.bat --demo   the bundled sample run and history
cd /d "%~dp0"

if not exist ".venv\Scripts\pythonw.exe" (
    echo First run: setting up Python environment...
    python -m venv .venv || (echo Python not found. Install Python 3.11+ from python.org and try again. & pause & exit /b 1)
    ".venv\Scripts\python.exe" -m pip install -q -r requirements.txt || (echo Installing packages failed. & pause & exit /b 1)
)

start "" ".venv\Scripts\pythonw.exe" webapp.py %*
