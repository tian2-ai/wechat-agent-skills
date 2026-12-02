#!/usr/bin/python3
"""Bounded JSON queries for the local WeChat archive and its read-only snapshots."""
import argparse
from contextlib import closing
from datetime import date, datetime, time as clock_time, timedelta
import hashlib
import html
import importlib.util
import json
from pathlib import Path
import re
import sqlite3
import sys
import time
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

BASE = Path.home() / ".wechat-agent"
TZ = ZoneInfo("Asia/Shanghai")
SCHEMA_VERSION = 1


def connect(name, snapshot=False):
    # Immutable is only used for standalone files published by atomic rename.
    path = BASE / name
    if snapshot and any(Path(str(path) + suffix).exists() for suffix in ("-wal", "-shm")):
        raise ValueError("Expected a standalone snapshot")
    uri = path.as_uri() + ("?mode=ro&immutable=1" if snapshot else "?mode=ro")
    db = sqlite3.connect(uri, uri=True, timeout=3)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    return db


def scrub(value, size=600):
    if not value:
        return ""
    value = str(value)
    for _ in range(4):
        decoded = html.unescape(value)
        if decoded == value:
            break
        value = decoded
    # Plain-text rows can still contain quoted XML. Suppress the payload.
    if re.search(r"<[!?/]?[A-Za-z_][^<>]*>", value):
        return "[结构化内容省略]"
    value = re.sub(r"sk-[A-Za-z0-9_-]{16,}|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|AIza[A-Za-z0-9_-]{30,}", "[已脱敏]", value)
    value = re.sub(r"\s+", " ", value).strip()
    return value if len(value) <= size else value[:size] + "…"



def stamp(ts):
    return datetime.fromtimestamp(ts, TZ).isoformat() if ts else None


def freshness(ts, max_age):
    return {"checked_at": stamp(ts), "state": (
        "unknown" if not ts else "recent" if 0 <= time.time() - ts <= max_age else "stale"
    )}


def health(name, field, max_age):
    try:
        data = json.loads((BASE / name).read_text())
        result = freshness(data.get("checked_at"), max_age)
        result["evidence"] = data.get(field)
        return result
    except (OSError, ValueError, TypeError, OverflowError):
        return freshness(None, max_age)


def archive_meta(db):
    completed = health("sync-health.json", "rows_seen", 3600)
    try:
        latest = json.loads((BASE / "sync-attempt.json").read_text()).get("state")
    except (OSError, ValueError, TypeError):
        latest = None
    return {
        "scope": "normalized local archive",
        "access": "cached_read_only",
        "last_successful_import": completed,
        "last_import_attempt": latest,
    }


def status(db):
    result = dict(db.execute(
        "SELECT count(*) AS messages, count(DISTINCT chat) AS chats, "
        "count(DISTINCT account) AS accounts, min(ts) AS first_ts, max(ts) AS last_ts FROM messages"
    ).fetchone())
    result.update(first_message_at=stamp(result.pop("first_ts")), last_message_at=stamp(result.pop("last_ts")))
    result["file_versions"], result["unique_file_objects"] = db.execute(
        "SELECT count(*),count(DISTINCT sha256) FROM files"
    ).fetchone()
    result["observations_by_source"] = dict(db.execute(
        "SELECT source,count(*) FROM observations GROUP BY source"
    ))
    result["last_verified_backup"] = health("backup-health.json", "restored_messages", 30 * 3600)
    return result


def contact_names():
    try:
        with closing(connect("decrypted/contact/contact.db", snapshot=True)) as db:
            result = {r["username"]: (r["remark"], r["nick_name"], r["alias"])
                      for r in db.execute("SELECT username,remark,nick_name,alias FROM contact")}
    except (sqlite3.Error, ValueError):
        result = {}
        contact_state = "unavailable"
    else:
        contact_state = "available"
    result["filehelper"] = ("文件传输助手", "", "")
    return result, contact_state


def chats(db, args):
    names, contact_state = contact_names()
    needle = args.name.casefold() if args.name else ""
    rows = db.execute(
        "SELECT account,chat,count(*) AS messages,max(ts) AS last_ts "
        "FROM messages GROUP BY account,chat ORDER BY last_ts DESC,account,chat"
    )
    items = []
    for account, chat, count, last_ts in rows:
        if args.account and args.account != account:
            continue
        candidates = [scrub(value, 120) for value in names.get(chat, ()) if value]
        if needle and not any(needle in value.casefold() for value in [chat] + candidates):
            continue
        items.append({"account": account, "chat": chat, "display": next(iter(candidates), chat),
                      "messages": count, "last_message_at": stamp(last_ts)})
        if len(items) > args.limit:
            break
    return {"items": items[:args.limit], "has_more": len(items) > args.limit,
            "contact_names": contact_state}


def day_start(value):
    parsed = date.fromisoformat(value)
    return int(datetime.combine(parsed, clock_time.min, TZ).timestamp())


def message_scope(db, args):
    where, values = [], []
    if args.account:
        where.append("account = ?")
        values.append(args.account)
    if args.chat:
        where.append("chat = ?")
        values.append(args.chat)
        if not args.account and db.execute(
                "SELECT count(DISTINCT account) FROM messages WHERE chat=?", (args.chat,)).fetchone()[0] > 1:
            raise ValueError("This chat exists in more than one account. Specify --account.")
    if args.since:
        where.append("ts >= ?")
        values.append(day_start(args.since))
    if args.until:
        where.append("ts < ?")
        values.append(day_start(args.until))
    if args.since and args.until and day_start(args.since) >= day_start(args.until):
        raise ValueError("--until must be after --since")
    return where, values


def message_page(db, args):
    where, values = message_scope(db, args)
    if args.command == "search":
        # Literal search is predictable for Chinese phrases and punctuation.
        where.extend(["(local_type & 4294967295) = 1", "instr(content, ?) > 0"])
        values.append(args.query)
    fingerprint = hashlib.sha256(json.dumps([where, values]).encode()).hexdigest()[:20]
    if args.cursor:
        try:
            scope, before_ts, before_id = json.loads(args.cursor)
            if scope != fingerprint or not isinstance(before_ts, int) or not isinstance(before_id, str):
                raise ValueError
        except (ValueError, TypeError):
            raise ValueError("Invalid cursor or query scope changed") from None
        where.append("(ts,k) < (?,?)")
        values.extend((before_ts, before_id))
    rows = db.execute(
        "SELECT k,account,chat,server_id,ts,sender,is_send,local_type,content "
        "FROM messages WHERE " + " AND ".join(where) + " ORDER BY ts DESC,k DESC LIMIT ?",
        values + [args.limit + 1],
    ).fetchall()
    items = []
    for row in rows[:args.limit]:
        typ = (row["local_type"] or 0) & 0xffffffff
        items.append({
            "id": row["k"], "account": row["account"], "chat": row["chat"],
            "server_id": str(row["server_id"]) if row["server_id"] is not None else None,
            "time": stamp(row["ts"]), "sender": row["sender"],
            "direction": {0: "incoming", 1: "outgoing"}.get(row["is_send"], "unknown"),
            "type": typ, "subtype": (row["local_type"] or 0) >> 32,
            "text": scrub(row["content"]) if typ == 1 and not args.metadata_only else None,
        })
    cursor = None
    if len(rows) > args.limit:
        edge = rows[args.limit - 1]
        cursor = json.dumps([fingerprint, edge["ts"], edge["k"]], separators=(",", ":"))
    return {"items": items, "next_cursor": cursor, "order": "newest_first"}


def article_url(value):
    try:
        parsed = urlsplit(value.strip())
        if (parsed.scheme not in ("http", "https") or parsed.netloc != "mp.weixin.qq.com"
                or not re.fullmatch(r"/s(?:/[A-Za-z0-9_\-]+)?/?", parsed.path)):
            return None
        fields = [(k, v) for k, v in parse_qsl(parsed.query)
                  if k in {"__biz", "mid", "idx", "sn"} and re.fullmatch(r"[A-Za-z0-9+/=_\-]{1,128}", v)]
        if parsed.path.rstrip("/") == "/s" and not {"__biz", "mid", "idx"} <= {k for k, _ in fields}:
            return None
        return urlunsplit(("https", "mp.weixin.qq.com", parsed.path, urlencode(fields), ""))
    except ValueError:
        return None


def inbox(args):
    with closing(connect("inbox.db")) as db:
        db.execute("BEGIN")
        sync = db.execute("SELECT checked_at,source_count FROM sync_state WHERE id=1").fetchone()
        filters, values = [], []
        for field, value in (("kind", args.kind), ("status", args.status)):
            if value != "all":
                filters.append(field + "=?")
                values.append(value)
        where = " WHERE " + " AND ".join(filters) if filters else ""
        count = db.execute("SELECT count(*) FROM items" + where, values).fetchone()[0]
        rows = db.execute("SELECT id,ts,kind,title,url,status FROM items" + where +
                          " ORDER BY ts DESC,id DESC LIMIT ? OFFSET ?", values + [args.limit, args.offset]).fetchall()
    return {"source": "filehelper", "total": count, "has_more": count > args.offset + len(rows),
            "offset": args.offset, "sync": freshness(sync["checked_at"] if sync else None, 3600),
            "items": [{"id": r["id"], "time": stamp(r["ts"]), "kind": r["kind"],
                       "title": scrub(r["title"], 240), "article_url": article_url(r["url"]),
                       "status": r["status"]} for r in rows]}


def favorites(args):
    name = "decrypted/favorite/favorite.db"
    with closing(connect(name, snapshot=True)) as db:
        where = " WHERE type=5" if args.links else ""
        count = db.execute("SELECT count(*) FROM fav_db_item" + where).fetchone()[0]
        rows = db.execute("SELECT local_id,server_id,type,update_time,star,content FROM fav_db_item" + where +
                          " ORDER BY update_time DESC,local_id DESC LIMIT ? OFFSET ?", (args.limit, args.offset)).fetchall()
    items = []
    for row in rows:
        title, url, text = "", None, None
        try:
            if len(row["content"] or "") <= 1_000_000:
                root = ET.fromstring(row["content"] or "")
                title = root.findtext("weburlitem/pagetitle") or root.findtext("title") or ""
                url = article_url(root.findtext("weburlitem/clean_url") or "")
                if not url:
                    url = article_url(root.findtext("source/link") or "")
                if args.include_text and row["type"] == 1:
                    text = scrub(root.findtext("desc"), 600)
        except (ET.ParseError, ValueError, TypeError):
            pass
        items.append({"local_id": str(row["local_id"]), "server_id": str(row["server_id"] or 0),
                      "type": row["type"], "updated_at": stamp(row["update_time"]),
                      "star": row["star"], "title": scrub(title, 240), "article_url": url, "text": text})
    return {"source": "native_favorites_snapshot", "snapshot_mtime": stamp((BASE / name).stat().st_mtime),
            "total": count, "has_more": count > args.offset + len(items),
            "offset": args.offset, "items": items}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("status", "chats", "messages", "search", "inbox", "favorites"):
        command = sub.add_parser(name)
        if name != "status":
            command.add_argument("--limit", type=int, default=20)
        if name == "chats":
            command.add_argument("--name")
        if name in ("chats", "messages", "search"):
            command.add_argument("--account")
        if name in ("messages", "search"):
            command.add_argument("--chat", required=name == "messages")
            command.add_argument("--since", help="Inclusive YYYY-MM-DD in Asia/Shanghai")
            command.add_argument("--until", help="Exclusive YYYY-MM-DD in Asia/Shanghai")
            command.add_argument("--cursor")
            command.add_argument("--metadata-only", action="store_true")
        if name == "search":
            command.add_argument("query")
        if name == "inbox":
            command.add_argument("--kind", choices=("all", "link", "attachment", "app", "text", "other"), default="all")
            command.add_argument("--status", choices=("all", "pending", "done"), default="pending")
        if name in ("inbox", "favorites"):
            command.add_argument("--offset", type=int, default=0)
        if name == "favorites":
            command.add_argument("--include-text", action="store_true")
            command.add_argument("--links", action="store_true")
    export = sub.add_parser("export-chatlab", help="Export one conversation as a local ChatLab JSONL file")
    export.add_argument("--chat", required=True, help="Exact conversation ID from chats")
    export.add_argument("--account")
    export.add_argument("--since", help="Inclusive YYYY-MM-DD in Asia/Shanghai")
    export.add_argument("--until", help="Exclusive YYYY-MM-DD in Asia/Shanghai")
    export.add_argument("--output", required=True, type=Path, help="New .jsonl file in an existing directory")
    export.add_argument("--metadata-only", action="store_true", help="Omit message bodies")
    args = parser.parse_args(argv)
    if hasattr(args, "limit") and not 1 <= args.limit <= 100:
        parser.error("--limit must be 1–100")
    if hasattr(args, "offset") and args.offset < 0:
        parser.error("--offset must be nonnegative")
    if args.command == "search":
        args.query = args.query.strip()
        if not 1 <= len(args.query) <= 120:
            parser.error("search term must be 1–120 characters")
        if not args.chat and not args.since:
            parser.error("global search requires --since")
    try:
        payload = run(args)
    except (OSError, sqlite3.Error, ValueError, OverflowError) as exc:
        print(json.dumps({"ok": False, "schema_version": SCHEMA_VERSION,
                          "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, "schema_version": SCHEMA_VERSION, **payload}, ensure_ascii=False))
    return 0


def run(args):
    if args.command == "inbox":
        return inbox(args)
    if args.command == "favorites":
        return favorites(args)
    with closing(connect("archive.db")) as db:
        db.execute("BEGIN")
        if args.command == "export-chatlab":
            from chatlab_export import export_chatlab

            return export_chatlab(db, args)
        meta = archive_meta(db)
        if args.command == "status":
            result = status(db)
        elif args.command == "chats":
            result = chats(db, args)
        else:
            result = message_page(db, args)
    return {"meta": meta, **result}

