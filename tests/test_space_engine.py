from __future__ import annotations

from hashlib import sha256

import fitz
from pypdf import PdfReader

from pdfclean.config import AppConfig
from pdfclean.detector.title import DetectedTitle
from pdfclean.pdf.text_block import TextBlock
from pdfclean.space.space_engine import OutputBand, SpaceBand, SpaceEngine


def _title(page: int, y0: float, y1: float) -> DetectedTitle:
    return DetectedTitle(
        block=TextBlock(page, 0, 50, y0, 200, y1, "1. Titre", 0, font_size=16.0),
        level=2,
        lines_after=10,
        new_page=False,
    )


def _flow(
    config: AppConfig,
    bands: list[list[SpaceBand]],
    titles=(),
    frames=None,
) -> list[list[tuple[float, float]]]:
    """Return the target positions, one line of body text being 12 pt."""

    engine = SpaceEngine(config)
    engine._line_height = 12.0
    engine._frames = frames or {}
    with fitz.open() as document:
        document.new_page()
        pages = engine._build_output_flow(document, bands, list(titles))
    return [[(band.target_y0, band.target_y1) for band in page] for page in pages]


def _make_source_pdf(path) -> None:
    document = fitz.open()
    page = document.new_page()
    page.draw_rect(
        fitz.Rect(50, 70, 300, 125),
        fill=(0.9, 0.9, 0.9),
        color=None,
    )
    page.insert_text((60, 100), "KEEP ME", fontsize=12)
    page.insert_text((60, 300), "REMOVE ME", fontsize=12)
    document.save(path)
    document.close()


def test_make_bands_keeps_paragraphs_and_splits_larger_gaps() -> None:
    engine = SpaceEngine()

    bands = engine._make_bands(
        page_number=0,
        page_height=842,
        intervals=[
            (100, 110),
            (116, 126),  # 6 pt: same paragraph
            (140, 150),  # 14 pt: new band
        ],
    )

    assert len(bands) == 2
    assert bands[0].y0 == 99
    assert bands[0].y1 == 127
    assert bands[1].y0 == 139
    assert bands[1].y1 == 151


def test_flow_keeps_normal_spacing_and_shrinks_large_gaps() -> None:
    config = AppConfig(
        space_max_blank_lines=4.0,
        space_lines_after_frame=0.0,
        space_lines_before_title=0.0,
    )
    bands = [
        [
            SpaceBand(0, 90, 160),
            SpaceBand(0, 178, 190),  # 18 pt: paragraph spacing, kept
            SpaceBand(0, 240, 250),  # 50 pt: reduced to 4 lines (48 pt)
            SpaceBand(0, 400, 410),  # 150 pt: reduced to 48 pt
        ]
    ]

    assert _flow(config, bands) == [[(48, 118), (136, 148), (196, 206), (254, 264)]]


def test_flow_continues_text_across_source_pages() -> None:
    config = AppConfig(space_lines_after_frame=0.0, space_lines_before_title=1.0)
    bands = [[SpaceBand(0, 700, 770)], [SpaceBand(1, 60, 80)]]

    # The bottom and top margins of the source pages are not spacing.
    assert _flow(config, bands) == [[(48, 118), (118, 138)]]
    # A title at the top of a source page still gets its blank line.
    assert _flow(config, bands, [_title(1, 61, 79)]) == [[(48, 118), (130, 150)]]


def test_flow_joins_source_pages_with_the_usual_line_gap() -> None:
    engine = SpaceEngine(AppConfig(space_lines_before_title=0.0))
    engine._line_gap = 5.5  # 3.5 pt between the padded bands
    with fitz.open() as document:
        document.new_page()
        pages = engine._build_output_flow(
            document,
            [[SpaceBand(0, 700, 770)], [SpaceBand(1, 60, 80)]],
            [],
        )

    assert [(band.target_y0, band.target_y1) for band in pages[0]] == [
        (48, 118),
        (121.5, 141.5),
    ]


def test_usual_line_gap_ignores_paragraphs_and_lines_side_by_side() -> None:
    engine = SpaceEngine()
    page = [
        (100.0, 110.0),
        (100.0, 110.0),  # same line, second block
        (115.4, 125.4),  # 5.4 pt
        (130.8, 140.8),  # 5.4 pt
        (156.0, 166.0),  # 15.2 pt: new paragraph, ignored
        (168.0, 178.0),  # 2 pt
    ]

    assert engine._most_frequent_line_gap([page, []]) == 5.5
    assert engine._most_frequent_line_gap([[(100.0, 110.0)]]) == 0.0


def test_flow_adds_minimum_line_below_frames_and_above_titles() -> None:
    bands = [
        [
            SpaceBand(0, 90, 160),  # frame, with a text line overflowing it
            SpaceBand(0, 162, 172),
            SpaceBand(0, 174, 194),  # title
            SpaceBand(0, 196, 206),
        ]
    ]
    frames = {0: [(100.0, 150.0)]}
    titles = [_title(0, 175, 193)]

    assert _flow(AppConfig(), bands, titles, frames) == [
        [
            (48, 118),
            (130, 140),  # one line below the frame band
            (152, 172),  # one line above the title
            (174, 184),  # source spacing
        ]
    ]
    no_minimum = AppConfig(space_lines_after_frame=0.0, space_lines_before_title=0.0)
    assert _flow(no_minimum, bands, titles, frames) == [
        [(48, 118), (120, 130), (132, 152), (154, 164)]
    ]


def test_flow_frame_and_title_spaces_do_not_add_up() -> None:
    bands = [[SpaceBand(0, 90, 160), SpaceBand(0, 162, 182)]]

    assert _flow(AppConfig(), bands, [_title(0, 163, 181)], {0: [(100.0, 150.0)]}) == [
        [(48, 118), (130, 150)]
    ]


def test_frames_are_wide_outlines_and_line_height_follows_body_text() -> None:
    engine = SpaceEngine()
    blue = (0.34, 0.46, 0.84)

    assert engine._is_frame({"color": blue, "fill": None}, fitz.Rect(57, 121, 537, 200), 595)
    assert not engine._is_frame({"color": None, "fill": blue}, fitz.Rect(57, 121, 537, 200), 595)
    assert not engine._is_frame({"color": blue, "fill": None}, fitz.Rect(57, 121, 222, 200), 595)
    assert not engine._is_frame({"color": blue, "fill": None}, fitz.Rect(57, 121, 537, 125), 595)
    assert not engine._is_frame({"color": (1, 1, 1), "fill": None}, fitz.Rect(57, 121, 537, 200), 595)

    blocks = [
        TextBlock(0, 0, 50, 50, 500, 90, "Corps " * 40, 0, font_size=10.04, line_count=4),
        TextBlock(0, 1, 50, 100, 500, 300, "x", 0, font_size=8.0, line_count=20),
        TextBlock(0, 2, 50, 310, 500, 330, "Titre", 0, font_size=16.0, line_count=1),
    ]
    assert engine._body_line_height(blocks) == 12.0


def test_native_strip_removes_outside_text_without_rebuilding(tmp_path) -> None:
    source_path = tmp_path / "source.pdf"
    _make_source_pdf(source_path)

    source = fitz.open(source_path)
    reader = PdfReader(source_path)
    band = OutputBand(
        source_page=0,
        source_y0=65,
        source_y1=130,
        target_y0=48,
        target_y1=113,
    )

    strip = SpaceEngine()._make_native_strip(reader, source[0], band)
    try:
        text = strip[0].get_text()
        assert "KEEP ME" in text
        assert "REMOVE ME" not in text
        assert strip[0].get_drawings()
    finally:
        strip.close()
        source.close()


def test_native_strip_keeps_text_spacing_and_combined_path_paint(tmp_path) -> None:
    source_path = tmp_path / "source.pdf"
    with fitz.open() as document:
        page = document.new_page()
        page.draw_rect(fitz.Rect(50, 70, 300, 125), fill=(0.9, 0.9, 0.9))
        page.insert_text((60, 100), "KEEP ME", fontsize=12)
        page.insert_text((200, 100), " ", fontsize=12)
        page.insert_text((60, 300), "REMOVE ME", fontsize=12)
        text_stream = page.get_contents()[1]
        content = document.xref_stream(text_stream)
        assert b"[<" in content
        document.update_stream(text_stream, content.replace(b"[<", b"[-120] TJ\n[<", 1))
        document.save(source_path)

    band = OutputBand(0, 65, 130, 48, 113)
    with fitz.open(source_path) as source:
        strip = SpaceEngine()._make_native_strip(PdfReader(source_path), source[0], band)
        expected_words = source[0].get_text("words", clip=fitz.Rect(0, 65, 595, 130))
        with strip:
            assert strip[0].get_text("words") == expected_words
            assert strip[0].get_drawings()[0]["type"] == "fs"
            assert "REMOVE ME" not in strip[0].get_text()
            assert any(
                len(span["chars"]) == 1 and span["chars"][0][0] == ord(" ")
                for span in strip[0].get_texttrace()
            )


def test_space_does_not_modify_source(tmp_path) -> None:
    source_path = tmp_path / "source.pdf"
    output_path = tmp_path / "source_space.pdf"
    _make_source_pdf(source_path)
    source_hash = sha256(source_path.read_bytes()).digest()

    from pdfclean.pdf.document import PDFDocument

    with PDFDocument(source_path) as document:
        SpaceEngine().apply(document, output_path)

    assert output_path.exists()
    assert sha256(source_path.read_bytes()).digest() == source_hash
    output = fitz.open(output_path)
    try:
        text = "".join(page.get_text() for page in output)
        assert text.count("KEEP ME") == 1
        assert text.count("REMOVE ME") == 1
    finally:
        output.close()
