"""Streaming Excel import and atomic export. SQLite remains the source of truth."""

import os
from datetime import datetime, time, timedelta

from config import ENEMY_PORTRAITS_SIZE
from orbital.battle import Result

HEADERS = ("Attempt", "Detected at", "Enemy HP remaining", "Reading status", "Result",
           "Floor", "Session start", "Time remaining (s)")
PORTRAIT_HEADERS = HEADERS + ("Enemies at 0% player HP",)
SESSION_HEADERS = ("Session start", "Last attempt", "Attempts", "Timeouts",
                   "Best enemy HP", "Average enemy HP", "OCR accepted")

# Older reports included a team label. Keep accepting their original layouts.
LEGACY_HEADERS = HEADERS[:6] + ("Preset",) + HEADERS[6:]
LEGACY_SESSION_HEADERS = SESSION_HEADERS[:2] + ("Preset",) + SESSION_HEADERS[2:]
LEGACY_PORTRAIT_HEADERS = LEGACY_HEADERS + PORTRAIT_HEADERS[-1:]
DURATION_HEADERS = LEGACY_HEADERS[:-1] + ("Time remaining",)
REPORT_LAYOUTS = (HEADERS, PORTRAIT_HEADERS, LEGACY_HEADERS[:8], LEGACY_HEADERS,
                  LEGACY_PORTRAIT_HEADERS, DURATION_HEADERS)


def import_rows(path):
    """Yield validated legacy rows without keeping a workbook in memory."""
    from openpyxl import load_workbook

    book = load_workbook(path, read_only=True, data_only=True)
    try:
        if book.sheetnames not in (["Attempts"], ["Attempts", "Sessions"]):
            raise ValueError(f"Unexpected sheets in {path.name}. Keeping original.")
        if "Sessions" in book.sheetnames:
            session_headers = tuple(next(book["Sessions"].values, ()))
            if session_headers not in (SESSION_HEADERS, LEGACY_SESSION_HEADERS):
                raise ValueError(f"Unexpected session data in {path.name}. Keeping original.")
        rows = book["Attempts"].values
        headers = tuple(next(rows, ()))
        short_report = len(headers) in (3, 4, 5) and headers[:3] == HEADERS[:3]
        if not short_report and headers not in REPORT_LAYOUTS:
            raise ValueError(f"Unexpected headers in {path.name}. Keeping original.")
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
            metadata = dict(zip(headers[5:], row[5:]))
            floor = metadata.get("Floor")
            preset = metadata.get("Preset")
            start = metadata.get("Session start")
            if floor is not None and (type(floor) is not int or floor < 1):
                raise ValueError("Invalid floor")
            if preset is not None and not isinstance(preset, str):
                raise ValueError("Invalid preset")
            if start is not None:
                datetime.fromisoformat(start)
            seconds = None
            value = metadata.get("Time remaining (s)", metadata.get("Time remaining"))
            if value is not None:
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


def import_portraits(path):
    """Recover embedded JPEGs only when rebuilding a missing database from Excel."""
    from zipfile import ZipFile

    from openpyxl import load_workbook

    # Legacy workbooks keep the streaming import. Only a full load exposes images.
    with ZipFile(path) as archive:
        if not any(name.startswith("xl/drawings/") for name in archive.namelist()):
            return
    book = load_workbook(path, data_only=True)
    try:
        sheet = book["Attempts"]
        headers = tuple(next(sheet.values, ()))
        if headers not in (PORTRAIT_HEADERS, LEGACY_PORTRAIT_HEADERS):
            return
        portrait_col = len(headers) - 1
        last_row = sheet.max_row
        for image in sheet._images:
            marker = getattr(image.anchor, "_from", None)
            if marker is None or marker.col != portrait_col or not 1 <= marker.row < last_row:
                continue
            if image.format == "jpeg" and (image.width, image.height) == ENEMY_PORTRAITS_SIZE:
                yield sheet.cell(marker.row + 1, 1).value, image._data()
    finally:
        book.close()


def _portrait_image_type(read_portraits):
    from openpyxl.drawing.image import Image
    from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, TwoCellAnchor
    from openpyxl.utils.units import pixels_to_EMU

    class Portrait(Image):
        format = "jpeg"
        width, height = ENEMY_PORTRAITS_SIZE

        def __init__(self, number, row):
            self.number = number

            # Both corners inside the same cell, so filters and sorting move the image.
            def corner(x, y):
                return AnchorMarker(col=len(HEADERS), row=row,
                                    colOff=pixels_to_EMU(x), rowOff=pixels_to_EMU(y))

            self.anchor = TwoCellAnchor(editAs="twoCell", _from=corner(4, 4),
                                        to=corner(4 + self.width, 4 + self.height))

        def _data(self):
            # openpyxl requests each JPEG while writing the ZIP. Keep just IDs until then.
            return read_portraits(self.number)

    return Portrait


def export(path, rows, sessions, *, portrait_ids=(), read_portraits=None):
    from openpyxl import Workbook
    from openpyxl.cell import Cell, WriteOnlyCell
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.utils.units import pixels_to_points

    book = Workbook(write_only=True)
    sheet = book.create_sheet("Attempts")
    sheet.freeze_panes = "D2" if portrait_ids else "A2"
    headers = PORTRAIT_HEADERS if portrait_ids else HEADERS
    widths = (12, 23, 24, 18, 14, 10, 23, 23, 64) if portrait_ids else (14, 25, 26, 22, 18, 12, 25, 24)
    for column, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(column)].width = width
    if portrait_ids:
        portrait_image = _portrait_image_type(read_portraits)
        row_height = pixels_to_points(ENEMY_PORTRAITS_SIZE[1] + 8)
        centered = Alignment(vertical="center")
    sheet.append(headers)

    def percentage(target, value, fmt="0%"):
        cell = WriteOnlyCell(target, value=None if value is None else value / 100)
        cell.number_format = fmt
        return cell

    timeout_fill = PatternFill("solid", fgColor="FFFFE6AC")
    timeout_font = Font(bold=True, color="FF714000")
    count = 1
    for number, stamp, hp, result, floor, start, seconds in rows:
        date = WriteOnlyCell(sheet, value=datetime.fromisoformat(stamp))
        date.number_format = "yyyy-mm-dd hh:mm:ss"
        outcome = WriteOnlyCell(sheet, value=result)
        if result == Result.TIMEOUT:
            outcome.fill = timeout_fill
            outcome.font = timeout_font
        cells = [number, date, percentage(sheet, hp), "Unreadable" if hp is None else "Read",
                 outcome, floor, start, seconds]
        if portrait_ids:
            # Keep all data rows equally tall when the user sorts the report again.
            sheet.row_dimensions[count + 1].height = row_height
            for index, cell in enumerate(cells):
                if not isinstance(cell, Cell):
                    cell = cells[index] = WriteOnlyCell(sheet, value=cell)
                cell.alignment = centered
            if number in portrait_ids:
                sheet.add_image(portrait_image(number, count))
        sheet.append(cells)
        count += 1
    last_column = get_column_letter(len(headers))
    sheet.auto_filter.ref = f"A1:{last_column}{count}"

    summary = book.create_sheet("Sessions")
    summary.freeze_panes = "A2"
    for column, width in enumerate((25, 25, 14, 14, 20, 23, 18), 1):
        summary.column_dimensions[get_column_letter(column)].width = width
    summary.append(SESSION_HEADERS)
    count = 1
    for start, last, total, timeouts, best, average, accepted in sessions:
        summary.append([
            start, datetime.fromisoformat(last), total, timeouts,
            percentage(summary, best), percentage(summary, average, "0.0%"),
            percentage(summary, accepted, "0.0%"),
        ])
        count += 1
    summary.auto_filter.ref = f"A1:{get_column_letter(len(SESSION_HEADERS))}{count}"
    temporary = path.with_suffix(".tmp.xlsx")
    try:
        book.save(temporary)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
