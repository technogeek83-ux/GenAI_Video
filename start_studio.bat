@echo off
rem Starts Video Studio and opens it in its own app window. Keep this window open while you work.
rem Already running? This just opens another studio window and closes itself.
cd /d "%~dp0"
python video_studio.py %*
if errorlevel 3 exit /b 0
pause
