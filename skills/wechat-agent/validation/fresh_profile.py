"""macOS smoke test with synthetic content and independently encrypted SQLite pages."""
import ctypes
import ctypes.util
import hashlib
import hmac
import json
import os
from pathlib import Path
import sqlite3
import struct
import subprocess
import sys
import tempfile
import zstandard
from Crypto.Cipher import AES

CLI = Path(__file__).resolve().parents[1] / "scripts/wechat_agent.py"
URL = "https://mp.weixin.qq.com/s?__biz=fixture&mid=123&idx=1&sn=test"
KEY = bytes(range(32))
WRONG = bytes(range(1, 33))


def fixtures(path, queries):
    lib = ctypes.CDLL(ctypes.util.find_library("sqlite3"))
    c = ctypes.c_void_p()
    lib.sqlite3_open.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_void_p)]
    lib.sqlite3_file_control.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p]
    lib.sqlite3_exec.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    lib.sqlite3_close.argtypes = [ctypes.c_void_p]
    assert lib.sqlite3_open(os.fsencode(path), ctypes.byref(c)) == 0
    try:
        reserve = ctypes.c_int(80)
        assert lib.sqlite3_file_control(c, b"main", 38, ctypes.byref(reserve)) == 0
        assert lib.sqlite3_exec(c, ("PRAGMA page_size=4096;" + queries).encode(), None, None, None) == 0
    finally:
        assert lib.sqlite3_close(c) == 0
    plain = path.read_bytes()
    assert plain[20] == 80 and len(plain) % 4096 == 0
    salt = b"fixture salt 123"
    mac = hashlib.pbkdf2_hmac("sha512", KEY, bytes(v ^ 0x3a for v in salt), 2, 32)
    output = bytearray()
    for offset in range(0, len(plain), 4096):
        page = plain[offset:offset + 4096]
        index = offset // 4096 + 1
        iv = index.to_bytes(16, "little")
        ct = AES.new(KEY, AES.MODE_CBC, iv).encrypt(page[16 if index == 1 else 0:4016])
        hm = hmac.new(mac, ct + iv + struct.pack("<I", index), hashlib.sha512).digest()
        output.extend((salt if index == 1 else b"") + ct + iv + hm)
    path.write_bytes(output)


def call(base, *args, ok=True):
    process = subprocess.run([sys.executable, str(CLI), "--home", str(base), *map(str, args)],
                             capture_output=True, text=True, timeout=20)
    assert (process.returncode == 0) == ok, (args[0], process.stdout, process.stderr)
    result = json.loads(process.stdout)
    assert result["ok"] == ok, result
    assert KEY.hex() not in process.stdout and WRONG.hex() not in process.stdout
    return result


with tempfile.TemporaryDirectory(prefix="wechat-agent-fresh-") as temp:
    area = Path(temp)
    source = area / "account_fixture" / "db_storage"
    (source / "message").mkdir(parents=True)
    (source / "favorite").mkdir()
    (source / "contact").mkdir()
    me = "account"
    chat = "filehelper"
    tab = "Msg_" + hashlib.md5(chat.encode()).hexdigest()
    packed = zstandard.ZstdCompressor().compress("新用户验收".encode()).hex()
    card = "<msg><appmsg><type>5</type><title>测试文章</title><url>" + URL.replace("&", "&amp;") + "</url></appmsg></msg>"
    fixtures(source / "message/message_0.db", f"""
      CREATE TABLE Name2Id(user_name TEXT);
      INSERT INTO Name2Id VALUES ('{me}'), ('{chat}');
      CREATE TABLE {tab}(local_id INTEGER,server_id INTEGER,create_time INTEGER,real_sender_id INTEGER,local_type INTEGER,message_content BLOB);
      INSERT INTO {tab} VALUES (1,9007199254740993,1796000000,1,1,X'{packed}');
      INSERT INTO {tab} VALUES (2,9007199254740994,1796000001,1,49,'{card}');
    """)
    fixtures(source / "favorite/favorite.db", f"""
      CREATE TABLE fav_db_item(local_id INTEGER,server_id INTEGER,type INTEGER,update_time INTEGER,star INTEGER,content TEXT);
      INSERT INTO fav_db_item VALUES(1,4,5,1796000000,0,'<favitem><weburlitem><pagetitle>测试文章</pagetitle></weburlitem><source><link>{URL.replace("&", "&amp;")}</link></source></favitem>');
    """)
    fixtures(source / "contact/contact.db", f"""
      CREATE TABLE contact(username TEXT,remark TEXT,nick_name TEXT,alias TEXT);
      INSERT INTO contact VALUES ('{chat}','文件传输助手','','');
    """)
    # The portable collector preserves custom encrypted FTS pairs separately.
    (source / "message/message_fts.db").write_bytes(b"opaque fixture search index")
    keys = area / "all_keys.json"
    paths = [p.relative_to(source).as_posix() for p in source.rglob("*.db")]
    config = area / "config.json"
    config.write_text(json.dumps({"db_dir": str(source), "keys_file": keys.name}))
    options = ("--wx-config", config)
    base = area / "new-home"
    media = area / "account_fixture/msg"
    media.mkdir()
    (media / "example.txt").write_bytes(b"synthetic attachment")
    keys.write_text(json.dumps({p.replace("/", "\\"): {"enc_key": WRONG.hex()} for p in paths}))
    keys.chmod(0o600)
    wrong = call(base, "sync", *options, ok=False)
    assert "HMAC" in wrong["error"] and not (base / "archive.db").exists()
    keys.write_text(json.dumps({p.replace("/", "\\"): {"enc_key": KEY.hex()} for p in paths}))
    assert call(base, "doctor", *options)["key_entries"] == 4
    first = call(base, "sync", *options, "--media-dir", media)
    assert (first["decrypted_verified"], first["encrypted_fts"], first["messages"]) == (3, 1, 2)
    assert call(base, "sync", *options, "--media-dir", media)["messages"] == 2
    assert call(base, "chats", "--name", "文件传输助手")["items"][0]["chat"] == chat
    search = call(base, "search", "新用户", "--chat", chat)["items"]
    assert search[0]["text"] == "新用户验收" and search[0]["server_id"] == "9007199254740993"
    cursor = call(base, "messages", "--chat", chat, "--limit", "1")["next_cursor"]
    assert call(base, "messages", "--chat", chat, "--limit", "1", "--cursor", cursor)["items"][0]["id"] == search[0]["id"]
    export = area / "chatlab.jsonl"
    command = ("export-chatlab", "--chat", chat, "--output", export)
    assert call(base, *command, "--since", "2026-11-30", "--until", "2026-12-01")["messages"] == 2
    records = [json.loads(line) for line in export.read_text(encoding="utf-8").splitlines()]
    assert records[0]["meta"]["ownerId"] == me
    assert [(row["platformMessageId"], row["type"], row["content"]) for row in records if row["_type"] == "message"] == [
        ("9007199254740993", 0, "新用户验收"), ("9007199254740994", 7, None),
    ]
    original_export = export.read_bytes()
    assert "already exists" in call(base, *command, ok=False)["error"]
    assert export.read_bytes() == original_export
    private_export = area / "chatlab-metadata.jsonl"
    assert call(base, "export-chatlab", "--chat", chat, "--metadata-only", "--output", private_export)["messages"] == 2
    private_records = private_export.read_text(encoding="utf-8").splitlines()
    assert json.loads(private_records[0])["meta"]["sourceSessionId"] == records[0]["meta"]["sourceSessionId"]
    assert all("新用户验收" not in line for line in private_records)
    assert call(base, "favorites", "--links")["items"][0]["article_url"] == URL
    item = call(base, "inbox", "--kind", "link")["items"][0]
    assert item["article_url"] == URL
    html = area / "browser.html"
    html.write_text("<title>微信公众平台</title><p>安全验证</p>", encoding="utf-8")
    assert call(base, "clip", URL, "--html", html, "--inbox-id", item["id"], ok=False)["status"] == "needs_browser"
    assert call(base, "inbox", "--kind", "link")["total"] == 1
    html.write_text(f'<link rel="canonical" href="{URL}"><h1 id="activity-name">测试文章</h1><div id="js_content">独立资料内容。</div>', encoding="utf-8")
    vault = area / "vault"
    vault.mkdir()
    pages = area / "pages"
    pages.mkdir()
    (pages / "01-verification.html").write_text("<p>安全验证</p>", encoding="utf-8")
    (pages / "02-saved.html").write_bytes(html.read_bytes())
    (pages / "03-again.htm").write_bytes(html.read_bytes())
    (pages / "04-unknown.html").write_text('<title>测试</title><div id="js_content">缺少来源。</div>', encoding="utf-8")
    batch_command = ("clip-batch", "--html-dir", pages, "--vault", vault)
    batch = call(base, *batch_command, ok=False)
    assert batch["by_status"] == {"needs_browser": 1, "captured": 2, "identity_mismatch": 1}
    assert batch["article_notes"] == 1 and batch["inbox_receipts"] == 0
    assert call(base, "inbox", "--kind", "link")["total"] == 1
    assert call(base, *batch_command, "--match-inbox", ok=False)["inbox_receipts"] == 1
    assert call(base, *batch_command, "--match-inbox", ok=False)["inbox_receipts"] == 0
    note = call(base, "clip", URL, "--html", html, "--vault", vault, "--inbox-id", item["id"])
    assert Path(note["vault_note"]).is_file()
    assert call(base, "clip", URL, "--html", html, "--vault", vault, "--inbox-id", item["id"])["note_sha256"] == note["note_sha256"]
    assert len(list(vault.rglob("*.md"))) == 1
    assert call(base, "inbox", "--status", "done", "--kind", "link")["total"] == 1
    assert call(base, "check")["article_receipts"] == 1
    backup = area / "backup"
    proof = call(base, "backup", backup)
    recovered = area / "restored"
    restore = call(recovered, "restore", backup)
    assert restore["messages"] == 2 and restore["article_receipts"] == 1 and restore["objects"] == 1
    assert call(recovered, "favorites", "--links")["total"] == 1
    assert not (backup / keys.name).exists()
    (backup / "sync-health.json").write_text("{}")
    assert "checksum" in call(base, "verify-backup", backup, ok=False)["error"]
    print(json.dumps({"encrypted_fixture": first["database_files"], "wrong_key_refused": True,
                      "replay_messages": 2, "restore_files": proof["verified_files"],
                      "restored_article_receipt": 1, "tampered_backup_refused": True,
                      "chatlab_messages": 2, "batch_status": batch["by_status"], "batch_article_notes": 1}))
