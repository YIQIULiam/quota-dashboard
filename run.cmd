@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
set "PYTHONHOME="
set "PYTHONPATH="
set "QT_PLUGIN_PATH="
set "QT_QPA_PLATFORM_PLUGIN_PATH="
set "PY=.venv\Scripts\python.exe"
set "PYW=.venv\Scripts\pythonw.exe"

if exist "%PY%" goto :check
echo Creating a local Python environment...
py -3.12 -c "import venv" >nul 2>&1
if not errorlevel 1 (
    py -3.12 -m venv .venv || goto :failed
    goto :check
)
py -3 -c "import sys, venv; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 (
    py -3 -m venv .venv || goto :failed
    goto :check
)
python -c "import sys, venv; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if errorlevel 1 (
    echo Install 64-bit Python 3.12 from https://www.python.org/downloads/windows/ and retry.
    goto :failed
)
python -m venv .venv || goto :failed

:check
"%PY%" -c "import sys; sys.exit(sys.version_info < (3, 10))" || goto :broken
if not exist "%PYW%" goto :broken
call :check_deps >nul 2>&1
if not errorlevel 1 goto :ready
echo Installing Quota Dashboard dependencies...
"%PY%" -m pip install --disable-pip-version-check -r requirements.txt || goto :failed
call :check_deps || goto :broken

:ready
if /i "%~1"=="--setup-only" goto :done
if not exist main.py goto :failed
start "" "%PYW%" "main.py" || goto :failed

:done
popd
exit /b 0

:check_deps
rem Runtime dependencies are pinned as name==version, one per line.
"%PY%" -c "from pathlib import Path; from importlib.metadata import version; import sys, psutil, yaml; from PySide6 import QtCore, QtGui, QtWidgets; sys.exit(any(version(p) != v for p,v in (line.split('==') for line in Path('requirements.txt').read_text().splitlines() if line.strip())))"
exit /b %errorlevel%

:broken
echo Check the .venv folder and the Microsoft Visual C++ x64 runtime.
echo To recreate a broken environment, rename .venv and run this script again.
echo Use standard Python 3.12 x64 to avoid Anaconda DLL conflicts.
:failed
echo Quota Dashboard setup or launch failed.
popd
if /i not "%~1"=="--setup-only" pause
exit /b 1
