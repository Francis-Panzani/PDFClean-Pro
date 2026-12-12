import re
from io import StringIO

import fitz
import pytest
from click.testing import CliRunner
from rich.console import Console

from pdfclean.cli import app
from pdfclean.space.progress import format_elapsed


def test_help() -> None:
    runner = CliRunner()

    result = runner.invoke(app, ["--help"])

    assert result.exit_code == 0
    assert "PDFClean Pro" in result.output


@pytest.mark.parametrize("interactive", [True, False])
def test_space_shows_source_pages_and_saving(monkeypatch, tmp_path, interactive) -> None:
    source = tmp_path / "source.pdf"
    output = tmp_path / "compact.pdf"
    with fitz.open() as document:
        page = document.new_page()
        page.insert_text((60, 120), "Premier paragraphe")
        page.insert_text((60, 360), "Second paragraphe")
        document.new_page()
        page = document.new_page()
        page.insert_text((60, 150), "Dernier paragraphe")
        document.save(source)

    terminal = StringIO()
    monkeypatch.setenv("TERM", "xterm" if interactive else "dumb")
    console = Console(
        file=terminal,
        force_terminal=interactive,
        legacy_windows=False,
        width=100,
    )
    monkeypatch.setattr(
        "pdfclean.space.progress.Console",
        lambda **_: console,
    )
    result = CliRunner().invoke(app, ["space", str(source), "--output", str(output)])

    assert result.exit_code == 0, result.exception
    displayed = terminal.getvalue()
    assert displayed.index("Analyse du PDF") < displayed.index("Page source 1/3")
    assert displayed.index("Page source 1/3") < displayed.index("Page source 3/3")
    assert displayed.index("Page source 3/3") < displayed.index("Enregistrement du PDF")
    assert "Page source 2/3" not in displayed
    if interactive:
        assert re.search(r"Analyse du PDF… \d+ s", displayed)
        assert re.search(r"Enregistrement du PDF… \d+ s", displayed)
    assert output.exists()
    # The draft written before the compact save is removed.
    assert sorted(path.name for path in tmp_path.iterdir()) == ["compact.pdf", "source.pdf"]


def test_elapsed_time_format() -> None:
    assert format_elapsed(0.4) == "0 s"
    assert format_elapsed(59.9) == "59 s"
    assert format_elapsed(65) == "1 min 05 s"
    assert format_elapsed(3600) == "60 min 00 s"
