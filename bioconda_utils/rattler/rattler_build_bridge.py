"""
Bridge to py-rattler-build.
"""

import os
import shutil
from pathlib import Path

from bioconda_utils.support.env import env_root
import conda_build.config as cb_config
import conda_build.metadata as cb_metadata
import rattler_build as rb

from .._types import RattlerDictList
from ..conda.conda_build_bridge import subdir_to_oslabel
from ..conda.repodata import PackageSubdir, RepoData
from ..support.caching import get_cache_root


def get_rattler_build_global_variants_paths() -> list[Path]:
    """
    Return candidate paths for the global rattler-build variants file.
    """
    bioconda_utils_bin = shutil.which("bioconda-utils")
    if bioconda_utils_bin is None:
        raise FileNotFoundError("Unable to find bioconda-utils on PATH")
    bioconda_variants = (
        Path(__file__).resolve().parent.parent / "conda_build_config.yaml"
    )
    assert bioconda_variants.exists(), (
        f"Expected bioconda variants file at {bioconda_variants}"
    )
    return [
        env_root() / "conda_build_config.yaml",
        bioconda_variants,
    ]


def render_rattler_recipe(
    recipe: Path, global_variants: rb.VariantConfig
) -> list[rb.RenderedVariant]:
    """
    Render a rattler-build recipe and return its rendered variants.

    Args:
        recipe: Path to the recipe directory containing ``recipe.yaml`` and,
            optionally, ``variants.yaml``.
        global_variants: Global variant configuration to merge with local
            variants, if present.

    Returns:
        A list of rendered variants for the recipe.
    """
    try:
        # Parse YAML into Stage0Recipe
        recipe_file: Path = Path(recipe) / "recipe.yaml"
        local_variants_path: Path = Path(recipe) / "variants.yaml"

        recipe_s0: rb.Stage0Recipe = rb.Stage0Recipe.from_file(recipe_file)

        # merging variants

        variants: rb.VariantConfig = global_variants

        if local_variants_path.exists():
            local_variants = rb.VariantConfig.from_file(local_variants_path)
            variants = global_variants.merge(local_variants)

        # rendering recipe
        rendered_variants: list[rb.RenderedVariant] = recipe_s0.render(variants)

        return rendered_variants
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"Problem inspecting rattler recipe {recipe}: {e}")


def render_rattler_recipe_to_dicts(
    recipe: Path, global_variants: rb.VariantConfig
) -> RattlerDictList:
    """
    Render a rattler-build recipe and return rendered recipe dictionaries.

    Args:
        recipe: Path to the recipe directory containing ``recipe.yaml`` and,
            optionally, ``variants.yaml``.
        global_variants: Global variant configuration to merge with local
            variants, if present.

    Returns:
        A ``RattlerDictList`` containing rendered recipe dictionaries and
        whether the recipe is a multi-output recipe.
    """
    try:
        # Parse YAML into Stage0Recipe
        recipe_file: Path = Path(recipe) / "recipe.yaml"
        local_variants_path: Path = Path(recipe) / "variants.yaml"

        recipe_s0: rb.Stage0Recipe = rb.Stage0Recipe.from_file(recipe_file)
        is_multi: bool = isinstance(recipe_s0, rb.MultiOutputRecipe)

        # merging variants

        variants: rb.VariantConfig = global_variants

        if local_variants_path.exists():
            local_variants = rb.VariantConfig.from_file(local_variants_path)
            variants = global_variants.merge(local_variants)

        # rendering recipe
        rendered_variants: list[rb.RenderedVariant] = recipe_s0.render(variants)

        return RattlerDictList(
            recipes=[r.recipe.to_dict() for r in rendered_variants], is_multi=is_multi
        )
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"Problem rendering rattler recipe to dict ({recipe}): {e}")


def load_rattler_build_global_variants(
    platform: PackageSubdir | None,
) -> rb.VariantConfig:
    """Load the global rattler-build variant configuration."""
    jinja_config = rb.JinjaConfig(
        platform=rb.PlatformConfig(
            target_platform=str(platform) if platform is not None else None
        )
    )
    paths: list[Path] = get_rattler_build_global_variants_paths()

    global_variants = rb.VariantConfig()

    for path in paths:
        global_variants = global_variants.merge(
            rb.VariantConfig.from_conda_build_config(path, jinja_config=jinja_config)
        )

    return global_variants


def get_rattler_cache_dir_path() -> Path:
    """Return the rattler-build directory under the shared cache root."""
    return get_cache_root() / "rattler_cache"


def set_rattler_cache_to_dir(path: Path) -> None:
    """
    Set the rattler-build cache directory.

    Creates the directory if it does not already exist, updates the
    ``RATTLER_CACHE_DIR`` environment variable.
    """
    path.mkdir(parents=True, exist_ok=True)
    os.environ["RATTLER_CACHE_DIR"] = str(path)
