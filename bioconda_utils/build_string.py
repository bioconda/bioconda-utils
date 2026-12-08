"""Parse and validate conda build strings used by mulled image manifests.

Mulled images are tagged with the package version and full conda build string,
for example ``samtools:1.24--h9dcdb79_1``.  The shared multi-arch tag drops
the hash and keeps only the platform-independent variant prefix, for example
``samtools:1.24`` or ``htseq:2.1.2--py310``.

That grouping is only safe when the build string follows conda-build's usual
``<variant_prefix>h<7 hex>_<build_number>`` form.  A custom string such as
``2_linux_64`` or ``nompi_h1234567`` has no unambiguous place to split variant
from build number, so it must not silently become a version-only tag.
"""

from __future__ import annotations

import re


class UnsupportedBuildString(ValueError):
    """Raised when a build string cannot be used for manifest grouping."""


#: Legacy-compatible parser used to derive shared multi-arch tags.
#:
#: This accepts the historical bare numeric build string (``0``) as well as
#: the standard hash form.  It is intentionally less strict than
#: :data:`STANDARD_BUILD_STRING_RE` so that old records can still be
#: reconciled by their exact build tags.
LEGACY_BUILD_STRING_RE = re.compile(
    r"^(?:(?P<variant>.*?)h[0-9a-f]{7})?_?(?P<build_number>\d+)$"
)

#: Strict form recommended for new recipes and enforced by the lint check.
#:
#: Conda build strings may contain letters, digits, underscores, and dots.  A
#: variant prefix is optional, and the trailing ``_<build_number>`` is
#: mandatory.  The runtime parser still accepts legacy bare numeric strings for
#: compatibility with existing packages.
STANDARD_BUILD_STRING_RE = re.compile(
    r"^(?P<variant>[A-Za-z0-9_.]*?)h[0-9a-f]{7}_(?P<build_number>\d+)$"
)


def parse_build_string(
    build_string: str, *, require_hash: bool = False
) -> tuple[str, int]:
    """Return ``(variant_prefix, build_number)`` for *build_string*.

    Args:
      build_string: The final conda build string, without name or version.
      require_hash: Require the standard ``h<7 hex>_<number>`` form instead of
        also accepting legacy bare numeric build strings.

    Raises:
      UnsupportedBuildString: If the string cannot be parsed safely.
    """
    pattern = STANDARD_BUILD_STRING_RE if require_hash else LEGACY_BUILD_STRING_RE
    match = pattern.fullmatch(build_string)
    if match is None:
        expected = (
            "variant prefix followed by h<7 hex>_<build number>"
            if require_hash
            else "an optional variant prefix followed by h<7 hex>_<build number>"
        )
        raise UnsupportedBuildString(
            f"Unsupported build string {build_string!r}: expected {expected}"
        )
    return match.group("variant") or "", int(match.group("build_number"))


def is_standard_build_string(build_string: str) -> bool:
    """Return whether *build_string* uses the strict standard form."""
    try:
        parse_build_string(build_string, require_hash=True)
    except UnsupportedBuildString:
        return False
    return True
