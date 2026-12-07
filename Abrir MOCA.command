#!/bin/bash
# Doble clic para abrir MOCA en tu navegador.
# 1. Abre el panel al instante con los datos que ya tiene.
# 2. Por detrás reescanea los espacios encendidos en moca.config.json (tus carpetas solo se leen) y, cuando termina,
#    la página se pone al día sola.
# Para apagarlo: cierra esta ventana de Terminal.
cd "$(dirname "$0")" || exit 1

# Si bajaste MOCA con git (git clone), trae la versión nueva antes de abrir. Tu configuración, tu catálogo y tus
# datos no viajan en el repo, así que nunca se pisan. Sin internet o sin git, abre con lo que ya tienes.
NUEVA=""
if [ -d .git ] && xcode-select -p >/dev/null 2>&1; then
  ANTES=$(git rev-parse HEAD 2>/dev/null)
  ( git pull --ff-only -q >/dev/null 2>&1 ) & GP=$!
  for _ in $(seq 1 32); do kill -0 $GP 2>/dev/null || break; sleep 0.25; done   # máximo 8 s: sin red, abre igual
  { kill $GP; wait $GP; } 2>/dev/null
  DESPUES=$(git rev-parse HEAD 2>/dev/null)
  if [ -n "$ANTES" ] && [ "$ANTES" != "$DESPUES" ]; then
    NUEVA=1
    echo "MOCA se actualizó a la versión más nueva."
  fi
fi

# Puertos y carpeta de herramientas: se leen de la configuración, aquí no hay nada fijo.
eval "$(python3 - <<'PY'
import config
c = config.load()
print('PORT=%d' % c.port)
print('NODE_BIN="%s"' % (c.node_bin or ''))
PY
)"
[ -z "$PORT" ] && { echo "No pude leer moca.config.json. Revisa que python3 esté instalado."; exit 1; }
[ -n "$NODE_BIN" ] && export PATH="$NODE_BIN:$PATH"
URL="http://localhost:$PORT/"

actualizar() {
  echo "Actualizando tus espacios por detrás…"
  curl -s --max-time 900 -X POST -H "Content-Type: application/json" -H "X-MOCA: 1" \
       -H "Origin: http://localhost:$PORT" -H "Sec-Fetch-Site: same-origin" -d "{}" "${URL}api/rescan" \
  | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
except ValueError:
    print("No pude actualizar: se quedan los datos anteriores."); sys.exit()
print("Listo en %s s." % d.get("seconds") if d.get("ok") else (d.get("error") or "La actualización falló: se quedan los datos anteriores."))'
}

# Si MOCA ya está corriendo, solo abre la página y actualiza por detrás.
if [ -z "$NUEVA" ] && curl -s --max-time 3 "${URL}api/health" | grep -q '"app": "moca"'; then
  open "$URL"
  echo "MOCA ya estaba corriendo. Abierto en el navegador."
  actualizar
  exit 0
fi
# Si el puerto lo ocupa otro panel MOCA que no contesta, se cierra ese. Si lo ocupa otra cosa, se avisa y no se toca.
OLD=$(lsof -tiTCP:"$PORT" -sTCP:LISTEN 2>/dev/null | head -1)
if [ -n "$OLD" ]; then
  if ps -p "$OLD" -o command= | grep -q "server.py"; then   # otro MOCA, o este con la versión anterior
    kill "$OLD" 2>/dev/null; sleep 1
  else
    echo "El puerto $PORT lo está usando otro programa. Cámbialo en moca.config.json (puertos) y vuelve a abrir."
    exit 1
  fi
fi

# La primera vez, el servidor prepara los datos antes de contestar.
python3 server.py &
SRV=$!
trap 'kill $SRV 2>/dev/null' EXIT
for _ in $(seq 1 240); do curl -s --max-time 1 "${URL}api/health" | grep -q '"app": "moca"' && break; sleep 0.25; done
open "$URL"
echo "MOCA abierto en el navegador."
actualizar
echo "Para apagar MOCA, cierra esta ventana."
wait $SRV
