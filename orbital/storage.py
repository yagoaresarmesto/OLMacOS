"""One SQLite transaction per attempt. Excel is a periodic, replaceable report."""

import logging
import shutil
import sqlite3
from collections import deque
from datetime import datetime
from pathlib import Path

from config import DATABASE_FILE, EXPORT_INTERVAL, PRESET, RESULTS_FILE
from orbital import excel
from orbital.battle import Result

log = logging.getLogger("orbital")
COLUMNS = "id, detected_at, hp, result, floor, preset, session_start, remaining_seconds"
INSERT = f"INSERT INTO attempts ({COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
REPORT_ROWS = """
    SELECT id, detected_at, hp, result, floor, session_start, remaining_seconds
    FROM attempts ORDER BY hp IS NULL, hp, id
"""
SESSION_ROWS = """
    SELECT session_start, MAX(detected_at), COUNT(*), SUM(result='Timeout'),
           MIN(hp), AVG(hp), COUNT(hp) * 100.0 / COUNT(*)
    FROM attempts WHERE session_start IS NOT NULL
    GROUP BY session_start ORDER BY session_start DESC
"""


def _save_portraits(db, number, jpeg):
    # Optional side table keeps photos out of the sorted result and summary queries.
    db.execute("""CREATE TABLE IF NOT EXISTS enemy_portraits (
        attempt_id INTEGER PRIMARY KEY REFERENCES attempts(id) ON DELETE CASCADE,
        jpeg BLOB NOT NULL
    )""")
    db.execute("INSERT INTO enemy_portraits VALUES (?, ?)", (number, jpeg))


def _portrait_ids(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='enemy_portraits'").fetchone():
        return set()
    return {row[0] for row in db.execute("SELECT attempt_id FROM enemy_portraits")}


def _import_excel(db, path):
    db.executemany(INSERT, excel.import_rows(path))
    for number, jpeg in excel.import_portraits(path):
        _save_portraits(db, number, jpeg)
    backup = path.with_suffix(".pre-sqlite.xlsx")
    if not backup.exists():
        shutil.copy2(path, backup)


def _connect(database, report):
    db = sqlite3.connect(database, timeout=0.25)
    try:
        db.execute("PRAGMA foreign_keys=ON")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version in (0, 1, 2, 3):
            with db:
                db.execute("BEGIN IMMEDIATE")
                if version == 0:
                    db.execute("""CREATE TABLE attempts (
                        id INTEGER PRIMARY KEY,
                        detected_at TEXT NOT NULL,
                        hp INTEGER CHECK(hp BETWEEN 0 AND 100)
                    )""")
                    db.execute("CREATE TABLE settings (name TEXT PRIMARY KEY, value TEXT)")
                if version < 2:
                    db.execute("ALTER TABLE attempts ADD COLUMN result TEXT NOT NULL DEFAULT 'Unknown'")
                # Keep historical rows unclassified. Never infer a floor or preset.
                if version < 3:
                    db.execute("ALTER TABLE attempts ADD COLUMN floor INTEGER")
                    db.execute("ALTER TABLE attempts ADD COLUMN preset TEXT")
                    db.execute("ALTER TABLE attempts ADD COLUMN session_start TEXT")
                db.execute("ALTER TABLE attempts ADD COLUMN remaining_seconds INTEGER "
                           "CHECK(remaining_seconds BETWEEN 0 AND 99)")
                if version == 0 and report.exists():
                    db.execute("SAVEPOINT legacy")
                    try:
                        _import_excel(db, report)
                    except sqlite3.OperationalError:
                        raise  # Database writes must be retried, not skipped.
                    except Exception:
                        db.execute("ROLLBACK TO legacy")
                        db.execute("INSERT INTO settings VALUES ('separate_report', '1')")
                        log.exception(
                            "Could not import %s. Original preserved. "
                            "New attempts will use a separate report.",
                            report.name,
                        )
                    db.execute("RELEASE legacy")
                db.execute("PRAGMA user_version = 4")
        elif version != 4:
            raise ValueError(f"Unknown results database version {version}")
        return db
    except BaseException:
        db.close()
        raise


class ResultsLogger:
    def __init__(self, database=DATABASE_FILE, report=RESULTS_FILE, *, preset=PRESET):
        self.database = Path(database)
        self.preset = preset
        self.session_start = datetime.now().isoformat(" ", timespec="seconds")
        self.original = self.report = Path(report)
        self.db = None
        self.pending = deque(maxlen=256)
        self.retry_at = 0.0
        self.export_at = None
        self.dirty = False
        self.failures = 0
        self.closed = False

    def append(self, detected_at, percentage, now, result=Result.UNKNOWN, *, floor=None, debug=None,
               remaining_seconds=None, portraits=None):
        if len(self.pending) == self.pending.maxlen:
            log.error("Database queue full. Oldest unsaved attempt will be lost.")
        row = (None, detected_at.isoformat(), percentage, result, floor, self.preset,
               self.session_start, remaining_seconds)
        self.pending.append((row, debug, portraits))
        return self.flush(now)

    def flush(self, now, force=False):
        if not force and now < self.retry_at:
            return None
        try:
            if self.db is None:
                self.db = _connect(self.database, self.original)
                if self.db.execute(
                    "SELECT 1 FROM settings WHERE name='separate_report'"
                ).fetchone():
                    self.report = self.original.with_suffix(".recovered.xlsx")
                    log.warning("Legacy report was not imported. Using %s.", self.report.name)
                self.dirty = True  # Include rows from a previous interrupted run.
                self.export_at = now + EXPORT_INTERVAL
            if not self.pending:
                return None

            screenshots = []
            with self.db:
                for row, debug, portraits in self.pending:
                    cursor = self.db.execute(INSERT, row)
                    if portraits is not None:
                        try:
                            _save_portraits(self.db, cursor.lastrowid, portraits)
                        except sqlite3.Error as exc:
                            if not self.db.in_transaction:
                                raise  # SQLite rolled back the attempt too.
                            log.warning("Attempt %d missing enemy portraits: %s", cursor.lastrowid, exc)
                    if debug is not None:
                        screenshots.append((debug, cursor.lastrowid, row))
            self.pending.clear()
            self.dirty = True
        except Exception:
            self.failures += 1
            self.retry_at = now + 30
            log.exception("SQLite unavailable. Retrying in 30s (%d queued).", len(self.pending))
            if self.db is not None:
                self.db.close()
                self.db = None
            return None

        # The committed IDs also match Excel after a delayed SQLite flush.
        # An image failure must never requeue a committed attempt.
        for debug, number, row in screenshots:
            try:
                path = debug.save(self.database.parent / "debug_hp", number, *row[1:4])
                log.info("HP debug: %s", path.name)
            except Exception as exc:
                log.warning("Attempt %d saved without HP screenshot: %s", number, exc)
        return cursor.lastrowid

    def _read_portraits(self, number):
        return self.db.execute(
            "SELECT jpeg FROM enemy_portraits WHERE attempt_id=?", (number,)
        ).fetchone()[0]

    def service(self, now, force=False, *, defer_export=False):
        if self.db is None or self.pending:
            self.flush(now, force)
        if self.db is None or not self.dirty or (not force and now < self.export_at):
            return
        # Prefer the retry delay for heavier reports. Still export if combat stalls.
        if not force and defer_export and now < self.export_at + min(90, EXPORT_INTERVAL):
            return
        try:
            excel.export(self.report, self.db.execute(REPORT_ROWS), self.db.execute(SESSION_ROWS),
                         portrait_ids=_portrait_ids(self.db), read_portraits=self._read_portraits)
        except Exception:
            self.failures += 1
            self.export_at = now + 60
            log.exception("Excel export failed. Committed attempts are safe in SQLite.")
        else:
            self.dirty = False
            self.export_at = now + EXPORT_INTERVAL
            log.info("Excel updated: %s", self.report.name)

    def close(self):
        if self.closed:
            return
        try:
            self.service(0, force=True)
            if self.pending:
                log.error("Stopping with %d attempts not saved to SQLite.", len(self.pending))
        finally:
            self.closed = True
            if self.db is not None:
                self.db.close()
                self.db = None
