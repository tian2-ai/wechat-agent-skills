#!/usr/bin/env python3
"""Prepare, capture and verify a key map for your locally logged-in WeChat."""
import argparse
import hashlib
import hmac
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile

APP = Path("/Applications/WeChat.app")
TEAM = "5A4RE8SF68"
ACCOUNT_HOME = Path("Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files")
BACKEND = Path(__file__).resolve().parent / "vendor" / "bootstrap_keys.py"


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


def capture_root(requested):
    roots = (Path.home() / ACCOUNT_HOME).glob("*/db_storage")
    candidates = sorted(p.resolve() for p in roots if p.is_dir())
    if requested is None:
        if len(candidates) != 1:
            raise ValueError("Use doctor to identify an account, then select it with --db-root")
        return candidates[0]
    root = requested.expanduser().resolve(strict=True)
    if root not in candidates:
        raise ValueError("Capture requires a db_storage belonging to the current macOS user's WeChat container")
    return root


def doctor():
    candidates = sorted(str(p) for p in (Path.home() / ACCOUNT_HOME).glob("*/db_storage") if p.is_dir())
    apple_silicon = platform.system() == "Darwin" and platform.machine() == "arm64"
    running = apple_silicon and subprocess.run(
        ["/usr/bin/pgrep", "-x", "WeChat"], capture_output=True
    ).returncode == 0
    lldb = False
    if apple_silicon:
        try:
            lldb = subprocess.run(["/usr/bin/lldb", "-P"], capture_output=True, timeout=8).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            pass
    return {"platform": platform.system(), "architecture": platform.machine(),
            "app_present": APP.is_dir(), "lldb_python_reported": lldb,
            "wechat_running": running, "account_candidates": candidates,
            "eligible_for_capture": apple_silicon and os.geteuid() != 0 and lldb and APP.is_dir()}


def verify_official_app():
    identity = subprocess.run(["/usr/bin/codesign", "-dv", "--verbose=4", str(APP)],
                              capture_output=True, text=True, timeout=15, check=True).stderr
    lines = set(identity.splitlines())
    if "Identifier=com.tencent.xinWeChat" not in lines or f"TeamIdentifier={TEAM}" not in lines:
        raise ValueError("Use the official Tencent-signed WeChat in /Applications")
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(APP)],
                   capture_output=True, timeout=35, check=True)


def capture(args):
    if platform.system() != "Darwin" or platform.machine() != "arm64" or os.geteuid() == 0:
        raise ValueError("Capture runs as a normal user on native Apple Silicon macOS")
    if not args.confirm_debug_copy:
        raise ValueError("Read the temporary-app and login steps, then pass --confirm-debug-copy")
    if subprocess.run(["/usr/bin/pgrep", "-x", "WeChat"], capture_output=True).returncode == 0:
        raise ValueError("Quit official WeChat normally before starting; no client was stopped")
    root, files = database_files(capture_root(args.db_root))
    state = args.state_dir.expanduser().resolve()
    if state.exists() or APP in state.parents or root in state.parents or state in root.parents:
        raise ValueError("Choose a new private state directory away from the original app and account")
    verify_official_app()
    state.mkdir(mode=0o700, parents=True, exist_ok=False)
    env = dict(os.environ)
    for name in ("PYTHONPATH", "PYTHONHOME", "DYLD_INSERT_LIBRARIES", "DYLD_LIBRARY_PATH"):
        env.pop(name, None)
    child = subprocess.run(
        ["/usr/bin/python3", str(BACKEND), "--db-root", str(root), "--state-dir", str(state),
         "--timeout", str(args.timeout), "--acknowledge-debug-copy"],
        env=env, cwd=state,
    )
    # The vendor exits 0 after a partial capture. Our handoff requires current coverage.
    nested = state / "keys.json"
    root, files = database_files(root)
    found, rejected = verified_map(root, files, nested) if nested.is_file() else ({}, 0)
    proof = {"database_files": len(files), "verified": len(found), "rejected": rejected}
    if child.returncode or len(found) != len(files) or (state / "WeChat-trial.app").exists():
        return {"ok": False, "error": "Capture or temporary-client cleanup incomplete",
                "state_dir": str(state), "bootstrap_exit": child.returncode, **proof}
    verify_official_app()
    keys = state / "all_keys.json"
    config = state / "config.json"
    write_exclusive(keys, found)
    write_exclusive(config, {"db_dir": str(root), "keys_file": keys.name})
    confirmed, _ = verified_map(root, files, keys)
    if len(confirmed) != len(files):
        raise ValueError("New key map did not pass read-back verification")
    nested.unlink()
    return {"ok": True, "config": str(config), "key_file": str(keys), **proof}


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    subs.add_parser("doctor")
    check = subs.add_parser("verify")
    check.add_argument("--db-root", type=Path, required=True)
    check.add_argument("--key-file", type=Path, required=True)
    join = subs.add_parser("capture")
    join.add_argument("--db-root", type=Path)
    join.add_argument("--state-dir", type=Path, required=True)
    join.add_argument("--timeout", type=int, choices=range(10, 301), default=180, metavar="10–300")
    join.add_argument("--confirm-debug-copy", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "doctor":
            result = {"ok": True, **doctor()}
        elif args.command == "verify":
            root, files = database_files(args.db_root)
            found, rejected = verified_map(root, files, args.key_file.expanduser())
            result = {"ok": len(found) == len(files), "database_files": len(files),
                      "verified": len(found), "rejected": rejected}
        else:
            result = capture(args)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        if isinstance(error, subprocess.SubprocessError):
            result = {"ok": False, "error": "System preflight failed. Check the WeChat signature and developer tools."}
        else:
            result = {"ok": False, "error": str(error)}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
