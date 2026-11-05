from __future__ import annotations

import platform
from abc import ABC, abstractmethod
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import (
    Any,
    Literal,
    NamedTuple,
    NewType,
    Protocol,
    Self,
    TypedDict,
)


@dataclass(slots=True)
class RattlerDictList:
    recipes: list[dict[str, Any]]
    is_multi: bool

    def __iter__(self) -> Iterator[dict[str, Any]]:
        return iter(self.recipes)


class BuildSystem(StrEnum):
    CONDA = "conda"
    RATTLER = "rattler"


CONDA = BuildSystem.CONDA
RATTLER = BuildSystem.RATTLER


class RecipePath(NamedTuple):
    path: Path
    build_system: BuildSystem

    def __str__(self) -> str:
        # ``__str__`` is what ``%s`` and f-strings use, so log messages show
        # ``recipes/samtools/1.7`` instead of the tuple repr.  ``__repr__``
        # keeps both fields for debugging.
        return self.path.as_posix()

    def __fspath__(self) -> str:
        return self.path.__fspath__()


class QueryableRecipe(ABC):
    def __init__(self, path: RecipePath) -> None:
        self.path = path

    @abstractmethod
    def get_package_name(self) -> str: ...

    @abstractmethod
    def get_dependencies(
        self, section: Literal["build", "host", "run"]
    ) -> list[str]: ...


class QueryableV0Recipe(QueryableRecipe):
    def __init__(self, path: RecipePath, meta: dict[str, Any]) -> None:
        super().__init__(path)
        self.meta = meta

    def get_package_name(self) -> str:
        if self.meta.get("outputs"):
            return self.path.path.name
        else:
            return self.meta["package"]["name"]

    def get_dependencies(self, section: Literal["build", "host", "run"]) -> list[str]:
        requirements = self.meta.get("requirements")
        if not requirements:
            return []

        deps = requirements.get(section)

        if not deps:
            return []
        return [dep.split()[0] for dep in deps if dep]


class QueryableV1Recipe(QueryableRecipe):
    def __init__(self, path: RecipePath, recipe: RattlerDictList) -> None:
        super().__init__(path)
        self.recipe = recipe

    def get_package_name(self) -> str:
        if self.recipe.is_multi:
            return self.path.path.name
        else:
            return self.recipe.recipes[0]["package"]["name"]

    def get_dependencies(self, section: Literal["build", "host", "run"]) -> list[str]:
        result: list[str] = []

        # return the dependencies of all variants as dependencies of this
        # package. If this should be able to be split by variants, that behaviour
        # needs to be implemented separately
        for variant in self.recipe:
            requirements = variant.get("requirements")
            if not requirements:
                return []
            deps = requirements.get(section)
            if not deps:
                return []

            for dep in deps:
                if isinstance(dep, str):
                    result.append(dep)
                elif isinstance(dep, dict) and "pin_subpackage" in dep:
                    result.append(dep["pin_subpackage"]["name"])
                else:
                    raise ValueError(f"Failed to parse dependency: {dep}")

        return result


#: Docker/OCI platform notation used by Docker, buildx, skopeo, registry
#: manifests, and mulled-build's ``--target-platform``.
class ContainerPlatform(StrEnum):
    """Supported Docker/OCI platforms."""

    LINUX_AMD64 = "linux/amd64"
    LINUX_ARM64 = "linux/arm64"
    LINUX_RISCV64 = "linux/riscv64"

    def to_subdir(self) -> PackageSubdir:
        return CONTAINER_PLATFORM_TO_PACKAGE_SUBDIR[self]


ALL_CONTAINER_PLATFORMS: tuple[ContainerPlatform, ...] = tuple(ContainerPlatform)


#: Conda package subdir notation for *built* per-architecture packages. This
#: is the directory under a conda channel, for example ``linux-64`` or
#: ``linux-aarch64``. ``noarch`` is excluded because noarch packages have no
#: per-architecture artifact.
class PackageSubdir(StrEnum):
    """Conda subdirectories containing architecture-specific packages."""

    LINUX_64 = "linux-64"
    LINUX_AARCH64 = "linux-aarch64"
    LINUX_RISCV64 = "linux-riscv64"
    OSX_64 = "osx-64"
    OSX_ARM64 = "osx-arm64"


ALL_PACKAGE_SUBDIRS: tuple[PackageSubdir, ...] = tuple(PackageSubdir)
DEFAULT_PRIMARY_PLATFORMS: tuple[PackageSubdir, ...] = (
    PackageSubdir.LINUX_64,
    PackageSubdir.OSX_64,
)
#: Application hosting the CI build artifacts a merged pull request produced.
ArtifactSource = Literal["azure", "circleci", "github-actions"]
#: Presentation/serialization modes for the build-failure report.
BuildFailureOutputFormat = Literal["table", "markdown"]

#: Conda repodata subdir notation, including ``noarch``.
type Subdir = PackageSubdir | Literal["noarch"]


def normalize_additional_platforms(raw: object) -> list[PackageSubdir]:
    """Keep recognized package subdirectories in recipe order."""
    if not isinstance(raw, list):
        return []
    return [PackageSubdir(p) for p in raw if p in ALL_PACKAGE_SUBDIRS]


class Channel(str):
    """Normalized, nonempty conda channel name or URL.

    Channels are an open set, including anaconda.org namespaces, mirror URLs,
    and local ``file://`` paths. Construction validates and normalizes input.
    """

    __slots__ = ()

    def __new__(cls, value: str) -> Self:
        if not isinstance(value, str):
            raise TypeError(f"Channel names must be strings, not {value!r}")
        if isinstance(value, cls):
            return value
        channel = value.strip().rstrip("/")
        if not channel:
            raise ValueError("Channel names must not be empty")
        return super().__new__(cls, channel)

    @property
    def is_local(self) -> bool:
        """Whether this channel reads packages from the local filesystem."""
        return self.startswith("file://")

    def repodata_url(self, subdir: Subdir) -> str:
        """Resolve a channel name or URL to its full repodata location."""
        if self.startswith(("http://", "https://", "file://")):
            base_url = self
        elif self == "defaults":
            # Historical behavior: only defaults/main, not free, r, or pro.
            base_url = "https://repo.anaconda.com/pkgs/main"
        else:
            base_url = f"https://conda.anaconda.org/{self}"
        return f"{base_url}/{subdir}/repodata.json"


@dataclass(slots=True, kw_only=True)
class Config:
    """Normalized configuration. Parse raw YAML with ``normalize_config`` first."""

    channels: list[Channel] = field(
        default_factory=lambda: [Channel("conda-forge"), Channel("bioconda")]
    )
    upload_channel: Channel = field(default_factory=lambda: Channel("bioconda"))
    blacklists: list[Path] = field(default_factory=list)
    primary_platforms: list[PackageSubdir] = field(
        default_factory=lambda: list(DEFAULT_PRIMARY_PLATFORMS)
    )
    requirements: Any = None
    docker_image: str | None = None
    conda_build_version: str | None = None
    setup: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not isinstance(self.channels, list) or not all(
            isinstance(channel, Channel) for channel in self.channels
        ):
            raise TypeError("Config channels must be a list of Channel values")
        if not isinstance(self.upload_channel, Channel):
            raise TypeError("Config upload_channel must be a Channel")


#: Identity of a repodata repository: its channel and subdir.
type RepoDataKey = tuple[Channel, Subdir]


@dataclass(frozen=True, slots=True)
class RepodataRecord:
    """A normalized package entry parsed from repodata.

    Full repodata and CEP-16 package shards are both normalized to this shape
    before being written to the SQLite cache, so shard queries and full-repodata
    fallbacks return identical results. The record carries no repository
    provenance; see :class:`PackageRecord` for a record that does.
    """

    name: str
    version: str
    build: str
    build_number: int
    depends: tuple[str, ...] | None
    filename: str = ""
    sha256: str | None = None
    timestamp: int | None = None  # Unix milliseconds

    @classmethod
    def from_repodata(
        cls, raw: object, *, filename: str = "", default_name: str | None = None
    ) -> Self:
        """Validate and normalize one repodata package record.

        Raises :class:`TypeError` for malformed records, allowing shard downloads
        to fall back to full repodata instead of caching corrupt dependency data.
        """
        if not isinstance(raw, Mapping):
            raise TypeError("package record is not a mapping")
        name = raw.get("name", default_name)
        if not isinstance(name, str):
            raise TypeError("package record has no valid name")
        version = raw.get("version")
        if not isinstance(version, (str, int, float)):
            raise TypeError("package record has no valid version")
        build = raw.get("build", "")
        if not isinstance(build, str):
            raise TypeError("package record has no valid build string")
        build_number = raw.get("build_number", 0)
        if not isinstance(build_number, int):
            raise TypeError("package record has no valid build number")
        depends = raw.get("depends", ())
        if depends is None:
            normalized_depends = None
        elif isinstance(depends, (list, tuple)) and all(
            isinstance(depend, str) for depend in depends
        ):
            normalized_depends = tuple(depends)
        else:
            raise TypeError("package record has no valid depends list")
        checksum = raw.get("sha256")
        if isinstance(checksum, bytes):  # CEP-16 shards use binary hashes
            checksum = checksum.hex()
        timestamp = raw.get("timestamp")
        return cls(
            filename=filename,
            sha256=checksum if isinstance(checksum, str) else None,
            timestamp=int(timestamp) if isinstance(timestamp, (int, float)) else None,
            name=name,
            version=str(version),
            build=build,
            build_number=build_number,
            depends=normalized_depends,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class PackageRecord(RepodataRecord):
    """A :class:`RepodataRecord` together with the repository publishing it."""

    channel: Channel
    subdir: Subdir

    @property
    def build_ref(self) -> PkgBuildRef:
        return PkgBuildRef(self.name, self.version, self.build)


#: A two-part OS label -- the form conda-build's ``config.platform`` and its
#: ``DEFAULT_COMPILERS`` table require (see ``conda_build.variants``). This is
#: *not* a subdir: ``"linux-64"`` is not a valid ``OsLabel``.
type OsLabel = Literal["linux", "osx"]
QuayUploadTarget = NewType("QuayUploadTarget", str)

#: Architecture-equivalent Linux package/container platforms. Keep this as the
#: single source for converting between conda channel subdirs and Docker/OCI
#: platform strings. macOS package subdirs intentionally have no container
#: platform because mulled containers are Linux images.
PACKAGE_SUBDIR_TO_CONTAINER_PLATFORM: dict[PackageSubdir, ContainerPlatform] = {
    PackageSubdir.LINUX_64: ContainerPlatform.LINUX_AMD64,
    PackageSubdir.LINUX_AARCH64: ContainerPlatform.LINUX_ARM64,
    PackageSubdir.LINUX_RISCV64: ContainerPlatform.LINUX_RISCV64,
}
ALL_LINUX_PACKAGE_SUBDIRS: tuple[PackageSubdir, ...] = tuple(
    PACKAGE_SUBDIR_TO_CONTAINER_PLATFORM.keys()
)
CONTAINER_PLATFORM_TO_PACKAGE_SUBDIR: dict[ContainerPlatform, PackageSubdir] = {
    container_platform: package_subdir
    for package_subdir, container_platform in PACKAGE_SUBDIR_TO_CONTAINER_PLATFORM.items()
}


def package_subdir_to_container_platform(
    package_subdir: PackageSubdir,
) -> ContainerPlatform:
    """Return the Linux container platform that matches a conda package subdir."""
    try:
        return PACKAGE_SUBDIR_TO_CONTAINER_PLATFORM[package_subdir]
    except (KeyError, ValueError) as exc:
        raise ValueError(
            f"{package_subdir} packages cannot be installed in Linux mulled containers"
        ) from exc


def normalize_container_platform(
    os_name: object,
    architecture: object,
    *,
    variant: object = None,
    ref: str = "",
) -> ContainerPlatform:
    """Return the supported Docker platform, ignoring OCI variant metadata.

    Registry descriptors and image configs may include a CPU variant field, for
    example ``linux/arm64/v8``. Internally bioconda-utils keys container images
    by Docker's two-part platform values from :data:`ContainerPlatform`.
    """
    if not isinstance(os_name, str) or not isinstance(architecture, str):
        location = f" for {ref}" if ref else ""
        raise TypeError(f"Image platform{location} has no OS/architecture")
    platform_value = f"{os_name}/{architecture}"
    try:
        return ContainerPlatform(platform_value)
    except ValueError as exc:
        suffix = f"/{variant}" if variant else ""
        location = f" for {ref}" if ref else ""
        raise RuntimeError(
            f"Unsupported container platform{location}: {platform_value}{suffix}"
        ) from exc


def parse_quay_upload_target(value: str | None) -> QuayUploadTarget | None:
    """Validate the quay.io namespace used for mulled image uploads."""
    if value is None:
        return None
    if not value or value != value.strip() or "/" in value or ":" in value:
        raise ValueError(
            f"--container-upload-target must be a single quay.io namespace, not {value!r}"
        )
    return QuayUploadTarget(value)


def docker_platform_tag_suffix(target_platform: ContainerPlatform | None) -> str | None:
    """Suffix mulled-build appends to a local image tag for a target platform.

    This mirrors Galaxy/mulled-build's current convention: amd64 is left
    unsuffixed, every other architecture gets ``-<arch>``, and ``None`` means
    the native Docker platform. ``mulled_upload`` relies on this so its
    ``docker-daemon:`` source ref matches the tag mulled-build actually
    produces locally. If Galaxy changes this convention, this function and its
    tests must change with it.
    """
    target_platform = target_platform or native_container_platform()
    if target_platform is ContainerPlatform.LINUX_AMD64:
        return None
    return target_platform.removeprefix("linux/").replace("/", "-")


def docker_platform_staging_suffix(target_platform: ContainerPlatform) -> str:
    """Return the *always-suffixed* tag used for per-arch registry staging.

    Unlike :func:`docker_platform_tag_suffix` (which mirrors mulled-build and
    leaves amd64 unsuffixed), this always appends a suffix -- including
    ``-amd64`` -- so every architecture gets a distinct registry tag that
    ``docker buildx imagetools create`` can assemble into a multi-platform
    manifest at the unsuffixed canonical ref. Nothing in ``galaxy-tool-util``
    produces these tags; they are a bioconda-utils convention used only by
    :func:`bioconda_utils.containers.container_manifests.platform_ref`.
    """
    return target_platform.removeprefix("linux/").replace("/", "-")


#: Namespace under which bioconda-utils tells ``mulled-build`` to tag local
#: images (the ``-n`` argument). Local mulled images are always built under
#: this canonical namespace regardless of the upload target, so they match
#: production naming; :func:`bioconda_utils.containers.upload.mulled_upload` re-namespaces
#: them on push. Every consumer of the local image ref -- ``pkg_test``'s
#: ``-n`` value, :func:`local_mulled_image_ref`, and the cleanup in
#: :func:`bioconda_utils.containers.docker_utils.purgeImage` -- must agree on this.
MULLED_LOCAL_NAMESPACE = "biocontainers"


def local_mulled_image_ref(
    image: PkgBuildRef, target_platform: ContainerPlatform | None = None
) -> str:
    """Return the local Docker ref ``mulled-build`` produces for *image*.

    ``mulled-build build-and-test -n biocontainers`` tags the local image as
    ``quay.io/biocontainers/<name>:<version>--<build>`` for the native arch and
    appends ``-<arch>`` for every other target platform (see
    :func:`docker_platform_tag_suffix`). This is the single source of truth for
    that ref: the upload source (:func:`bioconda_utils.containers.upload.mulled_upload`)
    and the post-upload cleanup (:func:`bioconda_utils.containers.docker_utils.purgeImage`)
    both build it here so they can never disagree on the namespace.
    """
    tag = f"{image.version}--{image.build_string}"
    if suffix := docker_platform_tag_suffix(target_platform):
        tag = f"{tag}-{suffix}"
    return f"quay.io/{MULLED_LOCAL_NAMESPACE}/{image.name}:{tag}"


def native_container_platform() -> ContainerPlatform:
    """Return the supported Linux container platform matching this host."""
    arch = platform.machine().lower()
    if arch in ("x86_64", "amd64"):
        return ContainerPlatform.LINUX_AMD64
    if arch in ("aarch64", "arm64"):
        return ContainerPlatform.LINUX_ARM64
    if arch == "riscv64":
        return ContainerPlatform.LINUX_RISCV64
    raise ValueError(f"Unsupported native container architecture: {arch}")


def container_platform_is_native(target_platform: ContainerPlatform | None) -> bool:
    """Return True if target_platform matches the host's native architecture.

    The pre-solved mulled test path runs ``conda create --dry-run`` on the host,
    resolving packages for the host's architecture. It can only be safely used
    when the target platform matches the host (or is unspecified).
    """
    if target_platform is None:
        return True
    return target_platform == native_container_platform()


class OCIImageConfig(TypedDict, total=False):
    """OCI image config JSON – the output of ``skopeo inspect --config``.

    Only the platform fields that bioconda-utils reads are declared here;
    the full spec (``created``, ``rootfs``, ``history``, …) is wider.
    See https://github.com/opencontainers/image-spec/blob/main/config.md
    """

    architecture: str
    os: str
    variant: str


class PkgBuildRef(NamedTuple):
    """A built package identity: name, version, build string.

    Produced from a ``.tar.bz2`` or ``.conda`` package filename by
    extracting the name, version, and build string.  Can be stringified
    back to the standard ``name=version--build_string`` form via ``str()``.
    """

    name: str
    version: str
    build_string: str

    def __str__(self) -> str:
        return f"{self.name}={self.version}--{self.build_string}"


class RecipeMetaLike(Protocol):
    def get_value(self, key: str, default: Any = None) -> Any: ...


def ensure_list[T](obj: T) -> Sequence[T]:
    """Wraps **obj** in a list if necessary

    >>> ensure_list("one")
    ["one"]
    >>> ensure_list(["one", "two"])
    ["one", "two"]
    """
    if isinstance(obj, Sequence) and not isinstance(obj, str):
        return obj
    return [obj]
