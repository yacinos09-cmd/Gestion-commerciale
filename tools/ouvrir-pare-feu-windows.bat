@echo off
REM Ouvre le port 8000 dans le pare-feu Windows (reseaux prives uniquement).
REM Clic droit > "Executer en tant qu'administrateur".
netsh advfirewall firewall add rule name="RegieMedia (port 8000)" dir=in action=allow protocol=TCP localport=8000 profile=private
if errorlevel 1 (
  echo Echec : lancez ce fichier en tant qu'administrateur.
) else (
  echo Port 8000 ouvert pour les reseaux prives.
)
pause
