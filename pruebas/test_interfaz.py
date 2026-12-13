import os
import random
import sys
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_nucleo
import nucleo as N
import comparador
import vista_archivo
import vista_carpetas
from comun import atajo

app = QApplication.instance() or QApplication([])


class ConVentana(test_nucleo.Base):
    def setUp(self):
        super().setUp()
        self.avisos, self.preguntas, self.respuesta = [], [], 0
        def avisar(_, t, error=False): self.avisos.append(t)
        def preguntar(_, titulo, t, *a, **k): self.preguntas.append(t); return self.respuesta
        for m in (comparador, vista_archivo, vista_carpetas):
            for n, f in (("avisar", avisar), ("preguntar", preguntar)):
                if hasattr(m, n):
                    p = mock.patch.object(m, n, f); p.start(); self.addCleanup(p.stop)
        p = mock.patch.object(vista_carpetas, "papelera", self.papelera); p.start(); self.addCleanup(p.stop)
        self.v = comparador.Ventana(); self.v.show()

    def tearDown(self):
        self.respuesta = 1
        self.v.close(); self.v.deleteLater(); app.processEvents()
        super().tearDown()

    def archivos(self, a, b, **k):
        pa = self.poner(self.a, "x.txt", a) if a is not None else os.path.join(self.a, "x.txt")
        pb = self.poner(self.b, "x.txt", b) if b is not None else os.path.join(self.b, "x.txt")
        w = self.v.abrir_archivos(pa, pb, N.Opciones(**k)); app.processEvents(); QTest.qWait(5)
        return w

    def carpetas(self):
        c = self.v.nueva_carpetas(self.a, self.b); self.esperar(c); return c

    def esperar(self, c):
        fin = time.time() + 10
        while c.ocupado() and time.time() < fin:
            QTest.qWait(5)
        self.assertFalse(c.ocupado())

    def elegir(self, c, *rels):
        c.arbol.clearSelection()
        for i in c._filas():
            if i.data(0, vista_carpetas.NODO).rel.replace(os.sep, "/") in rels:
                c.arbol.setCurrentItem(i); i.setSelected(True)

    def filas(self, c):
        return {i.data(0, vista_carpetas.NODO).rel.replace(os.sep, "/") for i in c._filas()}


class Archivo(ConVentana):
    def test_pasar_bloque_guardar_y_deshacer(self):
        w = self.archivos(b"1\n2\n3\n", b"1\r\nX\r\n3\r\n4\r\n")
        self.assertEqual(len(w.bloques), 2)
        w.pasar_bloque(0, "a")
        self.assertEqual(w.ed["b"].texto(), "1\n2\n3\n4\n")
        self.assertTrue(w.titulo().startswith("●"))
        w.acciones["deshacer"].trigger(); w.recalcular()
        self.assertEqual(w.ed["b"].texto(), "1\nX\n3\n4\n"); self.assertFalse(w.modificado("b"))
        w.pasar_bloque(0, "a"); self.assertTrue(w.guardar_todo())
        self.assertEqual(self.leer(self.b, "x.txt"), b"1\r\n2\r\n3\r\n4\r\n")
        self.assertEqual(self.leer(self.a, "x.txt"), b"1\n2\n3\n")

    def test_pasar_bloques_equivale_a_la_logica(self):
        r = random.Random(5)
        for _ in range(150):
            a, b = ("\n".join(r.choice(["", "a", "b", "c d"]) for _ in range(r.randint(1, 9))) for _ in "ab")
            w = vista_archivo.VistaArchivo(self.poner(self.a, "r", a.encode()), self.poner(self.b, "r", b.encode()), N.Opciones())
            o = r.choice("ab"); d = vista_archivo.OTRO[o]
            while w.bloques:
                k = r.randrange(len(w.bloques)); bl = w.bloques[k]
                esperado = N.reemplazar_lineas(w.lineas(d), *bl.rango(d), w.lineas(o)[slice(*bl.rango(o))])
                w.pasar_bloque(k, o); self.assertEqual(w.lineas(d), esperado)
            self.assertEqual(w.ed["a"].texto(), w.ed["b"].texto())

    def test_insertar_sin_reemplazar(self):
        w = self.archivos(b"1\na\n3\n", b"1\nb\n3\n"); w.pasar_bloque(0, "a", True)
        self.assertEqual(w.ed["b"].texto(), "1\nb\na\n3\n")

    def test_editar_a_mano_y_guardar(self):
        w = self.archivos(b"hola\n", b"hol\n"); e = w.ed["b"]
        e.setFocus(); c = e.textCursor(); c.movePosition(c.MoveOperation.EndOfLine); e.setTextCursor(c)
        QTest.keyClicks(e, "a"); QTest.keyClick(e, Qt.Key_Return, Qt.ShiftModifier); QTest.keyClicks(e, "fin")
        QTest.qWait(250)
        self.assertEqual(e.texto(), "hola\nfin\n"); self.assertEqual([b.op for b in w.bloques], ["insert"])
        w.acciones["guardar"].trigger(); self.assertEqual(self.leer(self.b, "x.txt"), b"hola\nfin\n")

    def test_flecha_con_el_raton(self):
        w = self.archivos(b"1\n2\n", b"1\nX\n"); w.enlaces.grab()
        r = next(r for r, k, l in w.enlaces.zonas if l == "a")
        QTest.mouseClick(w.enlaces, Qt.LeftButton, Qt.NoModifier, r.center().toPoint())
        self.assertEqual(w.ed["b"].texto(), "1\n2\n"); self.assertEqual(w.bloques, [])

    def test_atajos(self):
        w = self.archivos(b"1\n2\n3\n4\n", b"1\nX\n3\nY\n"); self.v.activateWindow(); app.processEvents()
        def tecla(k): QTest.keySequence(w.ed["b"], atajo(k)); app.processEvents()
        self.assertEqual(w.actual, 0); tecla("Down"); self.assertEqual(w.actual, 1)
        tecla("Right"); self.assertEqual(w.ed["b"].texto(), "1\nX\n3\n4\n")
        tecla("Up"); tecla("Left"); self.assertEqual(w.ed["a"].texto(), "1\nX\n3\n4\n")

    def largo(self):
        a = ["l%d" % k for k in range(1000)]; b = list(a)
        for k in (10, 400, 990): b[k] = "cambio"
        w = self.archivos("\n".join(a).encode(), "\n".join(b).encode())
        return w, lambda: tuple(w.acciones[k].isEnabled() for k in ("anterior", "siguiente"))

    def test_siguiente_se_detiene_en_el_ultimo(self):
        w, activas = self.largo(); r = [(w.actual, activas())]
        for p in (1, 1, 1, 1): w.mover(p); r.append((w.actual, activas()))
        fin = (2, (True, False)); self.assertEqual(r, [(0, (False, True)), (1, (True, True)), fin, fin, fin])
        y = w.ed["a"].verticalScrollBar().value(); w.acciones["siguiente"].trigger(); self.assertEqual(w.ed["a"].verticalScrollBar().value(), y)
        for _ in range(5): w.mover(-1)
        self.assertEqual((w.actual, activas()), (0, (False, True)))

    def test_navega_desde_el_cursor(self):
        w, activas = self.largo(); e = w.ed["b"]; w.ir_a(2)
        def cursor(n): c = e.textCursor(); c.setPosition(e.document().findBlockByNumber(n).position()); e.setTextCursor(c)
        cursor(200); self.assertEqual(activas(), (True, True)); w.mover(1); self.assertEqual(w.actual, 1)
        cursor(200); w.mover(-1); self.assertEqual(w.actual, 0)
        cursor(995); self.assertEqual(activas(), (True, False)); cursor(0); self.assertEqual(activas(), (False, True))

    def test_bajar_con_la_rueda_y_siguiente_no_retrocede(self):
        w, activas = self.largo(); s = w.ed["a"].verticalScrollBar(); self.assertEqual(w.actual, 0)
        s.setValue(600); self.assertEqual((w.actual, activas()), (-1, (True, True)))
        w.mover(1); self.assertEqual(w.actual, 2)
        w.ir_a(0); s.setValue(s.maximum()); self.assertEqual((w.actual, activas()), (2, (True, False)))
        y = s.value(); w.mover(1); self.assertEqual(s.value(), y)
        w.ir_a(0); s.setValue(600); w.mover(-1); self.assertEqual(w.actual, 1)

    def test_recalculo_pendiente_no_hace_retroceder(self):
        w, _ = self.largo(); s = w.ed["a"].verticalScrollBar(); s.setValue(390); self.assertEqual(w.actual, 1)
        w._texto_cambiado("b"); w.mover(1); self.assertEqual(w.actual, 2)

    def test_siguiente_nunca_sube_la_vista(self):
        a = ["l%d" % k for k in range(500)]; b = [x + "!" if k % 9 == 0 else x for k, x in enumerate(a)]
        w = self.archivos("\n".join(a).encode(), "\n".join(b).encode()); s = [w.ed[l].verticalScrollBar() for l in "ab"]
        for inicio in (0, 37, 250, 440, s[0].maximum()):
            for paso in (1, -1):
                s[0].setValue(inicio); previo, act = [x.value() for x in s], None
                for _ in range(70):
                    w.mover(paso); y = [x.value() for x in s]
                    self.assertTrue(all((n - p) * paso >= 0 for n, p in zip(y, previo)), (inicio, paso, previo, y))
                    self.assertTrue(act is None or (w.actual - act) * paso >= 0); self.assertTrue(w._se_ve(w.actual))
                    previo, act = y, w.actual
                self.assertEqual(w.actual, len(w.bloques) - 1 if paso > 0 else 0)

    def test_recargar_conserva_la_posicion(self):
        w, _ = self.largo(); w.ir_a(1); w.recargar(False); self.assertEqual(w.actual, 1); w.mover(1); self.assertEqual(w.actual, 2)

    def test_quitar_una_diferencia_escribiendo_y_seguir(self):
        w, _ = self.largo(); w.ir_a(1); e = w.ed["b"]; w._ultimo = "b"; c = e.textCursor()
        c.movePosition(c.MoveOperation.EndOfLine, c.MoveMode.KeepAnchor); e.setTextCursor(c); QTest.keyClicks(e, "l400"); QTest.qWait(250)
        self.assertEqual((len(w.bloques), w.actual), (2, -1)); w.mover(1); self.assertEqual(w.actual, 1); self.assertEqual(w.bloques[1].i1, 990)

    def test_pasar_el_ultimo_bloque_no_retrocede(self):
        w, activas = self.largo(); w.ir_a(2); y = w.ed["b"].verticalScrollBar().value(); w.pasar_bloque(2, "a")
        self.assertEqual(w.ed["b"].verticalScrollBar().value(), y); self.assertEqual(len(w.bloques), 2); self.assertEqual(activas(), (True, False))
        w.mover(-1); self.assertEqual(w.actual, 1); w.pasar_bloque(0, "a"); self.assertEqual(w.actual, 0)

    def test_archivo_completo_crea_el_que_falta(self):
        datos = "año\r\nb\n".encode("cp1252")
        w = self.archivos(datos, None); w.pasar_todo("a"); self.assertFalse(os.path.exists(os.path.join(self.b, "x.txt")))
        w.guardar_todo(); self.assertEqual(self.leer(self.b, "x.txt"), datos)

    def test_archivo_vacio_que_falta(self):
        w = self.archivos(b"", None); w.pasar_todo("a"); w.guardar_todo(); self.assertEqual(self.leer(self.b, "x.txt"), b"")

    def test_solo_un_bloque_crea_archivo_con_formato_del_original(self):
        w = self.archivos(b"1\r\n2\r\n", None); w.pasar_bloque(0, "a"); w.guardar_todo()
        self.assertEqual(self.leer(self.b, "x.txt"), b"1\r\n2\r\n")

    def test_guardar_sin_cambios_no_crea_archivo(self):
        w = self.archivos(b"1\n", None); w.guardar_todo(); self.assertEqual(os.listdir(self.b), [])

    def test_deshacer_archivo_completo_recupera_formato(self):
        w = self.archivos(b"1\r\n", b"2\n"); w.pasar_todo("a"); w.acciones["deshacer"].trigger()
        self.assertEqual(w.formato["b"].eol, "\n"); self.assertFalse(w.modificado("b"))

    def test_mismo_texto_distinto_formato_avisa(self):
        w = self.archivos(b"1\r\n", b"1\n"); self.assertTrue(w.aviso.isVisible())
        w.pasar_todo("a"); w.guardar_todo(); self.assertEqual(self.leer(self.b, "x.txt"), b"1\r\n")

    def test_espacio_duro_emoji_y_caracteres_no_representables(self):
        w = self.archivos("a b 😀x\n".encode(), "a b 😀y\n".encode()); w.grab()
        w.pasar_bloque(0, "a"); w.guardar_todo(); self.assertEqual(self.leer(self.b, "x.txt"), "a b 😀x\n".encode())
        self.v.cerrar_pestana(self.v.tabs.indexOf(w))
        w = self.archivos("a b\n".encode(), b"z\n"); self.assertFalse(w.editable("a")); self.assertTrue(w.ed["a"].isReadOnly())

    def test_cambio_externo(self):
        w = self.archivos(b"1\n", b"2\n"); w.pasar_bloque(0, "a"); self.poner(self.b, "x.txt", b"fuera\n"); self.respuesta = None
        self.assertFalse(w.guardar_todo()); self.assertEqual(self.leer(self.b, "x.txt"), b"fuera\n"); self.assertTrue(w.modificado("b"))
        self.respuesta = 0; self.assertTrue(w.guardar_todo()); self.assertEqual(self.leer(self.b, "x.txt"), b"1\n")
        self.poner(self.a, "x.txt", b"otro\n"); w.revisar_disco(); self.assertEqual(w.ed["a"].texto(), "otro\n")

    def test_no_codificable_pregunta(self):
        w = self.archivos("año\n→\n".encode(), "año\n".encode("cp1252")); w.pasar_bloque(0, "a"); self.respuesta = None
        self.assertFalse(w.guardar_todo()); self.assertEqual(self.leer(self.b, "x.txt"), "año\n".encode("cp1252"))
        self.respuesta = 0; self.assertTrue(w.guardar_todo()); self.assertEqual(self.leer(self.b, "x.txt"), "año\n→\n".encode())

    def test_cerrar_con_cambios(self):
        w = self.archivos(b"1\n", b"2\n"); w.pasar_bloque(0, "a"); n = self.v.tabs.count(); self.respuesta = None
        self.v.cerrar_pestana(self.v.tabs.indexOf(w)); self.assertEqual(self.v.tabs.count(), n)

    def test_scroll_sincronizado(self):
        a = [b"l%d" % k for k in range(600)]; b = a[:50] + [b"n%d" % k for k in range(200)] + a[50:]
        w = self.archivos(b"\n".join(a), b"\n".join(b)); s = {l: w.ed[l].verticalScrollBar() for l in "ab"}
        s["b"].setValue(0); self.assertEqual(s["a"].value(), 0)
        s["b"].setValue(s["b"].maximum()); self.assertEqual(s["a"].value(), s["a"].maximum())
        s["a"].setValue(300); self.assertAlmostEqual(s["b"].value(), 500, delta=2)


class Carpetas(ConVentana):
    def test_copiar_archivo_que_falta_en_subcarpeta(self):
        self.poner(self.a, "s/t/n.txt", b"1"); c = self.carpetas()
        self.assertEqual(self.filas(c), {"s", "s/t", "s/t/n.txt"})
        self.elegir(c, "s/t/n.txt"); c.copiar("a"); self.esperar(c)
        self.assertEqual(self.leer(self.b, "s/t/n.txt"), b"1"); self.assertEqual(self.preguntas + self.avisos, [])
        self.assertEqual(self.filas(c), set()); self.assertIn("Sin diferencias", c.estado.text())

    def test_sobrescribir_pregunta(self):
        self.poner(self.a, "x", b"1"); self.poner(self.b, "x", b"2"); c = self.carpetas(); self.elegir(c, "x")
        self.respuesta = None; c.copiar("a"); self.esperar(c); self.assertEqual(self.leer(self.b, "x"), b"2"); self.assertEqual(len(self.preguntas), 1)
        self.respuesta = 0; c.copiar("a"); self.esperar(c); self.assertEqual(self.leer(self.b, "x"), b"1")

    def test_cambiar_ruta_sin_comparar_no_afecta_otra_carpeta(self):
        otra = self.carpeta("otra"); self.poner(otra, "x"); self.poner(self.a, "x"); c = self.carpetas(); self.elegir(c, "x")
        c.campo["a"].setText(otra); c.eliminar("a"); self.esperar(c)
        self.assertEqual((os.listdir(otra), os.listdir(self.a)), (["x"], []))

    def test_eliminar_avisa_de_ocultos(self):
        self.poner(self.a, "p/x"); self.poner(self.a, "p/.git/HEAD"); c = self.carpetas(); self.elegir(c, "p"); self.respuesta = None
        c.eliminar("a"); self.assertIn("filtro oculta", self.preguntas[0]); self.assertTrue(os.path.exists(os.path.join(self.a, "p", "x")))

    def test_guardar_actualiza_la_vista_de_carpetas(self):
        self.poner(self.a, "x", b"1\n"); self.poner(self.b, "x", b"2\n"); c = self.carpetas()
        it = c._filas()[0]; c._activar(it); w = self.v.tabs.currentWidget(); self.assertIsInstance(w, vista_archivo.VistaArchivo)
        w.pasar_bloque(0, "a"); w.guardar_todo(); self.esperar(c); self.assertEqual(self.filas(c), set())

    def test_doble_clic_y_enter_abren_una_sola_vez(self):
        for r, d in ((self.a, b"1"), (self.b, b"2")): self.poner(r, "s/x", d)
        c = self.carpetas(); s, x = c._filas(); ar = c.arbol
        with mock.patch.object(c, "_abrir_nodo") as f:
            def doble(i):
                p = ar.visualItemRect(i).center()
                QTest.mouseClick(ar.viewport(), Qt.LeftButton, Qt.NoModifier, p); QTest.mouseDClick(ar.viewport(), Qt.LeftButton, Qt.NoModifier, p)
            doble(x); self.assertEqual(f.call_count, 1)
            self.v.activateWindow(); ar.setFocus(); app.processEvents(); QTest.keyClick(ar, Qt.Key_Return); self.assertEqual(f.call_count, 2)
            doble(s); self.assertFalse(s.isExpanded()); self.assertEqual(f.call_count, 2)

    def fusionar(self, *rels):
        for r in rels:
            self.poner(self.a, r, b"1\n"); self.poner(self.b, r, b"2\n")
        c = self.carpetas(); ws = []
        for r in rels:
            w = self.v.abrir_archivos(*(os.path.join(x, *r.split("/")) for x in (c.comp.rutas["a"], c.comp.rutas["b"])))
            w.pasar_bloque(0, "a"); ws.append(w)
        self.v.tabs.setCurrentWidget(c); return c, ws

    def estado(self, c, rel): return c._items[rel.replace("/", os.sep)].text(vista_carpetas.COL_ESTADO)

    def test_fusionado_sin_guardar_se_senala(self):
        c, (w,) = self.fusionar("s/x"); self.assertEqual(self.estado(c, "s/x"), "● Igual, sin guardar")
        self.assertIn("falta guardar B", w.aviso_texto.text()); self.assertEqual(w.info.text(), "Sin guardar")
        c.actualizar(); self.esperar(c); self.assertEqual(self.estado(c, "s/x"), "● Igual, sin guardar")
        w.acciones["deshacer"].trigger(); w.recalcular(); self.assertEqual(self.estado(c, "s/x"), N.MODIFICADO)

    def test_refrescar_ofrece_guardar_lo_fusionado(self):
        c, ws = self.fusionar("s/x", "y"); self.respuesta = None
        c.acciones["actualizar"].trigger(); self.esperar(c); self.assertEqual(self.leer(self.b, "y"), b"2\n")
        self.respuesta = 1; c.acciones["actualizar"].trigger(); self.esperar(c); self.assertIn("y", self.filas(c))
        self.respuesta = 0; c.acciones["actualizar"].trigger(); self.esperar(c); self.assertEqual(self.filas(c), set())
        self.assertEqual((self.leer(self.b, "s/x"), self.leer(self.b, "y")), (b"1\n", b"1\n")); self.assertEqual(len(self.preguntas), 3)
        c.acciones["actualizar"].trigger(); self.esperar(c); self.assertEqual(len(self.preguntas), 3)

    def test_boton_guardar_del_aviso(self):
        c, (w,) = self.fusionar("x"); w.aviso_guardar.click(); self.esperar(c); self.assertEqual(self.filas(c), set())
        self.assertFalse(w.aviso.isVisibleTo(w))

    def test_refrescar_durante_otra_comparacion_no_se_pierde(self):
        self.poner(self.a, "x"); c = self.carpetas(); reales = []; original = N.Comparacion
        def lenta(*a, **k): r = original(*a, **k); reales.append(1); time.sleep(.1); return r
        with mock.patch.object(N, "Comparacion", lenta):
            c.actualizar()
            while not reales: QTest.qWait(1)
            self.poner(self.b, "x"); c.actualizar(); self.esperar(c); QTest.qWait(20); self.esperar(c)
        self.assertEqual(len(reales), 2); self.assertEqual(self.filas(c), set())

    def test_descartar_quita_la_marca(self):
        c, (w,) = self.fusionar("x"); self.respuesta = 1; self.v.cerrar_pestana(self.v.tabs.indexOf(w))
        self.assertEqual(self.estado(c, "x"), N.MODIFICADO)

    def test_binario_avisa_y_se_copia_completo(self):
        self.poner(self.a, "x", b"\0" * 9); self.poner(self.b, "x", b"\0" * 8); c = self.carpetas(); self.elegir(c, "x"); c.abrir()
        self.assertIn("binario", self.avisos[0]); c.copiar("a"); self.esperar(c); self.assertEqual(self.leer(self.b, "x"), b"\0" * 9)

    def test_contraer_se_recuerda_y_mostrar_iguales(self):
        self.poner(self.a, "s/x"); self.poner(self.a, "i"); self.poner(self.b, "i"); c = self.carpetas()
        self.assertTrue(c._filas()[0].isExpanded()); c._filas()[0].setExpanded(False); c.actualizar(); self.esperar(c)
        self.assertFalse(c._filas()[0].isExpanded()); c.iguales.setChecked(True); self.assertIn("i", self.filas(c))

    def test_navegar_cambios(self):
        for x in ("a/1", "b/2", "3"): self.poner(self.a, x)
        c = self.carpetas(); act = lambda: c.arbol.currentItem().data(0, vista_carpetas.NODO).nombre
        activas = lambda: tuple(c.acciones[k].isEnabled() for k in ("anterior", "siguiente"))
        r = []; self.assertEqual(activas(), (False, True))
        for p in (1, 1, 1, 1, -1, -1, -1): c.ir_a_cambio(p); r.append((act(), activas()))
        ini, med, fin = (False, True), (True, True), (True, False)
        self.assertEqual(r, [("1", ini), ("2", med), ("3", fin), ("3", fin), ("2", med), ("1", ini), ("1", ini)])

    def test_navegar_desde_lo_visible(self):
        for k in range(200): self.poner(self.a, "f%03d" % k)
        c = self.carpetas(); c.ir_a_cambio(1); act = lambda: int(c.arbol.currentItem().text(0)[1:]); self.assertEqual(act(), 0)
        s = c.arbol.verticalScrollBar(); s.setValue(s.maximum() // 2); c.ir_a_cambio(1); self.assertGreater(act(), 50)
        c.arbol.setCurrentItem(c._filas()[0]); s.setValue(s.maximum()); c.ir_a_cambio(1); self.assertGreater(act(), 150)

    def test_los_textos_dicen_origen_y_destino(self):
        c = self.carpetas(); w = self.archivos(b"1\n", b"2\n")
        for v, claves in ((c, ("copiar",)), (w, ("bloque", "todo"))):
            for k in claves:
                self.assertTrue(v.acciones[k + "_ab"].text().endswith("A → B")); self.assertTrue(v.acciones[k + "_ba"].text().endswith("B → A"))

    def test_copiar_de_b_a_a(self):
        self.poner(self.b, "s/x", b"de B"); c = self.carpetas(); self.elegir(c, "s/x"); c.acciones["copiar_ba"].trigger(); self.esperar(c)
        self.assertEqual(self.leer(self.a, "s/x"), b"de B")

    def test_el_titulo_muestra_la_version(self):
        self.carpetas(); self.assertRegex(self.v.windowTitle(), r"ClearMerge \d+\.\d+\.\d+$")
        menus = [a.text() for a in self.v.menuBar().actions()]
        self.assertEqual(menus, ["Archivo", f"Versión {comparador.VERSION}"])
        self.v.menuBar().actions()[1].menu().actions()[0].trigger(); self.assertIn(comparador.VERSION, self.avisos[0])

    def test_carpeta_inexistente(self):
        c = self.v.nueva_carpetas(self.a, self.a + "zz"); self.assertIn("no existe", self.avisos[0]); self.assertFalse(c.ocupado())


if __name__ == "__main__":
    unittest.main()
