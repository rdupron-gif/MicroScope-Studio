@echo off
rem Lancement de MicroScope Studio en mode developpement
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo Python n'est pas installe ou n'est pas dans le PATH.
    pause
    exit /b 1
)

python -c "import PySide6, cv2, numpy" >nul 2>nul
if errorlevel 1 (
    echo Installation des dependances...
    python -m pip install --user -r requirements.txt || goto :err
)

python microscope_studio.py
exit /b 0

:err
echo.
echo L'installation des dependances a echoue.
pause
exit /b 1
