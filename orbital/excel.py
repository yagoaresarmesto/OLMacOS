"""Streaming Excel import and atomic export. SQLite remains the source of truth."""

import os
from datetime import datetime, time, timedelta

from orbital.battle import Result

HEADERS = ("Attempt", "Detected at", "Enemy HP remaining", "Reading status", "Result",
           "Floor", "Preset", "Session start", "Time remaining (s)")
DURATION_HEADERS = HEADERS[:8] + ("Time remaining",)
SESSION_HEADERS = ("Session start", "Last attempt", "Preset", "Attempts", "Timeouts",
                   "Best enemy HP", "Average enemy HP", "OCR accepted")


def import_rows(path):
    """Yield validated legacy rows without keeping a workbook in memory."""
    from openpyxl import load_workbook

    book = load_workbook(path, read_only=True, data_only=True)
    try:
        if book.sheetnames not in (["Attempts"], ["Attempts", "Sessions"]):
            raise ValueError(f"Unexpected sheets in {path.name}. Keeping original.")
        if "Sessions" in book.sheetnames and tuple(next(book["Sessions"].values, ())) != SESSION_HEADERS:
            raise ValueError(f"Unexpected session data in {path.name}. Keeping original.")
        rows = book["Attempts"].values
        headers = tuple(next(rows, ()))
        if len(headers) not in (3, 4, 5, 8, 9) or headers[:3] != HEADERS[:3]:
            raise ValueError(f"Unexpected headers in {path.name}. Keeping original.")
        if len(headers) >= 8 and headers not in (HEADERS[:8], DURATION_HEADERS, HEADERS):
            raise ValueError(f"Unrecognized metadata in {path.name}. Keeping original.")
        for row in rows:
            if not any(value is not None for value in row):
                continue
            number, timestamp, fraction = row[:3]
            if not isinstance(number, int) or not isinstance(timestamp, datetime):
                raise ValueError(f"Invalid attempt or date in {path.name}")
            hp = None if fraction is None else round(fraction * 100)
            result = Result.UNKNOWN
            if headers[:5] == HEADERS[:5] and len(row) >= 5 and row[4] in (Result.TIMEOUT, Result.DEFEAT):
                result = row[4]
            floor = preset = start = seconds = None
            if len(headers) >= 8:
                floor, preset, start = (tuple(row) + (None,) * 8)[5:8]
                if floor is not None and (type(floor) is not int or floor < 1):
                    raise ValueError("Invalid floor")
                if preset is not None and not isinstance(preset, str):
                    raise ValueError("Invalid preset")
                if start is not None:
                    datetime.fromisoformat(start)
            if len(headers) == 9 and len(row) >= 9 and row[8] is not None:
                value = row[8]
                if headers == DURATION_HEADERS:
                    # The first timer reports used an Excel duration formatted as [mm]:ss.
                    if isinstance(value, time):
                        value = timedelta(hours=value.hour, minutes=value.minute, seconds=value.second,
                                          microseconds=value.microsecond)
                    if not isinstance(value, timedelta):
                        raise ValueError("Invalid remaining duration")
                    value = value.total_seconds()
                if type(value) not in (int, float) or not 0 <= value <= 99 or int(value) != value:
                    raise ValueError("Invalid remaining time")
                seconds = int(value)
            yield number, timestamp.isoformat(), hp, result, floor, preset, start, seconds
    finally:
        book.close()


def export(path, rows, sessions):
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Font, PatternFill

    book = Workbook(write_only=True)
    sheet = book.create_sheet("Attempts")
    sheet.freeze_panes = "A2"
    for column, width in zip("ABCDEFGHI", (14, 25, 26, 22, 18, 12, 24, 25, 24)):
        sheet.column_dimensions[column].width = width
    sheet.append(HEADERS)

    def label(target, text):
        cell = WriteOnlyCell(target, value=text)
        cell.data_type = "s"  # A user label such as "=Team" is always literal text.
        return cell

    def percentage(target, value, fmt="0%"):
        cell = WriteOnlyCell(target, value=None if value is None else value / 100)
        cell.number_format = fmt
        return cell

    timeout_fill = PatternFill("solid", fgColor="FFFFE6AC")
    timeout_font = Font(bold=True, color="FF714000")
    count = 1
    for number, stamp, hp, result, floor, preset, start, seconds in rows:
        date = WriteOnlyCell(sheet, value=datetime.fromisoformat(stamp))
        date.number_format = "yyyy-mm-dd hh:mm:ss"
        outcome = WriteOnlyCell(sheet, value=result)
        if result == Result.TIMEOUT:
            outcome.fill = timeout_fill
            outcome.font = timeout_font
        sheet.append([number, date, percentage(sheet, hp), "Unreadable" if hp is None else "Read",
                      outcome, floor, label(sheet, preset), label(sheet, start), seconds])
        count += 1
    sheet.auto_filter.ref = f"A1:I{count}"

    summary = book.create_sheet("Sessions")
    summary.freeze_panes = "A2"
    for column, width in zip("ABCDEFGH", (25, 25, 24, 14, 14, 20, 23, 18)):
        summary.column_dimensions[column].width = width
    summary.append(SESSION_HEADERS)
    count = 1
    for start, last, preset, total, timeouts, best, average, accepted in sessions:
        summary.append([
            start, datetime.fromisoformat(last), label(summary, preset), total, timeouts,
            percentage(summary, best), percentage(summary, average, "0.0%"),
            percentage(summary, accepted, "0.0%"),
        ])
        count += 1
    summary.auto_filter.ref = f"A1:H{count}"
    temporary = path.with_suffix(".tmp.xlsx")
    try:
        book.save(temporary)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
