@echo off
chcp 65001 >nul
title RegieMedia - Serveur
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo [ERREUR] Python n'est pas installe.
  echo Installez Python 3.11 ou plus recent depuis https://www.python.org/downloads/
  echo en cochant "Add python.exe to PATH", puis relancez ce fichier.
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo Premiere installation : creation de l'environnement...
  python -m venv .venv || goto :err
  ".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto :err
)

".venv\Scripts\python.exe" run.py %*
pause
exit /b 0

:err
echo [ERREUR] L'installation a echoue. Verifiez la connexion Internet pour la premiere installation.
pause
exit /b 1
