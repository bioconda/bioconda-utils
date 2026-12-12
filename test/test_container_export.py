import gzip
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

from bioconda_utils import build
from bioconda_utils._types import ContainerPlatform, PkgBuildRef
from bioconda_utils.containers import pkg_test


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
