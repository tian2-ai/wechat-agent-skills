#!/usr/bin/env python3
"""Import or query local Android exports. No network or device access."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3
import sys

from archive import CATEGORIES, storage, sync
from snapshot import require
from reader import day_start

QUERIES = {
    "attachments": """SELECT a.msg_k AS id,m.chat,m.server_id,m.ts,a.category,a.slot,
        a.expected,a.status,a.sha256,a.size FROM message_attachments a
        JOIN messages m ON m.k=a.msg_k WHERE a.source=?""",
    "contacts": "SELECT username,nickname,remark,verifyFlag FROM android_contacts WHERE source=?",
    "favorites": "SELECT localId,type,updateTime FROM android_favorites WHERE source=?",
    "pushes": "SELECT k,chat,server_id,ts FROM biz_messages WHERE source=?",
}
ORDER = {"attachments": "m.ts DESC,a.msg_k,a.category,a.slot", "contacts": "username",
         "favorites": "updateTime DESC,localId", "pushes": "ts DESC,k"}


def read(root, args):
    with closing(sqlite3.connect((root / "archive.db").as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        run = db.execute("""SELECT generation,checked_at,rows_seen FROM android_exports
                          JOIN runs USING(source) WHERE source=?""", (args.source,)).fetchone()
        require(run, "Unknown Android source")
        meta = dict(run, source=args.source)
        if args.command == "check":
            result = storage.check(root)
            require(db.execute("SELECT 1 FROM observations WHERE source=?", (args.source,)).fetchone(),
                    "No Android observations")
            for row in db.execute("""SELECT DISTINCT a.sha256,a.size FROM message_attachments a
                                   WHERE a.source=? AND a.status='archived'""", (args.source,)):
                sha, size = row
                require(re.fullmatch("[0-9a-f]{64}", sha), "Invalid object identifier")
                obj = root / "objects" / sha[:2] / sha
                require(obj.stat().st_size == size and storage.sha(obj) == sha,
                        "Attachment hash or size mismatch")
            counts = dict(db.execute("""SELECT status,count(*) FROM message_attachments
                                      WHERE source=? GROUP BY status""", (args.source,)))
            return {**result, **meta, "attachments": counts}
        sql = QUERIES[args.command]
        values = [args.source]
        if args.command == "attachments":
            for field in ("chat", "category", "status", "msg_k"):
                value = getattr(args, field)
                if value is not None:
                    sql += " AND " + field + "=?"
                    values.append(value)
            for date, condition in ((args.since, ">="), (args.until, "<")):
                if date:
                    sql += " AND m.ts" + condition + "?"
                    values.append(day_start(date))
            if args.since and args.until:
                require(day_start(args.since) < day_start(args.until), "Invalid date range")
        if args.command == "favorites" and args.include_text:
            sql = sql.replace("SELECT localId", "SELECT xml,localId")
        require(0 < args.limit <= 100 and args.offset >= 0, "Check page bounds")
        sql += " ORDER BY " + ORDER[args.command] + " LIMIT ? OFFSET ?"
        rows = db.execute(sql, (*values, args.limit + 1, args.offset)).fetchall()
        return {**meta, "items": [dict(row) for row in rows[:args.limit]], "has_more": len(rows) > args.limit}


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("--source", default="android")
    sub = parser.add_subparsers(dest="command", required=True)
    job = sub.add_parser("sync")
    job.add_argument("--bundle", type=Path, required=True)
    job.add_argument("--account", required=True)
    sub.add_parser("check")
    for name in QUERIES:
        query = sub.add_parser(name)
        query.add_argument("--limit", type=int, default=20)
        query.add_argument("--offset", type=int, default=0)
        if name == "attachments":
            query.add_argument("--chat")
            query.add_argument("--since")
            query.add_argument("--until")
            query.add_argument("--msg-k")
            query.add_argument("--category", choices=sorted(CATEGORIES))
            query.add_argument("--status", choices=["archived", "partial", "not_downloaded", "unverified"])
        if name == "favorites":
            query.add_argument("--include-text", action="store_true")
    args = parser.parse_args()
    root = args.home.expanduser().resolve()
    try:
        require(re.fullmatch(r"android(?:-[a-z0-9_-]+)?", args.source), "Use android or android-NAME")
        if args.command == "sync":
            result = sync(root, args.bundle.expanduser().resolve(strict=True), args.account, args.source)
        else:
            result = read(root, args)
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, OverflowError) as exc:
        if isinstance(exc, PermissionError):
            error = "No read/write permission. Check authorized export and private destination."
        elif isinstance(exc, OSError):
            error = "Missing input, unsafe link or filesystem error. Check bundle, home and media."
        elif isinstance(exc, (sqlite3.Error, TypeError, KeyError, OverflowError)):
            error = "Invalid or locked database. Check readable Android export v1 schema and IDs."
        elif isinstance(exc, (UnicodeError, json.JSONDecodeError)):
            error = "Invalid export encoding or JSON"
        else:
            error = str(exc)
        print(json.dumps({"ok": False, "error": error}))
        return 1
    print(json.dumps({"ok": True, **result}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
