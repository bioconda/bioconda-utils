"""
Logging setup and terminal helpers.

All terminal output goes through Rich: console logging on stderr,
progress bars and spinners on stderr, and data tables on stdout.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Collection, Iterable
from itertools import islice
from pathlib import Path

from rich.console import Console, Group
from rich.logging import RichHandler
from rich.text import Text
from rich.traceback import Traceback

from .._types import RecipePath
from .progress import ProgressDisplay

logger = logging.getLogger(__name__)

# Report strings are data; intentional styling belongs on renderables or
# explicit style arguments, rather than being parsed from their contents.
console = Console(markup=False)
err_console = Console(stderr=True, markup=False)
progress_display = ProgressDisplay(err_console)


class _ConsoleHandler(RichHandler):
    """Console handler owned by setup_logger."""

    def emit(self, record: logging.LogRecord) -> None:
        message = self.format(record)
        traceback = None
        if (
            self.console.is_terminal
            and record.exc_info
            and record.exc_info != (None, None, None)
        ):
            exc_type, exc_value, exc_traceback = record.exc_info
            assert exc_type is not None
            assert exc_value is not None
            traceback = Traceback.from_exception(
                exc_type,
                exc_value,
                exc_traceback,
                width=None,
                code_width=None,
                word_wrap=True,
            )
            message = record.getMessage()
            if record.stack_info:
                message += "\n" + record.stack_info

        stream = getattr(record, "bioconda_subprocess_stream", None)
        if stream in ("OUT", "ERR"):
            rendered = Text()
            lines = Text.from_ansi(message).plain.splitlines(keepends=True) or [""]
            for line in lines:
                rendered.append("│", style="blue" if stream == "OUT" else "red")
                rendered.append(" " + line)
        else:
            rendered = self.render_message(record, message)
            if record.levelno != logging.INFO:
                prefix = Text(
                    f"{record.levelname}: ",
                    style=f"logging.level.{record.levelname.lower()}",
                )
                rendered = (
                    prefix + rendered
                    if isinstance(rendered, Text)
                    else Group(prefix, rendered)
                )
        if traceback is not None:
            rendered = Group(rendered, traceback)
        self.console.print(rendered, soft_wrap=True)


class _FileHandler(logging.FileHandler):
    """File handler owned by setup_logger."""


def setup_logger(
    name: str = "bioconda_utils",
    loglevel: str | int = logging.INFO,
    logfile: Path | None = None,
    logfile_level: str | int = logging.DEBUG,
) -> logging.Logger:
    """Set up concise console logging on stderr and optional detailed file logging.

    Args:
      name: Module name for which to get a logger (``__name__``)
      loglevel: Log level, can be name or int level
      logfile: File to log to as well
      logfile_level: Log level for file logging

    Returns:
      A new logger
    """
    new_logger = logging.getLogger(name)
    root_logger = logging.getLogger()
    for handler in root_logger.handlers[:]:
        if isinstance(handler, (_ConsoleHandler, _FileHandler)):
            root_logger.removeHandler(handler)
            handler.close()

    if isinstance(loglevel, str):
        loglevel = getattr(logging, loglevel.upper())
    if isinstance(logfile_level, str):
        logfile_level = getattr(logging, logfile_level.upper())
    root_logger.setLevel(min(loglevel, logfile_level) if logfile else loglevel)

    if logfile:
        log_file_handler = _FileHandler(logfile)
        log_file_handler.setLevel(logfile_level)
        log_file_handler.setFormatter(
            logging.Formatter(
                "%(asctime)s %(name)s %(levelname)s %(message)s",
                datefmt="%H:%M:%S",
            )
        )
        root_logger.addHandler(log_file_handler)
    rich_handler = _ConsoleHandler(
        console=err_console,
        rich_tracebacks=True,
        # Log records contain recipe metadata and subprocess output, so they
        # must always be treated as literal text.  Enabling markup globally
        # makes bracketed output disappear and unmatched closing tags raise
        # MarkupError from inside the logging handler.
        markup=False,
    )
    rich_handler.setLevel(loglevel)
    root_logger.addHandler(rich_handler)

    return new_logger


def format_recipes(recipes: Iterable[RecipePath | Path], separator: str = ", ") -> str:
    """Logging helper rendering a collection of recipes as recipe paths

    ``RecipePath`` renders as its path, but a *list* of them would be rendered
    with the tuple ``repr``.  Use this to log collections of recipes.

    Args:
      recipes: Recipes to render.
      separator: String to place between recipe paths.
    Returns:
      A string like "htslib/1.19, samtools/1.21" or "" if there are no recipes.
    """
    return separator.join(str(recipe) for recipe in recipes)


def ellipsize_recipes(
    recipes: Collection[RecipePath | Path],
    recipe_folder: Path,
    n: int = 5,
    m: int = 50,
) -> str:
    """Logging helper showing recipe list

    Args:
      recipes: List of recipes
      recipe_folder: Folder name to strip from recipes.
      n: Show at most this number of recipes, with "..." if more are found.
      m: Don't show anything if more recipes than this
          (pointless to show first 5 of 5000)
    Returns:
      A string like " (htslib, samtools, ...)" or ""
    """
    if not recipes or len(recipes) > m:
        return ""
    recipe_paths: list[Path] = [Path(recipe) for recipe in islice(recipes, n)]
    if len(recipes) > n:
        append = ", ..."
    else:
        append = ""
    return (
        " ("
        + ", ".join(
            os.fspath(recipe.relative_to(recipe_folder)) for recipe in recipe_paths
        )
        + append
        + ")"
    )
