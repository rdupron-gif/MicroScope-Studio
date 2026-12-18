@echo off
rem Cree un raccourci "MicroScope Studio" sur le Bureau
setlocal
cd /d "%~dp0"

set "TARGET=%~dp0dist\MicroScope Studio\MicroScope Studio.exe"
if not exist "%TARGET%" (
    echo L'executable est introuvable :
    echo   %TARGET%
    echo Lancez d'abord construire_exe.bat
    pause
    exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$s = (New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop') + '\MicroScope Studio.lnk');" ^
  "$s.TargetPath = '%TARGET%';" ^
  "$s.WorkingDirectory = Split-Path '%TARGET%';" ^
  "$s.IconLocation = '%TARGET%,0';" ^
  "$s.Description = 'Microscope USB et camera thermique';" ^
  "$s.Save(); Write-Output 'Raccourci cree sur le Bureau.'"

pause
