from pathlib import Path


def test_asset_result_dedup_requires_clean_terminal_asset():
    source = Path("backend/app/routers/assets.py").read_text(encoding="utf-8")
    assert 'asset_latest.get("generation_status") == "ready"' in source
    assert 'and not asset_latest.get("renderJobId")' in source
    # A nested import makes httpx local to the whole generation function and
    # masks download exceptions with UnboundLocalError.
    assert source.count("import httpx") == 1


def test_asset_submit_retries_only_before_provider_acceptance():
    source = Path("backend/app/routers/assets.py").read_text(encoding="utf-8")
    assert "not submitted_task_id" in source
    assert '("connecterror", "无法建立连接")' in source
    assert "for submit_attempt in range(2)" in source
