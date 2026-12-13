import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nucleo as N

RAIZ_O_WINDOWS = os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.a, self.b = self.carpeta("A"), self.carpeta("B")
        self.tirado = os.path.join(self.tmp, "papelera")
        os.mkdir(self.tirado)

    def tearDown(self):
        for d, ds, _ in os.walk(self.tmp):
            for x in ds:
                p = os.path.join(d, x)
                if not os.path.islink(p):
                    os.chmod(p, 0o755)
        shutil.rmtree(self.tmp)

    def carpeta(self, nombre):
        p = os.path.join(self.tmp, nombre)
        os.makedirs(p, exist_ok=True)
        return p

    def poner(self, raiz, rel, datos=b"x\n"):
        p = os.path.join(raiz, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(datos)
        return p

    def leer(self, raiz, rel):
        with open(os.path.join(raiz, *rel.split("/")), "rb") as f:
            return f.read()

    def papelera(self, ruta):
        shutil.move(ruta, os.path.join(self.tirado, os.path.basename(ruta)))

    def comparar(self, **kw):
        return N.Comparacion(self.a, self.b, N.Opciones(**kw))

    def estados(self, comp):
        return {n.rel.replace(os.sep, "/"): n.estado for n in comp.raiz.recorrer() if n.rel}

    def nodo(self, comp, rel):
        return next(n for n in comp.raiz.recorrer() if n.rel == rel.replace("/", os.sep))

    def copiar(self, comp, origen, *rels):
        pasos, problemas = N.planear_copia([self.nodo(comp, r) for r in rels], origen)
        return problemas + N.ejecutar_copia(comp, pasos, origen, self.papelera)

    def enlace(self, destino, ruta):
        try:
            os.symlink(destino, ruta)
        except OSError:
            self.skipTest("este sistema no permite crear enlaces simbólicos")


class Carpetas(Base):
    def test_estados_en_subcarpetas(self):
        self.poner(self.a, "s/t/mod.txt", b"1\n"); self.poner(self.b, "s/t/mod.txt", b"2\n")
        self.poner(self.a, "s/solo_a.txt"); self.poner(self.b, "n/solo_b.txt")
        self.poner(self.a, "igual.txt"); self.poner(self.b, "igual.txt")
        c = self.comparar()
        self.assertEqual(self.estados(c), {
            "s": N.MODIFICADO, "s/t": N.MODIFICADO, "s/t/mod.txt": N.MODIFICADO, "s/solo_a.txt": N.SOLO_A,
            "n": N.SOLO_B, "n/solo_b.txt": N.SOLO_B, "igual.txt": N.IGUAL})
        self.assertEqual(c.resumen(), {N.MODIFICADO: 1, N.SOLO_A: 1, N.SOLO_B: 1, N.IGUAL: 1})

    def test_carpeta_vacia_cuenta_como_diferencia(self):
        os.mkdir(os.path.join(self.a, "vacia"))
        c = self.comparar()
        self.assertEqual(c.resumen(), {N.SOLO_A: 1})

    @unittest.skipIf(RAIZ_O_WINDOWS, "los permisos no aplican")
    def test_carpeta_ilegible_es_error(self):
        for r in (self.a, self.b):
            self.poner(r, "d/x"); os.chmod(os.path.join(r, "d"), 0)
        c = self.comparar()
        self.assertEqual(self.estados(c), {"d": N.ERROR})
        self.assertEqual(c.resumen(), {N.ERROR: 1})

    @unittest.skipIf(RAIZ_O_WINDOWS, "los permisos no aplican")
    def test_elemento_inaccesible_no_detiene_lo_demas(self):
        self.poner(self.a, "d/x"); self.poner(self.a, "z"); os.chmod(os.path.join(self.a, "d"), 0o444)
        self.assertEqual(self.estados(self.comparar()), {"d": N.SOLO_A, "d/x": N.ERROR, "z": N.SOLO_A})

    def test_enlaces_rotos(self):
        self.enlace("nada", os.path.join(self.a, "roto"))
        self.enlace("nada", os.path.join(self.a, "ambos")); self.enlace("nada", os.path.join(self.b, "ambos"))
        self.assertEqual(self.estados(self.comparar()), {"roto": N.SOLO_A, "ambos": N.IGUAL})

    def test_nombres_que_solo_difieren_en_mayusculas(self):
        self.poner(self.a, "README.md"); self.poner(self.b, "Readme.md")
        insensible = os.path.exists(os.path.join(self.a, "readme.MD"))
        self.assertEqual(len(self.estados(self.comparar())), 1 if insensible else 2)

    def test_rechaza_misma_carpeta_y_anidadas(self):
        with self.assertRaises(ValueError):
            N.Comparacion(self.a, self.a, N.Opciones())
        with self.assertRaises(ValueError):
            N.Comparacion(self.tmp, self.a, N.Opciones())
        with self.assertRaises(ValueError):
            N.Comparacion(self.a, os.path.join(self.tmp, "no-existe"), N.Opciones())

    def test_cancelar(self):
        self.poner(self.a, "x")
        with self.assertRaises(N.Cancelado):
            N.Comparacion(self.a, self.b, N.Opciones(), cancelado=lambda: True)

    def test_codificacion_y_fin_de_linea(self):
        self.poner(self.a, "cod", "año\n".encode()); self.poner(self.b, "cod", "año\n".encode("cp1252"))
        self.poner(self.a, "eol", b"1\r\n"); self.poner(self.b, "eol", b"1\n")
        c = self.comparar()
        self.assertEqual(self.nodo(c, "cod").detalle, "codificación")
        self.assertEqual(self.nodo(c, "eol").estado, N.IGUAL)
        c = self.comparar(ignorar_eol=False)
        self.assertEqual((self.nodo(c, "eol").estado, self.nodo(c, "eol").detalle), (N.MODIFICADO, "fin de línea"))

    def test_ignorar_espacios(self):
        self.poner(self.a, "x", b"a  b \n"); self.poner(self.b, "x", b"a b\n")
        self.assertEqual(self.comparar().raiz.estado, N.MODIFICADO)
        self.assertEqual(self.comparar(ignorar_espacios=True).raiz.estado, N.IGUAL)


class Copiar(Base):
    def test_archivo_que_no_existe(self):
        self.poner(self.a, "s/t/nuevo.bin", b"\x00\x01")
        self.assertEqual(self.copiar(self.comparar(), "a", "s/t/nuevo.bin"), [])
        self.assertEqual(self.leer(self.b, "s/t/nuevo.bin"), b"\x00\x01")

    def test_no_copia_a_traves_de_un_enlace(self):
        real = self.carpeta("real"); self.enlace(real, os.path.join(self.b, "d")); self.poner(self.a, "d/x")
        self.assertEqual(len(self.copiar(self.comparar(), "a", "d/x")), 1)
        self.assertEqual(os.listdir(real), [])

    def test_carpeta_completa_sin_tocar_iguales_ni_ignorados(self):
        self.poner(self.a, "s/nuevo"); self.poner(self.a, "s/.git/HEAD"); self.poner(self.a, "s/eol", b"1\r\n")
        self.poner(self.b, "s/eol", b"1\n"); self.poner(self.b, "s/propio")
        c = self.comparar(patrones=[".git"])
        self.assertEqual(self.copiar(c, "a", "s"), [])
        self.assertEqual(sorted(os.listdir(os.path.join(self.b, "s"))), ["eol", "nuevo", "propio"])
        self.assertEqual(self.leer(self.b, "s/eol"), b"1\n")

    def test_enlace_a_carpeta_sobre_carpeta_real_va_a_papelera(self):
        real = self.carpeta("real"); self.poner(real, "z")
        self.enlace(real, os.path.join(self.a, "d")); self.poner(self.b, "d/importante", b"dato")
        self.assertEqual(self.copiar(self.comparar(), "a", "d"), [])
        self.assertTrue(os.path.islink(os.path.join(self.b, "d")))
        self.assertEqual(self.leer(self.tirado, "d/importante"), b"dato")
        self.assertTrue(os.path.exists(os.path.join(real, "z")))

    @unittest.skipIf(RAIZ_O_WINDOWS, "los permisos no aplican")
    def test_origen_ilegible_no_toca_destino(self):
        os.chmod(self.poner(self.a, "d"), 0); self.poner(self.b, "d/importante", b"dato")
        self.assertEqual(len(self.copiar(self.comparar(), "a", "d")), 1)
        self.assertEqual(self.leer(self.b, "d/importante"), b"dato")
        self.assertEqual(os.listdir(self.b), ["d"])

    def test_tipo_distinto_anidado(self):
        self.poner(self.a, "s/x", b"archivo"); self.poner(self.b, "s/x/y")
        self.assertEqual(self.copiar(self.comparar(), "a", "s"), [])
        self.assertEqual(self.leer(self.b, "s/x"), b"archivo")

    def test_carpeta_sobre_archivo(self):
        self.poner(self.a, "x/y/z", b"1"); self.poner(self.b, "x", b"viejo")
        self.assertEqual(self.copiar(self.comparar(), "a", "x"), [])
        self.assertEqual((self.leer(self.b, "x/y/z"), self.leer(self.tirado, "x")), (b"1", b"viejo"))

    def test_si_la_papelera_falla_no_se_pierde_nada(self):
        self.poner(self.a, "x", b"1"); self.poner(self.b, "x/y", b"viejo")
        c = self.comparar()
        def falla(_): raise OSError("sin papelera")
        pasos, _ = N.planear_copia([self.nodo(c, "x")], "a")
        self.assertEqual(len(N.ejecutar_copia(c, pasos, "a", falla)), 1)
        self.assertEqual(os.listdir(self.b), ["x"])
        self.assertEqual(self.leer(self.b, "x/y"), b"viejo")

    def test_destino_cambiado_desde_la_comparacion(self):
        self.poner(self.a, "x", b"1"); self.poner(self.b, "x", b"2"); self.poner(self.a, "n", b"1")
        c = self.comparar()
        self.poner(self.b, "x", b"editado fuera"); self.poner(self.b, "n", b"aparecio")
        self.assertEqual(len(self.copiar(c, "a", "x", "n")), 2)
        self.assertEqual((self.leer(self.b, "x"), self.leer(self.b, "n")), (b"editado fuera", b"aparecio"))


class Eliminar(Base):
    def test_va_a_papelera_y_cuenta_ocultos(self):
        self.poner(self.a, "p/x"); self.poner(self.a, "p/.git/HEAD")
        c = self.comparar(patrones=[".git"]); n = self.nodo(c, "p")
        self.assertEqual(N.ocultos_en([n], "a"), 1)
        self.assertEqual(N.ejecutar_eliminacion(c, [n], "a", self.papelera), [])
        self.assertEqual(os.listdir(self.a), [])
        self.assertTrue(os.path.exists(os.path.join(self.tirado, "p", ".git", "HEAD")))

    def test_enlace_no_toca_su_destino(self):
        real = self.carpeta("real"); self.poner(real, "z"); self.enlace(real, os.path.join(self.a, "d"))
        c = self.comparar()
        self.assertEqual(N.ejecutar_eliminacion(c, [self.nodo(c, "d")], "a", self.papelera), [])
        self.assertEqual((os.listdir(self.a), os.listdir(real)), ([], ["z"]))

    def test_no_elimina_si_cambio(self):
        self.poner(self.a, "p/x", b"1"); c = self.comparar(); self.poner(self.a, "p/x", b"trabajo nuevo")
        self.assertEqual(len(N.ejecutar_eliminacion(c, [self.nodo(c, "p")], "a", self.papelera)), 1)
        self.assertEqual(self.leer(self.a, "p/x"), b"trabajo nuevo")


class Texto(Base):
    MUESTRAS = [b"", b"a", b"a\n", b"a\r\nb\r\n", b"a\r\nb\nc\r\nd", "año → ñ\n".encode(), "año\n".encode("cp1252"),
                b"\x81\xff\n", b"\xef\xbb\xbfa\n", b"\xef\xbb\xbfa\xff\n", "﻿añb\r\n".encode("utf-16-le"),
                "﻿añb\n".encode("utf-16-be"), b"a\rb\n", b"a\r\r\nb\n"]

    def test_abrir_y_guardar_no_altera_bytes(self):
        for m in self.MUESTRAS:
            with self.subTest(m):
                self.assertEqual(N.serializar(*N.interpretar(m)), m)

    def test_mezcla_conserva_eol_de_lineas_no_tocadas(self):
        t, f = N.interpretar(b"1\r\n2\n3\r\n4\r\n")
        self.assertEqual(N.serializar(t.replace("3\n", "3\nN\n"), f), b"1\r\n2\n3\r\nN\r\n4\r\n")

    def test_no_codificable(self):
        with self.assertRaises(N.NoCodificable):
            N.serializar("→", N.Formato("cp1252"))

    def test_guardar_detecta_cambio_externo(self):
        p = self.poner(self.a, "x", b"1\n"); d = N.Documento(p); self.poner(self.a, "x", b"fuera\n")
        with self.assertRaises(N.CambioEnDisco):
            d.guardar("mio\n", d.formato)
        self.assertEqual(self.leer(self.a, "x"), b"fuera\n")
        d.guardar("mio\n", d.formato, forzar=True)
        self.assertEqual(self.leer(self.a, "x"), b"mio\n")

    def test_crear_archivo_inexistente_en_subcarpeta(self):
        d = N.Documento(os.path.join(self.b, "n", "x")); self.assertFalse(d.existe)
        d.guardar("1\n", N.Formato(eol="\r\n")); self.assertEqual(self.leer(self.b, "n/x"), b"1\r\n")
        self.assertEqual(os.listdir(os.path.join(self.b, "n")), ["x"])

    @unittest.skipIf(os.name == "nt", "permisos POSIX")
    def test_guardar_conserva_permisos(self):
        p = self.poner(self.a, "x.sh"); os.chmod(p, 0o755); d = N.Documento(p); d.guardar("y\n", d.formato)
        self.assertEqual(os.stat(p).st_mode & 0o777, 0o755)

    def test_operaciones_son_validas(self):
        import random
        r = random.Random(3)
        for _ in range(2000):
            abc = "abcdefghij"[:r.randint(2, 10)]
            a = [r.choice(abc) for _ in range(r.randint(0, 15))]; b = [r.choice(abc) for _ in range(r.randint(0, 15))]
            i = j = 0; previo = None
            for op, i1, i2, j1, j2 in N.operaciones(a, b):
                self.assertEqual((i1, j1), (i, j)); self.assertTrue(previo is None or (op == "equal") != (previo == "equal"))
                self.assertEqual(op, "equal" if a[i1:i2] == b[j1:j2] else
                                 "insert" if i1 == i2 else "delete" if j1 == j2 else "replace")
                i, j, previo = i2, j2, op
            self.assertEqual((i, j), (len(a), len(b)))

    def test_bloques_son_metodos_completos(self):
        base = ["class C {", "  void a() {", "    s += m;", "  }", "%", "  int g() {", "    return s;", "  }", "}"]
        def con(*extra):
            return [x for l in base for x in (extra if l == "%" else [l])]
        a = con("", "  void r() {", "    s -= m;", "  }", ""); b = con(""); b[2] = "    s = s + m;"
        bl = N.calcular_bloques(a, b, N.Opciones())
        self.assertEqual([x.op for x in bl], ["replace", "delete"])
        self.assertEqual([x for x in a[bl[1].i1:bl[1].i2] if x], ["  void r() {", "    s -= m;", "  }"])

    def test_entre_bloques_todo_es_igual(self):
        import random
        r = random.Random(11); lin = ["", "}", "  }", "  x = 1;", "  x = 2;", "  foo(abc);", "  foo(abd);", "void f() {"]
        for _ in range(3000):
            a = [r.choice(lin) for _ in range(r.randint(1, 14))]; b = [r.choice(lin) for _ in range(r.randint(1, 14))]
            i = j = 0
            for x in N.calcular_bloques(a, b, N.Opciones()) + [N.Bloque("", len(a), len(a), len(b), len(b))]:
                self.assertEqual(a[i:x.i1], b[j:x.j1]); i, j = x.i2, x.j2

    def test_bloques_reconstruyen_el_otro_lado(self):
        import random
        r = random.Random(7)
        for _ in range(300):
            a = [r.choice("abc") for _ in range(r.randint(1, 12))]; b = [r.choice("abc") for _ in range(r.randint(1, 12))]
            x = list(b)
            while True:
                bl = N.calcular_bloques(a, x, N.Opciones())
                if not bl: break
                k = r.choice(bl); x = N.reemplazar_lineas(x, k.j1, k.j2, a[k.i1:k.i2])
            self.assertEqual(x, a)


if __name__ == "__main__":
    unittest.main()
