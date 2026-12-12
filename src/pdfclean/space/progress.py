"""Terminal progress for the space command."""

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from rich.console import Console
from rich.live import Live
from rich.text import Text

ANALYSIS = "Analyse du PDF…"
SAVING = "Enregistrement du PDF…"


def format_elapsed(seconds: float) -> str:
    """Return an elapsed time such as ``45 s`` or ``2 min 05 s``."""

    total = int(seconds)
    minutes, seconds = divmod(total, 60)
    if minutes:
        return f"{minutes} min {seconds:02d} s"
    return f"{seconds} s"


@contextmanager
def space_progress(total_pages: int) -> Iterator[Callable[[int | None], None]]:
    console = Console(stderr=True)

    def message(source_page: int | None) -> str:
        if source_page is None:
            return SAVING
        return f"Page source {source_page}/{total_pages}"

    if not console.is_interactive:
        console.print(ANALYSIS)
        yield lambda source_page: console.print(message(source_page), highlight=False)
        return

    # The analysis and the saving give no page number: the elapsed time is
    # refreshed every second instead.
    state = {"text": ANALYSIS, "since": time.monotonic(), "timed": True}
    lock = threading.Lock()

    def render() -> Text:
        with lock:
            text, since, timed = state["text"], state["since"], state["timed"]
        if timed:
            return Text(f"{text} {format_elapsed(time.monotonic() - since)}")
        return Text(text)

    with Live(render(), console=console, auto_refresh=False, transient=True) as live:
        stop = threading.Event()

        def tick() -> None:
            while not stop.wait(1.0):
                live.update(render(), refresh=True)

        def update(source_page: int | None) -> None:
            with lock:
                state["text"] = message(source_page)
                state["since"] = time.monotonic()
                state["timed"] = source_page is None
            live.update(render(), refresh=True)

        ticker = threading.Thread(target=tick, daemon=True)
        ticker.start()
        try:
            yield update
        finally:
            stop.set()
            ticker.join()
