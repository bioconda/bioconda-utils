"""Recover Bioconda containers from published packages and registry state."""

from __future__ import annotations

import hashlib
import logging
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import requests
import yaml

from .._types import (
    Channel,
    Config,
    ContainerPlatform,
    PackageRecord,
    PackageSubdir,
    QuayUploadTarget,
    native_container_platform,
    package_subdir_to_container_platform,
)
from ..build_string import UnsupportedBuildString, parse_standard_build_string
from ..conda.repodata import PackageQuery, RepoData
from . import container_manifests as manifests
from . import pkg_test, upload
from .container_manifests import MulledImageRecord, canonical_image_ref

logger = logging.getLogger(__name__)
TARGET = QuayUploadTarget("biocontainers")
AMD64 = ContainerPlatform.LINUX_AMD64
ARM64 = ContainerPlatform.LINUX_ARM64


def discover(packages: list[str], since: int) -> dict[str, list[PackageRecord]]:
    repo = RepoData()
    RepoData.register_config(Config(channels=[Channel("bioconda")]))
    query = PackageQuery(
        names=tuple(packages) if packages else None,
        subdirs=(PackageSubdir.LINUX_64, PackageSubdir.LINUX_AARCH64, "noarch"),
    )
    return group_packages(repo.get_packages(query), since)


def group_packages(
    records: Iterable[PackageRecord], since: int
) -> dict[str, list[PackageRecord]]:
    """Select affected aliases, retaining older builds for digest identification."""
    groups: dict[str, list[PackageRecord]] = defaultdict(list)
    affected = set()
    for pkg in records:
        if pkg.name == "bioconda-repodata-patches":
            continue
        try:
            alias = manifests.multiarch_ref(canonical_image_ref(pkg.build_ref, TARGET))
        except UnsupportedBuildString as exc:
            if (pkg.timestamp or 0) >= since:
                logger.warning("Skipping %s: %s", pkg.filename, exc)
            continue
        groups[alias].append(pkg)
        if (pkg.timestamp or 0) >= since:
            affected.add(alias)
    return {alias: groups[alias] for alias in sorted(affected)}


def download(pkg: PackageRecord, root: Path) -> Path:
    path = root / pkg.subdir / pkg.filename
    if (
        not pkg.sha256
        or Path(pkg.filename).name != pkg.filename
        or pkg_test.get_image_name(path) != pkg.build_ref
    ):
        raise ValueError(
            f"Missing checksum or invalid package filename: {pkg.filename}"
        )
    if path.exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    url = f"https://conda.anaconda.org/bioconda/{pkg.subdir}/{pkg.filename}"
    digest = hashlib.sha256()
    partial = path.with_name(path.name + ".part")
    with (
        requests.get(url, stream=True, timeout=120) as response,
        partial.open("wb") as out,
    ):
        response.raise_for_status()
        for chunk in response.iter_content(1024 * 1024):
            digest.update(chunk)
            out.write(chunk)
    if digest.hexdigest() != pkg.sha256:
        raise ValueError(f"SHA256 mismatch for {pkg.filename}")
    partial.replace(path)
    return path


def recipe_extra(path: Path) -> dict[str, Any]:
    from conda_package_streaming.package_streaming import stream_conda_info

    for archive, member in stream_conda_info(path):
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
            recipe = yaml.safe_load(stream)
        if member.name.endswith("rendered_recipe.yaml"):
            recipe = recipe["recipe"]
        if not isinstance(recipe, dict) or not recipe.get("package"):
            raise ValueError(f"Invalid recipe in {path.name}")
        return recipe.get("extra") or {}
    raise ValueError(f"No rendered recipe in {path.name}")


def candidates(
    records: list[PackageRecord], root: Path
) -> dict[ContainerPlatform, list[PackageRecord]]:
    """Reject ambiguous revisions before performing any registry writes."""
    unique: dict[tuple[str, str], PackageRecord] = {}
    for pkg in records:
        if parse_standard_build_string(pkg.build)[1] != pkg.build_number:
            raise ValueError(f"Build number mismatch for {pkg.filename}")
        key = (pkg.subdir, pkg.build)
        if key not in unique or pkg.filename.endswith(".conda"):
            unique[key] = pkg
    revisions: dict[ContainerPlatform, dict[int, PackageRecord]] = defaultdict(dict)
    for pkg in unique.values():
        if pkg.subdir == "noarch":
            extra = recipe_extra(download(pkg, root))
            platforms = [AMD64]
            if "linux-aarch64" in (
                extra.get("additional-platforms")
                or extra.get("additional_platforms")
                or []
            ):
                platforms.append(ARM64)
        else:
            platforms = [package_subdir_to_container_platform(pkg.subdir)]
        for platform in platforms:
            previous = revisions[platform].get(pkg.build_number)
            if previous:
                raise ValueError(
                    f"Conflicting builds on {platform}: {previous.filename} and {pkg.filename}"
                )
            revisions[platform][pkg.build_number] = pkg
    return {
        platform: sorted(builds.values(), key=lambda p: p.build_number, reverse=True)
        for platform, builds in revisions.items()
    }


@dataclass
class Repair:
    since: int
    dry_run: bool
    images_only: bool
    manifests_only: bool
    use_existing_auth: bool
    creds: str | None
    built: int = 0
    changed: int = 0

    def inspect(self, ref: str) -> dict[ContainerPlatform, str]:
        return manifests._current_descriptors(ref, self.creds) or {}

    def publish(
        self,
        ref: str,
        records: list[MulledImageRecord],
        current: dict[ContainerPlatform, str],
    ) -> None:
        if (
            self.images_only
            or not records
            or all(current.get(r.platform) == r.digest for r in records)
        ):
            return
        if self.dry_run:
            logger.info("Would update %s", ref)
        elif not manifests.reconcile_manifest(
            ref, records, creds=self.creds, expected_current=current
        ):
            return
        self.changed += 1

    def image(
        self,
        pkg: PackageRecord,
        platform: ContainerPlatform,
        root: Path,
        current: dict[ContainerPlatform, str],
    ) -> MulledImageRecord:
        ref = canonical_image_ref(pkg.build_ref, TARGET)
        if platform in current:
            return MulledImageRecord(ref, platform, ref, current[platform])
        staging = manifests.platform_ref(ref, platform)
        found = self.inspect(staging)
        if found:
            if set(found) != {platform}:
                raise ValueError(f"Wrong platform at {staging}")
            return MulledImageRecord(ref, platform, staging, found[platform])
        if (
            self.manifests_only
            or (pkg.timestamp or 0) < self.since
            or platform != native_container_platform()
        ):
            raise RuntimeError(f"Missing {staging}, cannot build in this run")
        path = download(pkg, root)
        extra = recipe_extra(path)
        base = pkg_test.container_base_image(
            bool((extra.get("container") or {}).get("extended-base"))
        )
        if self.dry_run:
            logger.info("Would build, test and upload %s", staging)
            self.built += 1
            # Carry planned builds through manifest checks without publishing.
            return MulledImageRecord(ref, platform, staging, "pending")
        pkg_test.build_and_test_mulled_image(
            path, base_image=base, target_platform=platform
        )
        record = upload.mulled_upload(
            pkg.build_ref,
            TARGET,
            platform,
            use_existing_auth=self.use_existing_auth,
        )
        self.built += 1
        return record

    def matches_older_build(
        self, digest: str, platform: ContainerPlatform, older: list[PackageRecord]
    ) -> bool:
        for pkg in older:
            canonical = canonical_image_ref(pkg.build_ref, TARGET)
            for ref in (canonical, manifests.platform_ref(canonical, platform)):
                if self.inspect(ref).get(platform) == digest:
                    return True
        return False

    def group(self, alias: str, records: list[PackageRecord], root: Path) -> None:
        histories = candidates(records, root)
        shared = {} if self.images_only else self.inspect(alias)
        latest = []
        for platform, history in histories.items():
            if self.images_only and platform != native_container_platform():
                continue
            for pkg in history:
                if pkg != history[0] and (pkg.timestamp or 0) < self.since:
                    continue
                if self.images_only and (pkg.timestamp or 0) < self.since:
                    continue
                current = self.inspect(canonical_image_ref(pkg.build_ref, TARGET))
                image = self.image(pkg, platform, root, current)
                self.publish(image.canonical_ref, [image], current)
                if pkg != history[0]:
                    continue
                existing = shared.get(platform)
                # Only replace a digest proven to belong to an older revision.
                if (
                    existing
                    and existing != image.digest
                    and not self.matches_older_build(existing, platform, history[1:])
                ):
                    raise RuntimeError(
                        f"Preserving unidentified digest {existing} on {platform} at {alias}"
                    )
                latest.append(image)
        self.publish(alias, latest, shared)

    def run(self, groups: dict[str, list[PackageRecord]]) -> int:
        failed = 0
        for alias, records in groups.items():
            try:
                with TemporaryDirectory() as tmp:
                    self.group(alias, records, Path(tmp))
            except Exception as exc:  # noqa: BLE001 - isolate independent registry groups
                logger.error("Repair failed for %s: %s", alias, exc)
                failed += 1
        logger.info(
            "%s%d groups, %d images, %d manifest updates, %d failures",
            "Dry run: " if self.dry_run else "",
            len(groups),
            self.built,
            self.changed,
            failed,
        )
        return failed
