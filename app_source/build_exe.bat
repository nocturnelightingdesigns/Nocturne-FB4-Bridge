@echo off
setlocal
cd /d "%~dp0"
echo Building Nocturne FB4 Bridge.exe - this takes about a minute...
echo ===== build started %date% %time% ===== > build_log.txt
py -3 -m pip install --upgrade pyinstaller >> build_log.txt 2>&1
if errorlevel 1 (
  echo pip failed, see build_log.txt
  echo ===== FAILED: pip ===== >> build_log.txt
  pause
  exit /b 1
)
py -3 -m PyInstaller --noconfirm --clean --onefile --windowed --name "Nocturne FB4 Bridge" ^
  --icon "%~dp0nocturne_fb4\nocturne_fb4.ico" --add-data "%~dp0nocturne_fb4\nocturne_fb4.ico;." ^
  --distpath dist --workpath build --specpath build run_app.py >> build_log.txt 2>&1
if errorlevel 1 (
  echo Build failed, see build_log.txt
  echo ===== FAILED: pyinstaller ===== >> build_log.txt
  pause
  exit /b 1
)
copy /y "dist\Nocturne FB4 Bridge.exe" "..\Nocturne FB4 Bridge.exe" >> build_log.txt 2>&1
echo ===== BUILD OK ===== >> build_log.txt
echo Done: "Nocturne FB4 Bridge.exe" is in the Nocturne FB4 Bridge folder.
timeout /t 5 >nul
