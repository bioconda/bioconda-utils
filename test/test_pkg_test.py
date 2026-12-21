import subprocess as sp
import sys
from pathlib import Path
from textwrap import dedent
from types import SimpleNamespace

import pytest
from conda_package_streaming import package_streaming
from helpers import Recipes, ensure_missing, get_rattler_params

from bioconda_utils import build
from bioconda_utils._types import BuildSystem, Config
from bioconda_utils.conda.recipes import built_package_paths
from bioconda_utils.containers import docker_utils, pkg_test

# TODO:
# need tests for channel order and extra channels (see
# https://github.com/bioconda/bioconda-utils/issues/31)
#

CONDA = BuildSystem.CONDA

SKIP_OSX = sys.platform.startswith("darwin")

RECIPE_ONE = dedent("""
one:
  meta.yaml: |
    package:
      name: one
      version: 0.1
    test:
      commands:
        - "ls -la"
""")

RECIPE_CUSTOM_BASE = dedent("""
one:
  meta.yaml: |
    package:
      name: one
      version: 0.1
    test:
      commands:
        - "ls -la"
        - locale  # not present in default image
    extra:
      container:
        base: "debian:latest"
""")


# Disable container tests by default since these tests call mulled-build directly.
@pytest.fixture
def build_pkg(request):
    """Build test packages and remove every registered output afterward."""
    registered_packages = set()

    def _build_pkg(recipe, container_test=False, docker_builder=None):
        r = Recipes(recipe, from_string=True)
        try:
            r.write_recipes()
            recipe_dir = r.recipe_dirs["one"]
            built_packages = built_package_paths(recipe_dir)
            registered_packages.update(built_packages)
            for pkg in built_packages:
                ensure_missing(pkg)

            (
                recipe_path,
                global_variants,
                tool_config,
                render_config,
                rattler_output_dir,
            ) = get_rattler_params(Path(recipe_dir), CONDA, docker_builder)

            pkg_paths = [Path(p) for p in built_packages]

            build.build(
                channels=Config().channels,
                recipe=recipe_path,
                global_variants=global_variants,
                tool_config=tool_config,
                render_config=render_config,
                rattler_output_dir=rattler_output_dir,
                force=True,
                pkg_paths=pkg_paths,
                container_test=container_test,
                docker_builder=docker_builder,
            )
            return built_packages
        finally:
            r.cleanup()

    def remove_built_packages():
        for pkg in registered_packages:
            ensure_missing(pkg)

    request.addfinalizer(remove_built_packages)
    return _build_pkg


def purge_mulled_image(pkg: Path) -> None:
    try:
        docker_utils.purgeImage(pkg_test.get_image_name(pkg))
    except (OSError, sp.CalledProcessError):
        pass


@pytest.mark.skipif(SKIP_OSX, reason="skipping on osx")
def test_pkg_test(build_pkg):
    """
    Running a mulled-build test shouldn't cause any errors.
    """
    built_packages = build_pkg(RECIPE_ONE)
    for pkg in built_packages:
        try:
            pkg_test.build_and_test_mulled_image(pkg)
        finally:
            purge_mulled_image(pkg)


@pytest.mark.skipif(SKIP_OSX, reason="skipping on osx")
def test_pkg_test_mulled_build_error(build_pkg):
    """
    Make sure calling mulled-build with the wrong arg fails correctly.
    """
    built_packages = build_pkg(RECIPE_ONE)
    with pytest.raises(sp.CalledProcessError):
        for pkg in built_packages:
            try:
                pkg_test.build_and_test_mulled_image(pkg, mulled_args="--wrong-arg")
            finally:
                purge_mulled_image(pkg)


@pytest.mark.skipif(SKIP_OSX, reason="skipping on osx")
def test_pkg_test_custom_base_image(build_pkg):
    """
    Running a mulled-build test with a custom base image.
    """
    built_packages = build_pkg(RECIPE_CUSTOM_BASE)
    for pkg in built_packages:
        try:
            pkg_test.build_and_test_mulled_image(pkg, base_image="debian:latest")
        finally:
            purge_mulled_image(pkg)


@pytest.mark.skipif(SKIP_OSX, reason="skipping on osx")
def test_pkg_test_presolved_container(build_pkg):
    """
    Running a test in a container with a pre-solved spec.
    """
    built_packages = build_pkg(RECIPE_ONE)
    for pkg in built_packages:
        res = pkg_test.run_presolved_container_test(pkg)
        assert res is not None
        assert res.returncode == 0


def test_get_test_command_extracts_rattler_recipe_metadata(monkeypatch, tmp_path):
    recipe = dedent("""
        recipe:
            schema_version: 1
            package:
                name: example
                version: 1
            requirements:
                run:
                    - python
            tests:
                - script: echo hello
                - python:
                    imports:
                        - example
        """)
    member = SimpleNamespace(name="info/recipe/rendered_recipe.yaml")

    class Archive:
        def extract(self, member, destination):
            recipe_path = Path(destination) / member.name
            recipe_path.parent.mkdir(parents=True, exist_ok=True)
            recipe_path.write_text(recipe)

    monkeypatch.setattr(
        package_streaming,
        "stream_conda_info",
        lambda _path: [(Archive(), member)],
    )

    command = pkg_test.get_test_command(tmp_path / "example.conda")

    assert "echo hello" in command
    assert "import example" in command
