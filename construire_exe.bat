@echo off
rem Fabrique l'executable autonome dans dist\MicroScope Studio
setlocal
cd /d "%~dp0"

echo [1/3] Installation de PyInstaller...
python -m pip install --upgrade pyinstaller || goto :err

echo [2/3] Generation de l'icone...
python tools\make_icon.py || goto :err

echo [3/3] Compilation de l'application...
python -m PyInstaller --noconfirm --clean --windowed ^
  --name "MicroScope Studio" ^
  --icon "app\assets\icon.ico" ^
  --add-data "app\ui\theme_sombre.qss;app\ui" ^
  --add-data "app\ui\theme_clair.qss;app\ui" ^
  --add-data "app\assets;app\assets" ^
  --collect-submodules comtypes ^
  --collect-submodules pygrabber ^
  microscope_studio.py || goto :err

echo.
echo Termine : "dist\MicroScope Studio\MicroScope Studio.exe"
echo Le dossier dist peut etre copie tel quel sur un autre PC.
pause
exit /b 0

:err
echo.
echo Le build a echoue. Lisez les messages ci-dessus.
pause
exit /b 1
