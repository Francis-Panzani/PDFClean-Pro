"""Re-wrap a paragraph cut by a page break.

A paragraph sometimes stops on a short line at the bottom of a source page,
above a large empty area, and goes on at the top of the next page. The words
of the next page are moved up to fill that short line, and the rest of the
paragraph is re-wrapped. Words move as native runs of glyphs: no text is
rebuilt.
"""

from __future__ import annotations

from dataclasses import dataclass
from statistics import median

# Words whose bottoms are this close belong to the same visual line.
LINE_TOLERANCE = 1.5
# A word may overflow the right limit by this much and still fit.
FIT_TOLERANCE = 0.5
DEFAULT_WORD_GAP = 2.5
MAX_WORD_GAP = 8.0


@dataclass(slots=True, frozen=True)
class Word:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str

    @property
    def width(self) -> float:
        return self.x1 - self.x0


@dataclass(slots=True)
class Line:
    """Words of one visual line, left to right."""

    words: list[Word]

    @property
    def x0(self) -> float:
        return self.words[0].x0

    @property
    def x1(self) -> float:
        return self.words[-1].x1

    @property
    def y0(self) -> float:
        return min(word.y0 for word in self.words)

    @property
    def y1(self) -> float:
        return max(word.y1 for word in self.words)

    @property
    def baseline(self) -> float:
        """Bottom of the words: lines are aligned on it."""

        return median(word.y1 for word in self.words)


@dataclass(slots=True, frozen=True)
class Run:
    """Consecutive words of one source line, moved together."""

    source_line: int
    target_line: int
    dx: float
    words: tuple[Word, ...]

    @property
    def x0(self) -> float:
        return self.words[0].x0

    @property
    def x1(self) -> float:
        return self.words[-1].x1


@dataclass(slots=True)
class ReflowPlan:
    """How the paragraph continuing on the next page is re-wrapped.

    Target line 0 is the short line. Target line n >= 1 takes the place of
    ``lines[n - 1]``. Lines after ``paragraph_end`` are not re-wrapped.
    """

    short_line: Line
    lines: list[Line]
    paragraph_end: int
    runs: list[Run]
    used_lines: int
    word_gap: float

    @property
    def rest(self) -> list[Line]:
        return self.lines[self.paragraph_end + 1 :]


def group_lines(words: list[Word]) -> list[Line]:
    """Group words into visual lines, top to bottom and left to right."""

    lines: list[Line] = []
    for word in sorted(words, key=lambda item: (item.y1, item.x0)):
        if lines and abs(lines[-1].words[0].y1 - word.y1) <= LINE_TOLERANCE:
            lines[-1].words.append(word)
        else:
            lines.append(Line([word]))
    for line in lines:
        line.words.sort(key=lambda item: item.x0)
    return lines


def word_gap(lines: list[Line]) -> float:
    """Return the usual space between two words of a line."""

    gaps = [
        right.x0 - left.x1
        for line in lines
        for left, right in zip(line.words, line.words[1:])
        if 0.0 < right.x0 - left.x1 < MAX_WORD_GAP
    ]
    return median(gaps) if gaps else DEFAULT_WORD_GAP


def plan_reflow(short_line: Line, lines: list[Line], right: float) -> ReflowPlan | None:
    """Re-wrap ``lines`` after ``short_line`` up to ``right``.

    Return None when the first word does not fit on the short line, or when
    the paragraph would need more lines than it had.
    """

    if not lines or not short_line.words:
        return None

    gap = word_gap([short_line, *lines])
    limit = right + FIT_TOLERANCE

    # The source was wrapped greedily: a line followed by a word that would
    # have fitted on it ends its paragraph.
    end = len(lines) - 1
    for index in range(len(lines) - 1):
        if lines[index].x1 + gap + lines[index + 1].words[0].width <= limit:
            end = index
            break

    if short_line.x1 + gap + lines[0].words[0].width > limit:
        return None

    left = min(line.x0 for line in lines[: end + 1])
    runs: list[Run] = []
    target = 0
    cursor: float | None = short_line.x1
    current: list[Word] = []
    current_line = -1
    current_target = 0
    current_dx = 0.0

    def close() -> None:
        if current:
            runs.append(Run(current_line, current_target, current_dx, tuple(current)))

    for source_index, line in enumerate(lines[: end + 1]):
        for word in line.words:
            continuing = bool(current) and current_line == source_index
            if continuing:
                # Inside a run, the source spacing is kept.
                x = word.x0 + current_dx
            else:
                x = left if cursor is None else cursor + gap

            if cursor is not None and x + word.width > limit:
                close()
                current = []
                target += 1
                cursor = None
                x = left
                continuing = False

            if continuing:
                current.append(word)
            else:
                close()
                current = [word]
                current_line = source_index
                current_target = target
                current_dx = x - word.x0
            cursor = word.x1 + current_dx
    close()

    if target > end + 1:
        return None
    return ReflowPlan(
        short_line=short_line,
        lines=lines,
        paragraph_end=end,
        runs=runs,
        used_lines=target,
        word_gap=gap,
    )
