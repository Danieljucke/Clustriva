@echo off
rem Clustriva launcher for Windows.
rem   run_windows.bat                                  starts with the default state folder (%USERPROFILE%\.clustriva)
rem   run_windows.bat --state "D:\My State" --port 8765 --no-browser
rem Arguments are passed to "python -m src". Developer overrides (optional):
rem   CLUSTRIVA_PYTHON     path to a specific python.exe (3.10 or newer)
rem   CLUSTRIVA_NO_PAUSE   set to 1 to skip the closing prompt (used by automated tests)
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
set "PYEXE="
set "PYARGS="
set "RC=1"

if defined CLUSTRIVA_PYTHON goto :use_override
where py >nul 2>&1
if errorlevel 1 goto :try_python
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if errorlevel 1 goto :try_python
set "PYEXE=py"
set "PYARGS=-3"
goto :run

:try_python
where python >nul 2>&1
if errorlevel 1 goto :no_python
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if errorlevel 1 goto :no_python
set "PYEXE=python"
goto :run

:use_override
"%CLUSTRIVA_PYTHON%" -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if errorlevel 1 goto :no_python
set "PYEXE=%CLUSTRIVA_PYTHON%"
goto :run

:no_python
echo Python 3.10 or newer was not found.
echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH",
echo then run this launcher again.
goto :finish

:run
"%PYEXE%" %PYARGS% -m src %*
set "RC=%errorlevel%"
if "%RC%"=="2" echo Clustriva did not start: another instance is using this state folder. Close it first, or choose another --state folder.
if "%RC%"=="3" echo Clustriva did not start: the port is unavailable. Use another --port, or 0 for an automatic port.
if "%RC%"=="4" echo Clustriva did not start: test mode requires an explicit --state folder.

:finish
echo.
echo Clustriva has stopped.
if not defined CLUSTRIVA_NO_PAUSE (
    echo Press any key to close this window.
    pause >nul
)
exit /b %RC%
