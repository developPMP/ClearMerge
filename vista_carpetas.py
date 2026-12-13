"""Comparación de dos carpetas con sus subcarpetas, lado a lado."""

import os
import time

from PySide6.QtCore import QFile, Qt, Signal
from PySide6.QtGui import QAction, QBrush, QKeySequence, QShortcut
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QMenu, QMessageBox, QPushButton, QStyle, QToolBar, QTreeWidget,
                               QTreeWidgetItem, QTreeWidgetItemIterator, QVBoxLayout, QWidget)

import nucleo as N
from comun import MAC, Tarea, atajo, avisar, colores, con_atajo, preguntar

COL = {"a": (0, 1, 2), "b": (4, 5, 6)}      # nombre, tamaño, fecha
COL_ESTADO = 3
NODO = Qt.UserRole


def papelera(ruta):
    r = QFile.moveToTrash(ruta)
    if not (r[0] if isinstance(r, tuple) else r) or os.path.lexists(ruta):
        raise OSError("no se pudo enviar a la papelera; no se eliminó")


def _tam(n):
    for u in ("B", "KB", "MB"):
        if n < 1024:
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} GB"


class VistaCarpetas(QWidget):
    abrir_archivos = Signal(str, str)
    disco_cambiado = Signal()
    titulo_cambiado = Signal()

    def __init__(self, ruta_a="", ruta_b="", padre=None):
        super().__init__(padre)
        self.comp, self.tarea, self._abiertos, self._cerrados = None, None, set(), set()
        self._repetir = False               # se pidió refrescar mientras había otra tarea en marcha
        self._items, self._marcados = {}, {}
        self.pendientes = lambda: []        # archivos abiertos sin guardar; lo define la ventana
        self._construir()
        self.campo["a"].setText(ruta_a)
        self.campo["b"].setText(ruta_b)
        self._habilitar()

    # ---- construcción ----
    def _construir(self):
        rutas = QGridLayout()
        rutas.setContentsMargins(8, 8, 8, 0)
        self.campo = {}
        for fila, l in enumerate("ab"):
            self.campo[l] = QLineEdit(placeholderText=f"Elige o arrastra la carpeta {l.upper()}")
            self.campo[l].returnPressed.connect(self.comparar)
            self.campo[l].setAcceptDrops(False)     # lo recibe la vista completa
            ex = QPushButton("Examinar…", clicked=lambda *_, l=l: self._examinar(l))
            rutas.addWidget(QLabel(f"Carpeta {l.upper()}:"), fila, 0)
            rutas.addWidget(self.campo[l], fila, 1)
            rutas.addWidget(ex, fila, 2)
        self.btn = QPushButton("Comparar", clicked=self._comparar_o_cancelar)
        self.btn.setMinimumHeight(48)
        rutas.addWidget(self.btn, 0, 3, 2, 1)
        self.setAcceptDrops(True)

        self.ignorar = QLineEdit(N.IGNORAR_POR_DEFECTO)
        self.ignorar.setToolTip("Nombres que no se comparan, separados por punto y coma. Admite * y ?")
        self.ignorar.returnPressed.connect(self.comparar)
        self.eol = QCheckBox("Ignorar CRLF/LF", checked=True)
        self.esp = QCheckBox("Ignorar espacios")
        self.iguales = QCheckBox("Mostrar iguales")
        self.iguales.toggled.connect(self._poblar)
        for c in (self.eol, self.esp):
            c.toggled.connect(lambda *_: self.comp and self.comparar())
        opc = QHBoxLayout()
        opc.setContentsMargins(8, 0, 8, 0)
        opc.setSpacing(14)
        opc.addWidget(QLabel("Ignorar:"))
        opc.addWidget(self.ignorar, 1)
        for c in (self.eol, self.esp, self.iguales):
            opc.addWidget(c)

        barra = QToolBar(self)
        barra.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.acciones = {}

        def accion(clave, texto, fn, sec=None, ayuda=None):
            a = QAction(texto, self, triggered=lambda *_: fn())
            if sec:
                secs = sec if isinstance(sec, list) else [sec]
                a.setShortcuts(secs)
                a.setShortcutContext(Qt.WidgetWithChildrenShortcut)
                a.setToolTip(con_atajo(ayuda or texto, QKeySequence(secs[0])))
            elif ayuda:
                a.setToolTip(ayuda)
            self.addAction(a)
            barra.addAction(a)
            self.acciones[clave] = a

        accion("actualizar", "⟳ Refrescar", self.refrescar, QKeySequence("F5"),
               "Volver a comparar estas carpetas")
        barra.addSeparator()
        accion("abrir", "Ver diferencias", self.abrir, ayuda="Abrir la comparación lado a lado (doble clic)")
        barra.addSeparator()
        accion("copiar_ab", "Copiar A → B", lambda: self.copiar("a"), atajo("Right"),
               "Origen: A. Destino: B. Copia lo seleccionado, creando las carpetas que falten")
        accion("copiar_ba", "Copiar B → A", lambda: self.copiar("b"), atajo("Left"),
               "Origen: B. Destino: A. Copia lo seleccionado, creando las carpetas que falten")
        barra.addSeparator()
        accion("eliminar_a", "Eliminar en A", lambda: self.eliminar("a"), ayuda="Enviar a la papelera")
        accion("eliminar_b", "Eliminar en B", lambda: self.eliminar("b"), ayuda="Enviar a la papelera")
        barra.addSeparator()
        accion("anterior", "▲ Cambio", lambda: self.ir_a_cambio(-1), [atajo("Up"), QKeySequence("F7")], "Cambio anterior")
        accion("siguiente", "▼ Cambio", lambda: self.ir_a_cambio(1), [atajo("Down"), QKeySequence("F8")], "Cambio siguiente")
        barra.addSeparator()
        accion("expandir", "Expandir", lambda: self.arbol.expandAll())
        accion("contraer", "Contraer", lambda: self.arbol.collapseAll())

        self.arbol = QTreeWidget(selectionMode=QTreeWidget.ExtendedSelection, uniformRowHeights=True)
        self.arbol.setColumnCount(7)
        self.arbol.setHeaderLabels(["A", "Tamaño", "Fecha", "Estado", "B", "Tamaño", "Fecha"])
        h = self.arbol.header()
        h.setStretchLastSection(False)
        h.setTextElideMode(Qt.ElideMiddle)
        for c, w in ((1, 75), (2, 120), (3, 165), (5, 75), (6, 120)):
            h.resizeSection(c, w)
        for c in (0, 4):
            h.setSectionResizeMode(c, QHeaderView.Stretch)
        self.arbol.setContextMenuPolicy(Qt.CustomContextMenu)
        self.arbol.customContextMenuRequested.connect(self._menu)
        self.arbol.itemActivated.connect(self._activar)     # doble clic; en Windows, también Enter
        if MAC:
            for t in (Qt.Key_Return, Qt.Key_Enter):
                QShortcut(QKeySequence(t), self.arbol, context=Qt.WidgetShortcut,
                          activated=lambda: self.arbol.currentItem() and self._activar(self.arbol.currentItem()))
        self.arbol.setExpandsOnDoubleClick(False)
        self.arbol.itemSelectionChanged.connect(self._habilitar)
        self.arbol.currentItemChanged.connect(lambda *_: self._habilitar())
        self.arbol.verticalScrollBar().valueChanged.connect(self._habilitar_navegacion)
        self.arbol.itemExpanded.connect(lambda i: self._recordar(i, True))
        self.arbol.itemCollapsed.connect(lambda i: self._recordar(i, False))

        self.estado = QLabel("Elige dos carpetas y presiona Comparar.")
        self.estado.setContentsMargins(8, 2, 8, 6)
        caja = QVBoxLayout(self)
        caja.setContentsMargins(0, 0, 0, 0)
        caja.setSpacing(4)
        caja.addLayout(rutas)
        caja.addLayout(opc)
        caja.addWidget(barra)
        caja.addWidget(self.arbol, 1)
        caja.addWidget(self.estado)

    def _examinar(self, l):
        r = QFileDialog.getExistingDirectory(self, f"Carpeta {l.upper()}", self.campo[l].text() or os.path.expanduser("~"))
        if r:
            self.campo[l].setText(os.path.normpath(r))

    def dragEnterEvent(self, ev):
        if ev.mimeData().hasUrls():
            ev.acceptProposedAction()

    def dropEvent(self, ev):
        rutas = [os.path.normpath(u.toLocalFile()) for u in ev.mimeData().urls() if os.path.isdir(u.toLocalFile())]
        if len(rutas) >= 2:
            destinos = "ab"
        else:
            destinos = "a" if not self.campo["a"].text() or ev.position().x() < self.width() / 2 else "b"
        for l, r in zip(destinos, rutas):
            self.campo[l].setText(r)

    def titulo(self):
        if not self.comp:
            return "Carpetas"
        return " ⟷ ".join(os.path.basename(self.comp.rutas[l]) or self.comp.rutas[l] for l in "ab")

    # ---- tareas ----
    def ocupado(self):
        return self.tarea is not None

    def _lanzar(self, fn, al_terminar, rotulo):
        if self.tarea:
            return
        self.tarea = t = Tarea(self, fn)
        t.avance.connect(lambda n: self.estado.setText(f"{rotulo} {n}"))

        def fin(r, error=None):
            self.tarea = None
            t.wait()
            t.deleteLater()
            self.btn.setText("Comparar")
            self._habilitar()
            if error is None:
                al_terminar(r)
            elif isinstance(error, N.Cancelado):
                self.estado.setText("Cancelado.")
            else:
                self.estado.setText("No se completó.")
                avisar(self, str(error), error=True)
            if self._repetir and not self.tarea:
                self.actualizar()
        t.lista.connect(fin)
        t.fallo.connect(lambda e: fin(None, e))
        self.estado.setText(rotulo)
        self.btn.setText("Cancelar")
        self._habilitar()
        t.start()

    def detener(self):
        """Al cerrar la ventana."""
        self._repetir = False
        if self.tarea:
            self.tarea.cancelar()
            self.tarea.wait()

    def _comparar_o_cancelar(self):
        if self.tarea:
            self._repetir = False
            self.tarea.cancelar()
        elif self._ofrecer_guardar():
            self.comparar()

    def comparar(self):
        r = {l: os.path.expanduser(self.campo[l].text().strip().strip('"')) for l in "ab"}
        if all(os.path.isfile(x) for x in r.values()):
            self.abrir_archivos.emit(r["a"], r["b"])
            return
        for l in "ab":
            if not r[l] or not os.path.isdir(r[l]):
                avisar(self, f"La carpeta {l.upper()} no existe:\n{r[l] or '(vacía)'}", error=True)
                return
        if self.comp and self.comp.rutas != {l: os.path.realpath(r[l]) for l in "ab"}:
            self._abiertos, self._cerrados = set(), set()
        self._comparar_rutas(r["a"], r["b"])

    def _ofrecer_guardar(self):
        """La comparación lee el disco: lo fusionado y no guardado seguiría apareciendo distinto."""
        vistas = self.pendientes()
        if not vistas:
            return True
        nombres = "\n".join("• " + os.path.basename(v.docs["a"].ruta) for v in vistas[:10])
        r = preguntar(self, "ClearMerge", f"Hay {len(vistas)} archivo(s) con cambios sin guardar:\n{nombres}\n\n"
                      "Mientras no los guardes, seguirán apareciendo como distintos.",
                      ["Guardar y refrescar", "Refrescar sin guardar"])
        return r == 1 or (r == 0 and all([v.guardar_todo() for v in vistas]))

    def refrescar(self):
        if self._ofrecer_guardar():
            self.actualizar()

    def actualizar(self):
        if self.tarea:
            self._repetir = True
            return
        self._repetir = False
        if self.comp:
            self._comparar_rutas(self.comp.rutas["a"], self.comp.rutas["b"])

    def _comparar_rutas(self, a, b):
        opc = self.opciones()
        t0 = time.time()

        def fin(comp):
            self.comp = comp
            self._poblar()
            self._resumen(time.time() - t0)
            self.titulo_cambiado.emit()
        self._lanzar(lambda cancelado, progreso: N.Comparacion(a, b, opc, cancelado, progreso), fin, "Comparando…")

    def opciones(self):
        return N.Opciones(N.Opciones.separar_patrones(self.ignorar.text()), self.eol.isChecked(), self.esp.isChecked())

    def _resumen(self, seg):
        c = self.comp.resumen()
        dif = {k: v for k, v in c.items() if k != N.IGUAL}
        if not dif:
            txt = f"Sin diferencias ({c.get(N.IGUAL, 0)} elementos iguales)"
        else:
            nombres = ((N.MODIFICADO, "modificados"), (N.SOLO_A, "solo en A"), (N.SOLO_B, "solo en B"),
                       (N.TIPO_DISTINTO, "de tipo distinto"), (N.ERROR, "con error"), (N.IGUAL, "iguales"))
            txt = " · ".join(f"{c[k]} {t}" for k, t in nombres if c.get(k))
        oc = N.ocultos_en([self.comp.raiz], "a") + N.ocultos_en([self.comp.raiz], "b")
        if oc:
            txt += f" · {oc} ignorados por el filtro"
        self.estado.setText(f"{txt}   ({seg:.1f} s)")

    # ---- árbol ----
    def _recordar(self, item, abierto):
        rel = item.data(0, NODO).rel
        (self._abiertos if abierto else self._cerrados).add(rel)
        (self._cerrados if abierto else self._abiertos).discard(rel)

    def _poblar(self, *_):
        if not self.comp:
            return
        sel = {i.data(0, NODO).rel for i in self.arbol.selectedItems()}
        act = self.arbol.currentItem()
        act = act.data(0, NODO).rel if act else None
        pos = self.arbol.verticalScrollBar().value()
        c, fuente = colores(self.arbol), self.arbol.font()
        ic = {t: self.style().standardIcon(p) for t, p in (
            ("carpeta", QStyle.SP_DirIcon), ("archivo", QStyle.SP_FileIcon),
            ("enlace", QStyle.SP_FileLinkIcon), ("otro", QStyle.SP_FileIcon))}
        tachada = type(fuente)(fuente)
        tachada.setStrikeOut(True)
        self.arbol.blockSignals(True)
        self.arbol.setUpdatesEnabled(False)
        self.arbol.clear()
        a_abrir, a_elegir, actual = [], [], None
        self._items, marcados, self._marcados = {}, self._marcados, {}

        def crear(n):
            nonlocal actual
            it = QTreeWidgetItem()
            it.setData(0, NODO, n)
            for l in "ab":
                cn, ct, cf = COL[l]
                i = n.info(l)
                it.setText(cn, n.nombre)
                if i is None:
                    it.setFont(cn, tachada)
                    it.setForeground(cn, QBrush(c["tenue"]))
                    continue
                it.setIcon(cn, ic[i.tipo])
                if i.tipo == "archivo":
                    it.setText(ct, _tam(i.tam))
                    it.setTextAlignment(ct, Qt.AlignRight | Qt.AlignVCenter)
                it.setText(cf, time.strftime("%Y-%m-%d %H:%M", time.localtime(i.fecha_ns / 1e9)))
                if n.estado != N.IGUAL:
                    it.setForeground(cn, QBrush(c[n.estado]))
            self._items[n.rel] = it
            self._poner_estado(it, c)
            for h in n.hijos:
                if h.estado != N.IGUAL or self.iguales.isChecked():
                    it.addChild(crear(h))
            if n.rel in self._abiertos or (n.estado != N.IGUAL and n.rel not in self._cerrados):
                a_abrir.append(it)
            if n.rel in sel:
                a_elegir.append(it)
            if n.rel == act:
                actual = it
            return it

        self.arbol.addTopLevelItems([crear(h) for h in self.comp.raiz.hijos
                                     if h.estado != N.IGUAL or self.iguales.isChecked()])
        for it in a_abrir:
            it.setExpanded(True)
        if actual:
            self.arbol.setCurrentItem(actual)
        for it in a_elegir:
            it.setSelected(True)
        self.arbol.setHeaderLabels([f"A: {self.comp.rutas['a']}", "Tamaño", "Fecha", "Estado",
                                    f"B: {self.comp.rutas['b']}", "Tamaño", "Fecha"])
        self.arbol.setUpdatesEnabled(True)
        self.arbol.blockSignals(False)
        self.arbol.verticalScrollBar().setValue(pos)
        self.marcar(marcados)
        self._habilitar()

    def _poner_estado(self, it, c, iguales=None):
        n = it.data(0, NODO)
        if iguales is None:
            it.setText(COL_ESTADO, n.estado + (f" ({n.detalle})" if n.detalle else ""))
            color = c["tenue"] if n.estado == N.IGUAL else c[n.estado]
        else:
            it.setText(COL_ESTADO, "● Igual, sin guardar" if iguales else "● Sin guardar")
            color = c["actual"]
        it.setToolTip(COL_ESTADO, it.text(COL_ESTADO))
        it.setForeground(COL_ESTADO, QBrush(color))

    def marcar(self, marcados):
        """Señala los archivos abiertos con cambios sin guardar: {rel: True si ya son iguales}."""
        if marcados == self._marcados:
            return
        c = colores(self.arbol)
        for rel in set(self._marcados) | set(marcados):
            if rel in self._items:
                self._poner_estado(self._items[rel], c, marcados.get(rel))
        self._marcados = dict(marcados)

    def seleccion(self):
        return [i.data(0, NODO) for i in self.arbol.selectedItems()]

    def _habilitar(self):
        libre, sel = not self.ocupado() and self.comp is not None, self.seleccion()
        for clave, l in (("copiar_ab", "a"), ("copiar_ba", "b")):
            self.acciones[clave].setEnabled(libre and any(n.info(l) and n.estado not in (N.IGUAL, N.ERROR) for n in sel))
        for l in "ab":
            self.acciones["eliminar_" + l].setEnabled(libre and any(n.info(l) for n in sel))
        self.acciones["abrir"].setEnabled(libre and bool(sel))
        for k in ("expandir", "contraer", "actualizar"):
            self.acciones[k].setEnabled(libre)
        self._habilitar_navegacion()

    def _habilitar_navegacion(self, *_):
        for k, paso in (("anterior", -1), ("siguiente", 1)):
            self.acciones[k].setEnabled(not self.ocupado() and self.comp is not None
                                        and self._cambio_desde(paso) is not None)

    def _menu(self, pos):
        if self.arbol.itemAt(pos):
            m = QMenu(self)
            for grupo in (("abrir",), ("copiar_ab", "copiar_ba"), ("eliminar_a", "eliminar_b")):
                m.addActions([self.acciones[k] for k in grupo])
                m.addSeparator()
            m.exec(self.arbol.viewport().mapToGlobal(pos))

    def _activar(self, item, _=0):
        n = item.data(0, NODO)
        if n.es_carpeta and n.estado != N.TIPO_DISTINTO:
            item.setExpanded(not item.isExpanded())
        else:
            self._abrir_nodo(n)

    def abrir(self):
        it = self.arbol.currentItem()
        if it:
            n = it.data(0, NODO)
            if n.es_carpeta and n.estado != N.TIPO_DISTINTO:
                it.setExpanded(True)
            else:
                self._abrir_nodo(n)

    def _abrir_nodo(self, n):
        if n.estado == N.TIPO_DISTINTO:
            avisar(self, f"«{n.nombre}» es {n.detalle.replace(' / ', ' en A y ')} en B.\n"
                         "Usa Copiar para dejar el mismo en ambos lados.")
        elif any(i and i.tipo == "enlace" for i in (n.a, n.b)):
            avisar(self, "Es un enlace:\n" + "\n".join(
                f"{l.upper()} → {n.info(l).destino}" for l in "ab" if n.info(l)))
        else:
            self.abrir_archivos.emit(self.comp.ruta("a", n), self.comp.ruta("b", n))

    def _filas(self):
        res, pila = [], [self.arbol.topLevelItem(k) for k in reversed(range(self.arbol.topLevelItemCount()))]
        while pila:
            it = pila.pop()
            res.append(it)
            pila += [it.child(k) for k in reversed(range(it.childCount()))]
        return res

    def _cambio_desde(self, paso):
        """Siguiente (o anterior) elemento distinto a partir del actual; None si no hay más."""
        act, vista = self.arbol.currentItem(), self.arbol.viewport().rect()
        if act and self.arbol.visualItemRect(act).intersects(vista):
            it = QTreeWidgetItemIterator(act)
            it += paso
        else:       # nada elegido a la vista: se parte de lo que se ve en pantalla
            alto = self.arbol.visualItemRect(self.arbol.topLevelItem(0)).height() if self.arbol.topLevelItemCount() else 0
            desde = self.arbol.itemAt(1, 1 if paso > 0 else vista.height() - 1 - max(alto, 1) // 2)
            if desde is None:
                if paso < 0 or not alto:
                    return None
                desde = self.arbol.topLevelItem(0)
            it = QTreeWidgetItemIterator(desde)
        while it.value():
            n = it.value().data(0, NODO)
            if n.estado != N.IGUAL and (not n.hijos or n.estado == N.TIPO_DISTINTO):
                return it.value()
            it += paso
        return None

    def ir_a_cambio(self, paso):
        it = self._cambio_desde(paso)
        if it:
            self.arbol.setCurrentItem(it)
            self.arbol.scrollToItem(it)

    # ---- acciones sobre el disco ----
    def _terminar(self, errores):
        if errores:
            mas = f"\n… y {len(errores) - 15} más" if len(errores) > 15 else ""
            avisar(self, "Algunos elementos no se procesaron:\n\n" + "\n".join(errores[:15]) + mas, error=True)
        self.disco_cambiado.emit()
        self.actualizar()

    def copiar(self, origen):
        if self.ocupado() or not self.comp:
            return
        destino = "b" if origen == "a" else "a"
        pasos, problemas = N.planear_copia(self.seleccion(), origen)
        if not pasos:
            avisar(self, "\n".join(["No hay nada que copiar."] + problemas[:15]))
            return
        sobre = [p for p in pasos if p.reemplaza and not p.a_papelera]
        tipo = [p for p in pasos if p.a_papelera]
        if sobre or tipo:
            lineas = [f"Se copiarán {sum(p.accion == 'copiar' for p in pasos)} archivo(s) de "
                      f"{origen.upper()} a {destino.upper()}:\n{self.comp.rutas[destino]}", ""]
            if sobre:
                lineas.append(f"• Se sobrescribirán {len(sobre)}: {_lista(sobre)}")
            if tipo:
                lineas.append(f"• Irán a la papelera {len(tipo)} por ser de otro tipo: {_lista(tipo)}")
                oc = N.ocultos_en([p.nodo for p in tipo], destino)
                if oc:
                    lineas.append(f"  (incluyen {oc} elemento(s) que el filtro oculta)")
            if preguntar(self, "Copiar", "\n".join(lineas), ["Copiar"], icono=QMessageBox.Warning) is None:
                return
        comp = self.comp
        self._lanzar(lambda cancelado, progreso: problemas + N.ejecutar_copia(comp, pasos, origen, papelera, cancelado, progreso),
                     self._terminar, "Copiando…")

    def eliminar(self, l):
        if self.ocupado() or not self.comp:
            return
        nodos = N.sin_anidados([n for n in self.seleccion() if n.info(l)])
        if not nodos:
            return
        txt = (f"Se enviarán a la papelera {len(nodos)} elemento(s) de {l.upper()}:\n{self.comp.rutas[l]}\n\n"
               + "\n".join("• " + n.rel for n in nodos[:10]) + ("\n…" if len(nodos) > 10 else ""))
        oc = N.ocultos_en(nodos, l)
        if oc:
            txt += f"\n\nIncluyen {oc} elemento(s) que el filtro oculta (por ejemplo .git o target)."
        if preguntar(self, "Eliminar", txt, ["Enviar a la papelera"], None, QMessageBox.Warning) is None:
            return
        comp = self.comp
        self._lanzar(lambda cancelado, progreso: N.ejecutar_eliminacion(comp, nodos, l, papelera, cancelado, progreso),
                     self._terminar, "Eliminando…")


def _lista(pasos):
    return ", ".join(p.nodo.rel for p in pasos[:5]) + ("…" if len(pasos) > 5 else "")
