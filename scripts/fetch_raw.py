#!/usr/bin/env python3
"""Descarga (solo lectura) los mensajes de una query Gmail como .eml crudos
en .cache/<slug>/, junto a un manifest.json con sus metadatos.

Uso:
    python3 scripts/fetch_raw.py --query 'from:alguien@ejemplo.com' --slug ejemplo

Busca en "All Mail" para no depender de que el mensaje siga con su etiqueta.
El nombre de esa carpeta está localizado, así que se prueban varias variantes
(ver ALL_MAIL_CANDIDATES). Usa --mailbox para forzar una concreta.

Lee el secreto con el mismo orden que check_connection.py
(entorno > llavero > .env) y nunca lo imprime.
"""

from __future__ import annotations

import argparse
import contextlib
import email
import email.utils
import hashlib
import imaplib
import json
import re
import sys
from datetime import datetime
from pathlib import Path

from check_connection import (
    HOST,
    PORT,
    decode_mime_header,
    quote_mailbox,
    read_password_from_stdin,
    resolve_credentials,
    select_mailbox,
)


def _manifest_sort_key(entry: dict) -> datetime:
    """Ordena por fecha; una fecha rara no debe tumbar el manifest."""
    try:
        return email.utils.parsedate_to_datetime(entry.get("date", ""))
    except (TypeError, ValueError):
        return datetime.min


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", default=None)
    ap.add_argument("--query", required=True)
    ap.add_argument("--slug", required=True)
    ap.add_argument(
        "--mailbox", default=None, help="Buzón concreto (por defecto, All Mail o INBOX)"
    )
    ap.add_argument("--auth-stdin", action="store_true", help="Lee la contraseña de stdin (pipes)")
    ap.add_argument("--cache", default=".cache")
    ap.add_argument("--force", action="store_true", help="Redescargar aunque el .eml exista")
    args = ap.parse_args()

    out_dir = Path(args.cache) / args.slug
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / "manifest.json"
    manifest: list[dict] = json.loads(manifest_path.read_text()) if manifest_path.exists() else []
    known = {m["msgid"] for m in manifest}

    user, password = resolve_credentials(
        args.user, read_password_from_stdin() if args.auth_stdin else None
    )
    conn = imaplib.IMAP4_SSL(HOST, PORT, timeout=120)
    try:
        conn.login(user, password)
        mailbox = select_mailbox(conn, args.mailbox)
        if not mailbox:
            print(f"✗ no se pudo abrir el buzón {args.mailbox!r}", file=sys.stderr)
            return 1
        print(f"→ buzón: {mailbox}", file=sys.stderr)
        typ, data = conn.search(None, "X-GM-RAW", quote_mailbox(args.query))
        uids = data[0].split() if typ == "OK" and data and data[0] else []
        print(f"→ {len(uids)} mensajes para {args.query!r}", file=sys.stderr)

        added = 0
        for uid in uids:
            typ, fetched = conn.fetch(uid, "(X-GM-MSGID X-GM-THRID X-GM-LABELS RFC822)")
            if typ != "OK" or not fetched:
                print(f"  ✗ fetch falló para uid {uid!r}", file=sys.stderr)
                continue
            head = raw = b""
            for item in fetched:
                if isinstance(item, tuple):
                    head += item[0] or b""
                    raw = item[1] or b""
            gid_m = re.search(rb"X-GM-MSGID (\d+)", head)
            if not gid_m or not raw:
                print(f"  ✗ sin MSGID/RFC822 para uid {uid!r}", file=sys.stderr)
                continue
            msgid = gid_m.group(1).decode()
            if msgid in known and not args.force:
                continue

            eml_path = out_dir / f"{msgid}.eml"
            eml_path.write_bytes(raw)

            msg = email.message_from_bytes(raw)
            manifest = [m for m in manifest if m["msgid"] != msgid]
            manifest.append(
                {
                    "msgid": msgid,
                    "thrid": (
                        re.search(rb"X-GM-THRID (\d+)", head).group(1).decode()
                        if re.search(rb"X-GM-THRID (\d+)", head)
                        else ""
                    ),
                    "labels": (
                        re.search(rb"X-GM-LABELS \(([^)]*)\)", head)
                        .group(1)
                        .decode("utf-8", errors="replace")
                        if re.search(rb"X-GM-LABELS \(([^)]*)\)", head)
                        else ""
                    ),
                    "date": decode_mime_header(msg.get("Date", "")),
                    "subject": decode_mime_header(msg.get("Subject", "")),
                    "from": decode_mime_header(msg.get("From", "")),
                    "to": decode_mime_header(msg.get("To", "")),
                    "message_id": (msg.get("Message-ID") or "").strip(),
                    "sha1": hashlib.sha1(raw).hexdigest(),
                    "file": eml_path.name,
                }
            )
            added += 1
            print(f"  ✓ {manifest[-1]['date']}  {manifest[-1]['subject'][:70]}", file=sys.stderr)

        manifest.sort(key=_manifest_sort_key)
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
        print(f"✓ {added} nuevos, {len(manifest)} en el manifest → {out_dir}", file=sys.stderr)
        return 0
    finally:
        with contextlib.suppress(imaplib.IMAP4.error, OSError):
            conn.logout()


if __name__ == "__main__":
    raise SystemExit(main())
