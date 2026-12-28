#!/bin/sh
# Doble clic para instalar Minibia Assist como app en ~/Applications.
# Si macOS lo bloquea por venir de internet: clic derecho > Abrir.
cd "$(dirname "$0")" || exit 1
exec /usr/bin/python3 install_minibia_assist.py
