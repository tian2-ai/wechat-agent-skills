"""Exercise the public CLIs in temporary directories. Uses synthetic data only."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile

from example import ACCOUNT, DATABASES, PAYLOAD, SERVER, STAMP, example, seal

HERE = Path(__file__).resolve().parent
ANDROID = HERE / "wechat_android.py"
AGENT = HERE.parents[1] / "wechat-agent/scripts/wechat_agent.py"


def call(cli, home, *args, ok=True):
    run = subprocess.run([sys.executable, str(cli), "--home", str(home), *map(str, args)],
                         text=True, capture_output=True, timeout=30)
    assert run.returncode == (0 if ok else 1), (args, run.stdout, run.stderr)
    response = json.loads(run.stdout)
    assert response["ok"] is ok, response
    return response


def change(dbfile, sql, *args):
    with closing(sqlite3.connect(dbfile)) as db, db:
        db.execute(sql, args)


def test(area):
    bundle, home, restored, backup = (area / s for s in ("bundle", "home", "restored", "backup"))
    example(bundle)
    main, fav, index = (bundle / name for name in DATABASES)
    media = bundle / "media"
    archive = home / "archive.db"

    def sync(ok=True, account=ACCOUNT, source="android"):
        return call(ANDROID, home, "--source", source, "sync", "--account", account, "--bundle", bundle, ok=ok)

    def query(*args):
        return call(ANDROID, home, *args)["items"]

    def rows(sql):
        with closing(sqlite3.connect(archive)) as db:
            return db.execute(sql).fetchall()

    def unchanged():
        before = [hashlib.sha256((home / p).read_bytes()).digest()
                  for p in ("archive.db", "inbox.db", "sync-health.json", "sync-attempt.json")]
        sync(False)
        assert before == [hashlib.sha256((home / p).read_bytes()).digest()
                          for p in ("archive.db", "inbox.db", "sync-health.json", "sync-attempt.json")]

    # Only the WAL contains this committed change.
    with closing(sqlite3.connect(main)) as writer:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("UPDATE message SET content='member:'||char(10)||'wal text' WHERE msgId=1")
        writer.commit()
        seal(bundle)
        wal = bundle / (main.name + "-wal")
        assert wal.stat().st_size > 32
        original = wal.read_bytes()
        snapshot = main.read_bytes()
        assert sync()["messages"] == 5
        assert sync()["messages"] == 5
        assert wal.read_bytes() == original and main.read_bytes() == snapshot
        assert rows("SELECT count(*) FROM revisions") == [(6,)]
        assert rows("SELECT count(*) FROM observations") == [(5,)]
        assert rows("SELECT count(*) FROM files") == [(3,)]
        assert rows("SELECT count(*) FROM messages WHERE chat='feed'") == [(0,)]
        assert len(query("contacts")) == 2 and len(query("favorites")) == len(query("pushes")) == 1
        item = call(AGENT, home, "search", "wal text", "--chat", "room@chatroom")["items"][0]
        assert item["sender"] == "member" and item["server_id"] == SERVER
        assert rows("SELECT ts FROM messages WHERE content='wal text'") == [(STAMP // 1000,)]
        assert call(AGENT, home, "inbox")["total"] == 2
        assert rows("SELECT local_type FROM messages WHERE local_type>49") == [((6 << 32) + 49,)]
        # Corrupt separate export copies, never the open writer.
        for replacement in (None, original[:-1], original[:-1] + bytes([original[-1] ^ 1])):
            bad = area / "bad"
            shutil.copytree(bundle, bad)
            sidecar = bad / wal.name
            if replacement is None:
                sidecar.unlink()
            else:
                sidecar.write_bytes(replacement)
                seal(bad)
            bundle, good = bad, bundle
            unchanged()
            bundle = good
            shutil.rmtree(bad)

    seal(bundle)
    sync(False, account="other")
    change(fav, "UPDATE export_info SET account='other'")
    seal(bundle)
    unchanged()
    change(fav, "UPDATE export_info SET account=?", ACCOUNT)
    seal(bundle)
    change(archive, "INSERT INTO observations VALUES('desktop','part','table','1',?)", item["id"])
    change(archive, "UPDATE messages SET content='desktop' WHERE k=?", item["id"])
    change(main, "UPDATE message SET content='changed' WHERE msgId=1")
    change(main, "UPDATE message SET content='revoked',type=10000 WHERE msgId=2")
    seal(bundle)
    assert sync()["messages"] == 5
    assert rows("SELECT count(*) FROM revisions") == [(8,)]
    assert rows("SELECT count(*) FROM messages WHERE content='desktop'") == [(1,)]
    assert rows("SELECT local_type FROM messages WHERE content='revoked'") == [(10000,)]
    assert sync(source="android-second")["messages"] == 6
    assert rows("SELECT count(*) FROM messages WHERE server_id='0'") == [(2,)]
    assert call(ANDROID, home, "check")["attachments"] == {
        "archived": 3, "partial": 1, "not_downloaded": 1, "unverified": 1}
    assert query("attachments", "--category", "image_thumb")[0]["status"] == "archived"
    assert query("attachments", "--category", "image_full")[0]["status"] == "not_downloaded"
    digest = hashlib.sha256(PAYLOAD).hexdigest()
    assert [r["sha256"] for r in query("attachments", "--chat", "filehelper")] == [digest, digest]
    assert not query("attachments", "--since", "2030-01-01")
    assert len(query("attachments", "--until", "2030-01-01", "--limit", 2)) == 2
    assert call(AGENT, home, "status")["unique_file_objects"] == 2
    path = Path("objects") / digest[:2] / digest
    assert (home / path).read_bytes() == PAYLOAD
    (media / "late").write_bytes(b"original")
    sync()
    (media / "late").unlink()
    sync()
    assert query("attachments", "--category", "image_full")[0]["status"] == "archived"
    pointer = media / "doc⌖"
    uuid = pointer.read_text()
    pointer.write_text("../" + "x" * 33)
    unchanged()
    pointer.write_text(uuid)
    target = media / ".ref/d" / uuid
    target.unlink()
    target.symlink_to(area / "outside")
    unchanged()
    target.unlink()
    target.write_bytes(PAYLOAD)
    for unsafe in ("../outside", "/absolute", "link/file", "a\\b"):
        if unsafe == "link/file":
            (media / "link").symlink_to(area, target_is_directory=True)
        change(index, "UPDATE attachment SET path=? WHERE path='copy'", unsafe)
        seal(bundle)
        unchanged()
        change(index, "UPDATE attachment SET path='copy' WHERE path=?", unsafe)
    change(main, "INSERT INTO message SELECT 7,msgSvrId,talker,createTime,isSend,type,content FROM message WHERE msgId=1")
    change(index, "DELETE FROM attachment WHERE category='image_full'")
    for snapshot in (main, fav, index):
        change(snapshot, "UPDATE export_info SET generation=2")
    seal(bundle, 2)
    assert sync()["generation"] == 2
    assert sync(source="android-third")["generation"] == 2
    assert call(ANDROID, home, "--source", "android-third", "attachments",
                "--category", "image_full")["items"][0]["status"] == "not_downloaded"
    for snapshot in (main, fav, index):
        change(snapshot, "UPDATE export_info SET generation=1")
    seal(bundle)
    unchanged()
    for snapshot in (main, fav, index):
        change(snapshot, "UPDATE export_info SET generation=2")
    good = fav.read_bytes()
    fav.write_bytes(b"not SQLite")
    seal(bundle, 2)
    unchanged()
    fav.write_bytes(good)
    unchanged()
    seal(bundle, 2)
    assert sync()["messages"] == 7
    call(AGENT, home, "backup", backup)
    call(AGENT, home, "verify-backup", backup)
    assert call(AGENT, restored, "restore", backup)["messages"] == 7
    assert call(ANDROID, restored, "check")["attachments"]["archived"] == 4
    assert (restored / path).read_bytes() == PAYLOAD
    assert call(AGENT, restored, "messages", "--chat", "room@chatroom")["items"]
    (restored / path).write_bytes(b"x" * len(PAYLOAD))
    call(ANDROID, restored, "check", ok=False)
    (backup / path).write_bytes(b"bad")
    call(AGENT, home, "verify-backup", backup, ok=False)
    print(json.dumps(dict(ok=True, replay_messages=5, restored_messages=7, restored_archived_slots=4)))


if __name__ == "__main__":
    if not __debug__:
        sys.exit("Run selftest without -O")
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as area:
        test(Path(area))
