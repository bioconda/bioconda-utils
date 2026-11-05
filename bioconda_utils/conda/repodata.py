"""
Access to the conda package directory (repodata) of anaconda.org channels.

:class:`RepoData` loads channel/subdir repodata, caches indexed records on
disk, and answers package queries. Sharded repodata is resolved by
:class:`~bioconda_utils.conda.shards.ShardClient`, and the parallel HTTP
downloader shared by both lives in :mod:`bioconda_utils.conda.fetch`.
"""

from __future__ import annotations

import datetime
import json
import logging
import os
import platform
import sqlite3
import sys
import tempfile
from collections.abc import Generator, Iterable, Iterator, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass
from hashlib import sha256
from itertools import product
from pathlib import Path
from typing import Any, ClassVar, Literal

import requests
import zstandard
from conda.models.version import VersionOrder

from .._types import (
    ALL_PACKAGE_SUBDIRS,
    Channel,
    Config,
    PackageRecord,
    PackageSubdir,
    PkgBuildRef,
    RepodataRecord,
    Subdir,
    container_platform_to_package_subdir,
    native_container_platform,
    parse_repodata_record,
)
from ..support.caching import file_lock, get_cache_root, memoize
from ..support.logsetup import progress_display
from .cache import RepodataCachePolicy
from .fetch import FetchRequest, fetch
from .shards import ShardClient

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True, kw_only=True)
class PackageQuery:
    """Exact-match filters: None is unrestricted, an empty tuple matches nothing.

    Versions retain their original spelling. VersionOrder is for semantic
    comparison, not equality against a repository's stored version strings.
    """

    channels: tuple[Channel, ...] | None = None
    names: tuple[str, ...] | None = None
    versions: tuple[str, ...] | None = None
    build_numbers: tuple[int, ...] | None = None
    subdirs: tuple[Subdir, ...] | None = None
    builds: tuple[str, ...] | None = None
    native: bool = False

    def __post_init__(self) -> None:
        for field, values, element_type in (
            ("channels", self.channels, Channel),
            ("names", self.names, str),
            ("versions", self.versions, str),
            ("build_numbers", self.build_numbers, int),
            ("builds", self.builds, str),
        ):
            if values is not None and (
                not isinstance(values, tuple)
                or not all(isinstance(value, element_type) for value in values)
            ):
                raise TypeError(
                    f"{field} must be a tuple of {element_type.__name__} values or None"
                )
        if self.subdirs is not None and (
            not isinstance(self.subdirs, tuple)
            or not all(
                isinstance(subdir, PackageSubdir) or subdir == "noarch"
                for subdir in self.subdirs
            )
        ):
            raise TypeError(
                "subdirs must be a tuple of PackageSubdir values or 'noarch', or None"
            )
        if self.native and self.subdirs is not None:
            raise ValueError("native and explicit subdirs cannot be combined")


_ALL_PACKAGES = PackageQuery()

type _PackageColumn = Literal[
    "name",
    "version",
    "build",
    "build_number",
    "depends",
    "filename",
    "sha256",
    "timestamp",
    "channel",
    "subdir",
]


class RepoData:
    """Access to the package directory on anaconda cloud

    Each repository is an indexed SQLite database in the user's cache directory,
    refreshed after eight hours. Processes share disk pages rather than Python
    tables, and coordinate refreshes with OS advisory locks.
    Local file channels are read afresh on every query.

    Data structure:

    Each **channel** hosted at anaconda cloud comprises a number of
    **subdirs** in which the individual package files reside. The
    **subdirs** can be one of **noarch**, **osx-64** and **linux-64**
    for Bioconda. (Technically ``(noarch|(linux|osx|win)-(64|32))``
    appears to be the schema).

    For **channel/subdir** (aka **channel/platform**) combination, a
    **repodata.json** contains a **package** key describing each
    package file with at least the following information:

    name: Package name (lowercase, alphanumeric + dash)

    version: Original conda version string, preserved for exact matching

    build_number: Non negative integer indicating packaging revisions

    build: String comprising hash of pinned dependencies and build
      number. Used to distinguish different builds of the same
      package/version combination.

    depends: Runtime requirements for package as list of strings.

    arch: Architecture key (x86_64). Not used by conda and not loaded
      here.

    subdir: Target subdirectory, such as linux-64 or noarch, obtained
      from the repository metadata.

    Repodata versions:

    The version is indicated by the key **repodata_version**, with
    absence of that key indication version 0.

    In version 0, the **info** key contains the **subdir**,
    **platform**, **arch**, **default_python_version** and
    **default_numpy_version** keys. In version 1 it only contains the
    **subdir** key.

    In version 1, a key **removed** was added, listing packages
    removed from the repository.

    """

    REPODATA_URL = "https://conda.anaconda.org/{channel}/{subdir}/repodata.json"
    REPODATA_DEFAULTS_URL = "https://repo.anaconda.com/pkgs/main/{subdir}/repodata.json"

    #: Conda repodata subdirs loaded by default.
    platforms: ClassVar[list[Subdir]] = [*ALL_PACKAGE_SUBDIRS, "noarch"]
    # config object
    config: ClassVar[Config | None] = None

    cache_dir: ClassVar[Path | None] = None
    cache_policy: ClassVar[RepodataCachePolicy] = RepodataCachePolicy()

    @classmethod
    def register_config(cls, config: Config) -> None:
        cls.config = config

    @classmethod
    def configure_cache(
        cls,
        directory: Path | None = None,
        *,
        refresh: bool = False,
        policy: RepodataCachePolicy | None = None,
    ) -> None:
        """Choose a cache directory; None restores the platform/XDG default."""
        cls.cache_policy = policy or RepodataCachePolicy.for_run(refresh=refresh)
        ShardClient.configure_cache(directory, policy=cls.cache_policy)
        cls.cache_dir = directory.resolve() if directory is not None else None

    @classmethod
    def get_cache_dir(cls) -> Path:
        return cls.cache_dir or get_cache_root() / "repodata-v2"

    @property
    def channels(self) -> list[Channel]:
        assert self.config is not None, "Load configuration before querying repodata"
        return self.config.channels

    def _cache_path(self, url: str) -> Path:
        return self.get_cache_dir() / (sha256(url.encode()).hexdigest() + ".sqlite")

    def _read_cache(self, path: Path) -> sqlite3.Connection | None:
        """Open a fresh database without deserializing its package records."""
        if not path.exists():
            return None
        connection = None
        try:
            connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
            # Bound private page caches. The OS shares file pages across workers.
            connection.execute("PRAGMA cache_size=-512")
            if connection.execute("PRAGMA user_version").fetchone()[0] != 3:
                raise sqlite3.DatabaseError("incompatible repodata cache")
            fetched_at = connection.execute(
                "SELECT fetched_at FROM metadata"
            ).fetchone()[0]
            connection.execute(
                "SELECT name, version, build, build_number, depends, filename, sha256, timestamp FROM packages LIMIT 0"
            )
            if self.cache_policy.is_fresh(fetched_at):
                return connection
        except (sqlite3.DatabaseError, TypeError, IndexError):
            logger.warning("Ignoring unreadable repodata cache %s", path)
        if connection is not None:
            connection.close()
        return None

    @staticmethod
    def _populate_database(
        connection: sqlite3.Connection, raw: bytes, *, fetched_at: float
    ) -> None:
        data = json.loads(raw)
        packages = data["packages"]
        packages.update(data.get("packages.conda", {}))
        subdir = data["info"]["subdir"]
        RepoData._populate_records(
            connection,
            RepoData._parse_repodata_records(packages, subdir),
            subdir=subdir,
            fetched_at=fetched_at,
        )

    @staticmethod
    def _parse_repodata_records(
        packages: Mapping[str, object], subdir: str
    ) -> Iterator[RepodataRecord]:
        for filename, raw_record in packages.items():
            try:
                yield parse_repodata_record(raw_record, filename=filename)
            except TypeError as exc:
                raise ValueError(
                    f"Invalid package record {filename!r} in {subdir} repodata: {exc}"
                ) from exc

    @staticmethod
    def _populate_records(
        connection: sqlite3.Connection,
        records: Iterable[RepodataRecord],
        *,
        subdir: Subdir,
        fetched_at: float,
    ) -> None:
        with connection:
            connection.execute("CREATE TABLE metadata (fetched_at REAL, subdir TEXT)")
            connection.execute(
                "INSERT INTO metadata VALUES (?, ?)",
                (fetched_at, subdir),
            )
            connection.execute(
                "CREATE TABLE packages (name TEXT, version TEXT, build TEXT, build_number INTEGER, depends TEXT, filename TEXT, sha256 TEXT, timestamp INTEGER)"
            )
            connection.executemany(
                "INSERT INTO packages VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    (
                        record.name,
                        record.version,
                        record.build,
                        record.build_number,
                        json.dumps(record.depends),
                        record.filename,
                        record.sha256,
                        record.timestamp,
                    )
                    for record in records
                ),
            )
            connection.execute(
                "CREATE INDEX package_lookup ON packages (name, version, build_number, build)"
            )
            connection.execute("PRAGMA user_version=3")

    @classmethod
    def _write_cache(
        cls, path: Path, raw: bytes, *, fetched_at: float | None = None
    ) -> None:
        """Build a complete replacement; readers retain a consistent old inode."""
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=".repodata-", suffix=".tmp", delete=False
        ) as handle:
            temporary = Path(handle.name)
        try:
            with closing(sqlite3.connect(temporary)) as connection:
                cls._populate_database(
                    connection,
                    raw,
                    fetched_at=datetime.datetime.now(datetime.UTC).timestamp()
                    if fetched_at is None
                    else fetched_at,
                )
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
            temporary.with_name(temporary.name + "-journal").unlink(missing_ok=True)

    def _download_repository(self, channel: Channel, subdir: Subdir) -> bytes:
        url = self._make_repodata_url(channel, subdir)
        if not url.startswith("file://"):
            [raw] = fetch(
                [
                    FetchRequest(
                        url + ".zst",
                        f"{channel}/{subdir} repodata.json.zst",
                        "identity",
                    )
                ],
                allow_404=True,
            )
            if raw is not None:
                with progress_display.status(
                    f"Decompressing repodata for {channel}/{subdir}"
                ):
                    # Stream frames without requiring their uncompressed sizes.
                    # Check EOF explicitly: a truncated frame must not populate
                    # the cache even if it happens to contain complete JSON.
                    chunks = []
                    while raw:
                        decoder = zstandard.ZstdDecompressor().decompressobj()
                        chunks.append(decoder.decompress(raw))
                        if not decoder.eof:
                            raise zstandard.ZstdError("Incomplete zstd repodata frame")
                        raw = decoder.unused_data
                    if not chunks:
                        raise zstandard.ZstdError("Empty zstd repodata response")
                    return b"".join(chunks)
        return fetch([FetchRequest(url, f"{channel}/{subdir}")])[0]

    def _repositories(
        self, channels: Iterable[Channel], subdirs: Iterable[Subdir]
    ) -> Iterator[tuple[Channel, Subdir]]:
        return (
            (channel, subdir)
            for channel, subdir in product(
                dict.fromkeys(channels), dict.fromkeys(subdirs)
            )
            if channel in self.channels
        )

    @contextmanager
    def _open_repository(self, channel: Channel, subdir: Subdir):
        url = self._make_repodata_url(channel, subdir)
        if url.startswith("file://"):
            with closing(sqlite3.connect(":memory:")) as connection:
                self._populate_database(
                    connection,
                    self._download_repository(channel, subdir),
                    fetched_at=datetime.datetime.now(datetime.UTC).timestamp(),
                )
                yield connection
            return
        path = self._cache_path(url)
        connection = self._read_cache(path)
        if connection is None:
            path.parent.mkdir(parents=True, exist_ok=True)
            # Hold only one repository lock at a time. A refresh builds one
            # repository at a time, bounding peak JSON/table memory as well.
            with (
                file_lock(path.with_suffix(".lock")),
                file_lock(path.parent / "refresh.lock"),
            ):
                connection = self._read_cache(path)
                if connection is None:
                    # The refresh lock excludes every active builder. Recover
                    # temporary files left by SIGKILL without touching other files.
                    for abandoned in path.parent.glob(".repodata-*.tmp*"):
                        abandoned.unlink(missing_ok=True)
                    raw = self._download_repository(channel, subdir)
                    with progress_display.status(
                        f"Indexing repodata for {channel}/{subdir}"
                    ):
                        self._write_cache(path, raw)
                    del raw
                    connection = self._read_cache(path)
                    if connection is None:
                        raise RuntimeError(f"New repodata cache is invalid: {path}")
        with closing(connection):
            yield connection

    @contextmanager
    def _open_query_repository(self, channel: Channel, subdir: Subdir, names):
        url = self._make_repodata_url(channel, subdir)
        if not url.startswith("file://"):
            connection = self._read_cache(self._cache_path(url))
            if connection is not None:
                with closing(connection):
                    yield connection
                return
        records = None
        if names is not None:
            records = ShardClient.get_repository_shards(channel, subdir, names, url)
        if records is None:
            with self._open_repository(channel, subdir) as connection:
                yield connection
            return
        # Share SQL filtering and projection with full repodata. Only requested
        # shards are materialized; no full repository Python table is retained.
        with closing(sqlite3.connect(":memory:")) as connection:
            self._populate_records(
                connection,
                records,
                subdir=subdir,
                fetched_at=datetime.datetime.now(datetime.UTC).timestamp(),
            )
            yield connection

    def needs_prefetch(self) -> bool:
        """Whether any remote repository lacks fresh full repodata.

        Call before collecting package names to avoid recipe parsing when
        every subsequent query can already use a fresh full repository.
        """
        for channel, subdir in self._repositories(self.channels, self.platforms):
            url = self._make_repodata_url(channel, subdir)
            if url.startswith("file://"):
                continue
            connection = self._read_cache(self._cache_path(url))
            if connection is None:
                return True
            connection.close()
        return False

    def prefetch(self, names: Iterable[str]) -> None:
        """Batch metadata downloads before making per-package queries.

        Choose shards or full repodata separately for each channel/subdir.
        No SQL result tables are retained; subsequent queries use the caches.
        """
        names = sorted(set(names))
        if not names:
            return
        for channel, subdir in self._repositories(self.channels, self.platforms):
            url = self._make_repodata_url(channel, subdir)
            # Local channels are read afresh by queries; preloading is pointless.
            if url.startswith("file://"):
                continue
            connection = self._read_cache(self._cache_path(url))
            if connection is not None:
                connection.close()
                continue
            if ShardClient.get_repository_shards(channel, subdir, names, url) is None:
                with self._open_repository(channel, subdir):
                    pass

    def _make_repodata_url(self, channel: Channel, subdir: Subdir) -> str:
        if channel.startswith(("http://", "https://", "file://")):
            return f"{channel}/{subdir}/repodata.json"
        if channel == "defaults":
            # caveat: this only gets defaults main, not 'free', 'r' or 'pro'
            url_template = self.REPODATA_DEFAULTS_URL
        else:
            url_template = self.REPODATA_URL
        return url_template.format(channel=channel, subdir=subdir)

    @staticmethod
    def native_subdir() -> PackageSubdir:
        """Return the conda package subdir notation for this host."""
        if sys.platform.startswith("linux"):
            return container_platform_to_package_subdir(native_container_platform())
        if sys.platform.startswith("darwin"):
            arch = platform.machine().lower()
            return PackageSubdir.OSX_ARM64 if arch == "arm64" else PackageSubdir.OSX_64
        raise ValueError("Running on unsupported platform")

    def get_versions(self, name: str) -> dict[str, list[Subdir]]:
        """Group available versions by the subdirs publishing them."""
        versions: dict[str, set[Subdir]] = {}
        for package in self.get_packages(PackageQuery(names=(name,))):
            versions.setdefault(package.version, set()).add(package.subdir)
        return {
            version: sorted(versions[version])
            for version in sorted(versions, key=VersionOrder)
        }

    def get_packages(self, query: PackageQuery = _ALL_PACKAGES) -> list[PackageRecord]:
        """Return complete records in channel, subdir, and repository row order.

        Records retain duplicate builds and use immutable dependency tuples,
        matching the normalized records written to the cache.
        """
        records = []
        for (
            name,
            version,
            build,
            build_number,
            depends,
            filename,
            sha256_value,
            timestamp,
            channel,
            subdir,
        ) in self._query(
            (
                "name",
                "version",
                "build",
                "build_number",
                "depends",
                "filename",
                "sha256",
                "timestamp",
                "channel",
                "subdir",
            ),
            query,
        ):
            dependencies = json.loads(depends)
            records.append(
                PackageRecord(
                    name=name,
                    version=version,
                    build=build,
                    build_number=build_number,
                    filename=filename,
                    sha256=sha256_value,
                    timestamp=timestamp,
                    depends=None if dependencies is None else tuple(dependencies),
                    channel=Channel(channel),
                    subdir="noarch" if subdir == "noarch" else PackageSubdir(subdir),
                )
            )
        return records

    def get_package_refs(
        self, query: PackageQuery = _ALL_PACKAGES
    ) -> list[PkgBuildRef]:
        """Return build references without loading dependencies or repository metadata."""
        return [
            PkgBuildRef(*row)
            for row in self._query(("name", "version", "build"), query)
        ]

    def has_package(self, query: PackageQuery = _ALL_PACKAGES) -> bool:
        """Check for a matching package without loading package records."""
        rows = self._query((), query, first=True)
        try:
            return next(rows, None) is not None
        finally:
            rows.close()

    def get_package_names(self, query: PackageQuery = _ALL_PACKAGES) -> list[str]:
        return [row[0] for row in self._query(("name",), query)]

    def get_package_versions(self, query: PackageQuery = _ALL_PACKAGES) -> list[str]:
        return [row[0] for row in self._query(("version",), query)]

    def get_build_numbers(self, query: PackageQuery = _ALL_PACKAGES) -> list[int]:
        return [row[0] for row in self._query(("build_number",), query)]

    def get_build_strings(self, query: PackageQuery = _ALL_PACKAGES) -> list[str]:
        return [row[0] for row in self._query(("build",), query)]

    def get_package_channels(
        self, query: PackageQuery = _ALL_PACKAGES
    ) -> list[Channel]:
        return [Channel(row[0]) for row in self._query(("channel",), query)]

    def _query(
        self,
        columns: tuple[_PackageColumn, ...],
        query: PackageQuery,
        *,
        first: bool = False,
    ) -> Generator[tuple[Any, ...]]:
        """Select cache columns internally; callers expose fixed, typed results."""
        if any(
            values == ()
            for values in (
                query.channels,
                query.names,
                query.versions,
                query.build_numbers,
                query.subdirs,
                query.builds,
            )
        ):
            return
        requested_channels = self.channels if query.channels is None else query.channels
        if query.native:
            requested_subdirs = ("noarch", self.native_subdir())
        else:
            requested_subdirs = (
                self.platforms if query.subdirs is None else query.subdirs
            )

        # Column names are internal constants, but validate before interpolating SQL.
        if any(
            column
            not in {
                "name",
                "version",
                "build",
                "build_number",
                "depends",
                "filename",
                "sha256",
                "timestamp",
                "channel",
                "subdir",
            }
            for column in columns
        ):
            raise ValueError("Invalid package query column")
        clauses, parameters = [], []
        for column, value in (
            ("name", query.names),
            ("version", query.versions),
            ("build_number", query.build_numbers),
            ("build", query.builds),
        ):
            if value is None:
                continue
            clauses.append(f"{column} IN ({','.join('?' for _ in value)})")
            parameters.extend(value)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        package_names = None if query.names is None else list(query.names)
        for channel, subdir in self._repositories(
            requested_channels, requested_subdirs
        ):
            with self._open_query_repository(
                channel,
                subdir,
                package_names,
            ) as connection:
                constants = {"channel": channel, "subdir": subdir}
                if "subdir" in columns:
                    constants["subdir"] = connection.execute(
                        "SELECT subdir FROM metadata"
                    ).fetchone()[0]
                projection = (
                    ", ".join(
                        "?" if column in constants else column for column in columns
                    )
                    if columns
                    else "1"
                )
                values = [
                    constants[column] for column in columns if column in constants
                ] + parameters
                sql = "SELECT " + projection + " FROM packages" + where
                if first:
                    row = connection.execute(sql + " LIMIT 1", values).fetchone()
                    if row is not None:
                        yield row
                        return
                else:
                    yield from connection.execute(sql + " ORDER BY rowid", values)


@memoize(expire=604800)
def get_package_downloads(channel: Channel, package: str) -> int:
    """Use anaconda API to obtain download counts."""
    data = requests.get(f"https://api.anaconda.org/package/{channel}/{package}").json()
    if "files" in data:
        return sum(rec["ndownloads"] for rec in data["files"])
    return 0
