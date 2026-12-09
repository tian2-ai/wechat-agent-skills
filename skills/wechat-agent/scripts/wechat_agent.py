#!/usr/bin/env python3
"""Portable WeChat Agent entry point."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import tempfile
from urllib.parse import parse_qs, urlsplit

import reader

OPERATIONS = {"sources", "doctor", "sync", "check", "backup", "verify-backup", "restore", "clip", "clip-batch"}
ARTICLE_LIMIT = 12_000_000


def add_source_args(parser):
    parser.add_argument("--wx-config", type=Path)
    parser.add_argument("--db-dir", type=Path)
    parser.add_argument("--keys", type=Path)
    parser.add_argument("--plain", action="store_true")


def article_identity(url):
    parts = urlsplit(url)
    fields = parse_qs(parts.query)
    if parts.path.rstrip("/") == "/s":
        return tuple(fields[k][0] for k in ("__biz", "mid", "idx"))
    return (parts.path.rstrip("/"),)


def write_new_or_reuse(path, data):
    if path.exists():
        if path.read_bytes() != data:
            raise ValueError("The note already exists and differs. Existing edits are preserved.")
        return
    path.parent.mkdir(exist_ok=True, parents=True)
    with path.open("xb") as file:
        file.write(data)
    if path.read_bytes() != data:
        raise ValueError("Note did not pass read-back verification")


def parse_article(raw):
    from bs4 import BeautifulSoup

    return BeautifulSoup(raw, "html.parser", from_encoding="utf-8")


def saved_page(path):
    with path.expanduser().open("rb") as stream:
        raw = stream.read(ARTICLE_LIMIT + 1)
    if len(raw) > ARTICLE_LIMIT:
        raise ValueError("HTML input exceeds 12 MB")
    return parse_article(raw)


def article_candidates(page):
    candidates = {}
    for selector, attr in (('meta[property="og:url"]', "content"), ('link[rel="canonical"]', "href")):
        for element in page.select(selector):
            url = reader.article_url(element.get(attr) or "")
            if url:
                candidates.setdefault(article_identity(url), url)
    return candidates


def missing_article(page):
    page_text = page.get_text(" ", strip=True)[:3000]
    if "secitptpage" in str(page) or re.search("安全验证|环境异常|验证码|captcha", page_text, re.I):
        return {"status": "needs_browser", "reason": "verification_page"}
    if re.search("已被发布者删除|内容已删除|内容已过期|因违规无法查看", page_text):
        return {"status": "dead", "reason": "deletion_notice"}
    return {"status": "needs_browser", "reason": "article_body_missing"}


def clip(root, args, *, page=None, match_pending=False):
    import storage

    url = reader.article_url(args.url)
    if not url:
        raise ValueError("Use a valid mp.weixin.qq.com article URL")
    identity = article_identity(url)
    vault = args.vault.expanduser().resolve(strict=True) if args.vault else None
    if vault and not vault.is_dir():
        raise ValueError("--vault must be the existing Obsidian vault directory")
    with storage.writer(root):
        if not (root / "sync-health.json").is_file():
            raise ValueError("Run sync before registering an article")
        item_ids = [args.inbox_id] if args.inbox_id else []
        if item_ids or match_pending:
            with closing(reader.connect("inbox.db")) as db:
                if match_pending:
                    rows = db.execute("SELECT id,url FROM items WHERE kind='link' AND status='pending'")
                    item_ids.extend(row["id"] for row in rows
                                    if (url_in_inbox := reader.article_url(row["url"]))
                                    and article_identity(url_in_inbox) == identity)
                if args.inbox_id:
                    row = db.execute("SELECT url FROM items WHERE id=? AND kind='link'", (args.inbox_id,)).fetchone()
                    linked_url = reader.article_url(row["url"]) if row else None
                    if not linked_url or article_identity(linked_url) != identity:
                        raise ValueError("Inbox item and article URL do not have the same identity")
        if page is None and args.html:
            page = saved_page(args.html)
        if page is None:
            import requests

            # No automatic browser verification, redirects, cookies or credentials.
            with requests.get(url, timeout=(6, 12), allow_redirects=False, stream=True) as resp:
                if resp.status_code in (404, 410):
                    return {"status": "dead", "http_status": resp.status_code}
                if resp.status_code != 200:
                    return {"status": "needs_browser", "http_status": resp.status_code}
                raw = bytearray()
                for block in resp.iter_content(65536):
                    raw.extend(block)
                    if len(raw) > ARTICLE_LIMIT:
                        raise ValueError("Article response exceeds 12 MB")
            page = parse_article(bytes(raw))
        body = page.select_one("#js_content")
        if body is None:
            return missing_article(page)
        identities = article_candidates(page)
        if (args.html and identity not in identities) or (identities and identity not in identities):
            return {"status": "identity_mismatch"}
        title = page.select_one("#activity-name") or page.title
        title = title.get_text(" ", strip=True) if title else ""
        for element in body.select("script,style,iframe,form,noscript"):
            element.decompose()
        text = body.get_text("\n", strip=True)
        if not title or not text:
            return {"status": "needs_browser", "reason": "article_empty"}
        account = page.select_one("#js_name")
        author = account.get_text(" ", strip=True) if account else ""
        article_key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:24]
        rel = Path("articles") / f"wechat-{article_key}.md"
        out = root / rel
        digest = hashlib.sha256(text.encode()).hexdigest()
        data = (
            "---\ntitle: " + json.dumps(title, ensure_ascii=False) +
            "\nurl: " + json.dumps(url) +
            "\nauthor: " + json.dumps(author, ensure_ascii=False) +
            "\nbody_sha256: " + digest + "\nreading_status: captured\n---\n\n# " +
            title + "\n\n" + text + "\n"
        ).encode()
        if out.exists():
            existing = out.read_bytes()
            # Preserve the first article version and user edits; check its provenance.
            header = existing.decode().split("---", 2)[1] if existing.startswith(b"---\n") else ""
            if f"body_sha256: {digest}\n" not in header or "\nreading_status: captured\n" not in header:
                return {"status": "changed_existing_note", "path": str(out)}
            data = existing
        write_new_or_reuse(out, data)
        note = None
        if vault:
            note = vault / "WeChat Articles" / rel.name
            write_new_or_reuse(note, data)
        note_hash = storage.sha(out)
        if item_ids:
            with closing(inbox_connection(root)) as db, db:
                completed_at = datetime.now(timezone.utc).timestamp()
                for item_id in item_ids:
                    current = db.execute("SELECT status,result_path,result_sha256 FROM items WHERE id=?",
                                         (item_id,)).fetchone()
                    if not current or (current[0] == "done" and current[1:] != (rel.as_posix(), note_hash)):
                        raise ValueError("Inbox item has changed or has a different verified result")
                    db.execute("UPDATE items SET status='done',result_path=?,result_sha256=?,"
                               "completed_at=coalesce(completed_at,?) WHERE id=?",
                               (rel.as_posix(), note_hash, completed_at, item_id))
        return {"status": "captured", "title": title, "body_chars": len(text),
                "archive_note": str(out), "vault_note": str(note) if note else None,
                "note_sha256": note_hash, "inbox_receipts": len(item_ids)}


def clip_batch(root, args):
    folder = args.html_dir.expanduser().resolve(strict=True)
    if not folder.is_dir():
        raise ValueError("--html-dir must be a directory of saved pages")
    paths = sorted(path for path in folder.iterdir()
                   if path.suffix.lower() in {".html", ".htm"} and not path.is_symlink() and path.is_file())
    if not paths:
        raise ValueError("No .html or .htm files in --html-dir")
    if not (root / "sync-health.json").is_file():
        raise ValueError("Run sync before registering articles")
    vault = args.vault.expanduser().resolve(strict=True) if args.vault else None
    if vault and not vault.is_dir():
        raise ValueError("--vault must be the existing Obsidian vault directory")

    items = []
    for path in paths:
        try:
            page = saved_page(path)
            candidates = article_candidates(page)
            if page.select_one("#js_content") is None:
                result = missing_article(page)
            elif len(candidates) != 1:
                result = {"status": "identity_mismatch", "reason": "missing_or_ambiguous_article_identity"}
            else:
                clip_args = argparse.Namespace(url=next(iter(candidates.values())), html=path, vault=vault, inbox_id=None)
                result = clip(root, clip_args, page=page, match_pending=args.match_inbox)
        except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
            result = {"status": "error", "error": str(exc)}
        items.append({"file": path.name, **result})

    counts = dict(Counter(item["status"] for item in items))
    notes = {item["archive_note"] for item in items if item["status"] == "captured"}
    return {"status": "captured" if counts.get("captured") == len(paths) else "incomplete",
            "pages": len(paths), "article_notes": len(notes), "by_status": counts,
            "inbox_receipts": sum(item.get("inbox_receipts", 0) for item in items), "items": items}


def inbox_connection(root):
    return sqlite3.connect(root / "inbox.db", timeout=5)


def restore(root, source, storage):
    src = source.expanduser().resolve(strict=True)
    if root.exists() or src in root.parents or root in src.parents:
        raise ValueError("Restore into a new, empty local data path")
    storage.verify(src)
    root.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".restore-", dir=root.parent) as temp:
        stage = Path(temp) / "data"
        shutil.copytree(src, stage, copy_function=shutil.copyfile)
        proof = storage.verify(stage)
        (stage / "manifest.json").unlink()
        stage.chmod(0o700)
        os.rename(stage, root)
    return {**proof, **storage.check(root), "restored_to": str(root)}


def main():
    os.umask(0o077)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--home", type=Path, default=Path(os.environ.get("WECHAT_AGENT_HOME", Path.home() / ".wechat-agent")))
    common_args, remaining = common.parse_known_args()
    root = common_args.home.expanduser().resolve()
    reader.BASE = root
    if not remaining or remaining[0] not in OPERATIONS:
        if remaining in ([], ["--help"], ["-h"]):
            print("Use --home PATH before the command. Commands:", ", ".join(sorted(OPERATIONS)))
            print("Read commands: status, chats, messages, search, inbox, favorites, export-chatlab")
            return 0
        return reader.main(remaining)
    import storage
    command = remaining[0]
    parser = argparse.ArgumentParser(prog=f"wechat-agent {command}")
    if command in ("doctor", "sync"):
        add_source_args(parser)
    if command == "sync":
        parser.add_argument("--account")
        parser.add_argument("--source", default="local")
        parser.add_argument("--media-dir", type=Path)
    if command in ("backup", "verify-backup", "restore"):
        parser.add_argument("directory", type=Path)
    if command == "clip":
        parser.add_argument("url")
        parser.add_argument("--html", type=Path)
        parser.add_argument("--vault", type=Path)
        parser.add_argument("--inbox-id")
    if command == "clip-batch":
        parser.add_argument("--html-dir", type=Path, required=True)
        parser.add_argument("--vault", type=Path)
        parser.add_argument("--match-inbox", action="store_true", help="Complete matching pending article cards")
    args = parser.parse_args(remaining[1:])
    try:
        if command == "sources":
            result = storage.sources()
        elif command == "doctor":
            _, files, _, count = storage.load_inputs(args)
            result = {"mode": "plaintext_snapshot" if args.plain else "key_map", "db_files": len(files),
                      "key_entries": None if args.plain else count, "ready": args.plain or count == len(files)}
        elif command == "sync":
            result = storage.sync(root, args)
        elif command == "backup":
            result = storage.backup(root, args.directory)
        elif command == "verify-backup":
            result = storage.verify(args.directory.expanduser())
        elif command == "restore":
            result = restore(root, args.directory, storage)
        elif command == "check":
            result = storage.check(root)
        elif command == "clip-batch":
            result = clip_batch(root, args)
        else:
            result = clip(root, args)
    except (OSError, ValueError, RuntimeError, sqlite3.Error, KeyError, ImportError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    ok = result.get("ready", True) and result.get("status", "captured") == "captured"
    print(json.dumps({"ok": ok, **result}, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
