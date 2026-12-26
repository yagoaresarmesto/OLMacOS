"""Streaming Excel import and atomic export. SQLite remains the source of truth."""

import os
from datetime import datetime

from orbital.battle import Result

HEADERS = ("Attempt", "Detected at", "Enemy HP remaining", "Reading status", "Result")


def import_rows(path):
    """Yield validated legacy rows without keeping a workbook in memory."""
    from openpyxl import load_workbook

    book = load_workbook(path, read_only=True, data_only=True)
    try:
        if book.sheetnames != ["Attempts"]:
            raise ValueError(f"Unexpected sheets in {path.name}. Keeping original.")
        rows = book["Attempts"].values
        headers = tuple(next(rows, ()))
        if headers[:3] != HEADERS[:3]:
            raise ValueError(f"Unexpected headers in {path.name}. Keeping original.")
        for row in rows:
            if not any(value is not None for value in row):
                continue
            number, timestamp, fraction = row[:3]
            if not isinstance(number, int) or not isinstance(timestamp, datetime):
                raise ValueError(f"Invalid attempt or date in {path.name}")
            hp = None if fraction is None else round(fraction * 100)
            result = Result.UNKNOWN
            if headers[:5] == HEADERS and len(row) >= 5 and row[4] in (Result.TIMEOUT, Result.DEFEAT):
                result = row[4]
            yield number, timestamp.isoformat(), hp, result
    finally:
        book.close()


def export(path, rows):
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Font, PatternFill

    book = Workbook(write_only=True)
    sheet = book.create_sheet("Attempts")
    sheet.freeze_panes = "A2"
    for column, width in zip("ABCDE", (14, 25, 26, 22, 18)):
        sheet.column_dimensions[column].width = width
    sheet.append(HEADERS)

    timeout_fill = PatternFill("solid", fgColor="FFFFE6AC")
    timeout_font = Font(bold=True, color="FF714000")
    count = 1
    for number, stamp, hp, result in rows:
        date = WriteOnlyCell(sheet, value=datetime.fromisoformat(stamp))
        date.number_format = "yyyy-mm-dd hh:mm:ss"
        percent = WriteOnlyCell(sheet, value=None if hp is None else hp / 100)
        percent.number_format = "0%"
        outcome = WriteOnlyCell(sheet, value=result)
        if result == Result.TIMEOUT:
            outcome.fill = timeout_fill
            outcome.font = timeout_font
        sheet.append([number, date, percent, "Unreadable" if hp is None else "Read", outcome])
        count += 1
    sheet.auto_filter.ref = f"A1:E{count}"
    temporary = path.with_suffix(".tmp.xlsx")
    try:
        book.save(temporary)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
