from backend.app.routers.ai import _ensure_shot_plan_contract, _has_usable_shot_plan
import base64
from io import BytesIO

from PIL import Image

from backend.app.routers.storyboard import _extract_shot_count, _extract_shot_descriptions, _is_freeform_canvas_node, _remove_legacy_edges_to_freeform_nodes, _storyboard_grid_size, _storyboard_layout_template_data_uri


def test_shot_contract_reads_explicit_machine_field() -> None:
    prompt = "生成规格\n片段：S01；镜头数：3；总时长：8s；画幅：16:9。\n\n镜头规划\n镜头 1：全景\n镜头 2：中景\n镜头 3：近景"
    assert _extract_shot_count(prompt) == 3


def test_legacy_continuous_shot_stays_a_single_frame() -> None:
    prompt = "单段连续视频，单一无内部剪辑；全景缓慢推至中景。"
    assert _extract_shot_count(prompt) == 1


def test_legacy_camera_transitions_become_multiple_keyframes() -> None:
    prompt = "全景工作人员后退→中景泰伦冲出→中近景角色关心。"
    assert _extract_shot_count(prompt) == 3


def test_prompt_contract_is_added_for_model_output_that_omits_spec() -> None:
    result = _ensure_shot_plan_contract("全景工作人员后退→中景泰伦冲出。", "S22", 8)
    assert "镜头数：2" in result
    assert "镜头规划" in result
    assert "镜头 2：" in result


def test_existing_spec_still_gets_a_required_shot_plan() -> None:
    result = _ensure_shot_plan_contract("生成规格\n片段：S01；镜头数：2；总时长：8s；画幅：16:9。\n\n场景与动作\n角色转身。", "S01", 8)
    assert "镜头规划" in result
    assert "镜头 2：" in result


def test_geo_diagram_by_itself_is_not_a_usable_shot_plan() -> None:
    assert not _has_usable_shot_plan("GEO 空间图\n[角色] —— [工作台]")
    assert _has_usable_shot_plan("镜头规划\n镜头 1：中景，角色走向工作台，停在右侧。")
    assert _has_usable_shot_plan("## 镜头规划\n- **镜头 1**：中景，角色走向工作台，停在右侧。")
    assert _has_usable_shot_plan("片段：S02；镜头数：1；总时长：8s。\n首帧：角色站在工作台前。\n时间轴\n0s–8s：角色转身离开。")


def test_explicit_storyboard_mode_wins_for_manual_image_edit_node() -> None:
    data = {"scene": "手动添加", "duration": 0, "generationMode": "storyboard"}
    assert not _is_freeform_canvas_node(data)


def test_multishot_storyboard_uses_square_grid_with_blank_cells() -> None:
    # A square grid is the only layout in which both the whole board and every
    # cell can remain 16:9.  Any unused cells are intentionally left blank.
    assert _storyboard_grid_size(1) == 1
    assert _storyboard_grid_size(2) == 2
    assert _storyboard_grid_size(4) == 2
    assert _storyboard_grid_size(5) == 3
    assert _storyboard_grid_size(9) == 3
    assert _storyboard_grid_size(10) == 4
    assert _storyboard_grid_size(16) == 4


def test_storyboard_accepts_up_to_sixteen_shots_and_preserves_each_plan() -> None:
    prompt = "镜头数：16\n" + "\n".join(f"镜头 {index}：动作 {index}" for index in range(1, 17))
    assert _extract_shot_count(prompt) == 16
    plans = _extract_shot_descriptions(prompt, 16)
    assert plans[0] == "动作 1"
    assert plans[-1] == "动作 16"


def test_two_shot_layout_template_is_one_16_by_9_board_with_four_cells() -> None:
    uri = _storyboard_layout_template_data_uri(2)
    raw = base64.b64decode(uri.split(",", 1)[1])
    with Image.open(BytesIO(raw)) as image:
        assert image.size == (2048, 1152)


def test_legacy_manual_node_without_mode_remains_freeform() -> None:
    data = {"scene": "手动添加", "duration": 0}
    assert _is_freeform_canvas_node(data)


def test_manual_node_connection_is_preserved_and_upgraded_to_reference_mode() -> None:
    storyboard = {
        "nodes": [
            {"id": "source", "type": "storyboardNode", "data": {"scene": "手动添加", "duration": 0}},
            {"id": "target", "type": "storyboardNode", "data": {"scene": "手动添加", "duration": 0, "generationMode": "freeform"}},
        ],
        "edges": [{"id": "source->target", "source": "source", "target": "target"}],
    }
    result = _remove_legacy_edges_to_freeform_nodes(storyboard)
    assert len(result["edges"]) == 1
    assert result["nodes"][1]["data"]["generationMode"] == "storyboard"
