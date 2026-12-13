import gzip
import subprocess
from pathlib import Path
from unittest.mock import Mock

import networkx as nx
import pytest

from bioconda_utils import build
from bioconda_utils._types import Config, ContainerPlatform, PkgBuildRef, RecipePath
from bioconda_utils.containers import pkg_test
from bioconda_utils.recipes import BuildSystem


@pytest.mark.parametrize(
    ("require_image", "temporary_success", "expect_image"),
    [(True, True, True), (False, True, False), (False, False, True)],
)
def test_native_container_mode(
    monkeypatch, require_image, temporary_success, expect_image
):
    temporary = Mock(return_value=object() if temporary_success else None)
    persistent = Mock()
    monkeypatch.setattr(pkg_test, "test_package_in_temporary_container", temporary)
    monkeypatch.setattr(pkg_test, "build_and_test_mulled_image", persistent)
    image = build._test_container(
        Path("one-1.0-h123_0.conda"),
        require_image=require_image,
        base_image="base",
        conda_image="conda",
        live_logs=False,
        target_platform=None,
    )
    assert temporary.called is not require_image
    assert persistent.called is expect_image
    assert (image is not None) is expect_image


@pytest.mark.parametrize("exit_code", [0, 1])
def test_export_container(tmp_path, monkeypatch, exit_code):
    docker = tmp_path / "docker"
    docker.write_text(f'#!/bin/sh\necho "$@"\nexit {exit_code}\n')
    docker.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    image = build.MulledImage(
        PkgBuildRef("one", "1.0", "h123_0"), ContainerPlatform.LINUX_AMD64
    )
    directory = tmp_path / "images"
    archive = directory / "one---1.0--h123_0.tar.gz"
    if exit_code:
        with pytest.raises(subprocess.CalledProcessError):
            build.export_container(image, directory)
        assert not archive.exists()
    else:
        build.export_container(image, directory)
        with gzip.open(archive, "rt") as file:
            assert file.read().strip() == "save quay.io/biocontainers/one:1.0--h123_0"


def test_build_recipes_exports_without_upload_target(tmp_path, monkeypatch):
    recipe = RecipePath(tmp_path / "one", BuildSystem.CONDA)
    dag = nx.DiGraph()
    dag.add_node("one")
    monkeypatch.setattr(
        build.graph, "build", Mock(return_value=(dag, {"one": [recipe]}))
    )
    monkeypatch.setattr(build, "load_rattler_build_global_variants", Mock())
    paths = Mock(return_value=[tmp_path / "one-1.0-h1234567_0.conda"])
    monkeypatch.setattr(build, "get_package_paths", paths)
    image = build.MulledImage(
        PkgBuildRef("one", "1.0", "h123_0"), ContainerPlatform.LINUX_AMD64
    )
    build_recipe = Mock(return_value=build.BuildResult(True, [image]))
    export = Mock()
    monkeypatch.setattr(build, "build", build_recipe)
    monkeypatch.setattr(build, "export_container", export)

    directory = tmp_path / "images"
    assert build.build_recipes(
        tmp_path,
        Config(),
        [recipe],
        force=True,
        keep_old_work=True,
        docker_builder=Mock(pkg_dir=tmp_path),
        container_test=False,
        container_export=directory,
        mulled_upload_target=None,
    )
    assert paths.call_args.kwargs["validate_manifests"] is True
    build_recipe.assert_called_once()
    assert build_recipe.call_args.kwargs["container_build"] is True
    export.assert_called_once_with(image, directory)
