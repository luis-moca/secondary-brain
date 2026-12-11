# MOCA

Panel local genérico: lee las carpetas ("espacios") que diga `moca.config.json` y arma esfera, mapa, línea de tiempo, pendientes y artifacts. Detalle de uso en `README.md`.

## Restricciones de esta máquina

- El usuario de macOS no es administrador: nada de `sudo` ni Homebrew. Node 22, FFmpeg y FFprobe están en la carpeta `herramientas.node_bin` de la configuración; antepón esa ruta al PATH en cada comando.
- El preview integrado de Claude no puede leer el Escritorio: arranca el servidor con Bash en segundo plano y navega a `http://localhost:8775`.
- El panel del navegador de Claude suele estar en segundo plano y congela las animaciones: para revisar diseño usa `?still` en la dirección.
- Claude en segundo plano (`bin/claude -p`) no tiene sesión hasta que el dueño corra `/login` una vez. Las corridas desde el panel terminan en "sin sesión" y eso es lo esperado.
- Las carpetas de los espacios solo se leen.

## Reglas del código

- Al cambiar JS o CSS, sube el sello `?v=N` en `index.html`, `brain.html` y en el `import` de `js/brain.js` y `js/os.js`.
- Tras cambiar `scan.py`, `uso.py`, `config.py` o `catalogo.json`: `python3 scan.py` y prueba en el navegador.
- Las carpetas se cambian desde el panel (Tus espacios) vía `/api/espacios`, que reescribe solo la lista `espacios` de `moca.config.json` (`config.editar_espacio`). Las rutas se guardan con `~` para que sirvan en otra compu.
- Ningún espacio entra a este panel ni a la carpeta de datos de cualquier panel MOCA (`no_leer` y `.moca-datos` en `scan.py`, `protegido` en `server.py`).
- `moca.config.json`, `catalogo.json`, `espacios/` y `datos/` son del dueño y no van al repo; se crean la primera vez desde `moca.config.ejemplo.json`, `catalogo.ejemplo.json` y `plantilla/` (`config.primera_vez`).
- `Abrir MOCA.app` es un applet de AppleScript (`osacompile`) firmado ad hoc (`codesign -s -`). macOS guarda el permiso de leer Documentos/Escritorio/Descargas ligado a esa firma: no la recompiles ni la vuelvas a firmar sin necesidad, porque cada usuario tendría que volver a dar Permitir. Su script solo espera a `bin/abrir.sh abrir`; los textos del aviso de permiso están en su `Info.plist` (`NS*UsageDescription`).
- Arranque: `Abrir MOCA.app` y `Abrir MOCA.command` solo llaman a `bin/abrir.sh` (abrir, actualizar, reiniciar, apagar). El servidor corre en segundo plano (no depende de una Terminal), con su PID en `datos/servidor.pid`, el puerto en uso en `datos/puerto` (si no es el de la configuración) y su registro en `datos/servidor.log`. Para probar sin abrir ventanas: `MOCA_ABRIR=echo MOCA_DIALOGO=echo MOCA_OPEN=echo bin/abrir.sh`. Un proceso es "de este panel" si su carpeta de trabajo tiene el mismo inodo que la del panel (lsof codifica acentos en los nombres). Nunca cierra un programa que no sea `server.py`.
- La página se actualiza sola al abrir (`mountSync` en `js/inicio.js`, si el escaneo tiene más de 60 s) y se recarga solo si cambia `huella` (sha1 de los datos sin `generado` ni `usage`).
- Ninguna ruta, nombre de carpeta ni nombre de persona fijos en el código. Todo sale de `moca.config.json` vía `config.py`. Los valores de fábrica van en la configuración, no en `scan.py` ni en JS.
- Las zonas, sus etiquetas y colores se derivan del escaneo (`B.zones`). En JS se usan `UI.ZONE_COLOR`, `UI.ZONE_ORDER` y `UI.zlabel`.
- Lo único que se escribe está en `datos/` y `MAYORDOMO.md`.
- La lista `ignorar` de la configuración vale para todos los espacios (lo oculto, `node_modules`, `venv`, `dist`, `.zip`… y el archivo `Icon\r` de macOS, escrito exacto). Cada espacio puede tener su propio `ignorar` con rutas relativas (ej. `Videos`).
- `safe_path` y `device_path` de `server.py` reciben rutas ya decodificadas (`norm()`, `parse_qs` o JSON): no decodificar otra vez, rompe nombres con `%XX`. `/api/file` responde `gone: true` si el archivo ya no está y `original: false` si en un espacio en modo copia ya no está en la carpeta original; el visor usa esas señales, no el texto del error.
- Qué entra a la bandeja de artifacts lo deciden las listas de `artifacts` en la configuración (`carpetas`, `fuente`, `fuente_de_sitio`, `proyecto_video`) y la clase `Bandeja` de `scan.py`: un sitio cuenta una vez, nada de carpetas de material o código, de un proyecto de video solo sus renders, sin repetidos.

## Reglas de diseño (pedidas por el dueño el 11 nov 2026)


- Poco y legible: cada panel muestra lo esencial y manda al detalle. Nada menor a 12 px.
- Punto medio, no extremo: ni amontonado y brillando, ni apagado y gris.
- Letra Red Hat: Display para títulos y cifras, Text para lo demás, Mono solo para horas en chip y código. Nada de letra "de vibe coder": Inter, Geist, Space Grotesk, JetBrains Mono, Michroma y parecidas.
- Encabezados de panel y etiquetas cortas en mayúsculas con Red Hat Display y espaciado de 0.12em como máximo, como en el video. El texto corrido va en minúsculas normales. Nunca mayúsculas en letra de terminal.
- Color con orden. El naranja es la marca y lo urgente. Modelos: Haiku verde azulado, Sonnet azul, Opus morado, Fable ámbar. Los íconos van tintados, el texto no.
- Brillo sí, parpadeo no. Brillo fijo y suave, o que respira lento (un ciclo de 14 a 15 s). Nada que destelle rápido.
- El anillo de inicio es la bandeja de artifacts: íconos por tipo con su edad ("1D"), nunca capturas. Si se borra un archivo, su bolita desaparece en el siguiente escaneo.
- El relleno decorativo siempre es gris y siempre se dice que no es dato.
- Lo que guarda el panel por su cuenta: `datos/preferencias.json` (modelo y esfuerzo por skill, skills archivadas, bolitas quitadas) y, si una rutina lo escribe, `datos/correo.json`.

## Cómo probar

- Sin abrir ventanas en la Mac: `MOCA_OPEN=echo python3 server.py`.
- Otra configuración sin tocar la real: `MOCA_CONFIG=/ruta/config.json python3 scan.py` y lo mismo con `server.py`. La configuración de prueba puede fijar sus propios `puertos`, `datos` y `catalogo`.
- Tres escenarios mínimos antes de dar algo por bueno: un espacio vacío, uno con 10 a 20 archivos y uno con miles. En los tres: sin errores en consola, `UI.missingIcons` vacío, sin imágenes rotas, y la esfera cerca de 7,500 puntos (`MOCA.orb.count + MOCA.orb.filler`).
- Revisar en 1680x950 y 1280x800.
- Capturas a resolución completa: el Chrome sin ventana de `herramientas.chrome` con `--screenshot`, `--enable-unsafe-swiftshader` y `--virtual-time-budget=9000`.
- Bloqueos del servidor que deben seguir dando 403 o 404: Host ajeno, `Sec-Fetch-Site` distinto de `same-origin`, rutas con `..`, POST sin `X-MOCA` y `Origin`, espacio apagado, archivos ocultos.
