"""Piezas compartidas por las vistas: colores, atajos y tareas en segundo plano."""

import sys

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QColor, QKeySequence
from PySide6.QtWidgets import QLabel, QMessageBox, QSizePolicy

VERSION = "1.1.1"       # se muestra en el título; subirla con cada cambio que se entregue
MAC = sys.platform == "darwin"

CLARO = {
    "replace": "#dceafc", "delete": "#fbdede", "insert": "#d9f2d9", "detalle": "#a6c8f5",
    "borde": "#8fa3b8", "actual": "#e0a100", "margen": "#f4f4f4", "numero": "#8a8a8a",
    "Modificado": "#8a5a00", "Solo en A": "#b3261e", "Solo en B": "#1e7a34",
    "Tipo distinto": "#7a3fa0", "Error": "#b3261e", "tenue": "#9a9a9a", "aviso": "#fff1c2",
}
OSCURO = {
    "replace": "#1f3a57", "delete": "#552a2a", "insert": "#234a2c", "detalle": "#35669c",
    "borde": "#6f859c", "actual": "#ffc83d", "margen": "#2a2a2a", "numero": "#8f8f8f",
    "Modificado": "#f0c060", "Solo en A": "#ff8f87", "Solo en B": "#7fd493",
    "Tipo distinto": "#cfa0ef", "Error": "#ff8f87", "tenue": "#7d7d7d", "aviso": "#54461c",
}


def colores(widget):
    """Colores según el tema claro u oscuro que esté usando el sistema."""
    base = CLARO if widget.palette().base().color().lightness() > 128 else OSCURO
    return {k: QColor(v) for k, v in base.items()}


class Ruta(QLabel):
    """Etiqueta que recorta una ruta por el medio, para que siempre se vea el nombre del archivo."""

    def __init__(self):
        super().__init__()
        self._texto = ""
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

    def poner(self, texto):
        self._texto = texto
        self._recortar()

    def _recortar(self):
        self.setText(self.fontMetrics().elidedText(self._texto, Qt.ElideMiddle, self.width()))

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._recortar()


def atajo(tecla):
    """Alt+flechas en Windows. En Mac, Opción+flechas mueve el cursor, así que se usa ⌘⌥+flechas."""
    return QKeySequence(("Ctrl+Alt+" if MAC else "Alt+") + tecla)


def con_atajo(texto, secuencia):
    return f"{texto}  ({secuencia.toString(QKeySequence.NativeText)})"


def preguntar(padre, titulo, texto, opciones, defecto=0, icono=QMessageBox.Question):
    """Muestra botones con texto propio. Devuelve el índice elegido, o None si se cancela."""
    caja = QMessageBox(icono, titulo, texto, QMessageBox.NoButton, padre)
    botones = [caja.addButton(t, QMessageBox.AcceptRole) for t in opciones]
    cancelar = caja.addButton("Cancelar", QMessageBox.RejectRole)
    caja.setEscapeButton(cancelar)
    caja.setDefaultButton(cancelar if defecto is None else botones[defecto])
    caja.exec()
    elegido = caja.clickedButton()
    return next((k for k, b in enumerate(botones) if b is elegido), None)


def avisar(padre, texto, error=False):
    (QMessageBox.critical if error else QMessageBox.information)(padre, "ClearMerge", texto)


class Tarea(QThread):
    """Ejecuta fn(cancelado, progreso) sin congelar la ventana."""
    avance = Signal(int)
    lista = Signal(object)
    fallo = Signal(object)

    def __init__(self, padre, fn):
        super().__init__(padre)
        self._fn, self._cancelada = fn, False

    def cancelar(self):
        self._cancelada = True

    def run(self):
        try:
            r = self._fn(lambda: self._cancelada, self.avance.emit)
        except Exception as e:      # se informa en la ventana
            self.fallo.emit(e)
        else:
            self.lista.emit(r)
