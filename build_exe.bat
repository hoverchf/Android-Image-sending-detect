@echo off
setlocal

cd /d "%~dp0"

echo [1/3] Installing dependencies...
py -m pip install -r requirements.txt
if errorlevel 1 goto :error

echo [2/3] Building executable...
py -m PyInstaller ^
  --noconfirm ^
  --clean ^
  --onefile ^
  --windowed ^
  --name WhatsAppImageSendDetector ^
  --add-data "config.yaml;." ^
  --add-data "references;references" ^
  --hidden-import platforms ^
  --hidden-import platforms.mtk ^
  --hidden-import platforms.qualcomm ^
  app.py
if errorlevel 1 goto :error

echo [3/3] Copying to release folder...
if not exist release mkdir release
copy /Y dist\WhatsAppImageSendDetector.exe release\
xcopy /E /I /Y references release\references
echo Done.
echo EXE: %CD%\release\WhatsAppImageSendDetector.exe
goto :eof

:error
echo Build failed.
exit /b 1
