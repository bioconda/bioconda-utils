import json
import logging
import os
import shlex
import subprocess as sp
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest
import typer
from typer.testing import CliRunner

from bioconda_utils import _types, build, cli
from bioconda_utils._types import ContainerPlatform, PackageSubdir, PkgBuildRef
from bioconda_utils.conda.repodata import RepoData
from bioconda_utils.containers import docker_utils, pkg_test, upload
from bioconda_utils.containers.artifacts import UploadResult
from bioconda_utils.support.subproc import run

SAMTOOLS_1_3_0 = PkgBuildRef(name="samtools", version="1.3", build_string="h1234567_0")
BIOCONTAINERS = _types.QuayUploadTarget("biocontainers")


def test_container_platform_maps_to_package_subdir():
    assert (
        _types.container_platform_to_package_subdir(ContainerPlatform.LINUX_AMD64)
        == PackageSubdir.LINUX_64
    )
    assert (
        _types.container_platform_to_package_subdir(ContainerPlatform.LINUX_ARM64)
        == PackageSubdir.LINUX_AARCH64
    )
    assert (
        _types.container_platform_to_package_subdir(ContainerPlatform.LINUX_RISCV64)
        == PackageSubdir.LINUX_RISCV64
    )


def test_osx_package_subdir_has_no_container_platform():
    with pytest.raises(ValueError, match="cannot be installed in Linux"):
        _types.package_subdir_to_container_platform(PackageSubdir.OSX_64)


def test_docker_build_script_creates_supported_linux_channel_subdirs():
    builder = Mock(
        container_staging="/opt/host-conda-bld",
        conda_build_args="",
        container_recipe="/opt/recipe",
        user_info={"uid": 1000, "gid": 100},
    )
    publish_built_packages = docker_utils.PUBLISH_BUILT_PACKAGES_TEMPLATE.format_map(
        {
            "self": builder,
            "local_channel_subdirs": docker_utils.LOCAL_CHANNEL_SUBDIR_ARGS,
        }
    )
    script = docker_utils.BUILD_SCRIPT_TEMPLATE.format_map(
        {
            "self": builder,
            "arch": PackageSubdir.LINUX_RISCV64,
            "local_channel_mkdirs": docker_utils.LOCAL_CHANNEL_MKDIRS,
            "publish_built_packages": publish_built_packages,
        }
    )

    assert 'mkdir -p "${local_channel}"/linux-64' in script
    assert 'mkdir -p "${local_channel}"/linux-aarch64' in script
    assert 'mkdir -p "${local_channel}"/linux-riscv64' in script
    assert 'mkdir -p "${local_channel}"/noarch' in script
    assert "build_output=$(mktemp -d /opt/conda/bioconda-output.XXXXXX)" in script
    assert '--output-folder "${build_output}"' in script
    sp.run(["bash", "-n"], input=script, text=True, check=True)


def test_publish_built_packages_preserves_channel_subdirs(tmp_path):
    build_output = tmp_path / "build-output"
    staging = tmp_path / "staging"
    for subdir in docker_utils.LOCAL_CHANNEL_SUBDIRS:
        (build_output / subdir).mkdir(parents=True)
        (staging / subdir).mkdir(parents=True)

    arm_package = build_output / "linux-aarch64" / "tool-1.0-0.conda"
    noarch_package = build_output / "noarch" / "tool-data-1.0-0.tar.bz2"
    nested_package = build_output / "linux-aarch64" / "work" / "nested.conda"
    unsupported_package = build_output / "osx-arm64" / "unexpected.conda"
    arm_package.write_bytes(b"arm")
    noarch_package.write_bytes(b"noarch")
    nested_package.parent.mkdir()
    nested_package.write_bytes(b"nested")
    unsupported_package.parent.mkdir()
    unsupported_package.write_bytes(b"osx")
    (build_output / "linux-aarch64" / "repodata.json").write_text("{}")

    builder = Mock(
        container_staging=str(staging),
        user_info={"uid": os.getuid(), "gid": os.getgid()},
    )
    publish_script = docker_utils.PUBLISH_BUILT_PACKAGES_TEMPLATE.format_map(
        {
            "self": builder,
            "local_channel_subdirs": docker_utils.LOCAL_CHANNEL_SUBDIR_ARGS,
        }
    )
    sp.run(
        ["bash", "-c", f'build_output="$1"\n{publish_script}', "bash", build_output],
        check=True,
    )

    published_arm_package = staging / "linux-aarch64" / arm_package.name
    assert published_arm_package.read_bytes() == b"arm"
    assert (staging / "noarch" / noarch_package.name).read_bytes() == b"noarch"
    assert not (staging / "linux-aarch64" / nested_package.name).exists()
    assert not (staging / "osx-arm64").exists()
    assert not (staging / "linux-aarch64" / "repodata.json").exists()


def test_recipe_builder_legacy_arch_uses_target_platform():
    builder = Mock(target_platform=ContainerPlatform.LINUX_ARM64)

    assert (
        docker_utils.RecipeBuilder._output_subdir(builder, noarch=False)
        == PackageSubdir.LINUX_AARCH64
    )
    assert docker_utils.RecipeBuilder._output_subdir(builder, noarch=True) == "noarch"


def test_docker_platform_tag_suffix_matches_mulled_build_convention(monkeypatch):
    monkeypatch.setattr(_types.platform, "machine", lambda: "x86_64")
    assert _types.docker_platform_tag_suffix(None) is None
    assert _types.docker_platform_tag_suffix(ContainerPlatform.LINUX_AMD64) is None
    assert _types.docker_platform_tag_suffix(ContainerPlatform.LINUX_ARM64) == "arm64"
    assert (
        _types.docker_platform_tag_suffix(ContainerPlatform.LINUX_RISCV64) == "riscv64"
    )

    monkeypatch.setattr(_types.platform, "machine", lambda: "aarch64")
    assert _types.docker_platform_tag_suffix(None) == "arm64"


def test_handle_merged_pr_linux_fallback_uses_docker(monkeypatch, tmp_path):
    recipe_folder = tmp_path / "recipes"
    recipe_folder.mkdir()
    config = tmp_path / "config.yaml"
    config.write_text("channels: []\n", encoding="utf-8")
    build_calls = []

    monkeypatch.setattr(
        "bioconda_utils.containers.artifacts.upload_pr_artifacts",
        lambda *_args, **_kwargs: UploadResult.NO_ARTIFACTS,
    )
    monkeypatch.setattr(
        cli,
        "build",
        lambda *_args, **kwargs: build_calls.append(kwargs) or True,
    )

    with pytest.raises(SystemExit) as exc_info:
        cli.handle_merged_pr(
            recipe_folder=recipe_folder,
            config=config,
            repo="bioconda/bioconda-recipes",
            git_range="base...head",
            package_platform=PackageSubdir.LINUX_AARCH64,
        )

    assert exc_info.value.code == 0
    assert len(build_calls) == 1
    assert build_calls[0]["docker"] is True
    assert build_calls[0]["platform"] == PackageSubdir.LINUX_AARCH64
    assert "container_platform" not in build_calls[0]


def test_handle_merged_pr_native_macos_fallback_uses_host(monkeypatch, tmp_path):
    recipe_folder = tmp_path / "recipes"
    recipe_folder.mkdir()
    config = tmp_path / "config.yaml"
    config.write_text("channels: []\n", encoding="utf-8")
    build_calls = []

    monkeypatch.setattr(RepoData, "native_subdir", lambda: PackageSubdir.OSX_ARM64)
    monkeypatch.setattr(
        "bioconda_utils.containers.artifacts.upload_pr_artifacts",
        lambda *_args, **_kwargs: UploadResult.NO_ARTIFACTS,
    )
    monkeypatch.setattr(
        cli,
        "build",
        lambda *_args, **kwargs: build_calls.append(kwargs) or True,
    )

    with pytest.raises(SystemExit) as exc_info:
        cli.handle_merged_pr(
            recipe_folder=recipe_folder,
            config=config,
            repo="bioconda/bioconda-recipes",
            git_range="base...head",
            package_platform=PackageSubdir.OSX_ARM64,
        )

    assert exc_info.value.code == 0
    assert len(build_calls) == 1
    assert build_calls[0]["docker"] is False
    assert build_calls[0]["platform"] is None
    assert "container_platform" not in build_calls[0]


def test_handle_merged_pr_rejects_foreign_macos_fallback(monkeypatch, tmp_path):
    recipe_folder = tmp_path / "recipes"
    recipe_folder.mkdir()
    config = tmp_path / "config.yaml"
    config.write_text("channels: []\n", encoding="utf-8")

    monkeypatch.setattr(RepoData, "native_subdir", lambda: PackageSubdir.OSX_64)
    monkeypatch.setattr(
        "bioconda_utils.containers.artifacts.upload_pr_artifacts",
        lambda *_args, **_kwargs: UploadResult.NO_ARTIFACTS,
    )
    monkeypatch.setattr(
        cli,
        "build",
        lambda *_args, **_kwargs: pytest.fail("build should not start"),
    )

    with pytest.raises(ValueError, match="cannot build non-native macOS"):
        cli.handle_merged_pr(
            recipe_folder=recipe_folder,
            config=config,
            repo="bioconda/bioconda-recipes",
            git_range="base...head",
            package_platform=PackageSubdir.OSX_ARM64,
        )


def test_mulled_image_metadata_records_target_platform():
    image = build.mulled_image_metadata(SAMTOOLS_1_3_0, ContainerPlatform.LINUX_ARM64)
    assert image.pkg_ref == SAMTOOLS_1_3_0
    assert image.target_platform == ContainerPlatform.LINUX_ARM64


def test_mulled_image_metadata_records_native_platform(monkeypatch):
    monkeypatch.setattr(_types.platform, "machine", lambda: "aarch64")
    monkeypatch.setattr(
        build, "native_container_platform", _types.native_container_platform
    )
    image = build.mulled_image_metadata(SAMTOOLS_1_3_0)
    assert image.target_platform == ContainerPlatform.LINUX_ARM64


def test_test_package_passes_target_platform(monkeypatch, tmp_path):
    package = tmp_path / "conda-bld" / PackageSubdir.LINUX_64 / "samtools-1.3-0.tar.bz2"
    package.parent.mkdir(parents=True)
    package.write_bytes(b"")

    commands = []

    def record_run(cmd, **_kwargs):
        commands.append(cmd)
        return sp.CompletedProcess(cmd, 0)

    monkeypatch.setattr("conda_index.index.update_index", lambda _path: None)
    monkeypatch.setattr(pkg_test, "get_test_command", lambda _path: "true")
    monkeypatch.setattr(os.path, "exists", lambda path: True)
    monkeypatch.setattr(pkg_test, "run", record_run)

    pkg_test.build_and_test_mulled_image(
        package,
        target_platform=ContainerPlatform.LINUX_ARM64,
        base_image="quay.io/bioconda/base-glibc-busybox-bash:3.1",
    )

    cmd = next(cmd for cmd in commands if cmd[0] == "mulled-build")
    assert cmd[0:2] == ["mulled-build", "build-and-test"]
    assert "--target-platform" in cmd
    assert cmd[cmd.index("--target-platform") + 1] == ContainerPlatform.LINUX_ARM64


def test_test_package_prepulls_helper_images(monkeypatch, tmp_path):
    package = tmp_path / "conda-bld" / PackageSubdir.LINUX_64 / "samtools-1.3-0.tar.bz2"
    package.parent.mkdir(parents=True)
    package.write_bytes(b"")

    commands = []

    def record_run(cmd, **_kwargs):
        commands.append(cmd)
        return sp.CompletedProcess(cmd, 0)

    monkeypatch.setattr("conda_index.index.update_index", lambda _path: None)
    monkeypatch.setattr(pkg_test, "get_test_command", lambda _path: "true")
    monkeypatch.setattr(os.path, "exists", lambda path: True)
    monkeypatch.setattr(pkg_test, "run", record_run)

    pkg_test.build_and_test_mulled_image(
        package,
        target_platform=ContainerPlatform.LINUX_ARM64,
        base_image="quay.io/bioconda/base-glibc-busybox-bash:3.1",
    )

    pulls = [cmd for cmd in commands if cmd[:2] == ["docker", "pull"]]
    assert {cmd[cmd.index("--platform") + 1] for cmd in pulls} == {
        ContainerPlatform.LINUX_ARM64
    }
    refs = {cmd[-1] for cmd in pulls}
    assert "quay.io/bioconda/base-glibc-busybox-bash:3.1" in refs
    assert any("create-env" in ref for ref in refs)


@pytest.mark.parametrize(
    "configured,expected",
    [(None, "1.44"), ("1.50", "1.50")],
)
def test_involucro_wrapper_sets_docker_api_version(
    monkeypatch, tmp_path, configured, expected
):
    fake_involucro = tmp_path / "involucro"
    fake_involucro.write_text("#!/bin/sh\nprintf '%s\\n' \"$DOCKER_API_VERSION\"\n")
    fake_involucro.chmod(0o755)

    if configured is None:
        monkeypatch.delenv("DOCKER_API_VERSION", raising=False)
    else:
        monkeypatch.setenv("DOCKER_API_VERSION", configured)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")

    wrapper = Path(__file__).parents[1] / "bioconda_utils" / "involucro"
    result = sp.run([str(wrapper)], capture_output=True, text=True, check=True)
    assert result.stdout.strip() == expected


def test_recipe_builder_build_image_passes_target_platform(monkeypatch, tmp_path):
    commands = []
    builder = docker_utils.RecipeBuilder.__new__(docker_utils.RecipeBuilder)
    builder.image_build_dir = tmp_path
    builder.requirements = None
    builder.docker_temp_image = "tmp-bioconda-builder"
    builder.docker_base_image = "quay.io/bioconda/build-env:latest"
    builder.dockerfile_template = "FROM {docker_base_image}\n{proxies}\n"
    builder.target_platform = ContainerPlatform.LINUX_ARM64
    builder.build_image = True
    builder.keep_image = True

    monkeypatch.setattr(
        docker_utils.sp,
        "check_output",
        lambda _cmd: b"Docker version 24.0.0, build 0000000",
    )
    monkeypatch.setattr(
        docker_utils,
        "run",
        lambda cmd, **_kwargs: commands.append(cmd),
    )

    builder._build_image()

    assert commands
    assert commands[0][0:3] == ["docker", "build", "--platform"]
    assert commands[0][3] == ContainerPlatform.LINUX_ARM64


def test_ensure_build_image_reuses_matching_local_image(monkeypatch):
    pulls = []

    monkeypatch.setattr(
        docker_utils.sp,
        "run",
        lambda *_args, **_kwargs: Mock(returncode=0, stdout="linux/arm64\n"),
    )
    monkeypatch.setattr(
        docker_utils,
        "run",
        lambda command, **_kwargs: pulls.append(command),
    )

    docker_utils.ensure_build_image(
        "local-build-env:arm64", ContainerPlatform.LINUX_ARM64
    )

    assert pulls == []


@pytest.mark.parametrize(
    "version,explicit,environment,expected",
    [
        (
            "5.1.1.dev189+gabc",
            None,
            None,
            "quay.io/bioconda/bioconda-utils-build-env-cos7:5.1.1",
        ),
        ("5.1.1", None, None, "quay.io/bioconda/bioconda-utils-build-env-cos7:5.1.1"),
        ("5.1.1.dev189+gabc", "custom:explicit", "custom:env", "custom:explicit"),
        ("5.1.1.dev189+gabc", None, "custom:env", "custom:env"),
        ("5.1.1", "custom:explicit", None, "custom:explicit"),
    ],
)
def test_docker_build_image_selection(
    monkeypatch, version, explicit, environment, expected
):
    monkeypatch.setattr(cli, "VERSION", version)
    monkeypatch.delenv("BUILD_ENV_IMAGE", raising=False)
    if environment:
        monkeypatch.setenv("BUILD_ENV_IMAGE", environment)
    inspect = Mock(return_value=Mock(returncode=0, stdout="linux/arm64\n"))
    monkeypatch.setattr(docker_utils.sp, "run", inspect)

    assert cli._docker_build_image(explicit, ContainerPlatform.LINUX_ARM64) == expected
    inspect.assert_called_once()


def test_dev_image_failure_is_actionable(monkeypatch, caplog):
    monkeypatch.setattr(cli, "VERSION", "5.1.1.dev189+gabc")
    monkeypatch.delenv("BUILD_ENV_IMAGE", raising=False)
    monkeypatch.setattr(
        docker_utils.sp, "run", Mock(return_value=Mock(returncode=1, stdout=""))
    )
    pull = Mock(side_effect=sp.CalledProcessError(1, ["docker", "pull"]))
    monkeypatch.setattr(docker_utils, "run", pull)

    app = typer.Typer()

    @app.command()
    def build_image():
        cli._docker_build_image(None, ContainerPlatform.LINUX_ARM64)

    result = CliRunner().invoke(app, [])

    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    assert "just docker-image linux/arm64" in caplog.text
    assert "--docker-base-image" in caplog.text
    pull.assert_called_once_with(
        [
            "docker",
            "pull",
            "quay.io/bioconda/bioconda-utils-build-env-cos7:5.1.1",
            "--platform",
            ContainerPlatform.LINUX_ARM64,
        ],
        live=True,
    )


@pytest.mark.parametrize(
    "platform,base",
    [
        ("linux/amd64", "quay.io/condaforge/linux-anvil-cos7-x86_64"),
        ("linux/arm64", "quay.io/condaforge/linux-anvil-aarch64"),
    ],
)
def test_local_image_matches_installed_cli_despite_stale_metadata(
    tmp_path, monkeypatch, platform, base
):
    # Reproduce a checkout whose old egg-info disagrees with the installed CLI.
    checkout = tmp_path / "checkout"
    scripts = checkout / "scripts"
    scripts.mkdir(parents=True)
    source = Path(__file__).resolve().parents[1] / "scripts" / "build-dev-image.sh"
    script = scripts / source.name
    script.write_text(source.read_text())
    metadata = checkout / "bioconda_utils.egg-info"
    metadata.mkdir()
    (metadata / "PKG-INFO").write_text(
        "Metadata-Version: 2.4\nName: bioconda-utils\nVersion: 0.0.0\n"
    )
    executable_dir = Path(sys.executable).parent
    installed_cli = sp.run(
        [str(executable_dir / "bioconda-utils"), "--version"],
        cwd=checkout,
        capture_output=True,
        text=True,
        check=True,
    )
    version = installed_cli.stdout.strip().removeprefix(
        "This is bioconda-utils version "
    )
    assert not version.startswith("0.0.0")

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    docker = fake_bin / "docker"
    docker.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
    docker.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake_bin}:{executable_dir}:{os.environ['PATH']}")

    result = sp.run(
        ["bash", str(script), platform],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )

    assert f"BIOCONDA_UTILS_VERSION={version}" in result.stdout
    assert f"BASE_IMAGE={base}" in result.stdout
    assert f"--platform\n{platform}\n" in result.stdout
    assert (
        f"--tag\nquay.io/bioconda/bioconda-utils-build-env-cos7:{cli.extract_stable_version(version)}\n"
        in result.stdout
    )


def test_dev_image_uses_published_image_when_not_local(monkeypatch):
    monkeypatch.setattr(cli, "VERSION", "5.1.1.dev189+gabc")
    monkeypatch.delenv("BUILD_ENV_IMAGE", raising=False)
    monkeypatch.setattr(
        docker_utils.sp, "run", Mock(return_value=Mock(returncode=1, stdout=""))
    )
    pull = Mock()
    monkeypatch.setattr(docker_utils, "run", pull)

    image = cli._docker_build_image(None, ContainerPlatform.LINUX_ARM64)

    assert image == "quay.io/bioconda/bioconda-utils-build-env-cos7:5.1.1"
    pull.assert_called_once_with(
        ["docker", "pull", image, "--platform", ContainerPlatform.LINUX_ARM64],
        live=True,
    )


@pytest.mark.parametrize("local_platform", [None, "linux/amd64"])
def test_ensure_build_image_pulls_missing_or_wrong_platform_image(
    monkeypatch, local_platform
):
    pulls = []

    monkeypatch.setattr(
        docker_utils.sp,
        "run",
        lambda *_args, **_kwargs: Mock(
            returncode=0 if local_platform else 1, stdout=local_platform or ""
        ),
    )
    monkeypatch.setattr(
        docker_utils,
        "run",
        lambda command, **_kwargs: pulls.append(command),
    )

    docker_utils.ensure_build_image(
        "quay.io/bioconda/build-env:latest", ContainerPlatform.LINUX_ARM64
    )

    assert pulls == [
        [
            "docker",
            "pull",
            "quay.io/bioconda/build-env:latest",
            "--platform",
            ContainerPlatform.LINUX_ARM64,
        ]
    ]


def test_ensure_build_image_fails_when_image_cannot_be_pulled(monkeypatch):
    monkeypatch.setattr(
        docker_utils.sp,
        "run",
        lambda *_args, **_kwargs: Mock(returncode=1, stdout=""),
    )

    def fail_pull(command, **_kwargs):
        raise sp.CalledProcessError(1, command)

    monkeypatch.setattr(docker_utils, "run", fail_pull)

    with pytest.raises(sp.CalledProcessError):
        docker_utils.ensure_build_image(
            "missing-build-env:arm64", ContainerPlatform.LINUX_ARM64
        )


def _rattler_run_command(
    monkeypatch,
    tmp_path,
    container_cache,
    global_variants=None,
    recipe_dir=None,
    on_run=None,
):
    """Run build_recipe for a rattler recipe with a stubbed docker client."""
    commands = []
    builder = docker_utils.RecipeBuilder.__new__(docker_utils.RecipeBuilder)
    builder.container_cache = container_cache
    builder.container_conda_cache = container_cache / "conda"
    builder.container_rattler_cache = container_cache / "rattler"
    builder.container_staging = "/opt/host-conda-bld"
    builder.container_recipe = "/opt/recipe"
    builder.pkg_dir = tmp_path
    builder.user_info = {"uid": 1000, "gid": 1000}
    builder.target_platform = None
    builder.rattler_build_script_template = docker_utils.RATTLER_BUILD_SCRIPT_TEMPLATE
    builder.build_image = False
    builder.keep_image = True
    builder.docker_temp_image = "tmp-bioconda-builder"
    builder.docker_base_image = "quay.io/bioconda/build-env:latest"

    monkeypatch.setattr(
        docker_utils,
        "get_rattler_build_global_variants_paths",
        lambda: global_variants or [],
    )

    def record_run(cmd, **_kwargs):
        commands.append(cmd)
        if on_run is not None:
            on_run(cmd)

    monkeypatch.setattr(docker_utils, "run", record_run)

    builder.build_recipe(
        recipe_dir or tmp_path,
        build_args="",
        rattler_args="",
        env={},
        build_system=_types.BuildSystem.RATTLER,
        live_logs=False,
    )
    return commands[0], builder


@pytest.mark.parametrize("has_local_variant", [False, True])
def test_rattler_variant_configs_use_container_paths(
    monkeypatch, tmp_path, has_local_variant
):
    recipe = tmp_path / "recipe with spaces"
    recipe.mkdir()
    if has_local_variant:
        (recipe / "variants.yaml").write_text("python: ['3.12']\n")
    configs = [tmp_path / "first", tmp_path / "second"]
    for i, directory in enumerate(configs):
        directory.mkdir()
        (directory / "variants.yaml").write_text(f"value: [{i}]\n")
    global_variants = [
        configs[0] / "variants.yaml",
        tmp_path / "missing.yaml",
        configs[1] / "variants.yaml",
    ]

    previous_umask = os.umask(0o077)
    observed: dict[str, object] = {}

    def inspect_run(cmd) -> None:
        mounts = [cmd[i + 1] for i, arg in enumerate(cmd) if arg == "-v"]
        script_mount = next(
            mount for mount in mounts if mount.endswith(":/opt/build_script.bash")
        )
        script_path = Path(script_mount.split(":", 1)[0])
        observed["script_path"] = str(script_path)
        observed["script"] = script_path.read_text()
        variant_mount = next(
            mount
            for mount in mounts
            if mount.endswith(":/opt/bioconda-build-variants:ro")
        )
        staged = Path(variant_mount.split(":", 1)[0])
        observed["variant_0"] = (
            staged / "variant_0/conda_build_config.yaml"
        ).read_text()
        observed["variant_2"] = (
            staged / "variant_2/conda_build_config.yaml"
        ).read_text()
        observed["staged_mode"] = staged.stat().st_mode & 0o777
        observed["variant_0_mode"] = (staged / "variant_0").stat().st_mode & 0o777
        observed["variant_2_mode"] = (staged / "variant_2").stat().st_mode & 0o777
        observed["variant_0_file_mode"] = (
            staged / "variant_0/conda_build_config.yaml"
        ).stat().st_mode & 0o777
        observed["variant_2_file_mode"] = (
            staged / "variant_2/conda_build_config.yaml"
        ).stat().st_mode & 0o777

    try:
        cmd, builder = _rattler_run_command(
            monkeypatch,
            tmp_path,
            tmp_path / "cache",
            global_variants,
            recipe,
            on_run=inspect_run,
        )
    finally:
        os.umask(previous_umask)
    try:
        mounts = [cmd[i + 1] for i, arg in enumerate(cmd) if arg == "-v"]
        script = str(observed["script"])
        command = next(
            line
            for line in script.splitlines()
            if line.startswith("rattler-build build ")
        )
        args = shlex.split(command)
        variants = [
            args[i + 1] for i, arg in enumerate(args) if arg == "--variant-config"
        ]

        assert variants == [
            "/opt/bioconda-build-variants/variant_0/conda_build_config.yaml",
            "/opt/bioconda-build-variants/variant_2/conda_build_config.yaml",
            *(["/opt/recipe/variants.yaml"] if has_local_variant else []),
        ]
        assert observed["variant_0"] == "value: [0]\n"
        assert observed["variant_2"] == "value: [1]\n"
        assert observed["staged_mode"] == 0o755
        assert observed["variant_0_mode"] == 0o755
        assert observed["variant_2_mode"] == 0o755
        assert observed["variant_0_file_mode"] == 0o644
        assert observed["variant_2_file_mode"] == 0o644
        assert f"{recipe}:/opt/recipe" in mounts
        assert not Path(str(observed["script_path"])).exists()
    finally:
        builder.cleanup()


def test_container_cache_mounts_conda_and_rattler_subdirs(monkeypatch, tmp_path):
    cache = tmp_path / "container-cache"
    cmd, builder = _rattler_run_command(monkeypatch, tmp_path, cache)

    try:
        assert f"{cache / 'conda'}:/opt/conda/pkgs" in cmd
        assert f"{cache / 'rattler'}:/opt/rattler/cache" in cmd
        assert "RATTLER_CACHE_DIR=/opt/rattler/cache" in cmd
        assert cmd[cmd.index("RATTLER_CACHE_DIR=/opt/rattler/cache") - 1] == "-e"
    finally:
        builder.cleanup()


def test_recipe_builder_cleanup_only_removes_temporary_pkg_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(
        docker_utils,
        "load_conda_build_config",
        lambda: Mock(croot=str(tmp_path / "conda-bld"), conda_pkg_format="2"),
    )
    monkeypatch.setattr(docker_utils, "get_conda_build_config_files", list)

    builder = docker_utils.RecipeBuilder()
    temporary_pkg_dir = builder.pkg_dir
    assert temporary_pkg_dir.is_dir()
    builder.cleanup()
    assert not temporary_pkg_dir.exists()

    explicit_pkg_dir = tmp_path / "output"
    builder = docker_utils.RecipeBuilder(pkg_dir=explicit_pkg_dir)
    assert explicit_pkg_dir.is_dir()
    builder.cleanup()
    assert explicit_pkg_dir.is_dir()


@pytest.mark.parametrize("explicit_cache", [False, True])
def test_container_cache_uses_shared_root(monkeypatch, tmp_path, explicit_cache):
    from bioconda_utils.support.caching import get_cache_root

    monkeypatch.setattr(
        "bioconda_utils.support.caching.platformdirs.user_cache_path",
        lambda _app: tmp_path / "default-cache",
    )
    cli._configure_caches(tmp_path / "custom-cache" if explicit_cache else None, False)
    root = get_cache_root()
    root.mkdir(mode=0o700)
    monkeypatch.setattr(
        docker_utils,
        "load_conda_build_config",
        lambda: Mock(croot=str(tmp_path / "conda-bld"), conda_pkg_format="2"),
    )
    monkeypatch.setattr(docker_utils, "get_conda_build_config_files", list)
    builder = docker_utils.RecipeBuilder(pkg_dir=tmp_path / "packages")

    assert builder.container_cache == root / "containers"
    assert root.stat().st_mode & 0o777 == 0o700
    for directory in (
        builder.container_cache,
        builder.container_conda_cache,
        builder.container_rattler_cache,
    ):
        assert directory.is_dir()
        assert directory.stat().st_mode & 0o777 == 0o777
    cmd, builder = _rattler_run_command(monkeypatch, tmp_path, builder.container_cache)
    try:
        assert f"{root / 'containers/conda'}:/opt/conda/pkgs" in cmd
        assert f"{root / 'containers/rattler'}:/opt/rattler/cache" in cmd
    finally:
        builder.cleanup()


def test_mulled_upload_rejects_nonstandard_build_string():
    image = PkgBuildRef(name="sra-tools", version="3.4.1", build_string="2_linux_64")
    with pytest.raises(ValueError, match="Unsupported build string"):
        upload.mulled_upload(image, BIOCONTAINERS, ContainerPlatform.LINUX_AMD64)


def test_mulled_upload_passes_target_platform(monkeypatch):
    commands = []
    monkeypatch.setenv("QUAY_LOGIN", "user:token")
    monkeypatch.setattr(upload.oci, "skopeo_env", dict)
    monkeypatch.setattr(upload.oci, "skopeo_bin", lambda: "skopeo")

    def run(cmd, **_kwargs):
        commands.append(cmd)
        if "--config" in cmd:
            return type(
                "R",
                (),
                {
                    "stdout": json.dumps(
                        {
                            "os": "linux",
                            "architecture": "arm64",
                            "variant": "v8",
                        }
                    )
                },
            )()
        return type("R", (), {"stdout": "sha256:" + "a" * 64})()

    monkeypatch.setattr(
        upload,
        "run",
        run,
    )
    monkeypatch.setattr(upload.oci, "run", run)

    record = upload.mulled_upload(
        SAMTOOLS_1_3_0, BIOCONTAINERS, ContainerPlatform.LINUX_ARM64
    )

    ref = "quay.io/biocontainers/samtools:1.3--h1234567_0-arm64"
    assert any(ref in arg for arg in commands[1])
    assert record.platform_ref == ref
    assert record.digest == "sha256:" + "a" * 64


def test_mulled_upload_stages_amd64_under_suffixed_tag(monkeypatch):
    commands = []
    monkeypatch.setenv("QUAY_LOGIN", "user:token")
    monkeypatch.setattr(upload.oci, "skopeo_env", dict)
    monkeypatch.setattr(upload.oci, "skopeo_bin", lambda: "skopeo")

    def run(cmd, **_kwargs):
        commands.append(cmd)
        if "--config" in cmd:
            return type(
                "R",
                (),
                {"stdout": json.dumps({"os": "linux", "architecture": "amd64"})},
            )()
        return type("R", (), {"stdout": "sha256:" + "a" * 64})()

    monkeypatch.setattr(
        upload,
        "run",
        run,
    )
    monkeypatch.setattr(upload.oci, "run", run)

    upload.mulled_upload(SAMTOOLS_1_3_0, BIOCONTAINERS, ContainerPlatform.LINUX_AMD64)

    assert "quay.io/biocontainers/samtools:1.3--h1234567_0-amd64" in " ".join(
        commands[1]
    )


def test_mulled_upload_rejects_wrong_source_platform(monkeypatch):
    monkeypatch.setenv("QUAY_LOGIN", "user:token")
    monkeypatch.setattr(upload.oci, "skopeo_env", dict)
    monkeypatch.setattr(upload.oci, "skopeo_bin", lambda: "skopeo")
    monkeypatch.setattr(
        upload,
        "run",
        lambda _cmd, **_kwargs: type(
            "R", (), {"stdout": json.dumps({"os": "linux", "architecture": "amd64"})}
        )(),
    )
    monkeypatch.setattr(
        upload.oci,
        "run",
        lambda _cmd, **_kwargs: type(
            "R", (), {"stdout": json.dumps({"os": "linux", "architecture": "amd64"})}
        )(),
    )

    with pytest.raises(RuntimeError, match="Image platform mismatch"):
        upload.mulled_upload(
            SAMTOOLS_1_3_0, BIOCONTAINERS, ContainerPlatform.LINUX_ARM64
        )


def test_upload_mulled_image_source_records_destination_digest(monkeypatch):
    commands = []
    monkeypatch.setenv("QUAY_LOGIN", "user:token")
    monkeypatch.setattr(upload.oci, "skopeo_env", dict)
    monkeypatch.setattr(upload.oci, "skopeo_bin", lambda: "skopeo")

    def run(cmd, **_kwargs):
        commands.append(cmd)
        if "--config" in cmd:
            return type(
                "R",
                (),
                {"stdout": json.dumps({"os": "linux", "architecture": "arm64"})},
            )()
        if "--format" in cmd:
            return type("R", (), {"stdout": "sha256:" + "d" * 64})()
        return type("R", (), {"stdout": ""})()

    monkeypatch.setattr(upload, "run", run)
    monkeypatch.setattr(upload.oci, "run", run)

    record = upload.upload_mulled_image_source(
        "docker-archive:/tmp/samtools.tar.gz",
        "quay.io/biocontainers/samtools:1.3--h1234567_0",
        ContainerPlatform.LINUX_ARM64,
    )

    assert commands[1][0:4] == ["skopeo", "--command-timeout", "600s", "copy"]
    assert commands[2][0:4] == ["skopeo", "inspect", "--format", "{{.Digest}}"]
    assert (
        commands[2][-1]
        == "docker://quay.io/biocontainers/samtools:1.3--h1234567_0-arm64"
    )
    assert record.digest == "sha256:" + "d" * 64


def test_upload_mulled_image_source_requires_registry_auth_by_default(monkeypatch):
    monkeypatch.delenv("QUAY_LOGIN", raising=False)
    monkeypatch.delenv("QUAY_OAUTH_TOKEN", raising=False)

    with pytest.raises(ValueError, match="--use-existing-auth"):
        upload.upload_mulled_image_source(
            "docker-archive:/tmp/samtools.tar.gz",
            "quay.io/biocontainers/samtools:1.3--h1234567_0",
            ContainerPlatform.LINUX_ARM64,
        )


def test_upload_mulled_image_source_can_use_ambient_registry_auth(monkeypatch):
    commands = []
    monkeypatch.delenv("QUAY_LOGIN", raising=False)
    monkeypatch.delenv("QUAY_OAUTH_TOKEN", raising=False)
    monkeypatch.setattr(upload.oci, "skopeo_env", dict)
    monkeypatch.setattr(upload.oci, "skopeo_bin", lambda: "skopeo")

    def run(cmd, **_kwargs):
        commands.append(cmd)
        if "--config" in cmd:
            return type(
                "R",
                (),
                {"stdout": json.dumps({"os": "linux", "architecture": "arm64"})},
            )()
        if "--format" in cmd:
            return type("R", (), {"stdout": "sha256:" + "d" * 64})()
        return type("R", (), {"stdout": ""})()

    monkeypatch.setattr(upload, "run", run)
    monkeypatch.setattr(upload.oci, "run", run)

    upload.upload_mulled_image_source(
        "docker-archive:/tmp/samtools.tar.gz",
        "quay.io/biocontainers/samtools:1.3--h1234567_0",
        ContainerPlatform.LINUX_ARM64,
        use_existing_auth=True,
    )

    assert "--dest-creds" not in commands[1]
    assert "--creds" not in commands[2]


def test_purge_image_removes_biocontainers_local_image(monkeypatch):
    commands = []
    monkeypatch.setattr(
        docker_utils,
        "run",
        lambda cmd, **_kwargs: commands.append(cmd),
    )

    # purgeImage must target the canonical biocontainers local image that
    # mulled-build produced -- NOT the upload target namespace. Regression test
    # for a crash where it ran `docker rmi quay.io/<upload-target>/...` against
    # an image that was never tagged locally, raising CalledProcessError and
    # aborting the build after a successful upload.
    docker_utils.purgeImage(SAMTOOLS_1_3_0, ContainerPlatform.LINUX_ARM64)
    docker_utils.purgeImage(SAMTOOLS_1_3_0, ContainerPlatform.LINUX_AMD64)

    assert commands == [
        ["docker", "rmi", "quay.io/biocontainers/samtools:1.3--h1234567_0-arm64"],
        ["docker", "rmi", "quay.io/biocontainers/samtools:1.3--h1234567_0"],
    ]


def test_mulled_upload_sources_local_image_from_biocontainers(monkeypatch):
    """mulled_upload must copy from the biocontainers local image regardless of
    the upload target namespace, because mulled-build always tags the local
    image as biocontainers. Guards the same namespace split that broke
    purgeImage: the destination is target-namespaced, but the source is not."""
    monkeypatch.setenv("QUAY_LOGIN", "user:token")
    monkeypatch.setattr(upload.oci, "skopeo_env", dict)
    monkeypatch.setattr(upload.oci, "skopeo_bin", lambda: "skopeo")

    sources = []

    def run(cmd, **_kwargs):
        if "copy" in cmd:
            sources.append(cmd[cmd.index("copy") + 1])
        if "--config" in cmd:
            return type(
                "R",
                (),
                {"stdout": json.dumps({"os": "linux", "architecture": "amd64"})},
            )()
        return type("R", (), {"stdout": "sha256:" + "a" * 64})()

    monkeypatch.setattr(upload, "run", run)
    monkeypatch.setattr(upload.oci, "run", run)

    # Upload to a NON-biocontainers target: the destination is quay0-namespaced,
    # but the skopeo copy source must still be the biocontainers local image.
    upload.mulled_upload(
        SAMTOOLS_1_3_0,
        _types.QuayUploadTarget("quay0"),
        ContainerPlatform.LINUX_AMD64,
    )

    assert sources == ["docker-daemon:quay.io/biocontainers/samtools:1.3--h1234567_0"]


def test_utils_run_logs_and_redacts_secrets(caplog):
    with caplog.at_level(logging.INFO):
        run(["echo", "hello", "world"])
        assert "(COMMAND) echo hello world" in caplog.text

    caplog.clear()
    with caplog.at_level(logging.INFO):
        run(["echo", "supersecret123", "public"], secrets=["supersecret123"])
        assert "(COMMAND) echo <hidden> public" in caplog.text
        assert "supersecret123" not in caplog.text

    caplog.clear()
    with caplog.at_level(logging.INFO):
        # A bare string is a single secret, not a sequence of characters
        run(["echo", "supersecret123", "public"], secrets="supersecret123")
        assert "(COMMAND) echo <hidden> public" in caplog.text
        assert "supersecret123" not in caplog.text


def test_utils_run_rejects_removed_redacted_secrets_kwarg():
    # The pre-`secrets` kwarg is gone; unknown kwargs are forwarded to Popen,
    # which rejects it instead of silently skipping redaction.
    with pytest.raises(TypeError):
        run(["echo", "hello"], redacted_secrets=["s3cret"])


def test_utils_run_redacts_secret_split_by_ansi(caplog):
    token = "bi-0123456789abcdef0123456789abcdef"
    colored_token = (
        f"\x1b[32m{token[:3]}\x1b[0m"
        f"\x1b[93m{token[3:20]}\x1b[0m"
        f"\x1b[1m{token[20:]}\x1b[0m"
    )
    script = f"print('anaconda --verbose -t {colored_token} upload pkg')"

    with caplog.at_level(logging.INFO):
        run([sys.executable, "-c", script], secrets=[token], live=True)

    assert token not in caplog.text
    assert "\x1b" not in caplog.text
    assert "anaconda --verbose -t <hidden> upload pkg" in caplog.text


@pytest.mark.parametrize("explicit_token", [None, "explicit-test-token"])
def test_anaconda_upload_passes_token_in_plain_child_environment(
    monkeypatch, tmp_path, explicit_token
):
    package = tmp_path / "example-1.0-0.conda"
    package.write_bytes(b"")
    monkeypatch.setenv("ANACONDA_TOKEN", "ci-test-token")
    monkeypatch.setenv("BINSTAR_API_TOKEN", "inherited-test-token")
    monkeypatch.setenv("ANACONDA_API_TOKEN", "another-test-token")
    upload_run = Mock()
    monkeypatch.setattr(upload, "run", upload_run)

    assert upload.anaconda_upload(package, token=explicit_token, label="test")

    token = explicit_token or "ci-test-token"
    upload_run.assert_called_once_with(
        ["anaconda", "upload", str(package), "--label", "test"],
        env={
            **os.environ,
            "BINSTAR_API_TOKEN": token,
            "NO_COLOR": "1",
            "TTY_COMPATIBLE": "0",
        },
        secrets=[token],
        stdin=sp.DEVNULL,
    )
    assert os.environ["BINSTAR_API_TOKEN"] == "inherited-test-token"
