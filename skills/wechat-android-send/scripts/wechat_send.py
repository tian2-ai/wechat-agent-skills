#!/usr/bin/env python3
"""Local, one-recipient Android WeChat UI helper. Never searches contacts or logs message bodies."""
import argparse
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import sqlite3
import stat
import struct
import subprocess
import sys
import tempfile
import time
from urllib.parse import quote

HOME = Path.home() / ".local" / "share" / "wechat-android-send"
PKG = "com.tencent.mm"
TYPES = {"text": 1, "image": 3, "file": (6 << 32) | 49}
TTL = 90


class Blocked(Exception):
    pass


def require(condition, message):
    if not condition:
        raise Blocked(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(path):
    with path.open("rb") as f:
        h = hashlib.sha256()
        for b in iter(lambda: f.read(1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()


def unique(pairs):
    require(len(pairs) == len(dict(pairs)), "duplicate_spec_field")
    return dict(pairs)


READBACK = ("status", "purge-screen", "verify")


def check_id(value):
    require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{3,95}", value), "request_id")


def binding(d):
    return sha(json.dumps(d, sort_keys=True, ensure_ascii=True).encode())


def load(path, metadata_only=False):
    path = Path(path).absolute()
    require(path.is_file() and not path.is_symlink() and path.stat().st_size < 65536, "bad_spec")
    d = json.loads(path.read_text("utf-8"), object_pairs_hook=unique)
    fields = {"request_id", "serial", "account", "chat", "label", "kind", "payload"}
    require(isinstance(d, dict) and fields <= d.keys() <= fields | {"port", "avd", "source"}, "spec_fields")
    for key in d.keys() - {"port"}:
        value = d[key]
        require(isinstance(value, str) and value.strip() and value.isprintable(), "bad_spec_value")
    require(d["kind"] in TYPES, "kind")
    check_id(d["request_id"])
    require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", d["serial"]), "serial")
    port = d.setdefault("port", 5037)
    require(type(port) is int and 0 < port < 65536, "port")
    d.setdefault("source", "android")
    p = path.parent / d["payload"]
    if metadata_only:
        d["payload"] = str(p.parent.resolve() / p.name)
        return d
    require(p.is_file() and not p.is_symlink() and p.stat().st_size > 0, "missing_or_empty_payload")
    d["size"] = p.stat().st_size
    if d["kind"] == "text":
        require(d["size"] <= 1024 * 1024, "text_too_large")
        text = p.read_bytes().decode("utf-8")
        require(text.strip() and all(c.isprintable() or c in "\n\t\u200d" for c in text),
                "use_utf8_plain_text_with_LF")
        require(not text.startswith("\ufeff"), "remove_bom")
    else:
        require(re.fullmatch(r"[\w][\w .()+-]*", p.name) and len(p.name.encode()) <= 220,
                "use_simple_filename")
        if d["kind"] == "image":
            with p.open("rb") as f:
                b = f.read(12)
            require((p.suffix.lower() == ".png" and b.startswith(b"\x89PNG\r\n\x1a\n")) or
                    (p.suffix.lower() in (".jpg", ".jpeg") and b.startswith(b"\xff\xd8\xff")),
                    "choose_png_or_jpeg")
    d["payload"] = str(p.resolve())
    d["sha256"] = digest(p)
    d["binding"] = binding(d)
    return d


def run(argv, data=None, timeout=12):
    env = os.environ.copy()
    for k in ("ANDROID_SERIAL", "ADB_SERVER_SOCKET", "ANDROID_ADB_SERVER_PORT",
              "ANDROID_ADB_SERVER_ADDRESS"):
        env.pop(k, None)
    result = subprocess.run(argv, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env=env, timeout=timeout, check=False)
    require(result.returncode == 0, "command_failed")
    return result.stdout


class Device:
    def __init__(self, d, adb):
        self.d = d
        self.prefix = [adb, "-P", str(d["port"]), "-s", d["serial"]]

    def call(self, *args, timeout=12):
        return run(self.prefix + list(args), timeout=timeout)

    def focus(self):
        require(self.call("get-state").strip() == b"device", "device_unavailable")
        if "avd" in self.d:
            require(self.call("shell", "getprop", "ro.boot.qemu.avd_name").decode().strip()
                    == self.d["avd"], "avd_mismatch")
        text = self.call("shell", "dumpsys", "window", "windows").decode(errors="replace")
        lines = [line.strip() for line in text.splitlines()
                 if "mCurrentFocus=" in line and "mCurrentFocus=null" not in line]
        if not lines:
            text = self.call("shell", "dumpsys", "window").decode(errors="replace")
            lines = [line.strip() for line in text.splitlines()
                     if "mCurrentFocus=" in line and "mCurrentFocus=null" not in line]
        require(len(lines) == 1 and " " + PKG + "/" in lines[0], "need_one_foreground_wechat_window")
        return sha(lines[0].encode())

    def frame(self):
        focus = self.focus()
        data = self.call("exec-out", "screencap", "-p")
        require(data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 32 and
                data[12:16] == b"IHDR" and b"IEND" in data[-16:], "no_screen")
        require(focus == self.focus(), "focus_changed")
        return data, focus

    def push(self, remote):
        p = Path(self.d["payload"])
        # Upload an immutable local copy. Never replace an existing user directory.
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "payload"
            shutil.copyfile(p, copy)
            require(digest(copy) == self.d["sha256"], "changed_source")
            self.call("shell", "mkdir " + shlex.quote(remote.rsplit("/", 1)[0]))
            self.call("push", str(copy), remote, timeout=180)
        self.check_file(remote)
        if self.d["kind"] == "image":
            uri = "file://" + quote(remote, safe="/")
            self.call("shell", "am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d "
                      + shlex.quote(uri))

    def check_file(self, remote):
        result = self.call("shell", "sha256sum " + shlex.quote(remote), timeout=120)
        require(result.split()[:1] == [self.d["sha256"].encode()], "device_file_changed")

    def tap(self, x, y):
        self.call("shell", "input", "tap", str(x), str(y))


def copy_text(d):
    raw = Path(d["payload"]).read_bytes()
    require(sha(raw) == d["sha256"], "changed_source")
    write_clipboard(raw)


def clip_commands():
    if sys.platform == "darwin":
        put, get = ["/usr/bin/pbcopy"], ["/usr/bin/pbpaste"]
    elif os.environ.get("WAYLAND_DISPLAY"):
        put, get = ["wl-copy"], ["wl-paste", "--no-newline"]
    else:
        put, get = ["xclip", "-selection", "clipboard"], ["xclip", "-selection", "clipboard", "-o"]
    return put, get


def write_clipboard(raw):
    put, get = clip_commands()
    # Clipboard programs may keep a background owner. Do not inherit capture pipes.
    require(subprocess.run(put, input=raw, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=8).returncode == 0 and run(get) == raw, "clipboard_not_exact")


def write_private(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


@contextlib.contextmanager
def locked(home):
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(not home.is_symlink() and home.stat().st_uid == os.getuid() and
            stat.S_IMODE(home.stat().st_mode) == 0o700, "private_state_directory_required")
    with (home / "device.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def evidence(d, archive, start):
    # Single positive Android observation in a bounded time window. Recompressed
    # images are candidates only. Match the actual file bytes, never its name.
    with contextlib.closing(sqlite3.connect(Path(archive).resolve().as_uri() + "?mode=ro",
                                           uri=True, timeout=3)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        results = db.execute("""
          SELECT m.k,m.server_id,m.ts,m.content FROM messages m
          WHERE m.account=? AND m.chat=? AND m.is_send=1 AND m.local_type=?
          AND m.ts BETWEEN ? AND ? AND EXISTS
          (SELECT 1 FROM observations o WHERE o.source=? AND o.k=m.k)""",
          (d["account"], d["chat"], TYPES[d["kind"]], start, start + 300, d["source"]))
        candidates, exact = [], []
        for key, sid, ts, body in results:
            # Count pending rows too. A valid id cannot hide a competing, unsynced send.
            candidates.append(str(sid))
            if not re.fullmatch(r"-?[1-9]\d*", str(sid)):
                continue
            if d["kind"] == "text":
                same = isinstance(body, str) and sha(body.encode()) == d["sha256"]
            else:
                refs = db.execute("""SELECT category,sha256 FROM message_attachments
                  WHERE source=? AND msg_k=? AND status='archived'""", (d["source"], key))
                valid = ("file",) if d["kind"] == "file" else ("image_full", "image_hd")
                same = any(kind in valid and h == d["sha256"] for kind, h in refs)
            if same:
                exact.append(str(sid))
    result = {"candidates": len(candidates), "exact": len(exact)}
    if len(exact) == 1 and len(candidates) == 1:
        result.update(state="archive_match", server_id_sha256=sha(exact[0].encode()))
    elif (len(candidates) == 1 and d["kind"] == "image"
          and re.fullmatch(r"-?[1-9]\d*", candidates[0])):
        result.update(state="image_needs_visual_check")
    else:
        result.update(state="unconfirmed")
    return result


def execute(args, d, device, home=HOME):
    cmd = args.action
    check_id(d["request_id"])
    if cmd == "plan":
        return dict(state="offline_plan", kind=d["kind"], plan=d["binding"],
                    size=d["size"], sha256=d["sha256"])
    if cmd == "doctor":
        device.focus()
        return {"state": "wechat_foreground", "identity_checked": False}
    require(args.plan and re.fullmatch(r"[0-9a-f]{64}", args.plan), "plan_required")
    if cmd not in READBACK:
        require(args.plan == d["binding"], "plan_changed")
    job = home / sha(d["request_id"].encode())
    with locked(home):
        job.mkdir(mode=0o700, exist_ok=True)
        require(not job.is_symlink(), "unsafe_state_path")
        ledger = job / "receipt.json"
        png = job / "review.png"
        if not ledger.exists() and cmd in READBACK:
            require(cmd == "status", "no_local_record")
            return dict(state="no_local_record", plan=args.plan)
        if ledger.exists():
            record = json.loads(ledger.read_text())
        else:
            record = dict(state="new", plan=d["binding"], size=d["size"],
                          sha256=d["sha256"], kind=d["kind"])
        require(record["plan"] == args.plan, "request_id_reused")
        base = {k: record[k] for k in ("kind", "plan", "size", "sha256")}
        kind = base["kind"]
        state = record["state"]

        def save(new_state, **values):
            record.update(state=new_state, **values)
            write_private(ledger, json.dumps(record, sort_keys=True).encode())
            return dict(base, state=new_state)

        if cmd == "status":
            return dict(base, state=state, attempted_at=record.get("attempted_at"),
                        folders=record.get("folders", []), staged_at=record.get("staged_at"))
        if cmd == "purge-screen":
            if png.exists():
                png.unlink()
            record.pop("frame", None)
            return save(state)
        if cmd == "verify":
            require("attempted_at" in record and args.archive, "need_attempt_and_archive")
            expected = dict(d, size=base["size"], sha256=base["sha256"])
            expected.pop("binding", None)
            require(binding(expected) == args.plan, "spec_changed")
            return evidence(expected, args.archive, record["attempted_at"])
        require("attempted_at" not in record, "already_attempted_do_not_resend")
        if cmd in ("mark", "review", "send"):
            require(state in ("staged", "marked", "review"), "wrong_phase")
            require(0 <= time.time() - record["staged_at"] < 900, "staging_expired")
        if cmd == "mark":
            require(kind == "text" and state in ("staged", "marked"), "wrong_phase")
            device.focus()
            write_clipboard(("check-" + secrets.token_hex(24)).encode())
            return save("marked")
        if cmd in ("chat", "review"):
            if cmd == "review" and kind == "text":
                require(state in ("marked", "review"), "mark_clipboard_before_copy")
                require(sha(run(clip_commands()[1])) == d["sha256"], "draft_readback_mismatch")
            if cmd == "chat":
                record.pop("staged_at", None)
                record.pop("remote", None)
            data, focus = device.frame()
            write_private(png, data)
            result = save(cmd, frame=sha(data), focus=focus, observed=time.time())
            return dict(result, screen=str(png), frame=record["frame"], expires_in=TTL)
        require((cmd == "stage" and state == "chat") or (cmd == "send" and state == "review"),
                "wrong_phase")
        require(args.frame and args.frame == record.get("frame") and png.is_file()
                and digest(png) == args.frame, "review_frame_required")
        if cmd == "send":
            require(args.authorized == d["binding"] and args.at and
                    re.fullmatch(r"[0-9]{1,5},[0-9]{1,5}", args.at), "missing_authorization_or_point")
            if kind != "text":
                device.check_file(record["remote"])
        require(0 <= time.time() - record["observed"] <= TTL, "frame_expired")
        data, focus = device.frame()
        require(focus == record["focus"] and sha(data) == args.frame and
                0 <= time.time() - record["observed"] <= TTL, "screen_changed_review_again")
        if cmd == "stage":
            if kind == "text":
                copy_text(d)
                result = save("staged", staged_at=time.time())
                return dict(result, next="paste_and_compare_entire_draft")
            directory = "Pictures" if kind == "image" else "Download"
            remote = "/sdcard/{}/wx-{}/{}".format(directory, secrets.token_hex(8),
                                                  Path(d["payload"]).name)
            record.setdefault("folders", []).append(remote.rsplit("/", 1)[0])
            save("chat")
            device.push(remote)
            result = save("staged", staged_at=time.time(), remote=remote)
            return dict(result, folder=remote.rsplit("/", 1)[0], next="select_exactly_one_item")
        x, y = map(int, args.at.split(","))
        width, height = struct.unpack(">II", data[16:24])
        require(0 < x < width and 0 < y < height, "point_outside_frame")
        # Persist a tombstone BEFORE input. If the process dies or ADB times out,
        # a second invocation may verify this job, but never click again.
        save("uncertain", attempted_at=int(time.time()))
        try:
            device.tap(x, y)
        except (Blocked, OSError, subprocess.SubprocessError):
            raise Blocked("tap_uncertain_do_not_resend") from None
        return save("tap_submitted_unconfirmed")


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["plan", "doctor", "chat", "stage", "mark", "review",
                                      "send", "status", "verify", "purge-screen"])
    identity = p.add_mutually_exclusive_group(required=True)
    identity.add_argument("--spec", type=Path)
    identity.add_argument("--request-id", help="status and purge-screen only, with the original plan")
    p.add_argument("--adb", default="adb")
    p.add_argument("--plan")
    p.add_argument("--frame")
    p.add_argument("--authorized", help="approved plan hash, only after visual and authority checks")
    p.add_argument("--at", help="center of the inspected Send button, native screenshot pixels X,Y")
    p.add_argument("--archive", type=Path)
    args = p.parse_args()
    try:
        if args.request_id is not None:
            require(args.action in ("status", "purge-screen"), "spec_required")
            d = {"request_id": args.request_id}
        else:
            d = load(args.spec, metadata_only=args.action in READBACK)
        device = None if args.action in READBACK else Device(d, args.adb)
        result = execute(args, d, device)
        print(json.dumps(result, sort_keys=True))
        return 2 if result["state"] in ("uncertain", "unconfirmed", "image_needs_visual_check",
                                        "no_local_record", "tap_submitted_unconfirmed") else 0
    except (Blocked, OSError, ValueError, TypeError, subprocess.SubprocessError, sqlite3.Error,
            KeyError, AttributeError, OverflowError) as e:
        reason = str(e) if isinstance(e, Blocked) else type(e).__name__
        print(json.dumps({"state": "stopped", "reason": reason, "auto_retry": False}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
