"""Native PDF vertical whitespace compaction.

The engine never rebuilds text. It selects vertical bands from the source
pages, removes paint operations which do not belong to each band, and places
the remaining native PDF objects at a new vertical position.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import ClassVar

import fitz
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    ContentStream,
    DecodedStreamObject,
    NameObject,
    TextStringObject,
)

from pdfclean.config import CONFIG, AppConfig
from pdfclean.detector.title import TitleDetector
from pdfclean.pdf.document import PDFDocument
from pdfclean.pdf.extractor import TextExtractor
from pdfclean.pdf.text_block import TextBlock
from pdfclean.space.native_text import (
    FontWidths,
    GlyphFilterError,
    TextState,
    code_count,
    filter_glyphs,
)
from pdfclean.space.reflow import Line, ReflowPlan, Run, Word, group_lines, plan_reflow
from pdfclean.validator.pdf_validator import PDFValidator


@dataclass(slots=True)
class SpaceBand:
    """Non-overlapping vertical band from one source page."""

    source_page: int
    y0: float
    y1: float

    @property
    def height(self) -> float:
        return self.y1 - self.y0


@dataclass(slots=True)
class OutputBand:
    """A source band positioned on an output page.

    A band spans the page width. A run of words moved by a re-wrapped
    paragraph is limited to ``source_x0``-``source_x1`` and placed at
    ``target_x0``.
    """

    source_page: int
    source_y0: float
    source_y1: float
    target_y0: float
    target_y1: float
    source_x0: float = 0.0
    source_x1: float | None = None
    target_x0: float = 0.0

    @property
    def height(self) -> float:
        return self.source_y1 - self.source_y0


class SpaceEngine:
    """Compact vertical whitespace without reconstructing PDF text."""

    TOP_MARGIN = 48.0
    BOTTOM_MARGIN = 48.0

    # Normal leading in the sample is about 5 pt. Paragraph boundaries are
    # about 10 pt. This keeps lines together while long pages can flow at
    # genuine paragraph boundaries.
    BAND_MERGE_GAP = 7.0
    CONTENT_PADDING = 1.0
    BLOCK_SPACING = 0.0

    # A frame is a visible outline drawn without fill, tall enough to hold
    # text and at least half as wide as the page: boxed notes, not table
    # cells, rules or bullets.
    FRAME_MIN_HEIGHT = 20.0
    FRAME_MIN_WIDTH_RATIO = 0.5

    # One blank line is the most frequent body font size with single
    # line spacing.
    LINE_HEIGHT_RATIO = 1.2
    DEFAULT_LINE_HEIGHT = 12.0

    _PAINT_OPERATORS: ClassVar[set[bytes]] = {
        b"Tj",
        b"TJ",
        b"'",
        b'"',
        b"f",
        b"F",
        b"f*",
        b"S",
        b"s",
        b"B",
        b"B*",
        b"b",
        b"b*",
        b"Do",
        b"sh",
        b"INLINE IMAGE",
    }
    _PATH_PAINT_OPERATORS: ClassVar[set[bytes]] = {
        b"f",
        b"F",
        b"f*",
        b"S",
        b"s",
        b"B",
        b"B*",
        b"b",
        b"b*",
    }
    _FILL_STROKE_OPERATORS: ClassVar[set[bytes]] = {b"B", b"B*", b"b", b"b*"}
    _TEXT_OPERATORS: ClassVar[set[bytes]] = {b"Tj", b"TJ", b"'", b'"'}

    # A paragraph continuing on the next page is re-wrapped only when both
    # sides are body text: within this many points of the body font size.
    REFLOW_FONT_TOLERANCE = 1.0

    # Child process of _save_compact: draft path, then output path.
    _COMPACT_SAVE = (
        "import sys, fitz\n"
        "with fitz.open(sys.argv[1]) as document:\n"
        "    document.save(sys.argv[2], garbage=4, deflate=True)\n"
    )

    def __init__(self, config: AppConfig = CONFIG) -> None:
        self._pages_created = 0
        self._blocks_moved = 0
        self._lines_after_frame = max(0.0, float(config.space_lines_after_frame))
        self._lines_before_title = max(0.0, float(config.space_lines_before_title))
        self._max_blank_lines = max(0.0, float(config.space_max_blank_lines))
        self._line_height = self.DEFAULT_LINE_HEIGHT
        # Usual gap between two lines of a paragraph, measured on the source.
        self._line_gap = 0.0
        # Vertical extent of the frames of each source page.
        self._frames: dict[int, list[tuple[float, float]]] = {}
        # Vertical extent of the images and drawings of each source page.
        self._graphics: dict[int, list[tuple[float, float]]] = {}
        # Re-wrapped paragraphs, by the source page they continue on.
        self._reflows: dict[int, ReflowPlan] = {}
        self._glyph_traces: dict[int, dict[int, list]] = {}
        self._font_widths: dict[tuple[int, str], FontWidths] = {}

    @property
    def pages_created(self) -> int:
        return self._pages_created

    @property
    def blocks_moved(self) -> int:
        return self._blocks_moved

    def apply(
        self,
        document: PDFDocument,
        output_path: str | Path,
        *,
        progress: Callable[[int | None], None] | None = None,
    ) -> None:
        """Create a compact PDF.

        Report 1-based source page numbers and None before saving.
        """

        if document.document is None:
            raise RuntimeError("PDF is not open.")

        source = document.document
        blocks = TextExtractor.extract(source)
        headers, footers, page_numbers = PDFValidator().validate(document)
        usable_blocks = [
            block
            for block in blocks
            if not self._is_in_excluded_region(block, headers, footers, page_numbers)
        ]

        titles = TitleDetector(usable_blocks).detect()
        self._line_height = self._body_line_height(usable_blocks)
        page_bands = self._build_page_bands(source, usable_blocks)
        self._reflows = self._plan_reflows(
            source,
            PdfReader(str(document.path)),
            page_bands,
            titles,
            usable_blocks,
        )
        output_bands = self._build_output_flow(source, page_bands, titles)

        self._write_output(
            source=source,
            source_path=document.path,
            pages=output_bands,
            output_path=output_path,
            progress=progress,
        )

    def _build_page_bands(
        self,
        document: fitz.Document,
        blocks: list[TextBlock],
    ) -> list[list[SpaceBand]]:
        """Build bands from text, images and meaningful vector graphics."""

        page_blocks: dict[int, list[TextBlock]] = {}
        for block in blocks:
            if (
                block.is_text
                and not block.is_empty
                and block.width > 0
                and block.height > 0
            ):
                page_blocks.setdefault(block.page, []).append(block)

        result: list[list[SpaceBand]] = []
        self._frames = {}
        self._graphics = {}
        text_pages: list[list[tuple[float, float]]] = []
        for page_number in range(document.page_count):
            page = document[page_number]
            intervals: list[tuple[float, float]] = []
            frames: list[tuple[float, float]] = []

            for block in page_blocks.get(page_number, []):
                intervals.append((block.y0, block.y1))
            text_pages.append(list(intervals))
            text_count = len(intervals)

            # Images are content, not whitespace.
            for image in page.get_image_info(xrefs=True):
                bbox = image.get("bbox")
                if bbox:
                    rect = fitz.Rect(bbox)
                    if not rect.is_empty:
                        intervals.append((rect.y0, rect.y1))

            # Keep coloured/grey panels, rules, bullets and vector artwork.
            # Pure white rectangles are layout canvases, not content bands.
            for drawing in page.get_drawings():
                rect_value = drawing.get("rect")
                if rect_value is None:
                    continue
                rect = fitz.Rect(rect_value)
                if rect.is_empty or not self._drawing_is_visible(drawing):
                    continue
                intervals.append((rect.y0, rect.y1))
                if self._is_frame(drawing, rect, page.rect.width):
                    frames.append((rect.y0, rect.y1))

            if frames:
                self._frames[page_number] = frames
            if len(intervals) > text_count:
                self._graphics[page_number] = intervals[text_count:]
            result.append(
                self._make_bands(
                    page_number,
                    page.rect.height,
                    intervals,
                )
            )

        self._line_gap = self._most_frequent_line_gap(text_pages)
        return result

    def _most_frequent_line_gap(
        self,
        text_pages: list[list[tuple[float, float]]],
    ) -> float:
        """Return the usual gap between two lines of the same paragraph.

        Only gaps small enough to keep two lines in one band are counted;
        lines side by side overlap and give no gap. 0 when none is found.
        """

        gaps: dict[float, int] = {}
        for intervals in text_pages:
            lowest: float | None = None
            for y0, y1 in sorted(intervals):
                if lowest is not None and 0.0 < y0 - lowest <= self.BAND_MERGE_GAP:
                    gap = round((y0 - lowest) * 2) / 2
                    gaps[gap] = gaps.get(gap, 0) + 1
                lowest = y1 if lowest is None else max(lowest, y1)

        if not gaps:
            return 0.0
        return max(gaps, key=lambda value: (gaps[value], -value))

    def _drawing_is_visible(self, drawing: dict) -> bool:
        """Return True for non-white filled or stroked vector content."""

        for key in ("fill", "color"):
            colour = drawing.get(key)
            if colour is None:
                continue
            if any(float(component) < 0.98 for component in colour):
                return True
        return False

    def _is_frame(self, drawing: dict, rect: fitz.Rect, page_width: float) -> bool:
        """Return True for a boxed note: a visible outline without fill."""

        colour = drawing.get("color")
        return (
            drawing.get("fill") is None
            and colour is not None
            and any(float(component) < 0.98 for component in colour)
            and rect.height >= self.FRAME_MIN_HEIGHT
            and rect.width >= page_width * self.FRAME_MIN_WIDTH_RATIO
        )

    def _body_line_height(self, blocks: list[TextBlock]) -> float:
        """Return the height of one line of body text.

        Body text is the font size carrying the most characters: code
        listings have many short lines in a smaller size.
        """

        chars_by_size: dict[float, int] = {}
        for block in blocks:
            if not block.is_text or block.is_empty or block.font_size <= 0:
                continue
            size = round(block.font_size * 2) / 2
            chars_by_size[size] = chars_by_size.get(size, 0) + len(block.text.strip())

        if not chars_by_size:
            return self.DEFAULT_LINE_HEIGHT
        size = max(chars_by_size, key=lambda value: (chars_by_size[value], -value))
        return size * self.LINE_HEIGHT_RATIO

    def _make_bands(
        self,
        page_number: int,
        page_height: float,
        intervals: list[tuple[float, float]],
    ) -> list[SpaceBand]:
        """Merge overlapping or visually connected content intervals."""

        padded: list[tuple[float, float]] = []
        for raw_y0, raw_y1 in intervals:
            y0 = max(0.0, raw_y0 - self.CONTENT_PADDING)
            y1 = min(page_height, raw_y1 + self.CONTENT_PADDING)
            if y1 > y0:
                padded.append((y0, y1))

        if not padded:
            return []

        padded.sort()
        merged: list[list[float]] = []
        for y0, y1 in padded:
            if not merged or y0 - merged[-1][1] > self.BAND_MERGE_GAP:
                merged.append([y0, y1])
            else:
                merged[-1][1] = max(merged[-1][1], y1)

        return [SpaceBand(page_number, y0, y1) for y0, y1 in merged if y1 > y0]

    def _plan_reflows(
        self,
        document: fitz.Document,
        reader: PdfReader,
        pages: list[list[SpaceBand]],
        titles,
        blocks: list[TextBlock],
    ) -> dict[int, ReflowPlan]:
        """Find the paragraphs to re-wrap across a source page break.

        The last line of a page must be body text with room left, the next
        page must go on with body text starting in lower case, with no title,
        image or drawing. Each moved run is checked: its strip must show
        exactly its words, at their place.
        """

        self._glyph_traces = {}
        self._font_widths = {}
        body_size = self._line_height / self.LINE_HEIGHT_RATIO
        plans: dict[int, ReflowPlan] = {}

        for page_number in range(len(pages) - 1):
            next_page = page_number + 1
            if not pages[page_number] or not pages[next_page]:
                continue
            above = pages[page_number][-1]
            below = pages[next_page][0]
            if self._has_graphics(next_page, below.y0, below.y1):
                continue
            if any(
                self._title_is_in_band(title, below)
                for title in titles
                if title.page == next_page
            ):
                continue
            if not self._is_body_text(blocks, next_page, below.y0, below.y1, body_size):
                continue

            below_lines = self._band_lines(document[next_page], below)
            above_lines = self._band_lines(document[page_number], above)
            if not below_lines or not above_lines:
                continue
            short_line = above_lines[-1]
            if not below_lines[0].words[0].text[:1].islower():
                continue
            if self._has_graphics(page_number, short_line.y0, short_line.y1):
                continue
            if not self._is_body_text(
                blocks, page_number, short_line.y0, short_line.y1, body_size
            ):
                continue

            right = max(
                (
                    block.x1
                    for block in blocks
                    if block.page in (page_number, next_page)
                    and block.is_text
                    and abs(block.font_size - body_size) <= self.REFLOW_FONT_TOLERANCE
                ),
                default=0.0,
            )
            plan = plan_reflow(short_line, below_lines, right)
            if plan is None:
                continue
            if self._runs_are_exact(reader, document[next_page], next_page, plan):
                plans[next_page] = plan

        return plans

    def _band_lines(self, page: fitz.Page, band: SpaceBand) -> list[Line]:
        words = [
            Word(x0, y0, x1, y1, text)
            for x0, y0, x1, y1, text, *_ in page.get_text("words")
            if band.y0 <= (y0 + y1) / 2 <= band.y1
        ]
        return group_lines(words)

    def _has_graphics(self, page_number: int, y0: float, y1: float) -> bool:
        return any(
            graphic_y1 >= y0 and graphic_y0 <= y1
            for graphic_y0, graphic_y1 in self._graphics.get(page_number, [])
        )

    def _is_body_text(
        self,
        blocks: list[TextBlock],
        page_number: int,
        y0: float,
        y1: float,
        body_size: float,
    ) -> bool:
        found = False
        for block in blocks:
            if block.page != page_number or not block.is_text or block.is_empty:
                continue
            if block.y1 < y0 or block.y0 > y1:
                continue
            if abs(block.font_size - body_size) > self.REFLOW_FONT_TOLERANCE:
                return False
            found = True
        return found

    def _run_piece(
        self,
        page_number: int,
        plan: ReflowPlan,
        run: Run,
        target_baseline: float,
    ) -> OutputBand:
        """Place one run so that its baseline lands on ``target_baseline``."""

        line = plan.lines[run.source_line]
        half_gap = plan.word_gap / 2
        y0 = line.y0 - self.CONTENT_PADDING
        y1 = line.y1 + self.CONTENT_PADDING
        top = target_baseline - (line.baseline - y0)
        return OutputBand(
            source_page=page_number,
            source_y0=y0,
            source_y1=y1,
            target_y0=top,
            target_y1=top + (y1 - y0),
            source_x0=run.x0 - half_gap,
            source_x1=run.x1 + half_gap,
            target_x0=run.x0 - half_gap + run.dx,
        )

    def _runs_are_exact(
        self,
        reader: PdfReader,
        source_page: fitz.Page,
        page_number: int,
        plan: ReflowPlan,
    ) -> bool:
        """Return True when every run strip shows exactly its own words."""

        for run in plan.runs:
            piece = self._run_piece(page_number, plan, run, 0.0)
            try:
                strip = self._make_native_strip(reader, source_page, piece)
            except (GlyphFilterError, RuntimeError):
                return False
            try:
                shown = sorted(strip[0].get_text("words"), key=lambda word: word[0])
            finally:
                strip.close()
            if [word[4] for word in shown] != [word.text for word in run.words]:
                return False
            if any(
                abs(word[0] - expected.x0) > 0.3
                for word, expected in zip(shown, run.words)
            ):
                return False
        return True

    def _build_output_flow(
        self,
        document: fitz.Document,
        pages: list[list[SpaceBand]],
        titles,
    ) -> list[list[OutputBand]]:
        """Calculate target pages and vertical positions for all bands."""

        if document.page_count == 0:
            return []

        page_height = document[0].rect.height
        output_pages: list[list[OutputBand]] = []
        current_page: list[OutputBand] = []
        cursor = self.TOP_MARGIN
        title_space = self._lines_before_title * self._line_height
        frame_space = self._lines_after_frame * self._line_height
        max_gap = self._max_blank_lines * self._line_height
        # Blank space requested below the previous band (frame).
        space_after_previous = 0.0
        previous_band: SpaceBand | None = None
        # Placement of the previous band when it was copied whole.
        previous_output: OutputBand | None = None

        for source_page, bands in enumerate(pages):
            page_titles = [title for title in titles if title.page == source_page]
            page_frames = self._frames.get(source_page, [])

            for band in bands:
                if band.height <= 0:
                    continue

                plan = self._reflows.get(source_page) if band is bands[0] else None
                if (
                    plan is not None
                    and current_page
                    and previous_output is not None
                    and previous_band is not None
                    and previous_band.source_page == source_page - 1
                ):
                    cursor, current_page = self._place_reflow(
                        plan,
                        band,
                        previous_band,
                        previous_output,
                        cursor,
                        current_page,
                        output_pages,
                        page_height,
                        max_gap,
                    )
                    space_after_previous = 0.0
                    previous_band = band
                    previous_output = None
                    continue

                band_titles = [
                    title for title in page_titles if self._title_is_in_band(title, band)
                ]
                force_new_page = any(
                    self._title_requires_new_page(title, source_page)
                    for title in band_titles
                )

                if force_new_page and current_page:
                    output_pages.append(current_page)
                    current_page = []
                    cursor = self.TOP_MARGIN

                # The normal spacing of a source page is kept, up to the
                # maximum: only large empty areas shrink. Across source pages
                # the text usually continues: the usual gap between two lines
                # joins them. The space below a frame and above a title are
                # minimums and do not add up. None at the top of an output
                # page.
                space = 0.0
                if current_page:
                    if (
                        previous_band is not None
                        and previous_band.source_page == band.source_page
                    ):
                        space = min(max(0.0, band.y0 - previous_band.y1), max_gap)
                    else:
                        space = max(0.0, self._line_gap - 2 * self.CONTENT_PADDING)
                    space = max(
                        space,
                        space_after_previous,
                        title_space if band_titles else 0.0,
                    )

                if cursor + space + band.height > page_height - self.BOTTOM_MARGIN:
                    if current_page:
                        output_pages.append(current_page)
                    current_page = []
                    cursor = self.TOP_MARGIN
                    space = 0.0

                cursor += space

                output_band = OutputBand(
                    source_page=band.source_page,
                    source_y0=band.y0,
                    source_y1=band.y1,
                    target_y0=cursor,
                    target_y1=cursor + band.height,
                )
                current_page.append(output_band)

                if abs(band.y0 - cursor) > 1.0:
                    self._blocks_moved += 1
                cursor = output_band.target_y1 + self.BLOCK_SPACING
                # The band ends below the frame, or below a text line
                # overflowing the frame, whichever is lower.
                space_after_previous = (
                    frame_space
                    if any(
                        frame_y1 >= band.y0 and frame_y0 <= band.y1
                        for frame_y0, frame_y1 in page_frames
                    )
                    else 0.0
                )
                previous_band = band
                previous_output = output_band

        if current_page:
            output_pages.append(current_page)
        return output_pages

    def _place_reflow(
        self,
        plan: ReflowPlan,
        band: SpaceBand,
        previous_band: SpaceBand,
        previous_output: OutputBand,
        cursor: float,
        current_page: list[OutputBand],
        output_pages: list[list[OutputBand]],
        page_height: float,
        max_gap: float,
    ) -> tuple[float, list[OutputBand]]:
        """Place a paragraph re-wrapped across a source page break.

        Runs of target line 0 complete the short line, already placed with
        ``previous_output``. The other target lines take the places of the
        first lines of ``band``; the lines after the paragraph follow, moved
        up by the lines saved. Return the new cursor and current page.
        """

        page_number = band.source_page
        short_baseline = previous_output.target_y0 + (
            plan.short_line.baseline - previous_band.y0
        )
        for run in plan.runs:
            if run.target_line == 0:
                current_page.append(
                    self._run_piece(page_number, plan, run, short_baseline)
                )

        # Pieces of the rest of the band, relative to band.y0 before the
        # lines saved are removed.
        pieces: list[tuple[Run | None, float]] = []
        for run in plan.runs:
            if run.target_line > 0:
                slot = plan.lines[run.target_line - 1]
                pieces.append((run, slot.baseline - band.y0))

        rest_y0: float | None = None
        rest_offset = 0.0
        if plan.rest:
            rest_y0 = plan.rest[0].y0 - self.CONTENT_PADDING
            end_line = plan.lines[plan.paragraph_end]
            if plan.used_lines:
                saved = end_line.baseline - plan.lines[plan.used_lines - 1].baseline
            else:
                saved = rest_y0 - band.y0
            rest_offset = (rest_y0 - band.y0) - saved

        if not pieces and rest_y0 is None:
            # The whole paragraph moved up into the short line.
            self._blocks_moved += 1
            return cursor, current_page

        # Unit height, measured from band.y0.
        bottoms = [
            plan.lines[run.target_line - 1].y1 + self.CONTENT_PADDING - band.y0
            for run, _ in pieces
            if run is not None
        ]
        if rest_y0 is not None:
            bottoms.append(rest_offset + (band.y1 - rest_y0))
        height = max(bottoms)

        if plan.used_lines:
            space = max(0.0, self._line_gap - 2 * self.CONTENT_PADDING)
        else:
            end_line = plan.lines[plan.paragraph_end]
            space = min(
                max(0.0, (rest_y0 or band.y0) - (end_line.y1 + self.CONTENT_PADDING)),
                max_gap,
            )

        if cursor + space + height > page_height - self.BOTTOM_MARGIN:
            output_pages.append(current_page)
            current_page = []
            cursor = self.TOP_MARGIN
            space = 0.0
        top = cursor + space

        for run, baseline in pieces:
            current_page.append(self._run_piece(page_number, plan, run, top + baseline))
        if rest_y0 is not None:
            current_page.append(
                OutputBand(
                    source_page=page_number,
                    source_y0=rest_y0,
                    source_y1=band.y1,
                    target_y0=top + rest_offset,
                    target_y1=top + rest_offset + (band.y1 - rest_y0),
                )
            )

        self._blocks_moved += 1
        return top + height + self.BLOCK_SPACING, current_page

    def _title_is_in_band(self, title, band: SpaceBand) -> bool:
        try:
            title_y0 = title.block.y0
            title_y1 = title.block.y1
        except AttributeError:
            return False
        return title_y1 >= band.y0 and title_y0 <= band.y1

    def _title_requires_new_page(self, title, source_page: int) -> bool:
        """Start later level-1 chapters on a fresh output page."""

        return getattr(title, "level", 0) == 1 and source_page != 0

    def _write_output(
        self,
        source: fitz.Document,
        source_path: str | Path,
        pages: list[list[OutputBand]],
        output_path: str | Path,
        *,
        progress: Callable[[int | None], None] | None = None,
    ) -> None:
        """Copy filtered native strips into their calculated positions."""

        reader = PdfReader(str(source_path))
        output = fitz.open()
        current_page = None

        try:
            for page_bands in pages:
                if not page_bands:
                    continue

                reference_page = source[page_bands[0].source_page]
                target_page = output.new_page(
                    width=reference_page.rect.width,
                    height=reference_page.rect.height,
                )

                for band in page_bands:
                    page_number = band.source_page + 1
                    if progress is not None and page_number != current_page:
                        progress(page_number)
                        current_page = page_number
                    source_page = source[band.source_page]
                    strip = self._make_native_strip(reader, source_page, band)
                    try:
                        source_x1 = (
                            source_page.rect.width
                            if band.source_x1 is None
                            else band.source_x1
                        )
                        clip = fitz.Rect(
                            band.source_x0,
                            band.source_y0,
                            source_x1,
                            band.source_y1,
                        )
                        target_rect = fitz.Rect(
                            band.target_x0,
                            band.target_y0,
                            band.target_x0 + (source_x1 - band.source_x0),
                            band.target_y1,
                        )
                        target_page.show_pdf_page(
                            target_rect,
                            strip,
                            0,
                            clip=clip,
                            keep_proportion=False,
                            overlay=True,
                        )
                    finally:
                        strip.close()

            self._pages_created = len(output)
            if progress is not None:
                progress(None)
            self._save_compact(output, output_path)
        finally:
            output.close()

    def _save_compact(self, output: fitz.Document, output_path: str | Path) -> None:
        """Save with full garbage collection in a child process.

        PyMuPDF keeps the interpreter busy during a save, so the elapsed time
        could not be refreshed meanwhile. A draft is written quickly with light
        garbage collection; a child process rewrites it compactly while this
        process keeps the display alive.
        """

        target = Path(output_path)
        handle, draft_name = tempfile.mkstemp(
            prefix=f".{target.stem}_",
            suffix=".pdf",
            dir=target.parent,
        )
        os.close(handle)
        draft = Path(draft_name)
        try:
            output.save(draft, garbage=1)
            # Rewriting clipped form streams can displace text inside the strips.
            completed = subprocess.run(
                [sys.executable, "-c", self._COMPACT_SAVE, str(draft), str(target)],
                check=False,
            )
            if completed.returncode != 0:
                raise RuntimeError("Unable to save the compact PDF.")
        finally:
            draft.unlink(missing_ok=True)

    def _make_native_strip(
        self,
        reader: PdfReader,
        source_page: fitz.Page,
        band: OutputBand,
    ) -> fitz.Document:
        """Return one page containing only native paint ops in ``band``.

        Clipping a complete source page is insufficient: extractors may still
        expose the invisible text outside the clip. Unrelated paint operations
        are removed from a cloned stream. Retained text, font programs,
        drawings and images are not reconstructed.
        """

        page_object = reader.pages[band.source_page]
        content = ContentStream(page_object.get_contents(), reader)
        bbox_log = source_page.get_bboxlog()

        filtered_operations = []
        paint_index = 0

        # A run of words also keeps only its own glyphs within the line.
        partial = band.source_x1 is not None
        glyphs = self._glyph_trace(source_page) if partial else {}
        state = TextState()
        saved_states: list[TextState] = []

        for operands, operator in content.operations:
            if partial:
                state = self._track_text_state(operands, operator, state, saved_states)
            if operator not in self._PAINT_OPERATORS:
                filtered_operations.append((operands, operator))
                continue

            # A text array may only advance the text position, with no glyphs.
            if operator == b"TJ" and not any(
                isinstance(item, (str, bytes)) and item for item in operands[0]
            ):
                filtered_operations.append((operands, operator))
                continue
            if operator in {b"Tj", b"'", b'"'} and not operands[-1]:
                filtered_operations.append((operands, operator))
                continue

            geometry_count = 2 if operator in self._FILL_STROKE_OPERATORS else 1
            end_index = paint_index + geometry_count
            if end_index > len(bbox_log):
                raise RuntimeError(
                    "Unable to map PDF paint operations to their geometry."
                )

            # A glyph without an outline can still have an extractable character.
            rect = fitz.Rect(bbox_log[paint_index][1])
            if geometry_count == 2:
                rect |= fitz.Rect(bbox_log[paint_index + 1][1])
            index = paint_index
            paint_index = end_index
            keep = (
                rect.x1 >= 0.0
                and rect.x0 <= source_page.rect.width
                and rect.y1 >= band.source_y0
                and rect.y0 <= band.source_y1
            )

            if keep and partial:
                if operator in self._TEXT_OPERATORS:
                    filtered_operations.append(
                        self._clip_text_operation(
                            operands,
                            operator,
                            rect,
                            glyphs.get(index),
                            band,
                            page_object,
                            state,
                        )
                    )
                    continue
                # Only drawings inside the run, such as an underline, move
                # with it: page backgrounds would paint over the line.
                keep = (
                    rect.x0 >= band.source_x0 - 0.5
                    and rect.x1 <= band.source_x1 + 0.5
                )

            if keep:
                filtered_operations.append((operands, operator))
            else:
                replacement = self._empty_paint_operation(operands, operator)
                if replacement is not None:
                    filtered_operations.append(replacement)

        if paint_index != len(bbox_log):
            raise RuntimeError(
                "Unable to map all PDF graphical objects to their geometry."
            )

        content.operations = filtered_operations
        stream = DecodedStreamObject()
        stream.set_data(content.get_data())

        writer = PdfWriter()
        writer.add_page(page_object)
        writer.pages[0][NameObject("/Contents")] = writer._add_object(stream)

        buffer = BytesIO()
        writer.write(buffer)
        return fitz.open(stream=buffer.getvalue(), filetype="pdf")

    def _glyph_trace(self, source_page: fitz.Page) -> dict[int, list]:
        """Return the glyphs of each text paint operation of the page."""

        page_number = source_page.number
        if page_number not in self._glyph_traces:
            glyphs: dict[int, list] = {}
            for span in source_page.get_texttrace():
                glyphs.setdefault(span["seqno"], []).extend(span["chars"])
            self._glyph_traces[page_number] = glyphs
        return self._glyph_traces[page_number]

    @staticmethod
    def _track_text_state(
        operands,
        operator: bytes,
        state: TextState,
        saved_states: list[TextState],
    ) -> TextState:
        if operator == b"q":
            saved_states.append(state.copy())
        elif operator == b"Q" and saved_states:
            return saved_states.pop()
        elif operator == b"Tf" and len(operands) == 2:
            state.font = str(operands[0])
            state.size = float(operands[1])
        elif operator == b"Tc" and operands:
            state.char_spacing = float(operands[0])
        elif operator == b"Tw" and operands:
            state.word_spacing = float(operands[0])
        elif operator == b'"' and len(operands) == 3:
            state.word_spacing = float(operands[0])
            state.char_spacing = float(operands[1])
        return state

    def _clip_text_operation(
        self,
        operands,
        operator: bytes,
        rect: fitz.Rect,
        glyphs: list | None,
        band: OutputBand,
        page_object,
        state: TextState,
    ):
        """Keep the glyphs of a text operation whose centre is in the run.

        Removed glyphs become moves of the same width: the kept glyphs and
        the text which follows do not move.
        """

        x0 = band.source_x0
        x1 = band.source_x1
        if rect.x0 >= x0 and rect.x1 <= x1:
            return (operands, operator)
        outside = rect.x1 < x0 or rect.x0 > x1
        if operator not in {b"Tj", b"TJ"}:
            if outside:
                replacement = self._empty_paint_operation(operands, operator)
                if replacement is not None:
                    return replacement
            raise GlyphFilterError("Line-advancing text operation in a run.")

        widths = self._widths_of(page_object, band.source_page, state.font)
        elements = list(operands[0]) if operator == b"TJ" else [operands[0]]
        count = code_count(elements, widths)
        if outside:
            keep = [False] * count
        else:
            if glyphs is None or len(glyphs) != count:
                raise GlyphFilterError("Glyphs do not match the text operation.")
            keep = [x0 <= (glyph[3][0] + glyph[3][2]) / 2 <= x1 for glyph in glyphs]
        return ([filter_glyphs(elements, keep, widths, state)], b"TJ")

    def _widths_of(self, page_object, page_number: int, font: str | None) -> FontWidths:
        if font is None:
            raise GlyphFilterError("Text shown without a font.")
        key = (page_number, font)
        if key not in self._font_widths:
            try:
                font_object = page_object["/Resources"]["/Font"][font].get_object()
            except KeyError as error:
                raise GlyphFilterError("Font resource not found.") from error
            self._font_widths[key] = FontWidths(font_object)
        return self._font_widths[key]

    def _empty_paint_operation(self, operands, operator):
        """Replace a removed paint operation without changing PDF state."""

        if operator in self._PATH_PAINT_OPERATORS:
            return ([], b"n")
        if operator in {b"Tj", b"'"}:
            return ([TextStringObject("")], operator)
        if operator == b"TJ":
            return ([ArrayObject()], operator)
        if operator == b'"':
            return (
                [operands[0], operands[1], TextStringObject("")],
                operator,
            )
        # XObjects, shadings and inline images can simply be omitted.
        return None

    def _is_in_excluded_region(
        self,
        block: TextBlock,
        headers,
        footers,
        page_numbers,
    ) -> bool:
        """Return True if a text block belongs to a validated exclusion."""

        for item in (*headers, *footers, *page_numbers):
            if block.page not in item.pages:
                continue
            fingerprint = getattr(item, "fingerprint", None)
            if fingerprint is None:
                continue
            excluded = fitz.Rect(
                fingerprint.x0,
                fingerprint.y0,
                fingerprint.x1,
                fingerprint.y1,
            )
            block_rect = fitz.Rect(block.x0, block.y0, block.x1, block.y1)
            if block_rect.intersects(excluded):
                return True
        return False
