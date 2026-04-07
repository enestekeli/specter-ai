from __future__ import annotations

import io
import sys
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT_DIR))

from specter.core import TerminalReporter


def test_terminal_reporter_emits_human_readable_line():
    stream = io.StringIO()
    reporter = TerminalReporter("demo", stream=stream)

    reporter.info("starting", source="kvkk", workers=4)

    output = stream.getvalue()
    assert "[demo] INFO starting" in output
    assert "source=kvkk" in output
    assert "workers=4" in output


def test_terminal_reporter_throttles_progress_until_forced():
    stream = io.StringIO()
    reporter = TerminalReporter("demo", stream=stream, throttle_seconds=60.0)

    reporter.progress("documents", current=1, total=10)
    reporter.progress("documents", current=2, total=10)
    reporter.progress("documents", current=10, total=10, force=True)

    lines = [line for line in stream.getvalue().splitlines() if line.strip()]
    assert len(lines) == 2
    assert "current=1" in lines[0]
    assert "current=10" in lines[1]
