"""Export an account-scoped snapshot in the ChatLab JSONL 0.0.2 format."""

import hashlib
import json
import os
from pathlib import Path
import tempfile
import time

from inbox import metadata
from reader import contact_names, message_scope, scrub


CHATLAB_TYPES = {1: 0, 3: 1, 34: 2, 43: 3, 47: 5, 48: 8, 42: 27, 50: 23, 10000: 80, 10002: 81}
APP_TYPES = {5: 7, 6: 4, 19: 26, 33: 24, 36: 24, 57: 25}
UNKNOWN_SENDER = "UNKNOWN"


def message_type(raw_type, body):
    kind = (raw_type or 0) & 0xffffffff
    if kind == 49:
        subtype = raw_type >> 32
        if subtype in APP_TYPES:
            return APP_TYPES[subtype]
        card, _, _ = metadata(body or "", kind)
        return {"link": 7, "attachment": 4}.get(card, 99)
    return CHATLAB_TYPES.get(kind, 99)


def export_chatlab(db, args):
    if not args.chat.strip():
        raise ValueError("Specify a non-empty exact conversation ID")
    requested = args.output.expanduser()
    if requested.suffix.lower() != ".jsonl":
        raise ValueError("Use a new .jsonl output file")
    output = requested.parent.resolve(strict=True) / requested.name
    if os.path.lexists(output):
        raise ValueError("Output already exists. Choose a new file")

    where, values = message_scope(db, args)
    condition = " FROM messages WHERE " + " AND ".join(where)
    owner = db.execute("SELECT account" + condition + " LIMIT 1", values).fetchone()
    if owner is None:
        raise ValueError("No messages match this conversation and date range")
    owner = owner[0]
    participants = {sender or UNKNOWN_SENDER for sender, in db.execute(
        "SELECT DISTINCT sender" + condition, values
    )} | {owner}

    names, _ = contact_names()

    def name(identity):
        return next((clean for value in names.get(identity, ()) if (clean := scrub(value, 120))), identity)

    member_names = {identity: name(identity) for identity in participants}
    is_group = args.chat.endswith("@chatroom")
    session_hash = hashlib.sha256(json.dumps([owner, args.chat], ensure_ascii=False).encode("utf-8")).hexdigest()
    meta = {"name": name(args.chat), "platform": "wechat", "type": "group" if is_group else "private",
            "ownerId": owner, "sourceSessionId": f"wechat_{session_hash}"}
    if is_group:
        meta["groupId"] = args.chat
    header = {"_type": "header", "chatlab": {"version": "0.0.2", "exportedAt": int(time.time()),
                                           "generator": "wechat-agent"}, "meta": meta}

    count = 0
    fd, temporary = tempfile.mkstemp(dir=output.parent, prefix=".chatlab-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            def write(record):
                stream.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")

            write(header)
            for identity, display in sorted(member_names.items()):
                write({"_type": "member", "platformId": identity, "accountName": display})
            rows = db.execute("SELECT k,server_id,ts,sender,local_type,content" + condition + " ORDER BY ts,k", values)
            for key, server_id, timestamp, sender, local_type, body in rows:
                if not isinstance(timestamp, int) or not 0 <= timestamp < 100_000_000_000:
                    raise ValueError("Archive contains a message without a valid Unix timestamp in seconds")
                sender = sender or UNKNOWN_SENDER
                kind = message_type(local_type, body)
                content = None
                if kind == 0:
                    content = "" if args.metadata_only else scrub(body, len(body or ""))
                stable_id = str(server_id) if server_id and str(server_id) != "0" else f"local:{key}"
                write({"_type": "message", "platformMessageId": stable_id, "sender": sender,
                       "accountName": member_names[sender], "timestamp": timestamp, "type": kind, "content": content})
                count += 1
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, output)
    finally:
        Path(temporary).unlink(missing_ok=True)

    return {"path": str(output), "format": "chatlab-jsonl", "version": "0.0.2", "messages": count,
            "members": len(participants), "metadata_only": args.metadata_only}
