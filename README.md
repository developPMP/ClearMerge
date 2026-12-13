# ClearMerge

Comparador de carpetas y archivos. Compara dos carpetas con todas sus subcarpetas, y sus archivos lado a lado, al estilo de Meld.
Para Windows 11 y macOS.

## Requisitos

- **Python 3.10 o superior.** En Windows, desde [python.org](https://www.python.org/downloads/);
  si el instalador muestra la casilla "Add python.exe to PATH", márcala.
- **PySide6** (`PySide6-Essentials`), la única librería externa. Lo demás ya viene con Python.

No hace falta instalar PySide6 a mano: los lanzadores lo hacen la primera vez que se abren (requiere
internet), en un entorno propio que no modifica tu Python.

### Instalación manual en Windows (opcional)

En una terminal abierta en la carpeta del proyecto:

```
py -m pip install -r requirements.txt
py comparador.py
```

En Mac usa `ClearMerge.command`: el Python de Homebrew suele rechazar las instalaciones directas con
`pip` (error `externally-managed-environment`), y el lanzador lo evita con su propio entorno.

## Abrir

| Sistema | Cómo |
|---|---|
| Windows 11 | Doble clic en `ClearMerge.bat`, o arrastra dos carpetas encima |
| macOS | Doble clic en `ClearMerge.command` |

También acepta dos carpetas o dos archivos: `ClearMerge.bat A B` o `./ClearMerge.command A B`.

Para llevarlo a otro equipo, copia la carpeta **sin** `.venv` ni `.venv-windows`: cada equipo crea el suyo.

La versión aparece en el título de la ventana y en el menú, junto a **Archivo**. Si actualizas el código con ClearMerge abierto, ciérralo y
vuelve a abrirlo para usar la versión nueva.

## Vista de carpetas

- Elige o arrastra las carpetas A y B y presiona **Comparar**.
- El nombre tachado indica que el elemento falta en ese lado.
- **Copiar A → B / Copiar B → A** (siempre origen → destino) copia archivos o carpetas completas y crea las subcarpetas que falten.
  Solo pregunta si va a sobrescribir algo.
- **⟳ Refrescar** (F5) vuelve a comparar. Si tienes archivos fusionados sin guardar, ofrece guardarlos antes.
- **Eliminar** envía a la papelera.
- Doble clic en un archivo abre sus diferencias.

## Vista de archivo

- Las **flechas** del centro pasan ese bloque al otro lado.
  Con **Mayús + clic** lo agregan debajo, sin reemplazar lo que había.
- Puedes **escribir en cualquiera de los dos lados**; las diferencias se recalculan solas.
- **Archivo completo** deja un lado idéntico al otro, o lo crea si no existe.
- Nada cambia en el disco hasta que presionas **Guardar**. Mientras tanto, la lista de carpetas muestra
  el archivo como "● Igual, sin guardar"; al guardarlo, desaparece de las diferencias.

| Acción | Windows | Mac |
|---|---|---|
| Cambio anterior / siguiente | Alt+↑ / Alt+↓ (o F7 / F8) | ⌘⌥↑ / ⌘⌥↓ (o F7 / F8) |
| Pasar a B / pasar a A | Alt+→ / Alt+← | ⌘⌥→ / ⌘⌥← |
| Guardar | Ctrl+S | ⌘S |
| Deshacer | Ctrl+Z | ⌘Z |
| Volver a leer | F5 | F5 |
| Cerrar pestaña | Ctrl+W | ⌘W |

## Límites

- Los archivos binarios y los de más de 10 MB no se abren: se copian completos desde la vista de carpetas.
- Los enlaces simbólicos no se siguen; se compara a dónde apuntan.
- Lo que coincide con **Ignorar** (`.git`, `target`, `node_modules`…) no se compara ni se copia.

## Código

| Archivo | Contenido |
|---|---|
| `nucleo.py` | Lógica sin interfaz: comparar, alinear, copiar, guardar |
| `vista_carpetas.py`, `vista_archivo.py` | Las dos vistas |
| `comparador.py`, `comun.py` | Ventana principal y piezas compartidas |
| `anterior/comparador_tkinter.py` | Versión anterior, solo como respaldo |

Pruebas en Mac: `.venv/bin/python -m unittest discover -s pruebas`

Pruebas en Windows: `.venv-windows\Scripts\python -m unittest discover -s pruebas`
