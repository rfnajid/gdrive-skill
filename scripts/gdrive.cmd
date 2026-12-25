@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
set "VENV_PY=%SCRIPT_DIR%..\.venv\Scripts\python.exe"
if not exist "%VENV_PY%" (
    echo Error: Skill virtual environment not found at "%VENV_PY%". Run "%SCRIPT_DIR%setup.ps1" first. 1>&2
    exit /b 2
)
"%VENV_PY%" "%SCRIPT_DIR%gdrive.py" %*
exit /b %ERRORLEVEL%
