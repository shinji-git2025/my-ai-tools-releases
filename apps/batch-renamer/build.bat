@echo off
setlocal
set "BUILD_WORK="
pushd "%~dp0" || exit /b 1
py -3.12 -m pip install -r requirements.txt
if errorlevel 1 goto failed
if not defined TEMP goto temp_failed
set "BUILD_WORK=%TEMP%\BatchRenamer-%RANDOM%-%RANDOM%"
mkdir "%BUILD_WORK%"
if errorlevel 1 goto temp_failed
py -3.12 -m PyInstaller --noconfirm --workpath "%BUILD_WORK%" --onefile --windowed --collect-data openpyxl --name BatchRenamer --version-file version-info.txt main.py
if errorlevel 1 goto failed
if not exist "dist\BatchRenamer.exe" goto failed
rmdir /s /q "%BUILD_WORK%"
echo Built "%CD%\dist\BatchRenamer.exe"
popd
exit /b 0

:temp_failed
echo Could not create a new build folder in TEMP.

:failed
if defined BUILD_WORK if exist "%BUILD_WORK%\" echo Build workspace: "%BUILD_WORK%"
echo Build failed. Check the messages above.
popd
exit /b 1
