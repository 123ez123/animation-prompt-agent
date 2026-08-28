from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_domestic_video_base_is_prefilled_and_read_only() -> None:
    source = (ROOT / "frontend/src/components/layout/SettingsModal.tsx").read_text("utf-8")
    assert 'runninghub_cn_video_api_base: s.runninghub_cn_video_api_base || "https://www.runninghub.cn"' in source
    assert 'name="runninghub_cn_video_api_base"' in source
    assert '<Input readOnly placeholder="https://www.runninghub.cn"' in source


def test_settings_explains_where_each_video_model_is_selected() -> None:
    source = (ROOT / "frontend/src/components/layout/SettingsModal.tsx").read_text("utf-8")
    assert "无限画布 → 选中视频节点 → 节点底部的视频生成模型" in source
