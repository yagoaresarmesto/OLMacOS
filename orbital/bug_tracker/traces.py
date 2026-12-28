"""Validate a logcat line once, then separate the filtered log from trace detection."""

import re
from collections import OrderedDict

from orbital.bug_tracker.unity import Filter

HEADER = re.compile(
    r"^\s*(\d{10})\.(\d{6})\s+(\d+)\s+(\d+)\s+([VDIWEFA])\s+(Unity|AndroidRuntime)\s*:\s*(.*)"
)
EXCEPTION = re.compile(
    r"^(?:FATAL EXCEPTION: .*?\s+|Caused by: |Unhandled Exception:\s*)?"
    r"(?:[a-zA-Z_]\w*\.)*((?:[A-Za-z_]\w{0,80})?(?:Exception|Error))(?=[:\s]|$)", re.ASCII
)
# Keep method symbols, never argument values, messages, file paths or addresses.
FRAME = re.compile(
    r"^(?:at\s+)?((?:[A-Za-z_][\w+<>\x60$]*\.)+[A-Za-z_][\w+<>\x60$]*)"
    r"\s*(?:\(|\[)", re.ASCII
)
RELATED = ("Unity.VisualScripting.", "CharacterTool.", "GraphAssetManager", "GraphBaseAction",
           "ToolRoutine", "ScriptMachine", "SingleOrDefaultWithDestination", "GetAnyRoutineActive")


class Traces:
    """A different thread's frames cannot complete another thread's exception."""

    def __init__(self, stream, *, replay=None):
        self.pid = stream.target.pid
        self.since = stream.since_us
        self.offset = stream.offset_us
        self.pending = OrderedDict()
        self.count = 0
        self.last_unity_ns = None
        self.messages = 0
        self.thread_ids = {}
        self.filter = Filter()
        self.cursor = replay
        self.skip = replay[1] if replay else 0

    def parse(self, line, received_ns, save_unity=None):
        match = HEADER.match(line)
        if not match:
            return None
        sec, us, pid, tid, level, tag, body = match.groups()
        source = int(sec) * 1_000_000 + int(us)
        if int(pid) != self.pid or source < self.since:
            return None
        # logcat -T includes the requested microsecond. Several real entries
        # can have that timestamp, including identical lines from the same thread.
        if self.cursor and source == self.cursor[0]:
            if self.skip:
                self.skip -= 1
                return None
            self.cursor = source, self.cursor[1] + 1
        else:
            self.cursor = source, 1
            self.skip = 0
        if len(self.thread_ids) >= 256 and tid not in self.thread_ids:
            self.thread_ids.clear()
            self.filter = Filter()
        thread = self.thread_ids.setdefault(tid, len(self.thread_ids) + 1)
        number = None
        if tag == "Unity":
            self.last_unity_ns = received_ns
            self.messages += 1
            if save_unity is not None:
                number = save_unity(dict(android_us=source, estimated_host_us=source + self.offset,
                                         level=level, thread=thread, message=self.filter.clean(body, thread)))

        key = (tag, tid)
        exc = EXCEPTION.match(body)
        if exc:
            self.count += 1
            name = exc[1]
            self.pending[key] = [self.count, source, name, 0, 0]
            self.pending.move_to_end(key)
            if len(self.pending) > 32:
                self.pending.popitem(last=False)
            entry = {"kind": "exception", "name": name, "trace": self.count,
                     "suspect": name == "InvalidOperationException"}
        else:
            current = self.pending.get(key)
            if not current or not 0 <= source - current[1] <= 500_000 or current[3] >= 64:
                return None
            # IL2CPP sometimes inserts generic type arguments before the method.
            frame = FRAME.match(re.sub(r"\[.{0,1536}\](?=\.)", "", body))
            if not frame:
                return None
            symbol = frame[1][:240]
            current[3] += 1
            entry = {"kind": "frame", "method": symbol, "trace": current[0]}
            if any(part in symbol for part in RELATED):
                entry["related"] = True
            if current[2] == "InvalidOperationException" and current[4] != 3:
                if "Unity.VisualScripting." in symbol and ".SingleOrDefaultWithDestination" in symbol:
                    current[4] |= 1
                if "CharacterTool.GetAnyRoutineActive.GetValue" in symbol:
                    current[4] |= 2
                if current[4] == 3:
                    entry["signature_us"] = current[1]

        entry.update(tag=tag, level=level, thread=thread,
                     android_us=source, estimated_host_us=source + self.offset)
        if number is not None:
            entry["unity_line"] = number
        return entry
