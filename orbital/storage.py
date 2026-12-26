"""One SQLite transaction per attempt. Excel is a periodic, replaceable report."""

import logging
import shutil
import sqlite3
from collections import deque
from pathlib import Path

from config import DATABASE_FILE, EXPORT_INTERVAL, RESULTS_FILE
from orbital import excel
from orbital.battle import Result

log = logging.getLogger("orbital")
INSERT = "INSERT INTO attempts (id, detected_at, hp, result) VALUES (?, ?, ?, ?)"
REPORT_ROWS = "SELECT id, detected_at, hp, result FROM attempts ORDER BY hp IS NULL, hp, id"


def _import_excel(db, path):
    db.executemany(INSERT, excel.import_rows(path))
    backup = path.with_suffix(".pre-sqlite.xlsx")
    if not backup.exists():
        shutil.copy2(path, backup)


def _connect(database, report):
    db = sqlite3.connect(database, timeout=0.25)
    try:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            with db:
                db.execute("BEGIN IMMEDIATE")
                db.execute(
                    """CREATE TABLE attempts (
                    id INTEGER PRIMARY KEY,
                    detected_at TEXT NOT NULL,
                    hp INTEGER CHECK(hp BETWEEN 0 AND 100),
                    result TEXT NOT NULL DEFAULT 'Unknown'
                )"""
                )
                db.execute("CREATE TABLE settings (name TEXT PRIMARY KEY, value TEXT)")
                if report.exists():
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
                db.execute("PRAGMA user_version = 2")
        elif version == 1:
            # A missing HP value in an old row does not establish a timeout.
            with db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("ALTER TABLE attempts ADD COLUMN result TEXT NOT NULL DEFAULT 'Unknown'")
                db.execute("PRAGMA user_version = 2")
        elif version != 2:
            raise ValueError(f"Unknown results database version {version}")
        return db
    except BaseException:
        db.close()
        raise


class ResultsLogger:
    def __init__(self, database=DATABASE_FILE, report=RESULTS_FILE):
        self.database = Path(database)
        self.original = self.report = Path(report)
        self.db = None
        self.pending = deque(maxlen=256)
        self.retry_at = 0.0
        self.export_at = None
        self.dirty = False
        self.failures = 0
        self.closed = False

    def append(self, detected_at, percentage, now, result=Result.UNKNOWN):
        if len(self.pending) == self.pending.maxlen:
            log.error("Database queue full. Oldest unsaved attempt will be lost.")
        self.pending.append((None, detected_at.isoformat(), percentage, result))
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

            with self.db:
                for row in self.pending:
                    cursor = self.db.execute(INSERT, row)
            self.pending.clear()
            self.dirty = True
            return cursor.lastrowid
        except Exception:
            self.failures += 1
            self.retry_at = now + 30
            log.exception("SQLite unavailable. Retrying in 30s (%d queued).", len(self.pending))
            if self.db is not None:
                self.db.close()
                self.db = None
            return None

    def service(self, now, force=False):
        if self.db is None or self.pending:
            self.flush(now, force)
        if self.db is None or not self.dirty or (not force and now < self.export_at):
            return
        try:
            excel.export(self.report, self.db.execute(REPORT_ROWS))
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
