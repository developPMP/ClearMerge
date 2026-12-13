"""Lógica del comparador, sin interfaz: recorrer, comparar, copiar, eliminar y guardar.

Principios:
- Los enlaces simbólicos (y las uniones de Windows) nunca se siguen: se comparan por su destino.
- Se actúa solo sobre lo que se comparó y se mostró. Si el disco cambió desde entonces, se avisa.
- Nada se reemplaza hasta tener lista la copia nueva, y lo que se elimina va a la papelera.
"""

import bisect
import codecs
import difflib
import fnmatch
import functools
import hashlib
import os
import shutil
import stat
import tempfile
import unicodedata
from dataclasses import dataclass, field

IGNORAR_POR_DEFECTO = (".git; .svn; .hg; node_modules; target; build; .gradle; .idea; .vscode; "
                       ".venv; __pycache__; .DS_Store; Thumbs.db; desktop.ini; *.class; *.pyc")

IGUAL = "Igual"
MODIFICADO = "Modificado"
SOLO_A = "Solo en A"
SOLO_B = "Solo en B"
TIPO_DISTINTO = "Tipo distinto"
ERROR = "Error"

MAX_TEXTO = 10 * 1024 * 1024    # más grande que esto solo se compara byte a byte
MAX_LINEA_DETALLE = 500         # longitud máxima de línea para resaltar caracteres


class Cancelado(Exception):
    pass


class NoEsTexto(Exception):
    pass


class CambioEnDisco(Exception):
    """El archivo o carpeta ya no está como cuando se comparó o se abrió."""


class NoCodificable(Exception):
    """El texto tiene caracteres que la codificación del archivo no admite."""


@dataclass
class Opciones:
    patrones: list = field(default_factory=list)
    ignorar_eol: bool = True
    ignorar_espacios: bool = False

    @staticmethod
    def separar_patrones(texto):
        return [p.strip() for p in texto.replace(",", ";").split(";") if p.strip()]

    def ignorado(self, nombre):
        return any(fnmatch.fnmatch(nombre, p) for p in self.patrones)


# --------------------------------------------------------------------------- #
# Texto
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Formato:
    """Cómo está escrito el archivo: codificación, marca BOM y fin de línea."""
    codificacion: str = "utf-8"
    bom: bytes = b""
    eol: str = "\n"
    # Solo en archivos con fines de línea mezclados: ((línea, eol), ...) original.
    mezcla: tuple = ()

    def descripcion(self):
        nombre = {"utf-8": "UTF-8", "cp1252": "Windows-1252", "latin-1": "Latin-1",
                  "utf-16-le": "UTF-16 LE", "utf-16-be": "UTF-16 BE"}[self.codificacion]
        if self.bom and self.codificacion == "utf-8":
            nombre += " con BOM"
        eol = "mezclado" if self.mezcla else ("CRLF" if self.eol == "\r\n" else "LF")
        return f"{nombre} · {eol}"


def decodificar(datos):
    """bytes -> (texto con sus fines de línea originales, codificación, bom). Siempre reversible."""
    for bom, cod in ((codecs.BOM_UTF8, "utf-8"), (codecs.BOM_UTF16_LE, "utf-16-le"),
                     (codecs.BOM_UTF16_BE, "utf-16-be")):
        if datos.startswith(bom):
            try:
                return datos[len(bom):].decode(cod), cod, bom
            except UnicodeDecodeError:
                break
    if b"\x00" in datos[:8192]:
        raise NoEsTexto("Es un archivo binario: solo se puede copiar completo.")
    for cod in ("utf-8", "cp1252"):
        try:
            return datos.decode(cod), cod, b""
        except UnicodeDecodeError:
            pass
    return datos.decode("latin-1"), "latin-1", b""


def interpretar(datos):
    """bytes -> (texto con '\\n', Formato)."""
    crudo, cod, bom = decodificar(datos)
    crlf = crudo.count("\r\n")
    lf = crudo.count("\n") - crlf
    texto = crudo.replace("\r\n", "\n")
    eol = "\r\n" if crlf > lf else "\n"
    mezcla = ()
    if crlf and lf:
        partes = crudo.split("\n")
        mezcla = tuple((p[:-1], "\r\n") if p.endswith("\r") else (p, "\n") for p in partes[:-1])
    return texto, Formato(cod, bom, eol, mezcla)


def serializar(texto, fmt):
    """Inverso de interpretar(). Conserva el fin de línea de cada línea no modificada."""
    if fmt.mezcla:
        lineas = texto.split("\n")
        ultima = lineas.pop()
        eols = [fmt.eol] * len(lineas)
        originales = [l for l, _ in fmt.mezcla]
        for op, i1, i2, j1, _ in operaciones(originales, lineas):
            if op == "equal":
                for k in range(i2 - i1):
                    eols[j1 + k] = fmt.mezcla[i1 + k][1]
        crudo = "".join(l + e for l, e in zip(lineas, eols)) + ultima
    else:
        crudo = texto if fmt.eol == "\n" else texto.replace("\n", fmt.eol)
    try:
        return fmt.bom + crudo.encode(fmt.codificacion)
    except UnicodeEncodeError as e:
        raise NoCodificable(crudo[e.start:e.end][:10]) from e


def normalizar(linea, opc):
    return " ".join(linea.split()) if opc.ignorar_espacios else linea


def _anclas(a, b, i1, i2, j1, j2):
    """Líneas que aparecen una sola vez en cada tramo, en el mismo orden en ambos (diff 'patience')."""
    def unicas(l, d, h):
        pos = {}
        for k in range(d, h):
            pos[l[k]] = -1 if l[k] in pos else k
        return pos
    ub = unicas(b, j1, j2)
    pares = [(k, ub[x]) for x, k in unicas(a, i1, i2).items() if k >= 0 and ub.get(x, -1) >= 0]
    pares.sort()
    # Subsecuencia creciente más larga según la posición en b.
    colas, indices, previo = [], [], [None] * len(pares)
    for n, (_, j) in enumerate(pares):
        k = bisect.bisect_left(colas, j)
        previo[n] = indices[k - 1] if k else None
        colas[k:k + 1] = [j]
        indices[k:k + 1] = [n]
    res, n = [], indices[-1] if indices else None
    while n is not None:
        res.append(pares[n])
        n = previo[n]
    return res[::-1]


def operaciones(a, b):
    """Equivale a get_opcodes() de difflib, pero rápido también en archivos grandes y repetitivos."""
    iguales = []                                    # (i, j, longitud)
    tramos = [(0, len(a), 0, len(b))]
    while tramos:
        i1, i2, j1, j2 = tramos.pop()
        k = 0
        while i1 + k < i2 and j1 + k < j2 and a[i1 + k] == b[j1 + k]:
            k += 1
        iguales.append((i1, j1, k))
        i1, j1, k = i1 + k, j1 + k, 0
        while i2 - k > i1 and j2 - k > j1 and a[i2 - k - 1] == b[j2 - k - 1]:
            k += 1
        i2, j2 = i2 - k, j2 - k
        iguales.append((i2, j2, k))
        if i1 == i2 or j1 == j2:
            continue
        anclas = _anclas(a, b, i1, i2, j1, j2)
        if anclas:
            for i, j in anclas:
                tramos.append((i1, i, j1, j))
                iguales.append((i, j, 1))
                i1, j1 = i + 1, j + 1
            tramos.append((i1, i2, j1, j2))
        else:
            grande = (i2 - i1) * (j2 - j1) > 4_000_000
            sm = difflib.SequenceMatcher(None, a[i1:i2], b[j1:j2], autojunk=grande)
            iguales += [(i1 + m.a, j1 + m.b, m.size) for m in sm.get_matching_blocks()]
    ops, i, j = [], 0, 0
    for ia, jb, n in sorted(x for x in iguales if x[2]) + [(len(a), len(b), 0)]:
        if ia > i or jb > j:
            ops.append(("replace" if ia > i and jb > j else "delete" if ia > i else "insert", i, ia, j, jb))
        if n:
            if ops and ops[-1][0] == "equal":
                ops[-1] = ("equal", ops[-1][1], ia + n, ops[-1][3], jb + n)
            else:
                ops.append(("equal", ia, ia + n, jb, jb + n))
        i, j = ia + n, jb + n
    return ops


@dataclass(frozen=True)
class Bloque:
    """Diferencia entre las líneas [i1, i2) de A y [j1, j2) de B."""
    op: str     # replace | delete (solo en A) | insert (solo en B)
    i1: int
    i2: int
    j1: int
    j2: int

    def rango(self, lado):
        return (self.i1, self.i2) if lado == "a" else (self.j1, self.j2)


def calcular_bloques(lineas_a, lineas_b, opc):
    a = [normalizar(l, opc) for l in lineas_a]
    b = [normalizar(l, opc) for l in lineas_b]
    partes = [p for o in operaciones(a, b) if o[0] != "equal" for p in _separar(o, a, b)]
    return [Bloque(*o) for o in _acomodar(partes, a, b)]


def _parecidas(x, y):
    return bool(x.strip()) and max(len(x), len(y)) <= MAX_LINEA_DETALLE \
        and difflib.SequenceMatcher(None, x.strip(), y.strip(), autojunk=False).ratio() >= 0.6


def _separar(o, a, b):
    """Separa 'línea cambiada + líneas nuevas' en dos bloques, para poder pasarlos por separado."""
    op, i1, i2, j1, j2 = o
    n, m = i2 - i1, j2 - j1
    k = min(n, m)
    if op != "replace" or n == m or k > 50:
        return [o]
    resto = "delete" if n > m else "insert"
    if all(_parecidas(a[i1 + t], b[j1 + t]) for t in range(k)):
        return [("replace", i1, i1 + k, j1, j1 + k), (resto, i1 + k, i2, j1 + k, j2)]
    if all(_parecidas(a[i2 - 1 - t], b[j2 - 1 - t]) for t in range(k)):
        return [(resto, i1, i2 - k, j1, j2 - k), ("replace", i2 - k, i2, j2 - k, j2)]
    return [o]


def _acomodar(partes, a, b):
    """Desliza los bloques añadidos o quitados para que coincidan con métodos o párrafos completos.

    Un bloque como '} / (vacía) / void f() {' equivale a '(vacía) / void f() { / }', que es el útil."""
    res = []
    for k, (op, i1, i2, j1, j2) in enumerate(partes):
        if op != "replace":
            lin, d, h = (a, i1, i2) if op == "delete" else (b, j1, j2)
            previo = (res[-1][2] if res else 0) if op == "delete" else (res[-1][4] if res else 0)
            sig = partes[k + 1] if k + 1 < len(partes) else (None, len(a), 0, len(b), 0)
            tope = sig[1] if op == "delete" else sig[3]
            menos = mas = 0
            while d - menos > previo and lin[d - menos - 1] == lin[h - menos - 1]:
                menos += 1
            while h + mas < tope and lin[d + mas] == lin[h + mas]:
                mas += 1

            def puntaje(s):
                tramo = lin[d + s:h + s]
                primera = next((x for x in tramo if x.strip()), "")
                sangria = len(primera) - len(primera.lstrip())
                return (not tramo[0].strip() or not tramo[-1].strip(), -sangria, s)
            if menos or mas:
                s = max(range(-menos, mas + 1), key=puntaje)
                i1, i2, j1, j2 = i1 + s, i2 + s, j1 + s, j2 + s
        res.append((op, i1, i2, j1, j2))
    return res


@functools.lru_cache(maxsize=4096)
def detalle_linea(a, b):
    """Rangos de caracteres distintos entre dos líneas: (rangos en a, rangos en b)."""
    if max(len(a), len(b)) > MAX_LINEA_DETALLE:
        return (), ()
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    if sm.ratio() < 0.4:
        return (), ()
    ops = [o for o in sm.get_opcodes() if o[0] != "equal"]
    return (tuple((o[1], o[2]) for o in ops if o[2] > o[1]),
            tuple((o[3], o[4]) for o in ops if o[4] > o[3]))


def reemplazar_lineas(lineas, d1, d2, nuevas):
    """Referencia de lo que debe resultar al pasar un bloque."""
    return (lineas[:d1] + list(nuevas) + lineas[d2:]) or [""]


# --------------------------------------------------------------------------- #
# Archivo abierto en el editor
# --------------------------------------------------------------------------- #

def _huella(datos):
    return hashlib.sha256(datos).digest()


class Documento:
    """Un archivo cargado para verlo o editarlo."""

    def __init__(self, ruta):
        self.ruta = ruta
        self.cargar()

    def cargar(self):
        self.existe = os.path.lexists(self.ruta)
        self.texto, self.formato, self.huella = "", Formato(), None
        if not self.existe:
            return
        if not os.path.isfile(self.ruta):
            raise NoEsTexto("No es un archivo normal.")
        if os.path.getsize(self.ruta) > MAX_TEXTO:
            raise NoEsTexto("El archivo es demasiado grande para editarlo: solo se puede copiar completo.")
        with open(self.ruta, "rb") as f:
            datos = f.read()
        self.texto, self.formato = interpretar(datos)
        self.huella = _huella(datos)

    def cambio_en_disco(self):
        try:
            with open(self.ruta, "rb") as f:
                return _huella(f.read()) != self.huella
        except FileNotFoundError:
            return self.huella is not None
        except OSError:
            return True

    def guardar(self, texto, formato, forzar=False):
        datos = serializar(texto, formato)
        if not forzar and self.cambio_en_disco():
            raise CambioEnDisco(self.ruta)
        escribir_atomico(self.ruta, datos)
        # Se vuelve a interpretar para que 'mezcla' refleje lo que quedó en disco.
        self.texto, self.formato = texto, (interpretar(datos)[1] if formato.mezcla else formato)
        self.huella, self.existe = _huella(datos), True


def _temporal_en(carpeta):
    fd, tmp = tempfile.mkstemp(prefix=".comparador-", suffix=".tmp", dir=carpeta)
    os.close(fd)
    return tmp


def _permisos_nuevos():
    mascara = os.umask(0)
    os.umask(mascara)
    return 0o666 & ~mascara


def escribir_atomico(ruta, datos):
    ruta = os.path.realpath(ruta)       # si es un enlace, se conserva y se escribe su destino
    carpeta = os.path.dirname(ruta)
    os.makedirs(carpeta, exist_ok=True)
    tmp = _temporal_en(carpeta)
    try:
        with open(tmp, "wb") as f:
            f.write(datos)
            f.flush()
            os.fsync(f.fileno())
        if os.path.exists(ruta):
            if not os.access(ruta, os.W_OK):
                raise PermissionError(13, "El archivo es de solo lectura", ruta)
            shutil.copymode(ruta, tmp)
        else:
            os.chmod(tmp, _permisos_nuevos())
        os.replace(tmp, ruta)
    except BaseException:
        _borrar_temporal(tmp)
        raise


def _borrar_temporal(tmp):
    try:
        os.unlink(tmp)
    except OSError:
        pass


# --------------------------------------------------------------------------- #
# Comparación de carpetas
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Info:
    """Lo que había en disco al comparar."""
    tipo: str               # archivo | carpeta | enlace | otro
    tam: int
    fecha_ns: int
    destino: str = ""       # solo enlaces

    def mismo(self, otro):
        if otro is None or self.tipo != otro.tipo:
            return False
        if self.tipo == "carpeta":      # su fecha cambia al tocar cualquier cosa dentro
            return True
        return (self.tam, self.fecha_ns, self.destino) == (otro.tam, otro.fecha_ns, otro.destino)


def _es_union(ruta):
    return getattr(os.path, "isjunction", lambda _: False)(ruta)


def info_de(ruta):
    try:
        st = os.lstat(ruta)
    except (FileNotFoundError, NotADirectoryError):
        return None
    if stat.S_ISLNK(st.st_mode) or _es_union(ruta):
        tipo = "enlace"
    elif stat.S_ISDIR(st.st_mode):
        tipo = "carpeta"
    elif stat.S_ISREG(st.st_mode):
        tipo = "archivo"
    else:
        tipo = "otro"
    return Info(tipo, st.st_size, st.st_mtime_ns, os.readlink(ruta) if tipo == "enlace" else "")


class Nodo:
    __slots__ = ("nombre", "rel", "a", "b", "estado", "detalle", "hijos", "ocultos_a", "ocultos_b")

    def __init__(self, nombre, rel, a, b):
        self.nombre, self.rel, self.a, self.b = nombre, rel, a, b
        self.estado, self.detalle, self.hijos = IGUAL, "", []
        self.ocultos_a = self.ocultos_b = 0     # elementos ignorados directamente dentro

    def info(self, lado):
        return self.a if lado == "a" else self.b

    @property
    def es_carpeta(self):
        return any(i and i.tipo == "carpeta" for i in (self.a, self.b))

    def recorrer(self):
        yield self
        for h in self.hijos:
            yield from h.recorrer()


def _bytes_iguales(ra, rb):
    with open(ra, "rb") as fa, open(rb, "rb") as fb:
        while True:
            da, db = fa.read(1 << 18), fb.read(1 << 18)
            if da != db:
                return False
            if not da:
                return True


def comparar_archivos(ra, rb, opc):
    """-> (estado, detalle)"""
    ta, tb = os.path.getsize(ra), os.path.getsize(rb)
    if ta == tb and _bytes_iguales(ra, rb):
        return IGUAL, ""
    if max(ta, tb) > MAX_TEXTO:
        # Aun así hay que poder leer ambos para afirmar que son distintos.
        return MODIFICADO, "archivo grande"
    with open(ra, "rb") as fa, open(rb, "rb") as fb:
        da, db = fa.read(), fb.read()
    try:
        (xa, fma), (xb, fmb) = interpretar(da), interpretar(db)
    except NoEsTexto:
        return MODIFICADO, "binario"
    if xa != xb and [normalizar(l, opc) for l in xa.split("\n")] != [normalizar(l, opc) for l in xb.split("\n")]:
        return MODIFICADO, ""
    if (fma.codificacion, fma.bom) != (fmb.codificacion, fmb.bom):
        return MODIFICADO, "codificación"
    if not opc.ignorar_eol and (fma.eol, fma.mezcla) != (fmb.eol, fmb.mezcla):
        return MODIFICADO, "fin de línea"
    return IGUAL, ""


def _clave(nombre):
    return unicodedata.normalize("NFC", nombre).casefold()


class Comparacion:
    """Resultado de comparar dos carpetas. Guarda las rutas comparadas: las acciones usan estas."""

    def __init__(self, ruta_a, ruta_b, opc, cancelado=lambda: False, progreso=lambda n: None):
        self.rutas = {"a": os.path.realpath(ruta_a), "b": os.path.realpath(ruta_b)}
        self.opc = opc
        self._cancelado, self._progreso, self._n = cancelado, progreso, 0
        a, b = self.rutas["a"], self.rutas["b"]
        for r in (a, b):
            if not os.path.isdir(r):
                raise ValueError(f"No es una carpeta existente:\n{r}")
        if os.path.samefile(a, b):
            raise ValueError("A y B son la misma carpeta.")
        na, nb = os.path.normcase(a), os.path.normcase(b)
        if (os.path.join(na, "").startswith(os.path.join(nb, ""))
                or os.path.join(nb, "").startswith(os.path.join(na, ""))):
            raise ValueError("Una carpeta está dentro de la otra: no se pueden comparar.")
        self.raiz = self._nodo("", "", info_de(a), info_de(b))
        self._cancelado, self._progreso = (lambda: False), (lambda n: None)

    def ruta(self, lado, nodo_o_rel):
        rel = nodo_o_rel if isinstance(nodo_o_rel, str) else nodo_o_rel.rel
        return os.path.join(self.rutas[lado], rel) if rel else self.rutas[lado]

    def _nodo(self, nombre, rel, ia, ib):
        if self._cancelado():
            raise Cancelado()
        self._n += 1
        if self._n % 200 == 0:
            self._progreso(self._n)
        n = Nodo(nombre, rel, ia, ib)
        solo = SOLO_A if ib is None else SOLO_B if ia is None else None
        if ia and ib and ia.tipo != ib.tipo:
            n.estado = TIPO_DISTINTO
            n.detalle = f"{ia.tipo} / {ib.tipo}"
        elif "otro" in (ia and ia.tipo, ib and ib.tipo):
            n.estado, n.detalle = ERROR, "tipo de archivo no soportado"
            return n
        elif solo:
            n.estado = solo
        elif ia.tipo == "enlace":
            n.estado = IGUAL if ia.destino == ib.destino else MODIFICADO
            n.detalle = "enlace"
        elif ia.tipo == "archivo":
            try:
                n.estado, n.detalle = comparar_archivos(self.ruta("a", rel), self.ruta("b", rel), self.opc)
            except OSError as e:
                n.estado, n.detalle = ERROR, e.strerror or str(e)
        if n.es_carpeta:
            self._hijos(n)
        return n

    def _hijos(self, n):
        listas = {}
        for lado in "ab":
            i = n.info(lado)
            listas[lado] = set()
            if i is None or i.tipo != "carpeta":
                continue
            try:
                nombres = os.listdir(self.ruta(lado, n))
            except OSError as e:
                n.estado, n.detalle, n.hijos = ERROR, e.strerror or str(e), []
                return
            listas[lado] = {x for x in nombres if not self.opc.ignorado(x)}
            setattr(n, "ocultos_" + lado, len(nombres) - len(listas[lado]))
        variantes = set()
        for nombre in sorted(listas["a"] | listas["b"]):
            rel = os.path.join(n.rel, nombre) if n.rel else nombre
            infos = {}
            try:
                for lado in "ab":
                    i = n.info(lado)
                    infos[lado] = info_de(self.ruta(lado, rel)) if i and i.tipo == "carpeta" else None
            except OSError as e:    # sin acceso a este elemento: se informa y se sigue con los demás
                h = Nodo(nombre, rel, *(Info("otro", 0, 0) if nombre in listas[l] else None for l in "ab"))
                h.estado, h.detalle = ERROR, e.strerror or str(e)
                n.hijos.append(h)
                continue
            if not infos["a"] and not infos["b"]:
                continue    # desapareció mientras se recorría
            if infos["a"] and infos["b"] and not (nombre in listas["a"] and nombre in listas["b"]):
                # README.md / Readme.md en un disco que no distingue mayúsculas: es el mismo archivo.
                if _clave(nombre) in variantes:
                    continue
                variantes.add(_clave(nombre))
            n.hijos.append(self._nodo(nombre, rel, infos["a"], infos["b"]))
        n.hijos.sort(key=lambda h: (not h.es_carpeta, h.nombre.casefold(), h.nombre))
        if n.estado == IGUAL and any(h.estado != IGUAL for h in n.hijos):
            n.estado = MODIFICADO

    def resumen(self):
        """Cuenta archivos, enlaces, errores y carpetas vacías que sobran o faltan."""
        c = {}
        for n in self.raiz.recorrer():
            if n is self.raiz and n.estado != ERROR:
                continue
            if n.es_carpeta and n.estado not in (TIPO_DISTINTO, ERROR) and (n.hijos or n.estado == IGUAL):
                continue
            c[n.estado] = c.get(n.estado, 0) + 1
        return c


# --------------------------------------------------------------------------- #
# Copiar y eliminar
# --------------------------------------------------------------------------- #

@dataclass
class Paso:
    accion: str         # crear_carpeta | copiar
    nodo: Nodo
    reemplaza: bool     # ya existe algo en el destino
    a_papelera: bool    # lo que existe es de otro tipo y se envía a la papelera


def sin_anidados(nodos):
    """Si se eligió una carpeta y algo dentro de ella, basta con la carpeta."""
    rels = {n.rel for n in nodos}

    def cubierto(rel):
        while True:
            rel = os.path.dirname(rel)
            if not rel:
                return False
            if rel in rels:
                return True
    return [n for n in nodos if not cubierto(n.rel)]


def planear_copia(nodos, origen):
    """-> (pasos, problemas). Solo incluye lo que se mostró como distinto."""
    destino = "b" if origen == "a" else "a"
    pasos, problemas = [], []

    def agregar(n):
        io, id_ = n.info(origen), n.info(destino)
        if io is None:
            return
        if n.estado == ERROR:
            problemas.append(f"{n.rel}: {n.detalle}")
            return
        if n.estado == IGUAL:
            return
        distinto = id_ is not None and id_.tipo != io.tipo
        if io.tipo == "carpeta":
            if id_ is None or distinto:
                pasos.append(Paso("crear_carpeta", n, id_ is not None, distinto))
            for h in n.hijos:
                agregar(h)
        else:
            pasos.append(Paso("copiar", n, id_ is not None, distinto))

    for n in sin_anidados(nodos):
        agregar(n)
    return pasos, problemas


def _retirar(ruta, info, papelera):
    """Quita lo que hay en el destino. Los enlaces se quitan sin tocar aquello a lo que apuntan."""
    if info.tipo == "enlace":
        if _es_union(ruta) or (os.name == "nt" and os.path.isdir(ruta)):
            os.rmdir(ruta)
        else:
            os.unlink(ruta)
    else:
        papelera(ruta)


def _preparar_copia(ruta_o, info, carpeta_d):
    """Copia a un temporal junto al destino, para no dejar nunca un archivo a medias."""
    tmp = _temporal_en(carpeta_d)
    try:
        if info.tipo == "enlace":
            if _es_union(ruta_o):
                raise OSError("las uniones de carpetas de Windows no se copian")
            os.unlink(tmp)
            os.symlink(info.destino, tmp, target_is_directory=os.path.isdir(ruta_o))
        else:
            shutil.copy2(ruta_o, tmp)
    except BaseException:
        _borrar_temporal(tmp)
        raise
    return tmp


def ejecutar_copia(comp, pasos, origen, papelera, cancelado=lambda: False, progreso=lambda n: None):
    """Ejecuta los pasos y devuelve la lista de errores. Un error no detiene los demás."""
    destino = "b" if origen == "a" else "a"
    errores, fallidas = [], []
    for k, p in enumerate(pasos):
        if cancelado():
            errores.append(f"Cancelado: quedaron {len(pasos) - k} elemento(s) sin copiar.")
            break
        progreso(k)
        n = p.nodo
        if any(n.rel.startswith(f + os.sep) for f in fallidas):
            continue
        ro, rd = comp.ruta(origen, n), comp.ruta(destino, n)
        try:
            if not _igual_que_antes(info_de(ro), n.info(origen)) or not _igual_que_antes(info_de(rd), n.info(destino)):
                raise CambioEnDisco("cambió desde la comparación; actualiza y vuelve a intentarlo")
            _verificar_padres(comp, n, destino)
            if p.accion == "crear_carpeta":
                os.listdir(ro)      # si no se puede leer, no tocar el destino
                if p.a_papelera:
                    _retirar(rd, n.info(destino), papelera)
                os.makedirs(rd)
                continue
            os.makedirs(os.path.dirname(rd), exist_ok=True)
            tmp = _preparar_copia(ro, n.info(origen), os.path.dirname(rd))
            try:
                if p.a_papelera:
                    _retirar(rd, n.info(destino), papelera)
                os.replace(tmp, rd)
            except BaseException:
                _borrar_temporal(tmp)
                raise
        except (OSError, CambioEnDisco) as e:
            errores.append(f"{n.rel}: {getattr(e, 'strerror', None) or e}")
            if p.accion == "crear_carpeta":
                fallidas.append(n.rel)
    return errores


def _igual_que_antes(ahora, antes):
    return ahora is None if antes is None else antes.mismo(ahora)


def _verificar_padres(comp, nodo, lado):
    """Las carpetas que contienen el elemento deben ser reales: nunca se actúa a través de un enlace."""
    rel = os.path.dirname(nodo.rel)
    while rel:
        i = info_de(comp.ruta(lado, rel))
        if i and i.tipo != "carpeta":
            raise CambioEnDisco(f"en el otro lado '{rel}' no es una carpeta; copia primero esa carpeta completa")
        rel = os.path.dirname(rel)


def ocultos_en(nodos, lado):
    """Cuántos elementos ignorados (no visibles) hay dentro de lo que se va a quitar de un lado."""
    return sum(getattr(x, "ocultos_" + lado) for n in nodos for x in n.recorrer())


def ejecutar_eliminacion(comp, nodos, lado, papelera, cancelado=lambda: False, progreso=lambda n: None):
    errores = []
    for k, n in enumerate(sin_anidados(nodos)):
        if cancelado():
            errores.append("Cancelado.")
            break
        progreso(k)
        ruta = comp.ruta(lado, n)
        try:
            _verificar_padres(comp, n, lado)
            for x in n.recorrer():
                if not _igual_que_antes(info_de(comp.ruta(lado, x)), x.info(lado)):
                    raise CambioEnDisco(f"cambió desde la comparación ({x.nombre}); actualiza y vuelve a intentarlo")
            _retirar(ruta, n.info(lado), papelera)
        except (OSError, CambioEnDisco) as e:
            errores.append(f"{n.rel}: {getattr(e, 'strerror', None) or e}")
    return errores
