"""End-to-end tests with a simulated, process-filtered Android logcat stream."""

import gzip
import io
import json
import os
import tempfile
import time
import unittest
from contextlib import nullcontext, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from orbital.bug_tracker import Tracker, control, source
from orbital.bug_tracker.archive import Archive, timestamp
from orbital.bug_tracker.traces import Traces
from orbital.bug_tracker.unity import BATCH_BYTES, REDACTED
from tests.test_bug_tracker import EPOCH, TRACE, fake_stream, line, rows


def read_log(store):
    with gzip.open(store.path / "unity.jsonl.gz", "rt", encoding="utf-8") as f:
        return [json.loads(data) for data in f]


class UnityTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.worker = Tracker(self.root)
        self.worker.archive = self.store = Archive(self.root, 32)
        self.worker.traces = Traces(fake_stream())
        self.enterContext(patch("orbital.bug_tracker.log"))
        self.enterContext(patch("orbital.bug_tracker.archive.log"))
        self.store.push(dict(kind="connected", game_version="3.59.0", **timestamp()))
        self.store.snapshot()

    def tearDown(self):
        if not self.store.events.closed:
            self.store.close()

    def test_all_levels_and_duplicate_lines_with_timestamps_and_attempts(self):
        w = self.worker
        values = ["Floor 1340", "Loading asset", "다음 단계", "Warning 1", "Error 2", "Fatal", "Assert"]
        w.consume([line(text, i).replace(" E ", f" {level} ") for i, (text, level) in
                   enumerate(zip(values, "VDIWEFA"))])
        w.consume([line("ignore", pid=43), line("ignore", us=-1), line("ignore", tag="Other"),
                   line("ignore", tag="AndroidRuntime"), "--------- beginning of main"])
        self.store.snapshot()
        self.assertEqual(len(read_log(self.store)), 7)
        w.emit("battle_verified")
        w.consume([line("repeated", 9)] * 3)
        self.store.close()
        records = read_log(self.store)
        self.assertEqual([r["message"] for r in records], values + ["repeated"] * 3)
        self.assertEqual([r["level"] for r in records[:7]], list("VDIWEFA"))
        self.assertEqual([r["line"] for r in records], list(range(1, 11)))
        self.assertEqual([r["attempt"] for r in records], [1]*7 + [2]*3)
        self.assertEqual(records[0]["android_us"], EPOCH)
        self.assertEqual(records[0]["estimated_host_us"], EPOCH + 120000)
        self.assertNotIn("pid", records[0])
        self.assertNotIn("tid", records[0])
        self.assertEqual(self.store.counts["unity_lines"], 10)
        self.assertEqual(self.store.counts["incidents"], 0)

    def test_private_values_absent_from_every_output_including_incidents(self):
        private = [
            'Authorization: Bearer LEAK_a', 'Set-Cookie: id=LEAK_b; Secure',
            r'{\"access_token\":\"LEAK_c\"}', '{"userId":"LEAK_d","nickname":"LEAK_e"}',
            "InvalidOperationException: password=LEAK_f", "device_id=LEAK_g", "api-key: LEAK_h",
            "X-Auth: LEAK_i", "https://example.test/LEAK_j/?val=1", "LEAK_k@example.test",
            "sessionId: LEAK_l", "PLAYER_NAME = LEAK_m", "Data /Users/LEAK_n/private.txt",
            "connect 192.168.10.11:8080", "device 12:34:56:78:9a:bc", "LEAK_o@localhost",
            "id=12345678", "uuid 66666666-1234-1234-1234-666666666666",
            "token:", "LEAK_p", "-----BEGIN PRIVATE KEY-----", "LEAK_q", "-----END PRIVATE KEY-----",
            r"kakaoUserId=LEAK_r", "닉네임=LEAK_s", "Bearer LEAK_t", "access%5ftoken=LEAK_u",
            "Authorization: Basic LEAK_v", "clientSecret=LEAK_w", "in C:\\Users\\LEAK_x\\file.txt",
            "peer 2001:db8:0:1::1", "access\u200bToken=LEAK_y", "remote +34 666 123 456",
        ]
        self.worker.consume([line(body, i) for i, body in enumerate(private + ["Recovery succeeded"])])
        self.store.close()
        got = read_log(self.store)
        self.assertEqual(len(got), len(private)+1)
        self.assertEqual(got[-1]["message"], "Recovery succeeded")
        self.assertTrue(all(REDACTED in r["message"] for r in got[:-1]))
        self.assertEqual(self.store.unity.redacted, len(private))
        for path in self.root.rglob("*"):
            if not path.is_file():
                continue
            data = gzip.decompress(path.read_bytes()) if path.suffix == ".gz" else path.read_bytes()
            for value in (b"LEAK", b"192.168.", b"12:34:56:", b"2001:db8", b"666 123", b"66666666"):
                self.assertNotIn(value, data, path.name)

    def test_trace_detection_and_prior_checkpoint_are_independent(self):
        self.worker.consume([line("Prior loading warning")])
        self.store.snapshot()
        self.worker.consume([line(body, i + 1) for i, body in enumerate(TRACE)])
        self.assertEqual(self.store.incident["signatures"], 1)
        self.assertEqual(self.store.incident["trigger"]["unity_line"], 2)
        self.assertEqual(len(read_log(self.store)), len(TRACE)+1)
        self.store.close()
        for e in rows(self.store.path / "events.jsonl"):
            if e.get("tag") == "Unity":
                self.assertEqual(e["android_us"], read_log(self.store)[e["unity_line"]-1]["android_us"])

    def test_session_start_precedes_device_resolution_and_resume_has_exact_boundary(self):
        target = source.Target("adb", "localhost:16400", 1, 42, 10020, 15)
        with (patch.object(source, "command", side_effect=["versionName=3.59.0", "1790000001.000000000"]*2),
              patch.object(source.time, "time_ns", return_value=(EPOCH + 1_100_000)*1000),
              patch.object(source.subprocess, "Popen") as process):
            first = source.Stream(target, start_us=EPOCH + 100_000)
            self.assertIn("-T 1790000000.000000", process.call_args.args[0][-1])
            first.close()
            parser = Traces(first)
            for raw in [line("previous session", -1), line("startup"), line("A", 500), line("B", 500)]:
                parser.parse(raw, 1)
            self.assertEqual(parser.messages, 3)
            stream = source.Stream(target, start_us=EPOCH + 100_000, resume_us=parser.cursor[0])
            self.assertIn("-T 1790000000.000500", process.call_args.args[0][-1])
            stream.close()
            self.worker.traces = Traces(stream, replay=parser.cursor)
            self.worker.consume([line("A", 500), line("B", 500), line("B", 500), line("new", 501)])
        self.store.close()
        self.assertEqual([r["message"] for r in read_log(self.store)], ["B", "new"])

    def test_members_compress_and_remain_readable_before_normal_close(self):
        for i in range(100):
            self.worker.consume([line(f"Loaded scene {n}", i*100+n) for n in range(100)])
            self.assertLess(len(self.store.unity.buffer), BATCH_BYTES)
        self.store.snapshot()
        records = read_log(self.store)
        self.assertEqual(len(records), 10000)
        size = (self.store.path / "unity.jsonl.gz").stat().st_size
        self.assertLess(size, 10000*80)
        stats = self.store.unity.stats(3600)
        self.assertEqual(stats["bytes"], size)
        self.assertEqual(stats["estimated_bytes_8h"], size*8)
        self.assertIsNone(self.store.unity.stats(10)["estimated_bytes_8h"])
        self.assertEqual(stats["saved_lines"], len(records))
        # Simulate abrupt exit between checkpoints. The last member is already complete.
        self.worker.consume([line("unflushed")])
        self.store.events.close()
        self.store.attempts.close()
        self.assertEqual(len(read_log(self.store)), len(records))

    def test_quota_failure_preserves_completed_compressed_blocks(self):
        self.worker.consume([line("recorded")])
        self.store.snapshot()
        self.worker.consume([line("out of space")])
        self.store.free = 0
        with self.assertRaises(OSError):
            self.store.snapshot()
        self.store.close("failed")
        self.assertEqual([r["message"] for r in read_log(self.store)], ["recorded"])
        status = json.loads((self.store.path / "session.json").read_bytes())
        self.assertEqual(status["state"], "failed")
        self.assertEqual(status["unity_archive"]["saved_lines"], 1)

    def test_short_write_rolls_back_only_the_partial_member(self):
        self.worker.consume([line("before")])
        self.store.snapshot()
        self.worker.consume([line("after", 1)])
        archive = self.store.unity
        with archive.path.open("ab", buffering=0) as output:
            short_write = Mock(wraps=output)
            short_write.write.side_effect = lambda block: output.write(block[:10])
            with (patch.object(Path, "open", return_value=nullcontext(short_write)),
                  self.assertRaises(OSError)):
                archive.flush()
        self.store.close("failed")
        self.assertEqual([r["message"] for r in read_log(self.store)], ["before"])

    def test_running_worker_with_fragmented_utf8_and_clean_shutdown(self):
        # Use a real pipe and the real stream reader. Only the device is simulated.
        root = self.root / "simulator"
        target = source.Target("adb", "localhost:16400", 1, 42, 10020, 15)
        read_fd, write_fd = os.pipe()
        reader = self.enterContext(os.fdopen(read_fd, "rb", buffering=0))
        writer = self.enterContext(os.fdopen(write_fd, "wb", buffering=0))
        process = Mock(stdout=reader)
        stream = source.Stream.__new__(source.Stream)
        stream.target = target
        stream.since_us = EPOCH
        stream.offset_us = 0
        stream.uncertainty_us = 10
        stream.version = "3.59.0"
        stream.buffer = b""
        stream.process = process
        with patch.object(source, "identify", return_value=target), patch.object(source, "Stream", return_value=stream):
            worker = Tracker(root).start()
            try:
                body = (line("Loading 게임") + "\n").encode()
                writer.write(body[:-2])
                for _ in range(100):
                    if stream.buffer:
                        break
                    time.sleep(0.01)
                self.assertEqual(stream.buffer, body[:-2])
                writer.write(body[-2:] + (line("Authorization: Bearer LEAK_abc") + "\n").encode())
                for _ in range(100):
                    if worker.archive.unity.saved == 2:
                        break
                    time.sleep(0.01)
                with redirect_stdout(io.StringIO()) as stdout:
                    self.assertEqual(control(root=root), 0)
                self.assertIn("unity.jsonl.gz | 2 lines", stdout.getvalue())
                writer.write((line("last line", 20) + "\n").encode())
            finally:
                worker.close()
        self.assertFalse(worker.thread.is_alive())
        self.assertTrue(reader.closed)
        self.assertEqual([r["message"] for r in read_log(worker.archive)],
                         ["Loading 게임", REDACTED, "last line"])
        self.assertEqual(json.loads((root / "active.json").read_bytes())["state"], "stopped")
