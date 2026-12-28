#!/bin/sh
# Doble clic para instalar Minibia Assist como app en ~/Applications.
# Si macOS lo bloquea por venir de internet: clic derecho > Abrir.
echo "Instalando Minibia Assist..."
cd "$(dirname "$0")" || { echo "ERROR: no pude entrar en la carpeta del instalador."; echo "Pulsa Enter para cerrar."; read _; exit 1; }
if [ ! -f install_minibia_assist.py ]; then
  echo "ERROR: falta install_minibia_assist.py junto a este archivo."
  echo "Pulsa Enter para cerrar."; read _; exit 1
fi
PY="$HOME/Library/Application Support/Minibia Assist/runtime/.venv/bin/python"
[ -x "$PY" ] || PY="$HOME/Documents/minibia-bot/.venv/bin/python"
[ -x "$PY" ] || PY=/usr/bin/python3
echo "Usando Python: $PY"
"$PY" -u install_minibia_assist.py
code=$?
echo ""
if [ $code -ne 0 ]; then
  echo "La instalación NO se completó (código $code). Haz una captura de esta ventana y pásala."
else
  echo "Instalación terminada."
fi
echo "Pulsa Enter para cerrar."
read _
exit $code
