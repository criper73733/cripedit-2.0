@echo off
setlocal
cd /d "%~dp0"

set "PYTHON="
set "PYTHON_ARGS="
if exist ".venv\Scripts\python.exe" set "PYTHON=%~dp0.venv\Scripts\python.exe"
if not defined PYTHON if exist ".venv-2\Scripts\python.exe" set "PYTHON=%~dp0.venv-2\Scripts\python.exe"
if not defined PYTHON if exist "venv\Scripts\python.exe" set "PYTHON=%~dp0venv\Scripts\python.exe"

if not defined PYTHON (
    where py >nul 2>nul
    if not errorlevel 1 (
        set "PYTHON=py"
        set "PYTHON_ARGS=-3"
    )
)

if not defined PYTHON (
    where python >nul 2>nul
    if not errorlevel 1 set "PYTHON=python"
)

if not defined PYTHON (
    echo Python 3.11+ was not found. Install Python and enable the Python launcher or add Python to PATH.
    exit /b 1
)

"%PYTHON%" %PYTHON_ARGS% -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>nul
if errorlevel 1 (
    echo A working Python 3.11+ interpreter was not found. Install Python and disable the Microsoft Store execution alias if needed.
    exit /b 1
)

"%PYTHON%" %PYTHON_ARGS% -c "import customtkinter, PIL, numpy, google.genai" >nul 2>nul
if errorlevel 1 (
    echo Project dependencies are missing. Install them with:
    echo "%PYTHON%" %PYTHON_ARGS% -m pip install -r requirements.txt
    exit /b 1
)

where ffmpeg >nul 2>nul
if errorlevel 1 (
    echo ffmpeg was not found. Install FFmpeg and add it to PATH, then try again.
    exit /b 1
)

where ffprobe >nul 2>nul
if errorlevel 1 (
    echo ffprobe was not found. Install FFmpeg and add it to PATH, then try again.
    exit /b 1
)

"%PYTHON%" %PYTHON_ARGS% src\main.py %*
set "EXIT_CODE=%ERRORLEVEL%"
endlocal & exit /b %EXIT_CODE%