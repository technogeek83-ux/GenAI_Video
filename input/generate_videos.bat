@echo off
rem Drag one or more prompt .txt files onto this file to generate videos.
rem Each video takes about 6-10 minutes. Options such as --seconds 8 can be added
rem by running batch_videos.py from a terminal instead.
if "%~1"=="" (
    echo Drag one or more prompt .txt files onto this file.
    echo Example: petals_video.txt
) else (
    python "%~dp0..\batch_videos.py" %*
)
pause
