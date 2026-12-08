"""
Package Builder
"""

from __future__ import annotations

import gzip
import itertools
import logging
import os
import shutil
import subprocess as sp
import tempfile
import zlib
from collections import defaultdict
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Literal, NamedTuple

import networkx as nx
import psutil
import rattler_build as rb
from conda.exceptions import UnsatisfiableError
from conda_build import api
from conda_build.exceptions import DependencyNeedsBuildingError

from bioconda_utils.build_failure import BuildFailureRecord
from bioconda_utils.build_string import (
    UnsupportedBuildString,
    parse_standard_build_string,
)
from bioconda_utils.rattler.rattler_build_bridge import (
    get_rattler_build_global_variants_paths,
    get_rattler_cache_dir_path,
    load_rattler_build_global_variants,
    render_rattler_recipe,
)
from bioconda_utils.skiplist import Skiplist

from . import graph, lint
from . import recipe as _recipe
from ._types import (
    ALL_PACKAGE_SUBDIRS,
    DEFAULT_PRIMARY_PLATFORMS,
    Channel,
    Config,
    ContainerPlatform,
    PackageSubdir,
    PkgBuildRef,
    QuayUploadTarget,
    RecipePath,
    container_platform_is_native,
    container_platform_to_package_subdir,
    local_mulled_image_ref,
    native_container_platform,
)
from .conda.conda_build_bridge import (
    RecipeRenderError,
    get_conda_build_config_files,
    load_conda_build_config,
    load_first_metadata,
    subdir_to_oslabel,
)
from .conda.recipes import (
    DivergentBuildsError,
    recipe_requires_finalized_render,
)
from .conda.repodata import RepoData
from .containers import docker_utils, pkg_test, upload
from .containers.artifacts import image_archive_filename
from .containers.container_manifests import write_image_record
from .recipes import BuildSystem, get_package_paths
from .support.logsetup import format_recipes
from .support.subproc import allowed_env_var, bin_for, run, sandboxed_env

logger = logging.getLogger(__name__)


class BuildResult(NamedTuple):
    """Result tuple for builds comprising success status and docker images."""

    success: bool
    mulled_images: list[MulledImage] | None


class MulledImage(NamedTuple):
    """Mulled image metadata for one built package and target platform."""

    pkg_ref: PkgBuildRef
    target_platform: ContainerPlatform | None


def mulled_image_metadata(
    pkg_ref: PkgBuildRef,
    target_platform: ContainerPlatform | None = None,
) -> MulledImage:
    """Return mulled image metadata for a built package."""
    return MulledImage(
        pkg_ref=pkg_ref,
        target_platform=target_platform or native_container_platform(),
    )


def _test_container(
    path: Path,
    *,
    require_image: bool,
    base_image: str,
    conda_image: str,
    live_logs: bool,
    target_platform: ContainerPlatform | None,
) -> MulledImage | None:
    """Use a temporary container for native tests when no image is needed."""
    if not require_image and container_platform_is_native(target_platform):
        try:
            result = pkg_test.test_package_in_temporary_container(
                path,
                base_image=base_image,
                conda_image=conda_image,
                live_logs=live_logs,
            )
            # If host-side dependency resolution fails, retry with mulled-build.
            if result is not None:
                return None
        except (OSError, RuntimeError, ValueError, sp.CalledProcessError) as exc:
            logger.info(
                "Pre-solved test failed (%s), falling back to mulled-build", exc
            )
    pkg_test.build_and_test_mulled_image(
        path,
        base_image=base_image,
        conda_image=conda_image,
        live_logs=live_logs,
        target_platform=target_platform,
    )
    return mulled_image_metadata(pkg_test.get_image_name(path), target_platform)


def export_container(image: MulledImage, directory: Path) -> None:
    """Save a built image using the filename expected by handle-merged-pr."""
    ref = local_mulled_image_ref(image.pkg_ref, image.target_platform)
    directory.mkdir(parents=True, exist_ok=True)
    archive = directory / image_archive_filename(ref)
    logger.info("Saving %s to %s", ref, archive)
    # Keep incomplete archives out of the artifact glob, even on write errors.
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        pending = Path(tmp) / "image.gz"
        with sp.Popen(["docker", "save", ref], stdout=sp.PIPE) as process:
            assert process.stdout is not None
            with gzip.open(pending, "wb", compresslevel=zlib.Z_BEST_SPEED) as output:
                shutil.copyfileobj(process.stdout, output)
            if process.wait():
                raise sp.CalledProcessError(process.returncode, process.args)
        pending.replace(archive)


def _validate_manifest_build_strings(
    recipe: RecipePath, pkg_paths: Sequence[Path]
) -> bool:
    """Reject package builds whose tags cannot be grouped into manifests.

    The shared multi-arch tag is derived from the build string, so a custom
    string can silently collapse unrelated variants or lose the possibility of
    a shared tag entirely.  Validate before building/uploading images so a bad
    recipe fails with a clear error instead of publishing an orphan tag.
    """
    valid = True
    for pkg_path in pkg_paths:
        pkg_ref = pkg_test.get_image_name(pkg_path)
        try:
            parse_standard_build_string(pkg_ref.build_string)
        except UnsupportedBuildString as exc:
            logger.error(
                "BUILD ERROR: %s cannot be published as a mulled image: %s. "
                "Use the standard build-string form "
                "'<variant_prefix>h<7 hex>_<build_number>' and remove custom "
                "build/string overrides.",
                recipe,
                exc,
            )
            valid = False
    return valid


def conda_build_purge() -> None:
    """Calls conda build purge and optionally conda clean

    ``conda clean --all`` is called if we haveless than 300 MB free space
    on the current disk.
    """
    run(["conda", "build", "purge"])

    free_mb = get_free_space()
    if free_mb < 300:
        logger.info("CLEANING UP PACKAGE CACHE (free space: %iMB).", free_mb)
        run(["conda", "clean", "--all"])
        logger.info(
            "CLEANED UP PACKAGE CACHE (free space: %iMB).",
            get_free_space(),
        )


def rattler_build_purge(rattler_cache: Path, rattler_output_dir: Path) -> None:
    """
    Empties rattler's cache directories.
    This includes only downloaded packages.
    """
    output_cache: Path = rattler_output_dir / "bld"
    if output_cache.exists():
        shutil.rmtree(output_cache)
        output_cache.mkdir()
    else:
        logger.warning(
            f"Failed to purge rattler output cache because it doesn't exist at: {output_cache}"
        )
    if rattler_cache.exists():
        shutil.rmtree(rattler_cache)
        rattler_cache.mkdir()
    else:
        logger.warning(
            f"Failed to purge rattler cache because it doesn't exist at: {rattler_cache}"
        )


def build(
    recipe: RecipePath,
    global_variants: rb.VariantConfig,
    tool_config: rb.ToolConfiguration,
    render_config: rb.RenderConfig,
    rattler_output_dir: Path,
    force: bool,
    channels: Sequence[Channel],
    pkg_paths: list[Path] | None = None,
    container_test: bool = True,
    docker_builder: docker_utils.RecipeBuilder | None = None,
    raise_error: bool = False,
    linter: lint.Linter | None = None,
    mulled_conda_image: str = pkg_test.CREATE_ENV_IMAGE,
    record_build_failure: bool = False,
    dag: nx.DiGraph | None = None,
    skiplist_leaves: bool = False,
    live_logs: bool = True,
    container_build: bool = False,
    target_platform: ContainerPlatform | None = None,
) -> BuildResult:
    """
    Build a single recipe for a single env

    Arguments:
      recipe: Path to recipe
      tool_config: ToolConfiguration for rattler recipes
      render_config: RenderConfig for rattler recipes
      rattler_output_dir: Path to directory rattler recipes will be built to
      force: Whether to force building packages even if they already exist
      pkg_paths: List of paths to expected packages
      container_test: Run package tests in a container, which may be temporary.
      channels: Explicit channels for dependency resolution, highest priority first.
      docker_builder : docker_utils.RecipeBuilder object
        Use this docker builder to build the recipe, copying over the built
        recipe to the host's conda-bld directory.
      raise_error: Instead of returning a failed build result, raise the
        error instead. Used for testing.
      linter: Linter to use for checking recipes
      record_build_failure: If True, record build failures in a file next to the meta.yaml
      dag: optional nx.DiGraph with dependency information
      target_platform: Docker/OCI platform for the package build's matching
        mulled container. None uses the native platform.
      skiplist_leaves: If True, blacklist leaf packages that fail to build
      live_logs: If True, enable live logging during the build process
      container_build: Require a reusable image even for native tests.
    """
    if record_build_failure and not dag:
        raise ValueError("record_build_failure requires dag to be set")

    if pkg_paths is None:
        pkg_paths = []

    if linter:
        logger.info("Linting recipe %s", recipe)
        linter.clear_messages()
        if linter.lint([recipe]):
            # One log record per finding instead of a single record
            # holding the whole report: each message stays attributable
            # and greppable, and the logger adds its own level and
            # timestamp per finding. The severity prefix inside the
            # message is the check's own severity, which is not always
            # ERROR (only ERROR-or-worse fails the build).
            for msg in linter.get_messages():
                logger.error("%s", msg.get_report_message())
            logger.error(
                "The recipe %s failed linting. See "
                "https://bioconda.github.io/contributor/linting.html for details.",
                recipe,
            )
            return BuildResult(False, None)
        logger.info("Lint checks passed")

    # Copy env allowing only whitelisted vars
    whitelisted_env = {
        k: v
        for k, v in os.environ.items()
        if allowed_env_var(k, docker_builder is not None)
    }

    logger.info("BUILD START %s", recipe)

    use_base_image = None

    args: list[str] = []
    rattler_args: list[str] = []

    package_name: str = ""
    is_noarch: bool = False

    if recipe.build_system == BuildSystem.CONDA:
        args = ["--override-channels", "--no-anaconda-upload"]

        channels_to_use = ["local"] + [c for c in channels if c != "local"]
        for channel in channels_to_use:
            args += ["-c", channel]

        logger.debug("Build and Channel Args: %s", args)

        # Even though there may be variants of the recipe that will be built, we
        # will only be checking attributes that are independent of variants (pkg
        # name, version, noarch, whether or not an extended container was used)
        meta: api.MetaData = load_first_metadata(recipe.path, finalize=False)
        package_name = meta.meta["package"]["name"]

        is_noarch = bool(meta.get_value("build/noarch", default=False))
        use_base_image = meta.get_value("extra/container", {}).get(
            "extended-base", False
        )
    elif recipe.build_system == BuildSystem.RATTLER:
        # We only need the rattler_args when building with docker_builder. When building without
        # docker we use py-rattler-build's bindings directly in the code.

        # TODO (rb): is there a more elegant way to do this?
        rendered_recipe: rb.RenderedVariant = render_rattler_recipe(
            recipe.path,
            load_rattler_build_global_variants(
                target_platform.to_subdir() if target_platform else None
            ),
        )[0]

        is_noarch = bool(rendered_recipe.recipe.build.noarch)
        package_name = rendered_recipe.recipe.package.name

        rattler_args = []
        if force:
            rattler_args += ["--skip-existing", "none"]
        else:
            rattler_args += ["--skip-existing", "all"]

        logger.debug("Build and Channel Args: %s", rattler_args)
    if use_base_image:
        base_image = "quay.io/bioconda/base-glibc-debian-bash:3.1"
    else:
        base_image = "quay.io/bioconda/base-glibc-busybox-bash:3.1"

    build_failure_record = BuildFailureRecord(recipe.path)
    build_failure_record_existed_before_build = build_failure_record.exists()
    if build_failure_record_existed_before_build:
        # remove record to avoid that it is leaked into the package
        build_failure_record.remove()

    built_package_names: list[str] | None = None
    try:
        if docker_builder is not None:
            report_resources(f"Starting build for {recipe}", docker_builder is not None)
            docker_builder.build_recipe(
                recipe_dir=recipe.path.resolve(),
                build_args=" ".join(args),
                rattler_args=" ".join(rattler_args),
                env=whitelisted_env,
                build_system=recipe.build_system,
                noarch=is_noarch,
                live_logs=live_logs,
            )
            # Use presence of expected packages to check for success
            if docker_builder.pkg_dir is not None:
                conda_build_config = load_conda_build_config()

                conda_build_root: Path = Path(conda_build_config.output_folder)
                docker_build_root: Path = Path(docker_builder.pkg_dir)

                pkg_paths = [
                    docker_build_root / p.relative_to(conda_build_root)
                    for p in pkg_paths
                ]

            for pkg_path in pkg_paths:
                if not pkg_path.exists():
                    logger.error(
                        "BUILD FAILED: the built package %s cannot be found",
                        pkg_path,
                    )
                    return BuildResult(False, None)
        else:
            match recipe.build_system:
                case BuildSystem.CONDA:
                    conda_build_cmd = [bin_for("conda-build")]
                    # - Temporarily reset os.environ to avoid leaking env vars
                    # - Also pass filtered env to run()
                    # - Point conda-build to meta.yaml, to avoid building subdirs
                    with sandboxed_env(whitelisted_env):
                        cmd = conda_build_cmd + args
                        for config_file in get_conda_build_config_files():
                            cmd += [config_file.arg, config_file.path]
                        cmd += [str(recipe.path / "meta.yaml")]
                        run(cmd, live=live_logs, status="Building recipe...")
                case BuildSystem.RATTLER:
                    rattler_build_cmd = [
                        bin_for("rattler-build"),
                        "build",
                    ]  # , "--log-style", "simple"]

                    variants = get_rattler_build_global_variants_paths()

                    if (local_variant := recipe.path / "variants.yaml").exists():
                        variants.append(local_variant)

                    with sandboxed_env(whitelisted_env):
                        cmd = (
                            rattler_build_cmd
                            + rattler_args
                            + ["--recipe", str(recipe.path / "recipe.yaml")]
                            + [
                                item
                                for variant in variants
                                for item in ("--variant-config", str(variant))
                            ]
                            + ["--output-dir", str(rattler_output_dir)]
                        )
                        run(
                            cmd,
                            live=live_logs,
                            status="Building recipe...",
                        )

        logger.info(
            "BUILD SUCCESS %s",
            " ".join(
                built_package_names
                if built_package_names is not None
                else [p.name for p in pkg_paths]
            ),
        )
        if record_build_failure and build_failure_record_existed_before_build:
            # The obsolete record is already removed; commit that removal.
            build_failure_record.commit_and_push_changes()

    except (
        docker_utils.DockerCalledProcessError,
        sp.CalledProcessError,
    ) as exc:
        logger.error("BUILD FAILED %s", recipe)
        if hasattr(exc, "output") and exc.output:
            logger.error("Build output:\n%s", exc.output)
        if record_build_failure:
            assert dag is not None
            store_build_failure_record(
                recipe.path, exc.output, package_name, dag, skiplist_leaves
            )
        if raise_error:
            raise
        return BuildResult(False, None)
    finally:
        report_resources(f"Finished build for {recipe}", docker_builder is not None)

    if container_test or container_build:
        logger.info("CONTAINER TEST START %s", recipe)
        mulled_images: list[MulledImage] = []
        for pkg_path in pkg_paths:
            try:
                report_resources(
                    f"Starting container test for {pkg_path} on {target_platform or 'native'}"
                )
                image = _test_container(
                    pkg_path,
                    require_image=container_build,
                    base_image=base_image,
                    conda_image=mulled_conda_image,
                    live_logs=live_logs,
                    target_platform=target_platform,
                )
                if image is not None:
                    mulled_images.append(image)
            except sp.CalledProcessError:
                logger.error("TEST FAILED: %s", recipe)
                return BuildResult(False, None)
            finally:
                report_resources(
                    f"Finished container test for {pkg_path} on {target_platform or 'native'}"
                )
            logger.info("TEST SUCCESS %s", recipe)
        return BuildResult(True, mulled_images)

    return BuildResult(True, None)


def store_build_failure_record(
    recipe: Path,
    output: str | bytes | None,
    package_name: str,
    dag: nx.DiGraph,
    skiplist_leaves: bool,
) -> None:
    """
    Write the exception to a file next to the meta.yaml
    """
    is_leaf = graph.is_leaf(dag, package_name)

    build_failure_record = BuildFailureRecord(recipe)
    # if recipe is a leaf (i.e. not used by others as dependency)
    # we can automatically blacklist it if desired
    if isinstance(output, bytes):
        output = output.decode(errors="replace")
    build_failure_record.fill(log=output, skiplist=skiplist_leaves and is_leaf)

    build_failure_record.write()
    build_failure_record.commit_and_push_changes()


def remove_cycles(
    dag: nx.DiGraph,
    name2recipes: dict[str, set[RecipePath]],
    failed: list[RecipePath],
    skip_dependent: defaultdict[str, list[RecipePath]],
) -> nx.DiGraph:
    nodes_in_cycles: set[str] = set()
    for cycle in list(nx.simple_cycles(dag)):
        logger.error("BUILD ERROR: dependency cycle found: %s", cycle)
        nodes_in_cycles.update(cycle)

    for name in sorted(nodes_in_cycles):
        cycle_fail_recipes: list[RecipePath] = sorted(name2recipes[name])
        logger.error(
            "BUILD ERROR: cannot build recipes for %s since "
            "it cyclically depends on other packages in the "
            "current build job. Failed recipes: %s",
            name,
            format_recipes(cycle_fail_recipes),
        )
        failed.extend(cycle_fail_recipes)
        for node in nx.algorithms.descendants(dag, name):
            if node not in nodes_in_cycles:
                skip_dependent[node].extend(cycle_fail_recipes)
    return dag.subgraph(name for name in dag if name not in nodes_in_cycles)


def get_worker_subdag(
    dag: nx.DiGraph,
    n_workers: int,
    worker_offset: int,
    subdag_depth: int | None,
) -> nx.DiGraph:
    if n_workers > 1 and worker_offset >= n_workers:
        raise ValueError(
            "n-workers is less than the worker-offset given! "
            "Either decrease --n-workers or decrease --worker-offset!"
        )

    # Get connected subdags and sort by nodes
    # If subdag_depth is None, each root node and all children (not previously assigned) are assigned to the same worker.
    #   This may fail when attempting to build child nodes with parents assigned to other workers.
    # If subdag_depth is set, only nodes of a certain depth will be built (i.e., 0: only root nodes,
    #   1: only nodes with parents that are root nodes, etc.). They are assigned evenly across workers.
    if n_workers > 1:
        root_nodes = sorted([k for (k, v) in dag.in_degree() if v == 0])
        nodes: set[str] = set()
        found: set[str] = set()
        children: itertools.chain[str] = itertools.chain()

        if subdag_depth is not None:
            working_dag: nx.DiGraph = nx.DiGraph(dag)
            # Only build the current "root" nodes after removing
            for i in range(subdag_depth + 1):
                logger.info("%s recipes at depth %s", len(root_nodes), i)
                if len(root_nodes) == 0:
                    break
                if i < subdag_depth:
                    working_dag.remove_nodes_from(root_nodes)
                    root_nodes = sorted(
                        [k for (k, v) in working_dag.in_degree() if v == 0]
                    )

        for idx, root_node in enumerate(root_nodes):
            if subdag_depth is None:
                # Flatten the nested list
                children = itertools.chain(*nx.dfs_successors(dag, root_node).values())
            # This is the only obvious way of ensuring that all nodes are included
            # in exactly 1 subgraph
            found.add(root_node)
            if idx % n_workers == worker_offset:
                nodes.add(root_node)
                for child in children:
                    if child not in found:
                        nodes.add(child)
                        found.add(child)
            else:
                for child in children:
                    found.add(child)

        subdags = dag.subgraph(list(nodes))
        logger.info(
            "Building and testing sub-DAGs %i in each group of %i, which is %i packages",
            worker_offset,
            n_workers,
            len(subdags.nodes()),
        )
    else:
        subdags = dag

    return subdags


def should_skip_platform(
    recipe_folder: Path,
    recipe: RecipePath,
    platform: PackageSubdir,
    primary_platforms: Iterable[PackageSubdir] | None = None,
) -> bool:
    """
    Return True if *platform* is a non-primary subdir (e.g. ``linux-aarch64``,
    ``osx-arm64``, ``linux-riscv64``) and the recipe does not list it in
    ``extra.additional-platforms``.

    The primary subdirs (by default ``linux-64`` and ``osx-64``) are always built —
    they are assumed to be universally compatible.  Any other subdir requires
    explicit opt-in via ``extra.additional-platforms`` in ``meta.yaml``.  Without
    this gate, every recipe would be attempted on every non-primary builder,
    wasting time on recipes that have not been verified for that platform.
    """
    primary_set = (
        set(DEFAULT_PRIMARY_PLATFORMS)
        if primary_platforms is None
        else set(primary_platforms)
    )
    additional_platforms = set(ALL_PACKAGE_SUBDIRS) - primary_set

    # TODO (rb): I'll solve it like this for now, but in the long run, `Recipe` should be turned into a
    # Protocol with an implementation for both rattler-build and conda-build
    match recipe.build_system:
        case BuildSystem.CONDA:
            recipe_obj = _recipe.Recipe.from_file(recipe_folder, recipe.path)
            return (
                platform in additional_platforms
                and platform not in recipe_obj.additional_platforms
            )
        case BuildSystem.RATTLER:
            if platform not in additional_platforms:
                return False
            global_variants = load_rattler_build_global_variants(platform)
            rendered_variants = render_rattler_recipe(recipe.path, global_variants)
            for variant in rendered_variants:
                # Is there a more elegant way to access the `extra` section?
                extra: dict[str, list[str]] = variant.recipe.to_dict().get("extra", {})
                recipe_additional_platforms: list[str] = extra.get(
                    "additional_platforms", []
                )
                if platform in recipe_additional_platforms:
                    return False

    return True


def build_recipes(
    recipe_folder: Path,
    config: Config,
    recipes: list[RecipePath],
    container_test: bool = True,
    force: bool = False,
    docker_builder: docker_utils.RecipeBuilder | None = None,
    label: str | None = None,
    anaconda_upload: bool = False,
    mulled_upload_target: QuayUploadTarget | None = None,
    check_channels: list[Channel] | None = None,
    do_lint: bool | None = None,
    lint_exclude: list[str] | None = None,
    n_workers: int = 1,
    worker_offset: int = 0,
    keep_old_work: bool = False,
    mulled_conda_image: str = pkg_test.CREATE_ENV_IMAGE,
    record_build_failures: bool = False,
    skiplist_leaves: bool = False,
    live_logs: bool = True,
    exclude: list[str] | None = None,
    subdag_depth: int | None = None,
    container_build: bool = False,
    container_export: Path | None = None,
    fast_resolve: bool = True,
    target_platform: ContainerPlatform | None = None,
    image_records_dir: Path | None = None,
    use_existing_auth: bool = False,
) -> bool:
    """
    Build one or many bioconda packages.

    Arguments:
      recipe_folder: Directory containing possibly many, and possibly nested, recipes.
      config: Normalized Bioconda configuration.
      packages: Glob indicating which packages should be considered. Note that packages
        matching the glob will still be filtered out by any blacklists
        specified in the config.
      container_test: Run package tests in a container, which may be temporary.
      force: If true, build the recipe even though it would otherwise be filtered out.
      docker_builder: If specified, use to build all recipes
      label: If specified, use to label uploaded packages on anaconda. Default is "main" label.
      anaconda_upload: If true, upload the package(s) to anaconda.org.
      container_build: Require a reusable image for each package.
      container_export: Save tested images as Docker archives in this directory.
      mulled_upload_target: If specified, upload the mulled docker image to the given target
        on quay.io.
      check_channels: Channels to check to see if packages already exist in them.
        Defaults to every channel in the config file except "defaults".
      do_lint: Whether to run linter
      lint_exclude: List of linting functions to exclude.
      n_workers: The number of parallel instances of bioconda-utils being run. The
        sub-DAGs are then split into groups of n_workers size.
      worker_offset: If n_workers is >1, then every worker_offset within a given group of
        sub-DAGs will be processed.
      keep_old_work: Do not remove anything from environment, even after successful build and test.
      use_existing_auth: Use existing Docker/skopeo registry auth when no
        QUAY_LOGIN or QUAY_OAUTH_TOKEN is configured.
      target_platform: Docker/OCI platform for mulled operations. It is the
        same platform used to build the package.
      skiplist_leaves: If True, blacklist leaf packages that fail to build
      live_logs: If True, enable live logging during the build process
      exclude: list of recipes to exclude. Typically used for
        temporary exclusion; otherwise consider adding recipe to skiplist.
      subdag_depth: Number of levels of nodes to skip. (Optional, only if using n_workers)
    """
    if not recipes:
        logger.info("Nothing to be done.")
        return True

    RepoData.register_config(config)
    blacklist = Skiplist(config, recipe_folder)
    global_variants: rb.VariantConfig = load_rattler_build_global_variants(
        target_platform.to_subdir() if target_platform else None
    )
    # TODO (rb): make platform_config and render_config customisable
    platform_config: rb.PlatformConfig = rb.PlatformConfig(
        target_platform=target_platform.to_subdir() if target_platform else None
    )
    render_config: rb.RenderConfig = rb.RenderConfig(platform=platform_config)

    # get channels to check
    if check_channels is None:
        check_channels = [c for c in config.channels if c != "defaults"]

    # setup linting
    if do_lint:
        always_exclude = ["build_number_needs_bump"]
        if not lint_exclude:
            lint_exclude = always_exclude
        else:
            lint_exclude = list(set(lint_exclude) | set(always_exclude))
        linter = lint.Linter(config, recipe_folder, lint_exclude)
    else:
        linter = None

    failed: list[RecipePath] = []

    dag, name2recipes = graph.build(recipes, config=config, blacklist=blacklist)
    if exclude:
        for name in exclude:
            dag.remove_node(name)

    if not dag:
        logger.info("Nothing to be done.")
        return True

    skip_dependent: defaultdict[str, list[RecipePath]] = defaultdict(list)
    dag = remove_cycles(dag, name2recipes, failed, skip_dependent)
    subdag: nx.DiGraph = get_worker_subdag(dag, n_workers, worker_offset, subdag_depth)
    if not subdag:
        logger.info("Nothing to be done.")
        return True
    logger.info(
        "%i recipes to build and test: \n%s",
        len(subdag),
        "\n".join(subdag.nodes()),
    )

    recipe2name: defaultdict[RecipePath, str] = defaultdict()
    for name, recipe_list in name2recipes.items():
        for recipe in recipe_list:
            recipe2name[recipe] = name

    recipe_jobs: list[tuple[RecipePath, str]] = [
        (recipe, recipe2name[recipe])
        for package in nx.topological_sort(subdag)
        for recipe in name2recipes[package]
    ]

    built_recipes: list[RecipePath] = []
    skipped_recipes: list[RecipePath] = []
    failed_uploads: list[Path] = []

    # PR jobs export images for a later trusted upload without a registry target.
    require_image = (
        container_build
        or container_export is not None
        or mulled_upload_target is not None
    )

    for recipe, name in recipe_jobs:
        platform = (
            container_platform_to_package_subdir(target_platform)
            if target_platform is not None
            else RepoData().native_subdir()
        )
        if not force and should_skip_platform(
            recipe_folder,
            recipe,
            platform,
            primary_platforms=config.primary_platforms,
        ):
            logger.info(
                "BUILD SKIP: skipping %s for additional platform %s",
                recipe,
                platform,
            )
            continue

        if name in skip_dependent:
            logger.info(
                "BUILD SKIP: skipping %s because it depends on %s which had a failed build.",
                recipe,
                format_recipes(skip_dependent[name]),
            )
            skipped_recipes.append(recipe)
            continue

        logger.info("Determining expected packages for %s", recipe)

        if docker_builder is not None:
            rattler_output_dir: Path = Path(docker_builder.pkg_dir)
        else:
            # TODO (rb): is this the correct subdir here?
            subdir: PackageSubdir = RepoData.native_subdir()
            conda_build_config = load_conda_build_config(subdir=subdir)
            rattler_output_dir: Path = Path(conda_build_config.output_folder)

        try:
            # When building with Docker, skip the expensive finalized render
            # on the host since Docker's conda-build will re-solve anyway.
            # Non-finalized metas use bypass_env_check which avoids costly
            # dependency resolution. The --no-fast-resolve flag can override this.
            #
            # Two cases force finalize on to keep host and Docker hashes in sync
            # (see https://github.com/bioconda/bioconda-utils/issues/1095):
            #   1. Recipes using stdlib()/compiler()/pin_compatible() — their
            #      run_exports (e.g. sysroot_linux-64 -> __glibc) are only
            #      applied during a real solve.
            #   2. linux-64 hosts — sysroot run_exports inject __glibc here
            #      regardless of the recipe's text form.
            finalize = docker_builder is None or not fast_resolve
            if not finalize and subdir_to_oslabel(RepoData.native_subdir()) == "linux":
                finalize = True
            if not finalize and recipe_requires_finalized_render(recipe.path):
                finalize = True
            pkg_paths: list[Path] = get_package_paths(
                recipe,
                check_channels,
                force=force,
                finalize=finalize,
                rattler_output_dir=rattler_output_dir,
                global_variants=global_variants,
                target_platform=target_platform,
            )
        except (
            DivergentBuildsError,
            RecipeRenderError,
            UnsatisfiableError,
            DependencyNeedsBuildingError,
        ) as exc:
            if isinstance(exc, DivergentBuildsError):
                message = (
                    "BUILD ERROR: packages with divergent build strings in repository "
                    "for recipe %s. A build number bump is likely needed: %s"
                )
            elif isinstance(exc, RecipeRenderError):
                message = "BUILD ERROR: could not render recipe %s: %s"
            else:
                message = (
                    "BUILD ERROR: could not determine dependencies for recipe %s: %s"
                )
            logger.error(message, recipe, exc)
            failed.append(recipe)
            for pkg in nx.algorithms.descendants(subdag, name):
                skip_dependent[pkg].append(recipe)
            continue
        if mulled_upload_target and not _validate_manifest_build_strings(
            recipe, pkg_paths
        ):
            failed.append(recipe)
            for pkg in nx.algorithms.descendants(subdag, name):
                skip_dependent[pkg].append(recipe)
            continue
        if not pkg_paths and recipe.build_system == BuildSystem.CONDA:
            # for now, the package paths for rattler build are determined after the build
            logger.info("Nothing to be done for recipe %s", recipe)
            continue

        skip_rattler: Literal["all", "none"] = "all" if not force else "none"
        tool_config: rb.ToolConfiguration = rb.ToolConfiguration(
            skip_existing=skip_rattler, test_strategy="native", keep_build=False
        )

        res = build(
            recipe=recipe,
            global_variants=global_variants,
            tool_config=tool_config,
            render_config=render_config,
            rattler_output_dir=rattler_output_dir,
            force=force,
            pkg_paths=pkg_paths,
            container_test=container_test,
            channels=config.channels,
            docker_builder=docker_builder,
            linter=linter,
            mulled_conda_image=mulled_conda_image,
            dag=dag,
            record_build_failure=record_build_failures,
            skiplist_leaves=skiplist_leaves,
            live_logs=live_logs,
            container_build=require_image,
            target_platform=target_platform,
        )

        if not res.success:
            failed.append(recipe)
            for pkg in nx.algorithms.descendants(subdag, name):
                skip_dependent[pkg].append(recipe)
        else:
            built_recipes.append(recipe)
            if container_export is not None:
                for image in res.mulled_images or []:
                    export_container(image, container_export)
            if anaconda_upload:
                for pkg in pkg_paths:
                    if not upload.anaconda_upload(pkg, label=label):
                        failed_uploads.append(pkg)
            if mulled_upload_target:
                for img in res.mulled_images or []:
                    record = upload.mulled_upload(
                        img.pkg_ref,
                        mulled_upload_target,
                        img.target_platform,
                        use_existing_auth=use_existing_auth,
                    )
                    if image_records_dir is not None:
                        write_image_record(image_records_dir, record)
                    docker_utils.purgeImage(img.pkg_ref, img.target_platform)

        # remove traces of the build
        if not keep_old_work:
            conda_build_purge()
            rattler_cache = get_rattler_cache_dir_path()
            rattler_build_purge(rattler_cache, rattler_output_dir)
            # prune stopped containers
            if docker_builder is not None:
                docker_utils.pruneStoppedContainers()

    if failed or failed_uploads:
        logger.error(
            "BUILD SUMMARY: of %s recipes, "
            "%s failed and %s were skipped. "
            "Details of recipes and environments follow.",
            len(recipes),
            len(failed),
            len(skipped_recipes),
        )
        if built_recipes:
            logger.error(
                "BUILD SUMMARY: while the entire build failed, "
                "the following recipes were built successfully:\n%s",
                format_recipes(built_recipes, separator="\n"),
            )
        for recipe in failed:
            logger.error("BUILD SUMMARY: FAILED recipe %s", recipe)
        for name, dep in skip_dependent.items():
            logger.error(
                "BUILD SUMMARY: SKIPPED recipe %s due to failed dependencies %s",
                name,
                format_recipes(dep),
            )
        if failed_uploads:
            logger.error(
                "UPLOAD SUMMARY: the following packages failed to upload:\n%s",
                "\n".join([u.as_posix() for u in failed_uploads]),
            )
        return False

    logger.info(
        "BUILD SUMMARY: successfully built %s of %s recipes",
        len(built_recipes),
        len(recipes),
    )
    return True


def get_free_space() -> float:
    """Return free space in MB on disk"""
    s = os.statvfs(os.getcwd())
    return s.f_frsize * s.f_bavail / (1024**2)


def get_free_memory_percent() -> float:
    """Return free memory as a percentage of total memory"""
    return psutil.virtual_memory().available * 100 / psutil.virtual_memory().total


def get_free_memory_mb() -> float:
    """Return free memory as megabytes"""
    return psutil.virtual_memory().available / (1024**2)


def report_resources(message: str, show_docker: bool = True) -> None:
    free_space_mb = get_free_space()
    free_mem_mb = get_free_memory_mb()
    free_mem_percent = get_free_memory_percent()
    logger.info(
        f"{message} Free disk space: {free_space_mb:.2f} MB. Free memory: {free_mem_mb:.2f} MB ({free_mem_percent:.2f}%)"
    )
    if show_docker:
        cmd = ["docker", "system", "df"]
        run(cmd, live=True)
        cmd = ["docker", "ps", "-a"]
        run(cmd, live=True)
