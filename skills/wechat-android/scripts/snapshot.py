"""Read only named export files. SQLite opens private copies, never the inputs."""
from contextlib import closing, contextmanager, ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import struct

DATABASES = ("EnMicroMsg.db", "enFavorite.db", "WxFileIndex.db")
UUID = r"[a-fA-F0-9]{8}-(?:[a-fA-F0-9]{4}-){3}[a-fA-F0-9]{12}"


def require(condition, message):
    if not condition:
        raise ValueError(message)


@contextmanager
def regular(root, name):
    parts = name.split("/")
    require(not any(p in ("", ".", "..") for p in parts)
            and not any(c in name for c in ("\\", ":", "\0")), "Unsafe relative path")
    with ExitStack() as stack:
        flags = os.O_RDONLY | os.O_NOFOLLOW
        folder = os.open(root, flags | os.O_DIRECTORY)
        stack.callback(os.close, folder)
        for part in parts[:-1]:
            folder = os.open(part, flags | os.O_DIRECTORY, dir_fd=folder)
            stack.callback(os.close, folder)
        fd = os.open(parts[-1], flags | os.O_NONBLOCK, dir_fd=folder)
        stack.callback(os.close, fd)
        before = os.fstat(fd)
        require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1, "Expected ordinary file")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            yield stream, before
        after = os.fstat(fd)
        require((before.st_size, before.st_mtime_ns, before.st_ctime_ns) ==
                (after.st_size, after.st_mtime_ns, after.st_ctime_ns), "Input changed, retry")


def digest_copy(stream, out=None):
    digest = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        if out:
            out.write(block)
        digest.update(block)
    return digest.hexdigest()


def manifest(root):
    with regular(root, "manifest.json") as (stream, info):
        require(info.st_size < 8192, "Oversized manifest")
        doc = json.load(stream)
    require(isinstance(doc, dict) and doc.get("version") == 1
            and isinstance(doc.get("sha256"), dict), "Expected Android export v1 manifest")
    names = set(os.listdir(root))
    expected = set(DATABASES)
    for db in DATABASES:
        require(db + "-journal" not in names, "Rollback journal present, export again")
        if db + "-wal" in names:
            expected.add(db + "-wal")
    require(set(doc["sha256"]) == expected, "Missing or unexpected snapshot/WAL entry")
    return doc


def verify_database(path, wal, account, generation):
    # Require every supplied frame to be accepted. SQLite can ignore a broken tail.
    frames = 0
    if wal.exists() and wal.stat().st_size:
        with wal.open("rb") as stream:
            header = stream.read(32)
        require(len(header) == 32, "Incomplete WAL header")
        page = struct.unpack(">I", header[8:12])[0]
        frames, tail = divmod(wal.stat().st_size - 32, page + 24)
        require(frames > 0 and not tail, "Incomplete WAL frames")
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        if frames:
            require(db.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone() == (0, frames, frames),
                    "WAL mismatch or uncommitted tail, supply a fresh export")
        require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "Damaged snapshot")
        require(db.execute("SELECT account,generation FROM export_info").fetchall()
                == [(account, generation)], "Export owner or generation mismatch")


def stage(root, work, account):
    doc = manifest(root)
    generation = doc.get("generation")
    require(doc.get("account") == account and type(generation) is int and generation > 0,
            "Check account and export generation")
    for name, expected in doc["sha256"].items():
        with regular(root, name) as (stream, _), (work / name).open("xb") as out:
            require(digest_copy(stream, out) == expected, "Snapshot checksum mismatch")
    for name, expected in doc["sha256"].items():
        with regular(root, name) as (stream, _):
            require(digest_copy(stream) == expected, "Source changed, export again")
    require(manifest(root) == doc, "Manifest changed")
    for name in DATABASES:
        verify_database(work / name, work / (name + "-wal"), account, generation)
    return generation


def resolve(root, path):
    # A marked file contains one canonical UUID, never an arbitrary redirect.
    if path.endswith("⌖"):
        with regular(root, "media/" + path) as (stream, info):
            require(info.st_size == 36, "Invalid VFS reference length")
            target = stream.read().decode("ascii")
        require(re.fullmatch(UUID, target), "Invalid VFS UUID")
        return ".ref/d/" + target
    require("⌖" not in path, "Unexpected VFS marker")
    return path
