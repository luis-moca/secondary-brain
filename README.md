# MOCA · Secondary Brain

Tus carpetas y tu Claude como un segundo cerebro en 3D: esfera de archivos, mapa, línea de tiempo, pendientes, rutinas, skills y la bandeja de lo terminado, en un panel local. Tú le dices qué carpetas leer; lo demás sale solo.

[![Secondary Brain](media/cover.jpg)](https://luis-moca.github.io/secondary-brain/)

Demo en línea (con archivos de ejemplo): https://luis-moca.github.io/secondary-brain/ · Video: https://luis-moca.github.io/secondary-brain/overview

## Instalar

Necesitas una Mac con `python3` (viene con las herramientas de Apple) y un navegador.

```bash
git clone https://github.com/luis-moca/secondary-brain.git ~/Documents/MOCA
```

Luego doble clic en **`Abrir MOCA.app`** (arrástrala a tu Dock para tenerla a la mano). No abre ninguna Terminal: arranca MOCA por detrás y abre tu navegador. Si tus carpetas están en Documentos, Escritorio o Descargas, macOS te pide una sola vez permiso para que la app las lea: dale Permitir. La primera vez:

1. Crea tu configuración (`moca.config.json`) y tu catálogo (`catalogo.json`) desde los de fábrica.
2. Lee tus **Documentos** y tu memoria de Claude, y abre **Tus espacios** para que elijas qué más leer.

La primera lectura tarda unos minutos si tienes muchos archivos (hace miniaturas); después, segundos.

## Abrir y siempre al día, sin Terminal

- **Doble clic en `Abrir MOCA.app`**: si MOCA ya está corriendo, abre la página al instante; si no, lo arranca por detrás (menos de 1 s) y la abre. No hace falta dejar ninguna ventana abierta.
- **Se arregla solo**: si MOCA se colgó, lo reinicia; si otro programa ocupa su puerto, usa el siguiente libre; si moviste la carpeta del panel, cierra el servidor viejo. Si algo de verdad falla, te sale un aviso con un botón para ver el detalle (`datos/servidor.log`).
- **Tus datos al día**: al abrir el panel, se actualiza solo (si el último escaneo tiene más de un minuto). Lo que borraste o moviste desaparece, junto con su miniatura. La página solo se recarga si algo cambió.
- **Versión nueva**: si lo instalaste con `git clone`, al abrirlo baja la versión nueva por detrás y reinicia MOCA cuando no esté actualizando. Tu configuración, tu catálogo, tus espacios y tus datos no viajan en el repo, así que una actualización nunca los pisa.
- **Apagarlo** (casi nunca hace falta; ocupa poca memoria, 14 MB medidos con pocos archivos, y solo escucha en tu compu): `bin/abrir.sh apagar`.
- `Abrir MOCA.command` hace lo mismo desde Terminal, por si lo prefieres; la ventana se puede cerrar en cuanto el panel abre.

## Tus espacios: qué carpetas lee

Un **espacio** es una carpeta que el panel lee, esté donde esté: Documentos, Descargas, un disco externo o cualquier carpeta. Cada carpeta de primer nivel dentro de un espacio se vuelve una zona de la esfera, con su color.

Se manejan desde el panel, en **Tus espacios** (el lápiz bajo el título, o `⌘K` → Mis espacios):

- **Agregar**: botones rápidos para Documentos, Descargas y Escritorio, **Elegir otra carpeta…** (abre el selector de la Mac) o pega una ruta.
- **Encender / apagar**, **Quitar** (tu carpeta no se toca) y **Cambiar carpeta**.
- **Leer directo o usar copia**:
  - `directo` (de fábrica): lee la carpeta donde está. No copia nada y no ocupa espacio.
  - `copia`: en cada actualización trae una copia a `datos/copias/<id>`. Sirve si la carpeta vive en un disco externo o si quieres llevártela con el panel. La copia va solo del original hacia acá, nunca al revés.
- **Si moviste una carpeta**: el panel lo nota, busca dónde quedó (cerca de donde estaba y con Spotlight) y te ofrece **Usar** esa ruta con un clic. Si no la encuentra, eliges dónde quedó con **Cambiar carpeta**. En modo copia, mientras tanto se ve la última copia.

Todo eso se guarda en `moca.config.json`, que también puedes editar a mano. Las rutas se guardan con `~` para que la misma configuración sirva en otra compu. Extras que solo están en el archivo:

- `ignorar` dentro de un espacio: rutas que no se leen, por ejemplo `["Videos"]`.
- `zonas`: nombre y color fijos para una zona, por ejemplo `{"documentos/Trabajo": {"nombre": "TRABAJO", "color": "#ff6a2b"}}`.
- `dueno`: tu nombre (para saber qué pendientes son tuyos) y tu rol.

El panel nunca se lee a sí mismo ni a la carpeta de datos de otro panel MOCA, aunque queden dentro de un espacio.

## Llevártelo a otra compu

- **Con git** (recomendado): `git clone` en la otra compu y doble clic en `Abrir MOCA.app`. Elige tus carpetas en Tus espacios. (Si bajas el ZIP de GitHub en lugar de usar git, macOS puede frenar la app la primera vez: Ajustes del Sistema → Privacidad y seguridad → Abrir de todos modos.)
- **Copiando la carpeta**: copia la carpeta completa. Al abrir, si una ruta no existe en esa compu, el panel te lo dice y te deja elegir dónde está.

## Pendientes

El panel lee cualquier `PENDIENTES.md`, `TAREAS.md`, `TODO.md`, `TASKS.md` o `ESTADO.md` de tus espacios encendidos: casillas sin marcar (`- [ ] Mandar propuesta @ana 20 nov`) o tablas con columnas Qué, Cuándo y Quién. Lo que no dice de quién es, o te nombra, cuenta como tuyo. Nombres de archivo y columnas se cambian en la sección `pendientes` de la configuración.

## Correo

El panel lee `datos/correo.json`, que escribe una rutina de Claude que lea tu correo:

```json
{
  "total24h": 31,
  "sincronizado": "2026-11-12T08:40:00-06:00",
  "marcados": [{ "asunto": "Propuesta de alianza", "de": "Ana", "hace": "2 h" }],
  "mezcla": { "clientes": 9, "equipo": 12, "avisos": 6, "otros": 4 }
}
```

## Piezas

| Pieza | Qué hace |
|---|---|
| `Abrir MOCA.app` | Lanzador sin Terminal (doble clic). La lógica vive en `bin/abrir.sh`: arranca, repara, actualiza, apaga |
| `Abrir MOCA.command` | El mismo lanzador desde Terminal |
| `moca.config.ejemplo.json` → `moca.config.json` | Quién eres, qué carpetas se leen, puertos, pendientes, densidad |
| `catalogo.ejemplo.json` → `catalogo.json` | Lo que no se lee de disco: horarios de rutinas, apps, lista del modo mayordomo |
| `config.py` | Lee y edita la configuración. Es el único lugar que traduce rutas |
| `scan.py` | Lee los espacios y genera `datos/data.js` |
| `server.py` | Servidor local. 8775: panel y acciones. 8776: tus archivos, aislados del panel |
| `uso.py`, `thumbs.py` | Uso de tokens de Claude y miniaturas |
| `index.html`, `brain.html`, `js/`, `css/` | La interfaz |
| `plantilla/` | El espacio personal de fábrica |
| `demo/` | Arma la demo en línea con archivos de ejemplo (no se usa en tu compu) |
| `datos/` | Lo que el panel genera y guarda (escaneo, miniaturas, preferencias, copias). No se sube |

Sin Node, FFmpeg o el Chrome sin ventana el panel funciona igual; solo faltan miniaturas de video y de páginas.

## Seguridad

- El servidor solo escucha en tu compu (127.0.0.1) y rechaza peticiones de otros sitios.
- `datos/` guarda títulos, fragmentos, miniaturas y, en modo copia, copias de tus archivos: no lo subas ni lo compartas.
- Tus carpetas solo se leen. Claude corre desde el panel en modo solo lectura.

## Deshacer

- Todo: borra la carpeta de MOCA. No instala nada fuera de ella y no toca tus carpetas.
- Solo lo generado: borra `datos/data.js`, `datos/thumbs/` y `datos/cache/`.
- Un espacio: Quitar en Tus espacios. Si estaba en modo copia, su copia se va a la Papelera.
