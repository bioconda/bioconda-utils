import logging
from unittest.mock import Mock

import pytest
import requests

from bioconda_utils._types import ContainerPlatform, QuayUploadTarget
from bioconda_utils.containers import container_manifests, quay
from bioconda_utils.containers.container_manifests import MulledImageRecord

SAMTOOLS = quay.QuayRepository(QuayUploadTarget("biocontainers"), "samtools")


@pytest.fixture(autouse=True)
def _clear_quay_repository_cache():
    quay._checked_quay_repositories.clear()
    yield
    quay._checked_quay_repositories.clear()


@pytest.mark.parametrize(
    ("exc", "give_up"),
    [
        (requests.ConnectionError("network"), False),
        (requests.Timeout("slow"), False),
        (requests.exceptions.InvalidURL("bad"), True),
        (
            requests.HTTPError(response=Mock(status_code=408)),
            False,
        ),
        (
            requests.HTTPError(response=Mock(status_code=429)),
            False,
        ),
        (
            requests.HTTPError(response=Mock(status_code=503)),
            False,
        ),
        (
            requests.HTTPError(response=Mock(status_code=401)),
            True,
        ),
        (
            requests.HTTPError(response=Mock(status_code=404)),
            True,
        ),
    ],
)
def test_give_up_quay_retry(exc, give_up):
    assert quay._give_up_quay_retry(exc) is give_up


def test_quay_repository_from_image_ref_and_api_url():
    repository = quay.QuayRepository.from_image_ref(
        "quay.io/biocontainers/samtools:1.20--h50ea8bc_0"
    )

    assert repository == SAMTOOLS
    assert repository.api_url == (
        "https://quay.io/api/v1/repository/biocontainers/samtools"
    )


@pytest.mark.parametrize(
    "ref",
    [
        "samtools:latest",
        "ghcr.io/biocontainers/samtools:1.20--h50ea8bc_0",
        "quay.io/biocontainers/:1.20--h50ea8bc_0",
        "quay.io//samtools:1.20--h50ea8bc_0",
    ],
)
def test_quay_repository_from_image_ref_rejects_invalid_refs(ref):
    with pytest.raises(ValueError, match="Expected"):
        quay.QuayRepository.from_image_ref(ref)


def test_ensure_quay_repository_creates_public_repository(monkeypatch):
    monkeypatch.setenv("QUAY_OAUTH_TOKEN", "token")
    not_found = Mock(status_code=404)
    created = Mock(status_code=201)
    get = Mock(return_value=not_found)
    post = Mock(return_value=created)
    monkeypatch.setattr(quay.requests, "get", get)
    monkeypatch.setattr(quay.requests, "post", post)

    quay.ensure_quay_repository(SAMTOOLS)

    get.assert_called_once()
    assert get.call_args.kwargs["params"] == {"includeTags": "false"}
    post.assert_called_once()
    assert post.call_args.args[0] == "https://quay.io/api/v1/repository"
    assert post.call_args.kwargs["json"] == {
        "repository": "samtools",
        "namespace": "biocontainers",
        "description": "",
        "visibility": "public",
    }


def test_ensure_quay_repository_makes_private_repository_public(monkeypatch):
    monkeypatch.setenv("QUAY_OAUTH_TOKEN", "token")
    private = Mock(status_code=200)
    private.json.return_value = {"is_public": False}
    changed = Mock(status_code=200)
    get = Mock(return_value=private)
    post = Mock(return_value=changed)
    monkeypatch.setattr(quay.requests, "get", get)
    monkeypatch.setattr(quay.requests, "post", post)

    quay.ensure_quay_repository(SAMTOOLS)

    post.assert_called_once()
    assert post.call_args.args[0].endswith("/samtools/changevisibility")
    assert post.call_args.kwargs["json"] == {"visibility": "public"}


def test_ensure_quay_repository_accepts_existing_public_repository(monkeypatch):
    monkeypatch.setenv("QUAY_OAUTH_TOKEN", "token")
    public = Mock(status_code=200)
    public.json.return_value = {"is_public": True}
    post = Mock()
    monkeypatch.setattr(quay.requests, "get", Mock(return_value=public))
    monkeypatch.setattr(quay.requests, "post", post)

    quay.ensure_quay_repository(SAMTOOLS)

    post.assert_not_called()


def test_ensure_quay_repository_rechecks_visibility_after_create_race(monkeypatch):
    monkeypatch.setenv("QUAY_OAUTH_TOKEN", "token")
    not_found = Mock(status_code=404)
    private = Mock(status_code=200)
    private.json.return_value = {"is_public": False}
    conflict = Mock(status_code=409)
    changed = Mock(status_code=200)
    get = Mock(side_effect=[not_found, private])
    post = Mock(side_effect=[conflict, changed])
    monkeypatch.setattr(quay.requests, "get", get)
    monkeypatch.setattr(quay.requests, "post", post)

    quay.ensure_quay_repository(SAMTOOLS)

    assert get.call_count == 2
    assert post.call_count == 2
    assert post.call_args.args[0].endswith("/samtools/changevisibility")


def test_ensure_quay_repository_warns_once_without_token(monkeypatch, caplog):
    monkeypatch.delenv("QUAY_OAUTH_TOKEN", raising=False)
    get = Mock()
    post = Mock()
    monkeypatch.setattr(quay.requests, "get", get)
    monkeypatch.setattr(quay.requests, "post", post)

    with caplog.at_level(logging.WARNING):
        quay.ensure_quay_repository(SAMTOOLS)
        quay.ensure_quay_repository(SAMTOOLS)

    get.assert_not_called()
    post.assert_not_called()
    assert caplog.text.count("cannot verify visibility") == 1


def test_reconcile_manifest_skips_visibility_check_when_manifest_is_current(
    monkeypatch,
):
    monkeypatch.setenv("QUAY_OAUTH_TOKEN", "token")
    canonical = "quay.io/biocontainers/samtools:1.20--0"
    record = MulledImageRecord(
        canonical,
        ContainerPlatform.LINUX_AMD64,
        f"{canonical}-amd64",
        "sha256:" + "a" * 64,
    )
    desired = {ContainerPlatform.LINUX_AMD64: "sha256:" + "a" * 64}
    get = Mock()
    monkeypatch.setattr(quay.requests, "get", get)
    monkeypatch.setattr(container_manifests, "inspect_manifest", lambda *_args: desired)
    monkeypatch.setattr(container_manifests, "_publish_manifest", Mock())

    assert container_manifests.reconcile_manifest(canonical, [record]) is False
    get.assert_not_called()


def test_reconcile_manifest_ensures_repository_public_before_publishing(monkeypatch):
    monkeypatch.setenv("QUAY_OAUTH_TOKEN", "token")
    canonical = "quay.io/biocontainers/samtools:1.20--0"
    record = MulledImageRecord(
        canonical,
        ContainerPlatform.LINUX_AMD64,
        f"{canonical}-amd64",
        "sha256:" + "a" * 64,
    )
    desired = {ContainerPlatform.LINUX_AMD64: "sha256:" + "a" * 64}
    events = []
    public = Mock(status_code=200)
    public.json.return_value = {"is_public": True}

    def get(*_args, **_kwargs):
        events.append("visibility-check")
        return public

    monkeypatch.setattr(quay.requests, "get", get)
    current = iter([None, desired])
    monkeypatch.setattr(
        container_manifests, "inspect_manifest", lambda *_args: next(current)
    )
    monkeypatch.setattr(
        container_manifests,
        "_publish_manifest",
        lambda *_args, **_kwargs: events.append("publish"),
    )

    assert container_manifests.reconcile_manifest(canonical, [record]) is True
    assert events == ["visibility-check", "publish"]
