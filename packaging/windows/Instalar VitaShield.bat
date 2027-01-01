@echo off
title Instalar VitaShield
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 "%~dp0install_vitashield_windows.py"
) else (
  where python >nul 2>nul
  if %errorlevel%==0 (
    python "%~dp0install_vitashield_windows.py"
  ) else (
    echo No encuentro Python en este PC.
    echo Instala Python 3.9 o superior desde python.org
    echo marcando "Add python.exe to PATH" y vuelve a intentarlo.
  )
)
echo.
pause
