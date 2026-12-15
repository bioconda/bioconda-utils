"""Build tool usage

These checks catch errors relating to the use of ``-
{{compiler('xx')}}`` and ``setuptools``.

"""

from pathlib import Path

from ..recipe import Recipe
from . import INFO, WARNING, LintCheck


class should_use_compilers(LintCheck):
    """The recipe requires a compiler directly

    Since version 3, ``conda-build`` uses a special syntax to require
    compilers for a given language matching the architecture for which
    a package is being build. Please use::

        requirements:
           build:
             - {{ compiler('language') }}

    Where language is one of ``c``, ``cxx``, ``fortran``, ``rust``, ``go`` or
    ``cgo``. You can specify multiple compilers if needed.

    There is no need to add ``libgfortran``, ``libgcc``, or
    ``toolchain`` to the dependencies as this will be handled by
    conda-build itself.

    """

    compilers = (
        "gcc",
        "llvm",
        "libgfortran",
        "libgcc",
        "go",
        "cgo",
        "toolchain",
        "rust",
    )

    def check_deps(self, deps: dict[str, list[str]], package_location: str) -> None:
        for compiler in self.compilers:
            for location in deps.get(compiler, []):
                self.message(section=location)


class compilers_must_be_in_build(LintCheck):
    """The recipe requests a compiler in a section other than build

    Please move the ``{{ compiler('language') }}`` line into the
    ``requirements: build:`` section.

    """

    def check_deps(self, deps: dict[str, list[str]], package_location: str) -> None:
        for dep, locations in deps.items():
            if dep.startswith("compiler_"):
                for location in locations:
                    if "run" in location or "host" in location:
                        self.message(section=location)


class compiler_needs_stdlib_c(LintCheck):
    """The recipe requests a compiler in the build section, but does not have stdlib.

    Please add the ``{{ stdlib('c') }}`` line to the
    ``requirements: build:`` section.
    """

    def check_deps(self, deps: dict[str, list[str]], package_location: str) -> None:
        compiler = False
        stdlib = False
        for dep, locations in deps.items():
            if dep.startswith("compiler_") and any(
                "build" in location for location in locations
            ):
                compiler = True
            if dep == "stdlib_c" and any("build" in location for location in locations):
                stdlib = True
        if compiler and not stdlib:
            self.message(section="requirements/build")


class uses_setuptools(LintCheck):
    """The recipe uses setuptools in run depends

    Most Python packages only need setuptools during installation. Check if the
    package really needs setuptools (e.g. because it uses pkg_resources
    (deprecated; slated for removal) or setuptools console scripts).

    """

    severity = INFO

    def check_recipe(self, recipe: Recipe) -> None:
        if "setuptools" in recipe.get_deps("run"):
            self.message()


class setup_py_install_args(LintCheck):
    """The recipe uses setuptools without required arguments

    Please use::

        $PYTHON setup.py install --single-version-externally-managed --record=record.txt

    The parameters are required to avoid ``setuptools`` trying (and
    failing) to install ``certifi`` when a package this recipe
    requires defines entrypoints in its ``setup.py``.

    """

    @staticmethod
    def _check_line(line: str) -> bool:
        """Check a line for a broken call to setup.py"""
        if "setup.py install" not in line:
            return True
        return "--single-version-externally-managed" in line

    def check_deps(self, deps: dict[str, list[str]], package_location: str) -> None:
        if "setuptools" not in deps:
            return  # no setuptools, no problem

        if not self._check_line(self.recipe.get("build/script", "")):
            self.message(section="build/script")

        build_sh: Path = self.recipe.dir / "build.sh"
        try:
            with open(build_sh) as buildsh:
                for num, line in enumerate(buildsh):
                    if not self._check_line(line):
                        self.message(path=build_sh, line=num)
        except FileNotFoundError:
            pass


class cython_must_be_in_host(LintCheck):
    """Cython should be in the host section

    Move cython to ``host``::

      requirements:
        host:
          - cython
    """

    def check_deps(self, deps: dict[str, list[str]], package_location: str) -> None:
        if "cython" in deps and any(
            "host" not in location for location in deps["cython"]
        ):
            self.message()


class cython_needs_compiler(LintCheck):
    """Cython generates C code, which will need to be compiled

    Add the compiler to the recipe::

      requirements:
        build:
          - {{ compiler('c') }}

    """

    severity = WARNING

    def check_deps(self, deps: dict[str, list[str]], package_location: str) -> None:
        if "cython" in deps and "compiler_c" not in deps and "compiler_cxx" not in deps:
            self.message()


class misplaced_ignore_run_exports(LintCheck):
    """Put ``ignore_run_exports`` in the ``build`` section

    Move the key out of ``requirements`` and into the ``build`` section
    of the same recipe or output. Conda-build reads this setting from
    ``build/ignore_run_exports``.
    """

    def check_recipe(self, recipe: Recipe) -> None:
        for path, requirements in recipe.get_all_section_occurrences(
            "requirements"
        ).items():
            if isinstance(requirements, dict) and "ignore_run_exports" in requirements:
                self.message(section=f"{path}/ignore_run_exports")


class missing_run_exports(LintCheck):
    """Recipe should have a run_exports statement for each package, ensuring correct pinning in downstream packages

    This ensures that the package is automatically pinned to a compatible version if
    it is used as a dependency in another recipe.
    This is a conservative strategy to avoid breakage. We came to the
    conclusion that it is better to require this little overhead instead
    of trying to fix things when they break later on.
    This holds for compiled packages (in particular those with shared
    libraries) but also for e.g. Python packages, as those might also
    introduce breaking changes in their APIs or command line interfaces.

    A ``run_exports:`` specification should be specified in the relevant
    ``build:`` section for all packages that are built. This means either:
    (i) in the main ``build`` section, if only one package is built from this
        recipe, or:
    (ii) in each outputs' ``build:`` section, if multiple ``outputs:`` are
        specified. In this case, the main recipe ``build:`` section does not
        refer to a package that is being built, but only to the recipe, so a
        ``run_exports:`` section for it does not make sense.

    We distinguish between four cases.

    **Case 1:** If the software follows semantic versioning (or it has at least a normal version string (like 1.2.3) and the actual strategy of the devs is unknown), add run_exports to the recipe like this::

      build:
        run_exports:
          - {{ pin_subpackage('myrecipe', max_pin="x") }}

    with ``myrecipe`` being the name of the recipe (you can also use the name variable).
    This will by default pin the package to ``>=1.2.0,<2.0.0`` where ``1.2.0`` is the
    version of the package at build time of the one depending on it and ``<2.0.0`` constrains
    it to be less than the next major (i.e. potentially not backward compatible) version.

    **Case 2:** If the software version starts with a 0 (e.g. ``0.3.2``) semantic versioning allows breaking changes in minor releases. Hence, you should use::

      build:
        run_exports:
          - {{ pin_subpackage('myrecipe', max_pin="x.x") }}

    **Case 3:** If the software has a normal versioning (like 1.2.3) but does reportedly not follow semantic versioning, please choose the ``max_pin`` argument such that it captures the potential next version that will introduce a breaking change.
    E.g. if you expect breaking changes to occur with the next minor release, choose ``max_pin="x.x"``, if they even can occur with the next patch release, choose ``max_pin="x.x.x"``.

    **Case 4:** If the software does have a non-standard versioning (e.g. calendar versioning like 20220602), we cannot really protect well against breakages. However, we can at least pin to the current version as a minimum and skip the max_pin constraint. This works by setting ``max_pin=None``.

    In the recipe depending on this one, one just needs to specify the package name
    and no version at all.

    Also check out the possible arguments of `pin_subpackage` here:
    https://docs.conda.io/projects/conda-build/en/stable/resources/define-metadata.html#export-runtime-requirements

    Since this strategy can lead to potentially more conflicts in dependency pinnings between tools,
    it is advisable to additionally set a common version of very frequently used packages for all
    builds. This happens by specifying the version via a separate pull request in the project wide build
    configuration file here:
    https://github.com/bioconda/bioconda-utils/blob/master/bioconda_utils/conda_build_config.yaml

    Finally, note that conda is unable to conduct such pinnings in case the dependency and the depending recipe
    are updated within the same pull request. Hence, the pull request adding the run_exports statement
    has to be merged before the one updating or creating the depending recipe is created.

    **Importantly** note that this shall not be used to pin compatible versions of other recipes in the current recipe.
    Rather, those other recipes have to get their own run_exports sections.
    Usually, there is no need to use ``pin_compatible``, just use ``pin_subpackage`` as shown above, and fix
    run_exports in upstream packages as well if needed.
    """

    def check_recipe(self, recipe: Recipe) -> None:
        build_sections = recipe.get_all_section_occurrences(
            section="build",
            outputs_exclusive=True,
            missing_as_empty=True,
        )
        for build in build_sections:
            if "run_exports" not in build_sections[build]:
                self.message()


class unnecessary_run_exports_in_main_build_section_with_multiple_outputs(LintCheck):
    """Recipe should not have a run_exports statement in main build section if it specifies multiple outputs.

    A ``run_exports:`` specification should be specified in the relevant
    ``build:`` section for all packages that are built. This means either:
    (i) in the main ``build`` section, if only one package is built from this
        recipe, or:
    (ii) in each outputs' ``build:`` section, if multiple ``outputs:`` are
        specified.

    This recipe specifies multiple ``outputs:``, so the main recipe ``build:``
    section does not refer to a package that is being built, but only to the
    recipe. Thus, a ``run_exports:`` section for it does not make sense.
    """

    def check_recipe(self, recipe):
        outputs = recipe.get("outputs", {})
        if outputs and "run_exports" in recipe.meta.get("build", {}):
            self.message()
