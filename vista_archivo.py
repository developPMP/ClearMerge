"""Comparación de dos archivos lado a lado, editable, con paso de bloques."""

import bisect
import os
import time

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QAction, QFontDatabase, QKeyEvent, QKeySequence, QPainter,
                           QPainterPath, QPalette, QPen, QTextCursor)
from PySide6.QtWidgets import (QCheckBox, QGridLayout, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
                               QSizePolicy, QToolBar, QToolTip, QVBoxLayout, QWidget)

import nucleo
from comun import Ruta, atajo, avisar, colores, con_atajo, preguntar

OTRO = {"a": "b", "b": "a"}


def _u16(texto, pos):
    """Posición en unidades de Qt (UTF-16): difiere de Python si hay emojis."""
    return pos if texto.isascii() else len(texto[:pos].encode("utf-16-le")) // 2


class Margen(QWidget):
    """Números de línea."""

    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor

    def sizeHint(self):
        return QSize(self.editor.ancho_margen(), 0)

    def paintEvent(self, ev):
        self.editor.pintar_margen(self, ev)


class Editor(QPlainTextEdit):

    def __init__(self, lado, padre=None):
        super().__init__(padre)
        self.lado = lado
        self.bloques, self.actual, self.detalle = [], -1, {}
        self.setLineWrapMode(QPlainTextEdit.NoWrap)
        fuente = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        fuente.setPointSize(max(fuente.pointSize(), 10))
        self.setFont(fuente)
        self.setTabStopDistance(4 * self.fontMetrics().horizontalAdvance(" "))
        self.margen = Margen(self)
        self.blockCountChanged.connect(self._ajustar_margen)
        self.updateRequest.connect(self._actualizar_margen)
        self._ajustar_margen()

    # ---- texto ----
    def texto(self):
        # toPlainText() cambiaría los espacios duros (U+00A0) por espacios normales.
        return self.document().toRawText().replace(" ", "\n")

    def poner_texto(self, texto):
        """Carga inicial. Devuelve False si el editor no puede representar el texto fielmente."""
        self.setPlainText(texto)
        fiel = self.texto() == texto
        self.document().setModified(False)
        return fiel

    def reemplazar(self, d1, d2, nuevas):
        """Cambia las líneas [d1, d2) por otras, en un solo paso de deshacer."""
        doc = self.document()
        total = doc.blockCount()
        c = QTextCursor(doc)
        c.beginEditBlock()
        if d1 < d2:
            c.setPosition(doc.findBlockByNumber(d1).position())
            if nuevas or (d1 == 0 and d2 == total):
                fin = doc.findBlockByNumber(d2 - 1)
                c.setPosition(fin.position() + fin.length() - 1, QTextCursor.KeepAnchor)
            elif d2 < total:
                c.setPosition(doc.findBlockByNumber(d2).position(), QTextCursor.KeepAnchor)
            else:
                c.setPosition(doc.findBlockByNumber(d1).position() - 1)
                c.movePosition(QTextCursor.End, QTextCursor.KeepAnchor)
            c.insertText("\n".join(nuevas))
        elif nuevas:
            if d1 < total:
                c.setPosition(doc.findBlockByNumber(d1).position())
                c.insertText("\n".join(nuevas) + "\n")
            else:
                c.movePosition(QTextCursor.End)
                c.insertText("\n" + "\n".join(nuevas))
        c.endEditBlock()
        c.setPosition(doc.findBlockByNumber(min(d1, doc.blockCount() - 1)).position())
        self.setTextCursor(c)

    def keyPressEvent(self, ev):
        if ev.key() in (Qt.Key_Return, Qt.Key_Enter) and ev.modifiers() & Qt.ShiftModifier:
            # Mayús+Enter insertaría un separador especial (U+2028) en vez de un salto de línea.
            ev = QKeyEvent(ev.type(), Qt.Key_Return, Qt.NoModifier, "\r")
        super().keyPressEvent(ev)

    # ---- geometría ----
    def lineas_visibles(self):
        """[(número de línea, y superior, alto)] de lo que se ve."""
        res, b = [], self.firstVisibleBlock()
        y = self.blockBoundingGeometry(b).translated(self.contentOffset()).top() if b.isValid() else 0
        while b.isValid() and y <= self.viewport().height():
            alto = self.blockBoundingRect(b).height()
            res.append((b.blockNumber(), y, alto))
            y += alto
            b = b.next()
        return res

    def y_de(self, linea, visibles):
        """Coordenada Y del borde superior de una línea; aproximada si está fuera de la vista."""
        if not visibles:
            return 0
        n0, y0, alto = visibles[0]
        if linea < n0:
            return y0 - (n0 - linea) * alto
        if linea - n0 < len(visibles):
            return visibles[linea - n0][1]
        n, y, alto = visibles[-1]
        return y + (linea - n) * alto

    # ---- margen ----
    def ancho_margen(self):
        return 14 + self.fontMetrics().horizontalAdvance("9") * max(3, len(str(self.blockCount())))

    def _ajustar_margen(self, *_):
        self.setViewportMargins(self.ancho_margen(), 0, 0, 0)

    def _actualizar_margen(self, rect, dy):
        if dy:
            self.margen.scroll(0, dy)
        else:
            self.margen.update(0, rect.y(), self.margen.width(), rect.height())

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        r = self.contentsRect()
        self.margen.setGeometry(QRect(r.left(), r.top(), self.ancho_margen(), r.height()))

    def pintar_margen(self, margen, ev):
        c, p = colores(self), QPainter(margen)
        p.fillRect(ev.rect(), c["margen"])
        p.setFont(self.font())
        p.setPen(c["numero"])
        for n, y, alto in self.lineas_visibles():
            p.drawText(QRectF(0, y, margen.width() - 7, alto), Qt.AlignRight | Qt.AlignTop, str(n + 1))

    # ---- fondo de los bloques ----
    def paintEvent(self, ev):
        c, p = colores(self), QPainter(self.viewport())
        ancho, visibles = self.viewport().width(), self.lineas_visibles()
        for k, b in enumerate(self.bloques):
            d1, d2 = b.rango(self.lado)
            y1, y2 = self.y_de(d1, visibles), self.y_de(d2, visibles)
            if y2 < -2 or y1 > self.viewport().height() + 2:
                continue
            borde = c["actual"] if k == self.actual else c["borde"]
            if d1 == d2:
                p.fillRect(QRectF(0, y1 - 1, ancho, 2), borde)
                continue
            p.fillRect(QRectF(0, y1, ancho, y2 - y1), c[b.op])
            self._pintar_detalle(p, b, visibles, c["detalle"])
            p.setPen(QPen(borde, 2 if k == self.actual else 1))
            p.drawLine(QPointF(0, y1), QPointF(ancho, y1))
            p.drawLine(QPointF(0, y2 - 1), QPointF(ancho, y2 - 1))
        p.end()
        super().paintEvent(ev)

    def _pintar_detalle(self, p, b, visibles, color):
        """Resalta los caracteres que cambiaron dentro de cada línea."""
        d1, _ = b.rango(self.lado)
        for n, y, alto in visibles:
            rangos = self.detalle.get(n)
            if rangos is None or b.op != "replace" or not d1 <= n < b.rango(self.lado)[1]:
                continue
            bl = self.document().findBlockByNumber(n)
            lay = bl.layout()
            if not lay.lineCount():
                continue
            texto, linea = bl.text(), lay.lineAt(0)

            def x(pos):
                v = linea.cursorToX(min(_u16(texto, pos), bl.length() - 1))
                return (v[0] if isinstance(v, tuple) else v) + self.contentOffset().x()
            for r1, r2 in rangos:
                p.fillRect(QRectF(x(r1), y, x(r2) - x(r1), alto), color)


class Enlaces(QWidget):
    """Franja central: une cada bloque con su par y muestra las flechas para pasarlo."""
    pasar = Signal(int, str, bool)      # bloque, lado de origen, insertar sin reemplazar
    ANCHO, FLECHA = 76, 22

    def __init__(self, vista):
        super().__init__(vista)
        self.vista = vista
        self.setFixedWidth(self.ANCHO)
        self.setMouseTracking(True)
        self.zonas, self._sobre = [], None

    def paintEvent(self, _):
        c, p = colores(self.vista.ed["a"]), QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        ed = self.vista.ed
        vis = {l: ed[l].lineas_visibles() for l in "ab"}
        dy = {l: ed[l].viewport().mapTo(self.vista, QPointF(0, 0)).y() - self.mapTo(self.vista, QPointF(0, 0)).y()
              for l in "ab"}
        alto = ed["a"].viewport().height()
        p.setClipRect(QRectF(0, dy["a"], self.ANCHO, alto))
        self.zonas, w = [], self.ANCHO
        for k, b in enumerate(self.vista.bloques):
            y = {}
            for l in "ab":
                d1, d2 = b.rango(l)
                y[l] = (ed[l].y_de(d1, vis[l]) + dy[l], ed[l].y_de(d2, vis[l]) + dy[l])
            if max(y["a"][1], y["b"][1]) < 0 or min(y["a"][0], y["b"][0]) > alto + dy["a"]:
                continue
            m = QPainterPath(QPointF(0, y["a"][0]))
            m.cubicTo(w / 2, y["a"][0], w / 2, y["b"][0], w, y["b"][0])
            m.lineTo(w, max(y["b"][1], y["b"][0] + 1))
            m.cubicTo(w / 2, y["b"][1], w / 2, y["a"][1], 0, max(y["a"][1], y["a"][0] + 1))
            m.closeSubpath()
            actual = k == self.vista.actual
            p.setPen(QPen(c["actual"] if actual else c["borde"], 2 if actual else 1))
            p.setBrush(c[b.op])
            p.drawPath(m)
            for l, x in (("a", 4), ("b", w - self.FLECHA - 4)):
                # La flecha queda siempre a la vista aunque el bloque empiece más arriba.
                yf = min(max(y[l][0], dy["a"] + 2), max(y[l][1] - 18, y[l][0]))
                if self.vista.editable(OTRO[l]):
                    self.zonas.append((QRectF(x, yf, self.FLECHA, 18), k, l))
        for r, k, l in self.zonas:
            sobre = self._sobre == (k, l)
            p.setPen(QPen(c["actual"] if sobre else c["borde"], 1))
            p.setBrush(self.palette().base())
            p.drawRoundedRect(r, 4, 4)
            p.setPen(self.palette().text().color())
            p.drawText(r, Qt.AlignCenter, "→" if l == "a" else "←")

    def _en(self, pos):
        return next(((k, l) for r, k, l in reversed(self.zonas) if r.contains(pos)), None)

    def mouseMoveEvent(self, ev):
        z = self._en(ev.position())
        if z != self._sobre:
            self._sobre = z
            self.setCursor(Qt.PointingHandCursor if z else Qt.ArrowCursor)
            self.update()
        if z:
            o = z[1].upper()
            QToolTip.showText(ev.globalPosition().toPoint(),
                              f"Pasar el bloque de {o} a {OTRO[z[1]].upper()} (reemplaza).\n"
                              "Con Mayús: agregarlo debajo sin reemplazar.", self)

    def leaveEvent(self, _):
        self._sobre = None
        self.update()

    def mousePressEvent(self, ev):
        z = self._en(ev.position())
        if z and ev.button() == Qt.LeftButton:
            self.pasar.emit(z[0], z[1], bool(ev.modifiers() & Qt.ShiftModifier))

    def wheelEvent(self, ev):
        self.vista.ed["a"].wheelEvent(ev)


class VistaArchivo(QWidget):
    titulo_cambiado = Signal()
    guardado = Signal()

    def __init__(self, ruta_a, ruta_b, opciones, padre=None):
        super().__init__(padre)
        self.docs = {"a": nucleo.Documento(ruta_a), "b": nucleo.Documento(ruta_b)}    # puede lanzar NoEsTexto
        self.opc = nucleo.Opciones(ignorar_eol=opciones.ignorar_eol, ignorar_espacios=opciones.ignorar_espacios)
        self.formato, self.fiel, self._antes_de_copiar, self.crear = {}, {}, {"a": None, "b": None}, {}
        self.bloques, self.actual = [], -1
        self._inicios, self._ultimo = {"a": [], "b": []}, "b"
        self._libre = None      # lado cuyo cursor está fuera de los bloques: se navega desde ahí
        self._moviendo, self._costo = False, 0
        self._construir()
        self._reloj = QTimer(self, singleShot=True, timeout=self._tras_editar)
        for l in "ab":
            self._cargar_editor(l)
        for l in "ab":
            self._conectar(l)
        self.recalcular()
        self._estado_inicial = True

    # ---- construcción ----
    def _construir(self):
        self.ed = {l: Editor(l, self) for l in "ab"}
        self.enlaces = Enlaces(self)
        self.enlaces.pasar.connect(self.pasar_bloque)
        barra = QToolBar(self)
        barra.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.acciones = {}

        def accion(clave, texto, fn, sec=None, ayuda=None, en_barra=True):
            a = QAction(texto, self, triggered=lambda *_: fn())
            if sec:
                secs = sec if isinstance(sec, list) else [sec]
                a.setShortcuts(secs)
                a.setShortcutContext(Qt.WidgetWithChildrenShortcut)
                a.setToolTip(con_atajo(ayuda or texto, QKeySequence(secs[0])))
            elif ayuda:
                a.setToolTip(ayuda)
            self.addAction(a)
            self.acciones[clave] = a
            if en_barra:
                barra.addAction(a)

        accion("anterior", "▲ Anterior", lambda: self.mover(-1), [atajo("Up"), QKeySequence("F7")])
        accion("siguiente", "▼ Siguiente", lambda: self.mover(1), [atajo("Down"), QKeySequence("F8")])
        barra.addSeparator()
        accion("bloque_ab", "Bloque A → B", lambda: self.pasar_bloque(self.actual, "a"), atajo("Right"),
               "Pasar el bloque actual de A a B")
        accion("bloque_ba", "Bloque A ← B", lambda: self.pasar_bloque(self.actual, "b"), atajo("Left"),
               "Pasar el bloque actual de B a A")
        barra.addSeparator()
        accion("todo_ab", "Archivo completo A → B", lambda: self.pasar_todo("a"),
               ayuda="Dejar B idéntico a A (se aplica al guardar)")
        accion("todo_ba", "Archivo completo A ← B", lambda: self.pasar_todo("b"),
               ayuda="Dejar A idéntico a B (se aplica al guardar)")
        barra.addSeparator()
        accion("deshacer", "Deshacer", lambda: self._editor_activo().undo())
        accion("rehacer", "Rehacer", lambda: self._editor_activo().redo())
        barra.addSeparator()
        accion("guardar", "Guardar", self.guardar_todo, QKeySequence(QKeySequence.Save),
               "Guardar los lados modificados")
        accion("recargar", "Recargar", self.recargar, QKeySequence("F5"), "Volver a leer ambos archivos del disco")
        esp = QCheckBox("Ignorar espacios", checked=self.opc.ignorar_espacios)
        esp.toggled.connect(self._cambiar_espacios)
        hueco = QWidget()
        hueco.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        barra.addWidget(hueco)
        barra.addWidget(esp)

        self.aviso = QWidget(visible=False)
        self.aviso.setAutoFillBackground(True)
        self.aviso_texto = QLabel(wordWrap=True)
        self.aviso_guardar = QPushButton("Guardar ahora", clicked=lambda *_: self.guardar_todo())
        fila_aviso = QHBoxLayout(self.aviso)
        fila_aviso.setContentsMargins(8, 4, 8, 4)
        fila_aviso.addWidget(self.aviso_texto, 1)
        fila_aviso.addWidget(self.aviso_guardar)
        self.rotulo = {l: Ruta() for l in "ab"}
        self.detalle_fmt = {l: QLabel() for l in "ab"}
        self.info = QLabel(alignment=Qt.AlignCenter)
        self.info.setContentsMargins(8, 0, 8, 0)

        rejilla = QGridLayout()
        rejilla.setContentsMargins(6, 0, 6, 4)
        rejilla.setSpacing(0)
        rejilla.setVerticalSpacing(3)
        for col, l in ((0, "a"), (2, "b")):
            fila = QHBoxLayout()
            fila.addWidget(self.rotulo[l], 1)
            fila.addWidget(self.detalle_fmt[l])
            rejilla.addLayout(fila, 0, col)
            rejilla.addWidget(self.ed[l], 1, col)
            rejilla.setColumnStretch(col, 1)
        rejilla.addWidget(self.info, 0, 1)
        rejilla.addWidget(self.enlaces, 1, 1)
        rejilla.setRowStretch(1, 1)
        caja = QVBoxLayout(self)
        caja.setContentsMargins(0, 0, 0, 0)
        caja.setSpacing(4)
        caja.addWidget(barra)
        caja.addWidget(self.aviso)
        caja.addLayout(rejilla, 1)

    def _cargar_editor(self, l):
        d = self.docs[l]
        self.fiel[l] = self.ed[l].poner_texto(d.texto)
        self.ed[l].setReadOnly(not self.fiel[l])
        self.formato[l], self.crear[l], self._antes_de_copiar[l] = d.formato, False, None

    def _conectar(self, l):
        e = self.ed[l]
        e.textChanged.connect(lambda: self._texto_cambiado(l))
        e.modificationChanged.connect(lambda *_: self._refrescar())
        e.cursorPositionChanged.connect(lambda: self._cursor_movido(l))
        e.verticalScrollBar().valueChanged.connect(lambda *_: self._sincronizar(l))
        e.horizontalScrollBar().valueChanged.connect(
            lambda v: self.ed[OTRO[l]].horizontalScrollBar().setValue(v))
        e.updateRequest.connect(lambda *_: self.enlaces.update())

    # ---- estado ----
    def editable(self, l):
        return self.fiel[l]

    def modificado(self, l):
        return self.ed[l].document().isModified() or self.crear[l] or self.formato[l] != self.docs[l].formato

    def titulo(self):
        a, b = (os.path.basename(self.docs[l].ruta) for l in "ab")
        marca = "● " if any(self.modificado(l) for l in "ab") else ""
        return marca + (a if a == b else f"{a} ⟷ {b}")

    def _editor_activo(self):
        return self.ed["a"] if self.ed["a"].hasFocus() else self.ed["b"] if self.ed["b"].hasFocus() \
            else self.ed[self._ultimo]

    def lineas(self, l):
        return self.ed[l].texto().split("\n")

    def _texto_cambiado(self, l):
        self._ultimo = l
        previo = self._antes_de_copiar[l]
        if previo and self.ed[l].texto() == previo[0]:
            # Se deshizo "Archivo completo": vuelve también la codificación y el fin de línea.
            self.formato[l], self.crear[l], self._antes_de_copiar[l] = previo[1], previo[2], None
        self._reloj.start(max(120, min(1500, int(self._costo * 3000))))

    def _cambiar_espacios(self, v):
        self.opc.ignorar_espacios = v
        self.recalcular()

    def recalcular(self):
        self._reloj.stop()
        t = time.perf_counter()
        la, lb = self.lineas("a"), self.lineas("b")
        self.bloques = nucleo.calcular_bloques(la, lb, self.opc)
        self._inicios = {l: [b.rango(l)[0] for b in self.bloques] for l in "ab"}
        det, pares = {"a": {}, "b": {}}, 0
        for b in self.bloques:
            if b.op != "replace":
                continue
            for k in range(min(b.i2 - b.i1, b.j2 - b.j1)):
                pares += 1
                if pares > 3000:
                    break
                det["a"][b.i1 + k], det["b"][b.j1 + k] = nucleo.detalle_linea(la[b.i1 + k], lb[b.j1 + k])
        for l in "ab":
            self.ed[l].bloques, self.ed[l].detalle = self.bloques, det[l]
        self._costo = time.perf_counter() - t
        self._fijar_actual(min(self.actual, len(self.bloques) - 1))

    def _asegurar_al_dia(self):
        if self._reloj.isActive():
            self._tras_editar()

    def _tras_editar(self):
        antes, n = self.bloques, len(self.bloques)
        self.recalcular()
        arriba, abajo = self._pantalla(self._ultimo)
        if self.bloques == antes or not arriba <= self.ed[self._ultimo].textCursor().blockNumber() <= abajo:
            return      # nada cambió, o el cursor quedó fuera de la vista: no sirve de referencia
        self._libre = None
        self._cursor_movido(self._ultimo)
        if self._libre and len(self.bloques) < n:
            self._fijar_actual(-1)      # la diferencia que se editó ya no existe: ninguna queda marcada

    def _refrescar(self):
        for l in "ab":
            d = self.docs[l]
            marca = "● " if self.modificado(l) else ""
            extra = "" if d.existe else "  (no existe: se creará al guardar)"
            self.rotulo[l].poner(f"{l.upper()}:  {marca}{d.ruta}{extra}")
            self.rotulo[l].setToolTip(d.ruta)
            self.detalle_fmt[l].setText(self.formato[l].descripcion() if d.existe or self.modificado(l) else "")
            self.acciones["bloque_ab" if l == "b" else "bloque_ba"].setEnabled(self.actual >= 0 and self.editable(l))
            self.acciones["todo_ab" if l == "b" else "todo_ba"].setEnabled(
                self.editable(l) and self.editable(OTRO[l]) and
                (self.docs[OTRO[l]].existe or self.modificado(OTRO[l])))
        n = len(self.bloques)
        falta = any(self.modificado(l) for l in "ab")
        self.info.setText(f"{self.actual + 1} de {n}" if n and self.actual >= 0 else f"{n} dif." if n
                          else "Sin guardar" if falta else "Iguales")
        self.acciones["guardar"].setEnabled(falta)
        self.acciones["guardar"].setText("● Guardar" if falta else "Guardar")
        self._habilitar_navegacion()
        self._mostrar_aviso()
        for w in (self.ed["a"].viewport(), self.ed["b"].viewport(), self.enlaces):
            w.update()
        self.titulo_cambiado.emit()

    def _mostrar_aviso(self):
        textos = [f"{l.upper()} contiene caracteres que el editor no puede conservar: es de solo lectura. "
                  "Cópialo completo desde la vista de carpetas." for l in "ab" if not self.fiel[l]]
        fa, fb = self.formato["a"], self.formato["b"]
        lados = [l.upper() for l in "ab" if self.modificado(l)]
        listo = bool(lados) and not self.bloques
        if listo:
            textos.append(f"Ya no hay diferencias, pero falta guardar {' y '.join(lados)}: "
                          "en el disco los archivos siguen distintos.")
        if not self.bloques and self.docs["a"].existe and self.docs["b"].existe \
                and (fa.codificacion, fa.bom, fa.eol, bool(fa.mezcla)) != (fb.codificacion, fb.bom, fb.eol, bool(fb.mezcla)):
            textos.append("El texto es el mismo, pero cambia la codificación o el fin de línea. "
                          "«Archivo completo» los deja idénticos.")
        c = colores(self.ed["a"])
        self.aviso_texto.setText("\n".join(textos))
        self.aviso_guardar.setVisible(listo)
        paleta = self.aviso.palette()
        paleta.setColor(QPalette.Window, c["aviso"])
        self.aviso.setPalette(paleta)
        self.aviso.setVisible(bool(textos))

    # ---- navegación ----
    def showEvent(self, ev):
        super().showEvent(ev)
        if self._estado_inicial:
            self._estado_inicial = False
            QTimer.singleShot(0, lambda: self.ir_a(0))
            self.ed["b" if self.docs["b"].existe else "a"].setFocus()

    def _fijar_actual(self, k):
        self.actual = k
        for l in "ab":
            self.ed[l].actual = k
        self._refrescar()

    def _vecinos(self):
        """Índices del bloque anterior y del siguiente; quedan fuera de rango si no hay más.

        Siempre a partir de lo que se ve: si se bajó con la rueda, no se vuelve al bloque marcado antes."""
        if self._libre:
            linea = self.ed[self._libre].textCursor().blockNumber()
            arriba, abajo = self._pantalla(self._libre)
            if arriba <= linea <= abajo:
                sig = bisect.bisect_right(self._inicios[self._libre], linea)
                return sig - 1, sig
        if self._se_ve(self.actual):
            return self.actual - 1, self.actual + 1
        sig = bisect.bisect_left(self._inicios["b"], self._pantalla("b")[0])
        return sig - 1, sig

    def _pantalla(self, l):
        """Primera y última línea visibles de un lado."""
        arriba = self.ed[l].firstVisibleBlock().blockNumber()
        return arriba, arriba + max(1, self.ed[l].verticalScrollBar().pageStep()) - 1

    def _se_ve(self, k):
        if not 0 <= k < len(self.bloques):
            return False
        for l in "ab":
            (d1, d2), (arriba, abajo) = self.bloques[k].rango(l), self._pantalla(l)
            if d1 <= abajo and max(d2 - 1, d1) >= arriba:
                return True
        return False

    def _seguir_vista(self):
        """Al desplazarse, el bloque marcado pasa a ser uno de los visibles, o ninguno."""
        if not self._se_ve(self.actual):
            arriba, abajo = self._pantalla("b")
            k = bisect.bisect_left(self._inicios["b"], (arriba + abajo) // 2)
            cerca = [x for x in (k, k - 1) if self._se_ve(x)]
            nuevo = cerca[0] if cerca else -1
            if nuevo != self.actual:
                self._fijar_actual(nuevo)
        self._habilitar_navegacion()

    def _habilitar_navegacion(self):
        ant, sig = self._vecinos()
        self.acciones["anterior"].setEnabled(ant >= 0)
        self.acciones["siguiente"].setEnabled(sig < len(self.bloques))

    def mover(self, paso):
        """Va al bloque anterior o siguiente. En los extremos se queda donde está."""
        self._asegurar_al_dia()
        self.ir_a(self._vecinos()[0 if paso < 0 else 1], paso)

    def ir_a(self, k, paso=0):
        """Marca el bloque k y lo muestra. Con paso, la vista solo se mueve en ese sentido."""
        if not 0 <= k < len(self.bloques):
            return
        self._libre = None
        b = self.bloques[k]
        desde = {l: self.ed[l].verticalScrollBar().value() for l in "ab"}
        self._moviendo = True
        try:
            for l in "ab":
                e = self.ed[l]
                d1, _ = b.rango(l)
                c = e.textCursor()
                c.setPosition(e.document().findBlockByNumber(min(d1, e.blockCount() - 1)).position())
                e.setTextCursor(c)
                filas = max(1, len(e.lineas_visibles()))
                barra = e.verticalScrollBar()
                destino = max(0, d1 - filas // 3)
                if paso:
                    destino = (max if paso > 0 else min)(destino, desde[l])
                barra.setValue(destino)
        finally:
            self._moviendo = False
        self._fijar_actual(k)

    def _cursor_movido(self, l):
        if self._moviendo:
            return
        self._ultimo = l
        n = self.ed[l].textCursor().blockNumber()
        for k, b in enumerate(self.bloques):
            d1, d2 = b.rango(l)
            if d1 <= n < d2:
                self._libre = None
                if k != self.actual:
                    self._fijar_actual(k)
                else:
                    self._habilitar_navegacion()
                return
        self._libre = l
        self._habilitar_navegacion()

    def _equivalente(self, l, linea):
        """Posición en el otro lado que corresponde a una línea (puede ser fraccionaria)."""
        o, p = OTRO[l], (0, 0)
        k = bisect.bisect_right(self._inicios[l], linea) - 1
        if k >= 0:
            (s1, s2), (d1, d2) = self.bloques[k].rango(l), self.bloques[k].rango(o)
            if linea < s2:
                return d1 + (linea - s1) * (d2 - d1) / (s2 - s1)
            p = (s2, d2)
        return p[1] + linea - p[0]

    def _sincronizar(self, l):
        self.enlaces.update()
        if self._moviendo:
            return
        self._moviendo = True
        try:
            e, f = self.ed[l], self.ed[OTRO[l]]
            barra, otra = e.verticalScrollBar(), f.verticalScrollBar()
            # El punto de referencia baja con la barra: así ambos llegan al inicio y al final.
            frac = barra.value() / barra.maximum() if barra.maximum() else 0
            ref = barra.value() + frac * barra.pageStep()
            otra.setValue(round(self._equivalente(l, ref) - frac * otra.pageStep()))
        finally:
            self._moviendo = False
        self._seguir_vista()

    # ---- pasar contenido ----
    def pasar_bloque(self, k, origen, sin_reemplazar=False):
        antes = self.bloques
        self._asegurar_al_dia()
        if self.bloques != antes or not 0 <= k < len(self.bloques):
            return      # el texto cambió bajo la flecha: ya se redibujó, que la persona elija de nuevo
        destino = OTRO[origen]
        if not self.editable(destino):
            return
        b = self.bloques[k]
        s1, s2 = b.rango(origen)
        d1, d2 = b.rango(destino)
        self._moviendo = True
        try:
            self.ed[destino].reemplazar(d2 if sin_reemplazar else d1, d2, self.lineas(origen)[s1:s2])
        finally:
            self._moviendo = False
        self.ed[destino].setFocus()     # para que Deshacer actúe sobre el lado que cambió
        self._ultimo = destino
        self.recalcular()
        if k < len(self.bloques):
            self.ir_a(k)
        else:       # era el último: la vista se queda ahí en vez de retroceder al anterior
            self._libre = destino
            self._fijar_actual(-1)

    def pasar_todo(self, origen):
        destino = OTRO[origen]
        if not (self.editable(origen) and self.editable(destino)):
            return
        e, nuevo = self.ed[destino], self.ed[origen].texto()
        previo = (e.texto(), self.formato[destino], self.crear[destino])
        if previo[0] != nuevo:
            e.reemplazar(0, e.blockCount(), nuevo.split("\n"))
            self._antes_de_copiar[destino] = previo
        self.formato[destino] = self.formato[origen]
        self.crear[destino] = not self.docs[destino].existe
        e.setFocus()
        self._ultimo = destino
        self.recalcular()

    # ---- disco ----
    def guardar(self, l):
        d, texto = self.docs[l], self.ed[l].texto()
        fmt, forzar = self.formato[l], False
        if not d.existe and not self.crear[l] and fmt == nucleo.Formato():
            o = self.formato[OTRO[l]]       # archivo nuevo: mismo formato que el original
            fmt = nucleo.Formato(o.codificacion, o.bom, o.eol)
        while True:
            try:
                d.guardar(texto, fmt, forzar)
                break
            except nucleo.CambioEnDisco:
                if preguntar(self, "ClearMerge", f"Otro programa modificó este archivo mientras lo tenías abierto:\n"
                             f"{d.ruta}\n\nSi lo sobrescribes, se pierden esos cambios.", ["Sobrescribir"], None) is None:
                    return False
                forzar = True
            except nucleo.NoCodificable as e:
                if preguntar(self, "ClearMerge", f"La codificación {fmt.descripcion()} no admite «{e}».\n\n"
                             f"¿Guardar {l.upper()} en UTF-8?", ["Guardar en UTF-8"], None) is None:
                    return False
                fmt = nucleo.Formato("utf-8", b"", fmt.eol, fmt.mezcla)
            except OSError as e:
                avisar(self, f"No se pudo guardar {d.ruta}:\n{e.strerror or e}", error=True)
                return False
        self.formato[l], self.crear[l], self._antes_de_copiar[l] = d.formato, False, None
        self.ed[l].document().setModified(False)
        self._refrescar()
        return True

    def guardar_todo(self):
        hechos = [self.guardar(l) for l in "ab" if self.modificado(l)]
        if any(hechos):
            self.guardado.emit()
        return all(hechos)

    def puede_cerrar(self):
        lados = " y ".join(l.upper() for l in "ab" if self.modificado(l))
        if not lados:
            return True
        r = preguntar(self, "ClearMerge", f"Hay cambios sin guardar en {lados}:\n{self.titulo()}",
                      ["Guardar", "No guardar"])
        return r == 1 or (r == 0 and self.guardar_todo())

    def recargar(self, preguntando=True):
        if preguntando and any(self.modificado(l) for l in "ab") and preguntar(
                self, "ClearMerge", "Se perderán los cambios sin guardar.", ["Recargar"], None) is None:
            return
        try:
            nuevos = {l: nucleo.Documento(self.docs[l].ruta) for l in "ab"}
        except (nucleo.NoEsTexto, OSError) as e:
            avisar(self, f"No se pudo recargar:\n{e}", error=True)
            return
        self.docs = nuevos
        self._moviendo = True
        pos = {l: (self.ed[l].verticalScrollBar().value(), self.ed[l].textCursor().blockNumber()) for l in "ab"}
        for l in "ab":
            self._cargar_editor(l)
            e = self.ed[l]
            c = e.textCursor()
            c.setPosition(e.document().findBlockByNumber(min(pos[l][1], e.blockCount() - 1)).position())
            e.setTextCursor(c)
        self.recalcular()
        for l in "ab":
            self.ed[l].verticalScrollBar().setValue(pos[l][0])
        self._moviendo = False
        self._seguir_vista()

    def revisar_disco(self):
        """Si cambió en disco y no hay nada sin guardar, se vuelve a leer solo."""
        if not any(self.modificado(l) for l in "ab") and any(self.docs[l].cambio_en_disco() for l in "ab"):
            self.recargar(preguntando=False)
