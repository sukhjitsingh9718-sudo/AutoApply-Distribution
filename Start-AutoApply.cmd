@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" "scripts\launch_windows.py" %*
) else (
  where py >nul 2>nul
  if errorlevel 1 (
    python "scripts\launch_windows.py" %*
  ) else (
    py -3 "scripts\launch_windows.py" %*
  )
)
if errorlevel 1 (
  echo AutoApply could not start. Check the error above and your Python installation.
  pause
)
endlocal
