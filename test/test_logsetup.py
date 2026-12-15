"""Logging setup and subprocess output routing."""

import logging
import sys
from functools import partial
from io import StringIO

import pytest
from rich.console import Console

from bioconda_utils.support import logsetup
from bioconda_utils.support.subproc import run


@pytest.mark.parametrize("custom_logger", [False, True])
def test_command_output_is_logged_in_full(monkeypatch, tmp_path, custom_logger):
    output = StringIO()
    monkeypatch.setattr(logsetup, "err_console", Console(file=output, width=120))
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    logfile = tmp_path / "commands.log"
    try:
        logsetup.setup_logger(logfile=logfile)
        run_command = (
            partial(run, mylogger=logging.getLogger("custom-command"))
            if custom_logger
            else run
        )
        for _ in range(2):
            result = run_command(
                [sys.executable, "-c", "for i in range(5): print(f'line-{i}')"],
                live=True,
            )
            assert "line-4" in result.stdout
        rendered = output.getvalue()
        assert rendered.count(sys.executable) == 2
        for i in range(5):
            assert rendered.count(f"line-{i}") == 2
            assert rendered.count(f"│ line-{i}") == 2
            assert logfile.read_text().count(f"line-{i}") == 2
    finally:
        for handler in root.handlers:
            if handler not in handlers:
                handler.close()
        root.handlers[:] = handlers
        root.setLevel(level)


def test_multiline_command_output_has_a_prefix_on_every_line(monkeypatch):
    output = StringIO()
    monkeypatch.setattr(logsetup, "err_console", Console(file=output, width=120))
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    try:
        logsetup.setup_logger()
        root.info(
            "first line\nsecond line",
            extra={"bioconda_subprocess_stream": "OUT"},
        )
        assert "│ first line\n│ second line" in output.getvalue()
    finally:
        for handler in root.handlers:
            if handler not in handlers:
                handler.close()
        root.handlers[:] = handlers
        root.setLevel(level)


def test_setup_replaces_owned_handlers_and_preserves_external_handlers(
    monkeypatch, tmp_path
):
    output, external_output = StringIO(), StringIO()
    monkeypatch.setattr(logsetup, "err_console", Console(file=output, width=120))
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    external = logging.StreamHandler(external_output)
    root.addHandler(external)
    try:
        logfile = tmp_path / "first.log"
        logsetup.setup_logger(logfile=logfile)
        old_file_handler = next(
            h for h in root.handlers if isinstance(h, logsetup._FileHandler)
        )
        logsetup.setup_logger()
        assert external in root.handlers
        assert old_file_handler not in root.handlers
        assert old_file_handler.stream is None
        root.info("original %s", "output")
        assert output.getvalue().count("original output") == 1
        assert external_output.getvalue() == "original output\n"
        assert logfile.read_text() == ""
    finally:
        for handler in root.handlers:
            if handler not in handlers:
                handler.close()
        root.handlers[:] = handlers
        root.setLevel(level)


def test_console_logs_preserve_long_messages_and_command_output(monkeypatch, tmp_path):
    """Log messages and command output remain visible, including long lines."""
    output = StringIO()
    monkeypatch.setattr(logsetup, "err_console", Console(file=output, width=80))
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    logfile = tmp_path / "detailed.log"
    try:
        logsetup.setup_logger(loglevel=logging.DEBUG, logfile=logfile)
        long_line = "a" * 200
        long_stdout = "b" * 200
        root.debug("debug message")
        root.info("ordinary %s", long_line)
        root.warning("warning message")
        root.error("error message")
        run(
            [
                sys.executable,
                "-c",
                (
                    "import sys; print('b' * 200); "
                    "print('diagnostic-' + 'message', file=sys.stderr)"
                ),
            ],
            live=True,
        )
        rendered = output.getvalue()
        for message in (
            "debug message",
            "ordinary",
            long_line,
            "warning message",
            "error message",
            sys.executable,
            long_stdout,
            "diagnostic-message",
        ):
            assert message in rendered
        assert "debug message" in logfile.read_text()
    finally:
        for handler in root.handlers:
            if handler not in handlers:
                handler.close()
        root.handlers[:] = handlers
        root.setLevel(level)


def test_console_logs_keep_tracebacks(monkeypatch):
    """Logged exceptions retain their message, type, and failure details."""
    output = StringIO()
    monkeypatch.setattr(logsetup, "err_console", Console(file=output, width=80))
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    try:
        logsetup.setup_logger()
        try:
            raise ValueError("failure detail")
        except ValueError:
            root.exception("operation failed")
        rendered = output.getvalue()
        assert "operation failed" in rendered
        assert "ValueError" in rendered
        assert "failure detail" in rendered
    finally:
        for handler in root.handlers:
            if handler not in handlers:
                handler.close()
        root.handlers[:] = handlers
        root.setLevel(level)


def test_long_console_log_with_live_progress(monkeypatch):
    """Active progress does not truncate or wrap long log messages."""
    output = StringIO()
    console = Console(file=output, width=80)
    monkeypatch.setattr(logsetup, "err_console", console)
    display = logsetup.ProgressDisplay(console)
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    try:
        logsetup.setup_logger()
        with display.live, display.status("working"):
            root.info("x" * 200)
        assert "x" * 200 in output.getvalue()
    finally:
        for handler in root.handlers:
            if handler not in handlers:
                handler.close()
        root.handlers[:] = handlers
        root.setLevel(level)


@pytest.mark.parametrize("console_name", ["console", "err_console"])
def test_console_preserves_literal_cells_and_explicit_styles(console_name):
    from rich.table import Table
    from rich.text import Text

    console = getattr(logsetup, console_name)
    table = Table("Result", header_style="bold cyan")
    table.add_row("[make] [/path]")
    with console.capture() as captured:
        console.print(table)
        console.print("Heading", style="bold")
        console.print("[linux-64] see [/usr/lib/libz.so]", style="red")
    output = captured.get()
    assert "[make] [/path]" in output
    assert "Heading" in output
    assert "[linux-64] see [/usr/lib/libz.so]" in output
    header = next(
        segment for segment in console.render(table) if "Result" in segment.text
    )
    assert header.style is not None
    assert header.style.bold
    assert header.style.color is not None
    assert header.style.color.name == "cyan"
    heading = next(iter(console.render(Text("Heading", style="bold"))))
    assert heading.style is not None
    assert heading.style.bold
