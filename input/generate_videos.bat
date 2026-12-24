@echo off
rem Drag one or more prompt .txt files onto this file. Results go to output\batch.
if "%~1"=="" (
    echo Drag one or more prompt .txt files onto this file.
    echo Example: petals_video.txt
    pause
    exit /b
)
call "%~dp0..\setup\python.bat" || (pause & exit /b 1)
rem python -m needs the project folder; dragged files arrive as full paths.
pushd "%~dp0.."
%PY% -m cli videos %*
popd
pause
