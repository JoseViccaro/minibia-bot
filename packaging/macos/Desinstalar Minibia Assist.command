#!/bin/sh
# Doble clic para desinstalar Minibia Assist de este Mac.
# Si macOS lo bloquea por venir de internet: clic derecho > Abrir,
# o Privacidad y seguridad > Abrir de todos modos.
echo "Desinstalando Minibia Assist..."
cd "$(dirname "$0")" || { echo "ERROR: no pude entrar en la carpeta del desinstalador."; echo "Pulsa Enter para cerrar."; read _; exit 1; }
if [ ! -f uninstall_minibia_assist.py ]; then
  echo "ERROR: falta uninstall_minibia_assist.py junto a este archivo."
  echo "Pulsa Enter para cerrar."; read _; exit 1
fi
# Python del sistema a propósito: el desinstalador borra el
# entorno del runtime, no debe correr desde dentro de él.
PY=/usr/bin/python3
[ -x "$PY" ] || PY=python3
echo "Usando Python: $PY"
"$PY" -u uninstall_minibia_assist.py
code=$?
echo ""
if [ $code -ne 0 ]; then
  echo "La desinstalación NO se completó (código $code). Haz una captura de esta ventana y pásala."
else
  echo "Desinstalación terminada."
fi
echo "Pulsa Enter para cerrar."
read _
exit $code
