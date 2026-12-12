@echo off
rem Drag one or more prompt .txt files onto this file to generate images.
if "%~1"=="" (
    echo Drag one or more prompt .txt files onto this file.
    echo Example: sportswear.txt
) else (
    python "%~dp0..\batch_images.py" %*
)
pause
