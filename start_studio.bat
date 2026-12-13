@echo off
rem Starts Video Studio and opens it in its own Microsoft Edge app window. Keep this window open
rem while you work. The first run installs Python and ffmpeg if needed and asks for your Agnes API key.
rem Already running? This just opens another studio window and closes itself.
cd /d "%~dp0"
call "%~dp0cli\python.bat" || goto failed
call "%~dp0cli\ffmpeg.bat"
%PY% video_studio.py %*
if errorlevel 3 exit /b 0
pause
exit /b
:failed
pause
