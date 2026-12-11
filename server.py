#!/usr/bin/env python3
"""Servidor local de MOCA.

Sirve el panel y le da acciones reales: ver archivos completos, abrirlos en tu compu,
actualizar tus espacios y correr skills de Claude en segundo plano.
Qué carpetas se leen y en qué puertos escucha lo dice moca.config.json.

Seguridad:
- Solo escucha en 127.0.0.1: nadie fuera de tu compu lo ve.
- Las acciones (POST) exigen venir del mismo panel (origen localhost y encabezado X-MOCA).
- Rechaza cualquier petición cuyo encabezado Host no sea localhost (evita que una página web ajena lea tus archivos).
- Dos puertos: el panel y sus acciones viven en uno; tus archivos se sirven en el otro.
  Así un HTML guardado en tus carpetas no puede llamar las acciones del panel ni leer sus datos.
- El puerto del panel solo entrega una lista corta: las dos páginas, js/, css/, los datos del escaneo y las miniaturas.
- El puerto de archivos solo entrega lo que está dentro de un espacio encendido (e/<espacio>/...) y las memorias de Claude
  que el escáner registró (m/<nombre>). Nada oculto (nombres que empiezan con punto) y nada fuera de esas carpetas.
- "Abrir en la compu" abre el original; si es un tipo de archivo que podría ejecutarse, solo lo muestra en Finder.
- Claude corre en modo solo lectura: puede leer y buscar en tus espacios, no editar ni ejecutar comandos.
  Internet va apagado salvo que lo actives en esa corrida. Máximo 3 corridas a la vez.

Uso:  python3 server.py   (lo arranca "Abrir MOCA.command")
Para pruebas, sin abrir ventanas:  MOCA_OPEN=echo python3 server.py
"""
import hashlib
import html
import json
import os
import posixpath
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
import shutil
import zipfile
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import config
from config import exists, tilde

ROOT = Path(__file__).resolve().parent
# Huella del código del servidor con el que arrancó: si los .py cambian en disco (una actualización, un git pull a
# mano), el lanzador ve que no coincide y lo reinicia. Misma cuenta que codigo() en bin/abrir.sh.
CODIGO = hashlib.sha1(b"".join(f.read_bytes() for f in sorted(ROOT.glob("*.py"), key=lambda f: f.name))).hexdigest()[:16]
HOME = Path.home()
CFG = config.load()
PORT = CFG.port
CONTENT_PORT = CFG.content_port
DATOS = CFG.datos
RUNS = DATOS / "runs"
RUNS.mkdir(parents=True, exist_ok=True)
READABLE = ("e", "m")      # e/<espacio>/<ruta> = archivo de un espacio · m/<nombre> = memoria de Claude
TEXT_EXT = {".md", ".txt", ".json", ".py", ".csv", ".html", ".htm", ".js", ".css", ".yml", ".yaml", ".log"}
EMBED_EXT = {".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".mp4", ".mov"}
MODELS = {"haiku": "claude-haiku-5-5", "sonnet": "claude-sonnet-5-5", "opus": "claude-opus-5-5", "fable": "claude-fable-5-2"}
EFFORTS = {"low", "medium", "high", "xhigh", "max"}
READ_ONLY_TOOLS = "Read,Glob,Grep"
WEB_TOOLS = "WebSearch,WebFetch"
RUN_TIMEOUT = 15 * 60
MAX_RUNNING = 3
OPEN_CMD = os.environ.get("MOCA_OPEN", "open")  # para pruebas se puede cambiar por "echo"
SAFE_OPEN_EXT = {".md", ".txt", ".json", ".csv", ".html", ".htm", ".pdf", ".docx", ".xlsx", ".pptx", ".doc", ".xls", ".ppt",
                 ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".mp4", ".mov", ".key", ".numbers", ".pages", ".rtf"}

scan_lock = threading.Lock()
procs = {}
stopping = set()


def reload_config():
    """Vuelve a leer moca.config.json (por si encendiste o agregaste un espacio). Los puertos no cambian sin reiniciar."""
    global CFG
    CFG = config.load()


def claude_bin():
    """Claude Code: el que trae la app de escritorio de Claude y, si no, el que esté instalado en la compu."""
    base = HOME / "Library" / "Application Support" / "Claude" / "claude-code"
    found = sorted(base.glob("*/*/claude.app/Contents/MacOS/claude"), key=lambda p: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", str(p))])
    return str(found[-1]) if found else shutil.which("claude")


def tool(name):
    return bool(CFG.node_bin and exists(CFG.node_bin / name)) or bool(shutil.which(name))


def env_with_node():
    env = dict(os.environ)
    if CFG.node_bin:
        env["PATH"] = str(CFG.node_bin) + os.pathsep + env.get("PATH", "/usr/bin:/bin")
    # que Claude no herede variables de una sesión de escritorio
    for k in list(env):
        if k.startswith("CLAUDE_CODE_") or k in ("CLAUDECODE", "ANTHROPIC_BASE_URL"):
            env.pop(k, None)
    return env


def memory_map():
    try:
        m = json.loads((DATOS / "memoria.json").read_text("utf-8"))
        return m if isinstance(m, dict) else {}
    except (OSError, ValueError):
        return {}


def inside(p, root):
    """True si p (ya resuelto) queda dentro de root: un acceso directo no puede sacar al panel de la carpeta."""
    try:
        p.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def safe_path(rel):
    """Ruta del panel (e/<espacio>/... o m/<nombre>) -> archivo real. None si no está permitida o no existe."""
    rel = (rel or "").lstrip("/")   # ya llega decodificada (norm(), parse_qs o JSON): decodificar otra vez rompe nombres con %XX
    parts = [x for x in rel.split("/") if x]
    if len(parts) < 2 or parts[0] not in READABLE or any(x in ("..", ".") or x.startswith(".") for x in parts):
        return None
    if parts[0] == "m":
        if len(parts) != 2 or not CFG.claude_dir():
            return None
        orig = memory_map().get(parts[1])
        p = Path(orig) if orig else None
        return p if p and p.is_absolute() and exists(p) and p.is_file() and inside(p, CFG.claude_dir()) else None
    space = CFG.space(parts[1])
    if not space or len(parts) < 3:
        return None
    # lo que el espacio ignora (su "ignorar" o la lista general) tampoco se sirve, aunque escriban la ruta exacta
    if any(CFG.ignored(x) for x in parts[2:]) or any(CFG.ignored_rel(space, "/".join(parts[2:i + 1])) for i in range(2, len(parts))):
        return None
    p = space["root"].joinpath(*parts[2:])
    if not exists(p) or not inside(p, space["root"]) or protegido(p):
        return None
    return p


def protegido(p):
    """Lo que el puerto de archivos nunca sirve aunque quede dentro de un espacio: este panel (su código, su
    configuración y sus datos) y cualquier otro panel MOCA. La excepción es `espacios/` de este panel: ahí viven tus
    espacios propios (como el de bienvenida) y sí se abren."""
    if inside(p, DATOS):
        return True
    propio = inside(p, ROOT / "espacios")
    if inside(p, ROOT) and not propio:
        return True
    try:
        r = p.resolve()
        raiz = ROOT.resolve()
    except OSError:
        return True
    return any((x / ".moca-datos").exists() or (not (propio and x == raiz) and (x / "moca.config.json").exists() and (x / "config.py").exists())
               for x in r.parents)


def device_path(rel):
    """El archivo real que se abre en tu compu. En un espacio en modo copia es el original, no la copia del panel."""
    p = safe_path(rel)
    if not p:
        return None
    parts = [x for x in rel.lstrip("/").split("/") if x]
    if parts[0] == "e":
        space = CFG.space(parts[1])
        if space and space["modo"] == "copia":
            orig = space["src"].joinpath(*parts[2:])
            if exists(orig):
                return orig
    try:
        return p.resolve()
    except OSError:
        return p


# ---------------- lectura de archivos ----------------
def docx_paragraphs(p):
    with zipfile.ZipFile(p) as z:
        xml = z.read("word/document.xml").decode("utf-8", "ignore")
    out = []
    for para in re.findall(r"<w:p[ >].*?</w:p>", xml, flags=re.S):
        style = re.search(r'<w:pStyle w:val="([^"]+)"', para)
        t = html.unescape("".join(re.findall(r"<w:t[^>]*>(.*?)</w:t>", para, flags=re.S))).strip()
        if t:
            out.append({"t": t, "h": bool(style and re.match(r"(Heading|Title|Ttulo|Titulo)", style.group(1), re.I))})
    return out


def col_index(ref):
    letters = re.match(r"[A-Z]+", ref).group(0)
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def xlsx_sheets(p, max_rows=80, max_cols=16, max_sheets=8):
    with zipfile.ZipFile(p) as z:
        names = z.namelist()
        wb = z.read("xl/workbook.xml").decode("utf-8", "ignore")
        rels = z.read("xl/_rels/workbook.xml.rels").decode("utf-8", "ignore") if "xl/_rels/workbook.xml.rels" in names else ""
        relmap = dict(re.findall(r'Id="([^"]+)"[^>]*Target="([^"]+)"', rels)) or {}
        relmap.update({a: b for b, a in re.findall(r'Target="([^"]+)"[^>]*Id="([^"]+)"', rels)})
        shared = []
        if "xl/sharedStrings.xml" in names:
            ss = z.read("xl/sharedStrings.xml").decode("utf-8", "ignore")
            for si in re.findall(r"<si>(.*?)</si>", ss, flags=re.S):
                shared.append(html.unescape("".join(re.findall(r"<t[^>]*>(.*?)</t>", si, flags=re.S))))
        sheets = []
        for name, rid in re.findall(r'<sheet[^>]*name="([^"]+)"[^>]*r:id="([^"]+)"', wb)[:max_sheets]:
            target = relmap.get(rid, "")
            path = "xl/" + target.lstrip("/").replace("xl/", "", 1) if target else ""
            if path not in names:
                continue
            xml = z.read(path).decode("utf-8", "ignore")
            rows = []
            for row in re.findall(r"<row[^>]*>(.*?)</row>", xml, flags=re.S)[:max_rows]:
                cells = [""] * max_cols
                for attrs, inner in re.findall(r"<c ([^>]*?)(?:/>|>(.*?)</c>)", row, flags=re.S):
                    ref = re.search(r'r="([A-Z]+\d+)"', attrs)
                    if not ref:
                        continue
                    ci = col_index(ref.group(1))
                    if ci >= max_cols:
                        continue
                    v = re.search(r"<v>(.*?)</v>", inner or "", flags=re.S)
                    tinline = re.findall(r"<t[^>]*>(.*?)</t>", inner or "", flags=re.S)
                    val = ""
                    if 't="s"' in attrs and v:
                        try:
                            val = shared[int(v.group(1))]
                        except (ValueError, IndexError):
                            val = v.group(1)
                    elif tinline:
                        val = html.unescape("".join(tinline))
                    elif v:
                        val = html.unescape(v.group(1))
                    cells[ci] = val
                while cells and cells[-1] == "":
                    cells.pop()
                if any(cells):
                    rows.append(cells)
            sheets.append({"name": html.unescape(name), "rows": rows})
    return sheets


def falta(p):
    """True solo si el archivo de verdad no está; sin permiso no se puede saber y da False."""
    try:
        p.stat()
        return False
    except (FileNotFoundError, NotADirectoryError):
        return True
    except (OSError, ValueError):
        return False


def con_archivos(carpeta):
    """Lo mismo que el candado de la copia: ¿trae al menos un archivo, sin contar lo ignorado?"""
    try:
        for base, dirs, files in os.walk(str(carpeta)):
            dirs[:] = [d for d in dirs if not CFG.ignored(d)]
            if any(not CFG.ignored(f) for f in files):
                return True
    except OSError:
        pass
    return False


def file_payload(rel):
    p = safe_path(rel)
    if not p or not p.is_file():
        return 404, {"error": "No encontré ese archivo: se borró, se movió o su espacio está apagado.", "gone": True}
    ext = p.suffix.lower()
    url = "http://localhost:%d/%s" % (CONTENT_PORT, "/".join(urllib.parse.quote(x) for x in Path(rel.lstrip("/")).parts))
    base = {"path": rel, "url": url, "ext": ext.lstrip("."), "size": p.stat().st_size}
    partes = [x for x in rel.lstrip("/").split("/") if x]
    espacio = CFG.space(partes[1]) if len(partes) > 2 and partes[0] == "e" else None
    if espacio and espacio["modo"] == "copia" and falta(espacio["src"].joinpath(*partes[2:])) and con_archivos(espacio["src"]):
        base["original"] = False   # ya no está en la carpeta original: se ve la última copia hasta la próxima actualización
    try:
        if ext in TEXT_EXT:
            raw = p.read_bytes()[:600_000].decode("utf-8", "ignore")
            kind = "markdown" if ext == ".md" else "html" if ext in (".html", ".htm") else "text"
            return 200, {**base, "kind": kind, "text": raw, "truncated": p.stat().st_size > 600_000}
        if ext == ".docx":
            return 200, {**base, "kind": "docx", "paragraphs": docx_paragraphs(p)[:3000]}
        if ext == ".xlsx":
            return 200, {**base, "kind": "xlsx", "sheets": xlsx_sheets(p)}
        if ext in EMBED_EXT:
            return 200, {**base, "kind": "embed"}
        return 200, {**base, "kind": "binary"}
    except Exception as e:  # archivo dañado o formato raro
        return 200, {**base, "kind": "error", "error": "No pude leer el archivo: %s" % e}


# ---------------- reescaneo ----------------
def run_scan():
    r = subprocess.run([sys.executable, str(ROOT / "scan.py")], capture_output=True, text=True, timeout=1200, cwd=str(ROOT))
    reload_config()
    return r


def rescan():
    if not scan_lock.acquire(blocking=False):
        return 409, {"error": "Ya hay un escaneo en curso."}
    try:
        t0 = time.time()
        r = run_scan()
        ok = r.returncode == 0
        log = [x for x in (r.stdout.strip() or r.stderr[-600:]).splitlines() if x.strip()]
        return (200 if ok else 500), {"ok": ok, "log": log, "seconds": round(time.time() - t0, 1),
                                      "error": "" if ok else (r.stderr.strip().splitlines() or ["El escaneo falló."])[-1]}
    finally:
        scan_lock.release()


# ---------------- skills en segundo plano ----------------
def run_file(rid):
    return RUNS / (rid + ".json")


def save_run(run):
    run_file(run["id"]).write_text(json.dumps(run, ensure_ascii=False, indent=1), "utf-8")


def start_run(body):
    cb = claude_bin()
    if not cb:
        return 503, {"error": "No encontré Claude Code dentro de la app de Claude."}
    skill = (body.get("skill") or "").strip().lstrip("/")
    text = (body.get("prompt") or "").strip()
    if skill and not re.fullmatch(r"[\w:.\-]+", skill):
        return 400, {"error": "Nombre de skill inválido."}
    prompt = ("/" + skill + (" " + text if text else "")) if skill else text
    if not prompt:
        return 400, {"error": "Escribe qué quieres que haga."}
    if len(prompt) > 20000:
        return 400, {"error": "El texto es demasiado largo."}
    if len(procs) >= MAX_RUNNING:
        return 429, {"error": "Ya hay %d corridas en curso. Espera a que termine una." % MAX_RUNNING}
    model = MODELS.get(body.get("model"), MODELS["sonnet"])
    effort = body.get("effort") if body.get("effort") in EFFORTS else "medium"
    # Claude trabaja parado en el primer espacio encendido y con permiso de leer los demás.
    roots = [sp["root"] for sp in CFG.active() if exists(sp["root"])]
    if not roots:
        return 400, {"error": "No hay ningún espacio encendido con archivos. Revisa moca.config.json."}
    cwd, extra = roots[0], roots[1:]
    web = bool(body.get("web"))
    tools = READ_ONLY_TOOLS + ("," + WEB_TOOLS if web else "")
    rid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    run = {"id": rid, "skill": skill, "prompt": prompt, "model": model, "effort": effort, "web": web, "cwd": tilde(cwd),
           "status": "corriendo", "started": time.time(), "ended": None, "result": None, "cost": None, "tokens": None}
    cmd = [cb, "-p", prompt, "--output-format", "json", "--model", model, "--effort", effort,
           "--permission-mode", "default", "--allowedTools", tools]
    for d in extra:
        cmd += ["--add-dir", str(d)]
    try:
        proc = subprocess.Popen(cmd, cwd=str(cwd), env=env_with_node(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    except OSError as e:
        return 500, {"error": "No pude arrancar Claude: %s" % e}
    run["pid"] = proc.pid
    procs[rid] = proc
    save_run(run)

    def wait():
        try:
            out, err = proc.communicate(timeout=RUN_TIMEOUT)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, err = proc.communicate()
            run["status"], run["result"] = "error", "Se tardó más de 15 minutos y lo detuve."
        else:
            try:
                res = json.loads(out.strip().splitlines()[-1]) if out.strip() else {}
            except (json.JSONDecodeError, IndexError):
                res = {}
            text = res.get("result") or (err or out or "").strip()[-2000:]
            if "Not logged in" in (text or "") or ("/login" in (text or "") and res.get("is_error")):
                run["status"] = "sin sesión"
                run["result"] = "Claude no tiene sesión iniciada fuera de la app. Abre Terminal y corre una vez:\n\n\"%s\"\n\nluego escribe /login y sigue los pasos. Después vuelve a intentar." % str(ROOT / "bin" / "claude")
            elif rid in stopping or proc.returncode in (-9, -15):
                run["status"], run["result"] = "detenida", "La detuviste."
            else:
                run["status"] = "error" if res.get("is_error") or proc.returncode not in (0, None) else "terminada"
                run["result"] = text
            run["cost"] = res.get("total_cost_usd")
            u = res.get("usage") or {}
            run["tokens"] = sum(int(u.get(k) or 0) for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")) or None
            run["denied"] = len(res.get("permission_denials") or [])
        run["ended"] = time.time()
        stopping.discard(rid)
        procs.pop(rid, None)
        save_run(run)

    threading.Thread(target=wait, daemon=True).start()
    return 200, run


def list_runs():
    items = []
    for f in sorted(RUNS.glob("*.json"), reverse=True)[:40]:
        try:
            r = json.loads(f.read_text("utf-8"))
            r["result_preview"] = (r.get("result") or "")[:240]
            r.pop("result", None)
            items.append(r)
        except (json.JSONDecodeError, OSError):
            continue
    return items


def stop_run(rid):
    proc = procs.get(rid)
    if not proc:
        return 404, {"error": "Esa ejecución ya no está corriendo."}
    stopping.add(rid)
    proc.kill()
    return 200, {"ok": True}


# ---------------- servidor ----------------
MIME = {**SimpleHTTPRequestHandler.extensions_map, ".md": "text/plain; charset=utf-8",
        ".js": "text/javascript; charset=utf-8", ".json": "application/json; charset=utf-8",
        ".txt": "text/plain; charset=utf-8", ".py": "text/plain; charset=utf-8", ".csv": "text/plain; charset=utf-8"}
# Lo único que entrega el puerto del panel. Todo lo demás (código, configuración, corridas, copias) contesta 404.
PUBLIC_FILES = ("/", "/index.html", "/brain.html", "/datos/data.js")
PUBLIC_DIRS = ("/js/", "/css/", "/datos/thumbs/")


class Base(SimpleHTTPRequestHandler):
    port = PORT
    extensions_map = MIME

    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(ROOT), **kw)

    def log_message(self, fmt, *args):
        if len(args) > 1 and str(args[1]).startswith("5"):
            sys.stderr.write("[MOCA] %s\n" % (fmt % args))

    def host_ok(self):
        host, _, port = (self.headers.get("Host") or "").partition(":")
        return host in ("localhost", "127.0.0.1") and port == str(self.port)

    def norm(self):
        """Ruta pedida ya normalizada (sin '..'), igual que la resuelve el servidor de archivos."""
        return posixpath.normpath("/" + urllib.parse.unquote(urllib.parse.urlparse(self.path).path).lstrip("/"))

    def top(self):
        parts = [x for x in self.norm().split("/") if x]
        return parts[0] if parts else ""

    def list_directory(self, path):
        self.send_error(403, "Sin listado de carpetas")
        return None

    def send_json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


class ContentHandler(Base):
    """Solo sirve tus archivos: los de un espacio encendido y las memorias de Claude registradas. Sin acciones."""
    port = CONTENT_PORT

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def allowed(self):
        return self.host_ok() and self.top() in READABLE

    def translate_path(self, path):
        p = safe_path(self.norm())
        return str(p) if p and p.is_file() else str(ROOT / "__no_existe__")

    def send_head(self):
        """Igual que el normal, más carga por partes (Range): los videos necesitan esto para reproducirse y adelantarse."""
        m = re.match(r"bytes=(\d*)-(\d*)$", (self.headers.get("Range") or "").strip())
        path = self.translate_path(self.path)
        if not m or not (m.group(1) or m.group(2)) or not os.path.isfile(path):
            return super().send_head()
        size = os.path.getsize(path)
        if m.group(1) == "":
            start, end = max(0, size - int(m.group(2))), size - 1
        else:
            start, end = int(m.group(1)), min(int(m.group(2)) if m.group(2) else size - 1, size - 1)
        if start > end or start >= size:
            self.send_response(416)
            self.send_header("Content-Range", "bytes */%d" % size)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return None
        try:
            f = open(path, "rb")
        except OSError:
            self.send_error(404, "No existe")
            return None
        f.seek(start)
        self.send_response(206)
        self.send_header("Content-Type", self.guess_type(path))
        self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        self._range_left = end - start + 1
        return f

    def copyfile(self, source, outputfile):
        left = getattr(self, "_range_left", None)
        if left is None:
            return super().copyfile(source, outputfile)
        self._range_left = None
        while left > 0:
            chunk = source.read(min(65536, left))
            if not chunk:
                break
            outputfile.write(chunk)
            left -= len(chunk)

    def do_GET(self):
        if not self.allowed():
            return self.send_json(403 if not self.host_ok() else 404, {"error": "No existe."})
        return super().do_GET()

    def do_HEAD(self):
        if not self.allowed():
            return self.send_error(404, "No existe")
        return super().do_HEAD()


class Handler(Base):
    """El panel y sus acciones."""

    def end_headers(self):
        # Sin caché vieja: el navegador siempre confirma que tiene la versión actual del panel.
        if not self.path.startswith("/api/"):
            self.send_header("Cache-Control", "no-store" if self.path.startswith("/datos/data.js") else "no-cache")
        super().end_headers()

    def translate_path(self, path):
        """Los datos del escaneo y las miniaturas viven en la carpeta de datos, que puede estar en otro lado."""
        upath = self.norm()
        if upath.startswith("/datos/"):
            return str(DATOS.joinpath(*[x for x in upath.split("/")[2:] if x]))
        return super().translate_path(path)

    def public(self):
        upath = self.norm()
        return "/." not in upath and (upath in PUBLIC_FILES or upath.startswith(PUBLIC_DIRS))

    def same_site_ok(self):
        # Los navegadores mandan Sec-Fetch-Site. Solo se acepta lo que pide el propio panel o una visita directa.
        return (self.headers.get("Sec-Fetch-Site") or "none") in ("same-origin", "none")

    def origin_ok(self):
        origin = self.headers.get("Origin") or ""
        return self.headers.get("X-MOCA") == "1" and origin in ("http://localhost:%d" % PORT, "http://127.0.0.1:%d" % PORT)

    def read_body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return {}
        if n <= 0 or n > 100_000:
            return {}
        try:
            obj = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            return obj if isinstance(obj, dict) else {}
        except (ValueError, UnicodeDecodeError):
            return {}

    def guard(self):
        if not self.host_ok():
            self.send_json(403, {"error": "Solo desde esta compu."})
            return False
        if not self.same_site_ok():
            self.send_json(403, {"error": "Solo desde el panel."})
            return False
        return True

    def do_HEAD(self):
        if not self.host_ok() or not self.same_site_ok():
            return self.send_error(403, "Solo desde el panel")
        if not self.public():
            return self.send_error(404, "No existe")
        return super().do_HEAD()

    def do_GET(self):
        if not self.guard():
            return
        u = urllib.parse.urlparse(self.path)
        if self.top() in READABLE:
            host = (self.headers.get("Host") or "localhost").split(":")[0]
            self.send_response(302)
            self.send_header("Location", "http://%s:%d%s" % (host, CONTENT_PORT, self.path))
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if not u.path.startswith("/api/"):
            if not self.public():
                return self.send_json(404, {"error": "No existe."})
            if self.norm() == "/datos/data.js" and not exists(DATOS / "data.js"):   # primera vez: la página espera el escaneo
                cuerpo = b"// Aun no hay escaneo: el panel se recarga solo cuando termine.\n"
                self.send_response(200)
                self.send_header("Content-Type", "text/javascript; charset=utf-8")
                self.send_header("Content-Length", str(len(cuerpo)))
                self.end_headers()
                self.wfile.write(cuerpo)
                return
            return super().do_GET()
        q = urllib.parse.parse_qs(u.query)
        if u.path == "/api/health":
            return self.send_json(200, {"ok": True, "app": "moca", "claude": bool(claude_bin()), "node": tool("node"), "ffmpeg": tool("ffmpeg"),
                                        "espacios": [{"id": sp["id"], "nombre": sp["nombre"], "activo": sp["activo"], "existe": exists(sp["src"])} for sp in CFG.spaces],
                                        "running": len(procs), "port": PORT, "contentPort": CONTENT_PORT, "raiz": str(ROOT), "codigo": CODIGO,
                                        "escaneando": scan_lock.locked(), "generado": datos_generados(), "huella": datos_generados("huella")})
        if u.path == "/api/file":
            code, obj = file_payload((q.get("path") or [""])[0])
            return self.send_json(code, obj)
        if u.path == "/api/espacios":
            reload_config()
            return self.send_json(200, {"espacios": espacios_vivos(), "home": tilde(HOME), "mac": sys.platform == "darwin",
                                        "revisado": exists(DATOS / "espacios-revisados"),
                                        "sugeridas": [tilde(HOME / d) for d in ("Documents", "Downloads", "Desktop") if exists(HOME / d)]})
        if u.path == "/api/prefs":
            return self.send_json(200, load_prefs())
        if u.path == "/api/correo":
            return self.send_json(200, load_correo())
        if u.path == "/api/runs":
            return self.send_json(200, {"runs": list_runs()})
        m = re.fullmatch(r"/api/runs/([\w\-]+)", u.path)
        if m and run_file(m.group(1)).exists():
            try:
                return self.send_json(200, json.loads(run_file(m.group(1)).read_text("utf-8")))
            except (OSError, ValueError):
                return self.send_json(500, {"error": "No pude leer esa corrida."})
        return self.send_json(404, {"error": "No existe."})

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        if not (self.host_ok() and self.same_site_ok() and self.origin_ok()):
            return self.send_json(403, {"error": "Acción bloqueada: solo desde el panel."})
        body = self.read_body()
        if u.path == "/api/open":
            p = device_path(str(body.get("path") or ""))
            if not p:
                return self.send_json(404, {"error": "No encontré ese archivo."})
            # en un espacio en modo copia, si el original ya no está, device_path da la copia del panel:
            # solo se muestra en Finder y se avisa, porque lo que se edite ahí se borra en la siguiente actualización
            ps = [x for x in str(body.get("path") or "").lstrip("/").split("/") if x]
            esp = CFG.space(ps[1]) if len(ps) > 2 and ps[0] == "e" else None
            copia = bool(esp and esp["modo"] == "copia" and not inside(p, esp["src"]))
            reveal = copia or bool(body.get("reveal")) or p.is_dir() or p.suffix.lower() not in SAFE_OPEN_EXT
            args = [OPEN_CMD, "-R", str(p)] if reveal else [OPEN_CMD, str(p)]
            try:
                r = subprocess.run(args, capture_output=True, text=True, timeout=20)
            except (OSError, subprocess.TimeoutExpired) as e:
                return self.send_json(500, {"ok": False, "error": str(e)})
            return self.send_json(200 if r.returncode == 0 else 500,
                                  {"ok": r.returncode == 0, "revealed": reveal, "copia": copia, "path": tilde(p), "error": r.stderr.strip()})
        if u.path == "/api/rescan":
            try:
                code, obj = rescan()
            except (OSError, subprocess.TimeoutExpired) as e:
                code, obj = 500, {"ok": False, "error": "El escaneo falló: %s" % e}
            return self.send_json(code, obj)
        if u.path == "/api/prefs":
            try:
                return self.send_json(200, save_prefs(body))
            except OSError as e:
                return self.send_json(500, {"error": "No pude guardar: %s" % e})
        if u.path == "/api/espacios/elegir":
            return self.send_json(*elegir_carpeta(body))
        if u.path == "/api/espacios":
            return self.send_json(*editar_espacios(body))
        if u.path == "/api/run":
            code, obj = start_run(body)
            return self.send_json(code, obj)
        m = re.fullmatch(r"/api/runs/([\w\-]+)/stop", u.path)
        if m:
            code, obj = stop_run(m.group(1))
            return self.send_json(code, obj)
        return self.send_json(404, {"error": "No existe."})




# ---------------- tus espacios desde el panel ----------------
elegir_lock = threading.Lock()


def elegir_carpeta(body):
    """Abre el selector de carpetas de la Mac y devuelve la que elijas. En otra compu sin él, el panel pide la ruta."""
    if sys.platform != "darwin" or not shutil.which("osascript"):
        return 501, {"error": "Aquí no hay selector de carpetas: escribe o pega la ruta."}
    if not elegir_lock.acquire(blocking=False):
        return 409, {"error": "Ya hay un selector de carpetas abierto (revisa detrás del navegador)."}
    try:
        aviso = str(body.get("aviso") or "Elige la carpeta que quieres que lea MOCA").replace('"', "'")[:120]
        desde = ""
        inicio = CFG.path(body["desde"]) if body.get("desde") else None
        while inicio and not exists(inicio) and inicio != inicio.parent:
            inicio = inicio.parent
        if inicio and exists(inicio):
            desde = ' default location (POSIX file "%s")' % str(inicio).replace('"', "")
        script = ['-e', 'activate', '-e', 'POSIX path of (choose folder with prompt "%s"%s)' % (aviso, desde)]
        try:
            r = subprocess.run(["osascript"] + script, capture_output=True, text=True, timeout=600)
        except subprocess.TimeoutExpired:
            return 408, {"error": "El selector se quedó abierto demasiado tiempo."}
        if r.returncode != 0:
            return 200, {"cancelado": True}
        ruta = r.stdout.strip().rstrip("/") or "/"
        return 200, {"ruta": tilde(Path(ruta)), "nombre": Path(ruta).name}
    finally:
        elegir_lock.release()


def editar_espacios(body):
    """Agregar, quitar, encender, cambiar de carpeta o de modo un espacio. Escribe moca.config.json; el panel
    actualiza después. Quitar un espacio en modo copia manda su copia a la Papelera (es del panel, no tuya)."""
    if body.get("accion") == "listo":
        marcar_revisado()
        return 200, {"ok": True}
    sid = config.slug(body.get("id") or "")
    antes = CFG.space(sid) or next((x for x in CFG.spaces if x["id"] == sid), None)
    try:
        ok, msg, extra = config.editar_espacio(CFG, body)
    except (OSError, ValueError) as e:
        return 500, {"error": "No pude guardar la configuración: %s" % e}
    if not ok:
        return 400, {"error": msg}
    copia = antes["root"] if antes and antes["modo"] == "copia" else None
    if copia and (body.get("accion") == "quitar" or (body.get("accion") == "modo" and body.get("modo") == "directo")) and inside(copia, DATOS / "copias") and exists(copia):
        a_la_papelera(copia)
    marcar_revisado()
    reload_config()
    return 200, {"ok": True, "mensaje": msg, "espacios": espacios_vivos(), **extra}


def espacios_vivos():
    """Cómo están tus espacios ahora mismo (no en el último escaneo): para que el panel los muestre sin esperar."""
    out = []
    for x in CFG.spaces:
        out.append({"id": x["id"], "nombre": x["nombre"], "tipo": x["tipo"], "modo": x["modo"], "activo": x["activo"],
                    "ruta": tilde(x["src"]), "existe": exists(x["src"]), "copia": x["modo"] == "copia" and exists(x["root"])})
    return out


def marcar_revisado():
    try:
        DATOS.mkdir(parents=True, exist_ok=True)
        (DATOS / "espacios-revisados").write_text(time.strftime("%Y-%m-%d %H:%M") + "\n", "utf-8")
    except OSError:
        pass


def a_la_papelera(p):
    papelera = HOME / ".Trash"
    destino = papelera / ("moca-%s-%s" % (p.name, time.strftime("%Y%m%d-%H%M%S")))
    try:
        if exists(papelera):
            shutil.move(str(p), str(destino))
        else:
            shutil.rmtree(str(p))
    except OSError:
        pass


def load_correo():
    """Resumen de correo que escribe una rutina de Claude. Si no existe, el panel explica cómo conectarlo."""
    p = CFG.datos / "correo.json"
    try:
        d = json.loads(p.read_text("utf-8"))
    except OSError:
        return {"ok": False, "archivo": tilde(p)}
    except ValueError:
        return {"ok": False, "archivo": tilde(p), "motivo": "El archivo de correo tiene un error de formato."}
    if not isinstance(d, dict):
        return {"ok": False, "archivo": tilde(p), "motivo": "El archivo de correo no tiene la forma esperada."}
    d["ok"] = True
    d["archivo"] = tilde(p)
    return d


def datos_generados(campo="generado"):
    """La hora del último escaneo (o su huella), tal como viene en los datos: la página la compara con la suya para
    saber si hay algo nuevo."""
    try:
        with open(DATOS / "data.js", "r", encoding="utf-8") as f:
            m = re.search(r'"%s":\s*"([^"]+)"' % campo, f.read(4096))
        return m.group(1) if m else None
    except OSError:
        return None


# ---------- preferencias del panel (modelo por skill, skills archivadas, bandeja) ----------
PREF_KEYS = {"skills": dict, "skills_archivadas": list, "bandeja_ocultos": list}


def prefs_path():
    return CFG.datos / "preferencias.json"


def load_prefs():
    try:
        d = json.loads(prefs_path().read_text("utf-8"))
        return {k: d.get(k) if isinstance(d.get(k), t) else t() for k, t in PREF_KEYS.items()}
    except (OSError, ValueError):
        return {k: t() for k, t in PREF_KEYS.items()}


def save_prefs(body):
    cur = load_prefs()
    for k, t in PREF_KEYS.items():
        if isinstance(body.get(k), t):
            cur[k] = body[k]
    for sid, v in list(cur["skills"].items()):   # solo modelo y esfuerzo válidos
        if not isinstance(v, dict) or v.get("model") not in MODELS or v.get("effort") not in EFFORTS:
            cur["skills"].pop(sid)
    cur["skills_archivadas"] = [str(x)[:200] for x in cur["skills_archivadas"]][:500]
    cur["bandeja_ocultos"] = [str(x)[:500] for x in cur["bandeja_ocultos"]][:2000]
    p = prefs_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(cur, ensure_ascii=False, indent=1), "utf-8")
    tmp.replace(p)
    return cur

def main():
    ThreadingHTTPServer.daemon_threads = True
    ThreadingHTTPServer.request_queue_size = 128   # el panel pide decenas de miniaturas a la vez
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
        content = ThreadingHTTPServer(("127.0.0.1", CONTENT_PORT), ContentHandler)
    except OSError as e:
        sys.exit("No pude abrir los puertos %d y %d: %s" % (PORT, CONTENT_PORT, e))
    if not exists(DATOS / "data.js"):
        # primera vez: el panel abre al instante y dice "Actualizando tus datos…"; al terminar se recarga solo
        def primero():
            try:
                code, obj = rescan()
                print("Primer escaneo: %s" % ("listo en %s s" % obj.get("seconds") if obj.get("ok") else obj.get("error")), flush=True)
            except (OSError, subprocess.TimeoutExpired) as e:
                print("El primer escaneo falló: %s" % e, flush=True)
        threading.Thread(target=primero, daemon=True).start()
    threading.Thread(target=content.serve_forever, daemon=True).start()
    print("%s · MOCA en http://localhost:%d (%s)" % (time.strftime("%Y-%m-%d %H:%M:%S"), PORT, ROOT), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        for proc in list(procs.values()):
            try:
                proc.kill()
            except OSError:
                pass


if __name__ == "__main__":
    main()
