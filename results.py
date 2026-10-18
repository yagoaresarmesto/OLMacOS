import os

from openpyxl import Workbook, load_workbook

from config import RESULTS_FILE


class ResultsLogger:
    HEADERS = [
        "Attempt",
        "Detected at",
        "Enemy HP remaining",
        "Reading status",
    ]

    def __init__(self):
        if RESULTS_FILE.exists():
            self.workbook = load_workbook(RESULTS_FILE)
            self.sheet = self.workbook["Attempts"]
        else:
            self.workbook = Workbook()
            self.sheet = self.workbook.active
            self.sheet.title = "Attempts"

        # Remove the old screenshot column, preserving attempt data.
        if self.sheet.max_column > len(self.HEADERS):
            self.sheet.delete_cols(
                len(self.HEADERS) + 1,
                self.sheet.max_column - len(self.HEADERS),
            )

        for column, header in enumerate(self.HEADERS, start=1):
            self.sheet.cell(1, column, header)

        # Update the wording used by earlier versions.
        for row in range(2, self.sheet.max_row + 1):
            if self.sheet.cell(row, 4).value == "Check screenshot":
                self.sheet.cell(row, 4, "Unreadable")

        self.last_attempt = max(
            (
                row[0]
                for row in self.sheet.iter_rows(
                    min_row=2,
                    max_col=1,
                    values_only=True,
                )
                if isinstance(row[0], int)
            ),
            default=0,
        )

        self.sort_rows()
        self.format_sheet()
        self.save()

    def append(self, detected_at, percentage):
        self.last_attempt += 1

        self.sheet.append(
            [
                self.last_attempt,
                detected_at,
                percentage / 100 if percentage is not None else None,
                "Read" if percentage is not None else "Unreadable",
            ]
        )

        self.sort_rows()
        self.format_sheet()
        self.save()

        return self.last_attempt

    def sort_rows(self):
        rows = [
            row
            for row in self.sheet.iter_rows(
                min_row=2,
                max_col=len(self.HEADERS),
                values_only=True,
            )
            if any(value is not None for value in row)
        ]

        # Lowest HP first, unreadable results last.
        rows.sort(
            key=lambda row: (
                row[2] is None,
                row[2] if row[2] is not None else 0,
                row[0],
            )
        )

        if self.sheet.max_row > 1:
            self.sheet.delete_rows(2, self.sheet.max_row - 1)

        for row in rows:
            self.sheet.append(row)

    def format_sheet(self):
        self.sheet.freeze_panes = "A2"

        for column, width in {
            "A": 12,
            "B": 23,
            "C": 24,
            "D": 22,
        }.items():
            self.sheet.column_dimensions[column].width = width

        for row in range(2, self.sheet.max_row + 1):
            self.sheet.cell(row, 2).number_format = "yyyy-mm-dd hh:mm:ss"
            self.sheet.cell(row, 3).number_format = "0%"

        self.sheet.auto_filter.ref = f"A1:D{self.sheet.max_row}"

    def save(self):
        temporary = RESULTS_FILE.with_name("results.tmp.xlsx")
        self.workbook.save(temporary)
        os.replace(temporary, RESULTS_FILE)