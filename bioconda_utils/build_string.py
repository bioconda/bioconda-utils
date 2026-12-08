"""Parse and validate conda build strings used by mulled image manifests.

Mulled images are tagged with the package version and full conda build string,
for example ``samtools:1.24--h9dcdb79_1``.  The shared multi-arch tag drops
the hash and keeps only the platform-independent variant prefix, for example
``samtools:1.24`` or ``htseq:2.1.2--py310``.

That grouping is only safe when the build string follows conda-build's usual
``<variant_prefix>h<7 hex>_<build_number>`` form.  A custom string such as
``2_linux_64``, ``nompi_h1234567``, or a legacy bare build number has no
unambiguous place to split variant from build number, so it is rejected.
"""

from __future__ import annotations

import re


class UnsupportedBuildString(ValueError):
    """Raised when a build string is not in the standard parseable form."""


#: Standard build-string form enforced for recipes and published images.
#:
#: Conda build strings may contain letters, digits, underscores, and dots.  A
#: variant prefix is optional, and the trailing ``h<7 hex>_<build_number>`` is
#: mandatory.
STANDARD_BUILD_STRING_RE = re.compile(
    r"^(?P<variant>[A-Za-z0-9_.]*?)h[0-9a-f]{7}_(?P<build_number>\d+)$"
)


def parse_standard_build_string(build_string: str) -> tuple[str, int]:
    """Return ``(variant_prefix, build_number)`` for a standard build string.

    Raises:
      UnsupportedBuildString: If the string is not in the standard
        ``<variant_prefix>h<7 hex>_<build_number>`` form.
    """
    match = STANDARD_BUILD_STRING_RE.fullmatch(build_string)
    if match is None:
        raise UnsupportedBuildString(
            f"Unsupported build string {build_string!r}: expected "
            "an optional variant prefix followed by h<7 hex>_<build number>"
        )
    return match.group("variant") or "", int(match.group("build_number"))


def is_standard_build_string(build_string: str) -> bool:
    """Return whether *build_string* uses the standard form."""
    try:
        parse_standard_build_string(build_string)
    except UnsupportedBuildString:
        return False
    return True
