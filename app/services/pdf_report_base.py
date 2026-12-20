"""Shared look and feel for the app's PDF reports (fonts, palette, page chrome)."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path

from fpdf import FPDF

from app import config

_FONT_DIR = Path(__file__).resolve().parent.parent / "fonts"
_LOGO = Path(__file__).resolve().parent.parent / "static" / "favicon.svg"
FONT = "PlexSans"

# Colours match the app's Slate Ledger palette.
INK = (20, 32, 44)
MUTED = (100, 114, 131)
LINE = (226, 231, 236)
HEAD_BG = (244, 246, 248)
SUCCESS = (20, 121, 79)
DANGER = (196, 53, 43)

# Tables
ROW_LINE_HEIGHT = 4.8
CELL_PADDING = (1.2, 1.5)  # vertical, horizontal

# Whitespace other than a plain space, and soft hyphens: left to fpdf2 to wrap.
_SPECIAL_BREAKS = re.compile(r"[^\S ]|[\u00ad\u200b]")


def utc_now_label() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def fmt_money(value: float) -> str:
    return f"{value:,.2f}".replace(",", " ")


def register_fonts(pdf: FPDF) -> None:
    """Add the app's fonts to a PDF as FONT (regular) and FONT "B" (semibold)."""
    pdf.add_font(FONT, "", str(_FONT_DIR / "IBMPlexSans-Regular.ttf"))
    pdf.add_font(FONT, "B", str(_FONT_DIR / "IBMPlexSans-SemiBold.ttf"))


class ReportPDF(FPDF):
    def __init__(self, title: str, generated: str) -> None:
        super().__init__(orientation="P", unit="mm", format="A4")
        self.report_title = title
        self.generated = generated
        register_fonts(self)
        self.set_margins(15, 15, 15)
        self.set_auto_page_break(auto=True, margin=18)
        self.set_title(title)
        self.set_creator(config.APP_NAME)

    def header(self) -> None:
        self.image(str(_LOGO), x=15, y=10.8, w=6.4, h=6.4)
        self.set_xy(23, 10.6)
        self.set_font(FONT, "B", 10)
        self.set_text_color(*INK)
        self.cell(80, 7, config.APP_NAME)
        self.set_font(FONT, "", 8)
        self.set_text_color(*MUTED)
        self.set_xy(105, 10.6)
        self.cell(90, 7, self.report_title, align="R")
        self.set_draw_color(*LINE)
        self.line(15, 19.5, 195, 19.5)
        self.set_y(24)

    def footer(self) -> None:
        self.set_y(-12)
        self.set_font(FONT, "", 7.5)
        self.set_text_color(*MUTED)
        self.cell(90, 5, f"Generated {self.generated}")
        self.cell(90, 5, f"Page {self.page_no()} of {{nb}}", align="R")

    # --- Building blocks ------------------------------------------------------
    def report_heading(self, title: str, subtitle: str) -> None:
        self.set_font(FONT, "B", 18)
        self.set_text_color(*INK)
        self.cell(0, 9, title, new_x="LMARGIN", new_y="NEXT")
        self.set_font(FONT, "", 10)
        self.set_text_color(*MUTED)
        self.multi_cell(0, 6, subtitle, align="L", new_x="LMARGIN", new_y="NEXT")
        self.ln(4)

    def summary_tiles(self, tiles: Sequence[tuple[str, str, tuple[int, int, int]]]) -> None:
        """Row of four bordered stat tiles: (label, value, value colour)."""
        tile_w, gap, top = 42, 4, self.get_y()
        for i, (label, value, color) in enumerate(tiles):
            x = 15 + i * (tile_w + gap)
            self.set_draw_color(*LINE)
            self.rect(x, top, tile_w, 16)
            self.set_xy(x + 3, top + 2)
            self.set_font(FONT, "", 7.5)
            self.set_text_color(*MUTED)
            self.cell(tile_w - 6, 4, label)
            self.set_xy(x + 3, top + 7)
            self.set_font(FONT, "B", 13)
            self.set_text_color(*color)
            self.cell(tile_w - 6, 7, value)
        self.set_y(top + 22)

    def section(self, title: str) -> None:
        self.set_font(FONT, "B", 11)
        self.set_text_color(*INK)
        self.cell(0, 7, title, new_x="LMARGIN", new_y="NEXT")
        self.ln(1)

    def note(self, text: str) -> None:
        self.set_font(FONT, "", 7.5)
        self.set_text_color(*MUTED)
        self.multi_cell(0, 4, text, new_x="LMARGIN", new_y="NEXT")

    def empty_state(self, text: str) -> None:
        self.set_font(FONT, "", 9)
        self.set_text_color(*MUTED)
        self.cell(0, 6, text, new_x="LMARGIN", new_y="NEXT")

    def table_text_style(self) -> None:
        self.set_font(FONT, "", 8.5)
        self.set_text_color(*INK)
        self.set_draw_color(*LINE)

    def text_table(
        self,
        *,
        col_widths: Sequence[float],
        aligns: Sequence[str],
        headings: Sequence[str],
        rows: Iterable[Sequence[str]],
        total: Mapping[int, str],
        muted_columns: Sequence[int] = (),
    ) -> None:
        """Table of plain text with any number of rows, and a total row at the end.

        Looks like ``FPDF.table()`` with horizontal lines, but is many times faster:
        that one lays out every cell twice, character by character, which takes
        over half a minute for a register of 10 000 assets. ``aligns`` are "LEFT" or
        "RIGHT"; ``total`` maps column numbers to the values of the total row.
        """
        pad_x = CELL_PADDING[1]
        scale = self.epw / sum(col_widths)
        widths = [width * scale for width in col_widths]
        lefts = [self.l_margin + sum(widths[:i]) for i in range(len(widths))]
        right = self.l_margin + self.epw
        char_widths: dict[str, dict[str, float]] = {"": {}, "B": {}}

        def width_of(char: str) -> float:
            cache = char_widths[self.font_style]
            if char not in cache:
                cache[char] = self.get_string_width(char)
            return cache[char]

        def draw_row(cells: Sequence[list[str]], *, filled: bool = False, label: str = "") -> None:
            """``label`` is for the total row: it may run across the empty cells next to it."""
            height = _row_height(cells)
            top = self.get_y()
            if filled:
                self.set_fill_color(*HEAD_BG)
                self.rect(self.l_margin, top, self.epw, height, style="F")
            # The total row redraws the line above it, which its background half covers.
            line_y = top if label else top + height
            self.line(self.l_margin, line_y, right, line_y)

            def first_baseline(line_count: int) -> float:
                """Centred vertically, with the baseline where FPDF.cell() puts it."""
                return top + (height - (line_count - 1) * ROW_LINE_HEIGHT) / 2 + 0.3 * self.font_size

            if label:
                self.text(self.l_margin + pad_x, first_baseline(1), label)
            for column, lines in enumerate(cells):
                if column in muted_columns and not filled:
                    self.set_text_color(*MUTED)
                y = first_baseline(len(lines))
                for text in lines:
                    if aligns[column] == "RIGHT":
                        x = lefts[column] + widths[column] - pad_x - sum(map(width_of, text))
                    else:
                        x = lefts[column] + pad_x
                    self.text(x, y, text)
                    y += ROW_LINE_HEIGHT
                if column in muted_columns and not filled:
                    self.set_text_color(*INK)
            self.set_y(top + height)

        def wrap_row(texts: Sequence[str]) -> list[list[str]]:
            return [
                self._wrap(text, widths[column] - 2 * pad_x, width_of) if text else []
                for column, text in enumerate(texts)
            ]

        self.table_text_style()
        self.set_font(style="B")
        head = wrap_row(headings)

        def draw_head() -> None:
            self.set_font(style="B")
            self.set_text_color(*MUTED)
            draw_row(head, filled=True)
            self.set_font(style="")
            self.set_text_color(*INK)

        def break_page_for(height: float) -> None:
            if self.will_page_break(height):
                self.add_page(same=True)
                draw_head()

        self.set_font(style="")
        started = False
        for texts in rows:
            cells = wrap_row(texts)
            if started:
                break_page_for(_row_height(cells))
            else:
                # Never leave the headings alone at the bottom of a page.
                if self.will_page_break(_row_height(head) + _row_height(cells)):
                    self.add_page(same=True)
                draw_head()
                started = True
            draw_row(cells)
        if not started:
            draw_head()

        self.set_font(style="B")
        cells = wrap_row([total.get(column, "") for column in range(len(widths))])
        break_page_for(_row_height(cells))
        self.set_font(style="B")
        draw_row(cells, filled=True, label="Total")
        self.set_font(style="")

    def _wrap(self, text: str, max_width: float, width_of: Callable[[str], float]) -> list[str]:
        """Split text into lines the way ``FPDF.multi_cell()`` does."""
        text = self.normalize_text(text)
        if _SPECIAL_BREAKS.search(text):
            margins = 2 * self.c_margin
            return self.multi_cell(max_width + margins, text=text, align="L", dry_run=True, output="LINES")
        lines = []
        start = 0
        while start < len(text):
            width = 0.0
            end = start
            while end < len(text):
                width += width_of(text[end])
                if width > max_width + 1e-6 and end > start:
                    break
                end += 1
            if end == len(text):
                lines.append(text[start:])
                break
            # Break at the last space that fits, or inside a word that is too long.
            space = text.rfind(" ", start, end + 1)
            if space >= 0:
                end = space
            lines.append(text[start:end])
            start = end + 1 if space >= 0 else end
        return lines


def _row_height(cells: Sequence[list[str]]) -> float:
    return max(1, *map(len, cells)) * ROW_LINE_HEIGHT + 2 * CELL_PADDING[0]
