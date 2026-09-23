from backend.app.routers.ai import _repair_analysis_variant_types
from backend.app.validators import validate_assets


def test_transformed_vehicle_inherits_explicit_character_parent_type():
    assets = [
        {"id": "C05_normal", "type": "vehicle", "base_asset_id": "C05", "state_variant": True},
        {"id": "C05", "type": "character"},
    ]
    errors = []
    validate_assets({"assets": assets}, errors)
    assert any("状态资产 type" in e for e in errors)
    _repair_analysis_variant_types(assets)
    assert assets[0]["type"] == "character"
    assert assets[0]["type_repair"]["previous_type"] == "vehicle"
    errors = []
    validate_assets({"assets": assets}, errors)
    assert not any("状态资产 type" in e for e in errors)


def test_variant_chain_is_order_independent_and_idempotent():
    assets = [
        {"id": "C_wet", "type": "prop", "base_asset_id": "C_vehicle"},
        {"id": "C_vehicle", "type": "vehicle", "base_asset_id": "C"},
        {"id": "C", "type": "character"},
    ]
    _repair_analysis_variant_types(assets)
    assert {a["type"] for a in assets} == {"character"}
    import copy
    before = copy.deepcopy(assets)
    _repair_analysis_variant_types(assets)
    assert assets == before


def test_independent_missing_duplicate_cyclic_and_sound_assets_are_not_guessed():
    import copy
    cases = [
        [{"id": "P", "type": "prop"}],
        [{"id": "C", "type": "vehicle", "base_asset_id": "missing"}],
        [{"id": "C", "type": "vehicle", "base_asset_id": "B"}, {"id": "B", "type": "character", "base_asset_id": "C"}],
        [{"id": "V", "type": "sound", "base_asset_id": "C"}, {"id": "C", "type": "character"}],
        [{"id": "B", "type": "character"}, {"id": "B", "type": "prop"}, {"id": "C", "type": "vehicle", "base_asset_id": "B"}],
    ]
    for assets in cases:
        before = copy.deepcopy(assets)
        _repair_analysis_variant_types(assets)
        assert assets == before
