@echo off
rem Used by start_studio.bat. Makes sure ffmpeg (needed for "Export cut") is installed, using
rem winget, which comes with Windows. winget shows its own terms; answer them in this window.
set "WINGET_LINKS=%LOCALAPPDATA%\Microsoft\WinGet\Links"
where ffmpeg >nul 2>&1 && exit /b 0
if exist "%WINGET_LINKS%\ffmpeg.exe" (
    set "PATH=%PATH%;%WINGET_LINKS%"
    exit /b 0
)
where winget >nul 2>&1 || (
    echo ffmpeg is needed for "Export cut", and winget is not available to install it.
    echo Install ffmpeg from https://ffmpeg.org/download.html, then restart the studio.
    exit /b 1
)
echo ffmpeg is needed for "Export cut". Installing it with winget ^(about 100 MB, one time^) ...
winget install --id Gyan.FFmpeg --exact --source winget
set "PATH=%PATH%;%WINGET_LINKS%"
where ffmpeg >nul 2>&1 && (echo ffmpeg is installed. & exit /b 0)
echo ffmpeg could not be installed. The studio still works, but "Export cut" stays off.
exit /b 1
