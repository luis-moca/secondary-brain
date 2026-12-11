#!/bin/bash
# Respaldo de "Abrir MOCA.app": hace exactamente lo mismo, desde Terminal. MOCA no depende de esta ventana:
# en cuanto el panel abre, puedes cerrarla y sigue funcionando. Para apagarlo: bin/abrir.sh apagar
cd "$(dirname "$0")" || exit 1
MOCA_DESDE_TERMINAL=1 /bin/bash bin/abrir.sh abrir && echo "MOCA abierto en tu navegador. Ya puedes cerrar esta ventana."
