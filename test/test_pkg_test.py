import subprocess as sp
import sys
from pathlib import Path
from textwrap import dedent

import pytest
from helpers import Recipes, ensure_missing, get_rattler_params

from bioconda_utils import build
from bioconda_utils._types import BuildSystem, Config
from bioconda_utils.conda.recipes import built_package_paths
from bioconda_utils.containers import pkg_test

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


# Skip mulled_build_and_test on default since these tests call mulled-build directly.
@pytest.fixture
def build_pkg(request):
    """Build test packages and remove every registered output afterward."""
    registered_packages = set()

    def _build_pkg(recipe, mulled_build_and_test=False, docker_builder=None):
        r = Recipes(recipe, from_string=True)
        r.write_recipes()
        recipe_dir = r.recipe_dirs["one"]
        built_packages = built_package_paths(recipe_dir)
        registered_packages.update(built_packages)
        for pkg in built_packages:
            ensure_missing(pkg)

        recipe_path, global_variants, tool_config, render_config, rattler_output_dir = (
            get_rattler_params(Path(recipe_dir), CONDA, docker_builder)
        )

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
            mulled_build_and_test=mulled_build_and_test,
            docker_builder=docker_builder,
        )
        return built_packages

    def remove_built_packages():
        for pkg in registered_packages:
            ensure_missing(pkg)

    request.addfinalizer(remove_built_packages)
    return _build_pkg


@pytest.mark.skipif(SKIP_OSX, reason="skipping on osx")
def test_pkg_test(build_pkg):
    """
    Running a mulled-build test shouldn't cause any errors.
    """
    built_packages = build_pkg(RECIPE_ONE)
    for pkg in built_packages:
        pkg_test.build_and_test_mulled_image(pkg)


@pytest.mark.skipif(SKIP_OSX, reason="skipping on osx")
def test_pkg_test_mulled_build_error(build_pkg):
    """
    Make sure calling mulled-build with the wrong arg fails correctly.
    """
    built_packages = build_pkg(RECIPE_ONE)
    with pytest.raises(sp.CalledProcessError):
        for pkg in built_packages:
            pkg_test.build_and_test_mulled_image(pkg, mulled_args="--wrong-arg")


@pytest.mark.skipif(SKIP_OSX, reason="skipping on osx")
def test_pkg_test_custom_base_image(build_pkg):
    """
    Running a mulled-build test with a custom base image.
    """
    built_packages = build_pkg(RECIPE_CUSTOM_BASE)
    for pkg in built_packages:
        pkg_test.build_and_test_mulled_image(pkg, base_image="debian:latest")


@pytest.mark.skipif(SKIP_OSX, reason="skipping on osx")
def test_pkg_test_temporary_container(build_pkg):
    """
    Running a test in a temporary container with pre-solved spec.
    """
    built_packages = build_pkg(RECIPE_ONE)
    for pkg in built_packages:
        res = pkg_test.test_package_in_temporary_container(pkg)
        assert res is not None
        assert res.returncode == 0


@pytest.mark.parametrize("extension", [".tar.bz2", ".conda"])
@pytest.mark.parametrize("metadata_test", [False, True])
def test_recipe_scripts_are_run_from_files(tmp_path, extension, metadata_test):
    import os
    import shlex
    import subprocess

    from conda_package_handling.api import create

    from bioconda_utils.containers.pkg_test import get_test_command

    recipe = tmp_path / "info" / "recipe"
    recipe.mkdir(parents=True)
    meta = "package: {name: harmless, version: '1'}\nrequirements: {run: [python]}\n"
    if metadata_test:
        meta += "test: {imports: [pathlib], commands: ['echo from-metadata']}\n"
    (recipe / "meta.yaml").write_text(meta)
    for name, source in {
        "run_test.sh": 'test "${0##*/}" = run_test.sh\nread -r input || true\necho from-shell\n',
        "run_test.py": "assert __file__.endswith('run_test.py')\nprint('from-python')\n",
        "run_test.pl": "print qq(from-perl\\n);\n",
        "run_test.r": "from-r\n",
        "run_test.lua": "from-lua\n",
    }.items():
        (recipe / name).write_text(source)
    archive = "harmless-1-0" + extension
    create(
        str(tmp_path),
        [p.relative_to(tmp_path).as_posix() for p in recipe.iterdir()],
        archive,
        out_folder=str(tmp_path),
    )
    shell = shlex.split(get_test_command(tmp_path / archive))[2]
    shell = shell.removeprefix(
        "/usr/local/env-execute true && . /usr/local/env-activate.sh && "
    )

    # R and Lua are not required for the test suite. Their substitutes verify
    # that each interpreter receives a file path containing the expected bytes.
    binaries = tmp_path / "bin"
    binaries.mkdir()
    for executable, name in [("Rscript", "run_test.r"), ("lua", "run_test.lua")]:
        fixture = binaries / executable
        fixture.write_text(f'#!/bin/sh\ntest "${{1##*/}}" = {name} && cat "$1"\n')
        fixture.chmod(0o755)
    result = subprocess.run(
        ["bash", "-c", shell],
        capture_output=True,
        text=True,
        check=True,
        stdin=subprocess.DEVNULL,
        env={
            **os.environ,
            "PATH": f"{binaries}:{os.environ['PATH']}",
            "TMPDIR": str(tmp_path),
        },
    )
    assert sorted(result.stdout.splitlines()) == sorted(
        ["from-shell", "from-python", "from-perl", "from-r", "from-lua"]
        + (["from-metadata"] if metadata_test else [])
    )
    assert not list(tmp_path.glob("tmp.*"))
