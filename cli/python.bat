@echo off
rem Used by the .bat launchers. Sets PY to a Python 3.9 or newer command, installing Python with
rem winget (which comes with Windows) if there is none. The project needs no packages.
call :find && exit /b 0
where winget >nul 2>&1 || goto manual
echo Video Studio needs Python, and none was found. Installing it with winget ^(one time^) ...
echo winget shows its own terms; answer them in this window.
winget install --id Python.Python.3.13 --exact --source winget --scope user
rem The new Python is not on this window's PATH yet, so look where winget puts it.
for %%D in ("%LOCALAPPDATA%\Programs\Python\Python313" "%ProgramFiles%\Python313") do (
    if exist "%%~D\python.exe" set "PATH=%%~D;%%~D\Scripts;%PATH%"
)
call :find && (echo Python is installed. & exit /b 0)
:manual
echo Video Studio needs Python 3.9 or newer, and it could not be installed automatically.
echo Install it from https://www.python.org/downloads/ ^(tick "Add python.exe to PATH"^),
echo then double-click this file again.
exit /b 1

:find
set "PY="
py -3 -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>&1 && set "PY=py -3"
if not defined PY python -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>&1 && set "PY=python"
if defined PY exit /b 0
exit /b 1
