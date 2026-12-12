from __future__ import annotations

import fitz
import pytest
from pypdf.generic import ArrayObject, ByteStringObject, FloatObject

from pdfclean.pdf.document import PDFDocument
from pdfclean.space.native_text import FontWidths, TextState, filter_glyphs
from pdfclean.space.reflow import Line, Word, group_lines, plan_reflow
from pdfclean.space.space_engine import SpaceEngine


def _line(y: float, *words: tuple[float, float, str]) -> Line:
    return Line([Word(x0, y - 10, x1, y, text) for x0, x1, text in words])


def test_group_lines_orders_words_by_line_then_position() -> None:
    words = [
        Word(60, 20, 80, 30, "b"),
        Word(10, 40, 30, 50, "c"),
        Word(10, 20.5, 50, 30.5, "a"),
    ]

    lines = group_lines(words)

    assert [[word.text for word in line.words] for line in lines] == [["a", "b"], ["c"]]


def test_plan_moves_words_up_and_rewraps_the_paragraph() -> None:
    short = _line(100, (10, 40, "début"), (43, 60, "court"))
    lines = [
        _line(200, (10, 30, "suite"), (33, 50, "du"), (53, 95, "paragraphe")),
        _line(215, (10, 40, "encore"), (43, 70, "deux")),
    ]

    plan = plan_reflow(short, lines, right=105)

    assert plan is not None
    assert [(run.target_line, [w.text for w in run.words]) for run in plan.runs] == [
        (0, ["suite", "du"]),
        (1, ["paragraphe"]),
        (1, ["encore"]),
        (2, ["deux"]),
    ]
    # "suite" follows "court" with the usual word gap of 3 pt; "du" keeps
    # its source spacing inside the run.
    assert plan.runs[0].dx == 63 - 10
    # "paragraphe" starts the next line at the paragraph's left edge.
    assert plan.runs[1].dx == 10 - 53
    # "encore" follows "paragraphe" (10-52) after the word gap.
    assert plan.runs[2].dx == 55 - 10
    assert plan.runs[3].dx == 10 - 43
    assert plan.used_lines == 2
    assert plan.rest == []


def test_plan_stops_at_the_end_of_the_paragraph() -> None:
    short = _line(100, (10, 40, "début"))
    lines = [
        _line(200, (10, 30, "suite"), (33, 40, "fin.")),  # "Nouveau" would fit
        _line(215, (10, 50, "Nouveau"), (53, 90, "paragraphe")),
    ]

    plan = plan_reflow(short, lines, right=100)

    assert plan is not None
    assert plan.paragraph_end == 0
    assert [line.words[0].text for line in plan.rest] == ["Nouveau"]
    assert plan.used_lines == 0


def test_plan_does_nothing_when_the_first_word_does_not_fit() -> None:
    short = _line(100, (10, 90, "ligne"))
    lines = [_line(200, (10, 40, "longue"))]

    assert plan_reflow(short, lines, right=100) is None


def test_filter_glyphs_replaces_removed_glyphs_with_moves() -> None:
    font = {
        "/Subtype": "/TrueType",
        "/FirstChar": 65,
        "/Widths": ArrayObject([FloatObject(500), FloatObject(600)]),
    }
    widths = FontWidths(font)
    state = TextState(font="/F1", size=10.0, char_spacing=1.0)

    array = filter_glyphs(
        [ByteStringObject(b"AB"), FloatObject(-50), ByteStringObject(b"A")],
        [False, True, True],
        widths,
        state,
    )

    # "A" is 500 thousandths wide, plus 1 pt of character spacing at 10 pt.
    assert list(array) == [-600.0, b"B", -50.0, b"A"]


def _write_continued_paragraph(path) -> None:
    font = fitz.Font("helv")
    with fitz.open() as document:
        for lines in (
            [
                (100, "Une ligne longue qui fixe la largeur du texte courant de la page."),
                (130, "Une phrase coupée"),
            ],
            [
                (80, "suite de la phrase sur la page"),
                (95, "Autre paragraphe."),
            ],
        ):
            page = document.new_page()
            page.insert_font(fontname="F0", fontbuffer=font.buffer)
            for y, text in lines:
                page.insert_text((72, y), text, fontname="F0", fontsize=10)
        document.save(path)


def test_space_joins_a_sentence_cut_by_a_page_break(tmp_path) -> None:
    source = tmp_path / "source.pdf"
    output = tmp_path / "output.pdf"
    _write_continued_paragraph(source)

    engine = SpaceEngine()
    with PDFDocument(source) as document:
        engine.apply(document, output)

    assert list(engine._reflows) == [1]
    with fitz.open(output) as result:
        words = [word for page in result for word in page.get_text("words")]
    by_text = {word[4]: word for word in words}
    texts = sorted(word[4] for word in words)
    expected = sorted(
        "Une ligne longue qui fixe la largeur du texte courant de la page. "
        "Une phrase coupée suite de la phrase sur la page Autre paragraphe.".split()
    )
    # Every word once: nothing duplicated by the moved runs.
    assert texts == expected
    # "suite" now follows "coupée" on the same line.
    assert by_text["suite"][3] == pytest.approx(by_text["coupée"][3], abs=0.3)
    assert by_text["suite"][0] > by_text["coupée"][2]
    assert by_text["Autre"][1] > by_text["suite"][3]
