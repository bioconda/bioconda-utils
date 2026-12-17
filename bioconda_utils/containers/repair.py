"""Recover Bioconda containers from published packages and registry state."""

from __future__ import annotations

import hashlib
import logging
import subprocess as sp
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Self

import requests

from .._types import (
    ContainerPlatform,
    PackageRecord,
    PackageSubdir,
    PkgBuildRef,
    QuayUploadTarget,
    Subdir,
    package_subdir_to_container_platform,
)
from ..build_string import UnsupportedBuildString, parse_standard_build_string
from . import container_manifests as manifests
from . import docker_utils, pkg_test, upload
from .container_manifests import MulledImageRecord, canonical_image_ref
from .pkg_test import ContainerSettings

logger = logging.getLogger(__name__)
TARGET = QuayUploadTarget("biocontainers")
AMD64 = ContainerPlatform.LINUX_AMD64
ARM64 = ContainerPlatform.LINUX_ARM64
REPAIR_PLATFORMS = frozenset((AMD64, ARM64))


class RepairMode(StrEnum):
    ALL = "all"
    IMAGES_ONLY = "images-only"
    MANIFESTS_ONLY = "manifests-only"


@dataclass(frozen=True, kw_only=True)
class RepairOptions:
    since_ms: int | None
    platforms: frozenset[ContainerPlatform] = REPAIR_PLATFORMS
    mode: RepairMode = RepairMode.ALL
    dry_run: bool = False
    use_existing_auth: bool = False

    def in_window(self, pkg: PackageRecord) -> bool:
        return self.since_ms is None or (
            pkg.timestamp is not None and pkg.timestamp >= self.since_ms
        )


@dataclass(frozen=True)
class PlatformBuildHistory:
    newest: PackageRecord
    older: tuple[PackageRecord, ...]

    @classmethod
    def from_records(
        cls,
        platform: ContainerPlatform,
        records: Iterable[PackageRecord],
        options: RepairOptions,
    ) -> Self:
        """Keep all old digest sources, but require a unique build for each target."""
        ordered = sorted(records, key=lambda pkg: pkg.build_number, reverse=True)
        history = cls(ordered[0], tuple(ordered[1:]))
        targets = {pkg.build_number for pkg in history.repair_targets(options)}
        for left, right in pairwise(ordered):
            if left.build_number == right.build_number and left.build_number in targets:
                raise ValueError(
                    f"Conflicting builds on {platform}: {left.filename} and {right.filename}"
                )
        return history

    def repair_targets(self, options: RepairOptions) -> Iterator[PackageRecord]:
        """Manifest repair also needs the latest image outside the build window."""
        if options.mode != RepairMode.IMAGES_ONLY or options.in_window(self.newest):
            yield self.newest
        yield from filter(options.in_window, self.older)


def group_by_multiarch_ref(
    records: Iterable[PackageRecord], options: RepairOptions
) -> dict[str, list[PackageRecord]]:
    """Group records into the full build history of each affected multi-arch ref.

    A multi-arch ref carries the multi-arch tag for one package version and variant
    (e.g. ``quay.io/biocontainers/samtools:1.24`` or
    ``.../htseq:2.1.2--py310``), as opposed to the exact build ref
    ``.../samtools:1.24--h9dcdb79_1``. Only multi-arch refs with at least one
    build inside the repair window are returned, but their complete history is
    kept so out-of-window images can still be matched by digest. Within one
    ref a build appears once per ``(subdir, build_ref)``, preferring ``.conda``
    archives. Repodata patches are skipped: they have no container image.
    """
    groups: dict[str, dict[tuple[Subdir, PkgBuildRef], PackageRecord]] = defaultdict(
        dict
    )
    affected: set[str] = set()
    for pkg in records:
        if pkg.name == "bioconda-repodata-patches":
            continue
        try:
            multiarch_ref = manifests.multiarch_ref(
                canonical_image_ref(pkg.build_ref, TARGET)
            )
        except UnsupportedBuildString as exc:
            if options.in_window(pkg):
                logger.warning("Skipping %s: %s", pkg.filename, exc)
            continue
        key = (pkg.subdir, pkg.build_ref)
        if key not in groups[multiarch_ref] or pkg.filename.endswith(".conda"):
            groups[multiarch_ref][key] = pkg
        if options.in_window(pkg):
            affected.add(multiarch_ref)
    return {
        multiarch_ref: list(groups[multiarch_ref].values())
        for multiarch_ref in sorted(affected)
    }


def select_builds(
    records: Iterable[PackageRecord],
    noarch: Mapping[PkgBuildRef, ContainerSettings],
    options: RepairOptions,
) -> dict[ContainerPlatform, PlatformBuildHistory]:
    """Resolve a single multi-arch ref from package records and validated noarch settings."""
    by_platform: dict[ContainerPlatform, list[PackageRecord]] = defaultdict(list)
    for pkg in records:
        if parse_standard_build_string(pkg.build)[1] != pkg.build_number:
            raise ValueError(f"Build number mismatch for {pkg.filename}")
        if pkg.subdir == "noarch":
            platforms = [AMD64]
            if (
                PackageSubdir.LINUX_AARCH64
                in noarch[pkg.build_ref].additional_platforms
            ):
                platforms.append(ARM64)
        else:
            platforms = [package_subdir_to_container_platform(pkg.subdir)]
        for platform in platforms:
            by_platform[platform].append(pkg)
    return {
        platform: PlatformBuildHistory.from_records(platform, builds, options)
        for platform, builds in by_platform.items()
        if platform in options.platforms
    }


def download_package(pkg: PackageRecord, root: Path) -> Path:
    """Download and verify a Bioconda artifact once per temporary group directory."""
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


@dataclass(kw_only=True)
class Repair:
    options: RepairOptions
    creds: str | None = field(repr=False)
    built: int = field(default=0, init=False)
    changed: int = field(default=0, init=False)

    def inspect(self, ref: str) -> dict[ContainerPlatform, str]:
        return manifests.inspect_manifest(ref, self.creds) or {}

    def ensure_image(
        self,
        pkg: PackageRecord,
        platform: ContainerPlatform,
        root: Path,
        published_digests: dict[ContainerPlatform, str],
        settings: ContainerSettings | None,
    ) -> MulledImageRecord | None:
        """Reuse an image or stage a new one. Only a dry-run build has no record.

        ``published_digests`` is the registry state already observed for the
        canonical ref; if *platform* is present, its image needs no build.
        """
        ref = canonical_image_ref(pkg.build_ref, TARGET)
        if platform in published_digests:
            return MulledImageRecord(ref, platform, ref, published_digests[platform])
        staging = manifests.platform_ref(ref, platform)
        found = self.inspect(staging)
        if found:
            if set(found) != {platform}:
                raise ValueError(f"Wrong platform at {staging}")
            return MulledImageRecord(ref, platform, staging, found[platform])
        if self.options.mode == RepairMode.MANIFESTS_ONLY or not self.options.in_window(
            pkg
        ):
            raise RuntimeError(f"Missing {staging}, cannot build in this run")
        path = download_package(pkg, root)
        if settings is None:
            settings = ContainerSettings.from_package(path)
        if self.options.dry_run:
            logger.info("Would build, test and upload %s", staging)
            self.built += 1
            return None
        pkg_test.build_and_test_mulled_image(
            path,
            base_image=settings.base_image,
            target_platform=platform,
        )
        record = upload.mulled_upload(
            pkg.build_ref,
            TARGET,
            platform,
            use_existing_auth=self.options.use_existing_auth,
        )
        self.built += 1
        try:
            docker_utils.purgeImage(pkg.build_ref, platform)
        except (OSError, sp.CalledProcessError) as exc:
            # The upload already succeeded; cleanup failure must not fail repair.
            logger.warning(
                "Could not remove local mulled image for %s: %s",
                pkg.filename,
                exc,
            )
        return record

    def matches_older_build(
        self, digest: str, platform: ContainerPlatform, older: tuple[PackageRecord, ...]
    ) -> bool:
        for pkg in older:
            canonical = canonical_image_ref(pkg.build_ref, TARGET)
            for ref in (canonical, manifests.platform_ref(canonical, platform)):
                if self.inspect(ref).get(platform) == digest:
                    return True
        return False

    def repair_group(
        self, multiarch_ref: str, records: list[PackageRecord], root: Path
    ) -> None:
        """Reconcile the images and manifests published under one multi-arch ref."""
        images_only = self.options.mode == RepairMode.IMAGES_ONLY
        if images_only:
            # Staging needs no historical images. Retain every peer of a recent
            # revision so a conflicting build just outside the window still fails.
            revisions = {
                pkg.build_number for pkg in records if self.options.in_window(pkg)
            }
            records = [pkg for pkg in records if pkg.build_number in revisions]

        noarch = {
            pkg.build_ref: ContainerSettings.from_package(download_package(pkg, root))
            for pkg in records
            if pkg.subdir == "noarch"
        }
        histories = select_builds(records, noarch, self.options)
        published_digests: dict[str, dict[ContainerPlatform, str]] = {}
        updates: dict[str, list[MulledImageRecord]] = {}
        if not images_only:
            published_digests[multiarch_ref] = self.inspect(multiarch_ref)

        for platform, history in histories.items():
            for pkg in history.repair_targets(self.options):
                ref = canonical_image_ref(pkg.build_ref, TARGET)
                if ref not in published_digests:
                    published_digests[ref] = self.inspect(ref)
                settings = noarch[pkg.build_ref] if pkg.subdir == "noarch" else None
                image = self.ensure_image(
                    pkg, platform, root, published_digests[ref], settings
                )
                if images_only:
                    continue
                refs = (ref, multiarch_ref) if pkg == history.newest else (ref,)
                for update_ref in refs:
                    existing = published_digests[update_ref].get(platform)
                    if image is not None and existing == image.digest:
                        continue
                    if existing and not self.matches_older_build(
                        existing, platform, history.older
                    ):
                        raise RuntimeError(
                            f"Preserving unidentified digest {existing} on "
                            f"{platform} at {update_ref}"
                        )
                    # A dry run counts the ref even if its image is still missing.
                    pending = updates.setdefault(update_ref, [])
                    if image is not None:
                        pending.append(image)

        # Both platforms may share a canonical ref. Publish each ref once after
        # checking all conflicts, with the multi-arch ref last.
        for publish_ref in sorted(updates, key=lambda ref: ref == multiarch_ref):
            self.publish_manifest(
                publish_ref, updates[publish_ref], published_digests[publish_ref]
            )

    def publish_manifest(
        self,
        ref: str,
        images: list[MulledImageRecord],
        published_digests: dict[ContainerPlatform, str],
    ) -> None:
        if self.options.dry_run:
            logger.info("Would update %s", ref)
        elif not manifests.reconcile_manifest(
            ref, images, creds=self.creds, expected_current=published_digests
        ):
            return
        self.changed += 1

    def run(self, records: Iterable[PackageRecord]) -> int:
        groups = group_by_multiarch_ref(records, self.options)
        failed = 0
        for multiarch_ref, packages in groups.items():
            try:
                with TemporaryDirectory() as tmp:
                    self.repair_group(multiarch_ref, packages, Path(tmp))
            except Exception as exc:  # noqa: BLE001 - isolate independent registry groups
                logger.error("Repair failed for %s: %s", multiarch_ref, exc)
                failed += 1
        logger.info(
            "%s%d groups, %d images, %d manifest updates, %d failures",
            "Dry run: " if self.options.dry_run else "",
            len(groups),
            self.built,
            self.changed,
            failed,
        )
        return failed
