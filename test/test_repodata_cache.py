"""Indexed repository cache freshness, query semantics, and process coordination."""

import json
import logging
import sqlite3
import threading
import time
from contextlib import closing
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import zstandard

from bioconda_utils._types import (
    Channel,
    Config,
    PackageRecord,
    PkgBuildRef,
    RepodataRecord,
)
from bioconda_utils.conda.cache import RepodataCachePolicy
from bioconda_utils.conda.repodata import PackageQuery, RepoData
from bioconda_utils.conda.shards import ShardClient
from bioconda_utils.support.parallel import worker_pool


def repodata(name="example", version="1", subdir="noarch", records=None):
    return json.dumps(
        {
            "info": {"subdir": subdir},
            "packages": records
            if records is not None
            else {
                "example.conda": {
                    "name": name,
                    "version": version,
                    "build": "0",
                    "build_number": 0,
                    "depends": ["python >=3.10"],
                }
            },
        }
    ).encode()


@pytest.fixture
def repository(monkeypatch):
    monkeypatch.setattr(
        RepoData,
        "config",
        Config(channels=[Channel("bioconda"), Channel("conda-forge")]),
    )
    monkeypatch.setattr(RepoData, "platforms", ["linux-64", "noarch"])
    monkeypatch.setattr(
        ShardClient,
        "get_repository_shards",
        lambda channel, subdir, names, repodata_url: None,
    )
    return RepoData()


@pytest.mark.parametrize(
    "channel, expected_base",
    [
        ("bioconda", "https://conda.anaconda.org/bioconda"),
        ("conda-forge/label/dev", "https://conda.anaconda.org/conda-forge/label/dev"),
        ("defaults", "https://repo.anaconda.com/pkgs/main"),
        ("http://example.org/channel/", "http://example.org/channel"),
        (
            "https://example.org/channel/label/dev",
            "https://example.org/channel/label/dev",
        ),
        ("file:///tmp/channel/", "file:///tmp/channel"),
    ],
)
def test_channel_repodata_urls(channel, expected_base):
    assert RepoData()._make_repodata_url(Channel(channel), "noarch") == (
        f"{expected_base}/noarch/repodata.json"
    )


def test_explicit_http_channel_downloads_and_reuses_cache(repository, monkeypatch):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            body = repodata()
            if self.path.endswith(".zst"):
                body = zstandard.ZstdCompressor().compress(body)
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        channel = Channel(f"http://127.0.0.1:{server.server_port}/mirror/bioconda/")
        monkeypatch.setattr(RepoData, "config", Config(channels=[Channel(channel)]))
        for _ in range(2):
            assert RepoData().get_package_names(
                PackageQuery(channels=(channel,), subdirs=("noarch",))
            ) == ["example"]
        assert requests == ["/mirror/bioconda/noarch/repodata.json.zst"]
        assert len(list(repository.get_cache_dir().glob("*.sqlite"))) == 1
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_selective_loads_and_disk_reuse(repository, monkeypatch):
    loads = []

    def download(channel, subdir):
        loads.append((channel, subdir))
        return repodata(subdir=subdir)

    monkeypatch.setattr(repository, "_download_repository", download)
    for _ in range(2):
        assert repository.get_package_names(
            PackageQuery(channels=(Channel("bioconda"),), subdirs=("noarch",))
        ) == ["example"]
    assert loads == [("bioconda", "noarch")]
    assert len(repository.get_package_names()) == 4
    assert len(repository.get_package_names()) == 4
    assert len(loads) == 4


@pytest.mark.parametrize(
    "channels",
    [
        (Channel("bioconda"),),
        (Channel("bioconda"), Channel("bioconda")),
        (Channel("conda-forge"), Channel("bioconda")),
    ],
)
def test_query_preserves_channel_order_without_duplicate_loads(
    repository, monkeypatch, channels
):
    loads = []

    def download(channel, subdir):
        assert isinstance(channel, Channel)
        loads.append(channel)
        return repodata()

    monkeypatch.setattr(repository, "_download_repository", download)
    expected_channels = list(dict.fromkeys(channels))
    assert repository.get_package_names(
        PackageQuery(channels=channels, subdirs=("noarch",))
    ) == ["example"] * len(expected_channels)
    assert loads == expected_channels


def test_invalid_records_fail_the_repository_load(repository, monkeypatch):
    records = {
        "good.conda": {
            "name": "good",
            "version": "1",
            "build": "0",
            "build_number": 0,
            "depends": ["zlib"],
        },
        "bad.conda": {
            "name": "bad",
            "version": "1",
            "build": "0",
            "build_number": 0,
            "depends": "zlib",
        },
    }
    monkeypatch.setattr(
        repository,
        "_download_repository",
        lambda channel, subdir: repodata(subdir=subdir, records=records),
    )
    with pytest.raises(
        ValueError, match="Invalid package record 'bad.conda' in noarch repodata"
    ):
        repository.get_package_names(
            PackageQuery(channels=(Channel("bioconda"),), subdirs=("noarch",))
        )
    assert not list(repository.get_cache_dir().glob("*.sqlite"))


@pytest.mark.parametrize("age", [3600, 7 * 3600, 8 * 3600, 9 * 3600, -3600])
def test_full_repodata_follows_eight_hour_policy(repository, monkeypatch, age):
    path = repository._cache_path(
        repository._make_repodata_url(Channel("bioconda"), "noarch")
    )
    path.parent.mkdir()
    repository._write_cache(path, repodata(name="old"), fetched_at=time.time() - age)
    monkeypatch.setattr(
        repository, "_download_repository", lambda *_args: repodata(name="fresh")
    )
    assert repository.get_package_names(
        PackageQuery(channels=(Channel("bioconda"),), subdirs=("noarch",))
    ) == ["old" if 0 <= age < 8 * 3600 else "fresh"]


def worker_cache_policies():
    return RepoData.cache_policy, ShardClient.cache_policy


@pytest.mark.parametrize(
    "cache_state", ["fresh", "missing", "expired", "corrupt", "refresh"]
)
def test_prefetch_needed_unless_every_repository_has_fresh_full_metadata(
    repository, monkeypatch, cache_state
):
    repository.get_cache_dir().mkdir(parents=True)
    for channel, subdir in repository._repositories(
        repository.channels, repository.platforms
    ):
        path = repository._cache_path(repository._make_repodata_url(channel, subdir))
        repository._write_cache(path, repodata(subdir=subdir))
    # Damage the last repository to ensure partial coverage never skips prefetch.
    if cache_state == "missing":
        path.unlink()
    elif cache_state == "expired":
        repository._write_cache(path, repodata(subdir=subdir), fetched_at=0)
    elif cache_state == "corrupt":
        path.write_bytes(b"broken SQLite cache")
    elif cache_state == "refresh":
        RepoData.configure_cache(repository.get_cache_dir(), refresh=True)

    def forbid_download(*args):
        pytest.fail("Inspecting cache coverage must not download metadata")

    monkeypatch.setattr(repository, "_download_repository", forbid_download)
    assert repository.needs_prefetch() == (cache_state != "fresh")


def test_local_channels_do_not_need_prefetch(repository, monkeypatch):
    monkeypatch.setattr(RepoData, "config", Config(channels=[Channel("file:///local")]))

    def forbid_cache_read(*args):
        pytest.fail("Local channels must not inspect persistent metadata")

    monkeypatch.setattr(repository, "_read_cache", forbid_cache_read)
    assert not repository.needs_prefetch()


def test_workers_share_metadata_freshness_and_refresh_cutoff(repository):
    policy = RepodataCachePolicy(max_age=3600, refresh_after=time.time())
    RepoData.configure_cache(repository.get_cache_dir(), policy=policy)
    with worker_pool(1) as pool:
        assert pool.submit(worker_cache_policies).result(timeout=30) == (policy, policy)


@pytest.mark.parametrize("contents", [b"not a database", None])
def test_corrupt_disk_entry_is_replaced(repository, monkeypatch, caplog, contents):
    path = repository._cache_path(
        repository._make_repodata_url(Channel("bioconda"), "noarch")
    )
    path.parent.mkdir()
    if contents is None:
        with closing(sqlite3.connect(path)) as connection:
            connection.execute("PRAGMA user_version=2")
    else:
        path.write_bytes(contents)
    monkeypatch.setattr(repository, "_download_repository", lambda *_args: repodata())
    with caplog.at_level(logging.WARNING):
        assert repository.get_package_names(
            PackageQuery(channels=(Channel("bioconda"),), subdirs=("noarch",))
        ) == ["example"]
    assert "Ignoring unreadable repodata cache" in caplog.text


def test_configuration_changes_cannot_leak_other_channels(repository, monkeypatch):
    monkeypatch.setattr(
        repository, "_download_repository", lambda c, s: repodata(name=c, subdir=s)
    )
    assert repository.get_package_names(PackageQuery(subdirs=("noarch",))) == [
        "bioconda",
        "conda-forge",
    ]
    monkeypatch.setattr(RepoData, "config", Config(channels=[Channel("bioconda")]))
    assert repository.get_package_names(PackageQuery(subdirs=("noarch",))) == [
        "bioconda"
    ]
    assert not repository.has_package(
        PackageQuery(channels=(Channel("conda-forge"),), subdirs=("noarch",))
    )


def test_cache_identity_includes_repository_url(repository, monkeypatch):
    monkeypatch.setattr(
        repository, "_download_repository", lambda *_args: repodata(name="first")
    )
    assert repository.get_package_names(
        PackageQuery(channels=(Channel("bioconda"),), subdirs=("noarch",))
    ) == ["first"]
    monkeypatch.setattr(
        repository,
        "REPODATA_URL",
        "https://other.example/{channel}/{subdir}/repodata.json",
    )
    monkeypatch.setattr(
        repository, "_download_repository", lambda *_args: repodata(name="second")
    )
    assert repository.get_package_names(
        PackageQuery(channels=(Channel("bioconda"),), subdirs=("noarch",))
    ) == ["second"]


def test_default_cache_respects_xdg(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    RepoData.configure_cache()
    assert RepoData.get_cache_dir() == tmp_path / "bioconda-utils" / "repodata-v2"


def test_local_channels_are_always_read_fresh(repository, monkeypatch, tmp_path):
    channel = (tmp_path / "channel").as_uri()
    path = tmp_path / "channel" / "noarch" / "repodata.json"
    path.parent.mkdir(parents=True)
    monkeypatch.setattr(RepoData, "config", Config(channels=[Channel(channel)]))

    def write(name):
        path.write_text(
            json.dumps(
                {
                    "info": {"subdir": "noarch"},
                    "packages": {
                        "example.conda": {
                            "name": name,
                            "version": "1",
                            "build": "0",
                            "build_number": 0,
                            "depends": [],
                        }
                    },
                }
            )
        )

    write("first")
    assert repository.get_package_names(PackageQuery(subdirs=("noarch",))) == ["first"]
    write("second")
    assert repository.get_package_names(PackageQuery(subdirs=("noarch",))) == ["second"]
    assert not repository.get_cache_dir().exists()


def query_repository(base_url):
    """Spawn-picklable worker using the real HTTP downloader and disk cache."""
    RepoData.REPODATA_URL = base_url + "/{channel}/{subdir}/repodata.json"
    return RepoData().get_package_names(
        PackageQuery(channels=(Channel("bioconda"),), subdirs=("noarch",))
    )


def test_concurrent_spawned_workers_download_repository_once(repository):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            time.sleep(0.2)
            body = json.dumps(
                {
                    "info": {"subdir": "noarch"},
                    "packages": {
                        "example.conda": {
                            "name": "example",
                            "version": "1",
                            "build": "0",
                            "build_number": 0,
                            "depends": [],
                        }
                    },
                }
            ).encode()
            if self.path.endswith(".zst"):
                body = zstandard.ZstdCompressor().compress(body)
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}"
        with worker_pool(2) as pool:
            futures = [pool.submit(query_repository, url) for _ in range(2)]
            assert [future.result(timeout=30) for future in futures] == [
                ["example"],
                ["example"],
            ]
        # An independent process pool reuses the persisted entry, too.
        with worker_pool(1) as pool:
            assert pool.submit(query_repository, url).result(timeout=30) == ["example"]
        assert requests == ["/bioconda/noarch/repodata.json.zst"]
        # A refresh cutoff is shared with workers, and only one worker refreshes
        # the still-fresh disk entry for this run.
        RepoData.configure_cache(repository.get_cache_dir(), refresh=True)
        with worker_pool(2) as pool:
            futures = [pool.submit(query_repository, url) for _ in range(2)]
            assert [future.result(timeout=30) for future in futures] == [
                ["example"],
                ["example"],
            ]
        assert requests == ["/bioconda/noarch/repodata.json.zst"] * 2
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_refresh_replaces_fresh_entry_once(repository, monkeypatch):
    loads = []

    def download(*_args):
        loads.append(1)
        return repodata(name=f"generation-{len(loads)}")

    monkeypatch.setattr(repository, "_download_repository", download)
    assert repository.get_package_names(
        PackageQuery(channels=(Channel("bioconda"),), subdirs=("noarch",))
    ) == ["generation-1"]
    RepoData.configure_cache(repository.get_cache_dir(), refresh=True)
    for _ in range(2):
        assert repository.get_package_names(
            PackageQuery(channels=(Channel("bioconda"),), subdirs=("noarch",))
        ) == ["generation-2"]
    assert len(loads) == 2


def lock_and_exit(path):
    import os

    from bioconda_utils.support.caching import file_lock

    with file_lock(path):
        os._exit(23)


def test_cache_lock_is_released_when_worker_dies(tmp_path):
    from concurrent.futures.process import BrokenProcessPool

    from bioconda_utils.support.caching import file_lock

    path = tmp_path / "repository.lock"
    with worker_pool(1) as pool, pytest.raises(BrokenProcessPool):
        pool.submit(lock_and_exit, path).result(timeout=20)
    with file_lock(path, timeout=0):
        pass


def test_failed_refresh_preserves_previous_cache(repository, monkeypatch):
    path = repository._cache_path(
        repository._make_repodata_url(Channel("bioconda"), "noarch")
    )
    path.parent.mkdir()
    repository._write_cache(path, repodata(name="previous"))

    def incomplete_write(connection, raw, **kwargs):
        connection.execute("CREATE TABLE partial (value INTEGER)")
        raise OSError("interrupted write")

    monkeypatch.setattr(
        repository.__class__, "_populate_database", staticmethod(incomplete_write)
    )
    with pytest.raises(OSError, match="interrupted write"):
        repository._write_cache(path, repodata(name="new"))
    with closing(repository._read_cache(path)) as connection:
        assert connection.execute("SELECT name FROM packages").fetchall() == [
            ("previous",)
        ]
    assert not list(path.parent.glob("*.tmp*"))


def test_refresh_keeps_active_readers_consistent(repository):
    path = repository._cache_path(
        repository._make_repodata_url(Channel("bioconda"), "noarch")
    )
    path.parent.mkdir()
    repository._write_cache(path, repodata(name="old"))
    with closing(repository._read_cache(path)) as old:
        repository._write_cache(path, repodata(name="new"))
        with closing(repository._read_cache(path)) as new:
            assert old.execute("SELECT name FROM packages").fetchall() == [("old",)]
            assert new.execute("SELECT name FROM packages").fetchall() == [("new",)]


@pytest.fixture
def populated(repository, monkeypatch):
    records = {
        "a.tar.bz2": {
            "name": "example",
            "version": 1,
            "build": "a_0",
            "build_number": 0,
            "depends": ["python >=3.10", "zlib"],
        },
        "b.conda": {
            "name": "example",
            "version": "2",
            "build": "a_1",
            "build_number": 1,
            "depends": [],
        },
        "c.conda": {
            "name": "other",
            "version": "2",
            "build": "b_0",
            "build_number": 0,
            "depends": None,
        },
    }
    monkeypatch.setattr(
        repository,
        "_download_repository",
        lambda c, s: repodata(subdir=s, records=records),
    )
    return repository


@pytest.mark.parametrize(
    "query,expected",
    [
        (PackageQuery(names=("example",), versions=("1",)), ["a_0"]),
        (PackageQuery(names=("example", "other"), build_numbers=(0,)), ["a_0", "b_0"]),
        (PackageQuery(names=(), versions=("1",)), []),
        (PackageQuery(names=("example",), versions=("1", "2")), ["a_0", "a_1"]),
        (PackageQuery(builds=("b_0",)), ["b_0"]),
        (PackageQuery(names=("example' OR 1=1 --",)), []),
    ],
)
def test_parameterized_queries(populated, query, expected):
    query = replace(query, channels=(Channel("bioconda"),), subdirs=("noarch",))
    assert populated.get_build_strings(query) == expected
    assert populated.has_package(query) == bool(expected)


@pytest.mark.parametrize(
    "field,value",
    [
        ("names", "example"),
        ("names", ["example"]),
        ("versions", (1.1,)),
        ("versions", ("1.1", 1)),
        ("versions", "1.1"),
        ("channels", ("bioconda",)),
        ("subdirs", ("linux-64",)),
        ("subdirs", ("unknown",)),
    ],
)
def test_query_rejects_unnormalized_filters(field, value):
    with pytest.raises(TypeError, match=field):
        PackageQuery(**{field: value})


def test_native_query_rejects_conflicting_explicit_subdirs():
    with pytest.raises(ValueError, match="native and explicit subdirs"):
        PackageQuery(native=True, subdirs=("noarch",))


@pytest.mark.parametrize(
    "query",
    [
        PackageQuery(names=()),
        PackageQuery(versions=()),
        PackageQuery(builds=()),
        PackageQuery(build_numbers=()),
        PackageQuery(channels=()),
        PackageQuery(subdirs=()),
    ],
)
def test_empty_filter_matches_nothing_without_opening_repositories(
    repository, monkeypatch, query
):
    def unexpected_repository(*_args):
        pytest.fail("An empty filter must not load repository data")

    monkeypatch.setattr(repository, "_open_query_repository", unexpected_repository)
    assert repository.get_packages(query) == []
    assert repository.has_package(query) is False


def test_versions_preserve_exact_spelling_and_use_conda_order(repository, monkeypatch):
    records = {
        f"example-{version}.conda": {
            "name": "example",
            "version": version,
            "build": "0",
            "build_number": 0,
            "depends": [],
        }
        for version in ("1.10", "1.1", "1.1.0", "1.2")
    }
    monkeypatch.setattr(
        repository,
        "_download_repository",
        lambda c, s: repodata(subdir=s, records=records),
    )
    query = PackageQuery(channels=(Channel("bioconda"),), subdirs=("noarch",))
    for version in ("1.1", "1.1.0", "1.10"):
        assert repository.get_package_versions(replace(query, versions=(version,))) == [
            version
        ]
    assert list(repository.get_versions("example")) == ["1.1", "1.1.0", "1.2", "1.10"]


def test_rows_preserve_dependencies_duplicates_and_row_order(populated):
    rows = populated.get_packages(PackageQuery(names=("example",), versions=("1",)))
    assert len(rows) == 4
    assert {(row.channel, row.subdir) for row in rows} == {
        ("bioconda", "linux-64"),
        ("bioconda", "noarch"),
        ("conda-forge", "linux-64"),
        ("conda-forge", "noarch"),
    }
    assert all(
        isinstance(row, PackageRecord)
        and isinstance(row, RepodataRecord)
        and row.depends == ("python >=3.10", "zlib")
        and row.version == "1"
        and row.name == "example"
        and row.build == "a_0"
        and row.build_number == 0
        for row in rows
    )
    assert [
        package.depends
        for package in populated.get_packages(
            PackageQuery(
                names=("other",), subdirs=("noarch",), channels=(Channel("bioconda"),)
            )
        )
    ] == [None]
    assert populated.get_versions("example") == {
        "1": ["linux-64", "noarch"],
        "2": ["linux-64", "noarch"],
    }


def test_scalar_queries_and_build_references_preserve_types_and_duplicates(populated):
    query = PackageQuery(channels=(Channel("bioconda"),), subdirs=("noarch",))
    assert populated.get_build_numbers(query) == [0, 1, 0]
    assert populated.get_package_versions(query) == ["1", "2", "2"]
    assert populated.get_build_strings(query) == ["a_0", "a_1", "b_0"]
    assert populated.get_package_refs(query) == [
        PkgBuildRef("example", "1", "a_0"),
        PkgBuildRef("example", "2", "a_1"),
        PkgBuildRef("other", "2", "b_0"),
    ]
    assert all(
        isinstance(channel, Channel)
        for channel in populated.get_package_channels(query)
    )


def test_existence_query_stops_at_first_match_and_closes_repository(
    populated, monkeypatch
):
    from contextlib import contextmanager

    opened = []
    closed = []
    queries = []
    original = populated._open_query_repository

    @contextmanager
    def open_repository(channel, subdir, names):
        opened.append((channel, subdir))
        try:
            with original(channel, subdir, names) as connection:
                connection.set_trace_callback(queries.append)
                yield connection
        finally:
            closed.append((channel, subdir))

    monkeypatch.setattr(populated, "_open_query_repository", open_repository)
    assert populated.has_package(PackageQuery(names=("example",))) is True
    assert opened == closed == [(Channel("bioconda"), "linux-64")]
    assert any(
        query.startswith("SELECT 1 FROM packages") and query.endswith(" LIMIT 1")
        for query in queries
    )
    assert not any("SELECT depends" in query for query in queries)


def test_native_query_only_loads_native_and_noarch(populated, monkeypatch):
    monkeypatch.setattr(populated, "native_subdir", lambda: "linux-64")
    assert len(populated.get_package_names(PackageQuery(native=True))) == 12
    assert populated.get_package_names(PackageQuery(subdirs=())) == []
    assert populated.get_package_names(PackageQuery(channels=())) == []


def test_conda_packages_override_same_filename(populated, monkeypatch):
    raw = json.loads(repodata())
    raw["packages.conda"] = {
        "example.conda": {
            "name": "replacement",
            "version": "3",
            "build": "0",
            "build_number": 0,
            "depends": [],
        }
    }
    monkeypatch.setattr(
        populated, "_download_repository", lambda *_args: json.dumps(raw).encode()
    )
    assert populated.get_package_names(
        PackageQuery(channels=(Channel("bioconda"),), subdirs=("noarch",))
    ) == ["replacement"]


def test_next_refresh_cleans_only_abandoned_builder_files(repository, monkeypatch):
    directory = repository.get_cache_dir()
    directory.mkdir()
    abandoned = directory / ".repodata-aborted.tmp"
    journal = directory / ".repodata-aborted.tmp-journal"
    unrelated = directory / "user.tmp"
    for path in [abandoned, journal, unrelated]:
        path.write_bytes(b"partial")
    monkeypatch.setattr(repository, "_download_repository", lambda *_args: repodata())
    assert repository.get_package_names(
        PackageQuery(channels=(Channel("bioconda"),), subdirs=("noarch",))
    ) == ["example"]
    assert not abandoned.exists()
    assert not journal.exists()
    assert unrelated.read_bytes() == b"partial"
