import logging
import pickle
from pathlib import Path

import pytest
from ruamel.yaml import YAML

from bioconda_utils.recipe import (
    DuplicateKey,
    EmptyRecipe,
    HasSelector,
    MissingKey,
    MissingMetaYaml,
    Recipe,
    RenderFailure,
    load_parallel_iter,
)

yaml = YAML(typ="rt")  # pylint: disable=invalid-name

RECIPE_DATA = """
recipes:
  one:
    #{% set version="0.1" %}
    package:
      name: one
      version: #{{version}}
    source:
      url: https://somewhere
      sha256: 123
    build:
      noarch: True
      number: 0
    test:
      commands:
        - do nothing
    about:
      license: BSD
      home: https://elsewhere
      summary: the_summary
  two:
    #{% set version="0.1" %}
    package:
      name: two
      version: #{{version}}
    source:
      - url: https://somewhere # [osx]
        sha256: 123            # [osx[
      - url: https://somewhere # [linux]
        sha256: 456            # [linux]
    build:
      number: 0
    outputs:
      - name: libtwo
      - name: two-tools
    test:
      commands:
        - do nothing
    about:
      license: BSD
      home: https://elsewhere
      summary: the_summary
"""
RECIPES = yaml.load(RECIPE_DATA)


@pytest.fixture
def recipes(recipe_dirs, recipes_folder):
    recipes = []
    for recipe_dir in recipe_dirs:
        recipes.append(Recipe.from_file(recipes_folder, recipe_dir))
    yield recipes


def with_recipes(func):
    func = pytest.mark.parametrize("case", [RECIPES])(func)
    return func


def test_stub():
    r = Recipe(Path("recipes/sina"), Path("recipes/"))
    assert r.path == Path("recipes/sina/meta.yaml")
    assert r.relpath == Path("sina/meta.yaml")
    assert r.reldir == Path("sina")
    assert str(r) == "sina"


def test_stub_repr_renders_reldir_not_a_method():
    """repr() must show the recipe name.

    A missing call parens after reldir.as_posix rendered the bound method's
    repr instead of the path.
    """
    r = Recipe(Path("recipes/sina"), Path("recipes/"))
    assert repr(r) == 'Recipe("sina")'
    assert "built-in method" not in repr(r)
    assert "as_posix" not in repr(r)


def test_replace_reports_selector_line(caplog):
    recipe = Recipe(Path("recipes/example"), Path("recipes"))
    recipe.load_from_string('package:\n  name: example\n  version: "1.0"  # [linux]\n')

    with pytest.raises(HasSelector) as exc_info:
        recipe.replace("1.0", "2.0", within=["package"])

    with caplog.at_level(logging.INFO):
        exc_info.value.log()

    message = "example cannot replace text automatically because of a line selector (at line 3)"
    assert caplog.messages == [message]
    assert str(exc_info.value) == message

    restored = pickle.loads(pickle.dumps(exc_info.value))
    assert restored.line == 3
    assert str(restored) == message


def test_empty_recipe(tmp_path):
    r = Recipe(Path("recipes/sina"), Path("recipes/"))
    with pytest.raises(EmptyRecipe):
        r.load_from_string("")
    with open(tmp_path / "meta.yaml", "w"):
        pass
    with pytest.raises(EmptyRecipe):
        Recipe.from_file(tmp_path, tmp_path)
    res = Recipe.from_file(tmp_path, tmp_path, return_exceptions=True)
    assert isinstance(res, EmptyRecipe)


def test_load_parallel_iter_accepts_discovered_recipe_paths(tmp_path):
    recipe_dir = tmp_path / "recipes" / "example"
    recipe_dir.mkdir(parents=True)
    (recipe_dir / "meta.yaml").write_text(
        'package:\n  name: example\n  version: "1.0"\n', encoding="utf-8"
    )

    loaded = list(load_parallel_iter(tmp_path / "recipes", ["*"]))

    assert [recipe.path for recipe in loaded] == [recipe_dir / "meta.yaml"]


def test_file_not_found():
    with pytest.raises(MissingMetaYaml):
        Recipe.from_file(Path("/"), Path("/doesnotexist"))
    res = Recipe.from_file(Path("/"), Path("/doesnotexist"), return_exceptions=True)
    assert isinstance(res, MissingMetaYaml)


@with_recipes
def test_save(recipes):
    for recipe in recipes:
        with open(recipe.path) as fdes:
            data = fdes.read()
        recipe.path.unlink()
        recipe.save()
        with open(recipe.path) as fdes:
            assert data == fdes.read()


@with_recipes
def test_recipe_set_original(recipes):
    for recipe in recipes:
        assert recipe.meta == recipe.orig.meta
        recipe.meta["package"]["name"] = "test"
        assert recipe.meta != recipe.orig.meta
        recipe.set_original()
        assert recipe.meta == recipe.orig.meta


@with_recipes
def test_recipe_get_template(recipes):
    for recipe in recipes:
        recipe.get_template()
        with pytest.raises(RenderFailure):
            recipe.meta_yaml += ["{% if 1 %}"]
            recipe.get_template()


@with_recipes
def test_recipe_get_simple_modules(recipes):
    for recipe in recipes:
        modules = recipe.get_simple_modules()
        assert "version" in modules
        assert modules["version"] == "0.1"


@with_recipes
def test_recipe_render_duplicate_key(recipes):
    for recipe in recipes:
        recipe.meta_yaml += ["build:"]
        with pytest.raises(DuplicateKey):
            recipe.render()


def remove_section(data, section):
    start_off = None
    for num, line in enumerate(data):
        off = len(line) - len(line.lstrip())
        if section + ":" in line:
            start = num
            start_off = off
            continue
        if start_off is not None and off <= start_off:
            end = num
            break
    del data[start:end]


@with_recipes
def test_recipe_render_missing_package_section(recipes):
    for recipe in recipes:
        remove_section(recipe.meta_yaml, "package")
        with pytest.raises(MissingKey):
            recipe.render()


@with_recipes
def test_recipe_render_missing_version(recipes):
    for recipe in recipes:
        remove_section(recipe.meta_yaml, "version")
        with pytest.raises(MissingKey):
            recipe.render()


@with_recipes
def test_recipe_render_missing_name(recipes):
    for recipe in recipes:
        remove_section(recipe.meta_yaml, "name")
        with pytest.raises(MissingKey):
            recipe.render()


@with_recipes
def test_recipe_maintainers(recipes):
    for recipe in recipes:
        assert recipe.maintainers == []
        recipe.meta_yaml += ["extra:", "  recipe-maintainers:", "    - tester"]
        recipe.render()
        assert recipe.maintainers == ["tester"]
        del recipe.meta_yaml[-1]
        recipe.meta_yaml[-1] += " tester"
        recipe.render()
        assert recipe.maintainers == ["tester"]


@with_recipes
def test_recipe_name_version_build(recipes):
    for recipe in recipes:
        assert recipe.name == recipe.orig["package"]["name"]
        assert recipe.version == "0.1"
        assert str(recipe.build_number) == recipe.orig["build"]["number"]


@with_recipes
def test_recipe_get(recipes):
    for recipe in recipes:
        assert recipe.get("build/number") == "0"
        # assert recipe.get('source/sha256') == '123'
        with pytest.raises(KeyError):
            recipe.get("doesnot/exist")
        assert recipe.get("doesnot/exist", "abc") == "abc"


@with_recipes
def test_recipe_get_raw_range(recipes):
    for recipe in recipes:
        assert recipe.get_raw_range("package") == (2, 2, 4, 0)
        assert recipe.get_raw_range("package/name") == (2, 8, 3, 2)
        end = len(recipe.meta_yaml)
        assert recipe.get_raw_range("about") == (end - 3, 2, end - 1, 22)
        assert recipe.get_raw_range("about/summary") == (
            end - 1,
            11,
            end - 1,
            22,
        )


@with_recipes
def test_recipe_get_raw(recipes):
    for recipe in recipes:
        assert recipe.get_raw("about/summary") == "the_summary"
        assert recipe.get_raw("test/commands/0") == "do nothing"
        assert "number: 0" in recipe.get_raw("build")

        recipe.meta_yaml.extend(
            [
                "testing:",
                "  inline: [1,2,3]",
                '  inline2: { a: "asd", b: "edf" }',
            ]
        )
        recipe.render()
        assert recipe.get_raw("testing/inline") == "[1,2,3]"
        assert recipe.get("testing/inline") == ["1", "2", "3"]
        assert recipe.get("testing/inline/0") == "1"
        assert recipe.get("testing/inline/1") == "2"
        assert recipe.get("testing/inline/2") == "3"
        assert recipe.get_raw("testing/inline2/a") == '"asd", '


@with_recipes
def test_recipe_set(recipes):
    for recipe in recipes:
        recipe.set("package/bla/1", "test")
        assert recipe.get_raw("package/bla/1") == "test"
        recipe.set("package/bla/1", "test2")
        assert recipe.get_raw("package/bla/1") == "test2"
        recipe.set("package/bla/1", "[test3]")
        assert recipe.get_raw("package/bla/1") == "[test3]"
        assert recipe.get("package/bla/1") == ["test3"]
        recipe.set("package/bla/1/0", "test4")
        assert recipe.get("package/bla/1/0") == "test4"


@with_recipes
def test_recipe_package_names(recipes):
    for recipe in recipes:
        expected = {
            "one": ["one"],
            "two": ["two", "libtwo", "two-tools"],
        }[recipe.name]
        assert recipe.package_names == expected


@with_recipes
def test_recipe_additional_platforms(recipes):
    for recipe in recipes:
        assert recipe.additional_platforms == []
        recipe.meta_yaml += [
            "extra:",
            "  additional-platforms:",
            "    - linux-aarch64",
            "    - osx-arm64",
        ]
        recipe.render()
        assert recipe.additional_platforms == [
            "linux-aarch64",
            "osx-arm64",
        ]


@with_recipes
def test_recipe_extra_additional_platform_osx(recipes):
    for recipe in recipes:
        assert recipe.additional_platforms == []
        recipe.meta_yaml += [
            "extra:",
            "  additional-platforms:",
            "    - osx-arm64",
        ]
        recipe.render()
        assert recipe.additional_platforms == ["osx-arm64"]


@with_recipes
def test_recipe_extra_additional_platform_linux(recipes):
    for recipe in recipes:
        assert recipe.additional_platforms == []
        recipe.meta_yaml += [
            "extra:",
            "  additional-platforms:",
            "    - linux-aarch64",
        ]
        recipe.render()
        assert recipe.additional_platforms == ["linux-aarch64"]


@with_recipes
def test_recipe_extra_additional_platform_ignores_invalid(recipes):
    for recipe in recipes:
        assert recipe.additional_platforms == []
        recipe.meta_yaml += [
            "extra:",
            "  additional-platforms:",
            "    - linux-aarch64",
            "    - osx-x86_64",
        ]
        recipe.render()
        assert recipe.additional_platforms == ["linux-aarch64"]


@with_recipes
def test_get_deps_dict(recipes):
    for recipe in recipes:
        recipe.meta_yaml.extend(
            [
                "requirements:",
                "  build:",
                "    - AA",
                "    - BB >3",
                "    - CC>3",
                "    - DD=1.*",
                "  run:",
                "    - AA",
                "    - BB >3",
                "    - CC>3",
                "    - DD=1.*",
                "    - EE",
            ]
        )
        recipe.render()
        deps = recipe.get_deps_dict()

        for n in "ABCDE":
            assert n * 2 in deps
