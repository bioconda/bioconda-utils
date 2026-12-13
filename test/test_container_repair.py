"""Repair policy with a simulated registry and published package artifacts."""

from dataclasses import replace
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from bioconda_utils import cli
from bioconda_utils._types import Channel, PackageRecord, PackageSubdir
from bioconda_utils.containers import repair
from bioconda_utils.containers.container_manifests import canonical_image_ref
from bioconda_utils.containers.repair import (
    AMD64,
    ARM64,
    TARGET,
    Repair,
    group_packages,
    manifests,
)


def package(build="h1234567_1", timestamp=10, subdir=PackageSubdir.LINUX_64):
    return PackageRecord(
        name="example",
        version="1",
        build=build,
        build_number=int(build.split("_")[-1]),
        filename=f"example-1-{build}.conda",
        timestamp=timestamp,
        sha256="f" * 64,
        subdir=subdir,
        channel=Channel("bioconda"),
        depends=(),
    )


def test_canonical_image_ref():
    pkg = package()
    assert (
        canonical_image_ref(pkg.build_ref, TARGET)
        == "quay.io/biocontainers/example:1--h1234567_1"
    )


@pytest.fixture
def registry(monkeypatch):
    state = {}
    monkeypatch.setattr(repair, "native_container_platform", lambda: AMD64)
    monkeypatch.setattr(
        manifests,
        "_current_descriptors",
        lambda ref, creds: state.get(ref),
    )

    def publish(ref, descriptors, *, creds):
        state[ref] = {d.platform: d.digest for d in descriptors}

    monkeypatch.setattr(manifests, "_publish_manifest", publish)
    return state


def job(**kwargs):
    return replace(Repair(5, False, False, False, True, None), **kwargs)


def test_repair_keeps_old_platform_and_is_idempotent(registry):
    new = package()
    old = package("h1111111_0", 1)
    arm = package("h2222222_0", 1, PackageSubdir.LINUX_AARCH64)
    groups = group_packages([new, old, arm], 5)
    (alias,) = groups
    registry[alias] = {AMD64: "old", ARM64: "arm"}
    registry[canonical_image_ref(old.build_ref, TARGET)] = {AMD64: "old"}
    registry[canonical_image_ref(arm.build_ref, TARGET)] = {ARM64: "arm"}
    registry[
        manifests.platform_ref(canonical_image_ref(new.build_ref, TARGET), AMD64)
    ] = {AMD64: "new"}
    plan = job(dry_run=True)
    assert plan.run(groups) == 0 and plan.changed == 2
    assert canonical_image_ref(new.build_ref, TARGET) not in registry
    assert job(manifests_only=True).run(groups) == 0
    assert registry[alias] == {AMD64: "new", ARM64: "arm"}
    assert registry[canonical_image_ref(new.build_ref, TARGET)] == {AMD64: "new"}
    second = job()
    assert second.run(groups) == 0 and second.changed == 0


def test_preserve_unknown_digest(registry):
    pkg = package()
    groups = group_packages([pkg], 5)
    (alias,) = groups
    registry[alias] = {AMD64: "unknown"}
    registry[canonical_image_ref(pkg.build_ref, TARGET)] = {AMD64: "candidate"}
    assert job().run(groups) == 1
    assert registry[alias] == {AMD64: "unknown"}


def test_conflict_fails_only_affected_variant(registry, caplog):
    valid = package("py311h1234567_1")
    registry[canonical_image_ref(valid.build_ref, TARGET)] = {AMD64: "ok"}
    groups = group_packages([package(), package("haaaaaaa_1", 9), valid], 5)
    assert job().run(groups) == 1
    assert "Conflicting builds" in caplog.text
    assert registry[
        manifests.multiarch_ref(canonical_image_ref(valid.build_ref, TARGET))
    ] == {AMD64: "ok"}


def test_scope_and_formats(tmp_path):
    pkg = package()
    tar = replace(pkg, filename=pkg.filename.replace(".conda", ".tar.bz2"))
    assert repair.candidates([pkg, tar], tmp_path) == {AMD64: [pkg]}
    assert not group_packages(
        [
            replace(pkg, name="bioconda-repodata-patches"),
            package("0"),
            package(timestamp=1),
        ],
        5,
    )


@pytest.mark.parametrize(
    "extra,expected",
    [({}, [AMD64]), ({"additional-platforms": ["linux-aarch64"]}, [AMD64, ARM64])],
)
def test_noarch_eligibility(monkeypatch, tmp_path, extra, expected):
    pkg = package(subdir="noarch")
    monkeypatch.setattr(repair, "download", lambda pkg, root: root / pkg.filename)
    monkeypatch.setattr(repair, "recipe_extra", lambda path: extra)
    assert list(repair.candidates([pkg], tmp_path)) == expected


def test_native_rebuild_and_staging_only(monkeypatch, registry):
    pkg = package()
    groups = group_packages([pkg], 5)
    monkeypatch.setattr(repair, "download", lambda pkg, root: root / pkg.filename)
    monkeypatch.setattr(
        repair, "recipe_extra", lambda path: {"container": {"extended-base": True}}
    )
    build = Mock()
    push = Mock(
        return_value=manifests.MulledImageRecord(
            canonical_image_ref(pkg.build_ref, TARGET), AMD64, "staging", "digest"
        )
    )
    monkeypatch.setattr(repair.pkg_test, "build_and_test_mulled_image", build)
    monkeypatch.setattr(repair.upload, "mulled_upload", push)
    assert job(dry_run=True).run(groups) == 0
    assert job(manifests_only=True).run(groups) == 1
    build.assert_not_called()
    push.assert_not_called()
    assert job(images_only=True).run(groups) == 0
    assert "debian" in build.call_args.kwargs["base_image"]
    push.assert_called_once()
    assert not registry


def test_missing_old_image_is_never_rebuilt(monkeypatch, registry):
    arm = package(subdir=PackageSubdir.LINUX_AARCH64)
    registry[canonical_image_ref(arm.build_ref, TARGET)] = {ARM64: "arm"}
    build = Mock()
    monkeypatch.setattr(repair.pkg_test, "build_and_test_mulled_image", build)
    assert job().run(group_packages([arm, package(timestamp=1)], 5)) == 1
    build.assert_not_called()


def test_concurrent_update(registry):
    registry["ref"] = {AMD64: "changed"}
    with pytest.raises(RuntimeError, match="changed during repair"):
        manifests.reconcile_manifest("ref", [], expected_current={})


@pytest.mark.parametrize(
    "args", [["--since", "0d"], ["--images-only", "--manifests-only"]]
)
def test_cli_validation(args):
    assert CliRunner().invoke(cli.app, ["repair-containers", *args]).exit_code == 2


@pytest.mark.parametrize(
    "filename,body",
    [
        (
            "meta.yaml",
            "package: {name: example}\nextra: {container: {extended-base: true}}",
        ),
        (
            "rendered_recipe.yaml",
            "recipe:\n  package: {name: example}\n  extra: {container: {extended-base: true}}",
        ),
    ],
)
def test_embedded_recipe(tmp_path, filename, body):
    import io
    import tarfile

    path = tmp_path / "example-1-h1234567_1.tar.bz2"
    with tarfile.open(path, "w:bz2") as archive:
        info = tarfile.TarInfo(f"info/recipe/{filename}")
        info.size = len(body)
        archive.addfile(info, io.BytesIO(body.encode()))
    assert repair.recipe_extra(path) == {"container": {"extended-base": True}}


def test_checksum_failure_prevents_build(monkeypatch, registry, tmp_path):
    from unittest.mock import MagicMock

    response = MagicMock()
    response.__enter__.return_value.iter_content.return_value = [b"unexpected data"]
    monkeypatch.setattr(repair.requests, "get", Mock(return_value=response))
    with pytest.raises(ValueError, match="SHA256 mismatch"):
        repair.download(package(), tmp_path)
    assert not (tmp_path / "linux-64" / package().filename).exists()


def test_cli_dry_run(monkeypatch, registry):
    pkg = package()
    registry[canonical_image_ref(pkg.build_ref, TARGET)] = {AMD64: "digest"}
    discover = Mock(return_value=group_packages([pkg], 5))
    monkeypatch.setattr(repair, "discover", discover)
    monkeypatch.setattr(cli, "_configure_caches", Mock())
    monkeypatch.setattr(cli, "_setup_runtime", Mock())
    result = CliRunner().invoke(
        cli.app,
        ["repair-containers", "--dry-run", "--package", "example", "--since", "24h"],
    )
    assert result.exit_code == 0, result.output
    assert discover.call_args.args[0] == ["example"]
    assert len(registry) == 1
