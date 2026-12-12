@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
set "PYTHONHOME="
set "PYTHONPATH="
set "QT_PLUGIN_PATH="
set "QT_QPA_PLATFORM_PLUGIN_PATH="
set "PY=.venv\Scripts\python.exe"
call run.cmd --setup-only || goto :failed
"%PY%" -m pip install --disable-pip-version-check pyinstaller==6.22.3 || goto :failed
"%PY%" -m scripts.make_icon || goto :failed
rem Keep Anaconda and other applications' DLL directories out of binary discovery.
set "PATH=%CD%\.venv\Scripts;%SystemRoot%\System32;%SystemRoot%;%SystemRoot%\System32\Wbem"
"%PY%" -m PyInstaller --noconfirm --workpath build\windows scripts\QuotaDashboard.spec || goto :failed
echo Ready: dist\QuotaDashboard\QuotaDashboard.exe
echo Keep the entire QuotaDashboard folder together.
popd
exit /b 0

:failed
echo Packaging failed. Close any running copy of the packaged app before rebuilding.
popd
exit /b 1
