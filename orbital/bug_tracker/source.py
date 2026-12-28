"""Read the selected MuMu instance's live game logs. No connect, clear or input."""

import json
import os
import re
import select
import shlex
import shutil
import socket
import subprocess
import time
from dataclasses import dataclass

import config

PACKAGES = {"com.kakaogames.gdtskr": "KR", "com.kakaogames.gdts": "Global"}


class Unavailable(Exception):
    """Only fixed, non-sensitive reasons may be shown in diagnostics."""


def command(*args):
    return subprocess.check_output(
        args, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2, text=True,
    ).strip()


@dataclass(frozen=True)
class Target:
    adb: str
    serial: str
    emulator: int
    pid: int
    uid: int
    started: int

    def shell(self, script):
        return command(self.adb, "-s", self.serial, "shell", script)


def identify():
    package = config.GAME_PACKAGE
    if package not in PACKAGES:
        raise Unavailable("unsupported_game_package")
    index = config.MUMU_DEVICE_INDEX
    response = json.loads(command(str(config.MUMU_CLI), "info", str(index)))
    info = response.get("return") or {}
    port = info.get("adb_port")
    if (response.get("errcode") != 0 or info.get("index") != index or info.get("state") != "running"
            or type(port) is not int or not 1 <= port <= 65535):
        raise Unavailable("instance_unavailable")

    bundled = config.MUMU_CLI.parent / "MuMu Android Device.app/Contents/MacOS/tools/adb"
    adb = str(bundled) if bundled.is_file() else shutil.which("adb")
    if not adb or any(os.environ.get(k) for k in (
        "ADB_SERVER_SOCKET", "ANDROID_ADB_SERVER_PORT", "ANDROID_ADB_SERVER_ADDRESS", "ADB_TRACE",
    )):
        raise Unavailable("local_adb_unavailable")
    # Avoid starting an ADB server when the emulator has none.
    with socket.create_connection(("127.0.0.1", 5037), timeout=0.5):
        pass
    allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
    devices = [line.split() for line in command(adb, "devices").splitlines()]
    matches = [d[0] for d in devices if len(d) >= 2 and d[0] in allowed and d[1] == "device"]
    if len(matches) != 1:
        raise Unavailable("no_unique_device")
    serial = matches[0]
    # Check cmdline as well as pidof, and use the process start tick to detect PID reuse.
    script = (
        f'p=$(pidof {package}); case "$p" in ""|*[!0-9]*) exit 0;; esac; '
        r"""printf '%s\n' "$p"; tr '\000' '\n' < /proc/$p/cmdline | head -1; """
        """awk '/^Uid:/ {print $2}' /proc/$p/status; awk '{print $22}' /proc/$p/stat"""
    )
    fields = command(adb, "-s", serial, "shell", script).splitlines()
    if len(fields) != 4 or fields[1] != package:
        raise Unavailable("game_not_running")
    pid, uid, started = map(int, (fields[0], fields[2], fields[3]))
    if min(pid, uid, started) <= 0:
        raise Unavailable("invalid_process")
    return Target(adb, serial, int(info["pid"]), pid, uid, started)


class Stream:
    def __init__(self, target, *, start_us=None, resume_us=None):
        self.target = target
        version = target.shell(f"dumpsys package {config.GAME_PACKAGE} | grep -m1 'versionName='")
        self.version = version.split("=", 1)[-1] if re.fullmatch(r"versionName=[\d.]{1,24}", version) else None
        before = time.time_ns()
        stamp = target.shell("date +%s.%N")
        after = time.time_ns()
        if not re.fullmatch(r"\d{10}\.\d{9}", stamp):
            raise Unavailable("guest_time_unavailable")
        guest_now = int(stamp.replace(".", "")) // 1000
        self.offset_us = (before + after) // 2000 - guest_now
        self.uncertainty_us = (after - before) // 2000
        # Include messages produced while resolving MuMu, PID and clock offset.
        self.since_us = guest_now if start_us is None else min(guest_now, start_us - self.offset_us)
        if resume_us is not None and self.since_us <= resume_us <= guest_now:
            self.since_us = resume_us
        seconds, micros = divmod(self.since_us, 1_000_000)
        cmd = shlex.join([
            "logcat", "-b", "main", f"--pid={target.pid}", f"--uid={target.uid}",
            "-v", "threadtime,epoch,usec", "-T", f"{seconds}.{micros:06d}",
            "Unity:V", "AndroidRuntime:E", "*:S",
        ])
        self.buffer = b""
        self.process = subprocess.Popen(
            [target.adb, "-s", target.serial, "shell", cmd],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0,
        )

    def read(self, timeout):
        pipe = self.process.stdout
        if not select.select([pipe], [], [], timeout)[0]:
            return []
        chunk = os.read(pipe.fileno(), 65536)
        if not chunk:
            raise Unavailable("stream_closed")
        lines = (self.buffer + chunk).split(b"\n")
        self.buffer = lines.pop()
        if len(self.buffer) > 16384:
            raise Unavailable("malformed_stream")
        return [s.decode("utf-8", "replace") for s in lines]

    def close(self):
        self.process.stdout.close()
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
