"""Create a new synthetic v1 export. Also serves as a producer-side schema example."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import uuid

from snapshot import DATABASES, digest_copy

SCHEMAS = (
    """CREATE TABLE message(msgId INTEGER PRIMARY KEY, msgSvrId TEXT NOT NULL,
       talker TEXT, createTime INTEGER, isSend INTEGER, type INTEGER, content TEXT);
       CREATE TABLE rcontact(username TEXT PRIMARY KEY, nickname TEXT, conRemark TEXT,
       verifyFlag INTEGER);""",
    """CREATE TABLE FavItemInfo(localId INTEGER PRIMARY KEY, type INTEGER,
       updateTime INTEGER, xml TEXT);""",
    """CREATE TABLE attachment(msgId INTEGER, category TEXT, slot INTEGER, path TEXT,
       expectedSize INTEGER, sha256 TEXT, PRIMARY KEY(msgId,category,slot));"""
)
ACCOUNT = "demo"
STAMP = 1700000000000
PAYLOAD = b"synthetic original"
SERVER = "9007199254740993"


def seal(bundle, generation=1):
    hashes = {}
    for name in DATABASES:
        for path in (bundle / name, bundle / (name + "-wal")):
            if path.is_file():
                with path.open("rb") as stream:
                    hashes[path.name] = digest_copy(stream)
    manifest = dict(version=1, account=ACCOUNT, generation=generation, sha256=hashes)
    (bundle / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def example(bundle):
    bundle.mkdir(mode=0o700)
    for name, schema in zip(DATABASES, SCHEMAS):
        with closing(sqlite3.connect(bundle / name)) as db, db:
            db.execute("PRAGMA page_size=4096")
            db.execute("CREATE TABLE export_info(account TEXT,generation INTEGER)")
            db.execute("INSERT INTO export_info VALUES(?,1)", (ACCOUNT,))
            db.executescript(schema)
    with closing(sqlite3.connect(bundle / DATABASES[0])) as db, db:
        db.executemany("INSERT INTO message VALUES(?,?,?,?,?,?,?)", [
            (1, SERVER, "room@chatroom", STAMP, 0, 1, "member:\nsynthetic"),
            (2, "0", "filehelper", STAMP + 1000, 1, 1, "draft"),
            (3, SERVER, "feed", STAMP, 0, 1, "synthetic bulletin"),
            (4, SERVER, "filehelper", STAMP, 1, 49, "<appmsg><type>6</type></appmsg>"),
            (5, "5", "room@chatroom", STAMP, 1, 3, ""),
            (6, "6", "room@chatroom", STAMP, 1, 43, ""),
        ])
        db.executemany("INSERT INTO rcontact VALUES(?,?,?,?)",
                       [("feed", "Demo feed", "", 8), ("member", "Demo member", "", 0)])
    with closing(sqlite3.connect(bundle / DATABASES[1])) as db, db:
        db.execute("INSERT INTO FavItemInfo VALUES(1,1,?,?)", (STAMP, "<favitem/>"))
    with closing(sqlite3.connect(bundle / DATABASES[2])) as db, db:
        db.executemany("INSERT INTO attachment VALUES(?,?,?,?,?,?)", [
            (4, "file", 0, "doc⌖", len(PAYLOAD), hashlib.sha256(PAYLOAD).hexdigest()),
            (4, "file", 1, "copy", len(PAYLOAD), None),
            (5, "image_thumb", 0, "preview", 3, None),
            (5, "image_full", 0, "late", 8, None),
            (6, "video_full", 0, "part", 8, None),
            (6, "video_thumb", 0, "unknown", None, None),
        ])
    media = bundle / "media"
    target = str(uuid.uuid4())
    (media / ".ref/d").mkdir(parents=True)
    (media / ".ref/d" / target).write_bytes(PAYLOAD)
    (media / "doc⌖").write_text(target, encoding="ascii")
    (media / "copy").write_bytes(PAYLOAD)
    (media / "preview").write_bytes(b"abc")
    (media / "part").write_bytes(b"abc")
    (media / "unknown").write_bytes(b"xyz")
    seal(bundle)


if __name__ == "__main__":
    os.umask(0o077)
    if len(sys.argv) != 2:
        sys.exit("Usage: example.py NEW_DIRECTORY")
    example(Path(sys.argv[1]))
