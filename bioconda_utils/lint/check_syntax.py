"""Syntax checks

These checks verify syntax (schema), in particular for the ``extra``
section that is otherwise free-form.

"""

import re
from typing import Any, ClassVar

from bioconda_utils._types import ALL_PACKAGE_SUBDIRS

from ..recipe import Recipe
from . import LintCheck, LintMessage


class version_constraints_missing_whitespace(LintCheck):
    """Packages and their version constraints must be space separated

    Example::

        host:
            python >=3

    """

    def check_recipe(self, recipe: Recipe) -> None:
        check_paths = []
        for section in ("build", "run", "host"):
            check_paths.append(f"requirements/{section}")

        constraints = re.compile("(.*?)([!~<=>].*)")
        for path in check_paths:
            for n, spec in enumerate(recipe.get(path, [])):
                has_constraints = constraints.search(spec)
                if has_constraints:
                    space_separated = has_constraints[1].endswith(" ")
                    if not space_separated:
                        self.message(section=f"{path}/{n}", data=True)

    def fix(self, _message: LintMessage, _data: Any) -> bool:
        check_paths = []
        for section in ("build", "run", "host"):
            check_paths.append(f"requirements/{section}")

        constraints = re.compile("(.*?)([!~<=>].*)")
        for path in check_paths:
            for spec in self.recipe.get(path, []):
                has_constraints = constraints.search(spec)
                if has_constraints:
                    space_separated = has_constraints[1].endswith(" ")
                    if not space_separated:
                        dep, ver = has_constraints.groups()
                        self.recipe.replace(spec, f"{dep} {ver}", within="requirements")
        return True


class invalid_version_operator(LintCheck):
    """Version constraints must place ``=`` after ``>`` or ``<``.

    Use ``>=`` and ``<=`` for inclusive comparisons.
    """

    def check_recipe(self, recipe: Recipe) -> None:
        package = re.compile(r"^[^\s<>=!~\[(]+\s*")
        invalid_operator = re.compile(r"(?:^|[,|(])\s*=(?:<|>)")
        version_field = re.compile(r"""(?:^|,)\s*version\s*=\s*(?:'([^']*)'|"([^"]*)"|([^,]+))""")
        for section in ("build", "host", "run", "run_constrained"):
            for path, specs in recipe.get_all_section_occurrences(f"requirements/{section}").items():
                if not isinstance(specs, list):
                    continue
                for index, spec in enumerate(specs):
                    if not isinstance(spec, str):
                        continue
                    constraint = package.sub("", spec, count=1)
                    if constraint.startswith("["):
                        field = version_field.search(constraint[1:].removesuffix("]"))
                        constraint = next((value for value in field.groups() if value is not None), "") if field else ""
                    if invalid_operator.search(constraint):
                        self.message(section=f"{path}/{index}")


class extra_identifiers_not_list(LintCheck):
    """The extra/identifiers section must be a list

    Example::

        extra:
           identifiers:
              - doi:123

    """

    def check_recipe(self, recipe: Recipe) -> None:
        identifiers_sections = recipe.get_all_section_occurrences("extra/identifiers")
        for identifiers in identifiers_sections:
            if not isinstance(identifiers_sections[identifiers], list):
                self.message(section=identifiers)


class extra_identifiers_not_string(LintCheck):
    """Each item in the extra/identifiers section must be a string

    Example::

        extra:
           identifiers:
              - doi:123

    Note that there is no space around the colon

    """

    requires: ClassVar = [extra_identifiers_not_list]

    def check_recipe(self, recipe: Recipe) -> None:
        identifiers_sections = recipe.get_all_section_occurrences("extra/identifiers")
        for identifiers in identifiers_sections:
            for n, identifier in enumerate(identifiers_sections[identifiers]):
                if not isinstance(identifier, str):
                    self.message(section=f"{identifiers}/{n}")


class extra_identifiers_missing_colon(LintCheck):
    """Each item in the extra/identifiers section must be of form ``type:value``

    Example::

        extra:
           identifiers:
              - doi:123

    """

    requires: ClassVar = [extra_identifiers_not_string]

    def check_recipe(self, recipe: Recipe) -> None:
        identifiers_sections = recipe.get_all_section_occurrences("extra/identifiers")
        for identifiers in identifiers_sections:
            for n, identifier in enumerate(identifiers_sections[identifiers]):
                if ":" not in identifier:
                    self.message(section=f"{identifiers}/{n}")


class extra_skip_lints_not_list(LintCheck):
    """The extra/skip-lints section must contain a list

    Example::

        extra:
           skip-lints:
              - should_use_compilers

    """

    def check_recipe(self, recipe: Recipe) -> None:
        identifiers_sections = recipe.get_all_section_occurrences("extra/skip-lints")
        for identifiers in identifiers_sections:
            if not isinstance(identifiers_sections[identifiers], list):
                self.message(section=identifiers)


class extra_additional_platforms_not_list(LintCheck):
    """The extra/additional-platforms section must contain a list

    Example::

        extra:
           additional-platforms:
              - linux-aarch64
              - osx-arm64

    """

    def check_recipe(self, recipe: Recipe) -> None:
        sections = recipe.get_all_section_occurrences("extra/additional-platforms")
        for section in sections:
            if not isinstance(sections[section], list):
                self.message(section=section)


class extra_additional_platforms_invalid(LintCheck):
    """Each item in extra/additional-platforms must be a valid package subdir

    Valid package subdirs are defined by ``ALL_PACKAGE_SUBDIRS``.

    Example::

        extra:
           additional-platforms:
              - linux-aarch64
              - osx-arm64

    """

    requires: ClassVar = [extra_additional_platforms_not_list]

    def check_recipe(self, recipe: Recipe) -> None:
        valid_subdirs = set(ALL_PACKAGE_SUBDIRS)
        sections = recipe.get_all_section_occurrences("extra/additional-platforms")
        for section in sections:
            for n, platform in enumerate(sections[section]):
                if platform not in valid_subdirs:
                    self.message(section=f"{section}/{n}")
