from pathlib import Path


def test_asset_result_dedup_requires_clean_terminal_asset():
    source = Path("backend/app/routers/assets.py").read_text(encoding="utf-8")
    assert 'asset_latest.get("generation_status") == "ready"' in source
    assert 'and not asset_latest.get("renderJobId")' in source
    # A nested import makes httpx local to the whole generation function and
    # masks download exceptions with UnboundLocalError.
    assert source.count("import httpx") == 1
