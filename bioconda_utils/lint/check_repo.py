"""Repository checks

These checks verify consistency with the repository (blacklisting,
other channels, existing versions).
"""

from pathlib import Path
from typing import Any, ClassVar

from bioconda_utils.build_failure import BuildFailureRecord

from ..conda.repodata import PackageQuery, RepoData
from ..recipe import Recipe
from . import LintCheck, Linter, LintMessage
from .check_completeness import missing_build_number


class in_other_channels(LintCheck):
    """A package of the same name already exists in another channel

    Bioconda and Conda-Forge occupy the same name space and have
    agreed not to add packages if a package of the same name is
    already present in the respective other channel.

    If this is a new package, pease choose a different name
    (e.g. append ``-bio``).

    If you are updating a package, please continue in the package's
    new home at conda-forge.

    """

    @classmethod
    def get_package_names_to_prefetch(cls, recipe: Recipe) -> tuple[str, ...]:
        return (recipe.name,)

    def check_recipe(self, recipe: Recipe) -> None:
        channels = RepoData().get_package_channels(PackageQuery(names=(recipe.name,)))
        if set(channels) - {"bioconda"}:
            self.message(section="package/name")


class build_number_needs_bump(LintCheck):
    """The recipe build number should be incremented

    A package with the same name and version and a build number at
    least as high as specified in the recipe already exists in the
    channel. Please increase the build number.

    Currently, bioconda-utils does not support specifying build numbers
    under outputs, so only a single global build number in the top-level
    build section is supported.

    """

    requires: ClassVar = [missing_build_number]

    @classmethod
    def get_package_names_to_prefetch(cls, recipe: Recipe) -> tuple[str, ...]:
        return (recipe.name,)

    def check_recipe(self, recipe: Recipe) -> None:
        bldnos = RepoData().get_build_numbers(
            PackageQuery(names=(recipe.name,), versions=(recipe.version,))
        )
        if bldnos and recipe.build_number <= max(bldnos):
            self.message("build/number", data=max(bldnos))

    def fix(self, _message: LintMessage, data: int) -> bool:
        self.recipe.reset_buildnumber(data + 1)
        return True


class build_number_needs_reset(LintCheck):
    """The recipe build number should be reset to 0

    No previous build of a package of this name and this version exists,
    the build number should therefore be 0.

    Currently, bioconda-utils does not support specifying build numbers
    under outputs, so only a single global build number in the top-level
    build section is supported.

    """

    requires: ClassVar = [missing_build_number]

    @classmethod
    def get_package_names_to_prefetch(cls, recipe: Recipe) -> tuple[str, ...]:
        return (recipe.name,)

    def check_recipe(self, recipe: Recipe) -> None:
        bldnos = RepoData().get_build_numbers(
            PackageQuery(names=(recipe.name,), versions=(recipe.version,))
        )
        if not bldnos and recipe.build_number > 0:
            self.message("build/number", data=0)

    def fix(self, _message: LintMessage, data: int) -> bool:
        self.recipe.reset_buildnumber(data)
        return True


class recipe_is_blacklisted(LintCheck):
    """The recipe is currently blacklisted and will not be built.

    If you are intending to repair this recipe, remove it from
    the build fail blacklist.
    """

    def __init__(self, linter: Linter) -> None:
        super().__init__(linter)
        self.skiplist = linter.get_skiplist()
        self.blacklists: list[Path] = linter.config.blacklists

    def check_recipe(self, recipe: Recipe) -> None:
        if self.skiplist.is_skiplisted(recipe):
            self.message(section="package/name", data=True)

    def fix(self, _message: LintMessage, _data: Any) -> bool:
        failure_record = BuildFailureRecord(self.recipe)
        if failure_record.exists() and failure_record.skiplist:
            failure_record.remove()
        for blacklist in self.blacklists:
            data = blacklist.read_text().splitlines(keepends=True)
            for num, line in enumerate(data):
                if self.recipe.name in line:
                    break
            else:
                continue
            del data[num]
            blacklist.write_text("".join(data))
            break
        else:
            return False
        return True
