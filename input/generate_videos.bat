@echo off
rem Drag one or more prompt .txt files onto this file. Results go to output\batch.
if "%~1"=="" (
    echo Drag one or more prompt .txt files onto this file.
    echo Example: petals_video.txt
    pause
    exit /b
)
call "%~dp0..\cli\python.bat" || (pause & exit /b 1)
%PY% "%~dp0..\batch_videos.py" %*
pause
