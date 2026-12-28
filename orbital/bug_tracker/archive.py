"""One writer per session. Bound both the pre-trigger ring and total local storage."""

import json
import logging
import os
import re
import time
from collections import Counter, deque
from datetime import datetime, timezone
from uuid import uuid4

import config
from orbital import __version__
from orbital.bug_tracker.source import PACKAGES
from orbital.bug_tracker.unity import UnityLog

log = logging.getLogger("orbital")
PRE_SECONDS = 60
POST_SECONDS = 20
RING_BYTES = 4 * 1024 * 1024
SESSION_ID = re.compile(r"\d{8}-\d{6}-[a-f0-9]{8}")


def timestamp():
    return {"utc_us": time.time_ns() // 1000, "mono_ns": time.monotonic_ns()}


def iso(us):
    return datetime.fromtimestamp(us / 1e6, timezone.utc).isoformat(timespec="microseconds")


def atomic(path, content):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(content)
    tmp.replace(path)


def encode(value):
    return (json.dumps(value, separators=(",", ":"), allow_nan=False) + "\n").encode()


def recover_interrupted(root):
    """The macro lock guarantees no previous writer remains. Preserve all event files."""
    try:
        active = json.loads((root / "active.json").read_bytes())
        if active["state"] != "running" or not SESSION_ID.fullmatch(active["session"]):
            return
        path = root / active["session"]
        session = json.loads((path / "session.json").read_bytes())
        if session["state"] == "running":
            atomic(path / "session.json", encode(dict(session, state="interrupted")))
        last = max((path / "incidents").glob("[0-9]*/incident.json"), default=None)
        if last:
            info = json.loads(last.read_bytes())
            if info["state"] == "collecting":
                atomic(last, encode(dict(info, state="interrupted")))
                report = last.with_name("report.md")
                if report.is_file():
                    atomic(report, b"**Interrupted. Last checkpoint only.**\n\n" + report.read_bytes())
    except FileNotFoundError:
        pass
    except (OSError, ValueError, TypeError, KeyError):
        log.warning("Bug tracker | incomplete previous session. Preserving available files.")


class Archive:
    def __init__(self, root, limit_mb, *, start=None):
        start = start or timestamp()
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.root = root
        # Reserve space for session/status snapshots and finalization.
        self.free = limit_mb * 1024**2 - 32768 - sum(
            f.stat().st_size for f in root.rglob("*") if f.is_file()
        )
        self.reserve(0)
        recover_interrupted(root)
        self.id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex[:8]
        self.path = root / self.id
        self.path.mkdir(mode=0o700)
        self.session = dict(session=self.id, macro=__version__, start=iso(start["utc_us"]),
                            region=PACKAGES.get(config.GAME_PACKAGE), **start)
        self.counts = Counter()
        self.recent = deque()
        self.size = 0
        self.evicted_ns = None
        self.context = deque(maxlen=32)
        self.attempt = 1
        self.first_seen = None
        self.scene = self.version = self.last_result = None
        self.last_attempt = None
        self.partial = True
        self.after_victory = False
        self.connection = 0
        self.stream = "starting"
        self.incident = None
        self.timeline = None
        self.intervals = deque(maxlen=4096)
        self.unity = UnityLog(self.path, self.reserve)
        self.events = (self.path / "events.jsonl").open("xb")
        try:
            self.attempts = (self.path / "attempts.jsonl").open("xb")
        except OSError:
            self.events.close()
            raise

    def reserve(self, size):
        if self.free < size:
            raise OSError("Bug tracker storage limit reached")
        self.free -= size

    def snapshot(self, state="running"):
        self.events.flush()
        self.attempts.flush()
        if state != "failed":
            self.unity.flush()
        if self.incident:
            self.report("collecting")
        status = dict(self.session, state=state, game_version=self.version, stream=self.stream,
                      updated_us=time.time_ns() // 1000, counts=self.counts,
                      current_attempt=self.attempt, scene=self.scene,
                      elapsed_s=round((time.monotonic_ns() - self.session["mono_ns"]) / 1e9, 3))
        status["unity_archive"] = self.unity.stats(status["elapsed_s"])
        atomic(self.path / "session.json", encode(status))
        if state == "running":
            status["owner"] = os.getpid()
        atomic(self.root / "active.json", encode(status))

    def save_unity(self, line, received):
        self.counts["unity_lines"] += 1
        line.update(received, line=self.counts["unity_lines"], attempt=self.attempt, connection=self.connection)
        self.unity.append(line)
        return line["line"]

    def push(self, item):
        now = item["mono_ns"]
        kind = item["kind"]
        self.expire(now)
        if kind == "connected":
            self.connection += 1
            self.version = item["game_version"]
        elif kind == "disconnected":
            self.counts["gaps"] += 1
            self.partial = True
        elif kind == "capture_reset":
            self.partial = True
            self.scene = None
        elif kind == "battle_verified" or (self.after_victory and item.get("scene") == "BATTLE"):
            self.attempt += 1
            self.first_seen = now
            self.scene = "BATTLE"
            self.partial = self.after_victory or self.stream == "unavailable"
            self.after_victory = False
        elif kind == "scene":
            self.scene = item["scene"]
            if self.first_seen is None and self.scene == "BATTLE":
                self.first_seen = now
        elif kind == "exception":
            self.counts["exceptions"] += 1
        elif kind == "retry_sent":
            self.counts["retries"] += 1
        elif kind == "dropped":
            self.partial = True
            self.counts["dropped"] += item["count"]
        item.update(attempt=self.attempt, connection=self.connection)
        if kind == "attempt_end":
            item.update(first_battle_seen_ns=self.first_seen, start_unknown=self.attempt == 1,
                        observation_partial=self.partial, previous_result=self.last_result)
            self.last_result = item["result"]
            self.after_victory = self.last_result == "Victory"
            self.counts["attempts"] += 1
            self.counts[self.last_result] += 1
        line = encode(item)
        self.reserve(len(line) * (2 if kind == "attempt_end" else 1))
        self.events.write(line)
        if kind == "attempt_end":
            self.attempts.write(line)
            self.last_attempt = item
            self.attempts.flush()
        while self.recent and (now - self.recent[0][0] > PRE_SECONDS * 10**9
                               or self.size + len(line) > RING_BYTES):
            removed, data = self.recent.popleft()
            self.evicted_ns = removed
            self.size -= len(data)
        trigger = item.get("suspect") or item.get("related") or kind == "manual"
        if trigger and not self.incident:
            self.open_incident(item)
        if self.incident:
            self.reserve(len(line))
            self.timeline.write(line)
            self.update_incident(item, trigger)
        self.size += len(line)
        self.recent.append((now, line))
        if kind != "frame":
            self.context.append(item)

    def open_incident(self, first):
        self.reserve(self.size + 16384)
        self.counts["incidents"] += 1
        self.directory = self.path / "incidents" / f"{self.counts['incidents']:04d}"
        self.directory.mkdir(parents=True)
        self.timeline = (self.directory / "timeline.jsonl").open("xb")
        self.timeline.writelines(data for _, data in self.recent)
        self.intervals.clear()
        now = first["mono_ns"]
        cutoff = now - PRE_SECONDS * 10**9
        self.incident = dict(
            session=self.id, region=self.session["region"], game_version=self.version,
            started=iso(first["utc_us"]), trigger=first, scene=self.scene, stream=self.stream,
            pre_context_partial=self.session["mono_ns"] > cutoff or (self.evicted_ns or 0) > cutoff,
            previous_result=self.last_result, first_battle_seen_ns=self.first_seen,
            elapsed_s=round((now - self.session["mono_ns"]) / 1e9, 3),
            prior_events=[e for e in self.context if e["mono_ns"] >= cutoff][-12:],
            retries_sent=self.counts["retries"], first_stack=[], longest_streak=0,
            exceptions=0, signatures=0, manual=False, gaps=0, dropped=0, results=[],
        )
        self.streak = 0
        if self.last_attempt and self.last_attempt["attempt"] == self.attempt:
            self.incident["results"].append(self.last_attempt)
        if first["kind"] == "frame":
            for entry in reversed(self.context):
                if (entry["kind"] == "exception" and entry["trace"] == first["trace"]
                        and entry["connection"] == first["connection"]):
                    self.incident["first_exception"] = entry
                    break
        log.info("Bug tracker | saving %s", self.directory)

    def update_incident(self, item, trigger):
        details = self.incident
        kind = item["kind"]
        if trigger:
            self.last_trigger = item["mono_ns"]
        if kind == "exception":
            details["exceptions"] += 1
            details.setdefault("first_exception", item)
        elif kind == "frame" and item["trace"] == details.get("first_exception", {}).get("trace"):
            if len(details["first_stack"]) < 16:
                details["first_stack"].append(item["method"])
                self.timeline.flush()
        elif kind == "manual":
            details["manual"] = True
        elif kind == "attempt_end" and len(details["results"]) < 8:
            details["results"].append(item)
        elif kind == "disconnected":
            details["gaps"] += 1
        elif kind == "dropped":
            details["dropped"] += item["count"]
        stamp = item.get("signature_us")
        if stamp is not None:
            if details["signatures"]:
                delta = stamp - details["last_android_us"]
                if 0 < delta <= 250_000:
                    self.intervals.append(delta)
                self.streak = self.streak + 1 if 5_000 <= delta <= 50_000 else 0
                details["longest_streak"] = max(self.streak, details["longest_streak"])
            details.setdefault("first_android_us", stamp)
            details["last_android_us"] = stamp
            details["signatures"] += 1
        if item is details["trigger"] or kind == "manual" or (stamp is not None and details["signatures"] == 1):
            self.unity.flush()
            self.events.flush()
            self.report("collecting")

    def report(self, state):
        self.timeline.flush()
        info = self.incident
        n = info["signatures"]
        gaps = sorted(self.intervals)
        level = "Manual observation" if info["trigger"]["kind"] == "manual" else "Suspicious"
        if gaps:
            median = gaps[len(gaps) // 2]
            info.update(median_interval_us=median, p95_interval_us=gaps[int(0.95 * len(gaps))],
                        interval_samples=len(gaps))
            level = "Strong log match" if info["longest_streak"] >= 30 else "Probable"
        info.update(state=state, classification=level)
        atomic(self.directory / "incident.json", encode(info))
        first = info["trigger"]
        result = next((r for r in info["results"] if r["attempt"] == first["attempt"]), {})
        stack = "\n".join(f"    {method}" for method in info["first_stack"]) or "    No stack available"
        context = "\n".join(
            f"- {(event['mono_ns'] - first['mono_ns']) / 1e9:+.3f} s  "
            f"{event['kind']} {event.get('name', event.get('scene', event.get('step', '')))}"
            for event in info["prior_events"]
        ) or "No preceding events available."
        report = (
            f"# Orbital Lift incident · {level}\n\n"
            f"- Observed at {info['started']} (UTC), session {self.id}, attempt {first['attempt']}\n"
            f"- Session elapsed {info['elapsed_s']} s, prior retry inputs {info['retries_sent']}\n"
            f"- Result ID {result.get('result_id') or 'unknown'}, floor {result.get('floor') or 'unknown'}, "
            f"outcome {result.get('result', 'unknown')}\n"
            f"- Client {info['region']} {info['game_version'] or 'unknown'}, scene {info['scene'] or 'unknown'}\n"
            f"- Log stream {info['stream']}, observation gaps {info['gaps']}, dropped events {info['dropped']}\n"
            f"- Trigger {first['kind']}, manual marker {info['manual']}, recording {state}\n"
            f"- First associated exception {info.get('first_exception', {}).get('name', 'unknown')}\n"
            f"- Exceptions since trigger {info['exceptions']}, matching stacks {n}\n"
            f"- Median matching interval {info.get('median_interval_us', 'unknown')} µs\n\n"
            f"## First stack (up to 16 methods)\n\n{stack}\n\n"
            f"## Before the trigger (up to 12 events)\n\n{context}\n\n"
            "See timeline.jsonl for earlier exceptions, method names and macro actions. "
            "Trace numbers are local to each connection. Attempt numbers are local to this session. "
            "See attempts.jsonl for saved result IDs and the session's unity.jsonl.gz for filtered messages. "
            "The unity_line field links a trace event to its line in that file. Audio and video are excluded. "
            "Log evidence alone cannot confirm symptoms or their cause. A silent client cannot rule them out.\n"
        )
        atomic(self.directory / "report.md", report.encode())

    def expire(self, now, reason=None):
        if self.incident and (reason or now - self.last_trigger >= POST_SECONDS * 10**9):
            self.report(reason or "complete")
            self.timeline.close()
            self.incident = self.timeline = None

    def close(self, state="stopped"):
        try:
            self.expire(time.monotonic_ns(), "session_ended")
            self.snapshot(state)
        finally:
            if self.timeline:
                self.timeline.close()
            self.events.close()
            self.attempts.close()
