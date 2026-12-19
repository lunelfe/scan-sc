@echo off
rem Reconstruit "Scan SC.exe" depuis les sources.
cd /d "%~dp0"
set "BUILD=%TEMP%\scan_sc_build"
if not exist "%BUILD%\venv\Scripts\python.exe" py -m venv "%BUILD%\venv" || goto :erreur
"%BUILD%\venv\Scripts\python" -m pip install -q --disable-pip-version-check pywebview pyinstaller numpy pillow edge-tts grpcio protobuf || goto :erreur
"%BUILD%\venv\Scripts\python" make_icon.py || goto :erreur
"%BUILD%\venv\Scripts\python" -m PyInstaller --noconfirm --onefile --windowed --name "Scan SC" ^
  --icon "%~dp0scan_sc.ico" --add-data "%~dp0ui.html;." --add-data "%~dp0drapeau.png;." ^
  --add-data "%~dp0catalog.json;." --add-data "%~dp0rangs_4.10.json;." --add-data "%~dp0signatures.json;." --add-data "%~dp0vaisseaux.json;." ^
  --add-data "%~dp0aide_windows.ps1;." --add-data "%~dp0overlay.html;." --add-data "%~dp0overlay_telemetrie.html;." --add-data "%~dp0corps.webp;." --add-data "%~dp0corps3d.js;." --add-data "%~dp0noms_fr.json;." --add-data "%~dp0titres_en.json;." --add-data "%~dp0reputation.json;." --collect-data certifi --collect-submodules edge_tts --collect-all grpc ^
  --distpath "%~dp0." --workpath "%BUILD%\work" --specpath "%BUILD%" application.py || goto :erreur
echo.
echo Termine : Scan SC.exe
exit /b 0
:erreur
echo La construction a echoue.
exit /b 1
