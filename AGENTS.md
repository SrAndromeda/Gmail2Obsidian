# AGENTS.md — convenciones del proyecto

Extraer correos de Gmail y volcarlos como notas Markdown en un vault de Obsidian.
Leer `README.md` antes de tocar nada.

## Reglas duras

- **Solo lectura en Gmail.** Nada de `STORE`, `EXPUNGE`, `MOVE`, `DELETE` ni `APPEND`.
  Todo `SELECT` va con `readonly=True`.
- **Nunca** escribir credenciales, `.env`, tokens ni claves en el repo, en el vault ni
  en un directorio sincronizado. Viven en `~/.config/gmail-obsidian/.env` (chmod 600)
  o en el llavero de macOS (`GMAIL_KEYCHAIN_SERVICE`, por defecto `gmail-obsidian`).
- **Nunca imprimir el secreto.** Prohibido: `cat`/`read`/`grep` del `.env`,
  `security find-generic-password ... -w` suelto en una herramienta, pasar la clave en
  `argv` o pegarla en un chat, `set -x`, `echo` de variables de credencial.
  Orden de resolución: entorno > llavero > `.env` > prompt.
- **`--dry-run` primero siempre**, a un directorio de pruebas. No escribir en el vault
  real hasta que el usuario revise unas cuantas notas generadas.
- **No tocar `.obsidian/`** ni sobrescribir notas existentes: si el destino existe,
  saltar y reportar.
- Escritura **atómica**: archivo `.tmp` en el mismo directorio + `os.replace`.
- Primera corrida real limitada (~50 correos), luego lotes.

## Decisiones técnicas fijadas

- **Idempotencia por `X-GM-MSGID`** (inmutable). **No** usar UID: cambia con expunge
  o cambio de carpeta.
- **Hilos por `X-GM-THRID`** → una nota por conversación, mensajes como secciones.
- **Búsqueda con `X-GM-RAW`** para reutilizar la sintaxis de Gmail tal cual
  (el criterio va entre comillas dobles).
- **Etiquetas `X-GM-LABELS`** → `tags:` del frontmatter.
- **Nombres de buzón localizados.** `[Gmail]/All Mail` se traduce según el idioma de la
  cuenta. Usar `select_mailbox()` de `check_connection.py`, no literales.
- **HTML → Markdown** (`markdownify`/`html2text`), eliminando píxeles de tracking y
  preheaders.
- **Adjuntos e imágenes inline** a `attachments/`; reescribir `cid:` y sacar base64 a
  archivos; enlazar con `![[...]]`.
- **Frontmatter**: `title, date, from, to, labels, message-id, thread-id, gmail-link`.
- Conexión: `imap.gmail.com:993` SSL, `imaplib` (stdlib).
- Parseo de cabeceras con `email.header.decode_header` (charsets raros son la norma).

## Dónde va cada cosa

- `scripts/` → genérico y reutilizable, publicable. Stdlib primero; cualquier
  dependencia nueva hay que justificarla.
- `local/` → específico de un vault o de un remitente concreto. **Ignorado por git.**
- `.cache/`, `.tmp-import/`, `state/` → datos personales. **Ignorados por git.**
  Nunca mover estos directorios dentro del árbol versionado.

## Flujo esperado en cada sesión

1. `python3 scripts/check_connection.py` → confirmar que el login sigue vivo.
2. Confirmar lo pendiente con el usuario (query, rango de fechas, plantilla de nota,
   estructura del vault, sincronización). **No adivinar.**
3. Implementar/ajustar en `--dry-run`, mostrar unas cuantas notas.
4. Solo entonces: escribir en el vault, en lotes, reportando importados/saltados/errores.

## Convenciones de código

- Español para documentación y mensajes al usuario; nombres de código en inglés.
- Salida de los scripts: resumen legible + exit code distinto de 0 si hay fallos.
- Log de lo importado/saltado para poder auditar después.
- Sin secretos en mensajes de error ni en trazas.

## Trampas ya encontradas (no repetirlas)

- `email.header.decode_header()` lanza `TypeError` si recibe **bytes** en Python 3.14:
  convertir a `str` antes (utf-8, fallback latin-1).
- Algunos remitentes codifican **dos veces** (`=3D=3FUTF-8...`): repetir la pasada
  mientras queden encoded-words, con tope de iteraciones.
- `security add-generic-password -w` debe ir **al final y sin valor** para que pregunte
  sin echo; con valor queda en `argv`.
- Por SSH el llavero está bloqueado (`errSecInteractionNotAllowed`, -25308):
  `security unlock-keychain ~/Library/Keychains/login.keychain-db` antes.
- Por SSH no hay TTY para el prompt de `security`: la clave hay que pasarla por pipe
  o dejar el llavero desbloqueado.
- Un `manifest.sort()` con una fecha inválida tumba la escritura del JSON entero:
  usar clave de ordenamiento tolerante.
