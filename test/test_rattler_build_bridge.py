from bioconda_utils.rattler import rattler_build_bridge as bridge


def test_load_global_variants_merges_all_configs(monkeypatch, tmp_path):
    base_config = tmp_path / "base.yaml"
    override_config = tmp_path / "override.yaml"
    base_config.write_text("python:\n  - '3.11'\nbase_key:\n  - base\n")
    override_config.write_text("python:\n  - '3.12'\noverride_key:\n  - override\n")
    monkeypatch.setattr(
        bridge,
        "get_rattler_build_global_variants_paths",
        lambda: [base_config, override_config],
    )

    variants = bridge.load_rattler_build_global_variants(None)

    assert variants["python"] == ["3.12"]
    assert variants["base_key"] == ["base"]
    assert variants["override_key"] == ["override"]
