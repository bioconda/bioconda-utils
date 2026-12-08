"""Checks for build strings that cannot be grouped into shared manifests."""

from __future__ import annotations

import re

from ..build_string import STANDARD_BUILD_STRING_RE
from ..recipe import Recipe
from . import WARNING, LintCheck

#: Jinja expressions that are part of a normal conda build string.
_PKG_HASH_RE = re.compile(r"\{\{\s*PKG_HASH\s*\}\}")
_PKG_BUILD_NUMBER_RE = re.compile(r"\{\{\s*(?:PKG_BUILDNUM|build|number)\s*\}\}")
_OTHER_JINJA_RE = re.compile(r"\{\{.*?\}\}")


def _normalize_build_string_template(raw: str) -> str | None:
    """Replace known Jinja expressions with placeholders for validation.

    Returns ``None`` when the template explicitly depends on the target
    platform.  Platform information belongs in the conda subdir, not in the
    build string.
    """
    raw = raw.strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in {"'", '"'}:
        raw = raw[1:-1]
    if "target_platform" in raw:
        return None
    raw = _PKG_HASH_RE.sub("1234567", raw)
    raw = _PKG_BUILD_NUMBER_RE.sub("0", raw)
    # Any remaining expression is an acceptable variant-prefix component, but
    # it must still be followed by the standard hash/build-number suffix.
    return _OTHER_JINJA_RE.sub("variant", raw)


class manifest_build_string(LintCheck):
    """The build string cannot be used for shared multi-arch manifests

    The shared manifest tag strips the build hash and keeps only the
    platform-independent variant prefix.  That requires a build string of the
    form::

        <variant_prefix>h<7 hex>_<build_number>

    Examples::

        h9dcdb79_1
        py310h8fb3dee_0
        r45h1234567_2

    Do not put the target platform, a literal label, or other custom text in
    the build string.  Use the standard hash and build number instead.  If you
    need to distinguish variants, encode the variant in the prefix (for
    example ``py310`` or ``cuda118``), not in arbitrary trailing text.
    """

    severity = WARNING

    def check_recipe(self, recipe: Recipe) -> None:
        for section_path in recipe.get_all_section_occurrences("build"):
            try:
                raw = recipe.get_raw(f"{section_path}/string")
            except KeyError:
                continue
            normalized = _normalize_build_string_template(raw)
            if normalized is None or not STANDARD_BUILD_STRING_RE.fullmatch(normalized):
                self.message(section=f"{section_path}/string")
