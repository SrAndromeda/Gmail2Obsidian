# Gmail2Obsidian

[![CI](https://github.com/SrAndromeda/Gmail2Obsidian/actions/workflows/ci.yml/badge.svg)](https://github.com/SrAndromeda/Gmail2Obsidian/actions/workflows/ci.yml)
[![Licencia: MIT](https://img.shields.io/badge/licencia-MIT-blue.svg)](LICENSE)

Herramientas para **extraer correos de Gmail y convertirlos en notas de un vault de Obsidian**.

Método: **IMAP + contraseña de aplicación**, acceso de **solo lectura**.
Sin dependencias externas: todo el núcleo es Python stdlib (`imaplib`, `email`).

> El proyecto nació como `gmail-obsidian`. Los **identificadores de configuración**
> conservan ese nombre por compatibilidad: `~/.config/gmail-obsidian/.env` y el
> servicio `gmail-obsidian` del llavero. El nombre comercial es Gmail2Obsidian.

---

## Índice

1. [Qué hace y qué no](#1-qué-hace-y-qué-no)
2. [Instalación rápida](#2-instalación-rápida)
3. [Preparar Gmail](#3-preparar-gmail)
4. [Credenciales](#4-credenciales)
5. [Scripts](#5-scripts)
6. [Extensiones IMAP de Gmail](#6-extensiones-imap-de-gmail)
7. [Criterios de diseño](#7-criterios-de-diseño)
8. [Manejo de secretos](#8-manejo-de-secretos)
9. [Plan B: OAuth y Takeout](#9-plan-b-oauth-y-takeout)
10. [Estructura](#10-estructura)
11. [Desarrollo](#11-desarrollo)

---

## 1. Qué hace y qué no

**Hace:**

- Descarga mensajes crudos (`.eml`) de una búsqueda en sintaxis Gmail → `.cache/<slug>/`.
- Genera un `manifest.json` con MSGID, THRID, etiquetas, fecha, asunto, remitente, `Message-ID` y sha1.
- Lista metadatos en TSV para inspeccionar antes de importar.
- Verifica el acceso IMAP y las capacidades del servidor.

**No hace (todavía):**

- Convertir HTML → Markdown y escribir las notas en el vault. Esa pieza es específica de
  cada usuario (plantilla, nombres de archivo, dónde van los adjuntos), así que vive en
  `local/` — ver [Estructura](#10-estructura).
- Modificar nada en Gmail. Solo usa `SELECT`, `SEARCH` y `FETCH`, siempre en `readonly`.

---

## 2. Instalación rápida

Requisitos: Python **3.11+** y una cuenta de Gmail personal (con dominios Workspace el
administrador puede bloquear las contraseñas de aplicación).

```bash
git clone <url>
cd gmail-obsidian

# credenciales fuera del repo
mkdir -p ~/.config/gmail-obsidian
cp .env.example ~/.config/gmail-obsidian/.env
chmod 700 ~/.config/gmail-obsidian
chmod 600 ~/.config/gmail-obsidian/.env
$EDITOR ~/.config/gmail-obsidian/.env      # GMAIL_USER + VAULT_PATH

# comprobar acceso
python3 scripts/check_connection.py

# ver qué hay antes de descargar
python3 scripts/list_senders.py --query 'label:Newsletters newer_than:1y' > /tmp/inventario.tsv

# descargar
python3 scripts/fetch_raw.py --query 'label:Newsletters' --slug newsletters
```

---

## 3. Preparar Gmail

### 3.1 Verificación en dos pasos

Sin 2FA la opción de contraseñas de aplicación **no existe**.

1. https://myaccount.google.com/security
2. "Verificación en dos pasos" → activar (SMS o app autenticadora basta;
   **no** solo llave física).

### 3.2 Habilitar IMAP

1. Gmail → ⚙️ **Ver todos los ajustes** → pestaña **Reenvío y correo POP/IMAP**
2. **Habilitar IMAP** → Guardar cambios.

Sin esto el login funciona pero `SELECT` falla.

### 3.3 Crear la contraseña de aplicación

1. Ir directo a **https://myaccount.google.com/apppasswords**
   (si no aparece: buscador de la cuenta → "contraseñas de aplicación")
2. Nombre: `obsidian-gmail-import`
3. **Crear** → muestra 16 caracteres en 4 bloques: `abcd efgh ijkl mnop`
4. Copiar y **quitar los espacios**

Detalles:

- Se muestra **una sola vez**. Si se pierde: borrar y crear otra.
- No es la contraseña de Google ni un código 2FA. Es una credencial aparte.
- Revocación en la misma página, sin tocar la contraseña real.
- Una por dispositivo/script; así se revoca sin romper el resto.

### Si la opción no aparece

Causas conocidas (documentadas por Google):

- 2FA configurado **solo** con llaves de seguridad.
- Cuenta **Workspace** de trabajo/escuela (el admin puede bloquearlas).
- Cuenta en **Protección Avanzada**.

Estado del mecanismo: las contraseñas de aplicación **no están deprecadas**
(lo que murió en 2025 fueron las "apps menos seguras"). Google las describe como
"no recomendadas" y prefiere OAuth: funcionan hoy, pero para algo a 5 años, OAuth.

### Datos de conexión

| Campo | Valor |
|---|---|
| Host | `imap.gmail.com` |
| Puerto / cifrado | `993` SSL/TLS implícito |
| Usuario | dirección completa, p. ej. `you@gmail.com` |
| Password | la contraseña de aplicación (16 chars) |
| SMTP (opcional) | `smtp.gmail.com:587` — **no se usa**, solo lectura |

---

## 4. Credenciales

**Fuera del vault y del repo** (el vault se sincroniza y puede acabar en git).

### Opción A — archivo de entorno

```ini
# ~/.config/gmail-obsidian/.env  (chmod 600)
GMAIL_USER=you@gmail.com
GMAIL_APP_PASSWORD=          # vacío si usas el llavero
VAULT_PATH=/ruta/absoluta/al/vault
```

### Opción B — llavero de macOS (recomendado, sin texto plano)

```bash
security add-generic-password -U -s gmail-obsidian -a you@gmail.com -w
# -w SIN valor y al final => pide la clave sin echo
```

Verificar que existe **sin revelar el secreto** (sin `-w` no imprime la contraseña):

```bash
security find-generic-password -s gmail-obsidian -a you@gmail.com | grep -E '"(acct|svce)"'
```

Por SSH el llavero suele estar bloqueado (`errSecInteractionNotAllowed`, -25308):

```bash
security unlock-keychain ~/Library/Keychains/login.keychain-db
```

El servicio es configurable con `GMAIL_KEYCHAIN_SERVICE` si usas varios.

### Orden de resolución

`entorno` > `llavero` > `~/.config/gmail-obsidian/.env` > prompt (si hay TTY).
El primero con valor gana, así puedes sobrescribir una corrida sin editar archivos:

```bash
GMAIL_APP_PASSWORD="$(security find-generic-password -s gmail-obsidian -a you@gmail.com -w)" \
  python3 scripts/check_connection.py
```

Los tres scripts aceptan `--auth-stdin`, que lee la contraseña de una línea de stdin.
Es la forma preferida porque el secreto no aparece en `argv` ni en el entorno:

```bash
security find-generic-password -s gmail-obsidian -a you@gmail.com -w \
  | python3 scripts/check_connection.py --auth-stdin
```

---

## 5. Scripts

### `check_connection.py`

Verifica login, capacidades (`X-GM-EXT-1`) y opcionalmente lista etiquetas y prueba una query.

```bash
python3 scripts/check_connection.py
python3 scripts/check_connection.py --query 'label:Facturas newer_than:1y' -n 10
```

### `list_senders.py`

Metadatos en TSV por stdout. Ideal para decidir antes de descargar nada.

```bash
python3 scripts/list_senders.py --query 'from:newsletter@ejemplo.com'
python3 scripts/list_senders.py --query 'label:Facturas' > facturas.tsv
```

Columnas: `msgid`, `thrid`, `date`, `from`, `subject`, `labels`.

### `fetch_raw.py`

Descarga los `.eml` crudos y mantiene un `manifest.json`. Idempotente por `X-GM-MSGID`:
relanzarlo no re-descarga lo que ya está (`--force` para redescargar).

```bash
python3 scripts/fetch_raw.py --query 'label:Newsletters' --slug newsletters
```

Flags: `--mailbox` (por defecto All Mail → INBOX), `--cache` (por defecto `.cache`), `--force`.

---

## 6. Extensiones IMAP de Gmail

Gmail expone `X-GM-EXT-1`, que resuelve los dos problemas clásicos de IMAP
(IDs inestables y etiquetas):

| Extensión | Para qué sirve |
|---|---|
| `X-GM-MSGID` | ID global e **inmutable** del mensaje → clave de idempotencia (no usar UID: cambia con expunge/carpeta) |
| `X-GM-THRID` | ID de hilo → agrupar "una nota por conversación" sin parsear `References`/`In-Reply-To` |
| `X-GM-LABELS` | etiquetas de Gmail como texto → mapean directo a `tags:` del frontmatter |
| `X-GM-RAW` | búsqueda con la **sintaxis exacta de Gmail** |

```python
# La query de la barra de Gmail, tal cual (entre comillas dobles):
M.search(None, 'X-GM-RAW', '"label:Facturas newer_than:1y has:attachment"')
```

---

## 7. Criterios de diseño

Los que ya están implementados o son decisiones firmes:

- **Idempotencia por `X-GM-MSGID`**, nunca por UID.
- **Búsqueda con `X-GM-RAW`**: se reutiliza la sintaxis de Gmail sin traducirla a mano.
- **`readonly=True` en todo `SELECT`**. Nada de `STORE`, `EXPUNGE`, `MOVE`, `DELETE`, `APPEND`.
- **Nombres de buzón localizados**: `[Gmail]/All Mail` se traduce según el idioma de la
  cuenta, así que se prueban varias variantes y se cae a `INBOX`.
- **Cabeceras MIME decodificadas** con `email.header.decode_header` (ver trampas en §7.1).
- **Escritura atómica** y sin sobrescribir en los scripts que escriben en el vault.

Para la fase de notas (aún no incluida):

- Una nota por hilo (`X-GM-THRID`), mensajes como secciones.
- HTML → Markdown, eliminando píxeles de tracking y preheaders.
- Adjuntos e imágenes inline a `attachments/`, reescribiendo `cid:` y sacando base64 a archivos.
- Frontmatter: `title, date, from, to, labels, message-id, thread-id, gmail-link`.
- `--dry-run` primero, a un directorio de pruebas, antes de tocar el vault.
- No tocar `.obsidian/` ni sobrescribir notas existentes.

### 7.1 Trampas ya encontradas

- `email.header.decode_header()` lanza `TypeError` si recibe **bytes** (Python 3.14):
  convertir a `str` antes (utf-8, fallback latin-1).
- Algunos remitentes codifican **dos veces** (`=3D=3FUTF-8...`): repetir la pasada
  mientras queden encoded-words, con tope de iteraciones.
- `X-GM-LABELS` llega como lista IMAP con nombres posiblemente citados y con caracteres
  no-ASCII: decodificar con `errors="replace"`, no asumir ASCII.
- Por SSH no hay TTY: el prompt de `security` y el `getpass` no funcionan. Pasar la
  clave por pipe con `--auth-stdin` o dejar el llavero desbloqueado.
- `security add-generic-password -w` debe ir **al final y sin valor** para que pregunte
  sin echo; con valor queda en `argv` (visible en `ps` y en el historial del shell).

---

## 8. Manejo de secretos

Un agente solo ve **lo que un comando imprime** (stdout/stderr). Si el valor entra en
una variable o en un pipe y el script lo consume sin imprimirlo, no aparece en el
contexto del modelo. Por eso:

**Prohibido:**

- `cat`/`read`/`grep` sobre `.env` o cualquier archivo con el secreto.
- `security find-generic-password ... -w` suelto en la línea de comandos de una herramienta.
- Pasar la clave en `argv` (`VAR='secreto' comando`) o pegarla en un chat.
- `set -x`, `echo` de variables de credencial, logging de la conexión.

**Patrón correcto** (el valor nunca se imprime):

```bash
security find-generic-password -s gmail-obsidian -a you@gmail.com -w \
  | python3 scripts/check_connection.py --auth-stdin
```

**Patrón fuerte — pipeline de dos fases:** la fase que toca red y secreto la ejecuta
el humano; el agente trabaja sobre lo descargado.

| Fase | Quién | Secreto | Red |
|---|---|---|---|
| `fetch` → `.eml`/JSON en `.cache/` | humano, en su terminal | sí | sí |
| `transform` → notas Markdown | agente | no | no |

**Límite real:** un proceso que corre como tu usuario *puede* leer el llavero. La
garantía es por construcción y auditoría, no criptográfica. Para exigir presencia
humana: `op read 'op://...' | script --auth-stdin` (Touch ID).

---

## 9. Plan B: OAuth y Takeout

- **OAuth desktop** con scope `https://www.googleapis.com/auth/gmail.readonly`:
  proyecto en console.cloud.google.com → habilitar Gmail API → credencial "Desktop app"
  → `credentials.json` → primer login en navegador genera `token.json` con refresh token.
  Más setup, sin secreto de larga vida en texto plano. Recomendable si el proyecto va a vivir años.
- **Google Takeout** para el histórico masivo (`.mbox`), IMAP solo para lo nuevo.
  Cero credenciales, pero es un snapshot estático y los archivos son enormes.

---

## 10. Estructura

```
Gmail2Obsidian/
├── README.md
├── AGENTS.md                 ← convenciones para sesiones de agente
├── LICENSE
├── pyproject.toml            ← configuración de ruff (solo desarrollo)
├── .github/workflows/ci.yml  ← lint, compilación y comprobación de secretos
├── .env.example              ← plantilla de credenciales
├── scripts/
│   ├── check_connection.py   ← verificación IMAP de solo lectura
│   ├── list_senders.py       ← inventario TSV de una query
│   └── fetch_raw.py          ← descarga .eml + manifest.json
│
│   ── ignorado por git (datos personales) ──
├── .cache/                   ← .eml crudos + caché de imágenes
├── .tmp-import/              ← notas generadas en pruebas
├── state/                    ← índices de importación
└── local/                    ← scripts específicos de cada vault/remitente
```

`local/` está en `.gitignore` a propósito: ahí van las piezas que dependen de **tu**
vault (plantilla de nota, nombres de carpeta, parsers de un boletín concreto).
El repo público se queda con lo genérico y reutilizable.

---

## 11. Desarrollo

El repo no tiene dependencias de ejecución. Para desarrollo solo hace falta `ruff`:

```bash
uvx ruff check scripts
uvx ruff format scripts
```

El CI (`.github/workflows/ci.yml`) corre en cada push y PR:

| Job | Qué hace |
|---|---|
| `Lint y compilación` | `ruff format --check`, `ruff check` y compilación en Python 3.11 / 3.12 / 3.13 |
| `Sin secretos en el árbol` | falla si `.env`, `credentials.json`, `token.json`, `.cache/`, `state/` o `local/` aparecen versionados, o si hay una contraseña de aplicación con pinta real |

Los scripts no se ejecutan en CI: necesitan credenciales de Gmail y eso no va en un runner.

---

## Licencia

MIT — ver [LICENSE](LICENSE).
