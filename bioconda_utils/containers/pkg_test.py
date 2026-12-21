"""
Mulled Tests
"""

import json
import logging
import os
import shlex
import subprocess as sp
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Self

import rattler_build as rb
import yaml

from .._types import (
    MULLED_LOCAL_NAMESPACE,
    Channel,
    ContainerPlatform,
    PackageSubdir,
    PkgBuildRef,
    native_container_platform,
    normalize_additional_platforms,
)
from ..support.subproc import run

logger = logging.getLogger(__name__)

# Will be provided to mulled-build via "CONDA_IMAGE" env var.
CREATE_ENV_IMAGE = os.getenv("CREATE_ENV_IMAGE", "quay.io/bioconda/create-env:latest")

# invfile.lua default when DEST_BASE_IMAGE is unset
DEFAULT_DEST_BASE_IMAGE = "quay.io/bioconda/base-glibc-busybox-bash:latest"

DEFAULT_CHANNELS: tuple[Channel, ...] = (
    Channel("conda-forge"),
    Channel("local"),
    Channel("bioconda"),
)


@dataclass(frozen=True)
class ContainerSettings:
    """Container settings from a rendered package recipe."""

    extended_base: bool = False
    additional_platforms: frozenset[PackageSubdir] = frozenset()

    @property
    def base_image(self) -> str:
        if self.extended_base:
            return "quay.io/bioconda/base-glibc-debian-bash:3.1"
        return "quay.io/bioconda/base-glibc-busybox-bash:3.1"

    @classmethod
    def from_extra(cls, extra: object) -> Self:
        if extra is None:
            return cls()
        if not isinstance(extra, Mapping):
            raise TypeError("Expected a mapping for recipe extra")
        container = extra.get("container", {})
        if not isinstance(container, Mapping):
            raise TypeError("Expected a mapping for extra.container")
        extended = container.get("extended-base", False)
        if not isinstance(extended, bool):
            raise TypeError("Expected a boolean for extra.container.extended-base")
        platforms = extra.get(
            "additional-platforms", extra.get("additional_platforms", [])
        )
        if not isinstance(platforms, list) or not all(
            isinstance(p, str) for p in platforms
        ):
            raise TypeError("Expected a list of strings for extra.additional-platforms")
        return cls(extended, frozenset(normalize_additional_platforms(platforms)))

    @classmethod
    def from_package(cls, package_path: Path) -> Self:
        """Read only the embedded conda-build or rattler-build recipe from a package."""
        from conda_package_streaming.package_streaming import stream_conda_info

        for archive, member in stream_conda_info(package_path):
            if (
                member.name
                not in ("info/recipe/meta.yaml", "info/recipe/rendered_recipe.yaml")
                or not member.isfile()
            ):
                continue
            stream = archive.extractfile(member)
            if stream is None:
                continue
            with stream:
                recipe: object = yaml.safe_load(stream)
            if member.name.endswith("rendered_recipe.yaml") and isinstance(
                recipe, Mapping
            ):
                recipe = recipe.get("recipe")
            if not isinstance(recipe, Mapping) or not isinstance(
                recipe.get("package"), Mapping
            ):
                raise TypeError(f"Invalid recipe in {package_path.name}")
            return cls.from_extra(recipe.get("extra"))
        raise ValueError(f"No rendered recipe in {package_path.name}")


def get_test_command(path: Path) -> str:
    """Extract tests from a built package"""
    # Deferred: conda-build/conda-package-streaming are heavy imports that the
    # CLI should not pay for at startup (this module is imported for
    # CREATE_ENV_IMAGE).
    from conda_build.metadata import MetaData
    from conda_package_streaming.package_streaming import stream_conda_info

    path = Path(path)
    with tempfile.TemporaryDirectory(prefix="bioconda-test-command-") as tmp:
        for tar, member in stream_conda_info(path):
            if member.name.startswith("info/recipe/"):
                tar.extract(member, tmp)
        input_dir = Path(tmp) / "info" / "recipe"

        tests = [
            "/usr/local/env-execute true",
            ". /usr/local/env-activate.sh",
        ]
        if (recipe_path := input_dir / "rendered_recipe.yaml").exists():
            # v1 recipe is loaded from the rendered version, thus no variants
            # configuration required and Stage0 is equivalent to Stage1.
            with open(recipe_path, "r") as f:
                content = yaml.safe_load(f)
            recipe_meta = rb.Stage0Recipe.from_yaml(yaml.safe_dump(content["recipe"]))

            rendered_recipe = recipe_meta.to_dict()
            recipe_tests = rendered_recipe.get("tests", [])
            tests_commands = [
                command
                for test in recipe_tests
                for command in test.get("script", {}).get("content", [])
            ]
            tests_imports = [
                imp
                for test in recipe_tests
                for imp in test.get("python", {}).get("imports", [])
            ]
            requirements = rendered_recipe.get("requirements", {}).get("run", [])
        else:
            recipe_meta = MetaData(str(input_dir))

            tests_commands = recipe_meta.get_value("test/commands")
            tests_imports = recipe_meta.get_value("test/imports")
            requirements = recipe_meta.get_value("requirements/run")

        if tests_imports or tests_commands:
            if tests_commands:
                tests.append(" && ".join(tests_commands))
            if tests_imports and "python" in requirements:
                tests.append(
                    " && ".join(f'python -c "import {imp}"' for imp in tests_imports)
                )
            elif tests_imports and (
                "perl" in requirements or "perl-threaded" in requirements
            ):
                tests.append(
                    " && ".join(f'''perl -e "use {imp};"''' for imp in tests_imports)
                )

        tests = " && ".join(tests)
        tests = tests.replace("$R ", "Rscript ")
        # this is specific to involucro, the way how we build our containers
        tests = tests.replace("$PREFIX", "/usr/local")
        tests = tests.replace("${PREFIX}", "/usr/local")

        return f"bash -c {shlex.quote(tests)}"


def get_image_name(path: Path) -> PkgBuildRef:
    """
    Returns a package build reference parsed from a built package filename.

    Parameters
    ----------

    path : Path
        Path to .tar.bz2 or .conda package built by conda-build

    """
    if path.name.endswith(".tar.bz2"):
        ext = ".tar.bz2"
    elif path.name.endswith(".conda"):
        ext = ".conda"
    else:
        raise ValueError(f"Unsupported package extension: {path.name}")

    pkg = path.name.removesuffix(ext)
    toks = pkg.split("-")
    build_string = toks[-1]
    version = toks[-2]
    name = "-".join(toks[:-2])

    return PkgBuildRef(name, version, build_string)


def _generate_explicit_spec(
    spec: PkgBuildRef, channels: Sequence[Channel], conda_bld_dir: Path, tmpdir: Path
) -> Path | None:
    """Generate an @EXPLICIT spec file by dry-running conda create.

    Parameters
    ----------
    spec : PkgBuildRef
        Package build reference (name, version, build string)
    channels : list
        List of resolved channel URLs (no "local")
    conda_bld_dir : Path
        Path to local conda-bld directory
    tmpdir : Path
        Directory to write the spec file into

    Returns
    -------
    Path or None
        Path to explicit spec file, or None on failure
    """
    # Convert to conda format (name=version=build)
    pkg_spec = f"{spec.name}={spec.version}={spec.build_string}"

    channel_args = []
    for ch in channels:
        channel_args += ["-c", ch]

    cmd = (
        [
            "conda",
            "create",
            "--dry-run",
            "--json",
            "--override-channels",
        ]
        + channel_args
        + [pkg_spec]
    )

    logger.debug("Generating explicit spec: %s", cmd)
    try:
        result = sp.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        if result.returncode != 0:
            logger.debug("conda create --dry-run failed: %s", result.stderr)
            return None

        data = json.loads(result.stdout)
        actions = data.get("actions", {})
        link_actions = actions.get("LINK", [])
        if not link_actions:
            logger.debug("No LINK actions in dry-run output")
            return None

        # Build @EXPLICIT spec file. Under conda 26.x the LINK entries no
        # longer carry ``url`` or ``md5`` -- only ``base_url`` (the full
        # channel URL), ``channel`` (the bare channel name), ``dist_name``,
        # and ``platform``. The authoritative ``url`` and ``md5`` live in the
        # FETCH entries, so index those by dist name and prefer them. Packages
        # already cached on the host may appear in LINK but not FETCH; for
        # those, reconstruct an absolute URL from ``base_url`` (the bare
        # ``channel`` would yield a relative, unusable path).
        def _dist_name(fn: str) -> str:
            for ext in (".conda", ".tar.bz2"):
                if fn.endswith(ext):
                    return fn[: -len(ext)]
            return fn

        fetch_by_dist = {
            _dist_name(pkg["fn"]): pkg
            for pkg in actions.get("FETCH", [])
            if "fn" in pkg
        }

        spec_path = tmpdir / "explicit_spec.txt"
        with open(spec_path, "w") as f:
            f.write("@EXPLICIT\n")
            for pkg in link_actions:
                dist = pkg.get("dist_name", "")
                fetch = fetch_by_dist.get(dist)
                if fetch:
                    url = fetch.get("url", "")
                    md5 = fetch.get("md5", "")
                else:
                    base_url = pkg.get("base_url") or pkg.get("channel", "")
                    subdir = pkg.get("platform", pkg.get("subdir", ""))
                    url = f"{base_url}/{subdir}/{dist}.conda"
                    md5 = pkg.get("md5", "")
                line = url
                if md5:
                    line += f"#{md5}"
                f.write(line + "\n")

        logger.debug("Generated explicit spec with %d packages", len(link_actions))
        return spec_path

    except (sp.TimeoutExpired, json.JSONDecodeError, KeyError) as exc:
        logger.debug("Failed to generate explicit spec: %s", exc)
        return None


def _test_with_explicit_spec(
    spec_path: Path,
    tests: str,
    base_image: str | None,
    conda_image: str,
    conda_bld_dir: Path,
    live_logs: bool,
) -> sp.CompletedProcess:
    """Run mulled test using a pre-solved explicit spec file.

    Parameters
    ----------
    spec_path : Path
        Path to @EXPLICIT spec file
    tests : str
        Test commands to run
    base_image : str
        Base image for the test container
    conda_image : str
        Conda image used to install packages
    conda_bld_dir : Path
        Path to local conda-bld directory (needed for file:// URLs)
    live_logs : bool
        Enable live log output
    """
    # Build a test script that:
    # 1. Creates env from explicit spec
    # 2. Runs create-env post-processing (activation/entrypoint scripts)
    # 3. Runs the test commands
    test_script = f"""#!/bin/bash
set -eo pipefail

# Install from pre-solved explicit spec (no solver needed)
conda create --prefix /usr/local --file /opt/explicit_spec.txt --yes --quiet

# Run create-env to set up activation/entrypoint scripts
# This replicates the POSTINSTALL step from involucro
create-env --conda=: /usr/local

# Source activation script if present
if [ -f /usr/local/env-activate.sh ]; then
    . /usr/local/env-activate.sh
fi

# Run tests
{tests}
"""

    with tempfile.TemporaryDirectory() as tmpdir:
        script_path = Path(tmpdir) / "test_script.bash"
        script_path.write_text(test_script)

        cmd = [
            "docker",
            "run",
            "-t",
            "--net",
            "host",
            "--rm",
            "-v",
            f"{script_path}:/opt/test_script.bash:ro",
            "-v",
            f"{spec_path}:/opt/explicit_spec.txt:ro",
            "-v",
            f"{conda_bld_dir}:{conda_bld_dir}:ro",
        ]

        env_args = []
        if base_image is not None:
            env_args += ["-e", f"DEST_BASE_IMAGE={base_image}"]

        cmd += env_args
        cmd += [conda_image]
        cmd += ["/bin/bash", "/opt/test_script.bash"]

        logger.debug("Pre-solved mulled test command: %s", cmd)
        p = run(cmd, live=live_logs, status="Running container test...")
        return p


def _test_inputs(
    path: Path,
    channels: Sequence[Channel] = DEFAULT_CHANNELS,
    update_local_index: bool = True,
) -> tuple[Path, PkgBuildRef, list[Channel], str]:
    """Return shared inputs needed for package container tests."""
    assert path.name.endswith((".tar.bz2", ".conda")), f"Unrecognized path {path}"

    conda_bld_dir = path.resolve().parent.parent

    if update_local_index:
        # Deferred: see get_test_command.
        from conda_index.index import update_index

        # conda-index uses spawn workers, so this cannot run from a REPL or python -c.
        update_index(str(conda_bld_dir))

    spec = get_image_name(path)

    if "local" not in channels:
        raise ValueError('"local" must be in channel list')

    resolved_channels = [
        Channel(f"file://{conda_bld_dir}") if channel == "local" else channel
        for channel in channels
    ]

    tests = get_test_command(path)
    logger.debug("Tests to run: %s", tests)

    return conda_bld_dir, spec, resolved_channels, tests


def run_presolved_container_test(
    path: Path,
    channels: Sequence[Channel] = DEFAULT_CHANNELS,
    base_image: str | None = None,
    conda_image: str = CREATE_ENV_IMAGE,
    live_logs: bool = True,
) -> sp.CompletedProcess | None:
    """
    Test a built package in a container from a pre-solved explicit spec.

    This path does not create the BioContainers production image. It exists as
    a faster native-platform test path. If the host-side pre-solve cannot
    produce an explicit spec, return None so callers can fall back to building
    and testing the production mulled image.

    Parameters
    ----------
    path : Path
        Path to a .tar.bz2 or .conda package built by conda-build

    channels : list
        List of Conda channels to use. Must include an entry "local" for the
        local build channel.

    base_image : None | str
        Specify custom base image. Busybox is used in the default case.

    conda_image : None | str
        Conda Docker image to install the package with during the test.

    live_logs : True | bool
        If True, enable live logging during the build process
    """
    conda_bld_dir, spec, resolved_channels, tests = _test_inputs(path, channels)

    with tempfile.TemporaryDirectory() as tmpdir:
        spec_path = _generate_explicit_spec(
            spec,
            resolved_channels,
            conda_bld_dir,
            Path(tmpdir),
        )
        if spec_path is None:
            logger.info("Pre-solve failed, falling back to mulled-build")
            return None

        logger.info("Using pre-solved explicit spec for container test")
        return _test_with_explicit_spec(
            spec_path,
            tests,
            base_image,
            conda_image,
            conda_bld_dir,
            live_logs,
        )


def _ensure_local_images(
    conda_image: str,
    base_image: str | None,
    target_platform: ContainerPlatform,
) -> None:
    """Pull the Docker-side helper images for *target_platform* before building.

    mulled-build runs ``conda_image`` and ``base_image`` through involucro.
    Involucro cannot recover when a local tag already points at an image for
    another platform, because it does not recognize the daemon's
    platform-mismatch error and aborts instead of pulling the target platform.
    (The bundled involucro wrapper also sets ``DOCKER_API_VERSION`` so its
    Docker client does not fall back to API 1.32 for platform-aware pulls.)
    Pulling explicitly with the docker CLI (which negotiates a modern API and
    honors ``--platform``) makes the local tag match the requested platform.
    The pulls are idempotent, so repeated runs stay correct when the target
    platform changes.
    """
    if base_image is None:
        base_image = DEFAULT_DEST_BASE_IMAGE
    for ref in (conda_image, base_image):
        result = run(
            ["docker", "pull", "--platform", str(target_platform), ref],
            check=False,
            live=False,
        )
        if result.returncode != 0:
            logger.warning(
                "Could not pre-pull %s for %s; continuing and relying on "
                "locally available images",
                ref,
                target_platform,
            )


def build_and_test_mulled_image(
    path: Path,
    name_override: str | None = None,
    channels: Sequence[Channel] = DEFAULT_CHANNELS,
    mulled_args: str = "",
    base_image: str | None = None,
    conda_image: str = CREATE_ENV_IMAGE,
    live_logs: bool = True,
    target_platform: ContainerPlatform | None = None,
) -> sp.CompletedProcess:
    """
    Build the BioContainers production mulled image and run package tests in it.

    This wraps ``mulled-build build-and-test``. The generated local image is
    the artifact later uploaded by
    :func:`bioconda_utils.containers.upload.mulled_upload`.

    Parameters
    ----------
    path : Path
        Path to a .tar.bz2 or .conda package built by conda-build

    name_override : str
        Passed as the --name-override argument to mulled-build

    channels : list
        List of Conda channels to use. Must include an entry "local" for the
        local build channel.

    mulled_args : str
        Mechanism for passing arguments to the mulled-build command. They will
        be split with shlex.split and passed to the mulled-build command. E.g.,
        mulled_args="--dry-run --involucro-path /opt/involucro"

    base_image : None | str
        Specify custom base image. Busybox is used in the default case.

    conda_image : None | str
        Conda Docker image to install the package with during the mulled based
        image build.

    live_logs : True | bool
        If True, enable live logging during the build process

    target_platform : ContainerPlatform | None
        Docker target platform to pass to mulled-build, e.g. linux/arm64.
    """
    _conda_bld_dir, spec, resolved_channels, tests = _test_inputs(path, channels)
    channel_args = ["--channels", ",".join(resolved_channels)]

    cmd = [
        "mulled-build",
        "build-and-test",
        str(spec),
        "-n",
        MULLED_LOCAL_NAMESPACE,
        "--test",
        tests,
    ]
    if name_override:
        cmd += ["--name-override", name_override]
    if target_platform:
        cmd += ["--target-platform", target_platform]
    cmd += channel_args
    cmd += shlex.split(mulled_args)

    # galaxy-lib always downloads involucro, unless it's in cwd or its path is explicitly given.
    # We inject a POSTINSTALL to the involucro command with a small wrapper to
    # create activation / entrypoint scripts for the container.
    involucro_path = Path(__file__).parents[1] / "involucro"
    if not involucro_path.exists():
        raise RuntimeError("internal involucro wrapper missing")
    cmd += ["--involucro-path", str(involucro_path)]

    logger.debug(f"mulled-build command: {cmd}")

    env = os.environ.copy()
    if base_image is not None:
        env["DEST_BASE_IMAGE"] = base_image
    if os.getenv("CONDA_IMAGE", None):
        raise ValueError("CONDA_IMAGE env var already exists!")
    else:
        env["CONDA_IMAGE"] = conda_image

    # The bundled involucro wrapper execs "involucro" from PATH. Prefer the
    # version installed alongside this interpreter (matching the pinned conda
    # dependency, which understands --target-platform) over stale copies that
    # may exist elsewhere on PATH.
    env["PATH"] = os.pathsep.join([os.path.dirname(sys.executable), env["PATH"]])

    # Helper images must exist locally for the target platform: involucro
    # cannot recover from local images for the wrong platform (see
    # _ensure_local_images).
    _ensure_local_images(
        conda_image, base_image, target_platform or native_container_platform()
    )

    with tempfile.TemporaryDirectory() as d:
        p = run(cmd, env=env, cwd=d, live=live_logs, status="Building mulled image...")

    return p
