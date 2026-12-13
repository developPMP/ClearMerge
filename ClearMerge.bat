@echo off
rem ClearMerge para Windows 11. La primera vez prepara el entorno (necesita internet).
rem Uso: doble clic, arrastrar dos carpetas encima, o:  ClearMerge.bat CARPETA_A CARPETA_B
setlocal
set "AQUI=%~dp0"
set "ENTORNO=%AQUI%.venv-windows"
if exist "%ENTORNO%\listo" goto abrir
echo Preparando ClearMerge por primera vez. Puede tardar unos minutos...
py -3 -m venv --clear "%ENTORNO%" 2>nul || python -m venv --clear "%ENTORNO%" || goto sinpython
"%ENTORNO%\Scripts\python.exe" -m pip install --disable-pip-version-check -r "%AQUI%requirements.txt" || goto fallo
echo ok> "%ENTORNO%\listo"
:abrir
start "" "%ENTORNO%\Scripts\pythonw.exe" "%AQUI%comparador.py" %*
exit /b 0
:sinpython
echo.
echo No se encontro Python. Instala Python 3.10 o superior desde https://www.python.org/downloads/
pause
exit /b 1
:fallo
echo.
echo No se pudo instalar PySide6. Revisa la conexion a internet y vuelve a intentarlo.
pause
exit /b 1
