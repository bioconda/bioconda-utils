"""Bioconda Utils command-line interface built with Typer.

Exact text results are written through :func:`_write_output` (streaming graph
serializers receive stdout directly). Human-facing reports use Rich on stdout,
while logs, progress, and errors use stderr.
"""

from __future__ import annotations

# Workaround for spurious numpy warning message
# ".../importlib/_bootstrap.py:219: RuntimeWarning: numpy.dtype size \
# changed, may indicate binary incompatibility. Expected 96, got 88"
import importlib
import logging
import os
import re
import shlex
import sys
import warnings
from collections import Counter, defaultdict
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Literal

import typer
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text

from . import __version__ as VERSION
from ._types import (
    ALL_CONTAINER_PLATFORMS,
    ALL_PACKAGE_SUBDIRS,
    ArtifactSource,
    BuildFailureOutputFormat,
    Channel,
    Config,
    ContainerPlatform,
    PackageSubdir,
    QuayUploadTarget,
    package_subdir_to_container_platform,
    parse_quay_upload_target,
)
from .containers.pkg_test import CREATE_ENV_IMAGE
from .support.logsetup import console as report_console
from .support.logsetup import ellipsize_recipes, progress_display, setup_logger
from .support.logsetup import err_console as error_console

if TYPE_CHECKING:
    # Annotation-only: imported lazily inside the functions that need it.
    from networkx import DiGraph

    from ._types import RecipePath
    from .githandler import GitRange

warnings.filterwarnings("ignore", message="numpy.dtype size changed")

# Everything else a command needs -- networkx, conda-build,
# PyGithub, aiohttp, the repo/graph/config helpers -- is imported inside the
# command bodies below. Rendering ``--help`` only requires the command
# callables and the parameter types above, so importing the rest eagerly made
# every invocation pay about a second for modules it never used.


def is_stable_version(version: str) -> bool:
    return re.match(r"^\d+\.\d+\.\d+$", version) is not None


def extract_stable_version(version: str) -> str:
    match = re.match(r"^(\d+\.\d+\.\d+)", version)
    if match is None:
        raise ValueError(f"Could not extract stable version from {version}")
    return match.group(1)


def _docker_build_image(
    explicit_image: str | None, target_platform: ContainerPlatform | None
) -> str:
    """Resolve the build image and check availability before recipe rendering."""
    import subprocess

    from .containers import docker_utils

    override = explicit_image or os.getenv("BUILD_ENV_IMAGE")
    image = override or (
        f"quay.io/bioconda/bioconda-utils-build-env-cos7:{extract_stable_version(VERSION)}"
    )
    # Docker can pull on demand, but that would fail after expensive host-side
    # rendering. Check once here so missing development images get useful guidance.
    try:
        docker_utils.ensure_build_image(image, target_platform)
    except subprocess.CalledProcessError:
        if override or is_stable_version(VERSION):
            raise
        platform_arg = f" {target_platform}" if target_platform else ""
        logger.error(
            f"Could not obtain Docker build image {image}. "
            f"Run `just docker-image{platform_arg}` from your bioconda-utils "
            "checkout to build it locally, or specify --docker-base-image "
            "(or BUILD_ENV_IMAGE). Check the Docker error above for details."
        )
        raise typer.Exit(code=1) from None
    return image


app = typer.Typer(
    help="Utilities for building and maintaining Bioconda recipes.",
    no_args_is_help=True,
    pretty_exceptions_show_locals=False,
    rich_markup_mode="markdown",
)
logger = logging.getLogger(__name__)


def _write_output(text: str) -> None:
    """Write an exact command result to stdout.

    Use this for serialized formats and line-oriented output consumed by
    another command. Human-facing reports use ``report_console`` instead;
    logs, progress, and errors belong on stderr.
    """
    sys.stdout.write(text)


def _dot_quote(label: str) -> str:
    """Quote a string for use as a DOT node identifier."""
    escaped = label.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _write_dot(dag: DiGraph) -> None:
    """Serialize a package DAG as DOT (Graphviz) to stdout.

    Nodes are package names, used directly as (quoted) node identifiers.

    Deliberately dependency-free: ``networkx.drawing.nx_pydot.write_dot``
    needs pydot, which on conda-forge hard-depends on graphviz and its GUI
    stack -- GTK3, X11, Wayland, cups, librsvg, pango, cairo, fontconfig and
    a font set: 63 packages / 35 MB download *per platform* (measured
    2026-10-23). Because runtime deps ship in
    ``bioconda_utils-requirements.txt``, that cost lands in the CI build
    docker images and every user environment. bioconda-utils uses none of
    pydot's features (parsing DOT, attributed graphs, rendering); it only
    emits this flat quoted edge list. Revisit pydot only if dot output ever
    needs graph attributes or styling.
    """
    _write_output("digraph {\n")
    for node in dag.nodes:
        _write_output(f"  {_dot_quote(str(node))};\n")
    for source, target in dag.edges:
        _write_output(f"  {_dot_quote(str(source))} -> {_dot_quote(str(target))};\n")
    _write_output("}\n")


# A package is the name of the software package, like `bowtie`.
#
# A recipe is the path to the recipe of one version of a package, like
# `recipes/bowtie` or `recipes/bowtie/1.0.1`.

LogLevel = Literal["debug", "info", "warning", "error", "critical"]
PackagePatterns = list[str]

# Shared CLI parameter type aliases


def _validate_path_exists(value: Path) -> Path:
    if not value.exists():
        raise typer.BadParameter(f"path '{value}' does not exist")
    return value


def _parse_quay_upload_target(value: str | None) -> QuayUploadTarget | None:
    try:
        return parse_quay_upload_target(value)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc


def _parse_channels(values: list[str] | None) -> list[Channel] | None:
    return None if values is None else [Channel(value) for value in values]


def _resolve_image_records_dir(
    records: Path | None, upload_target: QuayUploadTarget | None
) -> Path | None:
    if records:
        return records
    if upload_target:
        from .containers.container_manifests import DEFAULT_MULLED_RECORDS_DIR

        return DEFAULT_MULLED_RECORDS_DIR
    return None


def _validate_positive_int(value: int) -> int:
    if value < 1:
        raise typer.BadParameter("must be a positive integer")
    return value


def _error_on_missing_packages(recipe_folder: Path, packages: list[str] | None) -> None:
    """Error when an explicitly supplied ``--packages`` pattern matches nothing.

    Patterns match recipe folder names, so an unmatched pattern is almost
    always a typo that would otherwise silently become an empty, but
    successful, run. Recipes that exist but are skiplisted are unaffected:
    filtering them out happens later and remains a non-error.
    """
    if packages is None:
        return
    from .recipes import get_recipes as find_recipes

    unmatched = [p for p in packages if not any(find_recipes(recipe_folder, [p]))]
    if unmatched:
        raise typer.BadParameter(
            "no recipe directories match: "
            + ", ".join(repr(p) for p in unmatched)
            + ". Patterns match recipe folder names (e.g. 'bwa' or 'bwa*'), "
            "not package names",
            param_hint="--packages",
        )


def _parse_git_range(value: str) -> GitRange:
    from .githandler import GitRange

    try:
        return GitRange.parse(value)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc


def _parse_git_range_if_needed(git_range: str | None) -> GitRange | None:
    if git_range is None:
        return None
    return _parse_git_range(git_range)


def _container_platform_for_build(
    platform: PackageSubdir | None, docker: bool
) -> ContainerPlatform | None:
    if platform is None:
        return None
    if not docker:
        raise typer.BadParameter("requires --docker", param_hint="--platform")
    try:
        return package_subdir_to_container_platform(platform)
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="--platform") from exc


def _handle_pdb_exception(command_name: str, pdb: bool) -> bool:
    """Log exception and optionally enter debugger.

    Returns True if pdb was entered (caller should return),
    False if caller should re-raise.
    """
    logger.exception(f"{command_name} command failed")
    if pdb:
        importlib.import_module("pdb").post_mortem()
        return True
    return False


LoglevelOpt = Annotated[
    LogLevel,
    typer.Option(
        "--loglevel", help="Set logging level (debug, info, warning, error, critical)"
    ),
]
LogfileOpt = Annotated[Path | None, typer.Option("--logfile", help="Write log to file")]
LogfileLevelOpt = Annotated[
    LogLevel, typer.Option("--logfile-level", help="Log level for log file")
]
CacheOpt = Annotated[
    Path | None,
    typer.Option(
        "--cache",
        help="Shared cache directory for repodata, recipe graphs, upstream downloads, rattler-build downloads, and Docker build caches (default: platform/XDG cache directory).",
    ),
]
RefreshRepodataOpt = Annotated[
    bool,
    typer.Option(
        "--refresh-repodata", help="Refresh the cached repositories needed by this run."
    ),
]


def _configure_caches(directory: Path | None, refresh: bool) -> None:
    from .conda.repodata import RepoData
    from .support.caching import configure_cache_root

    if directory is not None:
        directory = directory.expanduser()
        if directory.exists() and not directory.is_dir():
            raise typer.BadParameter(
                "Cache path must be a directory", param_hint="--cache"
            )
    configure_cache_root(directory)
    RepoData.configure_cache(refresh=refresh)


RecipeFolderArg = Annotated[
    Path,
    typer.Argument(
        help="Path to folder containing recipes (default: recipes/)",
        callback=_validate_path_exists,
    ),
]
ConfigArg = Annotated[
    Path,
    typer.Argument(
        help="Path to Bioconda config (default: config.yml)",
        callback=_validate_path_exists,
    ),
]
# Lint defers path validation so --list-checks can run without a recipe checkout.
LintRecipeFolderArg = Annotated[
    Path,
    typer.Argument(help="Path to folder containing recipes (default: recipes/)"),
]
LintConfigArg = Annotated[
    Path,
    typer.Argument(help="Path to Bioconda config (default: config.yml)"),
]
ThreadsOpt = Annotated[
    int,
    typer.Option(
        "-t",
        "--threads",
        help="Limit maximum number of processes used.",
        callback=_validate_positive_int,
    ),
]
PackagesOpt = Annotated[
    list[str] | None,
    typer.Option(
        "--packages",
        help="Package name(s) or glob pattern(s) matching recipe folder names. "
        "Can be specified more than once. A pattern that matches no recipe "
        "folder is an error.",
    ),
]
PdbOpt = Annotated[
    bool, typer.Option("-P", "--pdb", help="Drop into debugger on exception")
]
GitRangeOpt = Annotated[
    str | None,
    typer.Option(
        "--git-range",
        metavar="BASE[...REF]",
        help=(
            "Select changes on REF since its merge base with BASE. "
            "BASE alone means BASE...HEAD."
        ),
    ),
]
UseExistingAuthOpt = Annotated[
    bool,
    typer.Option(
        "--use-existing-auth",
        help="Use existing Docker or skopeo registry authentication when Quay credentials are unset.",
    ),
]
ImageRecordsDirOpt = Annotated[
    Path | None,
    typer.Option(
        "--image-records-dir",
        metavar="DIR",
        help=(
            "DIR for one JSONL image record per uploaded image; consumed by "
            "the create-mulled-manifests command. Defaults to "
            "~/.local/share/bioconda-utils/mulled-records/ when "
            "--container-upload-target is set."
        ),
    ),
]


def get_recipes_to_build(git_range: GitRange, recipe_folder: Path) -> list[Path]:
    """Gets list of modified recipes according to git_range and blacklist

    See `BiocondaRepoMixin.get_recipes_to_build()`.

    Arguments:
      git_range: Base and ref whose merge-base-to-ref changes are selected.
    Returns:
      List of recipes for which meta.yaml or build.sh was modified or
      which were unblacklisted.
    """
    from .githandler import BiocondaRepo

    repo = BiocondaRepo(recipe_folder)
    repo_recipes_folder = getattr(repo, "recipes_folder", Path("recipes"))

    def anchor(recipe: Path) -> Path:
        """Make git's repo-relative paths consistent with recipe_folder."""
        try:
            relative = recipe.relative_to(repo_recipes_folder)
        except ValueError:
            return recipe
        return recipe_folder / relative

    return [
        anchor(Path(recipe))
        for recipe in repo.get_recipes_to_build(git_range.ref, git_range.base)
    ]


def get_recipes(
    config: Config,
    recipe_folder: Path,
    packages: PackagePatterns,
    git_range: GitRange | None,
    include_blacklisted: bool = False,
) -> list[RecipePath]:
    """Gets list of paths to recipe folders to be built

    If git_range is given, discovers only modified or unblacklisted recipe
    directories. Applies package globs and removes blacklisted recipes
    (unless include_blacklisted=True).

    """
    from .recipes import get_recipes as find_recipes
    from .recipes import get_recipes_from_paths

    if git_range:
        changed_recipes: set[Path] = set(get_recipes_to_build(git_range, recipe_folder))
        logger.info(
            "Constraining to %s git modified recipes%s.",
            len(changed_recipes),
            ellipsize_recipes(changed_recipes, recipe_folder),
        )
        recipes = list(
            get_recipes_from_paths(recipe_folder, sorted(changed_recipes), packages)
        )
        if len(recipes) != len(changed_recipes):
            logger.info(
                "Overlap was %s recipes%s.",
                len(recipes),
                ellipsize_recipes(recipes, recipe_folder),
            )
    else:
        recipes = list(find_recipes(recipe_folder, packages))
        logger.info(
            "Considering total of %s recipes%s.",
            len(recipes),
            ellipsize_recipes(recipes, recipe_folder),
        )
    if not include_blacklisted:
        from .skiplist import Skiplist

        skiplist = Skiplist(config, recipe_folder)
        all_len = len(recipes)
        recipes = [
            recipe for recipe in recipes if not skiplist.is_skiplisted(recipe.path)
        ]
        if all_len > len(recipes):
            logger.info(f"Ignoring {all_len - len(recipes)} skiplisted recipes.")
    logger.info(
        "Processing %s recipes%s.",
        len(recipes),
        ellipsize_recipes(recipes, recipe_folder),
    )
    return recipes


def _setup_runtime(
    loglevel="info",
    logfile=None,
    logfile_level="debug",
    *,
    threads=None,
):
    setup_logger("bioconda_utils", loglevel, logfile, logfile_level)
    if threads is not None:
        from .support.parallel import set_max_threads

        set_max_threads(threads)


def _version_callback(value: bool) -> None:
    if value:
        _write_output(f"This is bioconda-utils version {VERSION}\n")
        raise typer.Exit()


@app.callback()
def root(
    ctx: typer.Context,
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=_version_callback,
            is_eager=True,
            help="Show the version and exit.",
        ),
    ] = False,
) -> None:
    """Bioconda Utils command-line interface."""
    ctx.with_resource(progress_display.live)


@app.command("diagnostics")
def diagnostics() -> None:
    """Print details about the active Bioconda build environment."""
    from .conda.conda_build_bridge import load_conda_build_config

    config = load_conda_build_config()

    report_console.print(
        Text.assemble(("bioconda-utils version: ", "bold cyan"), VERSION),
        soft_wrap=True,
    )
    report_console.print(
        Text.assemble(("package subdir: ", "bold cyan"), config.subdir),
        soft_wrap=True,
    )
    report_console.print(
        Text.assemble(("conda-build root: ", "bold cyan"), config.croot),
        soft_wrap=True,
    )
    report_console.print("Conda-build configuration files", style="bold")
    for filename in config.exclusive_config_files or []:
        path = Path(filename)
        report_console.print(f"{path}:", style="bold blue", soft_wrap=True)
        contents = path.read_text(encoding="utf-8")
        report_console.print(
            Syntax(
                contents,
                "yaml",
                background_color="default",
                word_wrap=False,
            )
        )


@app.command("build")
def build(
    recipe_folder: Annotated[
        Path,
        typer.Argument(help="Path to folder containing recipes (default: recipes/)"),
    ] = Path("recipes/"),
    config: Annotated[
        Path, typer.Argument(help="Path to Bioconda config (default: config.yml)")
    ] = Path("config.yml"),
    packages: Annotated[
        list[str] | None,
        typer.Option(
            "--packages",
            help="Glob for package[s] to build. Default is to build all packages. Can be specified more than once",
        ),
    ] = None,
    git_range: GitRangeOpt = None,
    test_only: Annotated[
        bool,
        typer.Option(
            "--test-only", help="Test packages instead of building. (Deprecated.)"
        ),
    ] = False,
    force: Annotated[
        bool,
        typer.Option(
            "--force",
            help="Force building the recipe even if it already exists in the\n     bioconda channel. If --force is specified, --git-range is ignored and only\n     those packages matching --packages globs will be built.",
        ),
    ] = False,
    docker: Annotated[
        bool, typer.Option("--docker", help="Build packages in docker container.")
    ] = False,
    platform: Annotated[
        PackageSubdir | None,
        typer.Option(
            "--platform",
            help="Conda package subdirectory to build. Requires --docker.",
        ),
    ] = None,
    container_test: Annotated[
        bool,
        typer.Option(
            "--container-test",
            help="Run package tests in a container without requiring a reusable image.",
        ),
    ] = False,
    container_export: Annotated[
        Path | None,
        typer.Option(
            "--container-export",
            file_okay=False,
            help="Build and test images, then save Docker archives in this directory.",
        ),
    ] = None,
    container_build: Annotated[
        bool,
        typer.Option(
            "--container-build",
            help="Build a mulled container for the package and run the recipe's tests inside it.",
        ),
    ] = False,
    build_script_template: Annotated[
        Path | None,
        typer.Option(
            "--build-script-template",
            help="Filename to optionally replace build\n     script template used by the Docker container. By default use\n     docker_utils.BUILD_SCRIPT_TEMPLATE. Only used if --docker is True.",
        ),
    ] = None,
    package_dir: Annotated[
        Path | None,
        typer.Option(
            "--package-dir",
            help="Specifies the directory to which container-built\n     packages should be stored on the host. Default is to use the host's\n     conda-bld dir. If --docker is not specified, then this argument is\n     ignored.",
        ),
    ] = None,
    anaconda_upload: Annotated[
        bool,
        typer.Option(
            "--anaconda-upload",
            help="After building recipes, upload\n     them to Anaconda. This requires $ANACONDA_TOKEN to be set.",
        ),
    ] = False,
    container_upload_target: Annotated[
        str | None,
        typer.Option(
            "--container-upload-target",
            help="Provide a quay.io target to push container images to.",
        ),
    ] = None,
    build_image: Annotated[
        bool,
        typer.Option(
            "--build-image",
            help="Build temporary docker build\n     image with conda/conda-build version matching local versions",
        ),
    ] = False,
    keep_image: Annotated[
        bool,
        typer.Option(
            "--keep-image",
            help="After building recipes, the\n     created Docker image is removed by default to save disk space. Use this\n     argument to disable this behavior.",
        ),
    ] = False,
    lint: Annotated[
        bool,
        typer.Option(
            "--lint",
            help="Just before each recipe, apply\n     the linting functions to it. This can be used as an alternative to linting\n     all recipes before any building takes place with the `bioconda-utils lint`\n     command.",
        ),
    ] = False,
    lint_exclude: Annotated[
        list[str] | None,
        typer.Option(
            "--lint-exclude",
            help="Exclude this linting function. Can be used multiple times.",
        ),
    ] = None,
    check_channels: Annotated[
        list[str] | None,
        typer.Option(
            "--check-channels",
            help="Channels to check recipes against before building. Any recipe\n     already present in one of these channels will be skipped. The default is\n     the first two channels specified in the config file. Note that this is\n     ignored if you specify --git-range.",
        ),
    ] = None,
    n_workers: Annotated[
        int,
        typer.Option(
            "--n-workers",
            help='The number of parallel workers that are in use. This is intended\n     for use in cases such as the "bulk" branch, where there are multiple\n     parallel workers building and uploading recipes. In essence, this causes\n     bioconda-utils to process every Nth sub-DAG, where N is the value you give\n     to this option. The default is 1, which is intended for cases where there\n     are NOT parallel workers (i.e., the majority of cases). This should\n     generally NOT be used in conjunctions with the --packages or --git-range\n     options!',
        ),
    ] = 1,
    worker_offset: Annotated[
        int,
        typer.Option(
            "--worker-offset",
            help='This is only used if --n-workers is greater than 1. Each\n     instance of bioconda-utils processes every Nth sub-DAG. This option\n     gives the zero-based offset for that. For example, "--n-workers 5\n     --worker-offset 0" processes the 1st, 6th, and 11th sub-DAGs.',
        ),
    ] = 0,
    keep_old_work: Annotated[
        bool,
        typer.Option(
            "--keep-old-work",
            help="Do not remove anything\nfrom environment, even after successful build and test.",
        ),
    ] = False,
    mulled_conda_image: Annotated[
        str,
        typer.Option(
            "--mulled-conda-image",
            help="Conda Docker image to install the package with during\n     the mulled based tests.",
        ),
    ] = CREATE_ENV_IMAGE,
    docker_base_image: Annotated[
        str | None,
        typer.Option(
            "--docker-base-image",
            help="Name of base image that can be used in\n     Dockerfile template.",
        ),
    ] = None,
    record_build_failures: Annotated[
        bool,
        typer.Option(
            "--record-build-failures",
            help="Record build failures in build_failure.yaml next to the recipe.",
        ),
    ] = False,
    skiplist_leaves: Annotated[
        bool,
        typer.Option(
            "--skiplist-leaves",
            help="Skiplist leaf recipes (i.e. ones that are not depended on by any other recipes) that fail to build.",
        ),
    ] = False,
    disable_live_logs: Annotated[
        bool,
        typer.Option(
            "--disable-live-logs", help="Disable live logging during the build process"
        ),
    ] = False,
    no_fast_resolve: Annotated[
        bool,
        typer.Option(
            "--no-fast-resolve",
            help="Disable fast resolve: always run the full finalized conda solver on the host, even when building with Docker. Useful for debugging build string mismatches.",
        ),
    ] = False,
    image_records_dir: ImageRecordsDirOpt = None,
    use_existing_auth: UseExistingAuthOpt = False,
    exclude: Annotated[
        list[str] | None,
        typer.Option("--exclude", help="Packages to exclude during this run"),
    ] = None,
    subdag_depth: Annotated[
        int | None,
        typer.Option(
            "--subdag-depth",
            help="Number of levels of root nodes to skip. (Optional, and only if using n_workers)",
        ),
    ] = None,
    threads: ThreadsOpt = 16,
    cache: CacheOpt = None,
    refresh_repodata: RefreshRepodataOpt = False,
    loglevel: LoglevelOpt = "info",
    logfile: LogfileOpt = None,
    logfile_level: LogfileLevelOpt = "debug",
) -> None:
    """Build and test Bioconda recipes."""
    if test_only:
        # testonly calls `conda-build --test` but expects it to work when pointing
        # to a recipe with a `meta.yaml`. However, according to the output of `conda-build --test` in version 26.3.0:
        # "RECIPE_PATH argument must be a path to built package file".
        # `rattler-build test` also expects an already built package.
        logger.error("--testonly is deprecated. Rerun without this flag.")
        sys.exit(1)

    _setup_runtime(loglevel, logfile, logfile_level, threads=threads)
    target_platform = _container_platform_for_build(platform, docker)
    parsed_upload_target = _parse_quay_upload_target(container_upload_target)
    if container_test and (container_build or container_export or parsed_upload_target):
        raise typer.BadParameter(
            "--container-test cannot be combined with image build, export or upload."
        )
    image_records_dir = _resolve_image_records_dir(
        image_records_dir, parsed_upload_target
    )
    package_patterns: PackagePatterns = packages or ["*"]
    parsed_git_range = _parse_git_range_if_needed(git_range)
    from .build import build_recipes
    from .config import load_config
    from .containers import docker_utils
    from .rattler.rattler_build_bridge import (
        get_rattler_cache_dir_path,
        set_rattler_cache_to_dir,
    )
    from .support.subproc import run

    cfg = load_config(config)

    _configure_caches(cache, refresh_repodata)

    rattler_cache_dir: Path = get_rattler_cache_dir_path()
    set_rattler_cache_to_dir(rattler_cache_dir)

    # TODO: should we also load the rattler variants config here?
    # currently it is loaded by rattler.ratter_build_bridge.load_rattler_build_global_variants
    # using a semi-hardcoded path
    setup = cfg.setup
    if setup:
        logger.debug("Running setup: %s", setup)
        for cmd in setup:
            run(shlex.split(cmd))

    _error_on_missing_packages(recipe_folder, packages)
    recipes: list[RecipePath] = get_recipes(
        cfg, recipe_folder, package_patterns, parsed_git_range
    )
    if docker:
        if build_script_template is not None:
            build_script_content = build_script_template.read_text()
        else:
            build_script_content = docker_utils.BUILD_SCRIPT_TEMPLATE
        if package_dir is None:
            use_host_conda_bld = True
        else:
            use_host_conda_bld = False
        docker_base_image = _docker_build_image(docker_base_image, target_platform)
        logger.info(f"Using docker image {docker_base_image} for building.")
        docker_builder = docker_utils.RecipeBuilder(
            build_script_template=build_script_content,
            pkg_dir=package_dir,
            use_host_conda_bld=use_host_conda_bld,
            keep_image=keep_image,
            build_image=build_image,
            docker_base_image=docker_base_image,
            target_platform=target_platform,
        )
    else:
        docker_builder = None
    if lint_exclude and (not lint):
        logger.warning("--lint-exclude has no effect unless --lint is specified.")
    label = os.getenv("BIOCONDA_LABEL", None) or None
    success = build_recipes(
        recipe_folder,
        cfg,
        recipes,
        force=force,
        container_test=container_test,
        docker_builder=docker_builder,
        anaconda_upload=anaconda_upload,
        mulled_upload_target=parsed_upload_target,
        do_lint=lint,
        lint_exclude=lint_exclude,
        check_channels=_parse_channels(check_channels),
        label=label,
        n_workers=n_workers,
        worker_offset=worker_offset,
        keep_old_work=keep_old_work,
        mulled_conda_image=mulled_conda_image,
        record_build_failures=record_build_failures,
        skiplist_leaves=skiplist_leaves,
        live_logs=not disable_live_logs,
        exclude=exclude,
        subdag_depth=subdag_depth,
        container_build=container_build,
        container_export=container_export,
        fast_resolve=not no_fast_resolve,
        target_platform=target_platform,
        image_records_dir=image_records_dir,
        use_existing_auth=use_existing_auth,
    )
    sys.exit(0 if success else 1)


@app.command("dag")
def dag(
    recipe_folder: RecipeFolderArg = Path("recipes/"),
    config: ConfigArg = Path("config.yml"),
    packages: PackagesOpt = None,
    output_format: Annotated[
        Literal["gml", "dot", "txt"],
        typer.Option(
            "--output-format",
            help='Output format. "gml" and "dot" serialize the graph for visualization tools. "txt" lists recipe paths in dependency-first order, grouped by disconnected components. Disconnected packages are listed together at the end unless --hide-singletons is used.',
        ),
    ] = "gml",
    hide_singletons: Annotated[
        bool,
        typer.Option(
            "--hide-singletons",
            help="Omit packages with no dependency relationship to another selected package.",
        ),
    ] = False,
    loglevel: LoglevelOpt = "info",
    logfile: LogfileOpt = None,
    logfile_level: LogfileLevelOpt = "debug",
) -> None:
    """Export the dependency DAG among selected packages.

    Nodes are packages. An edge from A to B means that B has A as a build,
    host, or run dependency.
    """
    _setup_runtime(loglevel, logfile, logfile_level)
    package_patterns: PackagePatterns = packages or ["*"]
    import networkx as nx

    from . import graph
    from .config import load_config
    from .recipes import get_recipes as find_recipes

    config_data = load_config(config)
    _error_on_missing_packages(recipe_folder, packages)
    dag, name2recipes = graph.build(
        find_recipes(recipe_folder, package_patterns), config_data
    )
    if hide_singletons:
        dag.remove_nodes_from(list(nx.isolates(dag)))
    if output_format == "gml":
        nx.write_gml(dag, sys.stdout.buffer)
    elif output_format == "dot":
        _write_dot(dag)
    elif output_format == "txt":
        subdags: list[list[str]] = sorted(
            map(sorted, nx.connected_components(dag.to_undirected()))
        )
        subdags.sort(key=len, reverse=True)
        singletons: list[str] = []
        for i, s in enumerate(subdags):
            if len(s) == 1:
                singletons.extend(s)
                continue
            _write_output(f"# subdag {i}\n")
            subdag = dag.subgraph(s)
            recipes: list[str] = [
                str(recipe)
                for package in nx.topological_sort(subdag)
                for recipe in name2recipes[package]
            ]
            _write_output("\n".join(recipes) + "\n")
        if not hide_singletons:
            _write_output("# singletons\n")
            singletons_recipes: list[str] = [
                str(recipe)
                for package in singletons
                for recipe in name2recipes[package]
            ]
            _write_output("\n".join(singletons_recipes) + "\n")


@app.command("dependent")
def dependent(
    recipe_folder: RecipeFolderArg = Path("recipes/"),
    config: ConfigArg = Path("config.yml"),
    restrict: Annotated[
        bool,
        typer.Option(
            "--restrict",
            help="Restrict --dependencies to packages in `recipe_folder`. Has no\n     effect if --reverse-dependencies, which always looks just in the recipe\n     dir.",
        ),
    ] = False,
    dependencies: Annotated[
        list[str] | None,
        typer.Option(
            "--dependencies",
            help='Return recipes in `recipe_folder` in the dependency chain for the\n     packages listed here. Answers the question "what does PACKAGE need?"',
        ),
    ] = None,
    reverse_dependencies: Annotated[
        list[str] | None,
        typer.Option(
            "--reverse-dependencies",
            help='Return recipes in `recipe_folder` in the reverse dependency chain\n     for packages listed here. Answers the question "what depends on\n     PACKAGE?"',
        ),
    ] = None,
    loglevel: LoglevelOpt = "info",
    logfile: LogfileOpt = None,
    logfile_level: LogfileLevelOpt = "debug",
) -> None:
    """Print recipes dependent on a package"""
    _setup_runtime(loglevel, logfile, logfile_level)
    if dependencies and reverse_dependencies:
        raise typer.BadParameter(
            "`dependencies` and `reverse_dependencies` are mutually exclusive"
        )
    if not any([dependencies, reverse_dependencies]):
        raise typer.BadParameter(
            "One of `--dependencies` or `--reverse-dependencies` is required."
        )
    import networkx as nx

    from . import graph
    from .config import load_config
    from .recipes import get_recipes as find_recipes

    config_data = load_config(config)
    d, _ = graph.build(find_recipes(recipe_folder), config_data, restrict=restrict)
    if reverse_dependencies is not None:
        dependency_func = nx.algorithms.descendants
        selected_packages = reverse_dependencies
    else:
        dependency_func = nx.algorithms.ancestors
        selected_packages = dependencies or []
    pkgs = []
    for pkg in selected_packages:
        pkgs.extend(dependency_func(d, pkg))
    _write_output("\n".join(sorted(set(pkgs))) + "\n")


@app.command("lint")
def lint(
    recipe_folder: LintRecipeFolderArg = Path("recipes/"),
    config: LintConfigArg = Path("config.yml"),
    packages: PackagesOpt = None,
    cache: CacheOpt = None,
    refresh_repodata: RefreshRepodataOpt = False,
    list_checks: Annotated[
        bool,
        typer.Option(
            "--list-checks",
            help="List the linting functions to be used and then\n     exit",
        ),
    ] = False,
    exclude: Annotated[
        list[str] | None,
        typer.Option(
            "--exclude",
            help="Exclude this linting function. Can be used\n     multiple times.",
        ),
    ] = None,
    git_range: GitRangeOpt = None,
    try_fix: Annotated[
        bool, typer.Option("--try-fix", help="Attempt to fix problems where found")
    ] = False,
    pdb: PdbOpt = False,
    loglevel: LoglevelOpt = "info",
    logfile: LogfileOpt = None,
    logfile_level: LogfileLevelOpt = "debug",
) -> None:
    """Lint recipes

    Reports linting results to stdout."""
    _setup_runtime(loglevel, logfile, logfile_level)
    package_patterns: PackagePatterns = packages or ["*"]
    from . import lint as _lint
    from .config import load_config

    try:
        parsed_git_range = _parse_git_range_if_needed(git_range)
        if list_checks:
            _write_output("\n".join(str(check) for check in _lint.get_checks()) + "\n")
            sys.exit(0)
        _validate_path_exists(recipe_folder)
        _validate_path_exists(config)
        config_data = load_config(config)
        _configure_caches(cache, refresh_repodata)
        _error_on_missing_packages(recipe_folder, packages)
        recipes: list[RecipePath] = get_recipes(
            config_data,
            Path(recipe_folder),
            package_patterns,
            parsed_git_range,
            include_blacklisted=True,
        )
        linter = _lint.Linter(config_data, recipe_folder, exclude)

        result = linter.lint(recipes, fix=try_fix)
        messages = linter.get_messages()
        if messages:
            report_console.print(
                "The following problems have been found (visit https://bioconda.github.io/contributor/linting.html for details on the particular lints you get below.):\n"
            )
            table = Table(title="Lint results")
            table.add_column("Severity")
            table.add_column("Location")
            table.add_column("Check")
            table.add_column("Title")
            for msg in messages:
                table.add_row(*msg.get_table_row())
            report_console.print(table)
        if not result:
            report_console.print("All checks OK")
        else:
            error_console.print("Errors were found", style="red")
            raise typer.Exit(1)
    except (typer.Exit, typer.BadParameter):
        # Control flow and user errors, not failures. Both derive from
        # Exception, so without this the handler below logs a traceback and
        # offers a post-mortem for a recipe with lint errors or a bad --config.
        raise
    except Exception:
        if _handle_pdb_exception("Lint", pdb):
            return
        raise


@app.command("duplicates")
def duplicates(
    config: ConfigArg = Path("config.yml"),
    strict_version: Annotated[
        bool,
        typer.Option("--strict-version", help="Require version to strictly match."),
    ] = False,
    strict_build: Annotated[
        bool,
        typer.Option(
            "--strict-build", help="Require version and build to strictly match."
        ),
    ] = False,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", "-n", help="Only print removal plan.")
    ] = False,
    remove: Annotated[
        bool, typer.Option("--remove", help="Remove packages from anaconda.")
    ] = False,
    url: Annotated[bool, typer.Option("--url", help="Print anaconda urls.")] = False,
    channel: Annotated[
        str, typer.Option("--channel", help="Channel to check for duplicates")
    ] = "bioconda",
    loglevel: LoglevelOpt = "info",
    logfile: LogfileOpt = None,
    logfile_level: LogfileLevelOpt = "debug",
) -> None:
    """Detect packages in bioconda that have duplicates in the other defined
    channels."""
    _setup_runtime(loglevel, logfile, logfile_level)
    if remove and (not strict_build):
        raise ValueError(
            "Removing packages is only supported in case of --strict-build."
        )
    from .conda.repodata import PackageQuery, RepoData
    from .config import load_config

    config_data = load_config(config)
    our_channel = Channel(channel)
    if our_channel not in config_data.channels:
        raise ValueError("Channel given with --channel must be in config channels")
    channels = [c for c in config_data.channels if c != our_channel]
    logger.info(
        "Checking for packages from %s also present in %s", our_channel, channels
    )
    check_fields = ["name"]
    if strict_version or strict_build:
        check_fields += ["version"]
    if strict_build:
        check_fields += ["build"]

    def remove_package(spec):
        from .support.subproc import bin_for, run

        for ext in (".tar.bz2", ".conda"):
            name, version = spec[:2]
            dist = "{}-{}-{}".format(*spec)
            fn = f"{dist}{ext}"
            subcmd = ["remove", "-f", f"{our_channel}/{name}/{version}/{fn}"]
            if dry_run:
                logger.info(" ".join([bin_for("anaconda")] + subcmd))
            else:
                token_val = os.environ.get("ANACONDA_TOKEN")
                if token_val is None:
                    token_args = []
                    secrets = None
                else:
                    token_args = ["-t", token_val]
                    secrets = [token_val]
                logger.info(
                    run(
                        [bin_for("anaconda")] + token_args + subcmd,
                        secrets=secrets,
                    ).stdout
                )

    def package_specs(channel: Channel) -> set[tuple[str, ...]]:
        if not strict_version and not strict_build:
            return {
                (name,)
                for name in repodata.get_package_names(
                    PackageQuery(channels=(channel,))
                )
            }
        refs = repodata.get_package_refs(PackageQuery(channels=(channel,)))
        if strict_build:
            return {tuple(ref) for ref in refs}
        return {(ref.name, ref.version) for ref in refs}

    repodata = RepoData()
    our_package_specs = package_specs(our_channel)
    logger.info(
        "%s unique packages specs to consider in %s",
        len(our_package_specs),
        our_channel,
    )
    duplicate = defaultdict(list)
    for candidate_channel in channels:
        candidate_specs = package_specs(candidate_channel)
        logger.info(
            "%s unique packages specs to consider in %s",
            len(candidate_specs),
            candidate_channel,
        )
        dups = our_package_specs & candidate_specs
        logger.info("  (of which %s are duplicate)", len(dups))
        for spec in dups:
            duplicate[spec].append(candidate_channel)
    table = Table(title=f"Duplicate packages in {our_channel}")
    for field in [*check_fields, "channels"]:
        table.add_column(field)
    for spec, dup_channels in sorted(duplicate.items()):
        if remove:
            remove_package(spec)
        elif url:
            if not strict_version and (not strict_build):
                # Without a strict version the spec carries only the name, so
                # there is no version to build a /files?version= URL from.
                _write_output(f"https://anaconda.org/{our_channel}/{spec[0]}\n")
            else:
                _write_output(
                    f"https://anaconda.org/{our_channel}/{spec[0]}"
                    f"/files?version={spec[1]}\n"
                )
        else:
            table.add_row(*spec, ",".join(dup_channels))
    if not url and not remove:
        report_console.print(table)


@app.command("update-pinning")
def update_pinning(
    recipe_folder: RecipeFolderArg = Path("recipes/"),
    config: ConfigArg = Path("config.yml"),
    packages: PackagesOpt = None,
    skip_additional_channels: Annotated[
        list[str] | None,
        typer.Option(
            "--skip-additional-channels",
            help="Skip updating/bumping packages that are already built with\n     compatible pinnings in one of the given channels in addition to those\n     listed in 'config'.",
        ),
    ] = None,
    skip_variants: Annotated[
        list[str] | None,
        typer.Option(
            "--skip-variants",
            help="Skip packages that use one of the given variant keys.",
        ),
    ] = None,
    max_bumps: Annotated[
        int | None,
        typer.Option(
            "--max-bumps", help="Maximum number of recipes that will be updated."
        ),
    ] = None,
    no_leaves: Annotated[
        bool,
        typer.Option(
            "--no-leaves", help="Only update recipes with dependent packages."
        ),
    ] = False,
    cache: CacheOpt = None,
    refresh_repodata: RefreshRepodataOpt = False,
    pdb: PdbOpt = False,
    threads: ThreadsOpt = 16,
    loglevel: LoglevelOpt = "info",
    logfile: LogfileOpt = None,
    logfile_level: LogfileLevelOpt = "debug",
) -> None:
    """Bump a package build number and all dependencies as required due
    to a change in pinnings"""
    _setup_runtime(loglevel, logfile, logfile_level, threads=threads)
    package_patterns: PackagePatterns = packages or ["*"]
    import networkx as nx

    from . import graph, update_pinnings
    from .conda.conda_build_bridge import load_conda_build_config
    from .config import load_config
    from .skiplist import Skiplist
    from .support.parallel import parallel_iter

    try:
        config_data = load_config(config)
        if skip_additional_channels:
            config_data.channels.extend(
                Channel(channel) for channel in skip_additional_channels
            )
        variant_keys = frozenset(skip_variants or ())
        _error_on_missing_packages(recipe_folder, packages)
        _configure_caches(cache, refresh_repodata)
        build_config = load_conda_build_config()
        skiplist = Skiplist(config_data, recipe_folder)
        from . import recipe

        dag = graph.build_from_recipes(
            r
            for r in recipe.load_parallel_iter(recipe_folder, ["*"])
            if not skiplist.is_skiplisted(r)
        )
        dag = graph.filter_recipe_dag(dag, package_patterns, [])
        if no_leaves:
            dag = nx.subgraph(
                dag, (node for node, degree in dag.out_degree() if degree > 0)
            )
        logger.warning("Considering %i recipes", len(dag))
        if max_bumps is None or max_bumps < 0:
            max_bumps = len(dag)
        stats = Counter()
        hadErrors = set()
        bumpErrors = set()
        needs_bump = partial(
            update_pinnings.check,
            build_config=build_config,
            skip_variant_keys=variant_keys,
        )
        num_recipes_needing_bump = 0
        for status, recip in parallel_iter(needs_bump, dag, "Processing..."):
            logger.debug("Recipe %s status: %s", recip, status)
            stats[status] += 1
            if status.needs_bump():
                num_recipes_needing_bump += 1
                if num_recipes_needing_bump <= max_bumps:
                    logger.info("Bumping %s", recip)
                    recip.reset_buildnumber(int(recip["build"]["number"]) + 1)
                    recip.save()
                else:
                    logger.info(
                        "Bumping %s -- theoretically (%d out of %d allowed bumps)",
                        recip,
                        num_recipes_needing_bump,
                        max_bumps,
                    )
            elif status.failed():
                logger.info("Failed to inspect %s", recip)
                hadErrors.add(recip)
            else:
                logger.info("OK: %s", recip)
        stats_table = Table(title="Packages requiring action")
        stats_table.add_column("Status")
        stats_table.add_column("Count", justify="right")
        for key, value in stats.items():
            stats_table.add_row(str(key), str(value))
        report_console.print(stats_table)
        if num_recipes_needing_bump > max_bumps:
            report_console.print(
                f"Only bumped {max_bumps} out of {num_recipes_needing_bump} recipes that needed a build number bump."
            )
        if hadErrors:
            report_console.print(
                f"{len(hadErrors)} packages produced an error in conda-build: {list(hadErrors)}"
            )
        if bumpErrors:
            report_console.print(
                f"The build numbers in the following recipes could not be incremented: {list(bumpErrors)}"
            )
    except (typer.Exit, typer.BadParameter):
        # Control flow and user errors, not failures (see lint).
        raise
    except Exception:
        if _handle_pdb_exception("Update-pinning", pdb):
            return
        raise


@app.command("bioconductor-skeleton")
def bioconductor_skeleton(
    recipe_folder: RecipeFolderArg = Path("recipes/"),
    config: ConfigArg = Path("config.yml"),
    packages: PackagesOpt = None,
    update_all: Annotated[
        bool,
        typer.Option(
            "--update-all", help="Update all packages in a given Bioconductor release."
        ),
    ] = False,
    bioc_data_packages: Annotated[
        Path | None,
        typer.Option(
            "--bioc-data-packages",
            help="Path to folder containing the recipe for the bioconductor-data-packages\n     (default: recipes/bioconductor-data-packages)",
        ),
    ] = None,
    versioned: Annotated[
        bool,
        typer.Option(
            "--versioned",
            help="If specified, recipe will be\n     created in RECIPES/<package>/<version>",
        ),
    ] = False,
    force: Annotated[
        bool,
        typer.Option(
            "--force",
            help="Overwrite the contents of an\n     existing recipe. If --recursive is also used, then overwrite *all* recipes\n     created.",
        ),
    ] = False,
    pkg_version: Annotated[
        str | None,
        typer.Option(
            "--pkg-version",
            help="Package version to use instead of the current\n     one",
        ),
    ] = None,
    bioc_version: Annotated[
        str | None,
        typer.Option(
            "--bioc-version",
            help="Version of Bioconductor to target. If not\n     specified, then automatically finds the latest version of Bioconductor\n     with the specified version in --pkg-version, or if --pkg-version not\n     specified, then finds the the latest package version in the latest\n     Bioconductor version",
        ),
    ] = None,
    recursive: Annotated[
        bool,
        typer.Option(
            "--recursive",
            help="Creates the recipes for all\n     Bioconductor and CRAN dependencies of the specified package.",
        ),
    ] = False,
    skip_if_in_channels: Annotated[
        list[str] | None,
        typer.Option(
            "--skip-if-in-channels",
            help="When --recursive is used, it will build\n     *all* recipes. Use this argument to skip recipes for packages\n     that already exist in the channels listed here.",
        ),
    ] = None,
    loglevel: LoglevelOpt = "debug",
    logfile: LogfileOpt = None,
    logfile_level: LogfileLevelOpt = "debug",
) -> None:
    """Build Bioconductor recipes. Recipes will be created in the 'recipes'
    directory and will be prefixed by "bioconductor-". If --recursive is set,
    then any R dependency recipes will be prefixed by "r-".

    These R recipes must be evaluated on a case-by-case basis to determine if
    they are relevant to biology (in which case they should be submitted to
    bioconda) or not (submit to conda-forge).

    Biology-related:
        'bioconda-utils clean-cran-skeleton <recipe> --no-windows'
        and submit to Bioconda.

    Not bio-related:
        'bioconda-utils clean-cran-skeleton <recipe>'
        and submit to conda-forge.

    Examples:
        bioconda-utils bioconductor-skeleton --packages DESeq2
        bioconda-utils bioconductor-skeleton --packages DESeq2 --packages edgeR --recursive
        bioconda-utils bioconductor-skeleton --update-all"""
    _setup_runtime(loglevel, logfile, logfile_level)

    from . import bioconductor_skeleton as _bioconductor_skeleton
    from .config import load_config

    config_data = load_config(config)
    parsed_skip_channels = _parse_channels(skip_if_in_channels)
    skip_channels = (
        parsed_skip_channels
        if parsed_skip_channels is not None
        else [Channel("conda-forge"), Channel("bioconda")]
    )
    seen_dependencies = set()
    if bioc_data_packages is None:
        bioc_data_packages = recipe_folder / "bioconductor-data-packages"
    if update_all:
        if not bioc_version:
            bioc_version = _bioconductor_skeleton.latest_bioconductor_release_version()
        all_packages = _bioconductor_skeleton.fetchPackages(bioc_version)
        needs_x = _bioconductor_skeleton.packagesNeedingX(all_packages)
        problems = []
        for k, v in all_packages.items():
            try:
                _bioconductor_skeleton.write_recipe(
                    k,
                    recipe_folder,
                    config_data,
                    bioc_data_packages=bioc_data_packages,
                    force=True,
                    bioc_version=bioc_version,
                    pkg_version=v["Version"],
                    versioned=versioned,
                    packages=all_packages,
                    skip_if_in_channels=skip_channels,
                    needs_x=k in needs_x,
                )
            except (OSError, RuntimeError, ValueError):
                problems.append(k)
        if len(problems):
            error_console.print(
                "The following recipes had problems and were not finished: {}".format(
                    ", ".join(problems)
                ),
                style="red",
            )
            raise typer.Exit(1)
    elif packages:
        for pkg in packages:
            _bioconductor_skeleton.write_recipe(
                pkg,
                recipe_folder,
                config_data,
                bioc_data_packages,
                force=force,
                bioc_version=bioc_version,
                pkg_version=pkg_version,
                versioned=versioned,
                recursive=recursive,
                seen_dependencies=seen_dependencies,
                skip_if_in_channels=skip_channels,
            )
    else:
        raise typer.BadParameter("Either --packages or --update-all must be specified.")
    error_console.print(
        "Warning! Make sure to bump bioconductor-data-packages if needed!",
        style="yellow",
    )


@app.command("clean-cran-skeleton")
def clean_cran_skeleton(
    recipe: Annotated[Path, typer.Argument(help="Path to recipe to be cleaned")],
    no_windows: Annotated[
        bool,
        typer.Option(
            "--no-windows",
            help="Use this when submitting an\n     R package to Bioconda. After a CRAN skeleton is created, any\n     Windows-related lines will be removed and the bld.bat file will be\n     removed.",
        ),
    ] = False,
    loglevel: LoglevelOpt = "info",
    logfile: LogfileOpt = None,
    logfile_level: LogfileLevelOpt = "debug",
) -> None:
    """Cleans skeletons created by ``conda skeleton cran``.

    Before submitting to conda-forge or Bioconda, recipes generated with ``conda
    skeleton cran`` need to be cleaned up: comments removed, licenses fixed, and
    other linting.

    Use --no-windows for a Bioconda submission."""
    _setup_runtime(loglevel, logfile, logfile_level)
    from . import cran_skeleton

    cran_skeleton.clean_skeleton_files(recipe, no_windows=no_windows)


@app.command("autobump")
def autobump(
    recipe_folder: Annotated[
        Path,
        typer.Argument(
            help="Recipe collection root (default: recipes/). Select recipes with --packages, e.g. recipes --packages samtools.",
            callback=_validate_path_exists,
        ),
    ] = Path("recipes/"),
    config: ConfigArg = Path("config.yml"),
    packages: PackagesOpt = None,
    exclude: Annotated[
        list[str] | None,
        typer.Option(
            "--exclude",
            help="Globs for package[s] to exclude from scan. Can be specified more than once",
        ),
    ] = None,
    cache: CacheOpt = None,
    refresh_repodata: RefreshRepodataOpt = False,
    failed_urls: Annotated[
        Path | None,
        typer.Option(
            "--failed-urls", help="Write urls with permanent failure to this file"
        ),
    ] = None,
    unparsed_urls: Annotated[
        Path | None,
        typer.Option("--unparsed-urls", help="Write unrecognized urls to this file"),
    ] = None,
    recipe_status: Annotated[
        Path | None,
        typer.Option(
            "--recipe-status", help="Write status for each recipe to this file"
        ),
    ] = None,
    exclude_subrecipes: Annotated[
        Literal["always", "never"] | None,
        typer.Option(
            "--exclude-subrecipes",
            help="By default, only subrecipes explicitly\n     enabled with extra.autobump.enable in meta.yaml are considered. Set to 'always' to\n     exclude all subrecipes.  Set to 'never' to include all subrecipes",
        ),
    ] = None,
    exclude_channels: Annotated[
        list[str] | None,
        typer.Option(
            "--exclude-channels",
            help="Exclude recipes\n     building packages present in other channels. Set to 'none' to disable\n     check.",
        ),
    ] = None,
    ignore_skiplists: Annotated[
        bool,
        typer.Option("--ignore-skiplists", help="Do not exclude skiplisted recipes"),
    ] = False,
    fetch_requirements: Annotated[
        bool,
        typer.Option(
            "--fetch-requirements",
            help="Try to fetch python requirements. Please note that this requires\n     downloading packages and executing setup.py, so presents a potential\n     security problem.",
        ),
    ] = False,
    check_branch: Annotated[
        bool, typer.Option("--check-branch", help="Check if recipe has active branch")
    ] = False,
    create_branch: Annotated[
        bool,
        typer.Option("--create-branch", help="Create branch for each\n     update"),
    ] = False,
    create_pr: Annotated[
        bool,
        typer.Option(
            "--create-pr",
            help="Create PR for each update.\n     Implies create-branch.",
        ),
    ] = False,
    only_active: Annotated[
        bool,
        typer.Option("--only-active", help="Check only recipes with active update"),
    ] = False,
    no_shuffle: Annotated[
        bool, typer.Option("--no-shuffle", help="Do not shuffle recipe order")
    ] = False,
    max_updates: Annotated[
        int, typer.Option("--max-updates", help="Stop after this many updates")
    ] = 0,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Don't update remote git or github.")
    ] = False,
    no_check_pinnings: Annotated[
        bool,
        typer.Option("--no-check-pinnings", help="Don't check for pinning updates"),
    ] = False,
    no_follow_graph: Annotated[
        bool,
        typer.Option(
            "--no-follow-graph",
            help="Don't process recipes in graph order or add dependent recipes\n     to checks. Implies --no-check-pending-deps.",
        ),
    ] = False,
    no_check_version_update: Annotated[
        bool,
        typer.Option(
            "--no-check-version-update",
            help="Don't check for version updates to recipes",
        ),
    ] = False,
    no_check_pending_deps: Annotated[
        bool,
        typer.Option(
            "--no-check-pending-deps",
            help="Don't check for recipes having a dependency with a pending update.\n     Update all recipes, including those having deps in need of rebuild.",
        ),
    ] = False,
    sign: Annotated[
        bool,
        typer.Option("--sign", help="Sign commits using Git's default signing key."),
    ] = False,
    sign_key: Annotated[
        str | None, typer.Option("--sign-key", help="Sign commits using this key ID.")
    ] = None,
    commit_as: Annotated[
        tuple[str, str] | None,
        typer.Option(
            "--commit-as",
            help="Set user and email to use for committing. Takes exactly two arguments.",
        ),
    ] = None,
    threads: ThreadsOpt = 16,
    pdb: PdbOpt = False,
    loglevel: LoglevelOpt = "info",
    logfile: LogfileOpt = None,
    logfile_level: LogfileLevelOpt = "debug",
) -> None:
    """Update recipes from upstream releases and pinning changes.

    Pass the collection root, not an individual recipe directory. Historical
    version subdirectories are excluded unless explicitly enabled.
    """
    if any((recipe_folder / name).is_file() for name in ("meta.yaml", "recipe.yaml")):
        raise typer.BadParameter(
            "This directory contains a recipe. Pass the recipe collection root "
            "and select recipes with --packages, e.g. "
            "bioconda-utils autobump recipes --packages samtools. "
            "Using a recipe as the root would bypass historical-version exclusion.",
            param_hint="recipe_folder",
        )
    _setup_runtime(loglevel, logfile, logfile_level, threads=threads)
    package_patterns: PackagePatterns = packages or ["*"]
    excluded_channels = exclude_channels or ["conda-forge"]
    use_default_signing_key = sign and sign_key is None
    git_handler = None
    from .config import load_config
    from .githandler import BiocondaRepo, install_gpg_key

    try:
        # load and register config
        config_data = load_config(config)

        _error_on_missing_packages(recipe_folder, packages)
        _configure_caches(cache, refresh_repodata)
        from . import autobump, githubhandler

        if no_follow_graph:
            recipe_source = autobump.RecipeSource(
                recipe_folder, package_patterns, exclude or [], not no_shuffle
            )
        else:
            recipe_source = autobump.RecipeGraphSource(
                recipe_folder,
                package_patterns,
                exclude or [],
                not no_shuffle,
                config_data,
            )
        # Setup scanning pipeline
        scanner = autobump.Scanner(
            recipe_source,
            status_file=recipe_status,
        )

        # Always exclude recipes that were explicitly disabled
        scanner.add(autobump.ExcludeDisabled)

        # Exclude packages that are on the blacklist
        if not ignore_skiplists:
            scanner.add(autobump.ExcludeBlacklisted, recipe_folder, config_data)

        # Exclude sub-recipes
        if exclude_subrecipes != "never":
            scanner.add(
                autobump.ExcludeSubrecipe, always=exclude_subrecipes == "always"
            )

        # Exclude recipes with dependencies pending an update
        if not no_check_pending_deps and isinstance(
            recipe_source, autobump.RecipeGraphSource
        ):
            scanner.add(autobump.ExcludeDependencyPending, recipe_source.dag)

        # Load recipe
        if check_branch or create_branch or create_pr or only_active:
            # We need to take the recipe from the git repo. This
            # loads the bump/<recipe> branch if available
            git_handler = BiocondaRepo(recipe_folder, dry_run)
            git_handler.checkout_master()
            if only_active:
                scanner.add(autobump.ExcludeNoActiveUpdate, git_handler)
            scanner.add(autobump.GitLoadRecipe, git_handler)
            env_key = os.environ.get("CODE_SIGNING_KEY")
            if use_default_signing_key:
                git_handler.enable_signing()
            elif sign_key is not None:
                git_handler.enable_signing(sign_key)
            elif env_key:
                try:
                    git_handler.enable_signing(install_gpg_key(env_key))
                except ValueError as exc:
                    logger.error(
                        "Failed to use CODE_SIGNING_KEY from environment: %s", exc
                    )
            if commit_as:
                git_handler.set_user(*commit_as)
        else:
            # Just load from local file system
            scanner.add(autobump.LoadRecipe)
            if sign or sign_key is not None:
                logger.warning("Not using git. --sign has no effect")

        # Exclude recipes that are present in "other channels"
        if excluded_channels != ["none"]:
            scanner.add(
                autobump.ExcludeOtherChannel,
                [Channel(channel) for channel in excluded_channels],
            )
        # Test if due to pinnings, the package hash would change and a rebuild
        # has become necessary. If so, bump the buildnumber.
        if not no_check_pinnings:
            scanner.add(autobump.CheckPinning)

        # Check for new versions and update the SHA afterwards
        if not no_check_version_update:
            # UpdateVersion selects a hoster per-URL via Hoster.select_hoster
            # directly (hoster_factory is no longer injected), so we pass only
            # the unparsed-urls output file.
            scanner.add(autobump.UpdateVersion, unparsed_urls)
            if fetch_requirements:
                # This attempts to determine dependencies exported by PyPi packages,
                # requires running setup.py, so only enabled on request.
                scanner.add(autobump.FetchUpstreamDependencies)
            scanner.add(autobump.UpdateChecksums, failed_urls)

        # Write the recipe. For making PRs, the recipe should be written to a branch
        # of its own.
        if create_branch or create_pr:
            assert git_handler is not None
            scanner.add(autobump.GitWriteRecipe, git_handler)
            if create_pr:
                token = os.environ.get("GITHUB_TOKEN")
                if not token and (not dry_run):
                    logger.critical("GITHUB_TOKEN required to create PRs")
                    sys.exit(1)
                github_handler = githubhandler.AiohttpGitHubHandler(
                    token, dry_run, "bioconda", "bioconda-recipes"
                )
                scanner.add(autobump.CreatePullRequest, git_handler, github_handler)
        else:
            scanner.add(autobump.WriteRecipe)

        # Terminate the scanning pipeline after x recipes have reached this point.
        if max_updates:
            scanner.add(autobump.MaxUpdates, max_updates)

        # And go.
        scanner.run()

    except (typer.Exit, typer.BadParameter):
        # Control flow and user errors, not failures (see lint).
        raise
    except Exception:
        if _handle_pdb_exception("Autobump", pdb):
            return
        raise
    finally:
        # BiocondaRepo.close()
        # restores the branch that was active before autobump started.  This
        # must also happen for BaseExceptions such as KeyboardInterrupt.
        if git_handler is not None:
            git_handler.close()


@app.command("handle-merged-pr")
def handle_merged_pr(
    repo: Annotated[
        str,
        typer.Option(
            "--repo",
            help="Name of the github repository to check (e.g. bioconda/bioconda-recipes).",
        ),
    ],
    git_range: Annotated[
        str,
        typer.Option(
            "--git-range",
            metavar="BASE[...REF]",
            help=(
                "Select changes on REF since its merge base with BASE. "
                "BASE alone means BASE...HEAD."
            ),
        ),
    ],
    recipe_folder: RecipeFolderArg = Path("recipes/"),
    config: ConfigArg = Path("config.yml"),
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Do not actually upload anything.")
    ] = False,
    fallback: Annotated[
        Literal["build", "ignore"],
        typer.Option(
            "--fallback", help="What to do if no artifacts are found in the PR."
        ),
    ] = "build",
    container_upload_target: Annotated[
        str | None,
        typer.Option(
            "--container-upload-target",
            help="Provide a quay.io target to push container images to.",
        ),
    ] = None,
    artifact_source: Annotated[
        ArtifactSource,
        typer.Option(
            "--artifact-source",
            help="Application hosting build artifacts (e.g., Azure, Circle CI, or GitHub Actions).",
        ),
    ] = "azure",
    package_platform: Annotated[
        PackageSubdir | None,
        typer.Option(
            "--platform",
            help="Conda package subdirectory to upload from PR artifacts (for example, linux-aarch64). Defaults to the native subdirectory.",
        ),
    ] = None,
    image_records_dir: ImageRecordsDirOpt = None,
    use_existing_auth: UseExistingAuthOpt = False,
    loglevel: LoglevelOpt = "info",
    logfile: LogfileOpt = None,
    logfile_level: LogfileLevelOpt = "debug",
) -> None:
    """Upload artifacts from a merged pull request."""
    _setup_runtime(loglevel, logfile, logfile_level)
    label = os.getenv("BIOCONDA_LABEL", None) or None
    parsed_git_range = _parse_git_range(git_range)
    parsed_upload_target = _parse_quay_upload_target(container_upload_target)
    image_records_dir = _resolve_image_records_dir(
        image_records_dir, parsed_upload_target
    )
    from .conda.repodata import RepoData
    from .containers.artifacts import UploadResult, upload_pr_artifacts

    res = upload_pr_artifacts(
        repo,
        parsed_git_range.ref,
        dryrun=dry_run,
        mulled_upload_target=parsed_upload_target,
        label=label,
        artifact_source=artifact_source,
        package_platform=package_platform,
        image_records_dir=image_records_dir,
        use_existing_auth=use_existing_auth,
    )
    if res == UploadResult.NO_ARTIFACTS and fallback == "build":
        fallback_package_platform = package_platform or RepoData.native_subdir()
        try:
            package_subdir_to_container_platform(fallback_package_platform)
        except ValueError:
            native_package_platform = RepoData.native_subdir()
            if fallback_package_platform != native_package_platform:
                raise ValueError(
                    "--fallback build cannot build non-native macOS package platform "
                    f"{fallback_package_platform} from {native_package_platform}"
                ) from None
            fallback_docker = False
            fallback_build_platform = None
        else:
            fallback_docker = True
            fallback_build_platform = fallback_package_platform

        success = build(
            recipe_folder,
            config,
            git_range=git_range,
            docker=fallback_docker,
            platform=fallback_build_platform,
            anaconda_upload=not dry_run,
            container_upload_target=parsed_upload_target if not dry_run else None,
            container_build=True,
            image_records_dir=image_records_dir,
            use_existing_auth=use_existing_auth,
        )
    else:
        success = res != UploadResult.FAILURE
    sys.exit(0 if success else 1)


@app.command("repair-containers")
def repair_containers(
    package: Annotated[
        list[str] | None,
        typer.Option(
            "--package", help="Limit to these Bioconda package names. Repeatable."
        ),
    ] = None,
    since: Annotated[
        str,
        typer.Option(
            help="Look back this many days or hours by package timestamp, e.g. 7d or 24h. Use 'all' for no time limit."
        ),
    ] = "7d",
    platform: Annotated[
        list[PackageSubdir] | None,
        typer.Option(
            "--platform",
            help="Conda package subdirectory to repair (linux-64 or linux-aarch64). Repeatable. Defaults to both.",
        ),
    ] = None,
    images_only: Annotated[
        bool,
        typer.Option(
            help="Build and stage missing images without publishing manifests."
        ),
    ] = False,
    manifests_only: Annotated[
        bool, typer.Option(help="Only reconcile manifests from existing images.")
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option(help="Inspect packages and Quay without building or publishing."),
    ] = False,
    use_existing_auth: UseExistingAuthOpt = False,
    cache: CacheOpt = None,
    refresh_repodata: RefreshRepodataOpt = False,
    loglevel: LoglevelOpt = "info",
    logfile: LogfileOpt = None,
    logfile_level: LogfileLevelOpt = "debug",
) -> None:
    """Repair recent Bioconda containers and their exact-build and multi-arch Quay refs.

    Cross-platform builds require emulation. For native CI builds, run
    --images-only with each runner's --platform, then --manifests-only once.
    """
    import time
    from datetime import UTC, datetime

    from .conda.repodata import PackageQuery, RepoData
    from .containers import container_manifests
    from .containers.repair import REPAIR_PLATFORMS, Repair, RepairMode, RepairOptions

    supported = {target.to_subdir() for target in REPAIR_PLATFORMS}
    subdirs = set(platform) if platform else supported
    if not subdirs.issubset(supported):
        raise typer.BadParameter(
            "Expected linux-64 or linux-aarch64", param_hint="--platform"
        )
    if images_only and manifests_only:
        raise typer.BadParameter(
            "--images-only and --manifests-only are mutually exclusive"
        )
    cutoff: int | None
    if since == "all":
        cutoff = None
    else:
        match = re.fullmatch(r"([1-9][0-9]*)([dh])", since)
        if not match:
            raise typer.BadParameter(
                "Expected a positive duration such as 7d or 24h, or 'all'",
                param_hint="--since",
            )
        cutoff = (
            int(time.time() * 1000)
            - int(match[1]) * {"d": 86400000, "h": 3600000}[match[2]]
        )
    _setup_runtime(loglevel, logfile, logfile_level)
    if cutoff is None:
        logger.info("Scanning all packages regardless of build time")
    else:
        cutoff_time = datetime.fromtimestamp(cutoff / 1000, tz=UTC)
        logger.info(
            "Scanning packages built in the last %s (since %s UTC)",
            since,
            cutoff_time.strftime("%Y-%m-%d %H:%M"),
        )
    _configure_caches(cache, refresh_repodata)
    try:
        creds = (
            container_manifests.registry_creds()
            if dry_run
            else container_manifests.resolve_registry_creds(
                use_existing_auth=use_existing_auth
            )
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    mode = RepairMode.ALL
    if images_only:
        mode = RepairMode.IMAGES_ONLY
    elif manifests_only:
        mode = RepairMode.MANIFESTS_ONLY
    options = RepairOptions(
        since_ms=cutoff,
        platforms=frozenset(map(package_subdir_to_container_platform, subdirs)),
        mode=mode,
        dry_run=dry_run,
        use_existing_auth=use_existing_auth,
    )
    RepoData.register_config(Config(channels=[Channel("bioconda")]))
    query = PackageQuery(
        names=tuple(package) if package else None,
        subdirs=(*sorted(subdirs), "noarch"),
    )
    if Repair(options=options, creds=creds).run(RepoData().get_packages(query)):
        raise typer.Exit(1)


@app.command("create-mulled-manifests")
def create_mulled_manifests(
    record_paths: Annotated[
        list[Path] | None,
        typer.Argument(
            help="Mulled image record files (JSONL) or directories containing them."
        ),
    ] = None,
    platform: Annotated[
        list[PackageSubdir] | None,
        typer.Option(
            "--platform",
            help="Conda package subdirectories to include (e.g. linux-64, linux-aarch64). Defaults to all supported platforms.",
        ),
    ] = None,
    use_existing_auth: UseExistingAuthOpt = False,
    loglevel: LoglevelOpt = "info",
    logfile: LogfileOpt = None,
    logfile_level: LogfileLevelOpt = "debug",
) -> None:
    """Create or update canonical manifests for uploaded mulled images."""
    _setup_runtime(loglevel, logfile, logfile_level)
    try:
        target_platforms = (
            [package_subdir_to_container_platform(p) for p in platform]
            if platform
            else list(ALL_CONTAINER_PLATFORMS)
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="--platform") from exc
    from .containers.container_manifests import (
        DEFAULT_MULLED_RECORDS_DIR,
        load_image_records,
        reconcile_manifests,
        resolve_registry_creds,
    )

    paths = record_paths or []
    if not paths:
        if not DEFAULT_MULLED_RECORDS_DIR.exists():
            logger.info("No mulled image records found; nothing to reconcile.")
            return
        paths = [DEFAULT_MULLED_RECORDS_DIR]
    try:
        records = load_image_records(paths)
    except FileNotFoundError as exc:
        raise typer.BadParameter(
            f"mulled image record path not found: {exc.args[0]}"
        ) from exc
    if not records:
        logger.info("No mulled image records found; nothing to reconcile.")
        return
    changed, total = reconcile_manifests(
        records,
        target_platforms,
        creds=resolve_registry_creds(use_existing_auth=use_existing_auth),
    )
    logger.info("Manifest summary: %d changed, %d checked", changed, total)


@app.command("annotate-build-failures")
def annotate_build_failures(
    recipes: Annotated[
        list[Path], typer.Argument(help="Paths to recipes with build failures")
    ],
    skiplist: Annotated[
        bool, typer.Option("--skiplist", help="Skiplist recipes.")
    ] = False,
    reason: Annotated[
        str | None,
        typer.Option(
            "--reason",
            help="Reason for skiplisting. If omitted, will fail if there is no existing build failure record with a log entry.",
        ),
    ] = None,
    category: Annotated[
        Literal[
            "compiler error",
            "conda/mamba bug",
            "test failure",
            "dependency issue",
            "checksum mismatch",
            "source download error",
        ]
        | None,
        typer.Option(
            "--category",
            help="Category of build failure. If omitted, will fail if there is no existing build failure record with a log entry.",
        ),
    ] = None,
    platform: Annotated[
        list[PackageSubdir] | None,
        typer.Option("--platform", help="Conda package subdirectories to annotate"),
    ] = None,
    existing_only: Annotated[
        bool,
        typer.Option(
            "--existing-only",
            help="Only annotate already existing build failure records. The platform setting is ignored in this case.",
        ),
    ] = False,
) -> None:
    """Create or update recipe build-failure records."""
    from .build_failure import BuildFailureRecord

    target_platforms = platform if platform is not None else list(ALL_PACKAGE_SUBDIRS)
    for recipe in recipes:
        if existing_only:
            recipe_platforms = [
                plat
                for plat in ALL_PACKAGE_SUBDIRS
                if BuildFailureRecord(recipe, platform=plat).exists()
            ]
        else:
            recipe_platforms = target_platforms
        for plat in recipe_platforms:
            failure_record = BuildFailureRecord(recipe, platform=plat)
            if not reason and failure_record.exists():
                if not failure_record.log:
                    logger.error(
                        f"Recipe {recipe} has a build failure record ({failure_record.path}), but no log entry. Please add a log entry or specify a reason."
                    )
                    continue
                if failure_record.recipe_sha != failure_record.get_recipe_sha():
                    logger.error(
                        f"Recipe {recipe} has a build failure record ({failure_record.path}), but the recipe has changed since recording the build log. Please specify a reason for skipping or rebuild for updating the log."
                    )
                    continue
            failure_record.fill(reason=reason, category=category, skiplist=skiplist)
            failure_record.write()


# TODO add subcommand to list recipes with build failure records descendingly sorted by downloads
# in case of version subdirs, only list if the latest version also has the build failure record.
# list how many recipes depend on this and sort by it primarily if inner
@app.command("list-build-failures")
def list_build_failures(
    recipe_folder: RecipeFolderArg = Path("recipes/"),
    config: ConfigArg = Path("config.yml"),
    channel: Annotated[
        str, typer.Option("--channel", help="Channel with packages to check")
    ] = "bioconda",
    output_format: Annotated[
        BuildFailureOutputFormat,
        typer.Option(
            "--output-format",
            help="Human-readable Rich table or exact Markdown serialization.",
        ),
    ] = "table",
    link_prefix: Annotated[
        str, typer.Option("--link-prefix", help="Prefix for links to build failures")
    ] = "",
    git_range: GitRangeOpt = None,
) -> None:
    """List recipes with build failure records"""
    from .build_failure import BUILD_FAILURE_COLUMNS, collect_build_failure_records
    from .config import load_config

    config_data = load_config(config)
    parsed_git_range = _parse_git_range_if_needed(git_range)
    records = collect_build_failure_records(
        recipe_folder,
        config_data,
        Channel(channel),
        link_fmt=output_format,
        link_prefix=link_prefix,
        git_range=parsed_git_range,
    )
    if output_format == "markdown":
        lines = ["| " + " | ".join(BUILD_FAILURE_COLUMNS) + " |"]
        lines.append("| " + " | ".join("---" for _ in BUILD_FAILURE_COLUMNS) + " |")
        for row in records:
            lines.append(
                "| "
                + " | ".join(
                    str(row[column]).replace("\n", "<br>").replace("|", "\\|")
                    for column in BUILD_FAILURE_COLUMNS
                )
                + " |"
            )
        # Markdown is a serialization format here, not terminal decoration.
        # Write it verbatim so links and table delimiters survive redirection.
        _write_output("\n".join(lines) + "\n")
    else:
        table = Table(title="Build failures")
        for column in BUILD_FAILURE_COLUMNS:
            table.add_column(column)
        for row in records:
            table.add_row(*[str(row[column]) for column in BUILD_FAILURE_COLUMNS])
        report_console.print(table)


@app.command("bulk-trigger-ci")
def bulk_trigger_ci() -> None:
    """Create an empty commit with the string "[ci run]" and push, which
    triggers a bulk CI run. Must be on the `bulk` branch."""
    from . import bulk

    bulk.trigger_ci()


def main() -> None:
    app()
