from pathlib import Path

import pytest

from bioconda_utils import build
from bioconda_utils._types import CONDA, RecipePath
from bioconda_utils.build_string import (
    UnsupportedBuildString,
    is_standard_build_string,
    parse_standard_build_string,
)
from bioconda_utils.lint.check_build_string import _normalize_build_string_template


@pytest.mark.parametrize(
    ("build_string", "expected"),
    [
        ("h9dcdb79_1", ("", 1)),
        ("py310h8fb3dee_0", ("py310", 0)),
        ("mpich_h1234567_2", ("mpich_", 2)),
        ("py310pl5321h1234567_1", ("py310pl5321", 1)),
    ],
)
def test_parse_standard_build_string(build_string, expected):
    assert parse_standard_build_string(build_string) == expected


@pytest.mark.parametrize(
    "build_string",
    [
        "2_linux_64",
        "kuan",
        "nompi_h1234567",
        "h1234567",
        "0",
        "py_0",
    ],
)
def test_standard_build_string_rejects_unsupported_forms(build_string):
    assert not is_standard_build_string(build_string)
    with pytest.raises(UnsupportedBuildString):
        parse_standard_build_string(build_string)


@pytest.mark.parametrize(
    ("template", "expected"),
    [
        ("{{ PKG_HASH }}_{{ PKG_BUILDNUM }}", "1234567_0"),
        ("h{{ PKG_HASH }}_{{ PKG_BUILDNUM }}", "h1234567_0"),
        ("py310h{{ PKG_HASH }}_{{ build }}", "py310h1234567_0"),
        (
            "{{ mpi_name }}_h{{ PKG_HASH }}_{{ build }}",
            "variant_h1234567_0",
        ),
        ("h47932c3_{{ PKG_BUILDNUM }}", "h47932c3_0"),
    ],
)
def test_normalize_build_string_template(template, expected):
    assert _normalize_build_string_template(template) == expected


def test_normalize_build_string_template_rejects_target_platform():
    assert (
        _normalize_build_string_template(
            "{{ PKG_BUILDNUM }}_{{ target_platform | replace('-', '_') }}"
        )
        is None
    )


def test_build_validation_rejects_nonstandard_build_string(tmp_path, caplog):
    good = tmp_path / "one-1.0-h1234567_0.conda"
    good.touch()
    recipe = RecipePath(Path("recipes/one"), CONDA)
    assert build._validate_manifest_build_strings(recipe, [good])

    bad = tmp_path / "one-1.0-2_linux_64.conda"
    bad.touch()
    assert not build._validate_manifest_build_strings(recipe, [bad])
    assert "cannot be published as a mulled image" in caplog.text


def test_build_validation_rejects_bare_build_number(tmp_path, caplog):
    bad = tmp_path / "one-1.0-0.conda"
    bad.touch()
    recipe = RecipePath(Path("recipes/one"), CONDA)
    assert not build._validate_manifest_build_strings(recipe, [bad])
    assert "cannot be published as a mulled image" in caplog.text
