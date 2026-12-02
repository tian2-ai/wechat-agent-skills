"""Validate local key files against encrypted database first pages."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import tempfile

def database_files(root):
    root = root.expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Choose a database directory")
    files = sorted(p for p in root.rglob("*.db") if p.is_file() and not p.is_symlink())
    if not any(p.parent.name == "message" and re.fullmatch(r"message_\d+\.db", p.name) for p in files):
        raise ValueError("Point to the account db_storage containing numbered message shards")
    return root, files


def read_key_map(key_file):
    stat = key_file.stat()
    if os.name == "posix" and (stat.st_uid != os.getuid() or stat.st_mode & 0o077):
        raise ValueError("The key file must belong to you and have mode 0600 (or stricter)")
    try:
        mapping = json.loads(key_file.read_text(encoding="utf-8-sig"))
    except (ValueError, UnicodeError) as error:
        raise ValueError("The key file is not a valid JSON map") from error
    if not isinstance(mapping, dict):
        raise ValueError("The key file must contain a map")
    if "keys" in mapping:
        mapping = mapping["keys"]
    if not isinstance(mapping, dict):
        raise ValueError("The captured keys field must contain a map")
    result = {}
    for path, record in mapping.items():
        normalized = path.replace("\\", "/").removeprefix("./")
        if normalized in result:
            raise ValueError("The key file contains ambiguous database paths")
        result[normalized] = record
    return result


def verified_map(root, files, key_file):
    records = read_key_map(key_file)
    found = {}
    rejected = 0
    for db in files:
        rel = db.relative_to(root).as_posix()
        candidate = records.get(rel)
        value = candidate.get("enc_key") if isinstance(candidate, dict) else None
        if not isinstance(value, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", value):
            continue
        with db.open("rb") as stream:
            page = stream.read(4096)
        if len(page) != 4096 or page.startswith(b"SQLite format 3\0"):
            rejected += 1
            continue
        key = bytes.fromhex(value)
        salt = bytes(byte ^ 0x3a for byte in page[:16])
        mac_key = hashlib.pbkdf2_hmac("sha512", key, salt, 2, 32)
        mac = hmac.new(mac_key, page[16:4032] + b"\x01\x00\x00\x00", hashlib.sha512).digest()
        if hmac.compare_digest(mac, page[4032:]):
            found[rel] = {"enc_key": value.lower()}
        else:
            rejected += 1
    return found, rejected


def write_exclusive(path, data):
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


