@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%SystemRoot%\System32" || exit /b 1
set "MODE=install"
if /I "%~n0"=="Start" set "MODE=start"
if not exist "%~dp0deploy.py" goto missing
set "PYEXE="
set "OLDCP="
for /f "tokens=2 delims=:" %%C in ('chcp') do set "OLDCP=%%C"
chcp 65001 >nul
for /f "delims=" %%P in ('py -3 -I -B -X utf8 -c "import sys; print(sys.executable if sys.version_info >= (3,10) else str())" 2^>nul') do set "PYEXE=%%P"
if defined PYEXE if exist "%PYEXE%" goto launch
set "PYEXE="
for /f "delims=" %%P in ('python -I -B -X utf8 -c "import sys; print(sys.executable if sys.version_info >= (3,10) else str())" 2^>nul') do set "PYEXE=%%P"
if not defined PYEXE goto needpython
if not exist "%PYEXE%" goto needpython
:launch
"%PYEXE%" -I -B -X utf8 "%~dp0deploy.py" %MODE%
set "CODE=%ERRORLEVEL%"
goto finish
:needpython
echo Install Python 3.10 or later with venv and pip, then retry.
set "CODE=1"
:finish
if defined OLDCP chcp %OLDCP% >nul
echo.
pause
exit /b %CODE%
:missing
echo Extract the whole ZIP first. Keep all files together.
pause
exit /b 1
