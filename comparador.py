#!/usr/bin/env python3
"""ClearMerge: comparador de carpetas y archivos para Windows 11 y macOS.

    comparador.py                         abre la ventana vacía
    comparador.py CARPETA_A CARPETA_B     compara dos carpetas
    comparador.py ARCHIVO_A ARCHIVO_B     compara dos archivos
"""

import os
import platform
import sys

from PySide6.QtCore import QLibraryInfo, QLocale, Qt, QTranslator, qVersion
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow, QTabWidget

import nucleo
from comun import VERSION, avisar
from vista_archivo import VistaArchivo
from vista_carpetas import VistaCarpetas


class Ventana(QMainWindow):

    def __init__(self):
        super().__init__()
        self.resize(1320, 820)
        self.tabs = QTabWidget(tabsClosable=True, movable=True, documentMode=True)
        self.tabs.tabCloseRequested.connect(self.cerrar_pestana)
        self.tabs.currentChanged.connect(self._pestana_activa)
        self.setCentralWidget(self.tabs)
        m = self.menuBar().addMenu("Archivo")
        for texto, fn, sec in (("Comparar carpetas…", self.nueva_carpetas, QKeySequence(QKeySequence.New)),
                               ("Comparar dos archivos…", self.elegir_archivos, QKeySequence(QKeySequence.Open)),
                               ("Cerrar pestaña", lambda: self.cerrar_pestana(self.tabs.currentIndex()),
                                QKeySequence("Ctrl+W")),
                               ("Salir", self.close, QKeySequence("Ctrl+Q"))):
            a = QAction(texto, self, triggered=lambda *_, fn=fn: fn())
            a.setShortcut(sec)
            m.addAction(a)
        m = self.menuBar().addMenu(f"Versión {VERSION}")
        a = QAction("Acerca de ClearMerge…", self, triggered=lambda *_: self.acerca_de())
        a.setMenuRole(QAction.NoRole)       # en Mac, que no se mueva al menú de la aplicación
        m.addAction(a)
        QApplication.instance().applicationStateChanged.connect(
            lambda e: e == Qt.ApplicationActive and self._pestana_activa())

    def acerca_de(self):
        avisar(self, f"ClearMerge {VERSION}\n\nComparador de carpetas y archivos para Windows 11 y macOS.\n\n"
                     f"Python {platform.python_version()} · Qt {qVersion()}\n{os.path.dirname(os.path.abspath(__file__))}")

    # ---- pestañas ----
    def _agregar(self, vista):
        k = self.tabs.addTab(vista, "")
        vista.titulo_cambiado.connect(lambda: self._titular(vista))
        self._titular(vista)
        self.tabs.setCurrentIndex(k)

    def _titular(self, vista):
        k = self.tabs.indexOf(vista)
        if k >= 0:
            self.tabs.setTabText(k, vista.titulo().replace("&", "&&"))
            if vista is self.tabs.currentWidget():
                self.setWindowTitle(f"{vista.titulo()} — ClearMerge {VERSION}")

    def _pestana_activa(self, *_):
        v = self.tabs.currentWidget()
        if isinstance(v, VistaArchivo):
            v.revisar_disco()
        if v:
            self._titular(v)

    def vistas(self, clase):
        return [v for v in (self.tabs.widget(k) for k in range(self.tabs.count())) if isinstance(v, clase)]

    def nueva_carpetas(self, a="", b=""):
        v = VistaCarpetas(a, b)
        v.abrir_archivos.connect(lambda x, y: self.abrir_archivos(x, y, v.opciones()))
        v.pendientes = lambda: list(self._sin_guardar(v).values())
        v.disco_cambiado.connect(lambda: [w.revisar_disco() for w in self.vistas(VistaArchivo)])
        self._agregar(v)
        if a and b:
            v.comparar()
        return v

    def abrir_archivos(self, a, b, opciones=None):
        for v in self.vistas(VistaArchivo):
            if (v.docs["a"].ruta, v.docs["b"].ruta) == (a, b):
                self.tabs.setCurrentWidget(v)
                return v
        try:
            v = VistaArchivo(a, b, opciones or nucleo.Opciones())
        except (nucleo.NoEsTexto, OSError) as e:
            avisar(self, f"{os.path.basename(a)}\n\n{getattr(e, 'strerror', None) or e}")
            return None
        v.guardado.connect(lambda: [c.actualizar() for c in self.vistas(VistaCarpetas)])
        v.titulo_cambiado.connect(self._marcar_sin_guardar)
        self._agregar(v)
        return v

    def _sin_guardar(self, carpetas):
        """{rel: vista} de los archivos de esa comparación que están abiertos con cambios sin guardar."""
        if not carpetas.comp:
            return {}
        res = {}
        for v in self.vistas(VistaArchivo):
            if any(v.modificado(l) for l in "ab"):
                rel = os.path.relpath(v.docs["a"].ruta, carpetas.comp.rutas["a"]) \
                    if v.docs["a"].ruta.startswith(os.path.join(carpetas.comp.rutas["a"], "")) else None
                if rel and v.docs["b"].ruta == carpetas.comp.ruta("b", rel):
                    res[rel] = v
        return res

    def _marcar_sin_guardar(self):
        for c in self.vistas(VistaCarpetas):
            c.marcar({rel: not v.bloques for rel, v in self._sin_guardar(c).items()})

    def elegir_archivos(self):
        rutas = []
        for l in "AB":
            r, _ = QFileDialog.getOpenFileName(self, f"Archivo {l}", os.path.dirname(rutas[0]) if rutas else "")
            if not r:
                return
            rutas.append(os.path.normpath(r))
        self.abrir_archivos(*rutas)

    def cerrar_pestana(self, k):
        v = self.tabs.widget(k)
        if v is None:
            return
        if isinstance(v, VistaArchivo) and not v.puede_cerrar():
            return
        if isinstance(v, VistaCarpetas):
            v.detener()
        self.tabs.removeTab(k)
        v.deleteLater()
        self._marcar_sin_guardar()
        if not self.tabs.count():
            self.nueva_carpetas()

    def closeEvent(self, ev):
        for v in self.vistas(VistaArchivo):
            if any(v.modificado(l) for l in "ab"):
                self.tabs.setCurrentWidget(v)
            if not v.puede_cerrar():
                ev.ignore()
                return
        for v in self.vistas(VistaCarpetas):
            v.detener()
        ev.accept()


def main(argv):
    args = argv[1:]
    if args == ["--version"]:
        print(f"ClearMerge {VERSION}")
        return 0
    if len(args) not in (0, 2) or "-h" in args or "--help" in args:
        print(__doc__)
        return 0 if "-h" in args or "--help" in args else 2
    app = QApplication(argv[:1])
    app.setApplicationName("ClearMerge")
    app.setApplicationVersion(VERSION)
    tr = QTranslator(app)
    if tr.load(QLocale(QLocale.Spanish), "qtbase", "_", QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
        app.installTranslator(tr)
    v = Ventana()
    v.show()
    args = [os.path.abspath(a) for a in args]
    if args and all(os.path.isfile(a) for a in args):
        if v.abrir_archivos(*args) is None:
            v.nueva_carpetas()
    else:
        v.nueva_carpetas(*args)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main(sys.argv))
