import contextlib
import importlib
import logging
import os
import re
import shutil
import subprocess as sp
import sys
import uuid
from collections.abc import Generator
from dataclasses import replace
from pathlib import Path
from textwrap import dedent
from unittest.mock import Mock

import pytest
from conda_build import api, exceptions, metadata
from helpers import Recipes, ensure_missing, get_rattler_params
from jsonschema import ValidationError

from bioconda_utils import __version__, build
from bioconda_utils import recipes as _recipes
from bioconda_utils._types import (
    BuildSystem,
    Channel,
    Config,
    ContainerPlatform,
    PackageRecord,
    PackageSubdir,
    RecipePath,
    Subdir,
)
from bioconda_utils.conda import conda_build_bridge
from bioconda_utils.conda import recipes as conda_recipes
from bioconda_utils.conda.repodata import PackageQuery, RepoData
from bioconda_utils.config import load_config, normalize_config, validate_config
from bioconda_utils.containers import docker_utils, pkg_test, upload
from bioconda_utils.skiplist import Skiplist
from bioconda_utils.support import subproc
from bioconda_utils.support.logsetup import format_recipes

logger = logging.getLogger(__name__)

CONDA = BuildSystem.CONDA
RATTLER = BuildSystem.RATTLER

# TODO: need channel order tests. Could probably do this by adding different
# file:// channels with different variants of the same package

# Label that will be used for uploading test packages to anaconda/binstar
TEST_LABEL = "bioconda-utils-test"

# PARAMS and ID are used with pytest.fixture. The end result is that, on Linux,
# any tests that depend on a fixture that uses PARAMS will run twice (once with
# docker, once without). On OSX, only the non-docker runs.

# Docker ref for build container. This must be a pushed, public image so fresh
# clones can `docker pull` it. (The `...-test-env-...` tag used here
# historically never existed remotely; CI only ever built it locally via
# `docker build -f ./Dockerfile.test`, which failed for everyone else with a
# cryptic 401.) To test local Dockerfile changes, build the tag locally first:
# `docker build -t quay.io/bioconda/bioconda-utils-build-env-cos7:latest ./`
BUILD_ENV_IMAGE = os.getenv(
    "BUILD_ENV_IMAGE", "quay.io/bioconda/bioconda-utils-build-env-cos7:latest"
)

SKIP_DOCKER_TESTS = sys.platform.startswith("darwin")
SKIP_NOT_OSX = not sys.platform.startswith("darwin")

if SKIP_DOCKER_TESTS:
    PARAMS = [False]
    IDS = ["system conda"]
else:
    PARAMS = [True, False]
    IDS = ["with docker", "system conda"]


@contextlib.contextmanager
def ensure_env_missing(env_name):
    """
    context manager that makes sure a conda env of a particular name does not
    exist, deleting it if needed.
    """

    def _clean():
        proc = sp.run(
            ["conda", "env", "list"],
            stdout=sp.PIPE,
            stderr=sp.STDOUT,
            check=True,
            text=True,
        )

        if env_name in proc.stdout:
            sp.run(
                ["conda", "env", "remove", "-y", "-n", env_name],
                stdout=sp.PIPE,
                stderr=sp.STDOUT,
                check=True,
                text=True,
            )

    _clean()
    try:
        yield
    finally:
        _clean()


@contextlib.contextmanager
def keep_packages_clean(package_paths):
    """Remove built packages (and re-index) even when a test fails."""
    try:
        yield
    finally:
        for pkg in package_paths:
            ensure_missing(pkg)


def remove_mulled_image(pkg: Path) -> None:
    """Best-effort cleanup of a local mulled image created by a test."""
    try:
        docker_utils.purgeImage(pkg_test.get_image_name(pkg))
    except (OSError, sp.CalledProcessError):
        pass


# ----------------------------------------------------------------------------
# FIXTURES
#
@pytest.fixture(scope="module")
def recipes_fixture():
    """
    Writes example recipes (based on test_case.yaml), figures out the package
    paths and attaches them to the Recipes instance, and cleans up afterward.
    """
    rcp = Recipes("test_case.yaml")
    try:
        rcp.write_recipes()
        rcp.pkgs = {}
        for key, val in rcp.recipe_dirs.items():
            rcp.pkgs[key] = conda_recipes.built_package_paths(val)
        yield rcp
    finally:
        try:
            for pkgs in rcp.pkgs.values():
                for pkg in pkgs:
                    ensure_missing(pkg)
        finally:
            rcp.cleanup()


@pytest.fixture(scope="module")
def config_fixture():
    """Loads config"""
    previous_config = RepoData.config
    try:
        yield load_config(Path(__file__).parent / "test-config.yaml")
    finally:
        RepoData.config = previous_config


@pytest.fixture(scope="module")
def config_path_fixture() -> Generator[Path]:
    """Returns config path"""
    config: Path = Path(__file__).parent / "test-config.yaml"
    yield config


# config_fixture must be loaded here, otherwise utils.RepoData.config is not set
# and this test will fail
@pytest.fixture(scope="function", params=PARAMS, ids=IDS)
def single_build(request, recipes_fixture, config_fixture):
    """
    Builds the "one" recipe.
    """
    docker_builder = None
    if request.param:
        logger.error("Making recipe builder")
        docker_builder = docker_utils.RecipeBuilder(
            use_host_conda_bld=True, docker_base_image=BUILD_ENV_IMAGE
        )
        container_test = True
        logger.error("DONE")
    else:
        container_test = False
    logger.error(
        "Fixture: Building 'one' %s",
        "within docker" if docker_builder else "locally",
    )
    pkg_paths: list[Path] = recipes_fixture.pkgs["one"]

    recipe_path, global_variants, tool_config, render_config, rattler_output_dir = (
        get_rattler_params(recipes_fixture.recipe_dirs["one"], CONDA, docker_builder)
    )

    try:
        build.build(
            channels=Config().channels,
            recipe=recipe_path,
            global_variants=global_variants,
            tool_config=tool_config,
            render_config=render_config,
            rattler_output_dir=rattler_output_dir,
            force=True,
            pkg_paths=pkg_paths,
            docker_builder=docker_builder,
            container_test=container_test,
        )
        logger.error(
            "Fixture: Building 'one' %s -- DONE",
            "within docker" if docker_builder else "locally",
        )
        yield pkg_paths
    finally:
        try:
            for pkg in pkg_paths:
                ensure_missing(pkg)
        finally:
            if docker_builder is not None:
                docker_builder.cleanup()


@pytest.fixture(scope="module", params=PARAMS, ids=IDS)
def multi_build(request, recipes_fixture, config_fixture):
    """
    Builds the "one", "two", and "three" recipes.
    """
    docker_builder = None
    if request.param:
        docker_builder = docker_utils.RecipeBuilder(
            use_host_conda_bld=True, docker_base_image=BUILD_ENV_IMAGE
        )
        container_test = True
    else:
        container_test = False
    logger.error(
        "Fixture: Building one/two/three %s",
        "within docker" if docker_builder else "locally",
    )
    recipe_folder: Path = Path(recipes_fixture.basedir)
    config: Config = config_fixture
    recipes: list[RecipePath] = [
        RecipePath(path=p, build_system=CONDA) for p in recipes_fixture.recipe_dirnames
    ]
    built_packages = recipes_fixture.pkgs
    try:
        build.build_recipes(
            recipe_folder,
            config,
            recipes,
            docker_builder=docker_builder,
            container_test=container_test,
        )
        logger.error(
            "Fixture: Building one/two/three %s -- DONE",
            "within docker" if docker_builder else "locally",
        )
        yield built_packages
    finally:
        try:
            for pkgs in built_packages.values():
                for pkg in pkgs:
                    ensure_missing(pkg)
        finally:
            if docker_builder is not None:
                docker_builder.cleanup()


@pytest.fixture(scope="module", params=PARAMS, ids=IDS)
def multi_build_exclude(request, recipes_fixture, config_fixture):
    """
    Builds the "one" and "two" recipes; provides (but then excludes) the
    "three" recipe.
    """
    docker_builder = None
    if request.param:
        docker_builder = docker_utils.RecipeBuilder(
            use_host_conda_bld=True, docker_base_image=BUILD_ENV_IMAGE
        )
        container_test = True
    else:
        container_test = False
    logger.error(
        "Fixture: Building one/two (and not three) %s",
        "within docker" if docker_builder else "locally",
    )
    recipe_folder: Path = Path(recipes_fixture.basedir)
    config: Config = config_fixture
    recipes: list[RecipePath] = [
        RecipePath(path=p, build_system=CONDA) for p in recipes_fixture.recipe_dirnames
    ]
    built_packages = recipes_fixture.pkgs
    try:
        build.build_recipes(
            recipe_folder,
            config,
            recipes,
            docker_builder=docker_builder,
            container_test=container_test,
            exclude=["three"],
        )
        logger.error(
            "Fixture: Building one/two (and not three) %s -- DONE",
            "within docker" if docker_builder else "locally",
        )
        yield built_packages
    finally:
        try:
            for pkgs in built_packages.values():
                for pkg in pkgs:
                    ensure_missing(pkg)
        finally:
            if docker_builder is not None:
                docker_builder.cleanup()


@pytest.fixture(scope="module")
def single_upload(request):
    """
    Creates a randomly-named recipe and uploads it using a label so that it
    doesn't affect the main bioconda channel. Tests that depend on this fixture
    get a tuple of name, pakage, recipe dir. Cleans up when it's done.
    """
    name = "upload-test-" + str(uuid.uuid4()).split("-")[0]
    r = Recipes(
        f"""
        {name}:
          meta.yaml: |
            package:
              name: {name}
              version: "0.1"
        """,
        from_string=True,
    )
    uploaded = False
    try:
        r.write_recipes()
        r.pkgs = {}
        r.pkgs[name] = conda_recipes.built_package_paths(r.recipe_dirs[name])

        pkg = r.pkgs[name][0]
        ensure_missing(pkg)
        request.addfinalizer(lambda: ensure_missing(pkg))

        recipe_path, global_variants, tool_config, render_config, rattler_output_dir = (
            get_rattler_params(r.recipe_dirs[name], CONDA, None)
        )

        pkg_paths: list[Path] = r.pkgs[name]

        build_result = build.build(
            channels=Config().channels,
            recipe=recipe_path,
            global_variants=global_variants,
            tool_config=tool_config,
            render_config=render_config,
            rattler_output_dir=rattler_output_dir,
            force=True,
            pkg_paths=pkg_paths,
            docker_builder=None,
            container_test=False,
        )
        assert build_result.success

        assert upload.anaconda_upload(pkg, label=TEST_LABEL)
        uploaded = True

        yield (name, pkg, r.recipe_dirs[name])
    finally:
        try:
            if uploaded:
                sp.run(
                    [
                        "anaconda",
                        "-t",
                        os.environ["ANACONDA_TOKEN"],
                        "remove",
                        f"bioconda/{name}",
                        "--force",
                    ],
                    stdout=sp.PIPE,
                    stderr=sp.STDOUT,
                    check=True,
                    text=True,
                )
        finally:
            r.cleanup()


# ----------------------------------------------------------------------------


@pytest.mark.skipif(
    not os.environ.get("ANACONDA_TOKEN"), reason="No ANACONDA_TOKEN found"
)
def test_upload(single_upload):
    name, _pkg, _recipe = single_upload
    env_name = "bioconda-utils-test-" + str(uuid.uuid4()).split("-")[0]
    with ensure_env_missing(env_name):
        sp.run(
            [
                "conda",
                "create",
                "-n",
                env_name,
                "-c",
                f"bioconda/label/{TEST_LABEL}",
                name,
            ],
            stdout=sp.PIPE,
            stderr=sp.STDOUT,
            check=True,
            text=True,
        )


@pytest.mark.long_running_2
def test_single_build_only(single_build):
    for pkg in single_build:
        assert pkg.exists()
        ensure_missing(pkg)


@pytest.mark.skipif(SKIP_DOCKER_TESTS, reason="skipping on osx")
@pytest.mark.long_running_2
def test_single_build_pkg_dir(recipes_fixture, tmp_path):
    """
    Builds the "one" recipe with pkg_dir.
    """
    logger.error("Making recipe builder")
    docker_builder = docker_utils.RecipeBuilder(
        use_host_conda_bld=True,
        pkg_dir=tmp_path / "output",
        docker_base_image=BUILD_ENV_IMAGE,
    )
    container_test = False
    logger.error("DONE")
    logger.error("Fixture: Building 'one' within docker with pkg_dir")

    recipe_path, global_variants, tool_config, render_config, rattler_output_dir = (
        get_rattler_params(recipes_fixture.recipe_dirs["one"], CONDA, docker_builder)
    )

    pkg_paths: list[Path] = recipes_fixture.pkgs["one"]

    try:
        with keep_packages_clean(pkg_paths):
            res = build.build(
                channels=Config().channels,
                recipe=recipe_path,
                global_variants=global_variants,
                tool_config=tool_config,
                render_config=render_config,
                rattler_output_dir=rattler_output_dir,
                force=True,
                pkg_paths=pkg_paths,
                docker_builder=docker_builder,
                container_test=container_test,
            )
            logger.error("Fixture: Building 'one' within docker and pkg_dir -- DONE")
            assert res.success
    finally:
        docker_builder.cleanup()


@pytest.mark.skipif(SKIP_DOCKER_TESTS, reason="skipping on osx")
def test_single_build_with_post_test(single_build):
    for pkg in single_build:
        try:
            pkg_test.build_and_test_mulled_image(pkg)
        finally:
            remove_mulled_image(pkg)


@pytest.mark.long_running_1
def test_multi_build(multi_build):
    for v in multi_build.values():
        for pkg in v:
            assert pkg.exists()
            ensure_missing(pkg)


@pytest.mark.long_running_1
def test_multi_build_exclude(multi_build_exclude):
    for k, v in multi_build_exclude.items():
        for pkg in v:
            if k == "three":
                assert not pkg.exists()
            else:
                assert pkg.exists()
                ensure_missing(pkg)


@pytest.mark.skipif(SKIP_DOCKER_TESTS, reason="skipping on osx")
def test_docker_bioconda_utils_version():
    """
    Test for same bioconda-utils version in build container.
    """
    docker_builder = docker_utils.RecipeBuilder(
        build_script_template=(
            """
#! /usr/bin/env bash
python -c '
import bioconda_utils
with open("{self.container_staging}/version", "w") as version_file:
    version_file.write(bioconda_utils.__version__)
'
"""
        ),
        docker_base_image=BUILD_ENV_IMAGE,
    )
    temp_dir = docker_builder.pkg_dir
    try:
        # Set recipe_dir to any temporary directory, e.g., docker_builder.pkg_dir.
        docker_builder.build_recipe(
            temp_dir, build_args="", rattler_args="", env={}, build_system=CONDA
        )
        with open(temp_dir / "version") as container_version_file:
            assert container_version_file.read() == __version__
    finally:
        docker_builder.cleanup()


@pytest.mark.skipif(SKIP_DOCKER_TESTS, reason="skipping on osx")
def test_docker_builder_build(recipes_fixture):
    """
    Tests just the build_recipe method of a RecipeBuilder object.
    """
    docker_builder = docker_utils.RecipeBuilder(
        use_host_conda_bld=True, docker_base_image=BUILD_ENV_IMAGE
    )
    pkgs = recipes_fixture.pkgs["one"]
    try:
        docker_builder.build_recipe(
            recipes_fixture.recipe_dirs["one"],
            build_args="",
            rattler_args="",
            env={},
            build_system=CONDA,
        )
        for pkg in pkgs:
            assert pkg.exists()
            ensure_missing(pkg)
    finally:
        docker_builder.cleanup()


@pytest.mark.skipif(SKIP_DOCKER_TESTS, reason="skipping on osx")
def test_docker_build_fails(recipes_fixture, config_fixture):
    """
    Test for expected failure when a recipe fails to build
    """
    docker_builder = docker_utils.RecipeBuilder(
        docker_base_image=BUILD_ENV_IMAGE, build_script_template="exit 1"
    )
    assert docker_builder.build_script_template == "exit 1"
    recipe_folder: Path = Path(recipes_fixture.basedir)
    config: Config = config_fixture
    recipes: list[RecipePath] = [
        RecipePath(path=p, build_system=CONDA) for p in recipes_fixture.recipe_dirnames
    ]
    try:
        result = build.build_recipes(
            recipe_folder,
            config,
            recipes,
            docker_builder=docker_builder,
            container_test=True,
        )
        assert not result
    finally:
        docker_builder.cleanup()


@pytest.mark.skipif(SKIP_DOCKER_TESTS, reason="skipping on osx")
def test_docker_build_image_fails():
    template = f"""
        FROM {BUILD_ENV_IMAGE}
        RUN nonexistent command
        """
    with pytest.raises(sp.CalledProcessError):
        docker_utils.RecipeBuilder(dockerfile_template=template, build_image=True)


def test_get_deps():
    r = Recipes(
        """
        one:
          meta.yaml: |
            package:
              name: one
              version: 0.1
        two:
          meta.yaml: |
            package:
              name: two
              version: 0.1
            requirements:
              build:
                - one
        three:
          meta.yaml: |
            package:
              name: three
              version: 0.1
            requirements:
              build:
                - one
              run:
                - two
    """,
        from_string=True,
    )
    r.write_recipes()
    assert list(conda_recipes.get_deps(r.recipe_dirs["two"])) == ["one"]
    assert list(conda_recipes.get_deps(r.recipe_dirs["three"], build=True)) == ["one"]
    assert list(conda_recipes.get_deps(r.recipe_dirs["three"], build=False)) == ["two"]


@pytest.mark.long_running_1
@pytest.mark.parametrize("container_test", PARAMS, ids=IDS)
def test_conda_as_dep(config_fixture, container_test):
    docker_builder = None
    if container_test:
        docker_builder = docker_utils.RecipeBuilder(
            use_host_conda_bld=True,
            docker_base_image=BUILD_ENV_IMAGE,
        )
    r = Recipes(
        """
        one:
          meta.yaml: |
            package:
              name: bioconda_utils_test_conda_as_dep
              version: 0.1
            requirements:
              host:
                - conda
              run:
                - conda
            test:
              commands:
                - test -e "${PREFIX}/bin/conda"
        """,
        from_string=True,
    )
    r.write_recipes()
    recipe_folder: Path = Path(r.basedir)
    config: Config = config_fixture
    recipes: list[RecipePath] = [
        RecipePath(path=p, build_system=CONDA) for p in r.recipe_dirnames
    ]
    pkg_paths = [
        p for v in r.recipe_dirs.values() for p in conda_recipes.built_package_paths(v)
    ]
    try:
        with keep_packages_clean(pkg_paths):
            build_result = build.build_recipes(
                recipe_folder,
                config,
                recipes,
                container_test=container_test,
                force=False,
                docker_builder=docker_builder,
            )
            assert build_result

            for pkg in pkg_paths:
                assert pkg.exists()
    finally:
        if docker_builder is not None:
            docker_builder.cleanup()


def test_recipe_requires_finalized_render(tmp_path):
    def _write(meta):
        recipe = tmp_path / uuid.uuid4().hex
        recipe.mkdir()
        (recipe / "meta.yaml").write_text(meta)
        return recipe

    assert not conda_recipes.recipe_requires_finalized_render(
        _write("package:\n  name: pure-python\n  version: '1.0'\n")
    )
    assert conda_recipes.recipe_requires_finalized_render(
        _write("requirements:\n  build:\n    - {{ stdlib('c') }}\n")
    )
    assert conda_recipes.recipe_requires_finalized_render(
        _write("requirements:\n  build:\n    - {{ compiler('c') }}\n")
    )
    assert conda_recipes.recipe_requires_finalized_render(
        _write("requirements:\n  run:\n    - {{ pin_compatible('foo') }}\n")
    )
    # ignore if within comments
    assert not conda_recipes.recipe_requires_finalized_render(
        _write("requirements:\n  run:\n    - foo  # {{ pin_compatible('foo') }}\n")
    )
    # Missing meta.yaml -> False (don't crash)
    missing = tmp_path / "missing"
    missing.mkdir()
    assert not conda_recipes.recipe_requires_finalized_render(missing)


# TODO replace the filter tests with tests for conda_recipes.get_package_paths()
# def test_filter_recipes_no_skipping():
#     """
#     No recipes have skip so make sure none are filtered out.
#     """
#     r = Recipes(
#         """
#         one:
#           meta.yaml: |
#             package:
#               name: one
#               version: "0.1"
#         """, from_string=True)
#     r.write_recipes()
#     recipes = list(r.recipe_dirs.values())
#     assert len(recipes) == 1
#     filtered = list(
#         utils.filter_recipes(recipes, channels=['bioconda']))
#     assert len(filtered) == 1
#
#
# def test_filter_recipes_skip_is_true():
#     r = Recipes(
#         """
#         one:
#           meta.yaml: |
#             package:
#               name: one
#               version: "0.1"
#             build:
#               skip: true
#         """, from_string=True)
#     r.write_recipes()
#     recipes = list(r.recipe_dirs.values())
#     filtered = list(
#         utils.filter_recipes(recipes))
#     print(filtered)
#     assert len(filtered) == 0
#
#
# def test_filter_recipes_skip_is_true_with_CI_env_var():
#     """
#     utils.filter_recipes has a conditional that checks to see if there's
#     a CI=true env var which in some cases only causes failure when running on
#     CI. So temporarily fake it here so that local tests catch errors.
#     """
#     with subproc.temp_env(dict(CI="true")):
#         r = Recipes(
#             """
#             one:
#               meta.yaml: |
#                 package:
#                   name: one
#                   version: "0.1"
#                 build:
#                   skip: true
#             """, from_string=True)
#         r.write_recipes()
#         recipes = list(r.recipe_dirs.values())
#         filtered = list(
#             utils.filter_recipes(recipes))
#         print(filtered)
#         assert len(filtered) == 0
#
#
# def test_filter_recipes_skip_not_py27():
#     """
#     When all but one Python version is skipped, filtering should do that.
#     """
#
#     r = Recipes(
#         """
#         one:
#           meta.yaml: |
#             package:
#               name: one
#               version: "0.1"
#             build:
#               skip: True # [not py27]
#             requirements:
#               build:
#                 - python
#               run:
#                 - python
#         """, from_string=True)
#     r.write_recipes()
#     recipes = list(r.recipe_dirs.values())
#     filtered = list(
#         utils.filter_recipes(recipes, channels=['bioconda']))
#
#     # one recipe, one target
#     assert len(filtered) == 1
#     assert len(filtered[0][1]) == 1
#
#
# def test_filter_recipes_existing_package():
#     "use a known-to-exist package in bioconda"
#
#     # note that we need python as a run requirement in order to get the "pyXY"
#     # in the build string that matches the existing bioconda built package.
#     r = Recipes(
#         """
#         one:
#           meta.yaml: |
#             package:
#               name: gffutils
#               version: "0.8.7.1"
#             requirements:
#               build:
#                 - python
#               run:
#                 - python
#         """, from_string=True)
#     r.write_recipes()
#     recipes = list(r.recipe_dirs.values())
#     filtered = list(
#         utils.filter_recipes(recipes, channels=['bioconda']))
#     assert len(filtered) == 0
#
#
# def test_filter_recipes_force_existing_package():
#     "same as above but force the recipe"
#
#     # same as above, but this time force the recipe
#     # TODO: refactor as py.test fixture
#     r = Recipes(
#         """
#         one:
#           meta.yaml: |
#             package:
#               name: gffutils
#               version: "0.8.7.1"
#             requirements:
#               run:
#                 - python
#         """, from_string=True)
#     r.write_recipes()
#     recipes = list(r.recipe_dirs.values())
#     filtered = list(
#         utils.filter_recipes(
#             recipes, channels=['bioconda'], force=True))
#     assert len(filtered) == 1
#
#
# def test_zero_packages():
#     """
#     Regression test; make sure filter_recipes exits cleanly if no recipes were
#     provided.
#     """
#     assert list(utils.filter_recipes([])) == []


def test_built_package_paths():
    r = Recipes(
        """
        one:
          meta.yaml: |
            package:
              name: one
              version: "0.1"
            requirements:
              build:
                - python 3.6
              run:
                - python 3.6

        two:
          meta.yaml: |
            package:
              name: two
              version: "0.1"
            build:
              number: 0
              string: ncurses{{ CONDA_NCURSES }}_{{ PKG_BUILDNUM }}
        """,
        from_string=True,
    )
    r.write_recipes()

    # Newer conda-build versions add the channel_targets and target_platform to the hash
    platform = "linux" if sys.platform == "linux" else "osx"
    d = {
        "channel_targets": "bioconda main",
        "target_platform": f"{platform}-64",
    }
    h = metadata._hash_dependencies(d, 7)

    assert (
        conda_recipes.built_package_paths(r.recipe_dirs["one"])[0].name
        == f"one-0.1-py36{h}_0.conda"
    )


def test_string_or_float_to_integer_python():
    f = conda_recipes._string_or_float_to_integer_python
    assert f(27) == f("27") == f(2.7) == f("2.7") == 27


def test_rendering_sandboxing():
    r = Recipes(
        """
        one:
          meta.yaml: |
            package:
              name: one
              version: 0.1
            extra:
              var: {{ GITHUB_TOKEN }}
    """,
        from_string=True,
    )

    r.write_recipes()
    # env = {
    #     # None of these should be passed to the recipe
    #     "CONDA_ARBITRARY_VAR": "conda-val-here",
    #     "GITHUB_TOKEN": "asdf",
    #     "BUILDKITE_TOKEN": "asdf",
    # }

    # If GITHUB_TOKEN is already set in the bash environment, then we get
    # a message on stdout+stderr (this is the case in GitHub Actions).
    #
    # However if GITHUB_TOKEN is not already set in the bash env (e.g., when
    # testing locally), then we get a SystemError.
    #
    # In both cases we're passing in the `env` dict, which does contain
    # GITHUB_TOKEN.

    if "GITHUB_TOKEN" in os.environ:
        with pytest.raises(sp.CalledProcessError) as excinfo:
            (
                recipe_path,
                global_variants,
                tool_config,
                render_config,
                rattler_output_dir,
            ) = get_rattler_params(r.recipe_dirs["one"], CONDA, None)

            pkg_paths = conda_recipes.built_package_paths(r.recipe_dirs["one"])

            build.build(
                channels=Config().channels,
                recipe=recipe_path,
                global_variants=global_variants,
                tool_config=tool_config,
                render_config=render_config,
                rattler_output_dir=rattler_output_dir,
                force=False,
                pkg_paths=pkg_paths,
                container_test=False,
                raise_error=True,
            )
        assert "'GITHUB_TOKEN' is undefined" in str(excinfo.value.stdout)
    else:
        # recipe for "one" should fail because GITHUB_TOKEN is not a jinja var.
        with pytest.raises(exceptions.CondaBuildUserError) as excinfo:
            pkg_paths = conda_recipes.built_package_paths(r.recipe_dirs["one"])

            (
                recipe_path,
                global_variants,
                tool_config,
                render_config,
                rattler_output_dir,
            ) = get_rattler_params(r.recipe_dirs["one"], CONDA, None)

            pkg_paths = conda_recipes.built_package_paths(r.recipe_dirs["one"])

            build.build(
                channels=Config().channels,
                recipe=recipe_path,
                global_variants=global_variants,
                tool_config=tool_config,
                render_config=render_config,
                rattler_output_dir=rattler_output_dir,
                force=False,
                pkg_paths=pkg_paths,
                container_test=False,
            )
        assert "'GITHUB_TOKEN' is undefined" in str(excinfo.value)


def test_sandboxed():
    env = {
        "PATH": "/foo/bar",
        "CONDA_ARBITRARY_VAR": "conda-val-here",
        "GITHUB_TOKEN": "asdf",
        "BUILDKITE_TOKEN": "asdf",
    }
    with subproc.sandboxed_env(env):
        print(os.environ)
        assert os.environ["PATH"] == "/foo/bar"
        assert "CONDA_ARBITRARY_VAR" not in os.environ
        assert "GITHUB_TOKEN" not in os.environ
        assert "BUILDKITE_TOKEN" not in os.environ


def test_run_shows_a_single_spinner(monkeypatch):
    """``run`` owns its progress indicator; callers must not add another.

    Rich renders every live display active on a console, so nesting a
    ``Console.status`` around ``run`` used to draw two spinners at once.
    """
    opened = []

    class RecordingStatus:
        def __init__(self, message, **kwargs):
            self.message = message
            opened.append(message)

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

    monkeypatch.setattr(subproc.progress_display, "status", RecordingStatus)

    subproc.run(["echo", "hello"])

    assert opened == ["running"]

    opened.clear()
    subproc.run(["echo", "hello"], status="Building recipe...")
    assert opened == ["Building recipe..."]


def test_run_does_not_spinner_when_streaming_live(monkeypatch):
    """With ``live`` set the streamed output is the progress indicator."""
    opened = []

    class RecordingStatus:
        def __init__(self, message, **_kwargs):
            opened.append(message)

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

    monkeypatch.setattr(subproc.progress_display, "status", RecordingStatus)

    subproc.run(["echo", "hello"], live=True, status="Building recipe...")

    assert opened == []


def test_test_host_env_is_kept_out_of_docker_containers():
    for name in (
        "HOME",
        "XDG_CACHE_HOME",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "CONDARC",
        "CONDA_BLD_PATH",
        "CONDA_PKGS_DIRS",
        "RATTLER_CACHE_DIR",
    ):
        assert subproc.allowed_env_var(name)
        assert not subproc.allowed_env_var(name, docker=True)


def test_env_sandboxing():
    r = Recipes(
        r"""
        one:
          meta.yaml: |
            package:
              name: one
              version: 0.1
          build.sh: |
            #!/bin/bash
            if [[ -z $GITHUB_TOKEN ]]
            then
                exit 0
            else
                echo "\$GITHUB_TOKEN has leaked into the build environment!"
                exit 1
            fi
        """,
        from_string=True,
    )
    r.write_recipes()
    pkg_paths = [
        Path(p) for p in conda_recipes.built_package_paths(r.recipe_dirs["one"])
    ]

    with (
        subproc.temp_env({"GITHUB_TOKEN": "token_here"}),
        keep_packages_clean(pkg_paths),
    ):
        recipe_path, global_variants, tool_config, render_config, rattler_output_dir = (
            get_rattler_params(r.recipe_dirs["one"], CONDA, None)
        )

        build.build(
            channels=Config().channels,
            recipe=recipe_path,
            global_variants=global_variants,
            tool_config=tool_config,
            render_config=render_config,
            rattler_output_dir=rattler_output_dir,
            force=False,
            pkg_paths=pkg_paths,
            container_test=False,
        )

        for pkg in pkg_paths:
            assert pkg.exists()


def test_skip_dependencies(config_fixture):
    r = Recipes(
        """
        one:
          meta.yaml: |
            package:
              name: skip_dependencies_one
              version: 0.1
        two:
          meta.yaml: |
            package:
              name: skip_dependencies_two
              version: 0.1
            requirements:
              build:
                - skip_dependencies_one
                - nonexistent
        three:
          meta.yaml: |
            package:
              name: skip_dependencies_three
              version: 0.1
            requirements:
              build:
                - skip_dependencies_one
              run:
                - skip_dependencies_two
    """,
        from_string=True,
    )
    r.write_recipes()
    pkgs = {}
    for k, v in r.recipe_dirs.items():
        pkgs[k] = conda_recipes.built_package_paths(v)
    all_pkgs = [pkg for group in pkgs.values() for pkg in group]

    for pkg in all_pkgs:
        ensure_missing(pkg)

    recipe_folder: Path = Path(r.basedir)
    config: Config = config_fixture
    recipes: list[RecipePath] = [
        RecipePath(path=p, build_system=CONDA) for p in r.recipe_dirnames
    ]

    with keep_packages_clean(all_pkgs):
        build.build_recipes(
            recipe_folder,
            config,
            recipes,
            force=False,
            container_test=False,
        )
        for pkg in pkgs["one"]:
            assert pkg.exists()
        for pkg in pkgs["two"]:
            assert not pkg.exists()
        for pkg in pkgs["three"]:
            assert not pkg.exists()


def test_build_continues_after_recipe_render_error(monkeypatch, tmp_path, caplog):
    recipe_contents = {
        "broken": 'build:\n  run_exports:\n    - {{ pin_subpackage("missing") }}\n',
        "dependent": "requirements:\n  run:\n    - broken\n",
        "independent": "",
    }
    recipes = []
    for name, extra_sections in recipe_contents.items():
        recipe_dir = tmp_path / name
        recipe_dir.mkdir()
        (recipe_dir / "meta.yaml").write_text(
            f'package:\n  name: {name}\n  version: "1.0"\n{extra_sections}'
        )
        recipes.append(RecipePath(recipe_dir, CONDA))

    build_package = Mock(return_value=build.BuildResult(True, None))
    monkeypatch.setattr(build, "build", build_package)
    monkeypatch.setattr(
        build.graph, "parallel_iter", lambda func, items, _description: map(func, items)
    )
    caplog.set_level(logging.INFO, logger=build.__name__)

    assert not build.build_recipes(
        tmp_path, Config(channels=[]), recipes, keep_old_work=True
    )
    build_package.assert_called_once()
    assert build_package.call_args.kwargs["recipe"].path == tmp_path / "independent"
    assert f"could not render recipe {tmp_path / 'broken'}" in caplog.text
    assert "Didn't find subpackage version info for 'missing'" in caplog.text
    assert f"BUILD SKIP: skipping {tmp_path / 'dependent'}" in caplog.text
    assert f"BUILD SUMMARY: FAILED recipe {tmp_path / 'broken'}" in caplog.text


class TestSubdags:
    def _build(self, recipes_fixture, config_fixture, n_workers, worker_offset):
        recipe_folder: Path = Path(recipes_fixture.basedir)
        config: Config = config_fixture
        recipes: list[RecipePath] = [
            RecipePath(path=p, build_system=CONDA)
            for p in recipes_fixture.recipe_dirnames
        ]

        build.build_recipes(
            recipe_folder,
            config,
            recipes,
            n_workers=n_workers,
            worker_offset=worker_offset,
            container_test=False,
        )

    def test_subdags_out_of_range(self, recipes_fixture, config_fixture):
        with pytest.raises(ValueError):
            self._build(recipes_fixture, config_fixture, 2, 4)


@pytest.mark.skipif(SKIP_DOCKER_TESTS, reason="skipping on osx")
def test_build_empty_extra_container():
    r = Recipes(
        """
        one:
          meta.yaml: |
            package:
              name: one
              version: 0.1
            extra:
              container:
                # empty
        """,
        from_string=True,
    )
    r.write_recipes()
    pkgs = conda_recipes.built_package_paths(r.recipe_dirs["one"])
    recipe_path, global_variants, tool_config, render_config, rattler_output_dir = (
        get_rattler_params(r.recipe_dirs["one"], CONDA, None)
    )

    pkg_paths = [Path(p) for p in pkgs]

    with keep_packages_clean(pkg_paths):
        build_result = build.build(
            channels=Config().channels,
            recipe=recipe_path,
            global_variants=global_variants,
            tool_config=tool_config,
            render_config=render_config,
            force=False,
            rattler_output_dir=rattler_output_dir,
            pkg_paths=pkg_paths,
            container_test=True,
        )
        assert build_result.success
        for pkg in pkg_paths:
            assert pkg.exists()


@pytest.mark.skipif(SKIP_DOCKER_TESTS, reason="skipping on osx")
@pytest.mark.long_running_1
@pytest.mark.xfail
def test_build_container_no_default_gcc(tmp_path):
    r = Recipes(
        """
        one:
          meta.yaml: |
            package:
              name: one
              version: 0.1
            test:
              commands:
                - gcc --version
        """,
        from_string=True,
    )
    r.write_recipes()

    # Tests with the repository's Dockerfile instead of already uploaded images.
    # Copy repository to image build directory so everything is in docker context.
    image_build_dir = tmp_path / "repo"
    src_repo_dir = Path(__file__).parent.parent
    shutil.copytree(src_repo_dir, image_build_dir)
    # Dockerfile will be recreated by RecipeBuilder => extract template and delete file
    dockerfile = image_build_dir / "Dockerfile"
    dockerfile_template = dockerfile.read_text().replace("{", "{{").replace("}", "}}")
    dockerfile.unlink()

    docker_builder = docker_utils.RecipeBuilder(
        dockerfile_template=dockerfile_template,
        use_host_conda_bld=True,
        image_build_dir=image_build_dir,
    )

    pkg_paths = conda_recipes.built_package_paths(r.recipe_dirs["one"])

    recipe_path, global_variants, tool_config, render_config, rattler_output_dir = (
        get_rattler_params(r.recipe_dirs["one"], CONDA, docker_builder)
    )

    try:
        with keep_packages_clean(pkg_paths):
            build_result = build.build(
                channels=Config().channels,
                recipe=recipe_path,
                global_variants=global_variants,
                tool_config=tool_config,
                render_config=render_config,
                rattler_output_dir=rattler_output_dir,
                force=False,
                pkg_paths=pkg_paths,
                docker_builder=docker_builder,
                container_test=False,
            )
            assert build_result.success

            for pkg in pkg_paths:
                assert pkg.exists()
    finally:
        docker_builder.cleanup()


def test_bioconda_pins(caplog, config_fixture):
    """
    htslib currently only provided by bioconda pinnings
    """
    caplog.set_level(logging.DEBUG)
    r = Recipes(
        """
        one:
          meta.yaml: |
            package:
              name: one
              version: 0.1
            requirements:
              run:
                - htslib
        """,
        from_string=True,
    )
    r.write_recipes()

    recipe_folder: Path = Path(r.basedir)
    config: Config = config_fixture
    recipes: list[RecipePath] = [
        RecipePath(path=p, build_system=CONDA) for p in r.recipe_dirnames
    ]

    pkg_paths = [
        p for v in r.recipe_dirs.values() for p in conda_recipes.built_package_paths(v)
    ]

    with keep_packages_clean(pkg_paths):
        build_result = build.build_recipes(
            recipe_folder,
            config,
            recipes,
            force=False,
            container_test=False,
        )
        assert build_result

        for i in pkg_paths:
            assert i.exists()


def test_load_meta_skipping():
    """
    Ensure that a skipped recipe returns no metadata
    """
    r = Recipes(
        """
        one:
          meta.yaml: |
            package:
              name: one
              version: "0.1"
            build:
              skip: true
        """,
        from_string=True,
    )
    r.write_recipes()
    recipe = r.recipe_dirs["one"]
    assert conda_build_bridge.load_all_meta(Path(recipe)) == []


@pytest.mark.parametrize(
    ("target_platform", "expected_subdir"),
    [
        (ContainerPlatform.LINUX_AMD64, PackageSubdir.LINUX_64),
        (ContainerPlatform.LINUX_ARM64, PackageSubdir.LINUX_AARCH64),
        (ContainerPlatform.LINUX_RISCV64, PackageSubdir.LINUX_RISCV64),
    ],
)
def test_load_platform_metas_preserves_complete_target_platform(
    target_platform, expected_subdir
):
    rcp = Recipes(
        """
        one:
          meta.yaml: |
            package:
              name: one
              version: "0.1"
        """,
        from_string=True,
    )
    rcp.write_recipes()

    subdir, metas = conda_recipes._load_platform_metas(
        rcp.recipe_dirs["one"],
        finalize=False,
        target_platform=target_platform,
    )

    assert subdir == expected_subdir
    assert len(metas) == 1
    meta = metas[0]
    assert meta.config.build_subdir == expected_subdir
    assert meta.config.host_subdir == expected_subdir
    assert meta.config.target_subdir == expected_subdir
    assert meta.config.variant["target_platform"] == expected_subdir
    assert Path(api.get_output_file_paths(meta)[0]).parent.name == expected_subdir


def _repository_package(
    channel: str,
    subdir: Subdir,
    build: str,
    *,
    name: str = "samtools",
    version: str = "1.24",
    build_number: int = 1,
) -> PackageRecord:
    return PackageRecord(
        name=name,
        version=version,
        build=build,
        build_number=build_number,
        depends=(),
        channel=Channel(channel),
        subdir=subdir,
    )


def test_filter_existing_packages_queries_rendered_target_subdir(monkeypatch):
    monkeypatch.setattr(RepoData, "config", Config(channels=[Channel("bioconda")]))
    meta = Mock()
    meta.name.return_value = "samtools"
    meta.version.return_value = "1.24"
    meta.build_number.return_value = 1
    meta.build_id.return_value = "h391949c_1"
    meta.noarch = False
    meta.noarch_python = False
    meta.config.host_subdir = PackageSubdir.LINUX_AARCH64
    queried_platforms = []

    def get_packages(_self, query: PackageQuery):
        queried_platforms.append(query.subdirs)
        return []

    monkeypatch.setattr(RepoData, "config", Config(channels=[Channel("bioconda")]))
    monkeypatch.setattr(RepoData, "get_packages", get_packages)

    assert conda_recipes._filter_existing_packages([meta], [Channel("bioconda")]) == (
        [meta],
        [],
        set(),
        {},
    )
    assert queried_platforms == [(PackageSubdir.LINUX_AARCH64, "noarch")]


@pytest.mark.parametrize(
    "local_builds",
    [["h1111111_12"], ["h2222222_12", "h1111111_12"]],
)
def test_divergent_build_error_shows_published_and_local_builds(
    monkeypatch, local_builds
):
    metas = []
    for build_id in local_builds:
        meta = Mock()
        meta.name.return_value = "samtools"
        meta.version.return_value = "1.3.1"
        meta.build_number.return_value = 12
        meta.build_id.return_value = build_id
        meta.noarch = False
        meta.noarch_python = False
        meta.config.host_subdir = PackageSubdir.LINUX_64
        metas.append(meta)
    render = Mock(return_value=(PackageSubdir.LINUX_64, metas))
    monkeypatch.setattr(conda_recipes, "_load_platform_metas", render)
    monkeypatch.setattr(
        RepoData,
        "get_packages",
        lambda *_args, **_kwargs: [
            _repository_package(
                "bioconda",
                PackageSubdir.LINUX_64,
                "h60f3df9_12",
                version="1.3.1",
                build_number=12,
            )
        ],
    )

    with pytest.raises(conda_recipes.DivergentBuildsError) as error:
        conda_recipes.get_package_paths(
            Path("recipes/samtools/1.3.1"), [Channel("bioconda")], force=True
        )

    expected_local = ", ".join(f"samtools-1.3.1-{b}" for b in sorted(local_builds))
    assert str(error.value) == (
        f"published: samtools-1.3.1-h60f3df9_12; locally calculated: {expected_local}"
    )
    render.assert_called_once()


def test_get_package_paths_force_builds_existing_and_logs_force(caplog, monkeypatch):
    meta = Mock()
    meta.name.return_value = "samtools"
    meta.version.return_value = "1.24"
    meta.build_number.return_value = 1
    meta.build_id.return_value = "h391949c_1"
    meta.pkg_fn.return_value = "samtools-1.24-h391949c_1"
    meta.noarch = False
    meta.noarch_python = False
    meta.config.host_subdir = PackageSubdir.LINUX_64
    existing_builds = [
        _repository_package(
            channel="bioconda", subdir=PackageSubdir.LINUX_64, build="h391949c_1"
        )
    ]

    monkeypatch.setattr(RepoData, "config", Config(channels=[Channel("bioconda")]))
    monkeypatch.setattr(
        conda_recipes,
        "_load_platform_metas",
        lambda *_a, **_k: (PackageSubdir.LINUX_64, [meta]),
    )
    monkeypatch.setattr(
        RepoData,
        "get_packages",
        lambda _self, _query: existing_builds,
    )
    monkeypatch.setattr(
        conda_recipes.api,
        "get_output_file_paths",
        lambda m: [f"/tmp/{m.pkg_fn()}.tar.bz2"],
    )

    caplog.set_level(logging.INFO, logger="bioconda_utils.conda.recipes")
    paths = conda_recipes.get_package_paths(
        Path("recipes/samtools"), [Channel("bioconda")], force=True
    )
    assert paths == [Path("/tmp/samtools-1.24-h391949c_1.tar.bz2")]
    assert "FORCE: building samtools-1.24-h391949c_1" in caplog.text
    assert "channel(s) [bioconda]" in caplog.text
    assert "it is not forced" not in caplog.text

    caplog.clear()
    paths = conda_recipes.get_package_paths(
        Path("recipes/samtools"), [Channel("bioconda")], force=False
    )
    assert paths == []
    assert "channel(s) [bioconda]" in caplog.text
    assert "it is not forced" in caplog.text


def test_get_package_paths_reports_channels_per_multi_output(caplog, monkeypatch):
    """Sibling outputs of one recipe must not pool each other's channels.

    ``noarch: python`` outputs of a multi-output recipe all render to the
    ``noarch`` subdir with the same ``pyXY_0`` build string, so a channel
    lookup keyed on ``(subdir, build)`` alone collapses them into one entry
    and every output reports the union of the channels holding its siblings.
    """

    def make_output(name):
        meta = Mock()
        meta.name.return_value = name
        meta.version.return_value = "5.0.0"
        meta.build_number.return_value = 0
        meta.build_id.return_value = "py311_0"
        meta.pkg_fn.return_value = f"{name}-5.0.0-py311_0"
        meta.noarch = True
        meta.noarch_python = False
        meta.config.host_subdir = PackageSubdir.LINUX_64
        return meta

    outputs = [make_output("r-seurat"), make_output("r-seuratdata")]
    # Each output exists in exactly one channel, and not in the same one.
    rows_by_name = {
        "r-seurat": [
            _repository_package(
                "bioconda",
                "noarch",
                "py311_0",
                name="r-seurat",
                version="5.0.0",
                build_number=0,
            )
        ],
        "r-seuratdata": [
            _repository_package(
                "conda-forge",
                "noarch",
                "py311_0",
                name="r-seuratdata",
                version="5.0.0",
                build_number=0,
            )
        ],
    }

    monkeypatch.setattr(
        RepoData,
        "config",
        Config(channels=[Channel("bioconda"), Channel("conda-forge")]),
    )
    monkeypatch.setattr(
        conda_recipes,
        "_load_platform_metas",
        lambda *_a, **_k: ("noarch", outputs),
    )

    def get_packages(_self, query: PackageQuery):
        assert query.names is not None
        return rows_by_name[query.names[0]]

    monkeypatch.setattr(RepoData, "get_packages", get_packages)
    monkeypatch.setattr(
        conda_recipes.api,
        "get_output_file_paths",
        lambda m: [f"/tmp/{m.pkg_fn()}.conda"],
    )

    caplog.set_level(logging.INFO, logger="bioconda_utils.conda.recipes")
    paths = conda_recipes.get_package_paths(
        Path("recipes/r-seurat"),
        [Channel("bioconda"), Channel("conda-forge")],
        force=True,
    )
    assert paths == [
        Path("/tmp/r-seurat-5.0.0-py311_0.conda"),
        Path("/tmp/r-seuratdata-5.0.0-py311_0.conda"),
    ]
    assert (
        "FORCE: building r-seurat-5.0.0-py311_0 "
        "although it is already in channel(s) [bioconda]." in caplog.text
    )
    assert (
        "FORCE: building r-seuratdata-5.0.0-py311_0 "
        "although it is already in channel(s) [conda-forge]." in caplog.text
    )
    # the pooled union the collision used to produce
    assert "channel(s) [bioconda, conda-forge]" not in caplog.text


# must import config_fixture, otherwise this test fails because RepoData can't be instantiated.
def test_check_recipe_skippable_queries_requested_target(monkeypatch, config_fixture):
    meta = Mock()
    meta.name.return_value = "samtools"
    meta.version.return_value = "1.24"
    meta.build_number.return_value = 1
    meta.get_value.return_value = None
    meta.noarch = False
    meta.noarch_python = False
    meta.config.host_subdir = PackageSubdir.LINUX_AARCH64
    loaded_targets = []
    queried_platforms = []

    def load_platform_metas(_recipe, *, finalize, target_platform):
        loaded_targets.append((finalize, target_platform))
        return PackageSubdir.LINUX_AARCH64, [meta]

    def get_packages(_self, query: PackageQuery):
        queried_platforms.append(query.subdirs)
        return []

    monkeypatch.setattr(conda_recipes, "_load_platform_metas", load_platform_metas)
    monkeypatch.setattr(RepoData, "get_packages", get_packages)

    assert not conda_recipes.check_recipe_skippable(
        Path("samtools"),
        [Channel("bioconda")],
        target_platform=ContainerPlatform.LINUX_ARM64,
    )
    assert loaded_targets == [(False, ContainerPlatform.LINUX_ARM64)]
    assert queried_platforms == [(PackageSubdir.LINUX_AARCH64, "noarch")]


@pytest.mark.parametrize("duplicate_channel", [False, True])
def test_check_recipe_skippable_logs_channels_with_build(
    caplog, monkeypatch, duplicate_channel
):
    meta = Mock()
    meta.name.return_value = "samtools"
    meta.version.return_value = "1.24"
    meta.build_number.return_value = 1
    meta.get_value.return_value = None
    meta.noarch = False
    meta.noarch_python = False
    meta.config.host_subdir = PackageSubdir.LINUX_64

    monkeypatch.setattr(
        conda_recipes,
        "_load_platform_metas",
        lambda *_a, **_k: (PackageSubdir.LINUX_64, [meta]),
    )
    monkeypatch.setattr(
        RepoData,
        "config",
        Config(channels=[Channel("bioconda"), Channel("conda-forge")]),
    )
    rows = [_repository_package("conda-forge", PackageSubdir.LINUX_64, "h123_1")]
    if duplicate_channel:
        rows.append(_repository_package("bioconda", PackageSubdir.LINUX_64, "h123_1"))
    monkeypatch.setattr(
        RepoData,
        "get_packages",
        lambda _self, _query: rows,
    )

    caplog.set_level(logging.INFO, logger="bioconda_utils.conda.recipes")
    assert conda_recipes.check_recipe_skippable(
        Path("samtools"),
        [Channel("bioconda"), Channel("conda-forge")],
        target_platform=None,
    )
    expected_channels = "bioconda, conda-forge" if duplicate_channel else "conda-forge"
    assert f"channel(s) [{expected_channels}]" in caplog.text

    # A second distinct build remains a second variant, even in the same subdir.
    rows.append(_repository_package("conda-forge", PackageSubdir.LINUX_64, "h456_1"))
    assert not conda_recipes.check_recipe_skippable(
        Path("samtools"),
        [Channel("bioconda"), Channel("conda-forge")],
    )


def test_native_platform_skipping(config_fixture):
    expections = (
        # Don't skip linux-x86 for any recipes
        ("one", "linux-64", False),
        ("two", "linux-64", False),
        ("three", "linux-64", False),
        ("four", "linux-64", False),
        # Skip recipes without linux aarch64 enable on linux-aarch64 platform
        ("one", "linux-aarch64", True),
        ("three", "linux-aarch64", True),
        # Don't skip recipes with linux aarch64 enable on linux-aarch64 platform
        ("two", "linux-aarch64", False),
        ("four", "linux-aarch64", False),
        ("one", "osx-arm64", True),
        ("two", "osx-arm64", True),
        ("three", "osx-arm64", False),
        ("four", "osx-arm64", False),
        ("one", "linux-riscv64", True),
        ("two", "linux-riscv64", True),
        ("four", "linux-riscv64", True),
        ("five", "linux-riscv64", False),
    )
    r = Recipes(
        """
        one:
          meta.yaml: |
            package:
              name: one
              version: "0.1"
        two:
          meta.yaml: |
            package:
              name: two
              version: "0.1"
            extra:
              additional-platforms:
                - linux-aarch64
        three:
          meta.yaml: |
            package:
              name: three
              version: "0.1"
            extra:
              additional-platforms:
                - osx-arm64
        four:
          meta.yaml: |
            package:
              name: four
              version: "0.1"
            extra:
              additional-platforms:
                - linux-aarch64
                - osx-arm64
        five:
          meta.yaml: |
            package:
              name: five
              version: "0.1"
            extra:
              additional-platforms:
                - linux-riscv64
        """,
        from_string=True,
    )
    r.write_recipes()
    for recipe_name, platform, result in expections:
        recipe_folder = r.recipe_dirs[recipe_name].parent
        recipe_path: RecipePath = RecipePath(
            path=r.recipe_dirs[recipe_name], build_system=CONDA
        )
        assert (
            build.should_skip_platform(
                Path(recipe_folder),
                recipe_path,
                PackageSubdir(platform),
            )
            == result
        )

    # When osx-64 is not in primary_platforms, it requires opt-in
    assert build.should_skip_platform(
        r.recipe_dirs["one"].parent,
        RecipePath(path=r.recipe_dirs["one"], build_system=CONDA),
        PackageSubdir.OSX_64,
        primary_platforms=[PackageSubdir.LINUX_64],
    )
    assert not build.should_skip_platform(
        r.recipe_dirs["one"].parent,
        RecipePath(path=r.recipe_dirs["one"], build_system=CONDA),
        PackageSubdir.LINUX_64,
        primary_platforms=[PackageSubdir.LINUX_64],
    )
    # If recipe opts into osx-64, it is not skipped even when osx-64 is non-primary
    r_osx_optin = Recipes(
        """
        osx_pkg:
          meta.yaml: |
            package:
              name: osx_pkg
              version: "0.1"
            extra:
              additional-platforms:
                - osx-64
        """,
        from_string=True,
    )
    r_osx_optin.write_recipes()
    assert not build.should_skip_platform(
        r_osx_optin.recipe_dirs["osx_pkg"].parent,
        RecipePath(path=r_osx_optin.recipe_dirs["osx_pkg"], build_system=CONDA),
        PackageSubdir.OSX_64,
        primary_platforms=[PackageSubdir.LINUX_64],
    )


def test_variants(tmp_path):
    """
    Multiple variants should return multiple metadata
    """
    r = Recipes(
        """
        one:
          meta.yaml: |
            package:
              name: one
              version: "0.1"
            requirements:
              build:
                - mypkg {{ mypkg }}
        """,
        from_string=True,
    )
    r.write_recipes()
    recipe = r.recipe_dirs["one"]

    # Write a temporary conda_build_config.yaml that we'll point the config
    # object to:
    tmp = tmp_path / "conda_build_config.yaml"
    tmp.write_text(
        dedent("""
            mypkg:
              - 1.0
              - 2.0
            """)
    )
    config = conda_build_bridge.load_conda_build_config()
    config.exclusive_config_files = [str(tmp)]

    try:
        assert len(conda_build_bridge.load_all_meta(Path(recipe), config)) == 2
    finally:
        r.cleanup()


def test_load_conda_build_config_reads_pinnings_from_env_root(monkeypatch, tmp_path):
    env_root = tmp_path / "env"
    env_root.mkdir()
    (env_root / "conda_build_config.yaml").write_text("{}\n")
    monkeypatch.setattr(conda_build_bridge, "env_root", lambda: env_root)

    config = conda_build_bridge.load_conda_build_config()

    assert config.exclusive_config_files[0] == str(env_root / "conda_build_config.yaml")
    # The packaged config is resolved relative to the bioconda_utils package,
    # independent of the working directory the interpreter was started from.
    packaged = Path(config.exclusive_config_files[1])
    assert packaged.name == "conda_build_config.yaml"
    assert packaged.is_file()


@pytest.mark.long_running_2
def test_cb3_outputs(config_fixture):
    r = Recipes(
        """
        one:
          meta.yaml: |
            package:
              name: one
              version: "0.1"

            outputs:
              - name: libone
              - name: py-one
                requirements:
                  - {{ pin_subpackage('libone', exact=True) }}
                  - python  {{ python }}

        """,
        from_string=True,
    )
    r.write_recipes()
    r.recipe_dirs["one"]

    recipe_folder: Path = Path(r.basedir)
    config: Config = config_fixture
    recipes: list[RecipePath] = [
        RecipePath(path=p, build_system=CONDA) for p in r.recipe_dirnames
    ]

    pkg_paths = [
        p for v in r.recipe_dirs.values() for p in conda_recipes.built_package_paths(v)
    ]

    with keep_packages_clean(pkg_paths):
        build_result = build.build_recipes(
            recipe_folder,
            config,
            recipes,
            force=False,
            container_test=False,
        )
        assert build_result

        for i in pkg_paths:
            assert i.exists()


@pytest.mark.long_running_2
def test_compiler(config_fixture):
    r = Recipes(
        """
        one:
          meta.yaml: |
            package:
              name: one
              version: 0.1
            requirements:
              build:
                - {{ compiler('c') }}
              host:
                - python
              run:
                - python
        """,
        from_string=True,
    )
    r.write_recipes()

    recipe_folder: Path = Path(r.basedir)
    config: Config = config_fixture
    recipes: list[RecipePath] = [
        RecipePath(path=p, build_system=CONDA) for p in r.recipe_dirnames
    ]

    pkg_paths = [
        p for v in r.recipe_dirs.values() for p in conda_recipes.built_package_paths(v)
    ]

    with keep_packages_clean(pkg_paths):
        build_result = build.build_recipes(
            recipe_folder,
            config,
            recipes,
            force=False,
            container_test=False,
        )
        assert build_result

        for i in pkg_paths:
            assert i.exists()


@pytest.mark.long_running_2
def test_nested_recipes(config_fixture):
    """
    Test get_recipes ability to identify different nesting depths of recipes
    """
    r = Recipes(
        """
        shallow:
            meta.yaml: |
                package:
                    name: shallow
                    version: "0.1"
            build.sh: |
                #!/bin/bash
                echo "Shallow Created"
                pwd
        normal/normal:
            meta.yaml: |
                package:
                    name: normal
                    version: "0.1"
                build:
                    skip: true
                requirements:
                    build:
                        - python 3.6
            build.sh: |
                #!/bin/bash
                echo "Testing build.sh through python"
                python -h
        deep/deep/deep:
            meta.yaml: |
                package:
                    name: deep
                    version: "0.1"
                requirements:
                    build:
                        - python
                    run:
                        - python
            build.sh: |
                #!/bin/bash
                ## Empty script
        F/I/V/E/deep:
            meta.yaml: |
                package:
                    name: fivedeep
                    version: "0.1"
                requirements:
                    build:
                        - python 3.6
                    run:
                        - python 3.6
        """,
        from_string=True,
    )
    r.write_recipes()

    recipe_folder: Path = Path(r.basedir)
    config: Config = config_fixture
    recipes: list[RecipePath] = [
        RecipePath(path=p, build_system=CONDA) for p in r.recipe_dirnames
    ]
    pkg_paths = [
        p for v in r.recipe_dirs.values() for p in conda_recipes.built_package_paths(v)
    ]

    with keep_packages_clean(pkg_paths):
        build_results = build.build_recipes(
            recipe_folder,
            config,
            recipes,
            force=False,
            container_test=False,
        )
        assert build_results

        assert len(list(_recipes.get_recipes(Path(r.basedir)))) == 4

        for i in pkg_paths:
            assert i.exists()


@pytest.mark.skipif(SKIP_NOT_OSX, reason="osx-only test")
def test_conda_build_sysroot(config_fixture):
    """
    Test if CONDA_BUILD_SYSROOT is empty/unset and correctly set after compiler activation.
    """
    # conda-build >=3.18.0 sets CONDA_BUILD_SYSROOT to a hard-coded default path.
    # We clear its value in our bioconda_utils/conda_build_config.yaml.
    # With CONDA_BUILD_SYSROOT being empty, the activation script of clang_osx-64
    # can set it to a valid path.
    r = Recipes(
        """
        sysroot_var_is_unset_or_empty_without_c_compiler:
          meta.yaml: |
            package:
              name: sysroot_var_is_unset_or_empty_without_c_compiler
              version: 0.1
            build:
              script: '[ -z "${CONDA_BUILD_SYSROOT:-}" ]'
        sysroot_is_existing_directory_with_c_compiler:
          meta.yaml: |
            package:
              name: sysroot_is_existing_directory_with_c_compiler
              version: 0.1
            build:
              script: 'test -d "${CONDA_BUILD_SYSROOT}"'
            requirements:
              build:
                - {{ compiler('c') }}
        """,
        from_string=True,
    )
    r.write_recipes()

    recipe_folder: Path = Path(r.basedir)
    config: Config = config_fixture
    recipes: list[RecipePath] = [
        RecipePath(path=p, build_system=CONDA) for p in r.recipe_dirnames
    ]

    pkg_paths = [
        p for v in r.recipe_dirs.values() for p in conda_recipes.built_package_paths(v)
    ]

    with keep_packages_clean(pkg_paths):
        build_result = build.build_recipes(
            recipe_folder,
            config,
            recipes,
            force=False,
            container_test=False,
        )
        assert build_result

        for i in pkg_paths:
            assert i.exists()


@pytest.mark.long_running_1
def test_skip_unsatisfiable_pin_compatible(config_fixture):
    """
    Test unsatisfiable variants which are skipped get filtered out.
    """
    r = Recipes(
        """
        one:
          meta.yaml: |
            package:
              name: one
              version: 0.2
        two:
          meta.yaml: |
            package:
              name: two
              version: 0.1
            build:
              skip: True  # [one == '0.1']
            requirements:
              host:
                - one
                - one >=0.2
              run:
                - {{ pin_compatible('one') }}
          conda_build_config.yaml: |
            one:
              - 0.1
              - 0.2
        """,
        from_string=True,
    )
    r.write_recipes()

    recipe_folder: Path = Path(r.basedir)
    config: Config = config_fixture

    pkg_paths = conda_recipes.built_package_paths(r.recipe_dirs["one"])
    with keep_packages_clean(pkg_paths):
        build_result = build.build_recipes(
            recipe_folder,
            config,
            [RecipePath(path=r.recipe_dirs["one"], build_system=CONDA)],
            force=False,
            container_test=False,
        )
        assert build_result
        assert len(conda_build_bridge.load_all_meta(r.recipe_dirs["two"])) == 1
        for pkg in pkg_paths:
            assert pkg.exists()


@pytest.mark.parametrize("container_test", PARAMS, ids=IDS)
@pytest.mark.parametrize("pkg_format", ["1", "2"])
def test_pkg_test_conda_package_format(
    config_fixture, pkg_format, container_test, tmp_path, monkeypatch
):
    """
    Running a mulled-build test with .tar.bz2/.conda package formats
    """
    # ("1" is .tar.bz2 and "2" is .conda)
    try:
        cc_conda_build = importlib.import_module(
            "conda_build.conda_interface"
        ).cc_conda_build
    except ImportError:
        pass
    else:
        monkeypatch.setitem(cc_conda_build, "pkg_format", pkg_format)
    from conda.base.context import context

    monkeypatch.setitem(context.conda_build, "pkg_format", pkg_format)
    condarc = Path(tmp_path, ".condarc")
    condarc.write_text(f"conda_build:\n  pkg_format: {pkg_format}\n")
    monkeypatch.setenv("CONDARC", str(condarc))
    monkeypatch.setattr(
        subproc, "ENV_VAR_WHITELIST", ["CONDARC", *subproc.ENV_VAR_WHITELIST]
    )

    r = Recipes(
        """
        one:
          meta.yaml: |
            package:
              name: one
              version: 1.1
            build:
              script:
               - touch "${PREFIX}/one-file"
            test:
              commands:
                - test -f "${PREFIX}/one-file"
        """,
        from_string=True,
    )
    r.write_recipes()
    docker_builder = None
    if container_test:
        # Override conda_build.pkg_format in build_script_template.
        build_script_template = re.sub(
            "^(conda config.*)",
            f"conda config --set conda_build.pkg_format {pkg_format}\n\\1",
            docker_utils.BUILD_SCRIPT_TEMPLATE,
            count=1,
            flags=re.MULTILINE,
        )
        docker_builder = docker_utils.RecipeBuilder(
            use_host_conda_bld=True,
            docker_base_image=BUILD_ENV_IMAGE,
            build_script_template=build_script_template,
        )

    recipe_folder: Path = Path(r.basedir)
    config: Config = config_fixture
    recipes: list[RecipePath] = [
        RecipePath(path=p, build_system=CONDA) for p in r.recipe_dirnames
    ]
    pkg_paths = [
        p for v in r.recipe_dirs.values() for p in conda_recipes.built_package_paths(v)
    ]

    try:
        with keep_packages_clean(pkg_paths):
            build_result = build.build_recipes(
                recipe_folder,
                config,
                recipes,
                docker_builder=docker_builder,
                container_test=container_test,
            )
            assert build_result

            for pkg_file in pkg_paths:
                assert pkg_file.name.endswith(
                    {"1": ".tar.bz2", "2": ".conda"}[pkg_format]
                )
                assert pkg_file.exists()
    finally:
        if docker_builder is not None:
            docker_builder.cleanup()


def test_rattler_recipe(config_fixture):
    r = Recipes(
        """
        one:
          recipe.yaml: |
            context:
              version: "1.0.0"

            package:
              name: hello-world
              version: ${{ version }}

            build:
              number: 0
              script:
                - mkdir -p $PREFIX/bin
                - echo '#!/bin/bash' > $PREFIX/bin/hello
                - echo 'echo "Hello, World!"' >> $PREFIX/bin/hello
                - chmod +x $PREFIX/bin/hello

            tests:
              - script:
                  - hello

            about:
              summary: A simple hello world package
              license: MIT
        """,
        from_string=True,
    )
    r.write_recipes()
    docker_builder = None

    recipe_folder: Path = Path(r.basedir)
    config: Config = config_fixture
    recipes: list[RecipePath] = [
        RecipePath(path=Path(p), build_system=RATTLER) for p in r.recipe_dirnames
    ]
    rattler_output_dir = get_rattler_params(
        r.recipe_dirs["one"], RATTLER, docker_builder
    )[4]

    try:
        build_result = build.build_recipes(
            recipe_folder,
            config,
            recipes,
            docker_builder=docker_builder,
            container_test=False,
        )
        assert build_result
    finally:
        for pkg in Path(rattler_output_dir).rglob("hello-world-*.conda"):
            pkg.unlink(missing_ok=True)
        r.cleanup()


def test_validate_config_smoke():
    """Minimal config that satisfies schema types should validate without error."""
    cfg = {
        "channels": ["conda-forge", "bioconda"],
        "docker_image": "quay.io/bioconda/bioconda-utils",
        "upload_channel": "bioconda",
        "conda_build_version": "3.28.4",
        "blacklists": [],
    }
    # Should not raise
    validate_config(cfg)


@pytest.mark.parametrize(
    "primary_platforms",
    [None, [], ["linx-64"], ["linux-64", "linux-64"]],
)
def test_validate_config_rejects_invalid_primary_platforms(primary_platforms):
    with pytest.raises(ValidationError):
        validate_config({"primary_platforms": primary_platforms})


@pytest.mark.parametrize("platform", PackageSubdir)
def test_validate_config_accepts_every_package_subdir(platform):
    validate_config({"primary_platforms": [platform.value]})


def test_normalize_config_applies_defaults_without_mutating_input():
    config = {
        "blacklists": ["blacklists/temporary.txt"],
    }

    normalized = normalize_config(config)

    assert isinstance(normalized, Config)
    assert config == {
        "blacklists": ["blacklists/temporary.txt"],
    }
    assert normalized == Config(blacklists=[Path("blacklists/temporary.txt")])


def test_normalize_config_converts_blacklists_to_paths_without_base_dir():
    """Consumers read blacklists as Path, so normalization must produce Path
    even for a raw config dict that has no config file to resolve against."""
    normalized = normalize_config({"blacklists": ["blacklists/temporary.txt"]})

    assert normalized.blacklists == [Path("blacklists/temporary.txt")]


def test_normalize_config_resolves_blacklists_against_base_dir(tmp_path):
    normalized = normalize_config(
        {"blacklists": ["blacklists/temporary.txt"]}, base_dir=tmp_path
    )

    assert normalized.blacklists == [tmp_path / "blacklists/temporary.txt"]


def test_skiplist_accepts_normalized_config_with_blacklists(tmp_path, monkeypatch):
    """Normalization must give Skiplist Path values for blacklist entries.

    Blacklist lines are repo-relative and the recipe folder is given relative
    too, matching how bioconda-recipes configures both.
    """
    monkeypatch.chdir(tmp_path)
    (tmp_path / "recipes").mkdir()
    blacklist = tmp_path / "blacklists.txt"
    blacklist.write_text("recipes/one\nrecipes/two\n", encoding="utf-8")

    config = normalize_config({"blacklists": ["blacklists.txt"]})

    skiplist = Skiplist(config, Path("recipes"))

    assert skiplist.global_list == {Path("one"), Path("two")}


def test_normalize_config_custom_primary_platforms():
    config = {
        "primary_platforms": ["linux-64"],
    }

    normalized = normalize_config(config)

    assert normalized.primary_platforms == [PackageSubdir.LINUX_64]


def test_build_recipes_registers_normalized_config(monkeypatch):
    class ConfigObserved(Exception):
        pass

    expected_config = normalize_config({"channels": []})
    registered = []

    def register_config(config):
        registered.append(config)

    def observe_config(config, _recipe_folder):
        assert config is expected_config
        assert config.requirements is None
        assert registered == [config]
        raise ConfigObserved

    monkeypatch.setattr(RepoData, "register_config", register_config)
    monkeypatch.setattr(build, "Skiplist", observe_config)

    with pytest.raises(ConfigObserved):
        build.build_recipes(
            Path("recipes"),
            expected_config,
            [RecipePath(Path("example"), BuildSystem.CONDA)],
        )


def test_load_config_registers_config_after_resolving_paths(monkeypatch, tmp_path):
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        "blacklists:\n  - blacklists/temporary.txt\n",
        encoding="utf-8",
    )

    registered = []
    monkeypatch.setattr(
        RepoData,
        "register_config",
        lambda config: registered.append(replace(config)),
    )

    config = load_config(config_path)

    assert config.blacklists == [tmp_path / "blacklists/temporary.txt"]
    assert config.channels == [Channel("conda-forge"), Channel("bioconda")]
    assert config.primary_platforms == [PackageSubdir.LINUX_64, PackageSubdir.OSX_64]
    assert registered == [config]


def test_recipe_path_renders_as_path_in_logs(caplog):
    """RecipePath must not leak its tuple repr into log messages."""
    recipe = RecipePath(path=Path("recipes/samtools/1.7"), build_system=CONDA)

    with caplog.at_level(logging.INFO):
        logging.getLogger("test").info("Nothing to be done for recipe %s", recipe)

    assert "Nothing to be done for recipe recipes/samtools/1.7" in caplog.text
    assert "build_system" not in caplog.text
    # the tuple repr is still available for debugging
    assert "build_system" in repr(recipe)


def test_format_recipes_renders_collections():
    recipes = [
        RecipePath(path=Path("recipes/htslib/1.19"), build_system=CONDA),
        RecipePath(path=Path("recipes/samtools/1.7"), build_system=RATTLER),
    ]

    assert format_recipes(recipes) == "recipes/htslib/1.19, recipes/samtools/1.7"
    assert format_recipes(recipes, separator="\n") == (
        "recipes/htslib/1.19\nrecipes/samtools/1.7"
    )
    assert format_recipes([]) == ""


def test_load_meta_fast_allows_duplicate_keys(tmp_path):
    recipe_dir = tmp_path / "recipe"
    recipe_dir.mkdir()
    meta_path = recipe_dir / "meta.yaml"
    meta_path.write_text(
        "package:\n"
        "  name: test-pkg\n"
        "  version: '1.0'\n"
        "source:\n"
        "  url: http://example.com/linux.tar.gz  # [linux]\n"
        "  url: http://example.com/osx.tar.gz    # [osx]\n"
        "build:\n"
        "  number: 0\n"
        "  skip: true  # [osx]\n"
        "  skip: true  # [win]\n",
        encoding="utf-8",
    )
    meta, loaded_recipe = conda_build_bridge.load_meta_fast(Path(recipe_dir))
    assert meta["package"]["name"] == "test-pkg"
    assert meta["build"]["number"] == 0
    assert loaded_recipe == recipe_dir


@pytest.mark.parametrize(
    "value, expected",
    [
        (" bioconda/ ", "bioconda"),
        (" https://example.org/channel/// ", "https://example.org/channel"),
        ("file:///tmp/channel/", "file:///tmp/channel"),
    ],
)
def test_channel_normalizes_names_and_urls(value, expected):
    assert Channel(value) == expected


@pytest.mark.parametrize("value", ["", "  ", " / "])
def test_channel_rejects_empty_names(value):
    with pytest.raises(ValueError, match="must not be empty"):
        Channel(value)


def test_normalize_config_normalizes_and_deduplicates_channels():
    config = {
        "channels": [" bioconda/ ", "conda-forge", "bioconda"],
        "upload_channel": " bioconda/ ",
    }
    normalized = normalize_config(config)

    assert normalized.channels == ["bioconda", "conda-forge"]
    assert normalized.upload_channel == "bioconda"
    assert config["channels"] == [" bioconda/ ", "conda-forge", "bioconda"]


@pytest.mark.parametrize("key", ["channels", "upload_channel"])
def test_normalize_config_rejects_blank_channels(key):
    value = ["  "] if key == "channels" else "  "
    with pytest.raises(ValueError, match="must not be empty"):
        normalize_config({key: value})
