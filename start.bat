@echo off
rem LocaTrans one-click launcher (delegates to LocaTrans.exe if present)
set "ROOT=%~dp0"
if exist "%ROOT%LocaTrans.exe" (
    start "" "%ROOT%LocaTrans.exe"
) else (
    start "" "%ROOT%.venv\Scripts\pythonw.exe" "%ROOT%src\app.py"
)
