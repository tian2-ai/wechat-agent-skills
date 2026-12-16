"""Offline acceptance. No real devices, system clipboard, network or saved profiles."""
import argparse
import json
from pathlib import Path
import sqlite3
import struct
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
import zlib

import wechat_send as w


def png(pixel):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    header = struct.pack(">IIBBBBB", 20, 20, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress((b"\0" + bytes([pixel]) * 60) * 20))
            + chunk(b"IEND", b""))


class FakeDevice:
    def __init__(self, d):
        self.d = d
        self.clicks = []
        self.focus_id = "chat"
        self.frame_bytes = png(5)
        self.files = {}
        self.fail = False

    def focus(self):
        return self.focus_id

    def frame(self):
        return self.frame_bytes, self.focus_id

    def push(self, path):
        self.files[path] = Path(self.d["payload"]).read_bytes()

    def check_file(self, path):
        w.require(w.sha(self.files[path]) == self.d["sha256"], "changed")

    def tap(self, x, y):
        self.clicks.append((x, y))
        if self.fail:
            raise subprocess.TimeoutExpired("fake", 1)


class Offline(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root / "state"
        self.db = self.root / "archive.db"
        self.spec = self.root / "job.json"
        self.copied = []
        self.clip = b""
        for target, effect in ((w, {"copy_text": self.fake_copy, "write_clipboard": self.set_clip,
                                 "run": self.read_clip}),
                               (subprocess, {"run": self.no_commands})):
            ctx = patch.multiple(target, **effect)
            ctx.start()
            self.addCleanup(ctx.stop)
        self.request("text")

    def no_commands(self, *a, **kw):
        self.fail("Unexpected external command")

    def set_clip(self, value):
        self.clip = value

    def read_clip(self, command):
        self.assertEqual(command, w.clip_commands()[1])
        return self.clip

    def fake_copy(self, data):
        self.clip = Path(data["payload"]).read_bytes()
        self.copied.append(self.clip)

    def request(self, kind):
        self.p = self.root / {"text": "通知.txt", "file": "示例 文件.txt", "image": "图片.png"}[kind]
        self.raw = png(80) if kind == "image" else "第一行，🐟\nSecond-line 109！".encode()
        self.p.write_bytes(self.raw)
        self.spec.write_text(json.dumps(dict(request_id="example-job", serial="test-device",
                            account="demo", chat="filehelper", label="文件传输助手",
                            kind=kind, payload=self.p.name)))
        self.d = w.load(self.spec)
        self.device = FakeDevice(self.d)
        self.plan = self.d["binding"]

    def act(self, command, frame=None, at="10,12", auth=None, plan=None):
        args = argparse.Namespace(action=command, frame=frame, at=at,
                                  authorized=auth, plan=plan or self.plan, archive=self.db)
        return w.execute(args, w.load(self.spec, command in w.READBACK), self.device, self.state)

    def staged(self):
        proof = self.act("chat")
        self.assertEqual(Path(proof["screen"]).stat().st_mode & 0o777, 0o600)
        self.act("stage", proof["frame"])
        if self.d["kind"] == "text":
            self.act("mark")
            self.clip = self.raw
        self.device.frame_bytes = png(7)
        return self.act("review")["frame"]

    def attempt(self):
        frame = self.staged()
        result = self.act("send", frame, auth=self.plan)
        self.assertEqual(result["state"], "tap_submitted_unconfirmed")
        self.assertEqual(self.device.clicks, [(10, 12)])
        with self.assertRaises(w.Blocked):
            self.act("send", frame, auth=self.plan)
        self.assertEqual(self.device.clicks, [(10, 12)])
        self.assertNotIn("payload", json.dumps(result))
        self.act("purge-screen")
        self.assertFalse(list(self.state.rglob("*.png")))

    def archive(self):
        con = sqlite3.connect(self.db)
        self.addCleanup(con.close)
        con.executescript("""
            CREATE TABLE messages(k,account,chat,server_id,ts,sender,is_send,local_type,content,raw_hash);
            CREATE TABLE observations(source,db,tab,local_id,k);
            CREATE TABLE message_attachments(source,msg_k,category,status,sha256);
        """)
        ts = self.act("status")["attempted_at"]
        kind = self.d["kind"]
        con.execute("INSERT INTO messages VALUES (?,?,?,?,?,?,?,?,?,?)",
                    ("k","demo","filehelper","123",ts,"",1,w.TYPES[kind],
                     self.raw.decode() if kind == "text" else "", ""))
        con.execute("INSERT INTO observations VALUES ('android','','',1,'k')")
        if kind != "text":
            category = "file" if kind == "file" else "image_hd"
            con.execute("INSERT INTO message_attachments VALUES ('android','k',?,'archived',?)",
                        (category, self.d["sha256"]))
        con.commit()
        return con

    def test_text_receipt(self):
        self.assertEqual(self.act("plan")["state"], "offline_plan")
        self.assertFalse(self.state.exists())
        self.attempt()
        self.assertEqual(self.copied, [self.raw])
        con = self.archive()
        self.assertEqual(self.act("verify")["state"], "archive_match")
        for change in ("server_id='0'", "is_send=0", "chat='other'", "account='other'",
                       "ts=0", "ts=ts+301", "content='changed'", "local_type=3"):
            con.execute("UPDATE messages SET " + change)
            con.commit()
            self.assertEqual(self.act("verify")["state"], "unconfirmed")
            con.execute("DELETE FROM messages")
            con.execute("INSERT INTO messages VALUES ('k','demo','filehelper','123',?,'',1,1,?,'')",
                        (self.act("status")["attempted_at"], self.raw.decode()))
            con.commit()
        con.execute("INSERT INTO messages SELECT * FROM messages")
        con.commit()
        self.assertEqual(self.act("verify")["state"], "unconfirmed")
        con.execute("UPDATE observations SET source='other'")
        con.commit()
        self.assertEqual(self.act("verify")["candidates"], 0)

    def test_image_conversion(self):
        self.request("image")
        self.attempt()
        self.assertTrue(next(iter(self.device.files)).startswith("/sdcard/Pictures/wx-"))
        con = self.archive()
        self.assertEqual(self.act("verify")["state"], "archive_match")
        for change in ("category='image_thumb'", "category='image_full',sha256='converted'"):
            con.execute("UPDATE message_attachments SET " + change)
            con.commit()
            self.assertEqual(self.act("verify")["state"], "image_needs_visual_check")

    def test_preserve_file(self):
        self.request("file")
        self.attempt()
        self.assertTrue(next(iter(self.device.files)).endswith("/示例 文件.txt"))
        con = self.archive()
        self.assertEqual(self.act("verify")["state"], "archive_match")
        con.execute("UPDATE message_attachments SET sha256='wrong'")
        con.commit()
        self.assertEqual(self.act("verify")["state"], "unconfirmed")

    def test_guards(self):
        frame = self.staged()
        for kw in (dict(), dict(auth="wrong"), dict(auth=self.plan, at="20,20"),
                   dict(auth=self.plan, at="-1,5"), dict(auth=self.plan, plan="wrong")):
            with self.assertRaises(w.Blocked):
                self.act("send", frame, **kw)
        self.device.focus_id = "other"
        with self.assertRaises(w.Blocked):
            self.act("send", frame, auth=self.plan)
        self.device.focus_id = "chat"
        self.device.frame_bytes = png(8)
        with self.assertRaises(w.Blocked):
            self.act("send", frame, auth=self.plan)
        self.device.frame_bytes = png(7)
        with patch.object(time, "time", return_value=time.time() + 120):
            with self.assertRaises(w.Blocked):
                self.act("send", frame, auth=self.plan)
        self.assertEqual(self.device.clicks, [])

    def test_timeout_and_replay(self):
        self.device.fail = True
        frame = self.staged()
        with self.assertRaises(w.Blocked):
            self.act("send", frame, auth=self.plan)
        self.assertEqual(self.act("status")["state"], "uncertain")
        for action in ("chat", "stage", "review", "send"):
            with self.assertRaises(w.Blocked):
                self.act(action, frame, auth=self.plan)
        self.assertEqual(len(self.device.clicks), 1)

    def test_mutations(self):
        self.request("file")
        frame = self.staged()
        self.device.files[next(iter(self.device.files))] = b"bad"
        with self.assertRaises(w.Blocked):
            self.act("send", frame, auth=self.plan)
        self.p.write_bytes(b"changed")
        with self.assertRaises(w.Blocked):
            self.act("send", frame, auth=self.plan)
        with self.assertRaises(w.Blocked):
            self.act("chat", plan=w.load(self.spec)["binding"])
        self.assertFalse(self.device.clicks)

    def test_device_identity(self):
        device = w.Device(dict(self.d, avd="TEST"), "adb")
        with patch.object(device, "call", side_effect=[b"device", b"OTHER"]):
            with self.assertRaises(w.Blocked):
                device.focus()
        with patch.object(device, "call", side_effect=[
                b"device", b"TEST", b" mCurrentFocus=Window{1 u0 com.example/.Main}"]):
            with self.assertRaises(w.Blocked):
                device.focus()

    def test_draft_clipboard(self):
        self.act("stage", self.act("chat")["frame"])
        with self.assertRaises(w.Blocked):
            self.act("review")
        self.act("mark")
        self.assertNotEqual(self.clip, self.raw)
        with self.assertRaises(w.Blocked):
            self.act("review")
        self.clip = self.raw[:-1]
        with self.assertRaises(w.Blocked):
            self.act("review")
        self.clip = self.raw
        self.assertEqual(self.act("review")["state"], "review")

    def test_missing_source(self):
        self.request("file")
        frame = self.staged()
        self.act("send", frame, auth=self.plan)
        self.archive()
        self.p.unlink()
        self.assertEqual(self.act("verify")["state"], "archive_match")
        self.assertEqual(self.act("status")["state"], "tap_submitted_unconfirmed")
        data = json.loads(self.spec.read_text())
        data["chat"] = "other"
        self.spec.write_text(json.dumps(data))
        with self.assertRaises(w.Blocked):
            self.act("verify")
        with self.assertRaises(w.Blocked):
            self.act("purge-screen", plan="1"*64)
        args = argparse.Namespace(action="purge-screen", plan=self.plan)
        w.execute(args, {"request_id": self.d["request_id"]}, None, self.state)
        self.assertFalse(list(self.state.rglob("*.png")))
        self.assertTrue(list(self.state.rglob("receipt.json")))
        self.assertEqual(len(self.device.clicks), 1)

    def test_pending_duplicate(self):
        self.attempt()
        con = self.archive()
        con.execute("INSERT INTO messages SELECT 'j',account,chat,'0',ts,sender,is_send,"
                    "local_type,content,raw_hash FROM messages")
        con.execute("INSERT INTO observations VALUES ('android','','',2,'j')")
        con.commit()
        result = self.act("verify")
        self.assertEqual(result, dict(state="unconfirmed", candidates=2, exact=1))

    def test_stage_timeout(self):
        self.request("image")
        frame = self.staged()
        self.assertEqual(len(self.act("status")["folders"]), 1)
        with patch.object(time, "time", return_value=time.time() + 1100):
            with self.assertRaises(w.Blocked):
                self.act("review")
            with self.assertRaises(w.Blocked):
                self.act("send", frame, auth=self.plan)
            self.staged()
        self.assertEqual(len(self.act("status")["folders"]), 2)
        self.assertFalse(self.device.clicks)

    def test_adb_commands(self):
        device = w.Device(self.d, "adb")
        data = self.device.frame_bytes
        state = [b"device", b"mCurrentFocus=Window{f u0 com.tencent.mm/.Main}"]
        with patch.object(w, "run", side_effect=state + [data] + state + [b""]) as runner:
            self.assertEqual(device.frame()[0], data)
            device.tap(10, 11)
            self.assertEqual(runner.call_args[0][0],
                             ["adb", "-P", "5037", "-s", "test-device", "shell", "input",
                              "tap", "10", "11"])
        self.request("file")
        remote = "/sdcard/Download/wx-demo/" + self.p.name
        with patch.object(w, "run", side_effect=[b"", b"", self.d["sha256"].encode()]) as runner:
            w.Device(self.d, "adb").push(remote)
            self.assertEqual(runner.call_args[0][0][-1], "sha256sum '" + remote + "'")

    def test_bad_inputs(self):
        self.p.write_bytes(b"")
        with self.assertRaises(w.Blocked):
            w.load(self.spec)
        self.p.unlink()
        self.p.symlink_to(self.spec)
        with self.assertRaises(w.Blocked):
            w.load(self.spec)
        self.spec.write_text('{"a":1,"a":2}')
        with self.assertRaises(w.Blocked):
            w.load(self.spec)


if __name__ == "__main__":
    unittest.main(verbosity=2)
