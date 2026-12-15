"""Merge a validated Android export into the sibling wechat-agent archive."""
from contextlib import closing, ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import time

from snapshot import DATABASES, digest_copy, regular, require, resolve, stage

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "wechat-agent/scripts"))
import inbox
import message_store
import storage

SCHEMA = """
CREATE TABLE IF NOT EXISTS android_exports(
 source TEXT PRIMARY KEY, generation INTEGER, account TEXT);
CREATE TABLE IF NOT EXISTS android_contacts(
 source TEXT, username TEXT, nickname TEXT, remark TEXT, verifyFlag INTEGER,
 PRIMARY KEY(source,username));
CREATE TABLE IF NOT EXISTS android_favorites(
 source TEXT, localId INTEGER, type INTEGER, updateTime INTEGER, xml TEXT,
 PRIMARY KEY(source,localId));
CREATE TABLE IF NOT EXISTS biz_messages(
 source TEXT, k TEXT, chat TEXT, server_id TEXT, ts INTEGER, raw_hash TEXT,
 PRIMARY KEY(source,k));
CREATE TABLE IF NOT EXISTS message_attachments(
 source TEXT, msg_k TEXT, category TEXT, slot INTEGER, path TEXT,
 expected INTEGER, status TEXT, sha256 TEXT, size INTEGER,
 PRIMARY KEY(source,msg_k,category,slot));
CREATE INDEX IF NOT EXISTS observed_key ON observations(k,source);
CREATE INDEX IF NOT EXISTS messages_chat_ts ON messages(chat,ts,k);
"""
CATEGORIES = {"file", "image_full", "image_hd", "image_thumb", "voice",
              "video_full", "video_thumb", "emoji", "record", "other"}


PRIMARY_MEDIA = {3: "image_full", 34: "voice", 43: "video_full", 47: "emoji", (6 << 32) | 49: "file"}


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def identity(account, chat, sid, source, local):
    parts = ["server", sid] if sid != "0" else [source, DATABASES[0], "message", str(local)]
    return digest(json.dumps([account, chat, *parts]))


def normalize(row, account):
    chat, body = row["talker"], row["content"] or ""
    outgoing, typ = row["isSend"], row["type"]
    require(isinstance(chat, str) and chat and isinstance(body, str)
            and outgoing in (0, 1) and type(typ) is int and 0 <= typ < 2**32
            and type(row["createTime"]) is int and 0 < row["createTime"] < 253402214400000,
            "Invalid message fields")
    sender = account if outgoing else chat
    if not outgoing and chat.endswith("@chatroom"):
        sender = ""
        prefix, sep, tail = body.partition(":\n")
        if sep and re.fullmatch(r"[^\s:]{1,128}", prefix):
            sender, body = prefix, tail
    if typ == 49:
        match = re.search(r"<appmsg\b[^>]*>.*?<type>\s*([0-9]{1,9})\s*</type>", body, re.S)
        if match:
            typ |= int(match.group(1)) << 32
    return sender, typ, body


def messages(db, src, source, account, business):
    count = 0
    db.execute("CREATE TEMP TABLE binding(local INTEGER PRIMARY KEY,k TEXT,category TEXT)")
    query = "SELECT msgId,msgSvrId,talker,createTime,isSend,type,content FROM message ORDER BY msgId"
    for row in src.execute(query):
        local, sid, chat = row["msgId"], row["msgSvrId"], row["talker"]
        require(type(local) is int and local > 0 and isinstance(sid, (str, int))
                and re.fullmatch(r"0|-?[1-9][0-9]*", str(sid)), "Expected exact decimal IDs")
        sid = str(sid)
        sender, typ, body = normalize(row, account)
        key = identity(account, chat, sid, source, local)
        raw = json.dumps(dict(row), ensure_ascii=False, sort_keys=True)
        version = digest(raw)
        db.execute("INSERT OR IGNORE INTO revisions VALUES(?,?,?)", (key, version, raw))
        ts = row["createTime"] // 1000
        if chat in business and not row["isSend"]:
            db.execute("INSERT OR REPLACE INTO biz_messages VALUES(?,?,?,?,?,?)",
                       (source, key, chat, sid, ts, version))
            continue
        db.execute("INSERT INTO binding VALUES(?,?,?)", (local, key, PRIMARY_MEDIA.get(typ)))
        values = (key, account, chat, sid, ts, sender, row["isSend"], typ, body, version)
        db.execute("""INSERT INTO messages VALUES(?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(k) DO UPDATE SET ts=excluded.ts,sender=excluded.sender,
            is_send=excluded.is_send,local_type=excluded.local_type,
            content=excluded.content,raw_hash=excluded.raw_hash
            WHERE NOT EXISTS (SELECT 1 FROM observations WHERE k=? AND source<>?)""",
                   (*values, key, source))
        db.execute("INSERT OR REPLACE INTO observations VALUES(?,?,?,?,?)",
                   (source, DATABASES[0], "message", str(local), key))
        count += 1
    require(count, "No ordinary messages, verify the export")
    return count


def capture(bundle, work, path, expected, checksum):
    if not path:
        return "not_downloaded", None, None
    tmp = work / "incoming"
    try:
        actual = resolve(bundle, path)
        with regular(bundle, "media/" + actual) as (stream, info):
            if not info.st_size or (expected is not None and info.st_size != expected):
                return "partial", None, info.st_size
            if not expected and not checksum:
                return "unverified", None, info.st_size
            with tmp.open("wb") as out:
                sha = digest_copy(stream, out)
    except FileNotFoundError:
        return "not_downloaded", None, None
    if checksum and sha != checksum:
        return "partial", None, info.st_size
    os.replace(tmp, work / sha)
    return "archived", sha, info.st_size


def attachments(db, index, bundle, work, source):
    seen = set()
    objects = set()
    for local, category, slot, path, expected, checksum in index.execute(
            "SELECT msgId,category,slot,path,expectedSize,sha256 FROM attachment"):
        require(type(local) is int and category in CATEGORIES and type(slot) is int and slot >= 0
                and isinstance(path, str) and (expected is None or type(expected) is int and expected > 0)
                and (checksum is None or re.fullmatch("[0-9a-f]{64}", checksum)),
                "Invalid attachment metadata")
        match = db.execute("SELECT k FROM binding WHERE local=?", (local,)).fetchone()
        require(match, "Unmatched attachment message")
        key = (source, match[0], category, slot)
        require(key not in seen, "Duplicate attachment slot")
        seen.add(key)
        status, sha, size = capture(bundle, work, path, expected, checksum)
        if sha:
            objects.add(sha)
            db.execute("INSERT OR IGNORE INTO files VALUES(?,?,?,?,?)", (source, path, sha, size, 0))
        db.execute("""INSERT INTO message_attachments VALUES(?,?,?,?,?,?,?,?,?)
            ON CONFLICT(source,msg_k,category,slot) DO UPDATE SET path=excluded.path,
            expected=excluded.expected,status=excluded.status,sha256=excluded.sha256,size=excluded.size
            WHERE excluded.status='archived' OR message_attachments.status<>'archived'""",
                   (*key, path, expected, status, sha, size))
    # A preview alone should never make a missing original disappear from reports.
    for key, category in db.execute("SELECT k,category FROM binding WHERE category IS NOT NULL"):
        if not db.execute("""SELECT 1 FROM message_attachments
                          WHERE source=? AND msg_k=? AND category=?""", (source, key, category)).fetchone():
            db.execute("""INSERT INTO message_attachments VALUES(?,?,?,0,'',NULL,
                          'not_downloaded',NULL,NULL)""", (source, key, category))
    return len(seen), objects


def publish(root, work, objects):
    for sha in objects:
        dest = root / "objects" / sha[:2] / sha
        require(not dest.parent.parent.is_symlink() and not dest.parent.is_symlink()
                and not dest.is_symlink(), "Unsafe object store")
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.exists():
            os.rename(work / sha, dest)
        require(storage.sha(dest) == sha, "Object hash mismatch, verify backup")


def merge(db, inputs, bundle, work, account, source, generation):
    old = db.execute("SELECT generation,account FROM android_exports WHERE source=?", (source,)).fetchone()
    require(not old or old[0] <= generation and old[1] == account, "Stale or mismatched export")
    require(not db.execute("SELECT 1 FROM messages WHERE account IS NOT ? LIMIT 1", (account,)).fetchone(),
            "Archive belongs to another account")
    if not old:
        require(not db.execute("SELECT 1 FROM runs WHERE source=?", (source,)).fetchone(),
                "Source name already used, choose a separate source")
    main, fav, index = inputs
    db.execute("DELETE FROM android_contacts WHERE source=?", (source,))
    db.execute("DELETE FROM android_favorites WHERE source=?", (source,))
    db.executemany("INSERT INTO android_contacts VALUES(?,?,?,?,?)",
                   main.execute("SELECT ?,username,nickname,conRemark,verifyFlag FROM rcontact", (source,)))
    db.executemany("INSERT INTO android_favorites VALUES(?,?,?,?,?)",
                   fav.execute("SELECT ?,localId,type,updateTime,xml FROM FavItemInfo", (source,)))
    require(not db.execute("""SELECT 1 FROM android_contacts WHERE source=? AND
            (typeof(username)<>'text' OR username='' OR typeof(verifyFlag)<>'integer'
            OR typeof(nickname) NOT IN ('text','null') OR typeof(remark) NOT IN ('text','null'))""",
                           (source,)).fetchone(), "Invalid contact fields")
    require(not db.execute("""SELECT 1 FROM android_favorites WHERE source=? AND
            (typeof(localId)<>'integer' OR typeof(type)<>'integer' OR typeof(updateTime)<>'integer'
            OR typeof(xml) NOT IN ('text','null'))""", (source,)).fetchone(), "Invalid favorite fields")
    business = {r[0] for r in db.execute(
        "SELECT username FROM android_contacts WHERE source=? AND (verifyFlag & 8)<>0", (source,))}
    count = messages(db, main, source, account, business)
    slots, objects = attachments(db, index, bundle, work, source)
    db.execute("INSERT OR REPLACE INTO android_exports VALUES(?,?,?)", (source, generation, account))
    now = time.time()
    db.execute("INSERT OR REPLACE INTO runs VALUES(?,?,?,?)", (source, now, count, slots))
    total = db.execute("SELECT count(*) FROM messages").fetchone()[0]
    require(db.execute("PRAGMA quick_check").fetchone() == ("ok",), "Archive check failed")
    return dict(complete=True, source=source, checked_at=now, generation=generation,
                messages=total, rows_seen=count, attachment_slots=slots), objects


def sync(root, bundle, account, source):
    require(os.name == "posix", "Android import needs POSIX no-follow file access")
    require(account.strip() == account and account, "Specify the internal account ID")
    require(root != bundle and root not in bundle.parents and bundle not in root.parents,
            "Keep export and archive directories separate")
    with tempfile.TemporaryDirectory() as staging, ExitStack() as stack:
        work = Path(staging)
        generation = stage(bundle, work, account)
        inputs = []
        for name in DATABASES:
            handle = stack.enter_context(closing(sqlite3.connect((work / name).as_uri() + "?mode=ro", uri=True)))
            handle.row_factory = sqlite3.Row
            handle.execute("PRAGMA trusted_schema=OFF")
            inputs.append(handle)
        with storage.writer(root), tempfile.TemporaryDirectory(dir=root) as objects:
            ref = root / "account.json"
            if ref.exists():
                owner = json.loads(ref.read_text())["account_input"]
                require(owner == account or (isinstance(owner, str) and owner.startswith(account + "_") and (root / "archive.db").is_file()),
                        "Use another home for this account")
            attempt = root / "sync-attempt.json"
            previous = json.loads(attempt.read_text()) if attempt.exists() else None
            if previous and previous.get("state") != "complete":
                require(previous.get("source") == source,
                        "Finish the interrupted import first")
            with closing(sqlite3.connect(root / "archive.db")) as db, db:
                db.executescript("BEGIN IMMEDIATE;\n" + message_store.SCHEMA + SCHEMA)
                if ref.exists() and owner != account:
                    require(db.execute("SELECT 1 FROM messages WHERE account=?", (account,)).fetchone(),
                            "Desktop account not resolved")
                health, hashes = merge(db, inputs, bundle, Path(objects), account, source, generation)
                publish(root, Path(objects), hashes)
                storage.write_json(attempt, {"state": "incomplete", "source": source})
            if not ref.exists():
                storage.write_json(ref, {"account_input": account})
            health["inbox"] = inbox.sync(root)
            storage.write_json(root / "sync-health.json", health)
            storage.write_json(attempt, {"state": "complete", "checked_at": health["checked_at"]})
            return {**health, **storage.check(root)}
