"""Import authorized WeChat snapshots and create independently verifiable backups."""
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import time

import inbox
import message_store


def write_json(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(json.dumps(value, ensure_ascii=False, indent=2).encode())
            stream.close()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def sources():
    home = Path.home()
    containers = [home / "Library/Containers/com.tencent.xinWeChat/Data/Documents",
                  home / "Documents", home / "xwechat_files"]
    if os.environ.get("USERPROFILE"):
        containers.append(Path(os.environ["USERPROFILE"]) / "Documents")
    roots = set()
    for base in containers:
        for folder in (base, base / "xwechat_files"):
            roots.update(str(p.resolve()) for p in folder.glob("*/db_storage") if p.is_dir())
    adapter = home / ".wx-cli/config.json"
    return {"db_candidates": sorted(roots), "wx_config": str(adapter) if adapter.is_file() else None}


def load_inputs(args):
    if args.wx_config:
        if args.db_dir or args.keys or args.plain:
            raise ValueError("Use --wx-config alone for database and key locations")
        config = args.wx_config.expanduser().resolve(strict=True)
        data = json.loads(config.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict) or not data.get("db_dir"):
            raise ValueError("The upstream config has no db_dir")
        root = Path(data["db_dir"]).expanduser()
        key_path = Path(data.get("keys_file") or "all_keys.json").expanduser()
        if not root.is_absolute():
            root = config.parent / root
        if not key_path.is_absolute():
            key_path = config.parent / key_path
    else:
        if not args.db_dir or bool(args.keys) == bool(args.plain):
            raise ValueError("Supply --wx-config, or --db-dir with exactly one of --keys/--plain")
        root, key_path = args.db_dir.expanduser(), args.keys.expanduser() if args.keys else None
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Database input must be a directory")
    files = sorted(p for p in root.rglob("*.db") if p.is_file() and not p.is_symlink())
    if not files or not any(p.parent.name == "message" and re.fullmatch(r"message_\d+\.db", p.name) for p in files):
        raise ValueError("No numbered message shards. Point to the account db_storage directory.")
    keys = {}
    if key_path:
        if os.name == "posix" and key_path.stat().st_mode & 0o077:
            raise ValueError("Key file must be private to its owner (chmod 600 on POSIX)")
        data = json.loads(key_path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("Expected a mapping of relative database paths to enc_key entries")
        keys = {k.replace("\\", "/").removeprefix("./"): v for k, v in data.items()}
    count = sum(isinstance(keys.get(p.relative_to(root).as_posix()), dict)
                and isinstance(keys[p.relative_to(root).as_posix()].get("enc_key"), str)
                and bool(re.fullmatch(r"[0-9a-fA-F]{64}", keys[p.relative_to(root).as_posix()]["enc_key"]))
                for p in files)
    return root, files, keys, count


@contextmanager
def writer(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name == "posix" and (root.stat().st_mode & 0o077):
        raise ValueError("Use a private data directory (chmod 700 on POSIX)")
    with closing(sqlite3.connect(root / ".writer-lock.db", timeout=10)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        yield


def sqlite_copy(source, dest, immutable=False):
    uri = source.resolve().as_uri() + ("?mode=ro&immutable=1" if immutable else "?mode=ro")
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as old, closing(sqlite3.connect(dest)) as new:
        old.backup(new)
        if new.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise ValueError("SQLite snapshot integrity check failed")


def sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def media_objects(db, root, media, source):
    count = 0
    for path in sorted(media.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        before = path.stat()
        rel = path.relative_to(media).as_posix()
        prior = db.execute("SELECT sha256 FROM files WHERE source=? AND path=? AND size=? AND mtime_ns=?",
                           (source, rel, before.st_size, before.st_mtime_ns)).fetchone()
        if prior and (root / "objects" / prior[0][:2] / prior[0]).is_file():
            count += 1
            continue
        fd, name = tempfile.mkstemp(dir=root)
        os.close(fd)
        tmp = Path(name)
        try:
            shutil.copyfile(path, tmp)
            after = path.stat()
            if (before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns):
                raise ValueError("A media file changed during import. Retry when stable.")
            digest = sha(tmp)
            dest = root / "objects" / digest[:2] / digest
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.is_file():
                if sha(dest) != digest:
                    raise ValueError("Existing media object failed its checksum")
            else:
                os.replace(tmp, dest)
            db.execute("INSERT OR IGNORE INTO files VALUES(?,?,?,?,?)",
                       (source, rel, digest, before.st_size, before.st_mtime_ns))
            count += 1
        finally:
            tmp.unlink(missing_ok=True)
    return count


def sync(root, args):
    src, files, keys, count = load_inputs(args)
    if root == src or root in src.parents or src in root.parents:
        raise ValueError("Data home must be separate from the input tree")
    if not args.plain and count != len(files):
        raise ValueError(f"Keys cover {count}/{len(files)} database files. Refresh the upstream adapter for this account.")
    media = args.media_dir.expanduser().resolve(strict=True) if args.media_dir else None
    if media and (not media.is_dir() or media == root or media in root.parents or root in media.parents
                  or media == src or media in src.parents or src in media.parents):
        raise ValueError("Media input must be a separate media subtree, e.g. the account msg directory")
    from local_snapshot import snapshot, stable_bytes
    verified, encrypted = 0, 0
    with writer(root), tempfile.TemporaryDirectory(prefix=".sync-", dir=root) as work:
        work = Path(work)
        attempt = root / "sync-attempt.json"
        write_json(attempt, {"state": "incomplete", "started_at": time.time()})
        for path in files:
            rel = path.relative_to(src)
            if not args.plain and "_fts" in path.name:
                out = work / "encrypted-snapshots" / rel
                raw, wal = stable_bytes(path)
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(raw)
                Path(str(out) + "-wal").write_bytes(wal)
                encrypted += 1
                continue
            out = work / "decrypted" / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            try:
                if args.plain:
                    sqlite_copy(path, out, immutable=not Path(str(path) + "-wal").exists())
                else:
                    snapshot(path, out, bytes.fromhex(keys[rel.as_posix()]["enc_key"]))
            except (sqlite3.Error, ValueError, OSError, RuntimeError) as exc:
                raise ValueError(f"Snapshot failed for {rel}: {exc}") from None
            verified += 1
        db_path = root / "archive.db"
        ref = root / "account.json"
        owner = args.account or src.parent.name
        if ref.exists() and json.loads(ref.read_text())["account_input"] != owner:
            raise ValueError("This profile belongs to another account. Use another --home.")
        with closing(sqlite3.connect(db_path, timeout=10)) as db, db:
            db.executescript(message_store.SCHEMA)
            db.execute("CREATE INDEX IF NOT EXISTS messages_chat_ts ON messages(chat,ts,k)")
            db.execute("BEGIN IMMEDIATE")
            rows = message_store.ingest(db, work / "decrypted", owner, args.source)
            if not rows:
                raise ValueError("No messages imported. Check account and database coverage.")
            if db.execute("SELECT count(DISTINCT account) FROM messages").fetchone()[0] != 1:
                raise ValueError("Account resolved to multiple owners")
            files_seen = media_objects(db, root, media, args.source) if media else 0
            db.execute("INSERT OR REPLACE INTO runs VALUES(?,?,?,?)",
                       (args.source, time.time(), rows, files_seen))
            msgs = db.execute("SELECT count(*) FROM messages").fetchone()[0]
            if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise ValueError("Archive integrity check failed")
        write_json(ref, {"account_input": owner})
        for folder in ("decrypted", "encrypted-snapshots"):
            for path in (work / folder).rglob("*"):
                if path.is_file():
                    dest = root / path.relative_to(work)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(path, dest)
        ledger = inbox.sync(root)
        result = {"complete": True, "checked_at": time.time(), "source": args.source,
                  "database_files": len(files), "decrypted_verified": verified,
                  "encrypted_fts": encrypted, "rows_seen": rows,
                  "messages": msgs, "media_files_seen": files_seen, "inbox": ledger}
        write_json(root / "sync-health.json", result)
        write_json(attempt, {"state": "complete", "checked_at": result["checked_at"]})
        return result


def verify(folder):
    folder = folder.resolve(strict=True)
    manifest = json.loads((folder / "manifest.json").read_text())
    if manifest.get("version") != 1 or not isinstance(manifest.get("sha256"), dict):
        raise ValueError("Unexpected backup manifest")
    checks = manifest["sha256"]
    if not {"archive.db", "inbox.db", "account.json", "sync-health.json"} <= checks.keys():
        raise ValueError("Backup missing required files")
    for rel, expected in checks.items():
        path = (folder / rel).resolve(strict=True)
        if folder not in path.parents or not path.is_file() or sha(path) != expected:
            raise ValueError("Backup checksum mismatch")
    actual = {p.relative_to(folder).as_posix() for p in folder.rglob("*")
              if p.is_file() and p != folder / "manifest.json"}
    if actual != checks.keys():
        raise ValueError("Backup contains unlisted files")
    counts = {}
    for name, table in (("archive.db", "messages"), ("inbox.db", "items")):
        with closing(sqlite3.connect((folder / name).as_uri() + "?immutable=1", uri=True)) as db:
            if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise ValueError(f"Invalid backup database: {name}")
            counts[table] = db.execute("SELECT count(*) FROM " + table).fetchone()[0]
            if table == "messages":
                for digest, in db.execute("SELECT DISTINCT sha256 FROM files"):
                    if checks.get(f"objects/{digest[:2]}/{digest}") != digest:
                        raise ValueError("Backup attachment does not match its source SHA-256")
            else:
                for path, digest in db.execute("SELECT result_path,result_sha256 FROM items WHERE status='done'"):
                    if checks.get(path) != digest:
                        raise ValueError("Backup article does not match its completion receipt")
    if counts != manifest.get("counts"):
        raise ValueError("Backup count mismatch")
    return {"verified_files": len(checks), **counts}


def backup(root, destination):
    dest = destination.expanduser().resolve()
    if dest.exists() or dest == root or root in dest.parents or dest in root.parents:
        raise ValueError("Backup requires a new destination outside the data home")
    if not dest.parent.is_dir():
        raise ValueError("Backup parent directory must already exist")
    with writer(root):
        check(root)
        with tempfile.TemporaryDirectory(prefix=".backup-", dir=dest.parent) as staging:
            out = Path(staging) / "backup"
            out.mkdir()
            counts = {}
            for name, table in (("archive.db", "messages"), ("inbox.db", "items")):
                sqlite_copy(root / name, out / name)
                with closing(sqlite3.connect(out / name)) as db:
                    counts[table] = db.execute("SELECT count(*) FROM " + table).fetchone()[0]
            for name in ("account.json", "sync-health.json"):
                shutil.copyfile(root / name, out / name)
            for name in ("decrypted", "encrypted-snapshots", "articles", "objects"):
                if (root / name).is_dir():
                    shutil.copytree(root / name, out / name, copy_function=shutil.copyfile)
            hashes = {p.relative_to(out).as_posix(): sha(p) for p in out.rglob("*") if p.is_file()}
            write_json(out / "manifest.json", {"version": 1, "counts": counts, "sha256": hashes})
            proof = verify(out)
            os.rename(out, dest)
            proof = verify(dest)
        write_json(root / "backup-health.json",
                   {"checked_at": time.time(), "restored_messages": proof["messages"]})
        return {"destination": str(dest), **proof}


def check(root):
    health = json.loads((root / "sync-health.json").read_text())
    attempt = root / "sync-attempt.json"
    if attempt.exists():
        latest = json.loads(attempt.read_text())
        if latest.get("state") != "complete" or latest.get("checked_at") != health["checked_at"]:
            raise ValueError("Last import did not finish. Retry before making a new backup.")
    with closing(sqlite3.connect((root / "archive.db").as_uri() + "?mode=ro", uri=True)) as db:
        if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise ValueError("Archive integrity check failed")
        total = db.execute("SELECT count(*) FROM messages").fetchone()[0]
        objects = {r[0] for r in db.execute("SELECT DISTINCT sha256 FROM files")}
    if total != health["messages"]:
        raise ValueError("Archive changed since last completed import")
    rows = inbox.source_rows(root)
    with closing(sqlite3.connect((root / "inbox.db").as_uri() + "?mode=ro", uri=True)) as db:
        indexed = dict(db.execute("SELECT id,source_hash FROM items"))
        receipts = db.execute("SELECT result_path,result_sha256 FROM items WHERE status='done'").fetchall()
    if indexed != {row[0]: row[2] for row in rows}:
        raise ValueError("Inbox differs from archive. Repeat the import.")
    if any(not isinstance(h, str) or not re.fullmatch(r"[0-9a-f]{64}", h)
           or not (root / "objects" / h[:2] / h).is_file() for h in objects):
        raise ValueError("An archived attachment object is missing")
    for path, digest in receipts:
        note = (root / path).resolve()
        if root not in note.parents or not note.is_file() or sha(note) != digest:
            raise ValueError("A completed article receipt is missing or changed")
    return {"messages": total, "inbox_items": len(rows), "objects": len(objects),
            "article_receipts": len(receipts), "last_import_at": health["checked_at"]}
