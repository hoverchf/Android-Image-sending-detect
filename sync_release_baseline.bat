@echo off
setlocal
cd /d "%~dp0"

echo Syncing v2.9.0 baseline to release/ ...

if not exist release mkdir release
if not exist release\references mkdir release\references

if not exist release mkdir release
if not exist release\references mkdir release\references

robocopy references\mtk release\references\mtk /E /NFL /NDL /NJH /NJS /nc /ns /np >nul
robocopy references\qualcomm release\references\qualcomm /E /NFL /NDL /NJH /NJS /nc /ns /np >nul
if not exist release\config.yaml (
  copy /Y config.yaml release\config.yaml
)

echo.
echo Release baseline synced.
echo   release\config.yaml
echo   release\references\mtk\
echo   release\references\qualcomm\
echo.
echo Version: see detect.py VERSION (2.9.0)
echo Docs:    docs\RELEASE_v2.9.0.md
echo.
echo To rebuild exe: build_exe.bat
