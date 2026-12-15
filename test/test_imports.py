"""Smoke test that every module in the package is importable."""

import importlib
import pkgutil

import bioconda_utils


def test_all_modules_importable():
    """Every module must be importable with only the declared runtime deps."""
    for module in pkgutil.walk_packages(
        bioconda_utils.__path__, prefix=f"{bioconda_utils.__name__}."
    ):
        importlib.import_module(module.name)
