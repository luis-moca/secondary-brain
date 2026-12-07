#!/usr/bin/env python3
"""Lee moca.config.json y lo deja listo para el escáner y el servidor.

Aquí vive la única traducción de "lo que escribiste en la configuración" a rutas reales.
Ningún otro archivo del panel trae rutas fijas: todos preguntan aquí.

Para pruebas se puede usar otra configuración sin tocar la tuya:
  MOCA_CONFIG=/ruta/otra.json python3 scan.py
"""
import fnmatch
import json
import os
import re
import shutil
import subprocess
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HOME = Path.home()
CONFIG_PATH = Path(os.environ.get("MOCA_CONFIG") or (ROOT / "moca.config.json"))
# Lo de fábrica viaja con el código (y con el repo). Tu configuración y tu catálogo no: se crean de estos la primera vez.
EJEMPLO = ROOT / "moca.config.ejemplo.json"
CATALOGO_EJEMPLO = ROOT / "catalogo.ejemplo.json"
PLANTILLA_PERSONAL = ROOT / "plantilla" / "personal"

DEFAULTS = {
    "dueno": {"nombre": "", "alias": [], "rol": "", "marca": "MOCA"},
    "puertos": {"panel": 8775, "archivos": 8776},
    "espacios": [],
    "ignorar": [".*", "node_modules", "__pycache__"],
    "max_archivos_por_espacio": 5000,
    "pendientes": {
        "archivos": ["PENDIENTES.md", "TAREAS.md", "TODO.md"],
        "secciones": ["pendiente", "por hacer", "tarea", "todo"],
        "columnas": {"que": ["qué", "que", "tarea"], "cuando": ["cuándo", "cuando", "fecha"],
                     "quien": ["quién", "quien", "responsable"], "estado": ["estado", "status"]},
        "hecho": ["hecho", "listo", "done"],
    },
    "conexiones": {"carpetas_personas": ["personas"]},
    "artifacts": {
        "carpetas": ["entregables"], "carpetas_viejas": ["respaldo"],
        "fuente": ["assets", "media", "img", "images", "fonts", "fuentes", "_sin-usar", "sin-usar", "src", "lib", "node_modules",
                   "dist", "build", "compositions", "_kit", "_piezas", "sfx", "music", "captura*", "respaldo", "backup",
                   "_*", "footage", "raw", "stock", "b-roll", "broll"],
        "fuente_de_sitio": ["video", "videos"],
        "proyecto_video": {"marcas": ["hyperframes.json", "compositions", "renders"], "salidas": ["renders"]},
    },
    "densidad": {"particulas": 7500, "mapa": 900},
    "relojes": [],
    "herramientas": {"node_bin": "", "chrome": ""},
    "datos": "datos",
    "catalogo": "catalogo.json",
}


def plain(s):
    """Minúsculas y sin acentos, para comparar textos."""
    return unicodedata.normalize("NFD", str(s or "").lower()).encode("ascii", "ignore").decode()


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", plain(s)).strip("-")


def exists(p):
    """Path.exists() que no truena si macOS niega el permiso a la carpeta."""
    try:
        return p.exists()
    except OSError:
        return False


def tilde(p):
    s, h = str(p), str(HOME)
    return "~" + s[len(h):] if s.lower().startswith(h.lower()) else s


def strip_notes(obj):
    """Quita las claves que empiezan con _ (son notas para quien edita el archivo)."""
    if isinstance(obj, dict):
        return {k: strip_notes(v) for k, v in obj.items() if not str(k).startswith("_")}
    if isinstance(obj, list):
        return [strip_notes(x) for x in obj]
    return obj


def merged(base, extra):
    out = dict(base)
    for k, v in (extra or {}).items():
        out[k] = merged(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


class Config:
    def __init__(self, raw, avisos, base):
        self.raw = raw
        self.avisos = avisos           # cosas que el panel le avisa al dueño (carpeta que no existe, etc.)
        self.base = base               # carpeta contra la que se resuelven las rutas relativas
        self.owner = raw["dueno"]
        self.port = int(os.environ.get("MOCA_PORT") or raw["puertos"].get("panel") or 8775)
        self.content_port = int(os.environ.get("MOCA_CONTENT_PORT") or raw["puertos"].get("archivos") or self.port + 1)
        self.datos = self.path(raw["datos"])
        self.catalogo = self.path(raw["catalogo"])
        self.ignore = [str(x) for x in raw["ignorar"]]
        self.max_files = int(raw.get("max_archivos_por_espacio") or 5000)
        self.pend = raw["pendientes"]
        self.people_dirs = {plain(x) for x in raw["conexiones"].get("carpetas_personas", [])}
        art = raw["artifacts"]
        self.art_dirs = {plain(x) for x in art.get("carpetas", [])}
        self.old_dirs = {plain(x) for x in art.get("carpetas_viejas", [])}
        # material o código fuente: lo de adentro no entra a la bandeja (admite * y ?, sin importar mayúsculas ni acentos)
        self.src_dirs = [plain(x) for x in art.get("fuente", [])]
        self.site_src_dirs = [plain(x) for x in art.get("fuente_de_sitio", [])]
        video = art.get("proyecto_video") or {}
        self.video_marks = [str(x) for x in video.get("marcas", []) if str(x).strip()]
        self.video_out = {plain(x) for x in video.get("salidas", [])}
        self.target = max(0, int(raw["densidad"].get("particulas") or 0))
        self.map_target = max(0, int(raw["densidad"].get("mapa") or 0))
        tools = raw.get("herramientas") or {}
        self.node_bin = self.path(tools["node_bin"]) if tools.get("node_bin") else None
        self.chrome_dir = self.path(tools["chrome"]) if tools.get("chrome") else None
        self.spaces = self._spaces(raw["espacios"])
        # nombre y color fijos para una zona: {"<id del espacio>/<carpeta>": {"nombre": "…", "color": "#ff6a2b"}}
        self.zonas = {str(k): v for k, v in (raw.get("zonas") or {}).items() if isinstance(v, dict)}

    def path(self, p):
        p = Path(os.path.expanduser(str(p)))
        return p if p.is_absolute() else (self.base / p)

    def _spaces(self, items):
        out, seen = [], set()
        for i, it in enumerate(items if isinstance(items, list) else []):
            if not isinstance(it, dict) or not it.get("ruta"):
                self.avisos.append("Un espacio de la configuración no tiene ruta: se ignoró.")
                continue
            name = str(it.get("nombre") or it.get("id") or "Espacio %d" % (i + 1)).strip()
            sid = slug(it.get("id") or name) or "espacio-%d" % (i + 1)
            if sid in seen:
                self.avisos.append("Hay dos espacios con el id “%s”: el segundo se ignoró." % sid)
                continue
            seen.add(sid)
            src = self.path(it["ruta"])
            tipo = "claude" if it.get("tipo") == "claude" else "carpeta"
            modo = "copia" if it.get("modo") == "copia" and tipo == "carpeta" else "directo"
            sp = {"id": sid, "nombre": name, "tipo": tipo, "modo": modo, "activo": bool(it.get("activo", True)),
                  "src": src, "root": (self.datos / "copias" / sid) if modo == "copia" else src,
                  "carpetas": [str(x) for x in (it.get("carpetas") or [])],
                  # rutas dentro del espacio que no se leen ni se copian (ej. "Videos" o "Proyectos/viejo"); admite *
                  "ignorar": [str(x).strip("/") for x in (it.get("ignorar") or []) if str(x).strip("/")]}
            out.append(sp)
        return out

    # ---- consultas ----
    def active(self, tipo="carpeta"):
        return [s for s in self.spaces if s["activo"] and s["tipo"] == tipo]

    def space(self, sid):
        return next((s for s in self.spaces if s["id"] == sid and s["activo"] and s["tipo"] == "carpeta"), None)

    def claude_dir(self):
        """Carpeta de Claude si ese espacio está encendido; si no, None (sin memoria ni medición de uso)."""
        s = next(iter(self.active("claude")), None)
        return s["src"] if s else None

    def ignored(self, name):
        return any(fnmatch.fnmatchcase(name, pat) for pat in self.ignore)

    def ignored_rel(self, space, rel):
        """¿Esta ruta (relativa al espacio) está en el "ignorar" propio del espacio?"""
        r = plain(rel)
        return any(fnmatch.fnmatchcase(r, plain(pat)) for pat in space.get("ignorar", []))

    def is_mine(self, quien):
        """¿Este pendiente es del dueño? Sí, si no dice de quién es o si lo nombra a él."""
        q = plain(quien).strip()
        if not q:
            return True
        names = [plain(self.owner.get("nombre"))] + [plain(a) for a in (self.owner.get("alias") or [])] + ["yo", "tu", "mi", "mio"]
        return any(n and re.search(r"(?<![a-z0-9])%s(?![a-z0-9])" % re.escape(n), q) for n in names)


def primera_vez():
    """Compu nueva o panel recién bajado: crea moca.config.json, catalogo.json y el espacio personal desde lo de
    fábrica. Nunca pisa lo que ya existe. Devuelve True si creó la configuración."""
    creada = False
    if not CONFIG_PATH.exists() and EJEMPLO.exists() and "MOCA_CONFIG" not in os.environ:
        shutil.copyfile(EJEMPLO, CONFIG_PATH)
        creada = True
    if not (ROOT / "catalogo.json").exists() and CATALOGO_EJEMPLO.exists() and "MOCA_CONFIG" not in os.environ:
        shutil.copyfile(CATALOGO_EJEMPLO, ROOT / "catalogo.json")
    personal = ROOT / "espacios" / "personal"
    if creada and not personal.exists() and PLANTILLA_PERSONAL.exists():
        shutil.copytree(PLANTILLA_PERSONAL, personal)
    return creada


def load():
    avisos = []
    raw = {}
    primera_vez()
    try:
        raw = json.loads(CONFIG_PATH.read_text("utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("debe ser un objeto { }")
    except FileNotFoundError:
        avisos.append("No encontré %s: el panel abre vacío." % CONFIG_PATH.name)
        raw = {}
    except (OSError, ValueError) as e:
        avisos.append("No pude leer %s (%s): el panel abre vacío. Revisa comas y comillas." % (CONFIG_PATH.name, e))
        raw = {}
    return Config(merged(DEFAULTS, strip_notes(raw)), avisos, CONFIG_PATH.parent)


# ---------------- editar espacios desde el panel ----------------
# El panel cambia moca.config.json por ti: agregar, quitar, encender, cambiar de carpeta o de modo. Se reescribe solo
# la lista "espacios"; tus notas (claves con _) y lo demás se quedan igual. Las rutas se guardan con ~ para que la
# configuración sirva en otra compu aunque tu usuario se llame distinto.
MODOS = ("directo", "copia")


def leer_raw():
    try:
        raw = json.loads(CONFIG_PATH.read_text("utf-8"))
        return raw if isinstance(raw, dict) else {}
    except FileNotFoundError:
        return {}


def escribir_raw(raw):
    tmp = CONFIG_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(raw, ensure_ascii=False, indent=1) + "\n", "utf-8")
    tmp.replace(CONFIG_PATH)


def validar_carpeta(ruta, cfg):
    """La ruta escrita o elegida -> (Path real, error). Bloquea lo que no tiene sentido leer entero."""
    texto = str(ruta or "").strip().strip("'\"")
    if not texto:
        return None, "Falta la carpeta."
    p = cfg.path(texto)
    try:
        p = p.resolve()
    except OSError:
        pass
    if not exists(p) or not p.is_dir():
        return None, "No encuentro la carpeta %s." % tilde(p)
    if not os.access(p, os.R_OK | os.X_OK):
        return None, "No tengo permiso de leer %s." % tilde(p)
    if str(p) == "/" or str(p).lower().rstrip("/") == str(HOME.resolve()).lower().rstrip("/"):
        return None, "Esa carpeta es demasiado grande: elige una de adentro (Documentos, Descargas…)."
    datos = cfg.datos.resolve() if exists(cfg.datos) else cfg.datos
    if p == datos or datos in p.parents:
        return None, "Esa carpeta es de los datos del panel: elige otra."
    return p, ""


def editar_espacio(cfg, body):
    """accion: agregar | ruta | activo | modo | nombre | quitar. Devuelve (ok, mensaje, extra)."""
    accion = str(body.get("accion") or "")
    raw = leer_raw()
    items = raw.get("espacios") if isinstance(raw.get("espacios"), list) else []
    raw["espacios"] = items
    ids = [slug(it.get("id") or it.get("nombre") or "") for it in items if isinstance(it, dict)]

    def buscar(sid):
        for it in items:
            if isinstance(it, dict) and slug(it.get("id") or it.get("nombre") or "") == sid:
                return it
        return None

    def misma(p):   # ¿ya hay un espacio con esa carpeta?
        for it in items:
            if isinstance(it, dict) and it.get("ruta") and it.get("tipo") != "claude":
                try:
                    if cfg.path(it["ruta"]).resolve() == p:
                        return it
                except OSError:
                    pass
        return None

    if accion == "agregar":
        p, err = validar_carpeta(body.get("ruta"), cfg)
        if err:
            return False, err, {}
        ya = misma(p)
        if ya:
            if ya.get("activo") is False:
                ya["activo"] = True
                escribir_raw(raw)
                return True, "“%s” ya estaba: lo encendí." % (ya.get("nombre") or p.name), {"id": slug(ya.get("id") or ya.get("nombre"))}
            return False, "Esa carpeta ya está en tus espacios (“%s”)." % (ya.get("nombre") or p.name), {}
        nombre = str(body.get("nombre") or "").strip()[:60] or p.name
        base = slug(nombre) or "espacio"
        sid, n = base, 2
        while sid in ids:
            sid, n = "%s-%d" % (base, n), n + 1
        modo = body.get("modo") if body.get("modo") in MODOS else "directo"
        items.append({"id": sid, "nombre": nombre, "ruta": tilde(p), "modo": modo, "activo": True})
        escribir_raw(raw)
        return True, "Agregué “%s”." % nombre, {"id": sid}

    sid = slug(body.get("id") or "")
    it = buscar(sid)
    if not it:
        return False, "No encontré ese espacio.", {}
    if it.get("tipo") == "claude" and accion not in ("activo",):
        return False, "La memoria de Claude solo se enciende o se apaga.", {}
    if accion == "ruta":
        p, err = validar_carpeta(body.get("ruta"), cfg)
        if err:
            return False, err, {}
        ya = misma(p)
        if ya and ya is not it:
            return False, "Esa carpeta ya está en otro espacio (“%s”)." % (ya.get("nombre") or p.name), {}
        it["ruta"] = tilde(p)
        it["activo"] = True
    elif accion == "activo":
        it["activo"] = bool(body.get("activo"))
    elif accion == "modo":
        if body.get("modo") not in MODOS:
            return False, "Modo desconocido.", {}
        it["modo"] = body["modo"]
    elif accion == "nombre":
        nombre = str(body.get("nombre") or "").strip()[:60]
        if not nombre:
            return False, "Falta el nombre.", {}
        it["nombre"] = nombre
    elif accion == "quitar":
        items.remove(it)
    else:
        return False, "Acción desconocida.", {}
    escribir_raw(raw)
    return True, "Listo.", {"id": sid}


def candidatos(src, cfg, limite=4):
    """Si una carpeta de un espacio ya no está donde decía, ¿a dónde se movió? Busca carpetas con el mismo nombre en tu
    carpeta de usuario: primero con Spotlight (instantáneo) y, si no da nada, recorriendo hasta 4 niveles."""
    nombre = src.name
    if not nombre:
        return []
    fuera = [ROOT.resolve(), HOME / ".Trash", HOME / "Library"]

    def sirve(p):
        try:
            p = p.resolve()
        except OSError:
            return None
        if p == src or not p.is_dir() or any(p == f or f in p.parents for f in fuera):
            return None
        if any(x.startswith(".") for x in p.parts):
            return None
        try:
            clave = (p.stat().st_dev, p.stat().st_ino)   # la misma carpeta escrita con otras mayúsculas cuenta una vez
        except OSError:
            return None
        if clave in claves:
            return None
        claves.add(clave)
        return p

    vistos, claves = [], set()
    objetivo = plain(nombre)

    def recorrer(base, niveles):
        """Carpetas llamadas igual dentro de base, hasta cierta profundidad, sin entrar a lo oculto ni a Library."""
        base = Path(base)
        for raiz, dirs, _ in os.walk(str(base)):
            try:
                nivel = len(Path(raiz).relative_to(base).parts)
            except ValueError:
                nivel = niveles
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("Library", "node_modules")] if nivel < niveles else []
            for d in dirs:
                if plain(d) == objetivo:
                    p = sirve(Path(raiz) / d)
                    if p and p not in vistos:
                        vistos.append(p)
            if len(vistos) >= limite:
                return

    # 1. Cerca de donde estaba: lo más común es moverla a una subcarpeta o junto a otra
    cerca = src.parent
    while cerca != cerca.parent and not exists(cerca):
        cerca = cerca.parent
    casa = str(HOME).lower().rstrip("/") + "/"   # macOS no distingue mayúsculas: /Users/Ana y /Users/ana son la misma
    if exists(cerca) and str(cerca).lower().startswith(casa):
        recorrer(cerca, 4)
    # 2. Spotlight: instantáneo en toda tu carpeta de usuario (lo recién movido puede tardar en aparecer)
    if len(vistos) < limite:
        q = 'kMDItemFSName == "%s"c && kMDItemContentType == "public.folder"' % nombre.replace('"', '\\"')
        try:
            r = subprocess.run(["mdfind", "-onlyin", str(HOME), q], capture_output=True, text=True, timeout=6)
            lineas = r.stdout.splitlines()
        except (OSError, subprocess.TimeoutExpired):
            lineas = []
        for x in lineas:
            p = sirve(Path(x))
            if p and p not in vistos:
                vistos.append(p)
    # 3. Sin nada: recorrer tu carpeta de usuario hasta 5 niveles
    if not vistos:
        recorrer(HOME, 5)

    def recencia(p):
        try:
            return p.stat().st_mtime
        except OSError:
            return 0
    return [tilde(p) for p in sorted(vistos, key=recencia, reverse=True)[:limite]]


if __name__ == "__main__":
    c = load()
    print("Configuración:", CONFIG_PATH)
    print("Dueño:", c.owner.get("nombre") or "(sin nombre)", "· puertos", c.port, "y", c.content_port)
    for s in c.spaces:
        estado = "encendido" if s["activo"] else "APAGADO"
        hay = "existe" if exists(s["src"]) else "NO EXISTE"
        print("  %-10s %-20s %-9s %-8s %s (%s)" % (s["id"], s["nombre"], estado, s["modo"], tilde(s["src"]), hay))
    for a in c.avisos:
        print("Aviso:", a)
