@echo off
rem Fabrique le programme d'installation (dist\MicroScope Studio Setup 1.2.0.exe)
setlocal
cd /d "%~dp0"

set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" (
    echo Inno Setup est introuvable.
    echo Installez-le avec :
    echo     winget install --id JRSoftware.InnoSetup --exact
    pause
    exit /b 1
)

if not exist "dist\MicroScope Studio\MicroScope Studio.exe" (
    echo L'application n'existe pas encore : fabrication en cours...
    call construire_exe.bat
    if errorlevel 1 goto :err
)

echo Fabrication du programme d'installation...
"%ISCC%" installateur.iss
if errorlevel 1 goto :err

echo.
echo Installeur pret : dist\MicroScope Studio Setup 1.2.0.exe
pause
exit /b 0

:err
echo.
echo La fabrication de l'installeur a echoue. Lisez les messages ci-dessus.
pause
exit /b 1
