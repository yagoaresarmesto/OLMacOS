"""Parse threadtime/epoch logcat into technical fields only. Never persist free text."""

import re
from collections import OrderedDict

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

    def __init__(self, stream):
        self.pid = stream.target.pid
        self.since = stream.since_us
        self.offset = stream.offset_us
        self.pending = OrderedDict()
        self.count = 0
        self.last_unity_ns = None
        self.messages = 0
        self.thread_ids = {}

    def parse(self, line, received_ns):
        match = HEADER.match(line)
        if not match:
            return None
        sec, us, pid, tid, level, tag, body = match.groups()
        source = int(sec) * 1_000_000 + int(us)
        if int(pid) != self.pid or source < self.since:
            return None
        if tag == "Unity":
            self.last_unity_ns = received_ns
            self.messages += 1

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

        if len(self.thread_ids) >= 256 and tid not in self.thread_ids:
            self.thread_ids.clear()
        entry.update(tag=tag, level=level, thread=self.thread_ids.setdefault(tid, len(self.thread_ids) + 1),
                     android_us=source, estimated_host_us=source + self.offset)
        return entry
