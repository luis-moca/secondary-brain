#!/bin/bash
# Abre MOCA sin depender de una ventana de Terminal. Lo usan "Abrir MOCA.app" (doble clic) y "Abrir MOCA.command".
#
#   bin/abrir.sh              abre el panel: si ya corre, abre la página; si no, arranca el servidor en segundo plano
#   bin/abrir.sh actualizar   baja la versión nueva del repo y reinicia el servidor cuando no esté escaneando
#   bin/abrir.sh apagar       apaga el servidor de este panel
#
# Qué repara solo, sin preguntarte:
#   - el servidor de este panel no contesta en 3 s (se colgó): lo cierra y arranca otro;
#   - el puerto lo ocupa otro programa: usa el siguiente libre y lo anota en datos/puerto;
#   - quedó prendido el servidor de un panel que ya no está en esa carpeta (lo moviste o borraste): lo cierra.
# Nunca cierra un programa que no sea un servidor MOCA. Lo que pasa queda en datos/servidor.log.
# Para pruebas: MOCA_ABRIR=echo (no abre el navegador) y MOCA_DIALOGO=echo (no muestra ventanas).

ROOT="$(cd "$(dirname "$0")/.." && pwd -P)"
cd "$ROOT" || exit 1
export PATH="/usr/bin:/bin:/usr/sbin:/sbin:$PATH"

minus() { printf '%s' "$1" | tr '[:upper:]' '[:lower:]'; }   # macOS no distingue mayúsculas en las rutas
RAIZ="$(minus "$ROOT")"

dialogo() {
  if [ -n "$MOCA_DESDE_TERMINAL" ] || [ "${MOCA_DIALOGO:-}" = echo ]; then printf 'MOCA: %s\n' "$1"; return; fi
  osascript - "$1" "$LOG" >/dev/null 2>&1 <<'OSA'
on run argv
  set r to display dialog (item 1 of argv) with title "MOCA" buttons {"Ver detalle", "OK"} default button "OK" with icon caution
  if button returned of r is "Ver detalle" then do shell script "open -e " & quoted form of (item 2 of argv)
end run
OSA
}

registro() { printf '%s · %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$1" >> "$LOG"; }

leer_config() {
  local salida
  if ! salida="$(python3 - 2>&1 <<'PY'
import shlex
import config
c = config.load()
print("PUERTO_CFG=%d" % c.port)
print("DATOS=%s" % shlex.quote(str(c.datos)))
print("NODE_BIN=%s" % shlex.quote(str(c.node_bin or "")))
PY
)"; then
    LOG="/tmp/moca-error.log"; printf '%s\n' "$salida" > "$LOG"
    dialogo "MOCA no pudo leer su configuración. Si dice que falta python3, instala las herramientas de Apple (en Terminal: xcode-select --install)."
    exit 1
  fi
  eval "$salida"
  mkdir -p "$DATOS"
  LOG="$DATOS/servidor.log"; PIDF="$DATOS/servidor.pid"; PUERTOF="$DATOS/puerto"
  [ -n "$NODE_BIN" ] && [ -d "$NODE_BIN" ] && export PATH="$NODE_BIN:$PATH"
  # el registro no crece sin fin: arriba de 1 MB se queda con lo último
  if [ -f "$LOG" ] && [ "$(wc -c < "$LOG")" -gt 1000000 ]; then tail -n 400 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"; fi
}

# ¿Qué contesta un puerto? Imprime "raíz|escaneando" si es un servidor MOCA sano; nada si no.
salud() {
  curl -s --max-time 3 -H 'Sec-Fetch-Site: same-origin' "http://127.0.0.1:$1/api/health" 2>/dev/null | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
except Exception:
    sys.exit(1)
if d.get("app") != "moca":
    sys.exit(1)
print("%s|%s|%s" % (d.get("raiz", ""), 1 if d.get("escaneando") else 0, d.get("codigo", "")))' 2>/dev/null
}

# La misma huella que calcula server.py al arrancar: si no coincide, el servidor corre código viejo.
codigo() { ( cd "$ROOT" && cat $(ls *.py | LC_ALL=C sort) | shasum -a 1 | cut -c1-16 ); }

libre() {   # los dos puertos (panel y archivos) se pueden abrir
  python3 - "$1" <<'PY' 2>/dev/null
import socket, sys
p = int(sys.argv[1])
for x in (p, p + 1):
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("127.0.0.1", x))
    except OSError:
        sys.exit(1)
    finally:
        s.close()
PY
}

escucha() { lsof -tiTCP:"$1" -sTCP:LISTEN 2>/dev/null | head -1; }
# ¿Ese proceso corre en esta carpeta? Se compara el número interno de la carpeta (inodo), no su nombre:
# lsof escribe acentos y emoji codificados y el nombre no coincidiría.
INODO="$(stat -f %i "$ROOT" 2>/dev/null)"
es_de_aqui() { [ -n "$INODO" ] && [ "$(lsof -a -p "$1" -d cwd -Fi 2>/dev/null | sed -n 's/^i//p' | head -1)" = "$INODO" ]; }
es_server() { ps -p "$1" -o command= 2>/dev/null | grep -q "server.py"; }

cerrar() {   # cierra un proceso con calma y, si no responde, a la fuerza
  kill "$1" 2>/dev/null
  for _ in 1 2 3 4 5 6 7 8 9 10; do kill -0 "$1" 2>/dev/null || return 0; sleep 0.2; done
  kill -9 "$1" 2>/dev/null; sleep 0.2
}

cerrar_mio() {   # el servidor de ESTE panel, venga del registro o del puerto que se le indique
  local pid
  for pid in "$(cat "$PIDF" 2>/dev/null)" ${1:+"$(escucha "$1")"}; do
    [ -n "$pid" ] || continue
    if es_server "$pid" && es_de_aqui "$pid"; then
      registro "cierro el servidor $pid de este panel"
      cerrar "$pid"
    fi
  done
  rm -f "$PIDF"
}

# Busca un servidor de este panel que ya conteste. Repara de paso: cierra el colgado y el de un panel que se fue.
buscar() {
  local p s raiz esc cod pid
  URL=""
  for p in $(printf '%s\n' "$(cat "$PUERTOF" 2>/dev/null)" "$PUERTO_CFG" | grep -E '^[0-9]+$' | awk '!v[$0]++'); do
    s="$(salud "$p")"
    if [ -n "$s" ]; then
      IFS='|' read -r raiz esc cod <<< "$s"
      if [ "$(minus "$raiz")" = "$RAIZ" ]; then URL="http://localhost:$p/"; ESCANEA="$esc"; CODIGO_SERVIDOR="$cod"; PUERTO="$p"; return 0; fi
      if [ -n "$raiz" ] && [ ! -d "$raiz" ]; then   # un panel que ya no está ahí: su servidor sobra
        pid="$(escucha "$p")"
        if [ -n "$pid" ] && es_server "$pid"; then registro "cierro el servidor de $raiz (esa carpeta ya no existe)"; cerrar "$pid"; fi
      fi
    else
      pid="$(escucha "$p")"
      if [ -n "$pid" ] && es_server "$pid" && es_de_aqui "$pid"; then
        registro "el servidor $pid no contesta: lo reinicio"
        cerrar "$pid"
      fi
    fi
  done
  return 1
}

arrancar() {
  local p intento spid
  cerrar_mio
  for intento in 1 2 3; do
    p=""
    for cand in "$PUERTO_CFG" $(seq $((PUERTO_CFG + 10)) 10 $((PUERTO_CFG + 300))); do
      if libre "$cand"; then p="$cand"; break; fi
    done
    if [ -z "$p" ]; then dialogo "No encontré un puerto libre para MOCA."; return 1; fi
    [ "$p" != "$PUERTO_CFG" ] && registro "el puerto $PUERTO_CFG está ocupado por otro programa: uso $p"
    nohup env MOCA_PORT="$p" MOCA_CONTENT_PORT="$((p + 1))" python3 server.py >> "$LOG" 2>&1 < /dev/null &
    spid=$!
    disown "$spid" 2>/dev/null
    echo "$spid" > "$PIDF"
    if [ "$p" = "$PUERTO_CFG" ]; then rm -f "$PUERTOF"; else echo "$p" > "$PUERTOF"; fi
    for _ in $(seq 1 100); do   # hasta 25 s
      if [ -n "$(salud "$p")" ]; then URL="http://localhost:$p/"; PUERTO="$p"; return 0; fi
      kill -0 "$spid" 2>/dev/null || break   # se cerró (por ejemplo, el puerto se ocupó justo ahora): otro intento
      sleep 0.25
    done
    kill -0 "$spid" 2>/dev/null && cerrar "$spid"
  done
  dialogo "MOCA no pudo arrancar. El detalle está en el registro."
  return 1
}

con_candado() {   # un solo arranque a la vez: dos dobles clics seguidos no levantan dos servidores
  local c="$DATOS/.$1" t
  for t in $(seq 1 120); do
    if mkdir "$c" 2>/dev/null; then echo $$ > "$c/pid"; trap 'rm -rf "'"$c"'"' EXIT; return 0; fi
    # el candado es de un proceso que ya no existe (se cortó o se apagó la compu): se quita y se vuelve a intentar
    local dueno; dueno="$(cat "$c/pid" 2>/dev/null)"
    local edad=$(( $(date +%s) - $(stat -f %m "$c" 2>/dev/null || date +%s) ))
    if { [ -n "$dueno" ] && ! kill -0 "$dueno" 2>/dev/null; } || { [ -z "$dueno" ] && [ "$edad" -gt 5 ]; } || [ "$edad" -gt 1200 ]; then
      rm -rf "$c"; continue
    fi
    [ "$1" = actualizando ] && return 1   # ya hay una actualización en curso: no hace falta otra
    sleep 0.25
  done
  return 1
}

abrir() {
  con_candado abriendo || true
  if ! buscar; then
    registro "arranco el servidor"
    arrancar || exit 1
  fi
  rm -rf "$DATOS/.abriendo"; trap - EXIT
  "${MOCA_ABRIR:-open}" "$URL"
  # la versión nueva se baja por detrás (y se revisa que el servidor corra el código que está en disco);
  # el panel ya está abierto y no espera
  nohup /bin/bash "$ROOT/bin/abrir.sh" actualizar >/dev/null 2>&1 < /dev/null &
  disown $! 2>/dev/null
  return 0
}

actualizar() {
  con_candado actualizando || return 0
  local antes despues gp
  # sin git (instalado desde un ZIP) o sin las herramientas de Apple (git abriría un aviso de instalación) no se baja nada
  if [ -d .git ] && xcode-select -p >/dev/null 2>&1; then
    antes="$(git rev-parse HEAD 2>/dev/null)"
    ( git pull --ff-only -q >/dev/null 2>&1 ) & gp=$!
    for _ in $(seq 1 120); do kill -0 "$gp" 2>/dev/null || break; sleep 0.25; done   # hasta 30 s; sin red no pasa nada
    { kill "$gp"; wait "$gp"; } 2>/dev/null
    despues="$(git rev-parse HEAD 2>/dev/null)"
    [ -n "$antes" ] && [ "$antes" != "$despues" ] && registro "versión nueva: $(git log -1 --format=%s 2>/dev/null)"
  fi
  # ¿el servidor corre el código que está en disco? Si no (versión nueva, o el código cambió por otra vía), se
  # reinicia. Lo hace la copia nueva de este script.
  buscar || { rm -rf "$DATOS/.actualizando"; return 0; }
  if [ "$CODIGO_SERVIDOR" != "$(codigo)" ]; then
    exec /bin/bash "$ROOT/bin/abrir.sh" reiniciar
  fi
  rm -rf "$DATOS/.actualizando"
}

reiniciar() {   # tras una actualización: espera a que no haya un escaneo en curso y arranca el código nuevo
  sleep 5
  local p
  for _ in $(seq 1 240); do   # hasta 20 min
    buscar || break
    [ "$ESCANEA" = 1 ] || break
    sleep 5
  done
  p="$PUERTO"
  cerrar_mio "$p"
  arrancar >/dev/null && registro "servidor reiniciado con el código nuevo"
  rm -rf "$DATOS/.actualizando"
}

principal() {
  leer_config
  case "${1:-abrir}" in
    abrir) abrir ;;
    actualizar) actualizar ;;
    reiniciar) reiniciar ;;
    apagar) buscar; cerrar_mio "$PUERTO"; rm -f "$PUERTOF"; echo "MOCA apagado." ;;
    *) echo "Uso: bin/abrir.sh [abrir|actualizar|apagar]"; return 1 ;;
  esac
}

# Todo está dentro de funciones: si una actualización cambia este archivo mientras corre, no se mezcla código viejo y nuevo.
principal "$@"; exit $?
