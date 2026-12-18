"""Sharded repodata: per-package records from content-addressed shards.

Repositories may publish sharded repodata next to ``repodata.json``: an
index (``repodata_shards.msgpack.zst``) maps package names to hashes of
individual ``<hash>.msgpack.zst`` shard files. :class:`ShardClient` resolves
package records from shards, caching indexes and shards on disk and in memory,
and backing off from shards or indexes that failed to download.
"""

from __future__ import annotations

import datetime
import logging
import sqlite3
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar
from urllib.parse import urljoin

import aiohttp
import diskcache
import msgpack
import zstandard

from .._types import (
    Channel,
    RepodataRecord,
    Subdir,
)
from ..support.caching import get_cache_root
from .cache import RepodataCachePolicy
from .compression import decompress_zstd
from .fetch import FetchRequest, fetch

logger = logging.getLogger(__name__)


#: Name of the sharded-repodata index, living in the same directory as repodata.json
SHARDS_INDEX_FILENAME = "repodata_shards.msgpack.zst"


class ShardsUnavailable(Exception):
    """Full repodata is needed because sharding is unavailable."""


class ShardError(ShardsUnavailable):
    """An unexpected shard failure requires a warning and full repodata."""


def _unpack_msgpack_zst(data: bytes) -> Any:
    """Decompress zstandard-compressed msgpack data."""
    return msgpack.unpackb(decompress_zstd(data))


@dataclass
class _CachedShardIndex:
    """Parsed CEP 16 shard index.

    ``shards`` maps package names to hex-encoded shard hashes, and
    ``shards_base_url`` is the base URL of the shard files, resolved
    against the index URL at parse time.
    """

    shards: dict[str, str]
    shards_base_url: str
    fetched_at: datetime.datetime

    def shard_url(self, hex_hash: str) -> str:
        return urljoin(self.shards_base_url, f"{hex_hash}.msgpack.zst")


@dataclass
class _CachedPackageShard:
    records: tuple[RepodataRecord, ...]


class ShardClient:
    """Resolves package records from sharded repodata.

    Shard indexes share the full repodata freshness policy, while
    content-addressed package shards are immutable. Failed downloads mark
    the index or shard unavailable, skipping retries until the matching
    timeout expires.
    """

    _shard_index_cache: ClassVar[dict[str, _CachedShardIndex]] = {}
    _package_shard_cache: ClassVar[OrderedDict[str, _CachedPackageShard]] = (
        OrderedDict()
    )
    _package_shards_unavailable: ClassVar[dict[str, datetime.datetime]] = {}
    _shards_unavailable: ClassVar[dict[str, datetime.datetime]] = {}

    #: Retry unavailable shard indexes sooner than successful cache entries.
    shards_unavailable_timeout = 60 * 5
    package_shards_unavailable_timeout = 60 * 5

    cache_policy: ClassVar[RepodataCachePolicy] = RepodataCachePolicy()
    package_shard_cache_max_entries = 4096
    #: Intentionally tuned cutoff: repositories needing fewer uncached shards use
    #: shard downloads; at this many or more, fetch full repodata instead to bound
    #: request counts. Cached/shared shards do not count; see the benchmark script.
    max_missing_shards = 128
    cache_dir: ClassVar[Path | None] = None
    _disk_cache_disabled: ClassVar[bool] = False

    @classmethod
    def configure_cache(
        cls,
        directory: Path | None = None,
        *,
        refresh: bool = False,
        policy: RepodataCachePolicy | None = None,
    ) -> None:
        """Refresh mutable indexes while retaining immutable package shards."""
        cls.clear_memory_caches()
        cls._disk_cache_disabled = False
        cls.cache_dir = directory.resolve() if directory is not None else None
        cls.cache_policy = policy or RepodataCachePolicy.for_run(refresh=refresh)

    @classmethod
    def _disk_cache_dir(cls) -> Path:
        return (cls.cache_dir or get_cache_root()) / "shards-v1"

    @classmethod
    def _disk_cache(cls) -> diskcache.Cache:
        # DiskCache publishes entries atomically across processes and bounds
        # disk usage (1 GiB by default). Store compressed bytes, not parsed objects.
        return diskcache.Cache(cls._disk_cache_dir())

    @classmethod
    def _disk_cache_operation[Result](
        cls, operation: Callable[[diskcache.Cache], Result], default: Result
    ) -> Result:
        """Treat storage failures as cache misses, preserving downloaded data."""
        if cls._disk_cache_disabled:
            return default
        try:
            with cls._disk_cache() as cache:
                return operation(cache)
        except (sqlite3.DatabaseError, OSError, diskcache.Timeout) as exc:
            # DatabaseError also includes programming and SQL errors. Only
            # recover from storage failures, using SQLite's primary error code
            # so extended errors (e.g. SQLITE_IOERR_READ) are handled too.
            if isinstance(exc, sqlite3.DatabaseError) and (
                getattr(exc, "sqlite_errorcode", 0) & 0xFF
            ) not in {
                sqlite3.SQLITE_CORRUPT,
                sqlite3.SQLITE_NOTADB,
                sqlite3.SQLITE_CANTOPEN,
                sqlite3.SQLITE_PERM,
                sqlite3.SQLITE_READONLY,
                sqlite3.SQLITE_FULL,
                sqlite3.SQLITE_IOERR,
                sqlite3.SQLITE_BUSY,
                sqlite3.SQLITE_LOCKED,
            }:
                raise
            cls._disk_cache_disabled = True
            logger.warning(
                "Disabling shard disk cache %s for this process: %s. "
                "Continuing with downloads and memory caching. "
                "Check cache storage and permissions; if corrupt, remove this directory "
                "only after all processes using it have stopped.",
                cls._disk_cache_dir(),
                exc,
            )
            return default

    @classmethod
    def clear_memory_caches(cls) -> None:
        """Clear parsed indexes, package records, and retry cooldowns in memory."""
        cls._shard_index_cache.clear()
        cls._package_shard_cache.clear()
        cls._package_shards_unavailable.clear()
        cls._shards_unavailable.clear()

    @staticmethod
    def shards_index_url(repodata_url: str) -> str:
        return repodata_url.rsplit("/", 1)[0] + "/" + SHARDS_INDEX_FILENAME

    @staticmethod
    def _parse_shard_index(data: bytes, index_url: str) -> _CachedShardIndex:
        try:
            raw = _unpack_msgpack_zst(data)

            if not isinstance(raw, Mapping) or raw.get("version") != 1:
                raise ValueError("invalid or unsupported shard index")
            raw_shards = raw.get("shards")
            info = raw.get("info")
            if not isinstance(raw_shards, Mapping) or not isinstance(info, Mapping):
                raise TypeError("invalid shard index mappings")

            shards_map: dict[str, str] = {}
            for pkg_name, hash_val in raw_shards.items():
                if not isinstance(pkg_name, str) or not isinstance(
                    hash_val, (bytes, str)
                ):
                    raise TypeError("invalid shard index entry")
                shards_map[pkg_name] = (
                    hash_val.hex() if isinstance(hash_val, bytes) else hash_val
                )

            shards_base_url = info.get("shards_base_url", "")
            if not isinstance(shards_base_url, str):
                raise TypeError("invalid shard index base URL")
            # Shard files live next to the index unless it says otherwise.
            shards_base_url = urljoin(index_url, shards_base_url or "./")
            if not shards_base_url.endswith("/"):
                shards_base_url += "/"
        except (
            zstandard.ZstdError,
            msgpack.UnpackException,
            ValueError,
            KeyError,
            TypeError,
            OSError,
        ) as exc:
            raise ShardError(f"Invalid shard index at {index_url}: {exc}") from exc

        return _CachedShardIndex(
            shards=shards_map,
            shards_base_url=shards_base_url,
            fetched_at=datetime.datetime.now(datetime.UTC),
        )

    @staticmethod
    def _parse_package_shard(
        data: bytes,
        meta_data: tuple[Channel, Subdir, str],
    ) -> tuple[RepodataRecord, ...]:
        channel, subdir, package_name = meta_data
        try:
            shard = _unpack_msgpack_zst(data)

            if not isinstance(shard, Mapping):
                raise TypeError("invalid package shard")
            raw_packages = shard.get("packages")
            raw_conda_packages = shard.get("packages.conda")
            if not isinstance(raw_packages, Mapping) or not isinstance(
                raw_conda_packages, Mapping
            ):
                raise TypeError("invalid package shard mappings")

            packages = dict(raw_packages)
            packages.update(raw_conda_packages)

            records = tuple(
                RepodataRecord.from_repodata(
                    raw_record, filename=filename, default_name=package_name
                )
                for filename, raw_record in packages.items()
            )
        except (
            zstandard.ZstdError,
            msgpack.UnpackException,
            ValueError,
            KeyError,
            TypeError,
            OSError,
        ) as exc:
            raise ShardError(
                f"Invalid package shard for {channel}/{subdir}/{package_name}: {exc}"
            ) from exc
        return records

    @classmethod
    def _get_shard_index(
        cls, channel: Channel, subdir: Subdir, repodata_url: str
    ) -> _CachedShardIndex:
        """Return a fresh shard index or raise ShardsUnavailable."""
        index_url = cls.shards_index_url(repodata_url)
        now = datetime.datetime.now(datetime.UTC)
        unavailable_at = cls._shards_unavailable.get(index_url)
        if (
            unavailable_at is not None
            and 0
            <= (now - unavailable_at).total_seconds()
            <= cls.shards_unavailable_timeout
        ):
            raise ShardsUnavailable("Shard index retry cooldown is active")
        cls._shards_unavailable.pop(index_url, None)
        cached = cls._shard_index_cache.get(index_url)
        if cached is not None and cls.cache_policy.is_fresh(
            cached.fetched_at.timestamp()
        ):
            return cached
        cls._shard_index_cache.pop(index_url, None)
        stored = cls._disk_cache_operation(
            lambda cache: cache.get(("index-v2", index_url)), None
        )
        if stored is not None:
            try:
                # Store the download timestamp explicitly: changing a TTL
                # must not change the apparent age of existing metadata.
                raw, fetched_at = stored
                if cls.cache_policy.is_fresh(fetched_at):
                    index = cls._parse_shard_index(raw, index_url)
                    index.fetched_at = datetime.datetime.fromtimestamp(
                        fetched_at, datetime.UTC
                    )
                    cls._shard_index_cache[index_url] = index
                    return index
            except (ShardError, TypeError, ValueError, OverflowError):
                logger.warning("Ignoring invalid cached shard index %s", index_url)
        try:
            [raw] = fetch(
                [FetchRequest(index_url, f"{channel}/{subdir} shards index")],
                allow_404=True,
            )
        except (aiohttp.ClientError, OSError, RuntimeError) as exc:
            cls._shards_unavailable[index_url] = datetime.datetime.now(datetime.UTC)
            raise ShardError(
                f"Failed to download shard index at {index_url}: {exc}"
            ) from exc
        try:
            if raw is None:
                raise ShardsUnavailable(f"No shard index at {index_url}")
            index = cls._parse_shard_index(raw, index_url)
        except ShardsUnavailable:
            cls._shards_unavailable[index_url] = datetime.datetime.now(datetime.UTC)
            raise
        cls._shard_index_cache[index_url] = index
        cls._disk_cache_operation(
            lambda cache: cache.set(
                ("index-v2", index_url),
                (raw, index.fetched_at.timestamp()),
                expire=cls.cache_policy.max_age,
            ),
            False,
        )
        return index

    @classmethod
    def _load_memory_shards(
        cls,
        shard_name_by_url: dict[str, str],
    ) -> tuple[dict[str, tuple[RepodataRecord, ...]], dict[str, str]]:
        """Return cached records by URL and names of shards still missing by URL.

        Raise ShardsUnavailable when a requested shard is within its retry timeout.
        """
        records_by_url: dict[str, tuple[RepodataRecord, ...]] = {}
        missing: dict[str, str] = {}
        now = datetime.datetime.now(datetime.UTC)
        for url, name in shard_name_by_url.items():
            cached = cls._package_shard_cache.get(url)
            if cached is not None:
                cls._package_shard_cache.move_to_end(url)
                records_by_url[url] = cached.records
                continue
            unavailable_at = cls._package_shards_unavailable.get(url)
            if (
                unavailable_at is not None
                and 0
                <= (now - unavailable_at).total_seconds()
                < cls.package_shards_unavailable_timeout
            ):
                raise ShardsUnavailable("Package shard retry cooldown is active")
            missing[url] = name
        return records_by_url, missing

    @classmethod
    def _download_shards(
        cls,
        channel: Channel,
        subdir: Subdir,
        missing: dict[str, str],
        records_by_url: dict[str, tuple[RepodataRecord, ...]],
    ) -> None:
        """Cache successful downloads; raise ShardError if any shard fails."""
        if not missing:
            return
        try:
            results = fetch(
                [
                    FetchRequest(url, f"{channel}/{subdir}/{name} shard")
                    for url, name in missing.items()
                ],
                allow_404=True,
                return_exceptions=True,
            )
        except (aiohttp.ClientError, OSError, RuntimeError) as exc:
            cls._package_shards_unavailable.update(
                dict.fromkeys(missing, datetime.datetime.now(datetime.UTC))
            )
            raise ShardError(f"Failed to download package shards: {exc}") from exc
        now = datetime.datetime.now(datetime.UTC)
        failures: list[tuple[str, ShardError]] = []
        successful: dict[str, bytes] = {}
        for (url, name), raw in zip(missing.items(), results, strict=True):
            try:
                if isinstance(raw, Exception):
                    raise ShardError(
                        f"Failed to download package shard at {url}: {raw}"
                    ) from raw
                if raw is None:
                    raise ShardError(f"Advertised package shard is missing at {url}")
                records = cls._parse_package_shard(raw, (channel, subdir, name))
            except ShardError as exc:
                cls._package_shards_unavailable[url] = now
                failures.append((url, exc))
                continue
            cls._package_shards_unavailable.pop(url, None)
            cls._remember_shard(url, records)
            successful[url] = raw
            records_by_url[url] = records
        cls._store_disk_shards(successful)
        if failures:
            url, error = failures[0]
            raise ShardError(
                f"{error} (URL: {url}; {len(failures)} package shards failed)"
            ) from error

    @classmethod
    def _store_disk_shards(cls, raw_by_url: Mapping[str, bytes]) -> None:
        """Persist shard downloads in one cache operation."""
        if not raw_by_url:
            return

        def store(cache: diskcache.Cache) -> None:
            for url, raw in raw_by_url.items():
                cache.set(("shard", url), raw)

        cls._disk_cache_operation(store, None)

    @classmethod
    def _read_disk_shards(
        cls,
        channel: Channel,
        subdir: Subdir,
        missing: dict[str, str],
        records_by_url: dict[str, tuple[RepodataRecord, ...]],
    ) -> None:
        """Remove disk cache hits from ``missing`` before counting requests."""

        def read(cache: diskcache.Cache) -> None:
            for url, name in list(missing.items()):
                raw = cache.get(("shard", url))
                if raw is None:
                    continue
                try:
                    records = cls._parse_package_shard(raw, (channel, subdir, name))
                except ShardError:
                    logger.warning("Ignoring invalid cached package shard %s", url)
                    cache.delete(("shard", url))
                else:
                    cls._remember_shard(url, records)
                    records_by_url[url] = records
                    del missing[url]

        cls._disk_cache_operation(read, None)

    @classmethod
    def _remember_shard(cls, url: str, records: tuple[RepodataRecord, ...]) -> None:
        cls._package_shard_cache[url] = _CachedPackageShard(records)
        cls._package_shard_cache.move_to_end(url)
        while len(cls._package_shard_cache) > cls.package_shard_cache_max_entries:
            cls._package_shard_cache.popitem(last=False)

    @classmethod
    def try_get_package_records(
        cls, channel: Channel, subdir: Subdir, names: list[str], repodata_url: str
    ) -> list[RepodataRecord] | None:
        """Return requested package records, or None for full-repodata fallback.

        A missing name in a valid index is authoritative. Any failed package
        download falls back for the whole repository, avoiding duplicate rows.
        """
        if not names:
            return []
        if channel.is_local:
            return None
        try:
            index = cls._get_shard_index(channel, subdir, repodata_url)
            shard_name_by_url: dict[str, str] = {}
            for name in names:
                shard_hash = index.shards.get(name)
                if shard_hash is None:
                    # A missing name in a valid index is authoritative.
                    continue
                # Repeated names and names sharing a shard need only one URL.
                shard_name_by_url.setdefault(index.shard_url(shard_hash), name)
            records_by_url, missing = cls._load_memory_shards(shard_name_by_url)
            if missing:
                cls._read_disk_shards(channel, subdir, missing, records_by_url)
            if len(missing) >= cls.max_missing_shards:
                logger.info(
                    "Using full repodata for %s/%s: %s uncached shards (threshold %s)",
                    channel,
                    subdir,
                    len(missing),
                    cls.max_missing_shards,
                )
                return None
            if missing:
                cls._download_shards(channel, subdir, missing, records_by_url)
            wanted = set(names)
            return [
                record
                for records in records_by_url.values()
                for record in records
                if record.name in wanted
            ]
        except ShardError as exc:
            logger.warning(
                "Sharded repodata failed for %s/%s; falling back to full repodata: %s",
                channel,
                subdir,
                exc,
            )
            return None
        except ShardsUnavailable:
            return None
