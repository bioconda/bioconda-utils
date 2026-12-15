from unittest.mock import Mock

import pytest

from bioconda_utils import recipes
from bioconda_utils._types import CONDA, RATTLER, PackageSubdir, PkgBuildRef, RecipePath
from bioconda_utils.build_string import (
    UnsupportedBuildString,
    is_standard_build_string,
    parse_standard_build_string,
    validate_manifest_outputs,
)
from bioconda_utils.conda import recipes as conda_recipes
from bioconda_utils.lint.check_build_string import _normalize_build_string_template
from bioconda_utils.rattler import recipes as rattler_recipes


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


@pytest.mark.parametrize("build", ["2_linux_64", "0"])
def test_build_validation_rejects_nonstandard_build_string(build):
    with pytest.raises(UnsupportedBuildString, match="Unsupported build string"):
        validate_manifest_outputs([("linux-64", PkgBuildRef("one", "1.0", build))])


def test_manifest_outputs_allow_duplicates_and_distinct_variants():
    first = ("linux-64", PkgBuildRef("one", "1", "py310h1111111_0"))
    validate_manifest_outputs(
        [
            first,
            first,
            ("linux-aarch64", PkgBuildRef("one", "1", "py310h2222222_0")),
            ("linux-64", PkgBuildRef("one", "1", "py311h2222222_0")),
            ("linux-64", PkgBuildRef("one", "1", "py310h2222222_1")),
            ("linux-64", PkgBuildRef("two", "1", "py310h2222222_0")),
            ("linux-64", PkgBuildRef("one", "2", "py310h2222222_0")),
        ]
    )


def test_manifest_validation_precedes_existing_package_filter(monkeypatch, tmp_path):
    metas = []
    for build in ("h1111111_0", "h2222222_0"):
        meta = Mock()
        meta.name.return_value = "rastqc-nanopore"
        meta.version.return_value = "0.2.1"
        meta.build_id.return_value = build
        metas.append(meta)
    monkeypatch.setattr(
        conda_recipes, "check_recipe_skippable", Mock(return_value=False)
    )
    monkeypatch.setattr(
        conda_recipes,
        "_load_platform_metas",
        Mock(return_value=(PackageSubdir.LINUX_64, metas)),
    )
    filter_existing = Mock(return_value=([metas[1]], [metas[0]], set(), {}))
    monkeypatch.setattr(conda_recipes, "_filter_existing_packages", filter_existing)
    with pytest.raises(
        UnsupportedBuildString,
        match="rastqc-nanopore:0.2.1 on linux-64.*h1111111_0 and h2222222_0",
    ):
        recipes.get_package_paths(
            RecipePath(tmp_path, CONDA), [], validate_manifests=True
        )
    filter_existing.assert_not_called()


def test_rattler_guard_only_for_container_publication(monkeypatch, tmp_path):
    variants = []
    for build in ("py310h1111111_0", "py310h2222222_0"):
        variant = Mock()
        variant.recipe.package.name = "one"
        variant.recipe.package.version = "1"
        variant.recipe.build.string = build
        variant.recipe.build.noarch = False
        variant.recipe.used_variant = {"target_platform": "linux-64"}
        variants.append(variant)
    monkeypatch.setattr(
        rattler_recipes, "render_rattler_recipe", Mock(return_value=variants)
    )
    recipe = RecipePath(tmp_path, RATTLER)
    assert (
        len(
            recipes.get_package_paths(
                recipe, [], rattler_output_dir=tmp_path, global_variants=Mock()
            )
        )
        == 2
    )
    with pytest.raises(UnsupportedBuildString, match="one:1--py310"):
        recipes.get_package_paths(
            recipe,
            [],
            rattler_output_dir=tmp_path,
            global_variants=Mock(),
            validate_manifests=True,
        )
