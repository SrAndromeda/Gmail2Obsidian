#!/usr/bin/env python3
"""Verifica el acceso IMAP de solo lectura a Gmail.

Uso:
    python3 scripts/check_connection.py
    python3 scripts/check_connection.py --query 'label:Facturas newer_than:1y' -n 10

Credenciales, en este orden (el primero que tenga valor gana):
    1. Variables de entorno GMAIL_USER / GMAIL_APP_PASSWORD
    2. Llavero de macOS (`security find-generic-password -s <service> -a <user> -w`)
    3. Archivo ~/.config/gmail-obsidian/.env
    4. Prompt interactivo (solo si hay TTY)

El servicio del llavero es configurable con GMAIL_KEYCHAIN_SERVICE.
El secreto nunca se imprime.

Solo lectura: nunca ejecuta STORE, EXPUNGE, MOVE ni DELETE.
"""

from __future__ import annotations

import argparse
import contextlib
import email.header
import getpass
import imaplib
import os
import re
import subprocess
import sys
from pathlib import Path

HOST = "imap.gmail.com"
PORT = 993
TIMEOUT = 30

ENV_FILE = Path.home() / ".config" / "gmail-obsidian" / ".env"
DEFAULT_KEYCHAIN_SERVICE = "gmail-obsidian"

# Gmail traduce el nombre de la carpeta "All Mail" a cada idioma, así que el
# literal "[Gmail]/All Mail" NO es portable. Se prueban las variantes conocidas
# y, si ninguna existe, se cae a INBOX. Un --mailbox explícito manda sobre todo.
ALL_MAIL_CANDIDATES = (
    "[Gmail]/All Mail",
    "[Gmail]/Todos",
    "[Gmail]/Tous les mails",
    "[Gmail]/Alle Nachrichten",
    "[Gmail]/Tutti i messaggi",
    "[Gmail]/Todos os e-mails",
    "[Gmail]/Wszystkie",
    "[Gmail]/Tüm Postalar",
)


# --------------------------------------------------------------------------- #
# Resolución de credenciales
# --------------------------------------------------------------------------- #
def load_env_file(path: Path) -> dict[str, str]:
    data: dict[str, str] = {}
    if not path.exists():
        return data
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        data[key.strip()] = value.strip().strip('"').strip("'")
    return data


def keychain_password(account: str, service: str | None = None) -> str | None:
    service = service or os.environ.get("GMAIL_KEYCHAIN_SERVICE") or DEFAULT_KEYCHAIN_SERVICE
    try:
        proc = subprocess.run(
            [
                "security",
                "find-generic-password",
                "-s",
                service,
                "-a",
                account,
                "-w",
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip() or None


def read_password_from_stdin() -> str | None:
    """Lee una línea de stdin. Devuelve None si stdin es un TTY o está vacío.

    Permite el patrón `security find-generic-password ... -w | script --auth-stdin`,
    en el que el secreto nunca se imprime ni pasa por argv.
    """
    if sys.stdin is None or sys.stdin.isatty():
        return None
    line = sys.stdin.readline().strip()
    return line or None


def resolve_credentials(user: str | None, stdin_password: str | None = None) -> tuple[str, str]:
    env = {
        **load_env_file(ENV_FILE),
        **{k: v for k, v in os.environ.items() if k.startswith("GMAIL_")},
    }
    # El entorno GANA sobre el archivo: permite sobrescribir sin editar nada.
    user = user or os.environ.get("GMAIL_USER") or env.get("GMAIL_USER")

    # Prioridad: stdin (--auth-stdin) > entorno > llavero > .env (texto plano, último recurso).
    password = stdin_password or os.environ.get("GMAIL_APP_PASSWORD")
    if not password and user:
        password = keychain_password(user)
    if not password:
        password = env.get("GMAIL_APP_PASSWORD") or None

    if not user:
        sys.exit(
            "Falta GMAIL_USER. Defínelo en ~/.config/gmail-obsidian/.env, "
            "en el entorno o con --user."
        )
    if not password:
        if sys.stdin.isatty():
            password = getpass.getpass(f"Contraseña de aplicación para {user}: ")
        else:
            sys.exit(
                "Falta GMAIL_APP_PASSWORD. Defínelo en ~/.config/gmail-obsidian/.env, "
                "en el llavero o en el entorno."
            )
    return user, password


# --------------------------------------------------------------------------- #
# Utilidades
# --------------------------------------------------------------------------- #
ENCODED_WORD_RE = re.compile(r"=\?[^?]+\?[bBqQ]\?")


def _decode_once(text: str) -> str:
    """Una pasada de decode_header sobre un header YA en str."""
    try:
        parts = email.header.decode_header(text)
    except (TypeError, ValueError, LookupError):
        return text
    out: list[str] = []
    for chunk, charset in parts:
        if isinstance(chunk, bytes):
            try:
                out.append(chunk.decode(charset or "utf-8", errors="replace"))
            except (LookupError, UnicodeDecodeError):
                out.append(chunk.decode("utf-8", errors="replace"))
        else:
            out.append(chunk)
    return "".join(out)


def decode_mime_header(raw: bytes | str) -> str:
    """Decodifica cabeceras MIME. Acepta bytes o str.

    Notas de campo:
      - decode_header() revienta con TypeError si le pasas bytes (Python 3.14).
      - Hay remitentes que codifican dos veces (=?UTF-8?q?=3D=3FUTF-8...), así que
        se repite la pasada hasta 3 veces mientras queden encoded-words.
    """
    if isinstance(raw, bytes):
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("latin-1")
    else:
        text = raw

    result = _decode_once(text)
    for _ in range(2):
        if not ENCODED_WORD_RE.search(result):
            break
        again = _decode_once(result)
        if again == result:
            break
        result = again
    return " ".join(result.split())


def quote_mailbox(name: str) -> str:
    return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'


def select_mailbox(conn: imaplib.IMAP4, requested: str | None = None) -> str | None:
    """Selecciona un buzón en solo lectura y devuelve su nombre real.

    Sin `requested`, busca "All Mail" en sus variantes localizadas y cae a INBOX
    (en Gmail INBOX siempre existe). Con `requested` no hay fallback silencioso:
    si no existe devuelve None, para no importar del buzón equivocado.
    """
    if requested:
        typ, _ = conn.select(quote_mailbox(requested), readonly=True)
        return requested if typ == "OK" else None
    for name in (*ALL_MAIL_CANDIDATES, "INBOX"):
        typ, _ = conn.select(quote_mailbox(name), readonly=True)
        if typ == "OK":
            return name
    return None


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main() -> int:
    parser = argparse.ArgumentParser(description="Verifica el acceso IMAP de solo lectura a Gmail.")
    parser.add_argument("--user", help="Dirección de Gmail (por defecto GMAIL_USER).")
    parser.add_argument(
        "--query", help="Query en sintaxis Gmail (X-GM-RAW) para probar la búsqueda."
    )
    parser.add_argument(
        "-n", "--num", type=int, default=10, help="Cuántos mensajes mostrar de la query."
    )
    parser.add_argument("--no-labels", action="store_true", help="No listar etiquetas.")
    parser.add_argument(
        "--auth-stdin",
        action="store_true",
        help="Lee la contraseña de una línea de stdin (para pipes; nunca se imprime).",
    )
    args = parser.parse_args()

    user, password = resolve_credentials(
        args.user, read_password_from_stdin() if args.auth_stdin else None
    )

    print(f"→ Conectando a {HOST}:{PORT} como {user} ...", flush=True)
    try:
        conn = imaplib.IMAP4_SSL(HOST, PORT, timeout=TIMEOUT)
    except OSError as exc:
        print(f"✗ No se pudo conectar: {exc}", file=sys.stderr)
        return 1

    try:
        try:
            conn.login(user, password)
        except imaplib.IMAP4.error as exc:
            print(f"✗ Login rechazado: {exc}", file=sys.stderr)
            print(
                "  Revisa: contraseña de aplicación (16 chars, sin espacios), "
                "2FA activo, IMAP habilitado.",
                file=sys.stderr,
            )
            print(
                "  Fuente usada: entorno > llavero > ~/.config/gmail-obsidian/.env", file=sys.stderr
            )
            return 1

        print("✓ Login OK")

        caps = conn.capabilities
        has_gm_ext = "X-GM-EXT-1" in caps
        estado = "sí" if has_gm_ext else "NO"
        print(f"{'✓' if has_gm_ext else '✗'} Extensiones Gmail (X-GM-EXT-1): {estado}")
        if not has_gm_ext:
            print(
                "  Aviso: sin X-GM-MSGID/THRID/LABELS/RAW el importador no podrá "
                "usar el diseño previsto.",
                file=sys.stderr,
            )

        typ, data = conn.select("INBOX", readonly=True)
        if typ != "OK":
            print(f"✗ SELECT INBOX falló: {data}", file=sys.stderr)
            print(
                "  ¿Está IMAP habilitado en Gmail → Ajustes → Reenvío y POP/IMAP?", file=sys.stderr
            )
            return 1
        total = data[0].decode() if data and data[0] else "?"
        print(f"✓ INBOX seleccionado (readonly), {total} mensajes")

        if not args.no_labels:
            typ, data = conn.list()
            if typ == "OK" and data:
                labels = []
                for raw in data:
                    if not isinstance(raw, bytes):
                        continue
                    m = re.search(rb'"([^"]*)"\s*$', raw)
                    if m:
                        labels.append(m.group(1).decode("utf-8", errors="replace"))
                print(f"✓ {len(labels)} etiquetas/carpetas:")
                for name in labels[:40]:
                    print(f"    - {name}")
                if len(labels) > 40:
                    print(f"    ... y {len(labels) - 40} más")

        if args.query:
            print(f"\n→ Probando búsqueda X-GM-RAW: {args.query!r}")
            typ, data = conn.search(None, "X-GM-RAW", quote_mailbox(args.query))
            if typ != "OK":
                print(f"✗ Búsqueda falló: {data}", file=sys.stderr)
                return 1
            ids = data[0].split() if data and data[0] else []
            print(f"✓ {len(ids)} mensajes coinciden")

            for msg_id in ids[-args.num :]:
                typ, fetched = conn.fetch(
                    msg_id,
                    "(X-GM-MSGID X-GM-THRID BODY.PEEK[HEADER.FIELDS (SUBJECT FROM DATE)])",
                )
                if typ != "OK" or not fetched:
                    continue
                blob = b""
                for item in fetched:
                    if isinstance(item, tuple):
                        blob += item[0] + b"\n" + item[1]
                    elif isinstance(item, bytes):
                        blob += item + b"\n"

                msgid = re.search(rb"X-GM-MSGID (\d+)", blob)
                thrid = re.search(rb"X-GM-THRID (\d+)", blob)
                subj = re.search(rb"^Subject:\s*(.*)$", blob, re.MULTILINE)
                frm = re.search(rb"^From:\s*(.*)$", blob, re.MULTILINE)
                date = re.search(rb"^Date:\s*(.*)$", blob, re.MULTILINE)

                print(
                    f"\n  MSGID {msgid.group(1).decode() if msgid else '?'}  "
                    f"THRID {thrid.group(1).decode() if thrid else '?'}"
                )
                print(f"    From : {decode_mime_header(frm.group(1)) if frm else '?'}")
                print(f"    Date : {decode_mime_header(date.group(1)) if date else '?'}")
                print(f"    Subj : {decode_mime_header(subj.group(1)) if subj else '?'}")

        print("\n✓ Verificación completa. Nada fue modificado (solo lectura).")
        return 0
    finally:
        with contextlib.suppress(imaplib.IMAP4.error, OSError):
            conn.logout()


if __name__ == "__main__":
    raise SystemExit(main())
