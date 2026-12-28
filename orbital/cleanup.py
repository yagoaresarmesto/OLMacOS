"""Reset only recognized macro outputs while holding the same lock as main.py."""

import re
from collections import Counter

from config import PROJECT_DIR
from orbital.macos import single_instance

RESULT = re.compile(r"results(?:\.sqlite3(?:-journal|-wal|-shm)?|(?:\.tmp|\.recovered|\.recovered\.tmp)?\.xlsx)")
HP = re.compile(r"\d{4,}_(?:\d{1,3}pct|unreadable)_(?:Defeat|Timeout|Unknown)_\d{8}-\d{6}\.png")
DIAGNOSTIC = re.compile(r"incident-\d{8}-\d{6}\.jpg")
SESSION = re.compile(r"\d{8}-\d{6}-[a-f0-9]{8}")
TRACKER = "Bug Tracker sessions and incident reports"
BACKUP = "Original pre-SQLite workbooks"


def generated(root):
    """Do not follow links or recursively delete user-managed directories."""
    def scan(directory, pattern, group):
        if directory.is_symlink() or not directory.is_dir():
            return
        for path in directory.iterdir():
            if pattern.fullmatch(path.name) and not path.is_symlink() and path.is_file():
                yield path, group

    data, logs = root / "data", root / "logs"
    for folder in (root, data):
        yield from scan(folder, RESULT, "Excel and SQLite results")
        yield from scan(folder, re.compile(r"results\.pre-sqlite\.xlsx"), BACKUP)
    if not data.is_symlink():
        yield from scan(data / "debug_hp", HP, "HP screenshots")
    for folder in (root, logs):
        if not folder.is_symlink():
            yield from scan(folder, re.compile(r"macro\.log(?:\.[12])?"), "Macro logs")
            yield from scan(folder / "incidents", DIAGNOSTIC, "Diagnostic screenshots")

    tracker = logs / "bug_tracker"
    if logs.is_symlink() or tracker.is_symlink() or not tracker.is_dir():
        return
    yield from scan(tracker, re.compile(r"active\.json(?:\.tmp)?"), TRACKER)
    for folder in tracker.iterdir():
        if not SESSION.fullmatch(folder.name) or folder.is_symlink() or not folder.is_dir():
            continue
        yield from scan(folder, re.compile(
            r"session\.json(?:\.tmp)?|(?:attempts|events)\.jsonl|unity\.jsonl\.gz|save\.request"
        ), TRACKER)
        incidents = folder / "incidents"
        if incidents.is_symlink() or not incidents.is_dir():
            continue
        for incident in incidents.iterdir():
            if re.fullmatch(r"\d{4,}", incident.name):
                yield from scan(incident, re.compile(r"(?:incident\.json|report\.md)(?:\.tmp)?|timeline\.jsonl"), TRACKER)


def clean(root=PROJECT_DIR):
    with single_instance(root / ".macro.lock"):
        files = dict(generated(root))
        if not files:
            print("No generated history to clear.")
            return 0
        counts = Counter(files.values())
        protected = {TRACKER, BACKUP}.intersection(counts)
        print(f"Generated files under {root}")
        for group, number in counts.items():
            extra = " (ALL only)" if group in protected else ""
            print(f"  {number:6}  {group}{extra}")
        print("Close Excel first. Deletion is permanent. Settings and reference images are preserved.")
        print("Type CLEAN to reset results, screenshots and macro logs.")
        if protected:
            print("Type ALL to also remove the files marked ALL only.")
        try:
            answer = input("Press Enter to cancel > ").strip().upper()
        except EOFError:
            answer = ""
        if answer not in ("CLEAN", "ALL"):
            print("Cancelled. No files removed.")
            return 0
        if dict(generated(root)) != files:
            raise RuntimeError("Files changed during confirmation. Run --clean again.")
        removed = 0
        empty = set()
        for path, group in files.items():
            if group in protected and answer != "ALL":
                continue
            path.unlink()
            removed += 1
            if group == TRACKER:
                parent = path.parent
                while parent != root / "logs":
                    empty.add(parent)
                    parent = parent.parent
        for folder in sorted(empty, key=lambda p: len(p.parts), reverse=True):
            try:
                folder.rmdir()
            except OSError:
                pass  # Leave unrelated files and their directories alone.
        print(f"Removed {removed} files.")
        return 0
