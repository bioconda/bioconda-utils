"""Completeness

Verify that the recipe is not missing anything essential.
"""

from typing import Any, ClassVar

from ..recipe import Recipe
from . import LintCheck


class missing_build_number(LintCheck):
    """The recipe is missing a build number

    Please add::

        build:
            number: 0

    Currently, bioconda-utils does not support specifying build numbers
    under outputs, so only a single global build number in the top-level
    build section is supported.

    """

    def check_recipe(self, recipe: Recipe) -> None:
        if not recipe.get("build/number", ""):
            self.message(section="build")


class conflicting_build_scripts(LintCheck):
    """A recipe cannot define both ``build/script`` and ``build.sh``.

    Keep a single build entry point: either the script in the recipe metadata
    or the build.sh file alongside meta.yaml.
    """

    def check_recipe(self, recipe: Recipe) -> None:
        if recipe.get("build/script", None) is not None and (recipe.dir / "build.sh").is_file():
            self.message(section="build/script")


class missing_home(LintCheck):
    """The recipe is missing an ``about/home`` entry with a homepage URL.

    If the recipe specifies just one package, please add::

        about:
            home: <URL to homepage>

    If the recipe specifies multiple `outputs:` packages, each needs to have
    an `about: summary:` defined. Each package can either inherit this from the
    global recipe (if it has this section!), or specify its own. For example,
    package `one` inherits and package `two` specifies its own::

        outputs:
            one:
                ...
            two:
                about:
                    home: <URL to other homepage>
        about:
            home: <URL to homepage>

    """

    """The recipe is missing a homepage URL

    Please add::

       about:
          home: <URL to homepage>

    """

    def check_recipe(self, recipe: Recipe) -> None:
        missing_section = recipe.check_for_missing_inherited_section("about/home")
        if missing_section:
            self.message(section=missing_section)


class missing_summary(LintCheck):
    """The recipe is missing an ``about/summary`` section.

    If the recipe specifies just one package, please add::

        about:
            summary: One line briefly describing package

    If the recipe specifies multiple `outputs:` packages, each needs to have
    an `about: summary:` defined. Each package can either inherit this from the
    global recipe (if it has this section!), or specify its own. For example,
    package `one` inherits and package `two` specifies its own::

        outputs:
            one:
                ...
            two:
                about:
                    summary: Another one-liner
        about:
            summary: Some one-liner

    """

    def check_recipe(self, recipe: Recipe) -> None:
        missing_section = recipe.check_for_missing_inherited_section("about/summary")
        if missing_section:
            self.message(section=missing_section)


class missing_license(LintCheck):
    """The recipe is missing an ``about/license`` section.

    If the recipe specifies just one package, please add::

        about:
            license: <name of license>

    If the recipe specifies multiple `outputs:` packages, each needs to have
    an `about: license:` defined. Each package can either inherit this from the
    global recipe (if it has this section!), or specify its own. For example,
    package `one` inherits and package `two` specifies its own::

        outputs:
            one:
                ...
            two:
            about:
                license: <name of license>
        about:
            license: <name of license>

    """

    def check_recipe(self, recipe: Recipe) -> None:
        missing_section = recipe.check_for_missing_inherited_section("about/license")
        if missing_section:
            self.message(section=missing_section)


class missing_tests(LintCheck):
    """The recipe is missing tests.

    Please add::

        test:
            commands:
               - some_command

    and/or::

        test:
            imports:
               - some_module

    and/or any file named ``run_test.py`, ``run_test.sh`` or
    ``run_test.pl`` executing tests.

    You can either add the test section on the top level of
    your meta.yaml file; or if you use an ``outputs:`` section
    to specify multiple outputs, add a test to each of your
    ``outputs:`` entries.
    """

    test_files: ClassVar = ["run_test.py", "run_test.sh", "run_test.pl"]

    def check_recipe(self, recipe: Recipe) -> None:
        if any((recipe.dir / f).exists() for f in self.test_files):
            return
        # if multiple `outputs:` are specified, we check that
        # all subpackages have `test:` specified, but ignore
        # top-level tests, as top-level package outputs will
        # become incompatible with multiple `outputs:` in the
        # future, see:
        # https://conda.org/learn/ceps/cep-0014/#outputs-section
        if recipe.get("outputs", ""):
            packages = recipe.get("outputs")
        else:
            packages = [
                recipe,
            ]
        # can't use the Recipe.get function, as we might have plain dicts
        # here; so we need to go one level of the resulting dicts at
        # a time and check that all of them have a test specified
        tests_specified = [
            t.get("commands", "") or t.get("imports", "")
            for t in [p.get("test", {}) for p in packages]
        ]
        if all(tests_specified):
            return
        for i in range(len(packages)):
            if not tests_specified[i]:
                if not isinstance(packages[i], Recipe) and packages[i].get(
                    f"outputs/{i}/test", ""
                ):
                    self.message(section=f"outputs/{i}/test")
                elif packages[i].get("test", ""):
                    self.message(section="test")
                else:
                    self.message()


class missing_hash(LintCheck):
    """The recipe is missing a checksum for a source file

    Please add::

       source:
         sha256: checksum-value

    """

    checksum_names = ("md5", "sha1", "sha256")

    def check_source(self, source: dict[str, Any], section: str) -> None:
        if not any(source.get(chk) for chk in self.checksum_names):
            self.message(section=section)
