"""Keep only some glyphs of a native PDF text operation.

A removed glyph is replaced by the same horizontal move in a TJ array, so the
kept glyphs and the text which follows stay exactly where they were.
"""

from __future__ import annotations

from dataclasses import dataclass

from pypdf.generic import (
    ArrayObject,
    ByteStringObject,
    FloatObject,
    TextStringObject,
)


class GlyphFilterError(RuntimeError):
    """The glyphs of a text operation cannot be separated safely."""


@dataclass(slots=True)
class TextState:
    """Text state needed to measure glyph advances."""

    font: str | None = None
    size: float = 0.0
    char_spacing: float = 0.0
    word_spacing: float = 0.0

    def copy(self) -> TextState:
        return TextState(self.font, self.size, self.char_spacing, self.word_spacing)


class FontWidths:
    """Glyph widths of a PDF font, in thousandths of the font size."""

    def __init__(self, font) -> None:
        subtype = font.get("/Subtype")
        if subtype == "/Type0":
            if font.get("/Encoding") != "/Identity-H":
                raise GlyphFilterError("Unsupported composite font encoding.")
            descendant = font["/DescendantFonts"][0].get_object()
            self.code_length = 2
            self.default = float(descendant.get("/DW", 1000))
            self.widths = self._parse_cid_widths(descendant.get("/W"))
        elif subtype in {"/TrueType", "/Type1", "/MMType1"}:
            if "/Widths" not in font:
                raise GlyphFilterError("Font without widths.")
            first = int(font.get("/FirstChar", 0))
            widths = font["/Widths"].get_object()
            self.code_length = 1
            self.widths = {
                first + index: float(width) for index, width in enumerate(widths)
            }
            descriptor = font.get("/FontDescriptor")
            descriptor = descriptor.get_object() if descriptor is not None else {}
            self.default = float(descriptor.get("/MissingWidth", 0))
        else:
            raise GlyphFilterError("Unsupported font type.")

    @staticmethod
    def _parse_cid_widths(array) -> dict[int, float]:
        widths: dict[int, float] = {}
        if array is None:
            return widths
        items = [item.get_object() for item in array.get_object()]
        index = 0
        while index < len(items):
            first = int(items[index])
            following = items[index + 1]
            if isinstance(following, list):
                for offset, width in enumerate(following):
                    widths[first + offset] = float(width.get_object())
                index += 2
            else:
                for code in range(first, int(following) + 1):
                    widths[code] = float(items[index + 2])
                index += 3
        return widths

    def codes(self, data: bytes) -> list[int]:
        if len(data) % self.code_length:
            raise GlyphFilterError("Truncated character code.")
        if self.code_length == 1:
            return list(data)
        return [int.from_bytes(data[i : i + 2], "big") for i in range(0, len(data), 2)]

    def encode(self, code: int) -> bytes:
        return code.to_bytes(self.code_length, "big")

    def width(self, code: int) -> float:
        return self.widths.get(code, self.default)


def string_bytes(value) -> bytes:
    """Return the character codes of a PDF string operand."""

    if isinstance(value, ByteStringObject):
        return bytes(value)
    if isinstance(value, TextStringObject):
        # The bytes pypdf writes back: get_original_bytes() may add a
        # byte order mark which is not part of the character codes.
        return value.get_encoded_bytes()
    if isinstance(value, bytes):
        return value
    raise GlyphFilterError("Unexpected text operand.")


def is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def code_count(elements: list, widths: FontWidths) -> int:
    return sum(
        len(widths.codes(string_bytes(element)))
        for element in elements
        if not is_number(element)
    )


def filter_glyphs(
    elements: list,
    keep: list[bool],
    widths: FontWidths,
    state: TextState,
) -> ArrayObject:
    """Return a TJ array showing only the glyphs flagged in ``keep``."""

    if not state.size:
        raise GlyphFilterError("Unknown font size.")

    result: list[bytes | float] = []
    chunk = bytearray()
    index = 0

    def flush() -> None:
        nonlocal chunk
        if chunk:
            result.append(bytes(chunk))
            chunk = bytearray()

    def move(value: float) -> None:
        flush()
        if result and isinstance(result[-1], float):
            result[-1] += value
        else:
            result.append(value)

    for element in elements:
        if is_number(element):
            move(float(element))
            continue
        for code in widths.codes(string_bytes(element)):
            if index >= len(keep):
                raise GlyphFilterError("More glyphs than expected.")
            if keep[index]:
                chunk += widths.encode(code)
            else:
                spacing = state.char_spacing
                if widths.code_length == 1 and code == 32:
                    spacing += state.word_spacing
                move(-(widths.width(code) + spacing * 1000.0 / state.size))
            index += 1
    flush()

    if index != len(keep):
        raise GlyphFilterError("Fewer glyphs than expected.")
    return ArrayObject(
        ByteStringObject(item) if isinstance(item, bytes) else FloatObject(item)
        for item in result
    )
