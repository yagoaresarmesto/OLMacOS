"""No game, ADB, screen capture, network or real result files are used here."""

import io
import json
import tempfile
import time
import unittest
from contextlib import nullcontext, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import config
from orbital import app
from orbital.battle import Scene
from orbital.bug_tracker import Tracker, control, source
from orbital.bug_tracker.archive import Archive, RING_BYTES, timestamp
from orbital.bug_tracker.traces import Traces
from orbital.session import Session
from orbital.vision.hud import BarMatch, Observation

EPOCH = 1790000000000000
TRACE = (
    "System.InvalidOperationException: sensitive message",
    "  at Unity.VisualScripting.ConnectionCollectionBase\x604[TSource,TDestination]."
    "SingleOrDefaultWithDestination(TDestination destination)",
    "at Unity.VisualScripting.Flow.GetValue(ValueInput input)",
    "at Unity.VisualScripting.Flow.GetValue[T](ValueInput input)",
    "at CharacterTool.GetAnyRoutineActive.GetValue(Flow flow) in /private/user/file:1",
)


def line(body, us=0, tid=77, pid=42, tag="Unity"):
    sec, frac = divmod(EPOCH + us, 1_000_000)
    return f"{sec}.{frac:06d} {pid:5} {tid:5} E {tag:<8}: {body}"


def fake_stream():
    return SimpleNamespace(target=SimpleNamespace(pid=42), offset_us=120000, since_us=EPOCH,
                           uncertainty_us=5000, version="3.59.0", read=Mock(return_value=[]), close=Mock())


def rows(path):
    return [json.loads(row) for row in path.read_bytes().splitlines()]


class TrackerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "tracker"
        self.tracker = Tracker(self.root)
        self.enterContext(patch("orbital.bug_tracker.log"))
        self.enterContext(patch("orbital.bug_tracker.archive.log"))

    def archive(self, limit=128):
        store = self.tracker.archive = Archive(self.root, limit)
        self.addCleanup(store.close)
        return store

    def test_default_off_start_stop_and_inactive_controls(self):
        self.assertFalse(config.load_settings(self.defaults())["BUG_TRACKER"])
        with (
            patch("orbital.app.BUG_TRACKER", False),
            patch("orbital.app.macos.single_instance", return_value=nullcontext()),
            patch("orbital.app.startup.prepare_workspace"), patch("orbital.app.startup.environment"),
            patch("orbital.app.configure_logging"), patch("orbital.app.load_template"),
            patch("orbital.app.DEBUG_HP", False),
            patch("orbital.app.BACKGROUND_MODE", True), patch("orbital.app.ENABLE_ENEMY_HP_LOGGING", False),
            patch("orbital.app.time.sleep", side_effect=KeyboardInterrupt),
            patch.object(Tracker, "start") as start, patch.object(source, "identify") as adb,
            redirect_stdout(io.StringIO()),
        ):
            app.run_macro()
            self.assertEqual(control(True, self.root), 1)
        start.assert_not_called()
        adb.assert_not_called()
        self.assertFalse(self.root.exists())

    def defaults(self):
        target = self.root.parent / "config.example.toml"
        target.write_bytes((config.PROJECT_DIR / target.name).read_bytes())
        return target.parent

    def test_filter_process_timestamp_thread_and_secrets(self):
        parser = Traces(fake_stream())
        for raw in (line(TRACE[0], pid=24), line(TRACE[0], us=-1), line(TRACE[0], tag="Other"),
                    line("login token sensitive"), line("at Other.Code()")):
            self.assertIsNone(parser.parse(raw, 45))
        exc = parser.parse(line(TRACE[0]), 46)
        self.assertEqual(exc["estimated_host_us"], EPOCH + 120000)
        self.assertNotIn("sensitive", str(exc))
        self.assertIsNone(parser.parse(line(TRACE[1], tid=999), 47))
        self.assertNotIn("signature_us", parser.parse(line(TRACE[-1]), 48))
        self.assertIsNone(parser.parse(line(TRACE[1], us=600000), 49))

    def test_signature_burst_protects_prior_context_and_groups_2915_exceptions(self):
        store = self.archive()
        parser = Traces(fake_stream())
        begin = timestamp()

        def feed(body, us):
            mono = begin["mono_ns"] + us * 1000
            info = parser.parse(line(body, us), mono)
            store.push(dict(info, mono_ns=mono, utc_us=begin["utc_us"] + us))

        feed("NullReferenceException: credential@example.com", 0)
        self.assertIsNone(store.incident)
        for i in range(2915):
            for part in TRACE:
                feed(part, 100000 + i * 16734)
        self.assertEqual(store.counts["incidents"], 1)
        self.assertEqual(store.incident["signatures"], 2915)
        store.expire(begin["mono_ns"] + 70_000_000_000)
        self.assertIsNone(store.incident)
        report = json.loads((store.directory / "incident.json").read_bytes())
        self.assertEqual(report["classification"], "Strong log match")
        self.assertEqual(report["median_interval_us"], 16734)
        self.assertEqual(report["state"], "complete")
        evidence = (store.directory / "timeline.jsonl").read_bytes()
        self.assertIn(b"NullReferenceException", evidence.split(b"\n", 1)[0])
        self.assertNotIn(b"credential", evidence)
        self.assertNotIn(b"sensitive", evidence)
        self.assertNotIn(b"/private/", evidence)
        self.assertLessEqual(store.size, RING_BYTES)

    def test_single_exception_and_restart_do_not_merge_signatures(self):
        store = self.archive()
        first, second = fake_stream(), fake_stream()
        first.read.return_value = [line(TRACE[0]), line(TRACE[1])]
        second.read.return_value = [line(TRACE[-1])]
        with (
            patch.object(source, "identify", side_effect=["old", "new", "new"]),
            patch.object(source, "Stream", side_effect=[first, second]),
        ):
            self.tracker.poll()
            directory = store.directory
            self.tracker.check_at = 0
            self.tracker.poll()
            self.assertEqual(store.stream, "unavailable")
            first.close.assert_called_once()
            self.tracker.check_at = 0
            self.tracker.poll()
            self.tracker.disconnect()
        self.assertEqual(store.connection, 2)
        self.assertEqual(store.counts["gaps"], 1)
        report = json.loads((directory / "incident.json").read_bytes())
        self.assertEqual(report["classification"], "Suspicious")
        self.assertEqual(report["state"], "connection_lost")
        self.assertEqual(report["signatures"], 0)

    def test_real_worker_without_adb_handles_manual_request_and_clean_shutdown(self):
        worker = self.tracker
        with patch.object(source, "identify", side_effect=OSError("private")), redirect_stdout(io.StringIO()):
            worker.start()
            try:
                for _ in range(100):
                    if (self.root / "active.json").exists():
                        break
                    time.sleep(0.01)
                self.assertEqual(control(True, self.root), 0)
            finally:
                worker.close()
            self.assertEqual(control(True, self.root), 1)
        self.assertFalse(worker.thread.is_alive())
        self.assertEqual(worker.archive.stream, "unavailable")
        self.assertTrue((worker.archive.directory / "report.md").is_file())
        self.assertNotIn("private", (worker.archive.path / "events.jsonl").read_text())
        self.assertEqual(json.loads((worker.archive.path / "session.json").read_bytes())["state"], "stopped")

    def test_battle_actions_are_correlated_without_extra_input_or_ocr(self):
        store = self.archive()
        device = Mock()
        session = Session(None, 0, device=device)
        session.tracker = self.tracker
        match = BarMatch(0.98, (0, 0))
        with (patch("orbital.session.ocr.read_enemy_percentage") as ocr,
              patch("orbital.session.floors.floor_sample", return_value=None)):
            for now, scene in [(0, Scene.BATTLE), (1, Scene.EMPTY), (2, Scene.PAUSED_EMPTY),
                               (5, Scene.BATTLE), (6, Scene.BATTLE)]:
                with patch("orbital.session.time.monotonic", return_value=now):
                    session.handle(None, 1, Observation(scene, match if now in (1, 2) else None), now)
        self.tracker.drain()
        store.snapshot()
        ocr.assert_not_called()
        self.assertEqual(device.press.call_count, 2)
        attempts = rows(store.path / "attempts.jsonl")
        self.assertEqual(len(attempts), 1)
        self.assertTrue(attempts[0]["start_unknown"])
        self.assertIsNone(attempts[0]["result_id"])
        self.assertEqual(store.attempt, 2)
        self.assertEqual(store.counts["retries"], 1)

    def test_20000_attempts_bounded_and_full_queue_does_not_block(self):
        store = self.archive()
        for i in range(20000):
            store.push(dict(kind="attempt_end", result="Timeout", result_id=i+1, **timestamp()))
            store.push(dict(kind="battle_verified", **timestamp()))
        self.assertEqual(store.counts["attempts"], 20000)
        self.assertLessEqual(store.size, RING_BYTES)
        for _ in range(550):
            self.tracker.emit("watchdog")
        self.tracker.drain()
        self.assertEqual(store.counts["dropped"], 38)

    def test_storage_limit_and_denied_access_do_not_start_adb(self):
        self.root.mkdir()
        old = self.root / "saved"
        old.write_bytes(b"evidence" + bytes(1024**2))
        with patch.object(source, "identify") as adb:
            Tracker(self.root, 1).run()
            with patch.object(Path, "mkdir", side_effect=PermissionError()):
                self.tracker.run()
            adb.assert_not_called()
        self.assertTrue(old.read_bytes().startswith(b"evidence"))

    def test_idle_active_and_stop_through_application(self):
        started = self.tracker
        with (
            patch("orbital.app.BUG_TRACKER", True),
            patch("orbital.app.macos.single_instance", return_value=nullcontext()),
            patch("orbital.app.startup.prepare_workspace"), patch("orbital.app.startup.environment"),
            patch("orbital.app.configure_logging"), patch("orbital.app.load_template"),
            patch("orbital.app.BACKGROUND_MODE", True), patch("orbital.app.ENABLE_ENEMY_HP_LOGGING", False),
            patch("orbital.app.DEBUG_HP", False), patch("orbital.app.START_DELAY", 0),
            patch("orbital.bug_tracker.Tracker", return_value=started),
            patch.object(source, "identify", side_effect=source.Unavailable("no_unique_device")),
            patch("orbital.app.monitor", side_effect=KeyboardInterrupt) as monitor,
        ):
            app.run_macro()
        self.assertIs(monitor.call_args.args[0].tracker, started)
        self.assertFalse(started.thread.is_alive())
        self.assertEqual(json.loads((self.root / "active.json").read_bytes())["state"], "stopped")

    def test_interrupted_session_recovered_without_changing_evidence(self):
        store = Archive(self.root, 32)
        store.push(dict(kind="manual", **timestamp()))
        store.snapshot()
        store.events.close()
        store.attempts.close()
        store.timeline.close()
        original = (store.directory / "timeline.jsonl").read_bytes()
        new = self.archive()
        self.assertNotEqual(store.id, new.id)
        self.assertEqual(json.loads((store.path / "session.json").read_bytes())["state"], "interrupted")
        self.assertEqual(json.loads((store.directory / "incident.json").read_bytes())["state"], "interrupted")
        self.assertEqual((store.directory / "timeline.jsonl").read_bytes(), original)

    def test_map_timeout_records_existing_readings_and_victory_is_observational(self):
        store = self.archive()
        results = Mock()
        results.append.return_value = 947
        session = Session(results, 0)
        session.tracker = self.tracker
        recovery = session.floor_return
        recovery.result = "Timeout"
        recovery.floor = 1500
        with patch.object(recovery, "tick", return_value=True):
            session.handle(None, 1, Observation(Scene.UNKNOWN), 1)
        self.tracker.emit("battle_verified")
        recovery.reset()
        recovery.sample = ((0, 0), None)
        with (patch("orbital.vision.floors.read_banner", return_value="victory"),
              patch("orbital.session.macos.click") as click):
            session.handle(None, 1, Observation(Scene.UNKNOWN), 2)
            session.handle(None, 1, Observation(Scene.UNKNOWN), 3)
        click.assert_not_called()
        results.append.assert_called_once()
        self.tracker.drain()
        store.snapshot()
        first, second = rows(store.path / "attempts.jsonl")
        self.assertEqual((first["floor"], first["remaining_seconds"], first["result_id"]), (1500, 0, 947))
        self.assertEqual((second["result"], second["attempt"]), ("Victory", 2))

    def test_full_archive_stops_only_worker_and_closes_stream(self):
        stream = fake_stream()
        def overflow(_):
            self.tracker.archive.free = 0
            return [line(TRACE[0])]
        stream.read.side_effect = overflow
        with patch.object(source, "identify", return_value="ok"), patch.object(source, "Stream", return_value=stream):
            self.tracker.start()
            self.tracker.thread.join(timeout=2)
            self.assertFalse(self.tracker.thread.is_alive())
        stream.close.assert_called_once()
        self.assertEqual(json.loads((self.root / "active.json").read_bytes())["state"], "failed")

    def test_ambiguous_offline_or_mismatched_game_is_rejected(self):
        package = "com.kakaogames.gdtskr"
        info = json.dumps({"errcode": 0, "return": {
            "index": 2, "state": "running", "adb_port": 16400, "pid": 6,
        }})
        with (patch.object(config, "GAME_PACKAGE", package), patch.object(config, "MUMU_DEVICE_INDEX", 2),
              patch.object(source.socket, "create_connection", return_value=nullcontext()),
              patch.object(source.shutil, "which", return_value="adb"), patch.dict(source.os.environ, {}, clear=True)):
            for devices in ("other:16400 device", "localhost:16400 offline",
                            "127.0.0.1:16400 device\nlocalhost:16400 device"):
                with (patch.object(source, "command", side_effect=[info, devices]) as cmd,
                      self.assertRaisesRegex(source.Unavailable, "no_unique_device")):
                    source.identify()
                self.assertEqual(cmd.call_count, 2)
            with (patch.object(source, "command", side_effect=[
                info, "127.0.0.1:16400 device", "42\nsome.other.app\n10422\n1212",
            ]), self.assertRaisesRegex(source.Unavailable, "game_not_running")):
                source.identify()

    def test_logcat_command_filters_uid_pid_and_ignores_prior_lines(self):
        target = source.Target("adb", "localhost:16400", 1, 42, 10020, 15)
        with (patch.object(source, "command", side_effect=["versionName=3.59.0", "1790000000.000123456"]),
              patch.object(source.subprocess, "Popen") as popen):
            stream = source.Stream(target)
            stream.close()
        cmd = popen.call_args.args[0]
        self.assertEqual(cmd[:4], ["adb", "-s", "localhost:16400", "shell"])
        for flag in ("--uid=10020", "--pid=42", "-T 1790000000.000123", "Unity:V", "*:S"):
            self.assertIn(flag, cmd[-1])
        self.assertNotIn("-c", cmd[-1])
        self.assertEqual(stream.since_us, EPOCH + 123)

    def test_tracker_failure_cannot_cancel_retry_or_lose_attempt(self):
        session = Session(None, 0, device=Mock())
        session.tracker = Mock()
        session.tracker.emit.side_effect = RuntimeError("tracker failed")
        with self.assertLogs("orbital", level="WARNING"):
            session.handle(None, 1, Observation(Scene.PAUSED_EMPTY, BarMatch(0.98, (0, 0))), 1)
        self.assertEqual(session.stats.attempts, 1)
        session.device.press.assert_called_once()
        session.tracker.emit.assert_called_once()
