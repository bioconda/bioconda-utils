"""Repair policy with a simulated registry and published package artifacts."""

import logging
from dataclasses import replace
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from bioconda_utils import cli
from bioconda_utils._types import Channel, PackageRecord, PackageSubdir
from bioconda_utils.conda.repodata import RepoData
from bioconda_utils.containers import pkg_test, repair
from bioconda_utils.containers.container_manifests import canonical_image_ref
from bioconda_utils.containers.repair import (
    AMD64,
    ARM64,
    TARGET,
    Repair,
    RepairMode,
    RepairOptions,
    group_by_multiarch_ref,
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


@pytest.fixture(autouse=True)
def _skip_quay_visibility(monkeypatch):
    monkeypatch.setattr(manifests, "ensure_quay_repository", lambda *_args: None)


@pytest.fixture
def registry(monkeypatch):
    state = {}
    monkeypatch.setattr(
        manifests,
        "inspect_manifest",
        lambda ref, creds: state.get(ref),
    )

    def publish(ref, descriptors, *, creds):
        state[ref] = {d.platform: d.digest for d in descriptors}

    monkeypatch.setattr(manifests, "_publish_manifest", publish)
    return state


def job(**kwargs):
    return Repair(
        options=RepairOptions(since_ms=5, use_existing_auth=True, **kwargs), creds=None
    )


def test_repair_keeps_old_platform_and_is_idempotent(registry):
    new = package()
    old = package("h1111111_0", 1)
    arm = package("h2222222_0", 1, PackageSubdir.LINUX_AARCH64)
    records = [new, old, arm]
    (multiarch_ref,) = group_by_multiarch_ref(records, job().options)
    registry[multiarch_ref] = {AMD64: "old", ARM64: "arm"}
    registry[canonical_image_ref(old.build_ref, TARGET)] = {AMD64: "old"}
    registry[canonical_image_ref(arm.build_ref, TARGET)] = {ARM64: "arm"}
    registry[
        manifests.platform_ref(canonical_image_ref(new.build_ref, TARGET), AMD64)
    ] = {AMD64: "new"}
    plan = job(dry_run=True)
    assert plan.run(records) == 0 and plan.changed == 2
    assert canonical_image_ref(new.build_ref, TARGET) not in registry
    assert job(mode=RepairMode.MANIFESTS_ONLY).run(records) == 0
    assert registry[multiarch_ref] == {AMD64: "new", ARM64: "arm"}
    assert registry[canonical_image_ref(new.build_ref, TARGET)] == {AMD64: "new"}
    assert registry[canonical_image_ref(old.build_ref, TARGET)] == {AMD64: "old"}
    assert registry[canonical_image_ref(arm.build_ref, TARGET)] == {ARM64: "arm"}
    second = job()
    assert second.run(records) == 0 and second.changed == 0


def test_preserve_unknown_digest(registry):
    pkg = package()
    records = [pkg]
    (multiarch_ref,) = group_by_multiarch_ref(records, job().options)
    registry[multiarch_ref] = {AMD64: "unknown"}
    registry[canonical_image_ref(pkg.build_ref, TARGET)] = {AMD64: "candidate"}
    assert job().run(records) == 1
    assert registry[multiarch_ref] == {AMD64: "unknown"}


def test_conflict_fails_only_affected_variant(registry, caplog):
    valid = package("py311h1234567_1")
    registry[canonical_image_ref(valid.build_ref, TARGET)] = {AMD64: "ok"}
    records = [package(), package("haaaaaaa_1", 9), valid]
    assert job().run(records) == 1
    assert "Conflicting builds" in caplog.text
    assert registry[
        manifests.multiarch_ref(canonical_image_ref(valid.build_ref, TARGET))
    ] == {AMD64: "ok"}


def test_scope_and_formats():
    pkg = package()
    tar = replace(pkg, filename=pkg.filename.replace(".conda", ".tar.bz2"))
    assert list(group_by_multiarch_ref([pkg, tar], job().options).values()) == [[pkg]]
    assert not group_by_multiarch_ref(
        [
            replace(pkg, name="bioconda-repodata-patches"),
            package("0"),
            package(timestamp=1),
        ],
        job().options,
    )


@pytest.mark.parametrize(
    "extra,expected",
    [({}, [AMD64]), ({"additional-platforms": ["linux-aarch64"]}, [AMD64, ARM64])],
)
def test_noarch_eligibility(extra, expected):
    pkg = package(subdir="noarch")
    noarch = {pkg.build_ref: pkg_test.ContainerSettings.from_extra(extra)}
    assert list(repair.select_builds([pkg], noarch, job().options)) == expected


def test_rebuild_and_staging_only(monkeypatch, registry):
    pkg = package()
    records = [pkg]
    monkeypatch.setattr(
        repair, "download_package", lambda pkg, root: root / pkg.filename
    )
    monkeypatch.setattr(
        pkg_test.ContainerSettings,
        "from_package",
        lambda path: pkg_test.ContainerSettings(extended_base=True),
    )
    build = Mock()
    push = Mock(
        return_value=manifests.MulledImageRecord(
            canonical_image_ref(pkg.build_ref, TARGET), AMD64, "staging", "digest"
        )
    )
    purge = Mock()
    monkeypatch.setattr(repair.pkg_test, "build_and_test_mulled_image", build)
    monkeypatch.setattr(repair.upload, "mulled_upload", push)
    monkeypatch.setattr(repair.docker_utils, "purgeImage", purge)
    preview = job(dry_run=True)
    with monkeypatch.context() as dry_run:
        dry_run.setattr(repair, "MulledImageRecord", Mock(side_effect=AssertionError))
        assert preview.run(records) == 0
    assert (preview.built, preview.changed) == (1, 2)
    assert not registry
    assert job(mode=RepairMode.MANIFESTS_ONLY).run(records) == 1
    build.assert_not_called()
    push.assert_not_called()
    assert job(mode=RepairMode.IMAGES_ONLY).run(records) == 0
    assert "debian" in build.call_args.kwargs["base_image"]
    push.assert_called_once()
    purge.assert_called_once_with(pkg.build_ref, AMD64)
    assert not registry


def test_upload_failure_keeps_local_image(monkeypatch, registry):
    pkg = package()
    monkeypatch.setattr(
        repair, "download_package", lambda pkg, root: root / pkg.filename
    )
    monkeypatch.setattr(
        pkg_test.ContainerSettings,
        "from_package",
        lambda path: pkg_test.ContainerSettings(),
    )
    monkeypatch.setattr(repair.pkg_test, "build_and_test_mulled_image", Mock())
    monkeypatch.setattr(
        repair.upload, "mulled_upload", Mock(side_effect=RuntimeError("upload failed"))
    )
    purge = Mock()
    monkeypatch.setattr(repair.docker_utils, "purgeImage", purge)
    assert job().run([pkg]) == 1
    purge.assert_not_called()


@pytest.mark.parametrize("mode", [RepairMode.ALL, RepairMode.IMAGES_ONLY])
@pytest.mark.parametrize("selected", [None, AMD64, ARM64])
def test_platform_builds(monkeypatch, registry, mode, selected):
    pkg = package(subdir="noarch")
    settings = pkg_test.ContainerSettings.from_extra(
        {"additional-platforms": ["linux-aarch64"]}
    )
    monkeypatch.setattr(
        repair, "download_package", lambda pkg, root: root / pkg.filename
    )
    monkeypatch.setattr(
        pkg_test.ContainerSettings, "from_package", lambda path: settings
    )
    build = Mock()
    monkeypatch.setattr(pkg_test, "build_and_test_mulled_image", build)
    ref = canonical_image_ref(pkg.build_ref, TARGET)

    def upload(build_ref, target, platform, **kwargs):
        return manifests.MulledImageRecord(
            ref, platform, "staging", f"{platform}-digest"
        )

    purge = Mock()
    monkeypatch.setattr(repair.upload, "mulled_upload", upload)
    monkeypatch.setattr(repair.docker_utils, "purgeImage", purge)
    run = (
        job(mode=mode, platforms=frozenset([selected])) if selected else job(mode=mode)
    )
    assert run.run([pkg]) == 0
    expected = [selected] if selected else [AMD64, ARM64]
    assert [call.kwargs["target_platform"] for call in build.call_args_list] == expected
    assert [call.args for call in purge.call_args_list] == [
        (pkg.build_ref, platform) for platform in expected
    ]
    if mode == RepairMode.ALL:
        assert (
            registry[ref]
            == registry[manifests.multiarch_ref(ref)]
            == {target: f"{target}-digest" for target in expected}
        )
    else:
        assert not registry


def test_missing_old_image_is_never_rebuilt(monkeypatch, registry):
    arm = package(subdir=PackageSubdir.LINUX_AARCH64)
    registry[canonical_image_ref(arm.build_ref, TARGET)] = {ARM64: "arm"}
    build = Mock()
    monkeypatch.setattr(repair.pkg_test, "build_and_test_mulled_image", build)
    assert job().run([arm, package(timestamp=1)]) == 1
    build.assert_not_called()


def test_concurrent_update(registry):
    registry["ref"] = {AMD64: "changed"}
    with pytest.raises(RuntimeError, match="changed during repair"):
        manifests.reconcile_manifest("ref", [], expected_current={})


@pytest.mark.parametrize(
    "args",
    [
        ["--platform", "linux-riscv64"],
        ["--platform", "osx-arm64"],
        ["--platform", "linux/amd64"],
        ["--since", "0d"],
        ["--images-only", "--manifests-only"],
    ],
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
    assert pkg_test.ContainerSettings.from_package(path) == pkg_test.ContainerSettings(
        extended_base=True
    )


def test_checksum_failure_prevents_build(monkeypatch, registry, tmp_path):
    from unittest.mock import MagicMock

    response = MagicMock()
    response.__enter__.return_value.iter_content.return_value = [b"unexpected data"]
    monkeypatch.setattr(repair.requests, "get", Mock(return_value=response))
    with pytest.raises(ValueError, match="SHA256 mismatch"):
        repair.download_package(package(), tmp_path)
    assert not (tmp_path / "linux-64" / package().filename).exists()


def test_repair_options_all_includes_packages_without_timestamp():
    options = RepairOptions(since_ms=None)
    assert options.in_window(package(timestamp=1))
    assert options.in_window(package(timestamp=None))
    assert not RepairOptions(since_ms=5).in_window(package(timestamp=None))


@pytest.mark.parametrize(
    "since,old_timestamp,expected_log,expected_groups",
    [
        (None, 1, "built in the last 7d", "0 groups"),
        ("all", 1, "Scanning all packages regardless of build time", "1 groups"),
        ("24h", 2_000_000_000_000, "built in the last 24h", "1 groups"),
    ],
)
def test_cli_repair_window_logging_and_filtering(
    monkeypatch, registry, caplog, since, old_timestamp, expected_log, expected_groups
):
    pkg = package()
    registry[canonical_image_ref(pkg.build_ref, TARGET)] = {AMD64: "digest"}
    discover = Mock(return_value=[replace(pkg, timestamp=old_timestamp)])
    monkeypatch.setattr(RepoData, "get_packages", discover)
    monkeypatch.setattr(RepoData, "config", None)
    monkeypatch.setattr(cli, "_configure_caches", Mock())
    monkeypatch.setattr(cli, "_setup_runtime", Mock())
    args = ["repair-containers", "--dry-run", "--package", "example"]
    if since is not None:
        args.extend(["--since", since])
    with caplog.at_level(logging.INFO):
        result = CliRunner().invoke(cli.app, args)
    assert result.exit_code == 0, result.output
    assert expected_log in caplog.text
    assert expected_groups in caplog.text


@pytest.mark.parametrize(
    "platforms", [["linux-64"], ["linux-aarch64"], ["linux-aarch64", "linux-64"]]
)
def test_cli_dry_run(monkeypatch, registry, platforms):
    pkg = package()
    registry[canonical_image_ref(pkg.build_ref, TARGET)] = {AMD64: "digest"}
    discover = Mock(return_value=[replace(pkg, timestamp=2_000_000_000_000)])
    monkeypatch.setattr(RepoData, "get_packages", discover)
    monkeypatch.setattr(RepoData, "config", None)
    monkeypatch.setattr(cli, "_configure_caches", Mock())
    monkeypatch.setattr(cli, "_setup_runtime", Mock())
    result = CliRunner().invoke(
        cli.app,
        [
            "repair-containers",
            "--dry-run",
            "--package",
            "example",
            "--since",
            "24h",
            *(arg for target in platforms for arg in ("--platform", target)),
        ],
    )
    assert result.exit_code == 0, result.output
    assert discover.call_args.args[0].names == ("example",)
    assert set(discover.call_args.args[0].subdirs) == {
        "noarch",
        *platforms,
    }
    assert len(registry) == 1


def test_select_builds_uses_build_numbers_and_keeps_history():
    older = package("h1111111_0", timestamp=20)
    latest = package("h2222222_2", timestamp=2)
    middle = package("h3333333_1", timestamp=None)
    arm = package("h4444444_0", timestamp=1, subdir=PackageSubdir.LINUX_AARCH64)
    histories = repair.select_builds([older, latest, arm, middle], {}, job().options)
    assert histories[AMD64].newest == latest
    assert histories[AMD64].older == (middle, older)
    assert histories[ARM64].newest == arm
    assert list(histories[AMD64].repair_targets(job().options)) == [latest, older]
    images = job(mode=RepairMode.IMAGES_ONLY)
    assert list(histories[AMD64].repair_targets(images.options)) == [older]
    assert not list(histories[ARM64].repair_targets(images.options))


def test_select_builds_rejects_mismatched_build_number():
    with pytest.raises(ValueError, match="Build number mismatch"):
        repair.select_builds([replace(package(), build_number=2)], {}, job().options)


@pytest.mark.parametrize(
    "extra",
    [
        [],
        {"container": "busybox"},
        {"container": {"extended-base": "false"}},
        {"additional-platforms": "linux-aarch64"},
        {"additional_platforms": [42]},
    ],
)
def test_container_settings_reject_malformed_settings(extra):
    with pytest.raises(TypeError):
        pkg_test.ContainerSettings.from_extra(extra)


def test_noarch_manifest_is_published_once_per_ref(monkeypatch, registry):
    pkg = package(subdir="noarch")
    ref = canonical_image_ref(pkg.build_ref, TARGET)
    multiarch_ref = manifests.multiarch_ref(ref)
    monkeypatch.setattr(
        repair, "download_package", lambda pkg, root: root / pkg.filename
    )
    settings = Mock(
        return_value=pkg_test.ContainerSettings.from_extra(
            {"additional_platforms": ["linux-aarch64"]}
        )
    )
    monkeypatch.setattr(pkg_test.ContainerSettings, "from_package", settings)
    for platform in (AMD64, ARM64):
        registry[manifests.platform_ref(ref, platform)] = {
            platform: f"{platform}-digest"
        }
    publish = Mock(wraps=manifests._publish_manifest)
    monkeypatch.setattr(manifests, "_publish_manifest", publish)
    run = job(mode=RepairMode.MANIFESTS_ONLY)
    assert run.run([pkg]) == 0
    settings.assert_called_once()
    assert [call.args[0] for call in publish.call_args_list] == [ref, multiarch_ref]
    assert (
        registry[ref]
        == registry[multiarch_ref]
        == {AMD64: "linux/amd64-digest", ARM64: "linux/arm64-digest"}
    )


def test_second_platform_conflict_prevents_partial_publication(registry):
    amd = package()
    arm = package("h1111111_1", subdir=PackageSubdir.LINUX_AARCH64)
    for pkg, platform in ((amd, AMD64), (arm, ARM64)):
        ref = canonical_image_ref(pkg.build_ref, TARGET)
        registry[manifests.platform_ref(ref, platform)] = {platform: "new"}
    registry[manifests.multiarch_ref(ref)] = {ARM64: "unidentified"}
    before = registry.copy()
    assert job().run([amd, arm]) == 1
    assert registry == before


def test_staging_skips_unrelated_noarch_history(monkeypatch, registry):
    recent = package()
    older = package("h1111111_0", timestamp=1, subdir="noarch")
    registry[canonical_image_ref(recent.build_ref, TARGET)] = {AMD64: "available"}
    download = Mock(side_effect=AssertionError)
    monkeypatch.setattr(repair, "download_package", download)
    assert job(mode=RepairMode.IMAGES_ONLY).run([recent, older]) == 0
    download.assert_not_called()


def test_staging_detects_conflicting_revision_outside_window(registry, caplog):
    recent = package()
    older = package("h1111111_1", timestamp=1)
    registry[canonical_image_ref(recent.build_ref, TARGET)] = {AMD64: "available"}
    assert job(mode=RepairMode.IMAGES_ONLY).run([recent, older]) == 1
    assert "Conflicting builds" in caplog.text


@pytest.mark.parametrize("source", [0, 1])
def test_old_conflicts_still_identify_either_digest(registry, source):
    old = [package("h1111111_5", 1), package("h2222222_5", 2)]
    newest = package("h3333333_12")
    ref = canonical_image_ref(newest.build_ref, TARGET)
    multiarch_ref = manifests.multiarch_ref(ref)
    registry[multiarch_ref] = {AMD64: "old"}
    registry[canonical_image_ref(old[source].build_ref, TARGET)] = {AMD64: "old"}
    registry[manifests.platform_ref(ref, AMD64)] = {AMD64: "new"}
    assert job().run([*old, newest]) == 0
    assert registry[multiarch_ref] == registry[ref] == {AMD64: "new"}


@pytest.mark.parametrize("timestamps", [(1, 2), (1, 10), (10, 1)])
def test_ambiguous_revision_fails_if_newest_or_in_window(timestamps):
    records = [
        package("h1111111_5", timestamps[0]),
        package("h2222222_5", timestamps[1]),
    ]
    if 10 in timestamps:
        records.append(package("h3333333_12"))
    with pytest.raises(ValueError, match="Conflicting builds"):
        repair.select_builds(records, {}, job().options)


def test_filtered_repair_preserves_unselected_platform(registry):
    pkg = package()
    ref = canonical_image_ref(pkg.build_ref, TARGET)
    shared = manifests.multiarch_ref(ref)
    registry[shared] = {ARM64: "existing"}
    registry[manifests.platform_ref(ref, AMD64)] = {AMD64: "new"}
    arm = package("h1111111_1", subdir=PackageSubdir.LINUX_AARCH64)
    assert job(platforms=frozenset([AMD64])).run([pkg, arm]) == 0
    assert registry[shared] == {ARM64: "existing", AMD64: "new"}
