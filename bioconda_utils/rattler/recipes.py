from pathlib import Path
from typing import Any

import rattler_build as rb

from .._types import PkgBuildRef, RecipePath
from ..build_string import validate_manifest_outputs
from .rattler_build_bridge import render_rattler_recipe


def get_package_paths(
    recipe: RecipePath,
    rattler_output_dir: Path,
    global_variants: rb.VariantConfig,
    *,
    validate_manifests: bool = False,
) -> list[Path]:
    """
    Predict the output package file paths for a rendered recipe.

    Args:
        recipe: Path to the Rattler recipe.
        rattler_output_dir: Directory containing the Rattler build output.
        global_variants: Global variant configuration used to render the recipe.

    Returns:
        A list of expected package file paths, one per rendered variant.

    Raises:
        ValueError: If a rendered variant does not contain a target platform.
    """
    result: list[Path] = []
    outputs: list[tuple[str, PkgBuildRef]] = []
    # get rendered recipe
    variants: list[rb.RenderedVariant] = render_rattler_recipe(
        recipe.path, global_variants
    )

    for variant in variants:
        name: str = variant.recipe.package.name
        version: str = variant.recipe.package.version
        build_str: str = variant.recipe.build.string
        noarch: Any | None = variant.recipe.build.noarch
        target_platform: str | None = variant.recipe.used_variant.get("target_platform")
        if not target_platform:
            raise ValueError(
                f"Couldn't find target platform for a variant of recipe: {recipe}"
            )

        if validate_manifests:
            outputs.append((target_platform, PkgBuildRef(name, version, build_str)))

        # predict package file names
        # can it also be tar.gz?
        ext: str = "conda"
        file_name: str = f"{name}-{version}-{build_str}.{ext}"

        # predict directory
        target_dir: Path = Path()
        if noarch:
            target_dir = rattler_output_dir / "noarch"
        else:
            target_dir = rattler_output_dir / target_platform
        result.append(target_dir / file_name)

    if validate_manifests:
        validate_manifest_outputs(outputs)
    return result
