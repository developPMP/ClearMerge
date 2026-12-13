#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Comparador de carpetas y archivos (estilo Meld).

Uso:
    python3 comparador.py                         # abre la ventana vacía
    python3 comparador.py CARPETA_A CARPETA_B     # compara dos carpetas
    python3 comparador.py ARCHIVO_A ARCHIVO_B     # compara dos archivos

Vista de carpetas:
    - Colores: amarillo = modificado, rojo = solo en A, verde = solo en B.
    - Doble clic (o Enter) en un archivo abre la comparación lado a lado.
    - "Copiar A → B" / "Copiar B → A" copia archivos o carpetas completas.
    - F7 / F8: cambio anterior / siguiente.  F5: volver a comparar.

Vista de archivo:
    - Azul = líneas cambiadas (más oscuro: caracteres cambiados),
      rojo = líneas que solo están en A, verde = líneas que solo están en B.
    - Clic sobre un bloque lo selecciona como bloque actual.
    - Alt+↓ / Alt+↑: bloque siguiente / anterior.
    - Alt+→: pasar el bloque de A a B.   Alt+←: pasar el bloque de B a A.
    - Ctrl+S: guardar los lados modificados.

Requiere Python 3.8+ con tkinter. Solo usa la librería estándar.
"""

import difflib
import filecmp
import fnmatch
import os
import shutil
import sys
import time

try:
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox
    from tkinter import font as tkfont
except ImportError:  # pragma: no cover
    tk = None

APP_TITLE = "Comparador"
DEFAULT_IGNORE = (".git; .svn; .hg; node_modules; target; build; .gradle; .idea; "
                  ".vscode; __pycache__; .DS_Store; Thumbs.db; *.class; *.pyc")

SAME = "Igual"
MODIFIED = "Modificado"
ONLY_A = "Solo en A"
ONLY_B = "Solo en B"
MISMATCH = "Tipo distinto"
ERROR = "Error"

STATUS_TAG = {SAME: "same", MODIFIED: "modified", ONLY_A: "only_a",
              ONLY_B: "only_b", MISMATCH: "mismatch", ERROR: "error"}

COLORS = {
    "modified": "#fff1c2",
    "only_a": "#f9d6d6",
    "only_b": "#d5f0d5",
    "mismatch": "#e6d9f2",
    "error": "#f2c7c7",
    "replace": "#dde9fb",
    "chg": "#a9c6f2",
    "delete": "#fbdcdc",
    "insert": "#d7f2d7",
    "filler": "#eeeeee",
    "current": "#ffcf40",
}

MAX_TEXT_BYTES = 20 * 1024 * 1024   # tamaño máximo para comparar como texto
INTRALINE_MAX = 500                 # longitud máxima de línea para diff por caracteres


# --------------------------------------------------------------------------- #
# Lógica (sin interfaz)
# --------------------------------------------------------------------------- #

class Options:
    def __init__(self, patterns=(), ignore_eol=True, ignore_ws=False):
        self.patterns = [p for p in patterns if p]
        self.ignore_eol = ignore_eol
        self.ignore_ws = ignore_ws

    @staticmethod
    def parse_patterns(text):
        return [p.strip() for p in text.replace(",", ";").split(";") if p.strip()]

    def ignored(self, name):
        return any(fnmatch.fnmatch(name, p) for p in self.patterns)


class BinaryFileError(Exception):
    pass


def kind_of(path):
    if os.path.isdir(path):
        return "dir"
    if os.path.isfile(path):
        return "file"
    return None


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def is_binary(data):
    return b"\x00" in data[:8192]


def decode_text(data):
    """Devuelve (texto, encoding) intentando UTF-8 (con o sin BOM), CP1252 y Latin-1."""
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", errors="replace"), "utf-8-sig"
    for enc in ("utf-8", "cp1252"):
        try:
            return data.decode(enc), enc
        except UnicodeDecodeError:
            pass
    return data.decode("latin-1"), "latin-1"


def split_lines(text):
    """Divide solo por '\\n', conservando el fin de línea en cada línea."""
    parts = text.split("\n")
    lines = [p + "\n" for p in parts[:-1]]
    if parts[-1]:
        lines.append(parts[-1])
    return lines


def detect_eol(text):
    crlf = text.count("\r\n")
    lf = text.count("\n")
    return "\r\n" if crlf and crlf * 2 >= lf else "\n"


def norm(line, opts):
    if opts.ignore_eol:
        line = line.rstrip("\r\n")
    if opts.ignore_ws:
        line = " ".join(line.split())
    return line


def convert_eol(line, eol):
    if line.endswith("\r\n"):
        return line[:-2] + eol
    if line.endswith("\n"):
        return line[:-1] + eol
    return line


def ensure_endings(lines, eol):
    """Toda línea salvo la última debe terminar en fin de línea."""
    for i in range(len(lines) - 1):
        if not lines[i].endswith("\n"):
            lines[i] = lines[i] + eol


def files_equal(pa, pb, opts):
    if not opts.ignore_eol and not opts.ignore_ws:
        return filecmp.cmp(pa, pb, shallow=False)
    if os.path.getsize(pa) > MAX_TEXT_BYTES or os.path.getsize(pb) > MAX_TEXT_BYTES:
        return filecmp.cmp(pa, pb, shallow=False)
    da, db = read_bytes(pa), read_bytes(pb)
    if da == db:
        return True
    if is_binary(da) or is_binary(db):
        return False
    ta, _ = decode_text(da)
    tb, _ = decode_text(db)
    return [norm(l, opts) for l in split_lines(ta)] == [norm(l, opts) for l in split_lines(tb)]


class Node:
    __slots__ = ("name", "rel", "kind_a", "kind_b", "status", "children",
                 "size_a", "size_b", "mtime_a", "mtime_b")

    def __init__(self, name, rel):
        self.name = name
        self.rel = rel
        self.kind_a = self.kind_b = None
        self.status = SAME
        self.children = []
        self.size_a = self.size_b = None
        self.mtime_a = self.mtime_b = None

    @property
    def is_dir(self):
        return self.kind_a == "dir" or self.kind_b == "dir"


def _stat(path):
    try:
        st = os.stat(path)
        return st.st_size, st.st_mtime
    except OSError:
        return None, None


def _listdir(path):
    try:
        return os.listdir(path)
    except OSError:
        return []


def build_node(root_a, root_b, rel, name, opts):
    pa = os.path.join(root_a, rel)
    pb = os.path.join(root_b, rel)
    n = Node(name, rel)
    ka, kb = kind_of(pa), kind_of(pb)
    n.kind_a, n.kind_b = ka, kb
    if ka:
        n.size_a, n.mtime_a = _stat(pa)
    if kb:
        n.size_b, n.mtime_b = _stat(pb)

    if ka and kb and ka != kb:
        n.status = MISMATCH
    elif n.is_dir:
        names = set()
        if ka == "dir" and not os.path.islink(pa):
            names.update(_listdir(pa))
        if kb == "dir" and not os.path.islink(pb):
            names.update(_listdir(pb))
        for child in names:
            if opts.ignored(child):
                continue
            child_rel = os.path.join(rel, child) if rel else child
            n.children.append(build_node(root_a, root_b, child_rel, child, opts))
        n.children.sort(key=lambda c: (not c.is_dir, c.name.lower()))
        if ka and kb:
            n.status = MODIFIED if any(c.status != SAME for c in n.children) else SAME
        else:
            n.status = ONLY_A if ka else ONLY_B
    else:
        if ka and kb:
            try:
                n.status = SAME if files_equal(pa, pb, opts) else MODIFIED
            except OSError:
                n.status = ERROR
        else:
            n.status = ONLY_A if ka else ONLY_B
    return n


def count_files(node, acc=None):
    if acc is None:
        acc = {}
    for c in node.children:
        if c.is_dir and c.status != MISMATCH:
            count_files(c, acc)
        else:
            acc[c.status] = acc.get(c.status, 0) + 1
    return acc


class Side:
    """Un lado (A o B) de la comparación de archivos, en memoria."""

    def __init__(self, path):
        self.path = path
        self.lines = []
        self.enc = "utf-8"
        self.eol = "\n"
        self.dirty = False
        self.exists = os.path.isfile(path)
        if self.exists:
            if os.path.getsize(path) > MAX_TEXT_BYTES:
                raise BinaryFileError("El archivo es demasiado grande para compararlo como texto.")
            data = read_bytes(path)
            if is_binary(data):
                raise BinaryFileError("Es un archivo binario: no se puede comparar línea por línea.")
            text, self.enc = decode_text(data)
            self.eol = detect_eol(text)
            self.lines = split_lines(text)

    def save(self):
        data = "".join(self.lines)
        try:
            raw = data.encode(self.enc)
        except UnicodeEncodeError:
            self.enc = "utf-8"
            raw = data.encode("utf-8")
        folder = os.path.dirname(self.path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        with open(self.path, "wb") as f:
            f.write(raw)
        self.dirty = False
        self.exists = True


class Hunk:
    __slots__ = ("op", "i1", "i2", "j1", "j2", "start", "end")

    def __init__(self, op, i1, i2, j1, j2, start, end):
        self.op, self.i1, self.i2, self.j1, self.j2 = op, i1, i2, j1, j2
        self.start, self.end = start, end   # filas visibles [start, end)


def compute_rows(lines_a, lines_b, opts):
    """Alinea ambos lados. Devuelve (filas_a, filas_b, bloques).
    Cada fila es (texto, número de línea o None, etiqueta o None)."""
    ka = [norm(l, opts) for l in lines_a]
    kb = [norm(l, opts) for l in lines_b]
    sm = difflib.SequenceMatcher(None, ka, kb, autojunk=False)
    rows_a, rows_b, hunks = [], [], []
    tags_a = {"replace": "replace", "delete": "delete", "insert": None}
    tags_b = {"replace": "replace", "insert": "insert", "delete": None}
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        na, nb = i2 - i1, j2 - j1
        if op == "equal":
            for k in range(na):
                rows_a.append((lines_a[i1 + k], i1 + k + 1, None))
                rows_b.append((lines_b[j1 + k], j1 + k + 1, None))
            continue
        start = len(rows_a)
        n = max(na, nb)
        for k in range(n):
            if k < na:
                rows_a.append((lines_a[i1 + k], i1 + k + 1, tags_a[op]))
            else:
                rows_a.append(("", None, "filler"))
            if k < nb:
                rows_b.append((lines_b[j1 + k], j1 + k + 1, tags_b[op]))
            else:
                rows_b.append(("", None, "filler"))
        hunks.append(Hunk(op, i1, i2, j1, j2, start, start + n))
    return rows_a, rows_b, hunks


def apply_hunk(src, dst, hunk, direction):
    """Copia el bloque de src a dst. direction: 'ab' (A→B) o 'ba' (B→A)."""
    if direction == "ab":
        s1, s2, d1, d2 = hunk.i1, hunk.i2, hunk.j1, hunk.j2
    else:
        s1, s2, d1, d2 = hunk.j1, hunk.j2, hunk.i1, hunk.i2
    dst.lines[d1:d2] = [convert_eol(l, dst.eol) for l in src.lines[s1:s2]]
    ensure_endings(dst.lines, dst.eol)
    dst.dirty = True


def fmt_size(n):
    if n is None:
        return ""
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0


def fmt_time(t):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t)) if t else ""


# --------------------------------------------------------------------------- #
# Interfaz
# --------------------------------------------------------------------------- #

def _fix_treeview_colors(style):
    """Corrige el bug de Tk 8.6.9 que ignora los colores de las etiquetas en Treeview."""
    def fixed(option):
        return [e for e in style.map("Treeview", query_opt=option) if e[:2] != ("!disabled", "!selected")]
    style.map("Treeview", foreground=fixed("foreground"), background=fixed("background"))


def open_file_diff(master, path_a, path_b, opts, on_saved=None, standalone=False):
    try:
        side_a, side_b = Side(path_a), Side(path_b)
    except BinaryFileError as e:
        messagebox.showinfo(APP_TITLE, str(e), parent=master)
        return None
    except OSError as e:
        messagebox.showerror(APP_TITLE, f"No se pudo leer el archivo:\n{e}", parent=master)
        return None
    return FileDiffWindow(master, side_a, side_b, opts, on_saved, standalone)


class FileDiffWindow(tk.Toplevel if tk else object):

    def __init__(self, master, side_a, side_b, opts, on_saved=None, standalone=False):
        super().__init__(master)
        self.sides = {"a": side_a, "b": side_b}
        self.opts = opts
        self.on_saved = on_saved
        self.standalone = standalone
        self.hunks = []
        self.cur = -1
        self.total_rows = 0
        self._sync_lock = False

        self.title(f"{os.path.basename(side_a.path)}  ⟷  {os.path.basename(side_b.path)}")
        self.geometry("1250x760")
        self.minsize(700, 350)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._build_ui()
        self._bind_keys()
        self.render()
        self._set_current(0)
        self.focus_set()

    # ---- construcción ----
    def _build_ui(self):
        bar = ttk.Frame(self, padding=(6, 6, 6, 2))
        bar.pack(fill="x")
        ttk.Button(bar, text="◀ Anterior", command=lambda: self._move(-1)).pack(side="left")
        ttk.Button(bar, text="Siguiente ▶", command=lambda: self._move(1)).pack(side="left", padx=(4, 12))
        ttk.Button(bar, text="Pasar bloque A → B", command=lambda: self.apply("ab")).pack(side="left")
        ttk.Button(bar, text="Pasar bloque B → A", command=lambda: self.apply("ba")).pack(side="left", padx=(4, 12))
        ttk.Button(bar, text="Guardar A", command=lambda: self.save("a")).pack(side="left")
        ttk.Button(bar, text="Guardar B", command=lambda: self.save("b")).pack(side="left", padx=(4, 0))
        self.lbl_info = ttk.Label(bar, text="")
        self.lbl_info.pack(side="right")

        heads = ttk.Frame(self, padding=(6, 2, 6, 2))
        heads.pack(fill="x")
        self.lbl_a = ttk.Label(heads, text="", anchor="w")
        self.lbl_b = ttk.Label(heads, text="", anchor="w")
        self.lbl_a.grid(row=0, column=0, sticky="ew")
        self.lbl_b.grid(row=0, column=1, sticky="ew", padx=(14, 0))
        heads.columnconfigure(0, weight=1, uniform="h")
        heads.columnconfigure(1, weight=1, uniform="h")

        body = ttk.Frame(self, padding=(6, 0, 6, 6))
        body.pack(fill="both", expand=True)
        mono = tkfont.nametofont("TkFixedFont")

        def text(width=None, gutter=False):
            t = tk.Text(body, wrap="none", font=mono, undo=False, highlightthickness=0,
                        borderwidth=0 if gutter else 1, relief="solid", padx=4,
                        cursor="arrow", takefocus=0)
            if gutter:
                t.configure(width=width, background="#f5f5f5", foreground="#888888")
                t.tag_configure("right", justify="right")
                t.tag_configure("current", background=COLORS["current"], foreground="#000000")
            else:
                for tag in ("replace", "delete", "insert", "filler", "chg"):
                    t.tag_configure(tag, background=COLORS[tag])
                t.tag_raise("sel")
            return t

        self.gut_a, self.txt_a = text(6, True), text()
        self.gut_b, self.txt_b = text(6, True), text()
        self.vsb = ttk.Scrollbar(body, orient="vertical", command=self._sync_yview)
        xsb_a = ttk.Scrollbar(body, orient="horizontal", command=self.txt_a.xview)
        xsb_b = ttk.Scrollbar(body, orient="horizontal", command=self.txt_b.xview)
        self.txt_a.configure(xscrollcommand=xsb_a.set)
        self.txt_b.configure(xscrollcommand=xsb_b.set)

        self.gut_a.grid(row=0, column=0, sticky="ns")
        self.txt_a.grid(row=0, column=1, sticky="nsew")
        ttk.Frame(body, width=10).grid(row=0, column=2)
        self.gut_b.grid(row=0, column=3, sticky="ns")
        self.txt_b.grid(row=0, column=4, sticky="nsew")
        self.vsb.grid(row=0, column=5, sticky="ns")
        xsb_a.grid(row=1, column=1, sticky="ew")
        xsb_b.grid(row=1, column=4, sticky="ew")
        body.columnconfigure(1, weight=1, uniform="t")
        body.columnconfigure(4, weight=1, uniform="t")
        body.rowconfigure(0, weight=1)

        self._ywidgets = [self.gut_a, self.txt_a, self.gut_b, self.txt_b]
        for w in self._ywidgets:
            w.configure(yscrollcommand=lambda f, l, w=w: self._on_yscroll(w, f, l))
        for w in (self.txt_a, self.txt_b, self.gut_a, self.gut_b):
            w.bind("<Button-1>", self._on_click, add="+")

    def _bind_keys(self):
        keys = {
            "<Alt-Down>": lambda e: self._move(1),
            "<Alt-Up>": lambda e: self._move(-1),
            "<Alt-Right>": lambda e: self.apply("ab"),
            "<Alt-Left>": lambda e: self.apply("ba"),
            "<Control-s>": lambda e: self.save_all(),
            "<Command-s>" if sys.platform == "darwin" else "<Control-S>": lambda e: self.save_all(),
        }
        for seq, fn in keys.items():
            def handler(e, fn=fn):
                fn(e)
                return "break"
            self.bind(seq, handler)
            for w in self._ywidgets:
                w.bind(seq, handler)

    # ---- scroll sincronizado ----
    def _sync_yview(self, *args):
        for w in self._ywidgets:
            w.yview(*args)

    def _on_yscroll(self, src, first, last):
        self.vsb.set(first, last)
        if self._sync_lock:
            return
        self._sync_lock = True
        try:
            for w in self._ywidgets:
                if w is not src:
                    w.yview_moveto(first)
        finally:
            self._sync_lock = False

    # ---- dibujo ----
    def render(self):
        A, B = self.sides["a"], self.sides["b"]
        top = self.txt_a.yview()[0]
        rows_a, rows_b, self.hunks = compute_rows(A.lines, B.lines, self.opts)
        self.total_rows = len(rows_a)
        self._fill(self.txt_a, self.gut_a, rows_a)
        self._fill(self.txt_b, self.gut_b, rows_b)
        for h in self.hunks:
            if h.op != "replace":
                continue
            for k in range(min(h.i2 - h.i1, h.j2 - h.j1)):
                la = A.lines[h.i1 + k].rstrip("\r\n")
                lb = B.lines[h.j1 + k].rstrip("\r\n")
                if len(la) > INTRALINE_MAX or len(lb) > INTRALINE_MAX:
                    continue
                sm = difflib.SequenceMatcher(None, la, lb, autojunk=False)
                if sm.ratio() < 0.4:
                    continue
                row = h.start + k + 1
                for op, a1, a2, b1, b2 in sm.get_opcodes():
                    if op == "equal":
                        continue
                    if a2 > a1:
                        self.txt_a.tag_add("chg", f"{row}.{a1}", f"{row}.{a2}")
                    if b2 > b1:
                        self.txt_b.tag_add("chg", f"{row}.{b1}", f"{row}.{b2}")
        for w in self._ywidgets:
            w.configure(state="disabled")
            w.yview_moveto(top)
        self._update_labels()

    @staticmethod
    def _fill(txt, gut, rows):
        for w in (txt, gut):
            w.configure(state="normal")
            w.delete("1.0", "end")
        txt.insert("1.0", "\n".join(r[0].rstrip("\r\n") for r in rows))
        gut.insert("1.0", "\n".join("" if r[1] is None else str(r[1]) for r in rows))
        gut.tag_add("right", "1.0", "end")
        i, n = 0, len(rows)
        while i < n:
            tag = rows[i][2]
            j = i
            while j < n and rows[j][2] == tag:
                j += 1
            if tag:
                txt.tag_add(tag, f"{i + 1}.0", f"{j + 1}.0")
            i = j

    def _update_labels(self):
        for key, lbl in (("a", self.lbl_a), ("b", self.lbl_b)):
            s = self.sides[key]
            mark = "● " if s.dirty else ""
            extra = "   (no existe: se creará al guardar)" if not s.exists else ""
            lbl.configure(text=f"{mark}{key.upper()}: {s.path}{extra}")
        if not self.hunks:
            self.lbl_info.configure(text="Sin diferencias")
        elif self.cur >= 0:
            self.lbl_info.configure(text=f"Diferencia {self.cur + 1} de {len(self.hunks)}")
        else:
            self.lbl_info.configure(text=f"{len(self.hunks)} diferencia(s)")

    # ---- navegación ----
    def _set_current(self, idx, scroll=True):
        for g in (self.gut_a, self.gut_b):
            g.tag_remove("current", "1.0", "end")
        if not self.hunks:
            self.cur = -1
            self._update_labels()
            return
        self.cur = max(0, min(idx, len(self.hunks) - 1))
        h = self.hunks[self.cur]
        for g in (self.gut_a, self.gut_b):
            g.tag_add("current", f"{h.start + 1}.0", f"{h.end + 1}.0")
        if scroll:
            frac = max(0, h.start - 5) / max(1, self.total_rows)
            for w in self._ywidgets:
                w.yview_moveto(frac)
        self._update_labels()

    def _move(self, step):
        if not self.hunks:
            return
        if self.cur < 0:
            self._set_current(0 if step > 0 else len(self.hunks) - 1)
        else:
            self._set_current((self.cur + step) % len(self.hunks))

    def _on_click(self, event):
        idx = event.widget.index(f"@{event.x},{event.y}")
        row = int(idx.split(".")[0]) - 1
        for k, h in enumerate(self.hunks):
            if h.start <= row < h.end:
                self._set_current(k, scroll=False)
                break

    # ---- acciones ----
    def apply(self, direction):
        if self.cur < 0 or not self.hunks:
            return
        src, dst = (self.sides["a"], self.sides["b"]) if direction == "ab" else (self.sides["b"], self.sides["a"])
        keep = self.cur
        apply_hunk(src, dst, self.hunks[self.cur], direction)
        self.render()
        self._set_current(keep)

    def save(self, key):
        s = self.sides[key]
        try:
            s.save()
        except OSError as e:
            messagebox.showerror(APP_TITLE, f"No se pudo guardar {s.path}:\n{e}", parent=self)
            return False
        self._update_labels()
        if self.on_saved:
            self.on_saved()
        return True

    def save_all(self):
        for key in ("a", "b"):
            if self.sides[key].dirty:
                self.save(key)

    def _on_close(self):
        dirty = [k.upper() for k in ("a", "b") if self.sides[k].dirty]
        if dirty:
            ans = messagebox.askyesnocancel(
                APP_TITLE, f"Hay cambios sin guardar en {' y '.join(dirty)}.\n¿Guardarlos antes de cerrar?",
                parent=self)
            if ans is None:
                return
            if ans:
                for k in ("a", "b"):
                    if self.sides[k].dirty and not self.save(k):
                        return
        master = self.master
        self.destroy()
        if self.standalone:
            master.destroy()


class App(tk.Tk if tk else object):

    def __init__(self, path_a="", path_b=""):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("1150x720")
        self.minsize(760, 400)
        style = ttk.Style(self)
        if sys.platform.startswith("linux"):
            try:
                style.theme_use("clam")
            except tk.TclError:
                pass
        _fix_treeview_colors(style)

        self.var_a = tk.StringVar(value=path_a)
        self.var_b = tk.StringVar(value=path_b)
        self.var_ignore = tk.StringVar(value=DEFAULT_IGNORE)
        self.var_eol = tk.BooleanVar(value=True)
        self.var_ws = tk.BooleanVar(value=False)
        self.var_same = tk.BooleanVar(value=False)
        self.var_status = tk.StringVar(value="Elige dos carpetas y presiona Comparar.")
        self.root_node = None
        self.nodes = {}
        self._build_ui()
        if path_a and path_b:
            self.after(100, self.compare)

    # ---- construcción ----
    def _build_ui(self):
        top = ttk.Frame(self, padding=(8, 8, 8, 4))
        top.pack(fill="x")
        for row, (label, var) in enumerate((("Carpeta A:", self.var_a), ("Carpeta B:", self.var_b))):
            ttk.Label(top, text=label).grid(row=row, column=0, sticky="w", padx=(0, 6), pady=2)
            entry = ttk.Entry(top, textvariable=var)
            entry.grid(row=row, column=1, sticky="ew", pady=2)
            entry.bind("<Return>", lambda e: self.compare())
            ttk.Button(top, text="Examinar…", command=lambda v=var: self._browse(v)).grid(
                row=row, column=2, padx=(6, 0))
        ttk.Button(top, text="Comparar", command=self.compare).grid(
            row=0, column=3, rowspan=2, sticky="ns", padx=(10, 0))
        top.columnconfigure(1, weight=1)

        opt = ttk.Frame(self, padding=(8, 0, 8, 4))
        opt.pack(fill="x")
        ttk.Label(opt, text="Ignorar:").pack(side="left")
        ttk.Entry(opt, textvariable=self.var_ignore).pack(side="left", fill="x", expand=True, padx=(6, 10))
        ttk.Checkbutton(opt, text="Ignorar fin de línea (CRLF/LF)", variable=self.var_eol).pack(side="left")
        ttk.Checkbutton(opt, text="Ignorar espacios", variable=self.var_ws).pack(side="left", padx=(8, 0))
        ttk.Checkbutton(opt, text="Mostrar iguales", variable=self.var_same,
                        command=self._populate).pack(side="left", padx=(8, 0))

        bar = ttk.Frame(self, padding=(8, 2, 8, 4))
        bar.pack(fill="x")
        for text, cmd in (("Ver diferencias", self.open_selected),
                          ("Copiar A → B", lambda: self.copy("a", "b")),
                          ("Copiar B → A", lambda: self.copy("b", "a")),
                          ("Eliminar en A", lambda: self.delete("a")),
                          ("Eliminar en B", lambda: self.delete("b")),
                          ("◀ Cambio", lambda: self.goto_change(-1)),
                          ("Cambio ▶", lambda: self.goto_change(1)),
                          ("Expandir todo", self.expand_all),
                          ("Actualizar", self.compare)):
            ttk.Button(bar, text=text, command=cmd).pack(side="left", padx=(0, 4))

        frame = ttk.Frame(self, padding=(8, 0, 8, 0))
        frame.pack(fill="both", expand=True)
        cols = ("status", "size_a", "mtime_a", "size_b", "mtime_b")
        self.tree = ttk.Treeview(frame, columns=cols, selectmode="extended")
        self.tree.heading("#0", text="Nombre")
        for col, text, width, anchor in (("status", "Estado", 110, "w"),
                                         ("size_a", "Tamaño A", 85, "e"),
                                         ("mtime_a", "Fecha A", 130, "w"),
                                         ("size_b", "Tamaño B", 85, "e"),
                                         ("mtime_b", "Fecha B", 130, "w")):
            self.tree.heading(col, text=text)
            self.tree.column(col, width=width, minwidth=60, anchor=anchor, stretch=False)
        self.tree.column("#0", width=420, minwidth=200, stretch=True)
        for status, tag in STATUS_TAG.items():
            if tag == "same":
                self.tree.tag_configure(tag, foreground="#888888")
            else:
                self.tree.tag_configure(tag, background=COLORS[tag])
        vsb = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        hsb = ttk.Scrollbar(frame, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)

        self.tree.bind("<Double-1>", self._on_double)
        self.tree.bind("<Return>", lambda e: self.open_selected())
        self.tree.bind("<Button-3>", self._popup)
        if sys.platform == "darwin":
            self.tree.bind("<Button-2>", self._popup)
            self.tree.bind("<Control-Button-1>", self._popup)
        self.bind("<F5>", lambda e: self.compare())
        self.bind("<F7>", lambda e: self.goto_change(-1))
        self.bind("<F8>", lambda e: self.goto_change(1))

        self.menu = tk.Menu(self, tearoff=0)
        self.menu.add_command(label="Ver diferencias", command=self.open_selected)
        self.menu.add_separator()
        self.menu.add_command(label="Copiar A → B", command=lambda: self.copy("a", "b"))
        self.menu.add_command(label="Copiar B → A", command=lambda: self.copy("b", "a"))
        self.menu.add_separator()
        self.menu.add_command(label="Eliminar en A", command=lambda: self.delete("a"))
        self.menu.add_command(label="Eliminar en B", command=lambda: self.delete("b"))

        bottom = ttk.Frame(self, padding=(8, 3))
        bottom.pack(side="bottom", fill="x", before=frame)
        ttk.Label(bottom, textvariable=self.var_status, anchor="w").pack(side="left", fill="x", expand=True)
        for text, tag in (("Modificado", "modified"), ("Solo en A", "only_a"), ("Solo en B", "only_b")):
            tk.Label(bottom, text=f" {text} ", background=COLORS[tag], relief="solid",
                     borderwidth=1).pack(side="left", padx=2)

    # ---- utilidades ----
    def _browse(self, var):
        path = filedialog.askdirectory(parent=self, initialdir=var.get() or os.getcwd())
        if path:
            var.set(path)

    def _get_options(self):
        return Options(Options.parse_patterns(self.var_ignore.get()),
                       self.var_eol.get(), self.var_ws.get())

    def _roots(self):
        return {"a": self.var_a.get().strip(), "b": self.var_b.get().strip()}

    def _selected_rels(self):
        rels = sorted({self.nodes[i].rel for i in self.tree.selection() if i in self.nodes})
        # si se seleccionó una carpeta y algo dentro de ella, basta con la carpeta
        return [r for r in rels if not any(r != p and r.startswith(p + os.sep) for p in rels)]

    # ---- comparar ----
    def compare(self):
        roots = self._roots()
        a, b = roots["a"], roots["b"]
        if os.path.isfile(a) and os.path.isfile(b):
            open_file_diff(self, a, b, self._get_options())
            return
        if not os.path.isdir(a) or not os.path.isdir(b):
            messagebox.showerror(APP_TITLE, "Las dos rutas deben ser carpetas existentes.", parent=self)
            return
        self.title(f"{APP_TITLE} — {os.path.basename(os.path.abspath(a))}  ⟷  "
                   f"{os.path.basename(os.path.abspath(b))}")
        self.var_status.set("Comparando…")
        self.config(cursor="watch")
        self.update_idletasks()
        filecmp.clear_cache()
        t0 = time.time()
        try:
            self.root_node = build_node(a, b, "", "", self._get_options())
        finally:
            self.config(cursor="")
        self._populate()
        c = count_files(self.root_node)
        diffs = c.get(MODIFIED, 0) + c.get(ONLY_A, 0) + c.get(ONLY_B, 0) + c.get(MISMATCH, 0)
        if diffs == 0 and not c.get(ERROR):
            msg = f"Las carpetas son idénticas ({c.get(SAME, 0)} archivos)."
        else:
            msg = (f"{c.get(MODIFIED, 0)} modificados · {c.get(ONLY_A, 0)} solo en A · "
                   f"{c.get(ONLY_B, 0)} solo en B · {c.get(SAME, 0)} iguales")
            if c.get(MISMATCH):
                msg += f" · {c[MISMATCH]} de tipo distinto"
            if c.get(ERROR):
                msg += f" · {c[ERROR]} con error de lectura"
        self.var_status.set(f"{msg}   ({time.time() - t0:.1f} s)")

    def _populate(self):
        if self.root_node is None:
            return
        selection = self.tree.selection()
        opened = {i for i in self.nodes if self.tree.exists(i) and self.tree.item(i, "open")}
        self.tree.delete(*self.tree.get_children())
        self.nodes = {}
        show_same = self.var_same.get()

        def add(parent, node):
            for c in node.children:
                if c.status == SAME and not show_same:
                    continue
                iid = c.rel
                self.nodes[iid] = c
                values = (c.status,
                          fmt_size(c.size_a) if c.kind_a == "file" else "",
                          fmt_time(c.mtime_a) if c.kind_a else "",
                          fmt_size(c.size_b) if c.kind_b == "file" else "",
                          fmt_time(c.mtime_b) if c.kind_b else "")
                self.tree.insert(parent, "end", iid=iid, text=c.name + ("/" if c.is_dir else ""),
                                 values=values, tags=(STATUS_TAG[c.status],),
                                 open=(c.status != SAME or iid in opened))
                if c.children:
                    add(iid, c)

        add("", self.root_node)
        keep = [i for i in selection if self.tree.exists(i)]
        if keep:
            self.tree.selection_set(keep)
            self.tree.focus(keep[0])
            self.tree.see(keep[0])

    # ---- eventos ----
    def _on_double(self, event):
        if self.tree.identify_region(event.x, event.y) in ("tree", "cell"):
            iid = self.tree.identify_row(event.y)
            node = self.nodes.get(iid)
            if node and not node.is_dir:
                self.open_selected()
                return "break"

    def _popup(self, event):
        iid = self.tree.identify_row(event.y)
        if iid and iid not in self.tree.selection():
            self.tree.selection_set(iid)
            self.tree.focus(iid)
        try:
            self.menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.menu.grab_release()

    # ---- acciones ----
    def open_selected(self):
        iid = self.tree.focus() or next(iter(self.tree.selection()), None)
        node = self.nodes.get(iid)
        if node is None:
            return
        if node.is_dir:
            self.tree.item(iid, open=not self.tree.item(iid, "open"))
            return
        if node.status == MISMATCH:
            messagebox.showinfo(APP_TITLE, "En un lado es carpeta y en el otro archivo: "
                                "usa Copiar para reemplazarlo.", parent=self)
            return
        roots = self._roots()
        open_file_diff(self, os.path.join(roots["a"], node.rel), os.path.join(roots["b"], node.rel),
                       self._get_options(), on_saved=self.compare)

    def copy(self, src, dst):
        roots = self._roots()
        items = [(os.path.join(roots[src], r), os.path.join(roots[dst], r))
                 for r in self._selected_rels() if kind_of(os.path.join(roots[src], r))]
        if not items:
            messagebox.showinfo(APP_TITLE, f"Selecciona elementos que existan en {src.upper()}.", parent=self)
            return
        if not messagebox.askyesno(
                APP_TITLE, f"¿Copiar {len(items)} elemento(s) de {src.upper()} a {dst.upper()}?\n\n"
                f"Los archivos que ya existen en {dst.upper()} se sobrescribirán.", parent=self):
            return
        patterns = self._get_options().patterns
        errors = []
        for s, d in items:
            try:
                if os.path.isdir(s) and not os.path.islink(s):
                    if os.path.lexists(d) and not os.path.isdir(d):
                        os.remove(d)
                    shutil.copytree(s, d, dirs_exist_ok=True,
                                    ignore=shutil.ignore_patterns(*patterns) if patterns else None)
                else:
                    if os.path.isdir(d) and not os.path.islink(d):
                        shutil.rmtree(d)
                    os.makedirs(os.path.dirname(d), exist_ok=True)
                    shutil.copy2(s, d)
            except OSError as e:
                errors.append(f"{s}: {e}")
        if errors:
            messagebox.showerror(APP_TITLE, "Algunos elementos no se copiaron:\n\n" + "\n".join(errors[:15]),
                                 parent=self)
        self.compare()

    def delete(self, side):
        root = self._roots()[side]
        paths = [os.path.join(root, r) for r in self._selected_rels() if os.path.lexists(os.path.join(root, r))]
        if not paths:
            messagebox.showinfo(APP_TITLE, f"Selecciona elementos que existan en {side.upper()}.", parent=self)
            return
        if not messagebox.askyesno(
                APP_TITLE, f"¿Eliminar {len(paths)} elemento(s) de la carpeta {side.upper()}?\n\n"
                "Esta acción no se puede deshacer.", icon="warning", parent=self):
            return
        errors = []
        for p in paths:
            try:
                if os.path.isdir(p) and not os.path.islink(p):
                    shutil.rmtree(p)
                else:
                    os.remove(p)
            except OSError as e:
                errors.append(f"{p}: {e}")
        if errors:
            messagebox.showerror(APP_TITLE, "Algunos elementos no se eliminaron:\n\n" + "\n".join(errors[:15]),
                                 parent=self)
        self.compare()

    def _all_items(self):
        order = []

        def walk(parent):
            for i in self.tree.get_children(parent):
                order.append(i)
                walk(i)
        walk("")
        return order

    def goto_change(self, step):
        order = self._all_items()
        changed = [k for k, i in enumerate(order)
                   if not self.nodes[i].is_dir or self.nodes[i].status == MISMATCH]
        changed = [k for k in changed if self.nodes[order[k]].status != SAME]
        if not changed:
            return
        cur = self.tree.focus()
        pos = order.index(cur) if cur in order else -1
        if step > 0:
            nxt = next((k for k in changed if k > pos), changed[0])
        else:
            nxt = next((k for k in reversed(changed) if k < pos), changed[-1])
        iid = order[nxt]
        self.tree.see(iid)
        self.tree.selection_set(iid)
        self.tree.focus(iid)

    def expand_all(self):
        for i in self._all_items():
            self.tree.item(i, open=True)


def main(argv):
    if tk is None:
        print("Este programa necesita tkinter. En Linux: sudo apt install python3-tk; "
              "en macOS con Homebrew: brew install python-tk")
        return 1
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    args = argv[1:]
    if len(args) == 2 and os.path.isfile(args[0]) and os.path.isfile(args[1]):
        root = tk.Tk()
        root.withdraw()
        win = open_file_diff(root, args[0], args[1], Options(), standalone=True)
        if win is None:
            root.destroy()
            return 1
        root.mainloop()
        return 0
    app = App(*(args[:2] if len(args) >= 2 else ()))
    app.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
