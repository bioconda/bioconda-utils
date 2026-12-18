import asyncio
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from ruamel.yaml import YAML

from bioconda_utils.hosters import Hoster, PyPi


def test_concrete_hoster_requires_class_configuration():
    with pytest.raises(TypeError, match="must define url_pattern"):

        class CustomIncompleteHoster(Hoster):
            async def get_versions(self, req, orig_version):
                return []


def test_abstract_hoster_is_not_registered_or_instantiable():
    class CustomAbstractHoster(Hoster, abstract=True):
        async def get_versions(self, req, orig_version):
            return []

    assert CustomAbstractHoster not in Hoster.hoster_types
    with pytest.raises(TypeError, match="Cannot instantiate abstract hoster"):
        CustomAbstractHoster("unused", Mock())


with (Path(__file__).parent / "hoster_cases.yaml").open() as data:
    TEST_CASES = YAML(typ="safe").load(data)

TEST_CASE_LIST = [
    (hoster, num, case)
    for hoster in TEST_CASES
    for num, case in enumerate(TEST_CASES[hoster])
]

TEST_CASE_IDS = [
    f"{x[0]}-{x[1] + 1}{'-' + x[2]['case'] if 'case' in x[2] else ''}"
    for x in TEST_CASE_LIST
]

AVAIL_HOSTERS = {hoster.__name__: hoster for hoster in Hoster.hoster_types}


@pytest.mark.parametrize("hoster", Hoster.hoster_types)
def test_hoster_has_test_case(hoster):
    assert hoster.__name__ in TEST_CASES, f"Missing test cases for {hoster.__name__}"


@pytest.mark.parametrize(
    ("requires_python", "expected"),
    [
        ("<3.7", "3.6"),
        ("~=3.6", "3.13"),
        ("~=3.6.0", "3.6"),
        (">=3.8", "3.13"),
        ("==3.6.*", "3.6"),
        (">=3.6,<4", "3.13"),
    ],
)
def test_pypi_get_python_version_honors_pep440(requires_python, expected):
    release = {"requires_python": requires_python, "info": {"classifiers": []}}

    assert PyPi._get_python_version(release) == expected


def test_pypi_get_python_version_rejects_unsupported_requirement():
    release = {"requires_python": ">=4", "info": {"classifiers": []}}

    with pytest.raises(ValueError, match="No supported Python version"):
        PyPi._get_python_version(release)


def test_pypi_get_python_version_defaults_to_current_supported_python():
    release = {"requires_python": None, "info": {"classifiers": []}}

    assert PyPi._get_python_version(release) == "3.13"


@pytest.fixture(scope="class")
def setup_params(request):
    request.cls.setup_params(*request.param)


@pytest.mark.usefixtures("setup_params")
@pytest.mark.parametrize(
    "setup_params", TEST_CASE_LIST, ids=TEST_CASE_IDS, indirect=True
)
@pytest.mark.successive  # custom, see conftest.py
class TestHoster:
    hoster_cls: type[Hoster]
    instance: Hoster

    @classmethod
    def msg(cls, title):
        res = (
            f"{title} ({cls.hoster}-{cls.caseno})\n"
            f"Expected Version: {cls.case['version']}\n"
            f"test_url: {cls.case['url']}\n"
            f"test_url_pattern: {cls.hoster_cls.url_pattern}"
        )
        for attr in dir(cls.instance):
            if any(
                attr.endswith(x) for x in ("_pattern", "_pattern_compiled", "_format")
            ):
                res += f"{attr}: {getattr(cls.instance, attr)}\n"
        if hasattr(cls.instance, "vals"):
            res += f"vals: {cls.instance.vals}\n"
        return res

    @classmethod
    def setup_params(cls, hoster, caseno, case):
        cls.hoster = hoster
        assert hoster in AVAIL_HOSTERS, (
            f"No (complete) hoster class '{hoster}' found. {AVAIL_HOSTERS}"
        )
        cls.hoster_cls = AVAIL_HOSTERS[hoster]
        cls.case = case
        cls.caseno = caseno
        try:
            instance = Hoster.select_hoster(case["url"], case.get("override", {}))
            assert instance is not None
            cls.instance = instance
        except Exception:
            print(cls.msg(""))
            raise

    def test_select(self):
        assert self.instance, self.msg("No Hoster found")
        assert isinstance(self.instance, self.hoster_cls), self.msg(
            "Incorrect Hoster selected"
        )

    def test_version(self):
        assert self.instance.vals["version"] == self.case["version"], self.msg(
            "Incorrect version detected"
        )

    def test_releaseurl(self):
        assert "release_url" in self.case, self.msg("Missing release_url")
        assert self.instance.releases_urls == self.case["release_url"], self.msg(
            "Wrong release url"
        )

    async def get_text_from_url(self, url: str) -> str:
        if "release_links" in self.case:
            assert "release_json" not in self.case, (
                "Test case may not contain both release_links and release_json"
            )
            return "\n".join(f"<a href={url}/>" for url in self.case["release_links"])
        if "release_json" in self.case:
            return json.dumps(self.case["release_json"])
        return ""

    async def get_ftp_listing(self, url):
        return self.case["release_links"]

    async def get_file_from_url(self, fname: Path, url: str, desc: str) -> None:
        pass

    def test_get_version(self):
        if "release_links" not in self.case and "release_json" not in self.case:
            pytest.xfail("No release_links or release_json in test case")

        versions_data = asyncio.run(
            self.instance.get_versions(self, self.case["version"])
        )
        versions = [item["version"] for item in versions_data]
        assert sorted(versions) == sorted(self.case["parsed_versions"]), self.msg(
            "Incorrect versions found on page"
        )


@pytest.mark.parametrize("requires_python", ["invalid", ">=99"])
def test_pypi_get_deps_skips_unsupported_python(tmp_path, caplog, requires_python):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    filename = "example.tar.gz"
    (tmp_path / filename).touch()
    pipeline = SimpleNamespace(req=None, run_sp=AsyncMock())
    release = {"filename": filename, "requires_python": requires_python}

    async def resolve():
        async with asyncio.TaskGroup() as group:
            group.create_task(
                PyPi.get_deps(
                    object.__new__(PyPi),
                    pipeline,
                    SimpleNamespace(src_cache=tmp_path),
                    "example",
                    release,
                )
            )

    with caplog.at_level("INFO"):
        asyncio.run(resolve())
    pipeline.run_sp.assert_not_called()
    assert "depends" not in release
    assert "Skipping depends" in caplog.text


@pytest.mark.parametrize(
    ("url", "tags", "expected_versions"),
    [
        (
            "https://github.com/org/repo/releases/download/release-1.0.0/pkg-1.0.0.tar.gz",
            ["release-1.1.0", "release-1.0.0", "release-0.9.0"],
            ["1.1.0", "1.0.0"],
        ),
        (
            "https://github.com/org/repo/releases/download/kodoja-v0.0.9/pkg-0.0.9.tar.gz",
            ["kodoja-v0.1.9", "kodoja-v0.0.9", "kodoja-v0.0.8"],
            ["0.1.9", "0.0.9"],
        ),
        (
            "https://github.com/org/repo/releases/download/v1.2.0/pkg-1.2.0.tar.gz",
            ["v1.4.0", "v1.2.0", "v1.1.0"],
            ["1.4.0", "1.2.0"],
        ),
        (
            "https://github.com/org/repo/releases/download/1.2.0/pkg-1.2.0.tar.gz",
            ["1.4.0", "1.2.0", "1.1.0"],
            ["1.4.0", "1.2.0"],
        ),
    ],
)
def test_github_release_expanded_assets_matches_tag_prefixes(
    url, tags, expected_versions
):
    hoster = Hoster.select_hoster(url, {})
    assert hoster is not None

    releases_html = "\n".join(
        f'<include-fragment src="https://github.com/org/repo/releases/expanded_assets/{tag}"></include-fragment>'
        for tag in tags
    )
    pages = {"https://github.com/org/repo/releases": releases_html}
    for tag in tags:
        pages[f"https://github.com/org/repo/releases/expanded_assets/{tag}"] = (
            f'<a href="/org/repo/releases/download/{tag}/pkg-{tag}.tar.gz">pkg</a>'
        )

    fetched = []

    class FakeRequester:
        async def get_text_from_url(self, url: str) -> str:
            fetched.append(url)
            return pages[url]

        async def get_ftp_listing(self, url: str) -> list[str]:
            raise AssertionError(f"Unexpected FTP request for {url}")

        async def get_file_from_url(self, fname: Path, url: str, desc: str) -> None:
            raise AssertionError(f"Unexpected file download from {url}")

    matches = asyncio.run(hoster.get_versions(FakeRequester(), hoster.vals["version"]))
    assert [m["version"] for m in matches] == expected_versions
    # Early exit stops after current version and never falls back to the GitHub API
    assert not any("api.github.com" in u for u in fetched)
    assert (
        f"https://github.com/org/repo/releases/expanded_assets/{tags[-1]}"
        not in fetched
    )
