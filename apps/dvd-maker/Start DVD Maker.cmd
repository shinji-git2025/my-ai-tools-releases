@echo off
setlocal
set "APP=%~dp0"
set "PATH=%APP%tools;%SystemRoot%\System32;%SystemRoot%"
set "TCL_LIBRARY=%APP%runtime\tcl\tcl8.6"
set "TK_LIBRARY=%APP%runtime\tcl\tk8.6"
set "PYTHONIOENCODING=utf-8"
"%APP%runtime\python.exe" -X utf8 "%APP%app.py" %*
if errorlevel 1 pause
