@echo off
rem Debug launcher: keeps console open so you can see error messages.
rem Use this if start.bat / the desktop shortcut shows nothing.
set "ROOT=%~dp0"
"%ROOT%.venv\Scripts\python.exe" "%ROOT%src\app.py"
pause
