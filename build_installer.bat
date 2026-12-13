@echo off
rem Reconstruit "Scan SC.exe" puis "Installateur Scan SC.exe". Necessite Inno Setup 6.
rem La version vient de version.py.
cd /d "%~dp0"
set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" (
  echo Inno Setup 6 est introuvable.
  exit /b 1
)
call "%~dp0build_exe.bat" || exit /b 1
set "VERSION="
"%TEMP%\scan_sc_build\venv\Scripts\python" -c "import version; print(version.VERSION)" > "%TEMP%\scan_sc_version.txt" || goto :erreur
set /p VERSION=<"%TEMP%\scan_sc_version.txt"
if not defined VERSION goto :erreur
"%ISCC%" /Q /DAppVersion=%VERSION% "%~dp0installer.iss" || goto :erreur
echo.
echo Termine : Installateur Scan SC.exe (version %VERSION%)
exit /b 0
:erreur
echo La construction de l'installateur a echoue.
exit /b 1
