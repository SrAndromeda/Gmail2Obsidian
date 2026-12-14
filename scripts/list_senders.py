#!/usr/bin/env python3
"""Lista metadatos (MSGID/THRID/Date/From/Subject/Labels) de los mensajes que
casan con una query Gmail, en TSV por stdout. Útil para ver qué hay antes de
importar nada.

Uso:
    python3 scripts/list_senders.py --query 'from:alguien@ejemplo.com'
    python3 scripts/list_senders.py --query 'label:Facturas newer_than:1y' > facturas.tsv

Busca en "All Mail" (nombre localizado, se prueban variantes) para no depender
de que el mensaje conserve la etiqueta. Solo lectura.
"""

from __future__ import annotations

import argparse
import contextlib
import imaplib
import re
import sys

from check_connection import (
    HOST,
    PORT,
    decode_mime_header,
    quote_mailbox,
    read_password_from_stdin,
    resolve_credentials,
    select_mailbox,
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", default=None)
    ap.add_argument("--query", required=True)
    ap.add_argument(
        "--mailbox", default=None, help="Buzón concreto (por defecto, All Mail o INBOX)"
    )
    ap.add_argument("--auth-stdin", action="store_true", help="Lee la contraseña de stdin (pipes)")
    args = ap.parse_args()

    user, password = resolve_credentials(
        args.user, read_password_from_stdin() if args.auth_stdin else None
    )
    conn = imaplib.IMAP4_SSL(HOST, PORT, timeout=60)
    try:
        conn.login(user, password)
        mailbox = select_mailbox(conn, args.mailbox)
        if not mailbox:
            print(f"✗ no se pudo abrir el buzón {args.mailbox!r}", file=sys.stderr)
            return 1

        typ, data = conn.search(None, "X-GM-RAW", quote_mailbox(args.query))
        ids = data[0].split() if typ == "OK" and data and data[0] else []
        print(f"# {len(ids)} mensajes para query {args.query!r}", file=sys.stderr)

        rows = []
        for i in range(0, len(ids), 25):
            chunk = b",".join(ids[i : i + 25])
            typ, fetched = conn.fetch(
                chunk,
                "(X-GM-MSGID X-GM-THRID X-GM-LABELS BODY.PEEK[HEADER.FIELDS (SUBJECT FROM DATE)])",
            )
            if typ != "OK":
                continue
            for item in fetched:
                if not isinstance(item, tuple):
                    continue
                head, body = item
                gid = re.search(rb"X-GM-MSGID (\d+)", head)
                thr = re.search(rb"X-GM-THRID (\d+)", head)
                labs = re.search(rb"X-GM-LABELS \(([^)]*)\)", head)
                subj = re.search(rb"^Subject:\s*(.*)$", body, re.MULTILINE)
                frm = re.search(rb"^From:\s*(.*)$", body, re.MULTILINE)
                date = re.search(rb"^Date:\s*(.*)$", body, re.MULTILINE)
                rows.append(
                    {
                        "msgid": gid.group(1).decode() if gid else "",
                        "thrid": thr.group(1).decode() if thr else "",
                        "date": decode_mime_header(date.group(1)) if date else "",
                        "from": decode_mime_header(frm.group(1)) if frm else "",
                        "subject": decode_mime_header(subj.group(1)) if subj else "",
                        "labels": labs.group(1).decode("utf-8", errors="replace") if labs else "",
                    }
                )

        for r in rows:
            print(
                "\t".join([r["msgid"], r["thrid"], r["date"], r["from"], r["subject"], r["labels"]])
            )
        return 0
    finally:
        with contextlib.suppress(imaplib.IMAP4.error, OSError):
            conn.logout()


if __name__ == "__main__":
    raise SystemExit(main())
