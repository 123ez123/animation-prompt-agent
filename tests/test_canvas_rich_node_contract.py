from __future__ import annotations

import inspect
from pathlib import Path

from backend.app.routers.storyboard import _render_video


ROOT = Path(__file__).resolve().parents[1]
CANVAS_PAGE = ROOT / "frontend/src/pages/StoryboardCanvasPage.tsx"
IMAGE_NODE = ROOT / "frontend/src/components/canvas/StoryboardNode.tsx"
VIDEO_NODE = ROOT / "frontend/src/components/canvas/VideoNode.tsx"
ASSET_NODE = ROOT / "frontend/src/components/canvas/AssetNode.tsx"
MODEL_CATALOG = ROOT / "frontend/src/utils/canvasModelCatalog.ts"
MEDIA_TOOLBAR = ROOT / "frontend/src/components/canvas/CanvasMediaToolbar.tsx"
API_CLIENT = ROOT / "frontend/src/api/client.ts"
WORKFLOW_NODE = ROOT / "frontend/src/components/canvas/RunningHubWorkflowNode.tsx"
CANVAS_UTILS = ROOT / "frontend/src/utils/canvasUtils.ts"


def test_rich_nodes_share_one_model_and_parameter_control() -> None:
    image_source = IMAGE_NODE.read_text(encoding="utf-8")
    video_source = VIDEO_NODE.read_text(encoding="utf-8")
    catalog = MODEL_CATALOG.read_text(encoding="utf-8")

    assert '<CanvasGenerationControls\n            media="image"' in image_source
    assert '<CanvasGenerationControls\n          media="video"' in video_source
    for model_id in (
        "runninghub",
        "runninghub-cn-seedance-mini",
        "runninghub-cn-seedance",
        "runninghub-cn-minimax-h3",
        "runninghub-cn-wan-3.0",
    ):
        assert model_id in catalog
    assert "normalizeVideoModelSettings" in catalog


def test_node_media_tools_are_real_replace_edit_preview_and_download_actions() -> None:
    toolbar = MEDIA_TOOLBAR.read_text(encoding="utf-8")
    page = CANVAS_PAGE.read_text(encoding="utf-8")
    asset_source = ASSET_NODE.read_text(encoding="utf-8")

    assert "centeredCrop" in toolbar
    assert "context.rotate" in toolbar
    assert "context.strokeText" in toolbar
    assert 'new CustomEvent<MediaReplaceRequestDetail>("canvas-media-replace-request"' in toolbar
    assert 'window.addEventListener("canvas-media-replace-request", handler)' in page
    assert "await uploadCanvasImage" in page
    assert "await uploadAssetImage" in page
    assert "await uploadAssetFile" in page
    assert "<CanvasMediaToolbar" in asset_source


def test_video_audio_toggle_reaches_both_providers_and_survives_save() -> None:
    page = CANVAS_PAGE.read_text(encoding="utf-8")
    api = API_CLIENT.read_text(encoding="utf-8")
    render_source = inspect.getsource(_render_video)
    signature = inspect.signature(_render_video)

    assert signature.parameters["generate_audio"].default is True
    assert "generate_audio?: boolean" in api
    assert "generate_audio: generateAudio" in page
    assert "generate_audio: item.data.generateAudio !== false" in page
    assert "generateAudio: n.data?.generateAudio !== false" in page
    assert render_source.count("generate_audio=generate_audio") == 3


def test_automatic_asset_to_video_edges_remain_owned_by_existing_policy() -> None:
    page = CANVAS_PAGE.read_text(encoding="utf-8")

    assert 'const AUTO_VIDEO_EDGE_PREFIX = "ave-"' in page
    assert "if (!shouldAutoLinkVideoAsset(a, f)) return;" in page
    assert "id: `ave-${a.id}-video-${f.segmentId}`" in page
    assert "isOldAutoVideoAssetEdge" in page
    assert "soundAssetIsUsed(" in page


def test_runninghub_workflow_node_is_dynamic_persisted_and_keeps_existing_auto_link_policy() -> None:
    page = CANVAS_PAGE.read_text(encoding="utf-8")
    node = WORKFLOW_NODE.read_text(encoding="utf-8")
    api = API_CLIENT.read_text(encoding="utf-8")
    canvas_utils = CANVAS_UTILS.read_text(encoding="utf-8")

    assert 'runninghubWorkflowNode: RunningHubWorkflowNode' in page
    assert 'onClick={() => addNodeAtViewportCenter("runninghubWorkflow")}' in page
    backend = (ROOT / "backend/app/routers/storyboard.py").read_text(encoding="utf-8")
    assert '"nodeId": parameter["nodeId"]' in backend
    assert '"fieldName": parameter["fieldName"]' in backend
    assert '"literal" | "prompt" | "upstream_file" | "upstream_url"' in api
    assert 'aria-label="运行 RunningHub 工作流"' in node
    assert 'collectInputMedia(id, getNodes(), getEdges())' in node
    assert 'id: `ave-${a.id}-video-${f.segmentId}`' in page
    assert 'runninghubWorkflowNode' in canvas_utils
