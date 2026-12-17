"""Quay.io repository API helpers used during manifest publication."""

from __future__ import annotations

import logging
import os
from typing import NamedTuple, Self

import backoff
import requests

from .._types import QuayUploadTarget

logger = logging.getLogger(__name__)

QUAY_API_URL = "https://quay.io/api/v1/repository"


class QuayRepository(NamedTuple):
    namespace: QuayUploadTarget
    name: str

    @classmethod
    def from_image_ref(cls, canonical_ref: str) -> Self:
        repository, separator, _tag = canonical_ref.rpartition(":")
        if not separator:
            raise ValueError(f"Expected tagged image ref: {canonical_ref}")
        parts = repository.split("/")
        if len(parts) != 3 or parts[0] != "quay.io" or not parts[1] or not parts[2]:
            raise ValueError(
                f"Expected quay.io namespace/repository ref: {canonical_ref}"
            )
        return cls(namespace=QuayUploadTarget(parts[1]), name=parts[2])

    @property
    def api_url(self) -> str:
        return f"{QUAY_API_URL}/{self.namespace}/{self.name}"


# Repositories this process has already checked, created, or warned about
# during Quay visibility enforcement.
_checked_quay_repositories: set[QuayRepository] = set()


def _give_up_quay_retry(exc: Exception) -> bool:
    """Return whether backoff should stop retrying a Quay API failure.

    Retry transient network failures and HTTP 408/429/5xx responses; surface
    permanent client errors such as bad credentials or invalid URLs immediately.
    """
    if isinstance(exc, requests.HTTPError):
        if exc.response is None:
            return False
        status = exc.response.status_code
        return not (status in (408, 429) or status >= 500)
    return not isinstance(exc, (requests.ConnectionError, requests.Timeout))


@backoff.on_exception(
    backoff.expo,
    requests.RequestException,
    max_tries=5,
    max_time=60,
    giveup=_give_up_quay_retry,
)
def ensure_quay_repository(repository: QuayRepository) -> None:
    """Ensure a Quay repository exists and is public before publishing."""
    if repository in _checked_quay_repositories:
        return
    token = os.environ.get("QUAY_OAUTH_TOKEN")
    if not token:
        logger.warning(
            "QUAY_OAUTH_TOKEN is not set; cannot verify visibility for %s/%s. "
            "If the repository does not exist, it may remain private.",
            repository.namespace,
            repository.name,
        )
        _checked_quay_repositories.add(repository)
        return
    headers = {"Authorization": f"Bearer {token}"}
    url = repository.api_url

    def make_public() -> None:
        logger.warning(
            "Repository %s/%s is private; changing visibility to public",
            repository.namespace,
            repository.name,
        )
        response = requests.post(
            f"{url}/changevisibility",
            headers=headers,
            json={"visibility": "public"},
            timeout=30,
        )
        response.raise_for_status()

    response = requests.get(
        url,
        headers=headers,
        params={"includeTags": "false"},
        timeout=30,
    )
    if response.status_code == 404:
        response = requests.post(
            QUAY_API_URL,
            headers=headers,
            json={
                "repository": repository.name,
                "namespace": repository.namespace,
                "description": "",
                "visibility": "public",
            },
            timeout=30,
        )
        if response.status_code == 409:
            response = requests.get(
                url,
                headers=headers,
                params={"includeTags": "false"},
                timeout=30,
            )
            if response.status_code == 200:
                if response.json().get("is_public") is False:
                    make_public()
            else:
                response.raise_for_status()
        elif response.status_code not in (200, 201):
            response.raise_for_status()
    elif response.status_code == 200:
        if response.json().get("is_public") is False:
            make_public()
    else:
        response.raise_for_status()
    _checked_quay_repositories.add(repository)
