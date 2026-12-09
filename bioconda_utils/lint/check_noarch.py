"""Use of ``noarch`` and ``skip``

When to use ``noarch`` and when to use ``skip`` or pin the interpreter
is non-intuitive and idiosynractic due to ``conda`` legacy
behavior. These checks aim at getting the right settings.

"""

import re
from typing import Any, ClassVar

from ..recipe import Recipe
from . import LintCheck, LintMessage

# Noarch or not checks:
#
# - Python packages that use no compiler should be
#   a) Marked ``noarch: python``
#   b) Not use ``skip: True  # [...]`` except for osx/linux,
#      but use ``- python [<>]3``
# - Python packages that use a compiler should be
#   a) NOT marked ``noarch: python``
#   b) Not use ``- python [<>]3``,
#      but use ``skip: True  # [py[23]k]``


class should_be_noarch_python(LintCheck):
    """The recipe should be build as ``noarch``

    Please add::

        build:
          noarch: python

    Python packages that don't require a compiler to build are
    normally architecture independent and go into the ``noarch``
    subset of packages.

    """

    def check_deps(self, deps: dict[str, list[str]], package_location: str) -> None:
        build_section = f"{package_location}build"
        if "python" not in deps:
            return  # not a python package
        if all("build" not in loc for loc in deps["python"]):
            return  # only uses python in run/host
        if any(dep.startswith("compiler_") for dep in deps):
            return  # not compiled
        if self.recipe.get(f"{build_section}/noarch", None) == "python":
            return  # already marked noarch: python
        self.message(section=build_section, data=build_section)

    def fix(self, _message: LintMessage, data: Any) -> bool:
        self.recipe.set(f"{data}/noarch", "python")
        return True


class should_be_noarch_generic(LintCheck):
    """The package should be built as ``noarch``

    Please add::

        build:
          noarch: generic

    to the top level for single-package recipes, or to the
    respective outputs, if multiple ``outputs:`` are specified.

    Packages that don't require a compiler to build are normally
    architecture independent and go into the ``noarch`` subset of
    packages.

    """

    requires: ClassVar = [should_be_noarch_python]

    def check_deps(self, deps: dict[str, list[str]], package_location: str) -> None:
        build_section = f"{package_location}build"
        if self.recipe.get(f"{build_section}/noarch", None):
            return  # already marked noarch
        if any(dep.startswith("compiler_") for dep in deps):
            return  # not compiled
        self.message(section=build_section, data=build_section)

    def fix(self, _message: LintMessage, data: Any) -> bool:
        self.recipe.set(f"{data}/noarch", "generic")
        return True


class should_not_be_noarch_compiler(LintCheck):
    """The recipe uses a compiler but is marked noarch

    Recipes using a compiler should not be marked noarch.

    Please remove the ``build: noarch:`` section.

    """

    def check_deps(self, deps: dict[str, list[str]], package_location: str) -> None:
        outputs = self.recipe.get("outputs", {})
        if outputs:
            # we have to do the lint per outputs: package
            for i in range(len(outputs)):
                noarch_section = f"outputs/{i}/build/noarch"
                if self.recipe.get(noarch_section, False) is False:
                    continue  # no noarch, or noarch=False
                # filter down to dependencies for this outputs: package
                output_deps = []
                for dep, locations in deps.items():
                    if any(f"outputs/{i}" in location for location in locations):
                        output_deps.append(dep)
                if not any(dep.startswith("compiler_") for dep in output_deps):
                    continue  # not compiled
                self.message(section=noarch_section)
        else:
            noarch_section = "build/noarch"
            if not any(dep.startswith("compiler_") for dep in deps):
                return  # not compiled
            if self.recipe.get(noarch_section, False) is False:
                return  # no noarch, or noarch=False
            self.message(section=noarch_section)


class should_not_be_noarch_skip(LintCheck):
    """The recipe uses ``skip: True`` but is marked noarch

    Recipes marked as ``noarch`` cannot use skip.

    """

    def check_recipe(self, recipe: Recipe) -> None:
        if self.recipe.get("build/noarch", False) is False:
            return  # no noarch, or noarch=False
        if self.recipe.get("build/skip", False) is False:
            return  # no skip or skip=False
        self.message(section="build/noarch")


class should_not_use_skip_python(LintCheck):
    """The recipe should be noarch and not use python based skipping

    Please use::

       requirements:
          build:
            - python >3  # or <3
          run:
            - python >3  # or <3

    The ``build: skip: True`` feature only works as expected for
    packages built specifically for each "platform" (i.e. Python
    version and OS). This package should be ``noarch`` and not use
    skips.

    """

    bad_skip_terms = ("py2k", "py3k", "python")

    def check_deps(self, deps: dict[str, list[str]], package_location: str) -> None:
        if "python" not in deps:
            return  # not a python package
        if any(dep.startswith("compiler_") for dep in deps):
            return  # not compiled
        if self.recipe.get("build/skip", None) is None:
            return  # no build: skip: section
        skip_line = self.recipe.get_raw("build/skip")
        if not any(term in skip_line for term in self.bad_skip_terms):
            return  # no offending skip terms
        self.message(section="build/skip")


class should_not_be_noarch_source(LintCheck):
    """The recipe uses per platform sources and cannot be noarch

    You are downloading different upstream sources for each
    platform. Remove the noarch section or use just one source for all
    platforms.
    """

    _pat = re.compile(r"# +\[.*\]")

    def check_source(self, source: dict[str, Any], section: str) -> None:
        if self.recipe.get("build/noarch", False) is False:
            return  # no noarch, or noarch=False
        # just search the entire source entry for a comment
        if self._pat.search(self.recipe.get_raw(f"{section}")):
            self.message(section)


class should_not_be_noarch_dependency_selector(LintCheck):
    """Dependencies in a noarch package cannot depend on build-time selectors.

    A selector is evaluated on the platform used to build the package. Remove
    the selector or remove noarch if the dependency differs across platforms.
    This check does not apply to dependencies used only for testing.
    """

    _selector = re.compile(r"\s+#\s*\[[^\[\]]+\]\s*$")

    def check_recipe(self, recipe: Recipe) -> None:
        for section, noarch in recipe.get_all_section_occurrences("build/noarch").items():
            if not noarch:
                continue
            root = section.removesuffix("build/noarch")
            for key in ("build", "host", "run", "run_constrained"):
                path = f"{root}requirements/{key}"
                if not recipe.get(path, None):
                    continue
                row, _, _, _ = recipe.get_raw_range(path)
                for index, line in enumerate(recipe.get_raw(path).splitlines(), row):
                    if line.strip() and not line.lstrip().startswith("#") and self._selector.search(line):
                        self.message(line=index)
