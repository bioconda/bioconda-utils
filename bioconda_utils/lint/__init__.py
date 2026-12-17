"""Recipe Linter

Writing additional checks
~~~~~~~~~~~~~~~~~~~~~~~~~

Lint checks are defined in the modules of :py:mod:`bioconda_utils.lint`
as subclasses of `LintCheck`. It might be easiest to have a look at those
modules and the already existing checks and go from there.

Briefly, each class becomes a check by:

- The class name becomes the name of the check in the documentation
  and when skipping lints. The convention is to use lower case
  separated by underscore.

- The docstring is used to describe the check on the command line,
  on Github when the check fails and in the documentation.

  The first line is considered a title or one line summary used where
  a brief description is needed. The remainder is a long desription
  and should include brief help on how to fix the detected issue.

- The class property ``severity`` defaults to ``ERROR`` but can be
  set to ``INFO`` or ``WARNING`` for informative checks that
  should not cause linting to fail.

- The class property ``requires`` may contain a list of other check
  classes that are required to have passed before this check is
  executed. Use this to avoid duplicate errors presented, or to
  ensure that asumptions made by your check are met by the recipe.

- Each class is instantiated once per linting run. Do slow preparation
  work in the constructor. E.g. the `recipe_is_blacklisted` check
  loads and parses the blacklist here.

- As each recipe is linted, your check will get called on three
  functions: `check_recipe <LintCheck.check_recipe>`, `check_deps
  <LintCheck.check_deps>` and `check_source <LintCheck.check_source>`.

  The first is simply passed the `Recipe` object, which you can use to
  inspect the recipe in question. The latter two are for convenience
  and performance. The ``check_deps`` call receives a mapping of
  all dependencies mentioned in the recipe to a list of locations
  in which the dependency occurred. E.g.::

    {'setuptools': ['requirements/run',
                    'outputs/0/requirements/run']}

  The ``check_sources`` is called for each source listed in the
  recipe, whether ``source:`` is a dict or a source, eliminating the
  need to repeat handling of these two cases in each check. The value
  ``source`` passed is a dictionary of the source, the value
  ``section`` a path to the source section.

- When a check encounters an issue, it should use ``self.message()`` to
  record the issue. The message is commonly modified with a path in
  the meta data to point to the part of the ``meta.yaml`` that lead to
  the error. This will be used to position annotations on github.

  If a check never calls ``self.message()``, it is assumed to have
  passed (=no errors generated).

  You can also provide an alternate file path (``path``) and/or
  specify the line number directly (``line``).



Module Autodocs
~~~~~~~~~~~~~~~

.. rubric:: Environment Variables

.. envvar:: LINT_SKIP

   If set, will be parsed instead of the most recent commit. To skip
   checks for specific recipes, add strings of the following form::

       [lint skip <check_name> for <recipe_name>]


.. autosummary::
   :toctree:

   check_build_help
   check_build_string
   check_completeness
   check_deprecation
   check_noarch
   check_policy
   check_repo
   check_syntax

"""

from __future__ import annotations

import abc
import importlib
import inspect
import logging
import os
import pkgutil
import re
from collections import defaultdict
from collections.abc import Iterable
from enum import IntEnum
from pathlib import Path
from typing import Any, ClassVar, NamedTuple, Protocol, cast, runtime_checkable

import networkx as nx
import yaml
from conda_smithy.lint_recipe import lintify_meta_yaml
from jsonschema.exceptions import ValidationError

from bioconda_utils._types import BuildSystem, Config, RecipePath
from bioconda_utils.skiplist import Skiplist

from .. import recipe as _recipe
from ..support.logsetup import progress_display
from ..support.subproc import run

logger = logging.getLogger(__name__)


class Severity(IntEnum):
    """Severities for lint checks"""

    #: Checks of this severity are purely informational
    INFO = 10

    #: Checks of this severity indicate possible problems
    WARNING = 20

    #: Checks of this severity must be fixed and will fail a recipe.
    ERROR = 30


INFO = Severity.INFO
WARNING = Severity.WARNING
ERROR = Severity.ERROR


@runtime_checkable
class LintMessage(Protocol):
    """Message issued by LintChecks"""

    def get_report_message(self) -> str: ...

    def get_severity(self) -> Severity: ...

    def get_table_row(self) -> tuple[str, str, str, str]:
        """Return (severity, location, check, title) for tabular display."""
        ...


class CondaLintMessage(NamedTuple):
    """Message issued by LintChecks for conda build recipes"""

    #: The recipe this message refers to
    recipe: _recipe.Recipe

    #: The check issuing the message
    check: type[LintCheck]

    #: Path of the file in which the problem was found. Always identifies the
    #: offending recipe, since a single lint run covers many recipes at once.
    path: Path

    #: The severity of the message
    severity: Severity = ERROR

    #: Message title to be presented to user
    title: str = ""

    #: Message body to be presented to user
    body: str = ""

    #: Line at which problem begins
    start_line: int = 0

    #: Line at which problem ends
    end_line: int = 0

    #: Whether the problem can be auto fixed
    canfix: bool = False

    def get_report_message(self) -> str:
        return (
            f"{self.severity.name}: {self.path.as_posix()}:{self.end_line}: "
            f"{self.check}: {self.title}"
        )

    def get_severity(self) -> Severity:
        return self.severity

    def get_table_row(self) -> tuple[str, str, str, str]:
        return (
            self.severity.name,
            f"{self.path}:{self.end_line}",
            str(self.check),
            self.title,
        )


class RattlerLintMessage(NamedTuple):
    """Message issued by LintChecks for rattler build recipes"""

    #: The recipe this message refers to
    recipe: RecipePath

    lint_or_hint: str

    #: The severity of the message
    severity: Severity = ERROR

    def get_report_message(self) -> str:
        return f"{self.severity.name}: {self.recipe}/recipe.yaml: {self.lint_or_hint}"

    def get_severity(self) -> Severity:
        return self.severity

    def get_table_row(self) -> tuple[str, str, str, str]:
        return (
            self.severity.name,
            f"{self.recipe}/recipe.yaml",
            "rattler_build",
            self.lint_or_hint,
        )


class LintCheckMeta(abc.ABCMeta):
    """Meta class for lint checks

    Handles registry
    """

    def __str__(cls) -> str:
        return cls.__name__


_checks_loaded = False


def get_checks() -> list[type[LintCheck]]:
    """Loads and returns the available lint checks"""
    global _checks_loaded
    if not _checks_loaded:
        for _loader, name, _ispkg in pkgutil.iter_modules(__path__):
            if name.startswith("check_"):
                importlib.import_module(__name__ + "." + name)
        _checks_loaded = True
    return LintCheck.registry


class LintCheck(metaclass=LintCheckMeta):
    """Base class for lint checks"""

    registry: ClassVar[list[type[LintCheck]]] = []

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if not inspect.isabstract(cls):
            LintCheck.registry.append(cls)

    #: Severity of this check. Only ERROR causes a lint failure.
    severity: Severity = ERROR

    #: Checks that must have passed for this check to be executed.
    requires: ClassVar[list[type[LintCheck]]] = []

    @classmethod
    def get_package_names_to_prefetch(cls, recipe: _recipe.Recipe) -> Iterable[str]:
        """Package names this check will query, for batched metadata prefetch."""
        return ()

    def __init__(self, _linter: Linter) -> None:
        #: Messages collected running tests
        self.messages: list[LintMessage] = []
        #: Recipe currently being checked
        self._recipe: _recipe.Recipe | None = None
        #: Whether we are supposed to fix
        self.try_fix: bool = False

    @property
    def recipe(self) -> _recipe.Recipe:
        """Recipe currently being checked."""
        if self._recipe is None:
            raise RuntimeError("LintCheck.recipe accessed before a recipe was loaded")
        return self._recipe

    @recipe.setter
    def recipe(self, recipe: _recipe.Recipe) -> None:
        self._recipe = recipe

    def __str__(self) -> str:
        return self.__class__.__name__

    def run(self, recipe: _recipe.Recipe, fix: bool = False) -> list[LintMessage]:
        """Run the check on a recipe. Called by Linter

        Args:
          recipe: The recipe to be linted
          fix: Whether to attempt to fix the recipe
        """
        self.messages: list[LintMessage] = []
        self.recipe: _recipe.Recipe = recipe
        self.try_fix = fix

        # Run general checks
        self.check_recipe(recipe)

        # Run per source checks
        source = recipe.get("source", None)
        if isinstance(source, dict):
            self.check_source(cast(dict[str, Any], source), "source")
        elif isinstance(source, list):
            for num, src in enumerate(source):
                if isinstance(src, dict):
                    self.check_source(cast(dict[str, Any], src), f"source/{num}")

        # Run depends checks, per outputs: package if necessary
        outputs = recipe.get("outputs", {})
        deps = recipe.get_deps_dict()
        if outputs:
            for i in range(len(outputs)):
                output_location = f"outputs/{i}/"
                # filter down to dependencies for this outputs: package
                output_deps = {}
                for dep in deps:
                    if any(output_location in d for d in deps[dep]):
                        output_deps[dep] = deps[dep]
                self.check_deps(output_deps, output_location)
        else:
            self.check_deps(deps, "")

        return self.messages

    def check_recipe(self, recipe: _recipe.Recipe) -> None:
        """Execute check on recipe

        Override this method in subclasses, using ``self.message()``
        to issue `LintMessage` as failures are encountered.

        Args:
          recipe: The recipe under test.
        """

    def check_source(self, source: dict[str, Any], section: str) -> None:
        """Execute check on each source

        Args:
          source: Dictionary containing the source section
          section: Path to the section. Can be ``source`` or
                   ``source/0`` (1,2,3...).
        """

    def check_deps(self, deps: dict[str, list[str]], package_location: str) -> None:
        """Execute check on recipe dependencies

        Example format for **deps**::

            {
              'setuptools': ['requirements/run',
                             'outputs/0/requirements/run/1'],
              'compiler_cxx': ['requirements/build/0']
            }

        You can use the values in the list directly as ``section``
        parameter to ``self.message()``.

        Args:
          deps: Dictionary mapping requirements occurring in the recipe
                to their locations within the recipe.
          package_location: Path to the main location for the build and
                            requirements sections. Empty string for the top
                            level in single-package recipes, something like
                            ``outputs/0/`` for recipes with packages specified
                            in an outputs section.

        """

    def fix(self, _message: LintMessage, _data: Any, /) -> bool:
        """Attempt to fix the problem"""
        return False

    def message(
        self,
        section: str | None = None,
        path: Path | None = None,
        line: int | None = None,
        data: Any = None,
    ) -> None:
        """Add a message to the lint results

        Also calls `fix` if we are supposed to be fixing.

        Args:
          section: If specified, a lint location within the recipe
                   meta.yaml pointing to this section/subsection will
                   be added to the message
          path: If specified, the message applies to this file rather than
                 to the recipe's meta.yaml. Must be a path that identifies the
                 offending recipe (e.g. ``self.recipe.dir / "build.sh"``) so the
                 report stays unambiguous when many recipes are linted at once.
          line: If specified, sets the line number for the message directly
          data: Data to be passed to `fix`. If check can fix, set this to
                something other than None.
        """
        message = self.make_conda_message(
            self.recipe, section, path, line, data is not None
        )
        if data is not None and self.try_fix and self.fix(message, data):
            return
        self.messages.append(message)

    @classmethod
    def make_conda_message(
        cls,
        recipe: _recipe.Recipe,
        section: str | None = None,
        path: Path | None = None,
        line: int | None = None,
        canfix: bool = False,
    ) -> LintMessage:
        """Create a LintMessage

        Args:
          section: If specified, a lint location within the recipe
                   meta.yaml pointing to this section/subsection will
                   be added to the message. Not implemented for rattler recipes
          path: If specified, the message applies to this file rather than
                 to the recipe's meta.yaml. Should identify the offending
                 recipe. Not implemented for rattler recipes
          line: If specified, sets the line number for the message directly
        """
        doc = inspect.getdoc(cls) or ""
        doc = doc.replace("::", ":").replace("``", "`")
        title, _, body = doc.partition("\n")

        if section:
            try:
                sl, _sc, el, ec = recipe.get_raw_range(section)
            except KeyError:
                sl, _sc, el, ec = 1, 1, 1, 1
            if ec == 0:
                el = el - 1
            start_line = sl
            end_line = el
        else:
            start_line = end_line = line or 0

        return CondaLintMessage(
            recipe=recipe,
            check=cls,
            path=recipe.path if path is None else path,
            severity=cls.severity,
            title=title.strip(),
            body=body,
            start_line=start_line,
            end_line=end_line,
            canfix=canfix,
        )


class linter_failure(LintCheck):
    """An unexpected exception was raised during linting

    Please file an issue at the bioconda-utils repo
    """


class duplicate_key_in_meta_yaml(LintCheck):
    """The recipe meta.yaml contains a duplicate key

    This is invalid YAML, as it's unclear what the structure should
    become. Please merge the two offending sections
    """


class missing_version_or_name(LintCheck):
    """The recipe is missing name and/or version

    Please make sure the recipe has at least::

      package:
        name: package_name
        version: 0.12.34
    """


class empty_meta_yaml(LintCheck):
    """The recipe has an empty meta.yaml!?

    Please check if you forgot to commit its contents.
    """


class missing_build(LintCheck):
    """The recipe is missing a build section.

    Please add::

      build:
        number: 0
    """


class unknown_selector(LintCheck):
    """The recipe failed to parse due to selector lines

    Please request help from @bioconda/core.
    """


class missing_meta_yaml(LintCheck):
    """The recipe is missing a meta.yaml file

    Most commonly, this is because the file was accidentally
    named ``meta.yml``. If so, rename it to ``meta.yaml``.
    """


class conda_render_failure(LintCheck):
    """The recipe was not understood by conda-build

    Please request help from @bioconda/core.
    """


class jinja_render_failure(LintCheck):
    """The recipe could not be rendered by Jinja2

    Check if you are missing quotes or curly braces in Jinja2 template
    expressions. (The parts with ``{{ something }}`` or ``{% set
    var="value" %}``).
    """


class unknown_check(LintCheck):
    """Something went wrong inside the linter

    Please request help from @bioconda/core
    """


#: Maps `_recipe.RecipeError` to `LintCheck`
recipe_error_to_lint_check: dict[type, type[LintCheck]] = {
    _recipe.DuplicateKey: duplicate_key_in_meta_yaml,
    _recipe.MissingKey: missing_version_or_name,
    _recipe.EmptyRecipe: empty_meta_yaml,
    _recipe.MissingBuild: missing_build,
    _recipe.HasSelector: unknown_selector,
    _recipe.MissingMetaYaml: missing_meta_yaml,
    _recipe.CondaRenderFailure: conda_render_failure,
    _recipe.RenderFailure: jinja_render_failure,
}


class Linter:
    """Lint executor

    Arguments:
      config: Configuration as provided by `config.load_config()`.
      recipe_folder: Folder which recipes are located.
      exclude: List of function names in ``registry`` to skip globally.
               When running on CI, this will be merged with anything
               else detected from the commit message or LINT_SKIP
               environment variable using the special string "[skip
               lint <function name> for <recipe name>]". While those
               other mechanisms define skipping on a recipe-specific
               basis, this argument can be used to skip tests for all
               recipes. Use sparingly.
      nocatch: Don't catch exceptions in lint checks and turn them into
               linter_error lint messages. Used by tests.
    """

    def __init__(
        self,
        config: Config,
        recipe_folder: Path,
        exclude: list[str] | None = None,
        nocatch: bool = False,
    ) -> None:
        self.config = config
        self.recipe_folder: Path = recipe_folder
        self.skip = self.load_skips()
        self.exclude = exclude or []
        self.nocatch = nocatch
        self._messages: list[LintMessage] = []

        checks = get_checks()
        registered_checks = set(checks)
        dag = nx.DiGraph()
        dag.add_nodes_from(str(check) for check in checks)
        for check in checks:
            for dependency in check.requires:
                if dependency not in registered_checks:
                    raise ValueError(
                        f"Unregistered lint dependency {dependency!r} required by {check}"
                    )
                dag.add_edge(str(check), str(dependency))
        self.checks_dag = dag

    def order_and_load_checks(self) -> None:
        try:
            self.checks_ordered = reversed(list(nx.topological_sort(self.checks_dag)))
        except nx.NetworkXUnfeasible:
            raise RuntimeError("Cycle in LintCheck requirements!")
        self.check_instances = {str(check): check(self) for check in get_checks()}

    def get_skiplist(self) -> Skiplist:
        """Loads the skiplist as per linter configuration"""
        return Skiplist(self.config, self.recipe_folder)

    def get_messages(self) -> list[LintMessage]:
        """Returns the lint messages collected during linting"""
        return self._messages

    def clear_messages(self) -> None:
        """Clears the lint messages stored in linter"""
        self._messages = []

    def load_skips(self) -> dict[str, list[str]]:
        """Parses lint skips

        If :envvar:`LINT_SKIP` or the most recent commit contains ``[
        lint skip <check_name> for <recipe_name> ]``, that particular
        check will be skipped.

        """
        skip_dict = defaultdict(list)

        commit_message = ""
        if "LINT_SKIP" in os.environ:
            # Allow overwriting of commit message
            commit_message = os.environ["LINT_SKIP"]
        elif Path(".git").exists():
            # Obtain commit message from last commit.
            commit_message = run(
                ["git", "log", "--format=%B", "-n", "1"],
                loglevel=0,
            ).stdout

        skip_re = re.compile(r"\[\s*lint skip (?P<func>\w+) for (?P<recipe>.*?)\s*\]")
        to_skip = skip_re.findall(commit_message)

        for func, recipe in to_skip:
            skip_dict[recipe].append(func)
        return skip_dict

    def lint(self, recipe_names: list[RecipePath], fix: bool = False) -> bool:
        """Run linter on multiple recipes

        Lint messages are collected in the linter. They can be retrieved
        with `get_messages` and the list cleared with `clear_messages`.

        Args:
          recipe_names: List of names of recipes to lint
          fix: Whether checks should attempt to fix detected issues

        Returns:
          True if issues with errors were found

        """
        self.prefetch_repodata(recipe_names)
        with progress_display.count_task("Linting", total=len(recipe_names)) as (
            progress,
            task,
        ):
            for recipe_name in progress.track(sorted(recipe_names), task_id=task):
                self.order_and_load_checks()
                assert isinstance(recipe_name, RecipePath)  # for linters/IDEs
                try:
                    match recipe_name.build_system:
                        case BuildSystem.CONDA:
                            msgs = self.lint_one(recipe_name.path, fix=fix)
                        case BuildSystem.RATTLER:
                            msgs = self.lint_one_rattler(recipe_name, fix=fix)
                except Exception:
                    if self.nocatch:
                        raise
                    logger.exception("Unexpected exception in lint")

                    match recipe_name.build_system:
                        case BuildSystem.CONDA:
                            recipe = _recipe.Recipe(
                                recipe_name.path, self.recipe_folder
                            )
                            msgs = [linter_failure.make_conda_message(recipe=recipe)]
                        case BuildSystem.RATTLER:
                            msgs = [
                                RattlerLintMessage(
                                    recipe=recipe_name,
                                    lint_or_hint="Unexpected exception in lint",
                                    severity=ERROR,
                                )
                            ]
                self._messages.extend(msgs)

        return any(message.get_severity() >= ERROR for message in self._messages)

    def prefetch_repodata(self, recipe_names: list[RecipePath]) -> None:
        """Plan downloads from enabled checks without retaining every recipe."""
        from ..conda.repodata import RepoData

        globally_skipped = self._expand_checks_to_skip(set(self.exclude), report=False)
        metadata_checks = [
            check
            for check in get_checks()
            if str(check) not in globally_skipped
            and check.get_package_names_to_prefetch.__func__
            is not LintCheck.get_package_names_to_prefetch.__func__
        ]
        if not metadata_checks:
            return

        names: set[str] = set()
        cache_checked = False
        with progress_display.status("Preparing lint metadata"):
            for path in recipe_names:
                if path.build_system != BuildSystem.CONDA:
                    continue
                skipped = self._expand_checks_to_skip(
                    set(self.skip[path.path.as_posix()]), report=False
                )
                enabled = [
                    check for check in metadata_checks if str(check) not in skipped
                ]
                if not enabled:
                    continue
                if not cache_checked:
                    try:
                        if RepoData().has_fresh_full_repodata():
                            return
                    except Exception:
                        logger.warning(
                            "Metadata cache inspection failed; lint checks will retry on demand",
                            exc_info=True,
                        )
                        return
                    cache_checked = True
                recipe = _recipe.Recipe.from_file(
                    self.recipe_folder,
                    path.path,
                    return_exceptions=True,
                    set_original=False,
                )
                if isinstance(recipe, Exception):
                    # The ordinary lint pass reports recipe loading failures.
                    continue
                try:
                    skipped = self._checks_to_skip(recipe, report=False)
                    for check in enabled:
                        if str(check) not in skipped:
                            names.update(
                                name
                                for name in check.get_package_names_to_prefetch(recipe)
                                if isinstance(name, str) and name
                            )
                except Exception:
                    # Prefetch is an optimization; malformed metadata and check
                    # bugs are diagnosed by the ordinary lint pass.
                    if self.nocatch:
                        raise
                    logger.warning(
                        "Could not plan lint metadata for %s; checks will load it on demand",
                        path.path,
                        exc_info=True,
                    )
                    continue
            if names:
                try:
                    RepoData().prefetch(names)
                except Exception:
                    # Prefetch is optional: leave failures to the normal checks,
                    # which report them against the individual recipes.
                    logger.warning(
                        "Metadata prefetch failed; lint checks will retry on demand",
                        exc_info=True,
                    )

    def _checks_to_skip(self, recipe: _recipe.Recipe, *, report: bool) -> set[str]:
        checks_to_skip = set(self.skip[recipe.dir.as_posix()])
        checks_to_skip.update(self.exclude)
        if isinstance(recipe.get("extra/skip-lints", []), list):
            checks_to_skip.update(recipe.get("extra/skip-lints", []))
        return self._expand_checks_to_skip(checks_to_skip, report=report)

    def _expand_checks_to_skip(
        self, checks_to_skip: set[str], *, report: bool
    ) -> set[str]:
        """Disable dependent checks for global, commit, and recipe skips alike."""
        for check in list(checks_to_skip):
            if check not in self.checks_dag:
                if report:
                    logger.error("Skipping unknown check %s", check)
                continue
            for check_dep in nx.ancestors(self.checks_dag, check):
                if report and check_dep not in checks_to_skip:
                    logger.info("Disabling %s because %s is disabled", check_dep, check)
                checks_to_skip.add(check_dep)
        return checks_to_skip

    def lint_one(self, recipe_name: Path, fix: bool = False) -> list[LintMessage]:
        """Run the linter on a single recipe

        Args:
          recipe_name: Path to the recipe directory
          fix: Whether checks should attempt to fix detected issues

        Returns:
          List of collected messages
        """
        try:
            recipe = _recipe.Recipe.from_file(self.recipe_folder, recipe_name)
        except _recipe.RecipeError as exc:
            recipe = _recipe.Recipe(recipe_name, self.recipe_folder)
            check_cls = recipe_error_to_lint_check.get(exc.__class__, linter_failure)
            return [check_cls.make_conda_message(recipe=recipe, line=exc.line)]

        checks_to_skip = self._checks_to_skip(recipe, report=True)

        # run checks
        messages: list[LintMessage] = []
        for check in self.checks_ordered:
            if str(check) in checks_to_skip:
                continue
            try:
                res = self.check_instances[check].run(recipe, fix)
            except Exception:
                if self.nocatch:
                    raise
                logger.exception("Unexpected exception in lint_one")
                res: list[LintMessage] = [
                    CondaLintMessage(
                        recipe=recipe,
                        check=check,
                        path=recipe.path,
                        severity=ERROR,
                        title="Check raised an unexpected exception",
                    )
                ]

            if res:  # skip checks depending on failed checks
                checks_to_skip.update(nx.ancestors(self.checks_dag, str(check)))
            messages.extend(res)

        if fix and recipe.is_modified():
            with open(recipe.path, "w", encoding="utf-8") as fdes:
                fdes.write(recipe.dump())

        for message in messages:
            logger.debug("Found: %s", message)

        return messages

    def _extract_errors(
        self, errors: Iterable[ValidationError]
    ) -> list[ValidationError]:
        extracted = []
        for err in errors:
            if err.context:
                extracted.extend(self._extract_errors(err.context))
            else:
                extracted.append(err)
        return extracted

    def lint_one_rattler(
        self, recipe: RecipePath, fix: bool = False
    ) -> list[LintMessage]:
        """Run the linter on a single rattler recipe. For now, only finds errors.

        Args:
          recipe_name: Names of recipe to lint
          fix: Whether checks should attempt to fix detected issues

        Returns:
          List of collected messages
        """
        # TODO (rb): implement fix
        if fix:
            logger.warning("Auto fixing not yet implemented for rattler recipes.")
        try:
            recipe_path: Path = recipe.path / "recipe.yaml"
            with open(recipe_path, "r") as f:
                recipe_dict: dict[str, Any] = yaml.safe_load(f)
        except yaml.YAMLError:
            return [
                RattlerLintMessage(
                    recipe=recipe,
                    lint_or_hint=f"Failed to parse YAML in recipe {recipe}",
                    severity=ERROR,
                )
            ]
        except Exception as e:  # noqa: BLE001
            return [
                RattlerLintMessage(
                    recipe=recipe,
                    lint_or_hint=f"Error loading recipe file for {recipe}: {e}",
                    severity=ERROR,
                )
            ]

        lints, hints = lintify_meta_yaml(
            recipe_dict, recipe_dir=recipe.path.as_posix(), recipe_version=1
        )

        lint_msgs: list[LintMessage] = []

        for lint in lints:
            # coda smithy returns a lint if:
            # 'The recipe could do with some maintainers listed in the `extra/recipe-maintainers` section.'
            # Since this is not required in bioconda recipes, change severity to WARNING in this case.
            if "maintainers" in lint:
                lint_msgs.append(
                    RattlerLintMessage(
                        recipe=recipe, lint_or_hint=lint, severity=WARNING
                    )
                )
            else:
                lint_msgs.append(RattlerLintMessage(recipe=recipe, lint_or_hint=lint))

        for hint in hints:
            lint_msgs.append(
                RattlerLintMessage(recipe=recipe, lint_or_hint=hint, severity=WARNING)
            )

        return lint_msgs
