#!/bin/bash
# ClearMerge para Mac. La primera vez prepara el entorno (necesita internet).
# Uso: doble clic, o en la terminal:  ./ClearMerge.command CARPETA_A CARPETA_B
aqui="$(cd "$(dirname "$0")" && pwd)"
entorno="$aqui/.venv"
if [ ! -f "$entorno/listo" ]; then
    echo "Preparando ClearMerge por primera vez. Puede tardar unos minutos..."
    python3 -m venv "$entorno" || { echo "Se necesita Python 3.10 o superior."; exit 1; }
    "$entorno/bin/python" -m pip install --disable-pip-version-check -r "$aqui/requirements.txt" || exit 1
    touch "$entorno/listo"
fi
exec "$entorno/bin/python" "$aqui/comparador.py" "$@"
