"""Optional, passive Orbital Lift Bug Tracker. Only the worker touches ADB and disk."""

import json
import logging
import os
import queue
import threading
import time

import config
from orbital.bug_tracker import source
from orbital.bug_tracker.archive import Archive, SESSION_ID, timestamp
from orbital.bug_tracker.traces import Traces

log = logging.getLogger("orbital")


def control(save=False, root=config.BUG_TRACKER_DIR):
    """A second CLI invocation never starts a macro, tracker or ADB connection."""
    try:
        status = json.loads((root / "active.json").read_bytes())
        if (status["state"] != "running" or time.time_ns() // 1000 - status["updated_us"] > 20_000_000
                or not SESSION_ID.fullmatch(status["session"])):
            raise ValueError
        os.kill(status["owner"], 0)  # Test process existence without delivering a signal.
        path = root / status["session"]
        print(f"Unity {status['stream']} | attempt {status['current_attempt']} | {status['counts']}\n{path}")
        info = status.get("unity_archive")
        if info:
            estimate = info["estimated_bytes_8h"]
            projection = f"{estimate / 1024**2:.2f} MiB" if estimate is not None else "waiting for data"
            print(f"{info['file']} | {info['saved_lines']} lines | {info['bytes'] / 1024:.1f} KiB "
                  f"| 8h at this rate: {projection}")
        if save:
            request = path / "save.request"
            request.touch(mode=0o600)
            for _ in range(50):
                if not request.exists():
                    print(f"Incident marked in {path / 'incidents'}")
                    return 0
                time.sleep(0.1)
            print("No confirmation yet. Check the tracker status.")
            return 1
        return 0
    except (OSError, ValueError, KeyError, TypeError):
        print("No active local bug tracker. Check BUG_TRACKER and the macro log.")
        return 1


class Tracker:
    def __init__(self, root=config.BUG_TRACKER_DIR, limit_mb=config.BUG_TRACKER_MAX_MB):
        self.root, self.limit_mb = root, limit_mb
        self.queue = queue.Queue(maxsize=512)
        self.dropped = 0
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, name="OrbitalLogTracker", daemon=True)
        self.stream = self.traces = self.last_target = None
        self.disconnected_us = None
        self.check_at = self.save_at = 0
        self.delay = 2

    def start(self):
        self.started = timestamp()
        self.thread.start()
        return self

    def emit(self, kind, **fields):
        if self.stop.is_set():
            return
        try:
            self.queue.put_nowait(dict(kind=kind, **timestamp(), **fields))
        except queue.Full:
            self.dropped += 1

    def close(self):
        self.stop.set()
        self.thread.join(timeout=3)
        if self.thread.is_alive():
            log.warning("Bug tracker still waiting for a device query at shutdown.")

    def drain(self):
        for _ in range(self.queue.maxsize):
            try:
                event = self.queue.get_nowait()
            except queue.Empty:
                break
            self.archive.push(event)
        missing = self.dropped - self.archive.counts["dropped"]
        if missing:
            self.archive.push(dict(kind="dropped", count=missing, **timestamp()))

    def disconnect(self):
        stream, self.stream = self.stream, None
        if stream is not None:
            stream.close()

    def poll(self):
        now = time.monotonic()
        archive = self.archive
        if self.stream is None and now < self.check_at:
            self.stop.wait(0.25)
            return
        try:
            if now >= self.check_at:
                target = source.identify()
                if self.stream and target != self.last_target:
                    raise source.Unavailable("process_changed")
                if not self.stream and not self.stop.is_set():
                    same_process = self.last_target == target
                    replay = self.traces.cursor if same_process else None
                    start_us = archive.session["utc_us"]
                    if self.last_target and not same_process and self.disconnected_us:
                        # A restarted game can reuse the previous process ID.
                        start_us = max(start_us, self.disconnected_us)
                    self.stream = source.Stream(target, start_us=start_us,
                                                resume_us=replay[0] if replay else None)
                    self.traces = Traces(self.stream, replay=replay)
                    archive.stream = "waiting_for_unity"
                    archive.push(dict(kind="connected", **timestamp(), game_version=self.stream.version,
                                      process_changed=self.last_target not in (None, target),
                                      offset_us=self.stream.offset_us, uncertainty_us=self.stream.uncertainty_us,
                                      since_android_us=self.stream.since_us))
                    self.last_target = target
                    self.save_at = 0
                    log.info("Bug tracker | logcat attached. Waiting for new Unity messages.")
                self.check_at = now + 15
            if not self.stream:
                return
            lines = self.stream.read(0.25)
        except Exception as exc:
            reason = str(exc) if isinstance(exc, source.Unavailable) else type(exc).__name__
            self.disconnect()
            if archive.stream != "unavailable":
                archive.stream = "unavailable"
                self.disconnected_us = time.time_ns() // 1000
                archive.push(dict(kind="disconnected", reason=reason, **timestamp()))
                archive.expire(time.monotonic_ns(), "connection_lost")
                self.save_at = 0
                log.warning("Bug tracker | Unity unavailable (%s). Retrying in the background.", reason)
            self.check_at = time.monotonic() + self.delay
            self.delay = min(60, self.delay * 2)
            return
        if lines or self.check_at - time.monotonic() < 12:
            self.delay = 2
        self.consume(lines)

    def consume(self, lines):
        # Macro actions may have arrived while waiting for the next chunk.
        self.drain()
        archive = self.archive
        received = timestamp()
        entries = []

        def save_unity(line):
            return archive.save_unity(line, received)

        for line in lines:
            entry = self.traces.parse(line, received["mono_ns"], save_unity)
            if entry:
                entries.append(entry)
        last = self.traces.last_unity_ns
        if last:
            state = "receiving" if received["mono_ns"] - last < 30_000_000_000 else "silent"
            if archive.stream != state:
                archive.stream = state
                archive.push(dict(kind="unity_" + state, **received))
                self.save_at = 0
        for entry in entries:
            archive.push(dict(entry, **received))

    def run(self):
        archive = None
        state = "stopped"
        try:
            archive = self.archive = Archive(self.root, self.limit_mb, start=getattr(self, "started", None))
            archive.push(dict(kind="session_start", **timestamp()))
            archive.snapshot()
            self.save_at = time.monotonic() + 5
            log.info("Bug tracker | local session %s", archive.id)
            request = archive.path / "save.request"
            while not self.stop.is_set():
                self.drain()
                if request.exists():
                    archive.push(dict(kind="manual", **timestamp()))
                    archive.snapshot()
                    request.unlink(missing_ok=True)
                archive.expire(time.monotonic_ns())
                if time.monotonic() >= self.save_at:
                    archive.snapshot()
                    self.save_at = time.monotonic() + 5
                self.poll()
            # Finish data already waiting in the pipe without holding up shutdown.
            if self.stream:
                for _ in range(8):
                    try:
                        lines = self.stream.read(0)
                    except (OSError, source.Unavailable):
                        break
                    if not lines:
                        break
                    self.consume(lines)
            self.drain()
            archive.push(dict(kind="session_stop", **timestamp()))
        except Exception as exc:
            state = "failed"
            log.warning("Bug tracker stopped (%s). Check storage limit and permissions. Macro continues.",
                        type(exc).__name__)
        finally:
            self.stop.set()
            try:
                self.disconnect()
            finally:
                if archive is not None:
                    try:
                        archive.close(state)
                    except OSError:
                        log.warning("Could not finalize the bug tracker report.")
