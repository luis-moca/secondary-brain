#!/usr/bin/env python3
"""Escanea los espacios encendidos en moca.config.json y genera datos/data.js para el panel.

Solo lee tus carpetas. Lo único que escribe está en la carpeta de datos del panel (datos/):
data.js, miniaturas, el mapa de memorias y, en la raíz del panel, MAYORDOMO.md.
Un espacio en modo copia además se trae a datos/copias/<id>.

Nada es fijo: las zonas de la esfera salen de las carpetas de primer nivel de cada espacio,
los colores de una paleta que alcanza para cualquier número de zonas, y los pendientes de
cualquier archivo de pendientes que exista.

Uso:  python3 scan.py
"""
import colorsys
import fnmatch
import hashlib
import html
import json
import os
import re
import subprocess
import sys
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path

import config
import thumbs
import uso
from config import exists, plain, slug, tilde

ROOT = Path(__file__).resolve().parent
HOME = Path.home()

TEXT_EXT = {".md", ".txt", ".json", ".py", ".csv", ".html", ".htm", ".js", ".css", ".yml", ".yaml", ".tsv", ".log"}
MAX_PIECES = 24            # títulos de piezas que se guardan por archivo (para la ficha)
MAX_READ = 2_000_000       # de un archivo de texto se leen como mucho 2 MB
MESES = {"ene": 1, "feb": 2, "mar": 3, "abr": 4, "may": 5, "jun": 6, "jul": 7, "ago": 8, "sep": 9, "oct": 10, "nov": 11, "dic": 12}
MESES_EN = {"jan": 1, "apr": 4, "aug": 8, "dec": 12}
MES_NOMBRES = {"enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "setiembre", "octubre",
               "noviembre", "diciembre", "january", "february", "march", "april", "june", "july", "august", "september",
               "october", "november", "december", "sept"}

# Paleta: primero colores elegidos a mano; si hay más zonas, se generan girando el tono (ángulo áureo),
# así nunca se acaba y dos zonas vecinas no se parecen.
PALETTE = ["#ff6a2b", "#3fd0ff", "#ffb547", "#4f8cff", "#2fe0c4", "#a98bff", "#ff5d8f", "#9be15d",
           "#ffd84d", "#5ee0a0", "#c77dff", "#ff9a76", "#6fb6ff", "#7ef0e0", "#f06bd6", "#58d26b"]


def color_at(i):
    if i < len(PALETTE):
        return PALETTE[i]
    k = i - len(PALETTE)
    r, g, b = colorsys.hls_to_rgb(((k * 137.508 + 20) % 360) / 360, 0.60 + 0.08 * (k % 3), 0.82)
    return "#%02x%02x%02x" % (round(r * 255), round(g * 255), round(b * 255))


# ---------------- utilidades ----------------
def strip_tags(s):
    s = re.sub(r"(?is)<(script|style).*?</\1>", " ", s)
    s = re.sub(r"<[^>]+>", " ", s)
    return html.unescape(s)


def read_text(p, limit=MAX_READ):
    try:
        with open(p, "rb") as fh:
            return fh.read(limit).decode("utf-8", "ignore")
    except OSError:
        return ""


def docx_text(p):
    try:
        with zipfile.ZipFile(p) as z:
            xml = z.read("word/document.xml").decode("utf-8", "ignore")
        out = []
        for para in re.findall(r"<w:p[ >].*?</w:p>", xml, flags=re.S):
            t = html.unescape("".join(re.findall(r"<w:t[^>]*>(.*?)</w:t>", para, flags=re.S))).strip()
            if t:
                out.append(t)
        return out
    except Exception:
        return []


def xlsx_info(p):
    """(hojas, textos para buscar, filas en total)."""
    try:
        with zipfile.ZipFile(p) as z:
            names = z.namelist()
            wb = z.read("xl/workbook.xml").decode("utf-8", "ignore")
            sheets = [html.unescape(s) for s in re.findall(r'<sheet[^>]*name="([^"]+)"', wb)]
            ss = z.read("xl/sharedStrings.xml").decode("utf-8", "ignore") if "xl/sharedStrings.xml" in names else ""
            strings = [html.unescape(s) for s in re.findall(r"<t[^>]*>(.*?)</t>", ss, flags=re.S)[:40]]
            rows = 0
            for n in names:
                if n.startswith("xl/worksheets/") and n.endswith(".xml") and z.getinfo(n).file_size < 30_000_000:
                    rows += len(re.findall(rb"<row[ >]", z.read(n)))
        return sheets, strings, rows
    except Exception:
        return [], [], 0


def pptx_slides(p):
    try:
        with zipfile.ZipFile(p) as z:
            return len([n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)])
    except Exception:
        return 0


def pdf_pages(p):
    try:
        return max(len(re.findall(rb"/Type\s*/Page[^s]", p.read_bytes())), 1)
    except OSError:
        return 1


def pieces_and_text(p, ext):
    """Devuelve (texto para buscar, títulos de piezas, [gruesas, medianas, finas]).

    Las tres cuentas son piezas REALES del archivo, de más gruesa a más fina:
    secciones, párrafos y líneas en un texto; hojas y filas en un Excel; páginas en un PDF.
    La esfera usa las finas solo cuando hay pocos archivos (ver densidad())."""
    if ext in TEXT_EXT:
        t = read_text(p)
        body = strip_tags(t) if ext in (".html", ".htm") else t
        blocks = [x.strip() for x in re.split(r"\n\s*\n", body) if x.strip()]
        lines = sum(1 for x in body.splitlines() if x.strip())
        if ext == ".md":
            heads = [h.strip()[:80] for h in re.findall(r"^#{1,4}\s+(.+)$", t, flags=re.M)]
            return t, heads, [len(heads), len(blocks), lines]
        big = [x[:70] for x in blocks if len(x) > 40]
        return body, big, [len(big), len(blocks), lines]
    if ext == ".docx":
        paras = docx_text(p)
        heads = [x for x in paras if len(x) < 90]
        labels = [x[:70] for x in (heads or paras)]
        return "\n".join(paras), labels, [len(labels), len(paras), len(paras)]
    if ext == ".xlsx":
        sheets, strings, rows = xlsx_info(p)
        return " ".join(sheets + strings), ["Hoja: " + s for s in sheets], [len(sheets), rows, rows]
    if ext == ".pptx":
        n = pptx_slides(p)
        return "", ["Lámina %d" % (i + 1) for i in range(n)], [n, n, n]
    if ext == ".pdf":
        n = pdf_pages(p)
        return "", ["Página %d" % (i + 1) for i in range(n)], [n, n, n]
    return "", [], [0, 0, 0]


def title_of(p, ext, text):
    if ext == ".md":
        m = re.search(r"^#\s+(.+)$", text, flags=re.M)
        if m:
            return m.group(1).strip()[:90]
    return re.sub(r"\s*\[[^\]]{1,12}\]\s*$", "", p.stem).strip()[:90] or p.name[:90]


def snippet(text, ext):
    t = text
    if ext == ".md":
        t = re.sub(r"^---.*?---", "", t, flags=re.S)
        t = re.sub(r"[#>*`|_]", " ", t)
    return re.sub(r"\s+", " ", t).strip()[:420]


def iso(ts):
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def legible(folder):
    """Nombre de carpeta -> texto legible: sin numeración ni etiquetas entre corchetes, con guiones como espacios."""
    s = re.sub(r"\[[^\]]*\]", " ", folder)
    s = re.sub(r"^[\s_\-]*\d+[.)\-_\s]+", "", s)
    s = re.sub(r"[_\-]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = s or folder
    return s[:1].upper() + s[1:]


def zone_label(folder):
    return legible(folder)[:26]


def frontmatter(text):
    """Encabezado YAML sencillo: clave: valor, textos de varias líneas (> y |) y claves anidadas aplanadas."""
    m = re.match(r"^---\s*\n(.*?)\n---", text, flags=re.S)
    fm = {}
    if not m:
        return fm
    lines = m.group(1).splitlines()
    i = 0
    while i < len(lines):
        mm = re.match(r"^\s*([A-Za-z_][\w\-]*):\s*(.*)$", lines[i])
        if mm:
            k, v = mm.group(1), mm.group(2).strip()
            if v in (">", "|", ">-", "|-", ">+", "|+"):
                buf, j = [], i + 1
                while j < len(lines) and (lines[j].startswith((" ", "\t")) or not lines[j].strip()):
                    buf.append(lines[j].strip())
                    j += 1
                v = " ".join(x for x in buf if x)
                i = j - 1
            fm[k] = v.strip().strip('"').strip("'")
        i += 1
    return fm


def installed_plugins(claude):
    """{plugin: carpeta instalada} según <claude>/plugins/installed_plugins.json"""
    if not claude:
        return {}
    try:
        data = json.loads((claude / "plugins" / "installed_plugins.json").read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    out = {}
    for key, installs in (data.get("plugins") or {}).items():
        if installs:
            out[key.split("@")[0]] = Path(installs[-1].get("installPath", ""))
    return out


# ---------------- espacios ----------------
def visible_items(cfg, folder):
    """Lo que hay en una carpeta sin contar lo ignorado. None si no existe o no se puede leer."""
    try:
        return [x for x in os.listdir(folder) if not cfg.ignored(x)]
    except OSError:
        return None


def inside(p, root):
    try:
        p.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def estado_copiable(cfg, folder):
    """'ok' si trae al menos un archivo que la copia traería (sin lo ignorado, en cualquier nivel); 'vacía' si no;
    'sin permiso' si no se deja leer; None si no existe."""
    try:
        if not os.path.isdir(folder):
            return None
        os.listdir(folder)
    except PermissionError:
        return "sin permiso"
    except OSError:
        return None
    negado = []
    for base, dirs, files in os.walk(str(folder), onerror=lambda e: isinstance(e, PermissionError) and negado.append(e)):
        dirs[:] = [d for d in dirs if not cfg.ignored(d)]
        if any(not cfg.ignored(f) for f in files):
            return "ok"
    return "sin permiso" if negado else "vacía"


def reparar_permisos(carpeta):
    """Con --no-perms, una carpeta que llegó ilegible se quedaría así en la copia: aquí se le devuelve la lectura.
    Solo toca la copia del panel."""
    for base, dirs, files in os.walk(str(carpeta)):
        for d in dirs:
            p = os.path.join(base, d)
            try:
                m = os.lstat(p).st_mode
                if not os.path.islink(p) and m & 0o700 != 0o700:
                    os.chmod(p, m | 0o700)
            except OSError:
                pass
        for f in files:
            p = os.path.join(base, f)
            try:
                m = os.lstat(p).st_mode
                if os.path.isfile(p) and not os.path.islink(p) and m & 0o600 != 0o600:
                    os.chmod(p, m | 0o600)
            except OSError:
                pass


def motivo_rsync(r):
    """La causa más útil de un rsync que no terminó limpio: la carpeta que no se pudo leer, si la hay."""
    lineas = [x for x in (r.stderr + "\n" + r.stdout).splitlines() if x.strip()]
    for x in lineas:
        m = re.search(r"(/[^:]+): unreadable directory", x) or re.search(r'opendir "([^"]+)" failed', x)
        if m:
            return tilde(Path(m.group(1)))
    falla = next((x for x in lineas if "rror" in x or "denied" in x), lineas[0] if lineas else "rsync terminó con %d" % r.returncode)
    return falla.replace(str(Path.home()), "~")[:200]


def sync_copies(cfg, log):
    """Los espacios en modo copia se traen a datos/copias/<id>. La copia va solo del original hacia acá: rsync lee el
    original y escribe en la copia, nunca al revés. Candado: si el original no está, no se deja leer o no trae ni un
    archivo (en ningún nivel, sin contar lo ignorado) teniendo ya una copia, se conserva la última copia y el panel lo
    avisa. Antes de reintentar una copia que no terminó limpia se revisa el candado otra vez."""
    que = {None: "no encontré", "sin permiso": "no puedo leer", "vacía": "aparece vacía"}
    for s in cfg.active():
        if s["modo"] != "copia":
            continue
        src, dest = s["src"], s["root"]
        estado, copia = estado_copiable(cfg, src), estado_copiable(cfg, dest) == "ok"
        if estado in (None, "sin permiso") or (estado == "vacía" and copia):
            msg = "“%s”: %s %s; se muestra la última copia." % (s["nombre"], que[estado], tilde(src))
            if copia:
                cfg.avisos.append(msg)
            log.append(msg if copia else "%s: no pude leer %s y no hay copia anterior." % (s["nombre"], tilde(src)))
            continue
        if inside(dest, src):
            cfg.avisos.append("“%s”: no se copia porque la copia quedaría dentro de la carpeta original (%s)." % (s["nombre"], tilde(src)))
            s["avisado"] = True
            continue
        dest.mkdir(parents=True, exist_ok=True)
        cmd = ["rsync", "-a", "--no-perms", "--delete", "--delete-excluded"]
        for pat in cfg.ignore:
            cmd += ["--exclude", pat]
        for pat in s["ignorar"]:
            cmd += ["--exclude", "/" + pat]   # con / al inicio: solo esa ruta desde la raíz del espacio
        cmd += ["--exclude", MARCA_DATOS]
        try:
            reparar_permisos(dest)
            r = subprocess.run(cmd + [str(src) + "/", str(dest) + "/"], capture_output=True, text=True, timeout=900)
            if r.returncode in (23, 24):   # algo cambió o se borró a media copia: el candado otra vez antes de reintentar
                estado = estado_copiable(cfg, src)
                if estado != "ok":
                    msg = "“%s”: %s %s; se muestra la última copia." % (s["nombre"], que[estado], tilde(src))
                    cfg.avisos.append(msg)
                    log.append(msg)
                    continue
                r = subprocess.run(cmd + [str(src) + "/", str(dest) + "/"], capture_output=True, text=True, timeout=900)
            if r.returncode in (0, 24):
                log.append("%s: copia al día" % s["nombre"])
            elif r.returncode == 23:
                msg = ("“%s”: copié lo nuevo, pero no pude leer %s. Mientras siga así, lo que borres o muevas ahí puede "
                       "seguir en el panel." % (s["nombre"], motivo_rsync(r)))
                cfg.avisos.append(msg)
                log.append(msg)
            else:
                msg = "“%s”: no pude copiar (%s); se muestra la última copia." % (s["nombre"], motivo_rsync(r))
                cfg.avisos.append(msg)
                log.append(msg)
        except (OSError, subprocess.TimeoutExpired) as e:
            msg = "“%s”: no se pudo copiar (%s); se muestra la última copia." % (s["nombre"], e)
            cfg.avisos.append(msg)
            log.append(msg)


MARCA_DATOS = ".moca-datos"   # va dentro de la carpeta de datos de cualquier panel MOCA: ningún escaneo entra ahí


def no_leer():
    """Carpetas que ningún espacio recorre aunque queden adentro: este panel y su carpeta de datos (si no, el panel se
    leería a sí mismo y a sus copias, y saldría todo repetido). Se comparan por inodo: no importan mayúsculas ni ~."""
    out = set()
    for p in (ROOT, CFG_DATOS[0]):
        try:
            st = os.stat(str(p))
            out.add((st.st_dev, st.st_ino))
        except OSError:
            pass
    return out


CFG_DATOS = [ROOT / "datos"]


def walk_space(cfg, space):
    """Archivos de un espacio, sin lo ignorado, sin seguir accesos directos a carpetas y sin entrar a ningún panel MOCA
    (este o otro que viva dentro del espacio) ni a su carpeta de datos."""
    root = space["root"]
    found = []
    fuera = no_leer()

    def entra(base, d):
        if cfg.ignored(d):
            return False
        full = os.path.join(base, d)
        rel = os.path.relpath(full, str(root)).replace(os.sep, "/")
        if cfg.ignored_rel(space, rel):
            return False
        try:
            st = os.stat(full)
        except OSError:
            return False
        if (st.st_dev, st.st_ino) in fuera or os.path.exists(os.path.join(full, MARCA_DATOS)):
            return False
        if os.path.exists(os.path.join(full, "moca.config.json")) and os.path.exists(os.path.join(full, "config.py")):
            return False   # otro panel MOCA dentro del espacio: su código y sus datos no son tus documentos
        return True
    try:
        for base, dirs, files in os.walk(str(root)):
            dirs[:] = sorted(d for d in dirs if entra(base, d))
            for f in sorted(files):
                if cfg.ignored(f):
                    continue
                if space.get("ignorar") and cfg.ignored_rel(space, os.path.relpath(os.path.join(base, f), str(root)).replace(os.sep, "/")):
                    continue
                p = Path(base) / f
                try:
                    st = p.stat()
                except OSError:
                    continue
                if p.is_file():
                    found.append((p, st))
    except OSError:
        pass
    return found


def scan_spaces(cfg, log):
    """Devuelve nodos, textos, rutas reales, zonas y el resumen de cada espacio."""
    nodes, texts, paths, fine = [], {}, {}, {}
    zone_keys, spaces_out = [], []
    for s in cfg.spaces:
        if s["tipo"] != "carpeta":
            continue
        # en modo copia, si el original no está pero hay copia, el espacio se muestra con su última copia
        info = {"id": s["id"], "nombre": s["nombre"], "ruta": tilde(s["src"]), "modo": s["modo"], "activo": s["activo"], "ignorar": s["ignorar"],
                "archivos": 0, "existe": exists(s["src"]) or (s["modo"] == "copia" and exists(s["root"])), "omitidos": 0}
        spaces_out.append(info)
        if not s["activo"]:
            continue
        if not exists(s["src"]):
            info["sugerencias"] = config.candidatos(s["src"], cfg)
        if not exists(s["root"]):
            if not s.get("avisado"):
                cfg.avisos.append("El espacio “%s” apunta a %s, que no existe o no se puede leer.%s" % (
                    s["nombre"], tilde(s["src"]), " ¿La moviste? Encontré una carpeta igual en %s: cámbiala en Tus espacios." % info["sugerencias"][0]
                    if info.get("sugerencias") else " Si la moviste, elige dónde quedó en Tus espacios."))
            continue
        found = walk_space(cfg, s)
        if len(found) > cfg.max_files:
            info["omitidos"] = len(found) - cfg.max_files
            found = sorted(found, key=lambda x: x[1].st_mtime, reverse=True)[:cfg.max_files]
            found.sort(key=lambda x: str(x[0]))
            cfg.avisos.append("“%s” tiene más de %d archivos: se muestran los %d más recientes." % (s["nombre"], cfg.max_files, cfg.max_files))
        for p, st in found:
            rel = p.relative_to(s["root"]).as_posix()
            parts = rel.split("/")
            ext = p.suffix.lower()
            text, pieces, counts = pieces_and_text(p, ext)
            top = parts[0] if len(parts) > 1 else ""
            zkey = s["id"] + "/" + top
            if zkey not in zone_keys:
                zone_keys.append(zkey)
            orig = s["src"] / rel
            node = {
                "id": "v%d" % len(nodes), "path": s["nombre"] + "/" + rel, "href": "e/%s/%s" % (s["id"], rel),
                "ruta": tilde(orig if s["modo"] == "copia" else p), "title": title_of(p, ext, text),
                "ext": ext.lstrip(".") or "file", "cat": zkey, "space": s["id"],
                "folder": "/".join([s["nombre"]] + parts[:-1]), "sub": parts[1:-1],
                "size": st.st_size, "mtime": iso(st.st_mtime), "words": len(re.findall(r"\w+", text)),
                "snippet": snippet(text, ext), "pieces": pieces[:MAX_PIECES], "nPieces": counts[0],
            }
            nodes.append(node)
            texts[node["id"]] = text
            paths[node["id"]] = p
            fine[node["id"]] = counts
            info["archivos"] += 1
        log.append("%s: %d archivos" % (s["nombre"], info["archivos"]))
    return nodes, texts, paths, fine, zone_keys, spaces_out


def build_zones(cfg, nodes, zone_keys):
    """Una zona por carpeta de primer nivel de cada espacio (más una por los archivos sueltos en su raíz).
    El color de cada zona se recuerda en datos/zonas.json para que no cambie cuando agregas carpetas."""
    names = {s["id"]: s["nombre"] for s in cfg.spaces}
    order = {s["id"]: i for i, s in enumerate(cfg.spaces)}
    counts = {}
    for n in nodes:
        counts[n["cat"]] = counts.get(n["cat"], 0) + 1
    # dentro de cada espacio: carpetas en orden alfabético y los archivos sueltos al final
    # las zonas con nombre fijo en la configuración (sección zonas) van primero y en ese orden
    fijas = {k: i for i, k in enumerate(cfg.zonas)}
    keys = sorted(zone_keys, key=lambda k: (order[k.split("/", 1)[0]], fijas.get(k, len(fijas)), k.split("/", 1)[1] == "",
                                            plain(k.split("/", 1)[1])))
    store = cfg.datos / "zonas.json"
    try:
        saved = json.loads(store.read_text("utf-8"))
        saved = {k: int(v) for k, v in saved.items()} if isinstance(saved, dict) else {}
    except (OSError, ValueError, TypeError):
        saved = {}
    used = set(saved.values())
    nxt = 0
    for k in keys:
        if k not in saved:
            while nxt in used:
                nxt += 1
            saved[k] = nxt
            used.add(nxt)
    try:
        store.write_text(json.dumps(saved, ensure_ascii=False, indent=1), "utf-8")
    except OSError:
        pass
    zones = []
    for k in keys:
        sid, top = k.split("/", 1)
        fijo = cfg.zonas.get(k) or {}
        color = str(fijo.get("color") or "")
        zones.append({"key": k, "label": str(fijo.get("nombre") or "")[:34] or (zone_label(top) if top else zone_label(names[sid])),
                      "carpeta": top, "space": sid, "spaceName": names[sid], "fijo": bool(fijo.get("nombre")),
                      "color": color if re.fullmatch(r"#[0-9a-fA-F]{6}", color) else color_at(saved[k]), "n": counts.get(k, 0)})
    # dos zonas con el mismo nombre en espacios distintos: se les antepone el espacio
    seen = {}
    for z in zones:
        seen.setdefault(z["label"], []).append(z)
    for label, group in seen.items():
        if len(group) > 1:
            for z in group:
                if z["carpeta"] and not z["fijo"]:
                    z["label"] = (zone_label(z["spaceName"]) + " · " + label)[:34]
    return zones


# ---------------- memoria, skills y rutinas de Claude ----------------
def scan_memory(cfg):
    """Memoria de Claude: CLAUDE.md y notas sueltas, memorias por proyecto, tus skills, las de plugins y tus rutinas.
    No se copia nada: el panel las lee donde están. datos/memoria.json guarda qué nombre corresponde a qué archivo."""
    claude = cfg.claude_dir()
    out, index, origin, fine = [], {}, {}, {}
    if not claude:
        return out, index, fine
    if not exists(claude):
        cfg.avisos.append("Aún no encuentro Claude en esta compu (%s): la memoria y el uso de tokens aparecen en cuanto uses Claude Code." % tilde(claude))
        return out, index, fine
    space = next(iter(cfg.active("claude")))
    cands = []  # (ruta, origen, nombre corto, tipo, título forzado, clave)
    for p in sorted(claude.glob("*.md")):
        cands.append((p, "Global", p.name, "contexto", None, None))
    for folder in space["carpetas"]:
        for p in sorted((claude / folder).glob("*.md")):
            cands.append((p, folder.capitalize(), "%s-%s" % (slug(folder), p.name), "contexto", None, None))
    for d in sorted((claude / "projects").glob("*/memory")):
        proj = d.parent.name
        label = "Sesión temporal" if "scratch" in proj else re.sub(r"^-Users-[^-]+-(Documents-|Desktop-)?", "", proj).replace("-", " ")
        for p in sorted(d.glob("*.md")):
            if p.name != "MEMORY.md":
                cands.append((p, label, "%s-%s" % (slug(label)[:40], p.name), "memoria", None, None))
    for p in sorted((claude / "skills").glob("*/SKILL.md")):
        n = p.parent.name
        cands.append((p, "Skill tuya", "skill-%s.md" % n, "skill", "/" + n, ("skill", n)))
    for plugin, path in sorted(installed_plugins(claude).items()):
        for p in sorted(path.glob("skills/*/SKILL.md")):
            n = p.parent.name
            cands.append((p, "Plugin " + plugin, "plugin-%s-%s.md" % (plugin, n), "skill", "/%s:%s" % (plugin, n), ("skill", "%s:%s" % (plugin, n))))
    for p in sorted((claude / "scheduled-tasks").glob("*/SKILL.md")):
        n = p.parent.name
        cands.append((p, "Rutina", "rutina-%s.md" % n, "rutina", None, ("rutina", n)))

    seen = set()
    for p, origen, snap, tipo, forced, key in cands:
        snap = re.sub(r"[^\w.\-]+", "-", snap)
        if not exists(p) or snap in seen:
            continue
        seen.add(snap)
        t = read_text(p)
        origin[snap] = str(p)
        fm = frontmatter(t)
        st = p.stat()
        heads = [h[:70] for h in re.findall(r"^#{1,3}\s+(.+)$", t, flags=re.M)]
        blocks = [x for x in re.split(r"\n\s*\n", t) if x.strip()]
        node = {
            "id": "m%d" % len(out), "path": tilde(p), "href": "m/" + snap, "ruta": tilde(p),
            "title": forced or fm.get("name") or p.stem, "desc": fm.get("description", "")[:400],
            "tipo": fm.get("type") or tipo, "origen": origen, "ext": "md", "cat": "memoria", "folder": "", "sub": [],
            "mtime": iso(st.st_mtime), "size": st.st_size, "words": len(re.findall(r"\w+", t)),
            "snippet": snippet(t, ".md"), "pieces": heads[:MAX_PIECES], "nPieces": len(heads),
        }
        out.append(node)
        fine[node["id"]] = [len(heads), len(blocks), sum(1 for x in t.splitlines() if x.strip())]
        if key:
            index[key] = node
    cfg.datos.mkdir(parents=True, exist_ok=True)
    (cfg.datos / "memoria.json").write_text(json.dumps(origin, ensure_ascii=False, indent=1), "utf-8")
    return out, index, fine


def scan_routines(cfg, cat, index, usage):
    claude = cfg.claude_dir()
    items = [dict(r) for r in (cat.get("rutinas") or {}).get("items", [])]
    known = {r["id"] for r in items}
    for (kind, name), node in index.items():
        if kind == "rutina" and name not in known:
            items.append({"id": name, "nombre": node["title"], "activa": False, "sinHorario": True, "icono": "alarm-clock"})
    used = (usage or {}).get("rutinas") or {}
    for r in items:
        node = index.get(("rutina", r["id"]))
        r["path"] = tilde(claude / "scheduled-tasks" / r["id"] / "SKILL.md") if claude else ""
        if node:
            r["nodo"] = node["id"]
            r["desc"] = node["desc"]
        u = used.get(r["id"])
        if u:
            r["uso"] = u
            if u.get("ultima") and (not r.get("ultima") or u["ultima"] > r["ultima"]):
                r["ultima"] = u["ultima"]
    historicas = [{"id": k, **{x: v[x] for x in ("corridas", "tokens", "costo", "ultima")}} for k, v in used.items() if k not in {r["id"] for r in items}]
    return items, historicas


def scan_skills(cat, index, usage):
    notas = cat.get("skills_notas") or {}
    items = [dict(s) for s in (cat.get("skills") or {}).get("items", [])]
    known = {s["id"] for s in items}
    for (kind, name), node in sorted(index.items()):
        if kind != "skill" or name in known:
            continue
        plugin = name.split(":")[0] if ":" in name else None
        items.append({"id": name, "grupo": ("Plugin " + plugin) if plugin else "Tuyas",
                      "desc": (node["desc"] or "Sin descripción")[:170], "icono": "puzzle" if plugin else "sparkles"})
        known.add(name)
    used = dict((usage or {}).get("skills") or {})
    for s in items:
        node = index.get(("skill", s["id"]))
        if node:
            s["nodo"] = node["id"]
        if s["id"] in notas:
            s.update(notas[s["id"]])
        u = used.pop(s["id"], None)
        if u:
            s["uso"] = u
    for name, u in sorted(used.items(), key=lambda kv: -kv[1]["usos"]):
        items.append({"id": name, "grupo": "Vistas en tus sesiones", "desc": "La usó Claude en tus sesiones; no está en el catálogo del panel.",
                      "icono": "history", "run": False, "uso": u})
    return items


def scan_apps(cat, usage):
    used = (usage or {}).get("apps") or {}
    items = [dict(a) for a in (cat.get("apps") or {}).get("items", [])]
    for a in items:
        calls, last, por_dia = 0, None, {}
        for server in a.get("mcp") or []:
            u = used.get(server)
            if u:
                calls += u["llamadas"]
                if u["ultima"] and (not last or u["ultima"] > last):
                    last = u["ultima"]
                for d, n in (u.get("porDia") or {}).items():
                    por_dia[d] = por_dia.get(d, 0) + n
        if a.get("mcp"):
            a["llamadas"], a["ultimaLlamada"] = calls, last
            a["porDia"] = por_dia
    return items


# ---------------- conexiones entre archivos ----------------
def build_links(cfg, nodes, texts, memory):
    """Conexiones reales: un archivo menciona a otro por nombre, o menciona a una persona
    (un archivo dentro de una carpeta de personas, según la configuración)."""
    by_base = {}
    for n in nodes:
        name = n["path"].rsplit("/", 1)[-1]
        by_base.setdefault(name.lower(), []).append(n["id"])
        by_base.setdefault(Path(name).stem.lower(), []).append(n["id"])
    people = {}
    for n in nodes:
        dirs = {plain(x) for x in n["folder"].split("/")}
        stem = Path(n["path"].rsplit("/", 1)[-1]).stem
        if dirs & cfg.people_dirs and not plain(stem).startswith(("leeme", "readme", "indice", "index")):
            first = re.split(r"[-_ .]", stem)[0]
            if len(first) >= 4:
                people[first.capitalize()] = n["id"]
    # Salta directo a cada ".md", ".pdf"… y mira hacia atrás hasta 120 letras: no recorre el texto letra por letra.
    ext_re = re.compile(r"\.(?:md|html|docx|xlsx|pptx|pdf|txt|json|csv)\b", re.I)
    tail_re = re.compile(r"[\w\-. áéíóúñÁÉÍÓÚÑ()\[\]]{1,120}$")
    people_re = re.compile(r"\b(%s)\b" % "|".join(re.escape(x) for x in sorted(people, key=len, reverse=True))) if people else None
    links = set()
    alltexts = dict(texts)
    for m in memory:
        alltexts[m["id"]] = m["snippet"] + " " + m.get("desc", "")
    for nid, text in alltexts.items():
        if not text:
            continue
        body = text[:200000]
        for m in ext_re.finditer(body):
            tail = tail_re.search(body[max(0, m.start() - 120):m.start()])
            if not tail:
                continue
            # "ver plan-2027.md": el nombre puede venir pegado a palabras sueltas; se prueba quitándolas de una en una
            words = (tail.group(0) + m.group(0)).split(" ")
            for i in range(len(words)):
                hit = by_base.get(Path(" ".join(words[i:]).strip(" `'\"()[]")).name.lower())
                if hit:
                    for tid in hit:
                        if tid != nid:
                            links.add(tuple(sorted((nid, tid))))
                    break
        if people_re:
            for name in set(people_re.findall(text)):
                if people[name] != nid:
                    links.add(tuple(sorted((nid, people[name]))))
    return [list(l) for l in sorted(links)]


# ---------------- artifacts y accesos de micro apps ----------------
PAGE_EXT = {"html", "htm"}
VIDEO_EXT = {"mp4", "mov"}
DOC_EXT = {"docx", "xlsx", "pdf", "pptx", "md", "png", "jpg"}
INDEX = ("index.html", "index.htm")


class Bandeja:
    """Qué archivo entra a la bandeja de artifacts. Las listas salen de la sección artifacts de la configuración.

    - Material o código fuente (carpetas fuente): nada de adentro cuenta.
    - Proyecto de video (carpeta con una de las marcas): sus páginas son código; cuentan solo sus videos dentro de
      una carpeta de salidas, con el nombre del proyecto.
    - Sitio (carpeta con index.html): un solo artifact, su index.html; sus otras páginas no cuentan aparte y las
      carpetas fuente_de_sitio de adentro son material.
    """

    def __init__(self, cfg):
        self.cfg = cfg
        self._video, self._site = {}, {}

    def _match(self, name, patterns):
        n = plain(name)
        return any(fnmatch.fnmatchcase(n, p) for p in patterns)

    def is_video(self, folder):
        if folder not in self._video:
            self._video[folder] = any(exists(folder / m) for m in self.cfg.video_marks)
        return self._video[folder]

    def is_site(self, folder):
        if folder not in self._site:
            self._site[folder] = any(exists(folder / i) for i in INDEX)
        return self._site[folder]

    def role(self, root, rel):
        """("suelto", None), ("sitio", carpeta del sitio), ("video", carpeta del proyecto) o None si no cuenta."""
        parts = rel.split("/")
        dirs, name = parts[:-1], parts[-1]
        if any(self._match(d, self.cfg.src_dirs) for d in dirs):
            return None
        chain = [root]
        for d in dirs:
            chain.append(chain[-1] / d)
        ext = Path(name).suffix.lower().lstrip(".")
        projects = [k for k, f in enumerate(chain) if self.is_video(f)]
        if projects:
            k = projects[-1]   # el proyecto más cercano al archivo
            if ext in VIDEO_EXT and any(plain(d) in self.cfg.video_out for d in dirs[k:]):
                return ("video", chain[k])
            return None
        sites = [k for k, f in enumerate(chain) if self.is_site(f)]
        if sites:
            k = sites[0]       # el sitio más de afuera: sus subcarpetas son páginas del mismo sitio
            if ext in PAGE_EXT:
                return ("sitio", chain[k]) if k == len(dirs) and name.lower() in INDEX else None
            if any(self._match(d, self.cfg.site_src_dirs) for d in dirs[k:]):
                return None
        return ("suelto", None)


def page_title(p):
    m = re.search(r"<title[^>]*>(.*?)</title>", read_text(p, 6000), flags=re.S | re.I)
    return html.unescape(re.sub(r"\s+", " ", m.group(1)).strip())[:90] if m and m.group(1).strip() else ""


def sin_repetidos(items):
    """Mismo título y mismo tipo: queda el más nuevo."""
    best = {}
    for a in items:
        k = (re.sub(r"\s+", " ", plain(a["titulo"])).strip(), a["tipo"])
        if k not in best or a["fecha"] > best[k]["fecha"]:
            best[k] = a
    return list(best.values())


def scan_artifacts(cfg, cat, nodes, paths):
    """Bandeja de lo terminado: páginas y sitios, videos terminados, documentos dentro de carpetas de entregables
    y lo publicado en claude.ai (esa lista vive en catalogo.json). Reglas en la clase Bandeja."""
    names = {s["id"]: s["nombre"] for s in cfg.spaces}
    roots = {s["id"]: s["root"] for s in cfg.spaces}
    rules = Bandeja(cfg)
    items = []
    for n in nodes:
        ext = n["ext"]
        dirs = {plain(x) for x in n["folder"].split("/")}
        if not (ext in PAGE_EXT or ext in VIDEO_EXT or (ext in DOC_EXT and dirs & cfg.art_dirs)):
            continue
        p = paths[n["id"]]
        role = rules.role(roots[n["space"]], p.relative_to(roots[n["space"]]).as_posix())
        if not role:
            continue
        how, folder = role
        # nombre legible de una carpeta; la raíz de un espacio en modo copia se llama como el espacio, no como su copia
        fname = lambda f: names[n["space"]] if f == roots[n["space"]] else legible(f.name)[:90]
        a = {"titulo": n["title"], "tipo": ext, "fecha": n["mtime"], "href": n["href"], "node": n["id"],
             "origen": names[n["space"]], "ruta": n["ruta"], "viejo": bool(dirs & cfg.old_dirs)}
        if ext in PAGE_EXT:
            a["titulo"] = page_title(p) or (fname(folder) if how == "sitio" else n["title"])
            a["sub"] = n["folder"].rsplit("/", 1)[-1]
        elif ext in VIDEO_EXT:
            if how == "video":
                a["titulo"] = fname(folder)
            a["sub"] = "%.1f MB" % (n["size"] / 1e6)
        if plain(a["titulo"]) in ("index", "index.html", "index.htm"):
            a["titulo"] = fname(p.parent)
        items.append(a)
    for a in (cat.get("artifacts_claude") or {}).get("items", []):
        if a.get("titulo") and a.get("url"):
            items.append({"titulo": a["titulo"], "tipo": "claude", "fecha": str(a.get("fecha") or "1970-01-01") + "T12:00:00Z", "url": a["url"], "origen": "claude.ai"})
    items = sin_repetidos(items)
    items.sort(key=lambda x: x["fecha"], reverse=True)
    return items


def scan_microapps(cfg, cat, nodes):
    """Micro apps que agregaste a mano en catalogo.json: una dirección web o un archivo dentro de un espacio encendido."""
    by_ruta = {n["ruta"]: n for n in nodes}
    out = []
    for it in (cat.get("microapps_externas") or {}).get("items", []):
        it = dict(it)
        if it.get("ruta"):
            n = by_ruta.get(tilde(cfg.path(it["ruta"])))
            if not n:
                continue
            it["node"] = n["id"]
        if it.get("url") or it.get("node"):
            out.append(it)
    return out


def scan_thumbs(cfg, nodes, paths, artifacts):
    """Miniaturas reales (capturas de páginas, primeras hojas de documentos, imágenes y cuadros de video)."""
    items = [(n["href"], paths[n["id"]], n["ext"]) for n in nodes]
    try:
        mapping, info = thumbs.build(cfg, items)
    except Exception as e:  # sin miniaturas el panel sigue funcionando
        return {"error": str(e), "total": 0}
    for n in nodes:
        if n["href"] in mapping:
            n["thumb"] = mapping[n["href"]]
    for a in artifacts:
        if a.get("href") in mapping:
            a["thumb"] = mapping[a["href"]]
    return info


# ---------------- pendientes ----------------
def parse_fecha(texto, hoy):
    t = plain(texto)
    m = re.search(r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b", t)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            return None
    mes = dia = None
    for m in re.finditer(r"\b(\d{1,2})\s*(?:de\s+)?([a-z]{3,10})\b", t):
        w = m.group(2)
        if (len(w) == 3 or w in MES_NOMBRES) and (w[:3] in MESES or w[:3] in MESES_EN):
            dia, mes = int(m.group(1)), (MESES.get(w[:3]) or MESES_EN.get(w[:3]))
            break
    if not mes:
        m = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", t)
        if m:
            dia, mes = int(m.group(1)), int(m.group(2))
            if m.group(3):
                y = int(m.group(3))
                try:
                    return date(y + 2000 if y < 100 else y, mes, dia).isoformat()
                except ValueError:
                    return None
    if not mes:
        return None
    year = hoy.year + (1 if mes < hoy.month - 6 else 0)
    try:
        return date(year, mes, dia).isoformat()
    except ValueError:
        return None


def clean_md(s):
    s = re.sub(r"`([^`]*)`", r"\1", s)
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s)
    return re.sub(r"\*\*([^*]*)\*\*", r"\1", s).strip()


def parse_tasks(text, cfg, hoy):
    """Pendientes de un Markdown: casillas sin marcar (- [ ] ...) y filas de tablas con una columna de qué."""
    pc = cfg.pend
    cols = {k: {plain(x) for x in v} for k, v in (pc.get("columnas") or {}).items()}
    secs = [plain(x) for x in pc.get("secciones") or []]
    done = [plain(x) for x in pc.get("hecho") or [] if plain(x).strip()]
    done_raw = [str(x) for x in pc.get("hecho") or [] if not plain(x).strip()]      # marcas que no son letras, como ✅
    lines = text.splitlines()
    is_sec = lambda h: any(s in plain(h) for s in secs)
    any_sec = any(is_sec(m.group(1)) for m in (re.match(r"^#{1,6}\s+(.*)$", l) for l in lines) if m)
    tareas, section, in_sec, header, fence = [], "", False, None, False
    pick = lambda row, kind: next((clean_md(v) for k, v in row.items() if k in cols.get(kind, ())), "")
    for line in lines:
        if line.strip().startswith("```"):
            fence = not fence
            continue
        if fence:
            continue
        h = re.match(r"^#{1,6}\s+(.*)$", line)
        if h:
            section, in_sec, header = clean_md(h.group(1)), is_sec(h.group(1)), None
            continue
        m = re.match(r"^\s*[-*+]\s+\[( |x|X)\]\s+(.+)$", line)
        if m:
            if m.group(1) != " ":
                continue
            raw = clean_md(m.group(2))
            quien = ", ".join(re.findall(r"(?<!\w)@([\w\-áéíóúñÁÉÍÓÚÑ]+)", raw))
            que = re.sub(r"\s{2,}", " ", re.sub(r"(?<!\w)@[\w\-áéíóúñÁÉÍÓÚÑ]+", "", raw)).strip(" ·-—")
            fecha = parse_fecha(raw, hoy)
            tareas.append({"que": que, "cuando": "", "quien": quien, "fecha": fecha, "recurrente": bool(re.search(r"\bcada\s", plain(raw))),
                           "mio": cfg.is_mine(quien), "seccion": section})
            continue
        if not line.strip().startswith("|"):
            if line.strip():
                header = None
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
            continue
        if header is None:
            header = [plain(clean_md(c)) for c in cells]
            continue
        if any_sec and not in_sec:
            continue
        row = dict(zip(header, cells))
        que = pick(row, "que")
        if not que:
            continue
        estado_raw = pick(row, "estado")
        estado = plain(estado_raw)
        if estado_raw and (any(d in estado for d in done) or any(d in estado_raw for d in done_raw)):
            continue
        cuando, quien = pick(row, "cuando"), pick(row, "quien")
        tareas.append({"que": que, "cuando": cuando, "quien": quien, "fecha": parse_fecha(cuando, hoy) if cuando else None,
                       "recurrente": bool(re.search(r"\bcada\s", plain(cuando))), "mio": cfg.is_mine(quien), "seccion": section})
    return tareas


def scan_pendientes(cfg, nodes, paths):
    """Junta los pendientes de todos los archivos de pendientes que existan en los espacios encendidos."""
    pats = [str(p).lower() for p in cfg.pend.get("archivos") or []]
    tareas, fuentes, hoy = [], [], date.today()
    for n in nodes:
        name = n["path"].rsplit("/", 1)[-1].lower()
        if n["ext"] != "md" or not any(fnmatch.fnmatchcase(name, p) for p in pats):
            continue
        found = parse_tasks(read_text(paths[n["id"]]), cfg, hoy)
        for t in found:
            t["nodo"], t["fuente"] = n["id"], n["path"]
        fuentes.append({"path": n["path"], "nodo": n["id"], "n": len(found), "mtime": n["mtime"]})
        tareas += found
    return {"tareas": tareas, "fuentes": fuentes, "patrones": cfg.pend.get("archivos") or [],
            "actualizado": max((f["mtime"] for f in fuentes), default=None)}


def claude_logged_in():
    try:
        r = subprocess.run([str(ROOT / "bin" / "claude"), "auth", "status"], capture_output=True, text=True, timeout=10)
        return bool(json.loads(r.stdout).get("loggedIn"))
    except Exception:
        return False


def scan_sistema(cfg, cat, nodes, spaces):
    """Lista de lo que falta para el modo mayordomo. Lo que se puede comprobar en la compu se comprueba aquí."""
    nb = cfg.node_bin
    propios = [n for n in nodes if not plain(Path(n["path"]).stem).startswith(("leeme", "readme", "pendientes"))]
    checks = {
        "node_ffmpeg": bool(nb) and exists(nb / "node") and exists(nb / "ffmpeg"),
        "server": exists(ROOT / "server.py"),
        "claude_login": claude_logged_in(),
        "zshrc": bool(nb) and tilde(nb).lstrip("~/") in read_text(HOME / ".zshrc") + read_text(HOME / ".zprofile"),
        "hyperframes": "hyperframes" in installed_plugins(cfg.claude_dir()),
        "dueno": bool(str(cfg.owner.get("nombre") or "").strip() and str(cfg.owner.get("rol") or "").strip()),
        "primer_documento": bool(propios),
        "espacios_encendidos": bool(spaces) and all(s["activo"] for s in spaces),
    }
    items = [dict(i) for i in (cat.get("pendientes") or {}).get("items", [])]
    for it in items:
        d = it.pop("detecta", None)
        if d in checks:
            it["auto"] = True
            if checks[d]:
                it["estado"] = "hecho"
            elif it["estado"] == "hecho":
                it["estado"] = "pendiente"
    return items


def write_mayordomo_md(sistema):
    orden = ["hecho", "pendiente", "listo para crear", "bloqueado", "por decidir"]
    hechos = sum(1 for i in sistema if i["estado"] == "hecho")
    out = ["# Pendientes para el modo mayordomo", "",
           "Lo que falta para que MOCA esté conectado y automatizado, y tú solo apruebes.",
           "Este archivo se genera solo en cada escaneo. La fuente es `catalogo.json`, sección `pendientes`.", "",
           "**Avance: %d de %d listos.** Actualizado: %s." % (hechos, len(sistema), datetime.now().strftime("%d/%m/%Y %H:%M")), ""]
    areas = []
    for it in sistema:
        if it["area"] not in areas:
            areas.append(it["area"])
    for area in areas:
        out += ["## " + area, "", "| Estado | Qué | Quién | Cómo | Qué desbloquea |", "|---|---|---|---|---|"]
        for it in sorted((i for i in sistema if i["area"] == area), key=lambda i: orden.index(i["estado"]) if i["estado"] in orden else 9):
            out.append("| %s | %s | %s | %s | %s |" % (it["estado"].capitalize(), it["titulo"], it.get("quien", ""),
                                                      (it.get("como") or "").replace("|", "/"), it.get("desbloquea", "")))
        out.append("")
    try:
        (ROOT / "MAYORDOMO.md").write_text("\n".join(out), "utf-8")
    except OSError:
        pass


# ---------------- densidad de la esfera ----------------
def fit_cap(values, room):
    """El tope K más grande tal que la suma de min(valor, K) no pase de room."""
    lo, hi = 0, max(values, default=0)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if sum(min(v, mid) for v in values) <= room:
            lo = mid
        else:
            hi = mid - 1
    return lo


def densidad(items, fine, budget):
    """Reparte los puntos chicos de la esfera entre los archivos. Pone n['pts'] y devuelve el resumen.

    - Muchos archivos: como siempre, hasta 24 secciones por archivo (y si aun así se pasa del doble
      del objetivo, se recorta parejo).
    - Pocos archivos: se baja a piezas reales más finas, primero párrafos y luego líneas, hasta llegar al objetivo.
    - Si ni con todas las líneas alcanza, lo que falta es relleno decorativo: no es dato y el panel lo dice."""
    n = len(items)
    for it in items:
        it["pts"] = 0
    room = budget - n
    if n == 0 or room <= 0:
        return {"objetivo": budget, "archivos": n, "piezas": 0, "relleno": max(0, room), "nivel": "sin archivos" if n == 0 else "solo archivos"}
    base = [min(fine[it["id"]][0], MAX_PIECES) for it in items]
    nivel = "secciones"
    if sum(base) >= room:
        top = budget * 2 - n
        if sum(base) > top:
            k = fit_cap(base, top)
            base = [min(b, k) for b in base]
    else:
        for level, name in ((1, "párrafos"), (2, "líneas")):
            want = [max(b, fine[it["id"]][level]) for b, it in zip(base, items)]
            nivel = name
            if sum(want) >= room:
                extra = [w - b for w, b in zip(want, base)]
                k = fit_cap(extra, room - sum(base))
                base = [b + min(e, k) for b, e in zip(base, extra)]
                left = room - sum(base)
                for i, w in enumerate(want):       # el sobrante se reparte de uno en uno
                    if left <= 0:
                        break
                    if base[i] < w:
                        base[i] += 1
                        left -= 1
                break
            base = want
    for it, b in zip(items, base):
        it["pts"] = b
    return {"objetivo": budget, "archivos": n, "piezas": sum(base), "relleno": max(0, room - sum(base)), "nivel": nivel}


# ---------------- principal ----------------
def main():
    cfg = config.load()
    cfg.datos.mkdir(parents=True, exist_ok=True)
    CFG_DATOS[0] = cfg.datos
    try:
        (cfg.datos / MARCA_DATOS).write_text("Datos de un panel MOCA: ningún escaneo entra aquí.\n", "utf-8")
    except OSError:
        pass
    try:
        cat = json.loads(cfg.catalogo.read_text("utf-8"))
    except (OSError, ValueError) as e:
        cfg.avisos.append("No pude leer el catálogo (%s): rutinas, apps y skills salen vacías." % e)
        cat = {}
    log = []
    sync_copies(cfg, log)
    claude = cfg.claude_dir()
    if claude:
        try:
            usage = uso.scan_usage(claude / "projects", cfg.datos / "cache" / "uso.json")
        except Exception as e:  # el panel debe abrir aunque falle la medición
            usage = {"ok": False, "motivo": "No pude medir el uso: %s" % e}
    else:
        usage = {"ok": False, "motivo": "El espacio de Claude está apagado en la configuración"}
    nodes, texts, paths, fine, zone_keys, spaces = scan_spaces(cfg, log)
    zones = build_zones(cfg, nodes, zone_keys)
    memory, index, mfine = scan_memory(cfg)
    routines, historicas = scan_routines(cfg, cat, index, usage)
    skills = scan_skills(cat, index, usage)
    apps = scan_apps(cat, usage)
    links = build_links(cfg, nodes, texts, memory)
    deg = {}
    for a, b in links:
        deg[a] = deg.get(a, 0) + 1
        deg[b] = deg.get(b, 0) + 1
    for n in nodes + memory:
        n["deg"] = deg.get(n["id"], 0)
    folders = {}
    for n in nodes:
        folders[n["folder"]] = folders.get(n["folder"], 0) + 1
    artifacts = scan_artifacts(cfg, cat, nodes, paths)
    thumb_info = scan_thumbs(cfg, nodes, paths, artifacts)
    micro = scan_microapps(cfg, cat, nodes)
    pend = scan_pendientes(cfg, nodes, paths)
    pend["sistema"] = scan_sistema(cfg, cat, nodes, spaces)
    write_mayordomo_md(pend["sistema"])
    if usage.get("ok"):
        usage = {k: v for k, v in usage.items() if k not in ("skills", "apps")}
        usage["rutinasHistoricas"] = historicas
        usage.pop("rutinas", None)

    core_budget = round(cfg.target * 0.12)
    dens = {"esfera": densidad(nodes, fine, cfg.target - core_budget), "nucleo": densidad(memory, mfine, core_budget),
            "mapa": cfg.map_target}
    owner = {"nombre": str(cfg.owner.get("nombre") or ""), "rol": str(cfg.owner.get("rol") or ""),
             "marca": str(cfg.owner.get("marca") or "MOCA"), "alias": [str(a) for a in (cfg.owner.get("alias") or [])]}
    agenda = cat.get("agenda") or {}
    data = {
        "generado": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "owner": owner, "spaces": spaces, "zones": zones, "folders": folders,
        "nodes": nodes, "memory": memory, "links": links, "densidad": dens, "avisos": cfg.avisos,
        "memoriaActiva": bool(claude), "routines": routines, "skills": skills, "apps": apps,
        "agenda": agenda.get("items", []), "agendaFuente": agenda.get("_fuente", ""),
        "microExt": micro, "artifacts": artifacts, "pendientes": pend, "usage": usage,
        "puertos": {"panel": cfg.port, "archivos": cfg.content_port}, "panel": tilde(ROOT),
        "primeraVez": not exists(cfg.datos / "espacios-revisados"),
        "relojes": [r for r in (cfg.raw.get("relojes") or []) if isinstance(r, dict) and r.get("ciudad") and r.get("zona")][:3],
    }
    # huella: cambia solo si cambió algo que se ve (no la hora del escaneo ni el uso de tokens). Con ella la página
    # sabe si vale la pena recargarse después de una actualización.
    base = {k: v for k, v in data.items() if k not in ("generado", "usage")}
    data = {"generado": data["generado"], "huella": hashlib.sha1(json.dumps(base, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16],
            **{k: v for k, v in data.items() if k != "generado"}}
    out = cfg.datos / "data.js"
    tmp = out.with_suffix(".tmp")
    tmp.write_text("window.BRAIN = " + json.dumps(data, ensure_ascii=False) + ";\n", "utf-8")
    os.replace(str(tmp), str(out))

    for line in log:
        print(line)
    e, c = dens["esfera"], dens["nucleo"]
    print("Archivos: %d · zonas: %d · memorias: %d · conexiones: %d" % (len(nodes), len(zones), len(memory), len(links)))
    print("Esfera: %d archivos + %d piezas reales (%s) + %d de relleno · núcleo: %d + %d + %d de relleno" % (
        e["archivos"], e["piezas"], e["nivel"], e["relleno"], c["archivos"], c["piezas"], c["relleno"]))
    print("Rutinas: %d · skills: %d · artifacts: %d · pendientes: %d en %d archivos · sistema: %d de %d listos" % (
        len(routines), len(skills), len(artifacts), len(pend["tareas"]), len(pend["fuentes"]),
        sum(1 for i in pend["sistema"] if i["estado"] == "hecho"), len(pend["sistema"])))
    if thumb_info.get("error"):
        print("Miniaturas: no se pudieron generar (%s)" % thumb_info["error"])
    else:
        print("Miniaturas: %d listas · %d nuevas en %.0f s%s" % (thumb_info["total"], thumb_info["nuevas"], thumb_info["segundos"],
              " · %d se completan en el siguiente escaneo" % thumb_info["pendientes"] if thumb_info["pendientes"] else ""))
    if usage.get("ok"):
        print("Uso: %.0f M de tokens en 7 días · %d sesiones" % (usage["tokens7d"] / 1e6, usage["nSesiones"]))
    else:
        print("Uso: sin medir (%s)" % usage.get("motivo"))
    for a in cfg.avisos:
        print("Aviso:", a)
    print("Escrito: %s (%d KB)" % (tilde(out), out.stat().st_size // 1024))


if __name__ == "__main__":
    main()
