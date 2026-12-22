@echo off
set PYTHONUTF8=1
cd /d "%~dp0"
rem "pythonw" on PATH can be a different Python than "python", so use the pythonw next to the one that has the packages.
set "PYW="
for /f "delims=" %%P in ('python -c "import app, kilo_ui, sys, pathlib; print(pathlib.Path(sys.executable).with_name('pythonw.exe'))" 2^>last-error.txt') do set "PYW=%%P"
if not defined PYW goto failed
start "" "%PYW%" app.py 2>last-error.txt
exit /b 0
:failed
echo Kilo Runner could not start:
echo.
type last-error.txt
echo.
pause
exit /b 1
