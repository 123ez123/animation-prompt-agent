"""上线前交互规则回归测试。

这些测试不启动浏览器，只检查关键源码规则是否存在，防止后续改动把
长任务恢复、声音连线限制、按钮进度反馈等上线前规则删掉。
"""
from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def read(path: str) -> str:
    return (ROOT / path).read_text("utf-8")


def test_sound_assets_are_not_treated_as_image_inputs() -> None:
    source = read("frontend/src/utils/canvasUtils.ts")

    assert 'd?.kind === "sound" ? null' in source
    assert "targetNode.type === \"videoNode\"" in source
    assert "canConnectNodes" in source


def test_canvas_video_jobs_resume_after_returning_to_page() -> None:
    source = read("frontend/src/pages/StoryboardCanvasPage.tsx")

    assert 'kind: "storyboard" | "video"' in source
    assert 'n.type === "videoNode" && (n.data as any)?.renderJobId' in source
    assert "remoteData.videoUrl" in source
    assert "startCanvasJobPoll" in source
    assert "saveCanvasNow(pid, updated, currentEdges, saveTimerRef)" in source


def test_saved_freeform_canvas_nodes_render_without_script_segments() -> None:
    source = read("frontend/src/pages/StoryboardCanvasPage.tsx")

    assert "frames.length === 0 && canvasNodes.length === 0" in source


def test_canvas_running_job_id_survives_stale_browser_save() -> None:
    frontend = read("frontend/src/pages/StoryboardCanvasPage.tsx")
    backend = read("backend/app/routers/storyboard.py")

    assert "serializeCanvasPayload(canvasNodes, canvasEdges" in frontend
    assert "previous_job_id" in backend
    assert 'next_data["renderJobId"] = previous_job_id' in backend


def test_global_jobs_persist_independently_and_resume_polling() -> None:
    source = read("frontend/src/store/jobStore.ts")

    assert "animation_prompt_agent_active_jobs" in source
    assert "animation_prompt_agent_active_job" in source  # migration from the old single-job key
    assert "loadStoredJobs()" in source
    assert "activeById: Record<string, JobState>" in source
    assert "_timers: Record<string, ReturnType<typeof setInterval>>" in source
    assert "ensurePolling(jobId)" in source


def test_prompt_page_only_tracks_prompt_generation_jobs() -> None:
    source = read("frontend/src/pages/PromptGenerationPage.tsx")

    assert 'getJob(pid, "generate_prompts")' in source
    assert 'trackedJob?.status === "pending" || trackedJob?.status === "running"' in source
    assert "useJobStore((s) => s.active)" not in source


def test_asset_batch_feedback_uses_real_progress_not_placeholder() -> None:
    frontend = read("frontend/src/pages/AssetManagementPage.tsx")
    backend = read("backend/app/routers/assets.py")

    assert "batchProgressPercent" in frontend
    assert '<Progress percent={35}' not in frontend
    assert "asyncio.as_completed" in backend
    assert 'progress=completed' in backend


def test_asset_autosave_does_not_clear_newer_edits() -> None:
    source = read("frontend/src/pages/AssetManagementPage.tsx")

    assert "editRevisionRef.current += 1" in source
    assert "const savingRevision = editRevisionRef.current" in source
    assert "if (editRevisionRef.current === savingRevision)" in source


def test_asset_style_switch_distinguishes_draft_from_effective_snapshot() -> None:
    global_visual = read("frontend/src/pages/GlobalVisualDirectionPage.tsx")
    assets = read("frontend/src/pages/AssetManagementPage.tsx")

    assert "草稿选择" in global_visual
    assert "下游生效" in global_visual
    assert "尚未发布，资产不会切换" in global_visual
    assert "待发布风格" in assets
    assert "当前生效风格" in assets
    assert "重新起草并发布后才会应用到资产" in assets


def test_script_analysis_distinguishes_integrity_from_production_reminders() -> None:
    source = read("frontend/src/pages/ScriptAnalysisPage.tsx")

    assert "剧本完整性校验已通过，原文无遗漏" in source
    assert "后续制作提醒" in source
    assert "内容建议复核" not in source


def test_canvas_mentions_use_pointer_down_before_textarea_blur() -> None:
    storyboard = read("frontend/src/components/canvas/StoryboardNode.tsx")
    video = read("frontend/src/components/canvas/VideoNode.tsx")

    assert 'onPointerDown={(event) => {' in storyboard
    assert 'insertMentionAtCursor(img)' in storyboard
    assert 'onPointerDown={(event) => {' in video
    assert 'insertMentionAtCursor(item)' in video


def test_video_node_resolves_inputs_and_generation_by_its_canvas_id() -> None:
    source = read("frontend/src/components/canvas/VideoNode.tsx")

    assert 'collectInputMedia(id, getNodes(), getEdges())' in source
    assert 'promptDocument: { ...draftPromptDocument, text: newPrompt }' in source
    assert 'onGenerateVideo?.(id, textToUse, editingPrompt ?' in source
    assert '_nodeId || segmentId' not in source


def test_single_generated_canvas_images_can_feed_video_without_enabling_storyboard_grids() -> None:
    utils = read("frontend/src/utils/canvasUtils.ts")
    page = read("frontend/src/pages/StoryboardCanvasPage.tsx")

    assert "isGeneratedCanvasImage" in utils
    assert 'd?.mediaUsage === "generation_output"' in utils
    assert 'String(n.id).startsWith("shot-")' in utils
    assert 'if (n.type === "storyboardNode" && !isGeneratedCanvasImage(n)) continue' in utils
    assert 'mediaUsage: "generation_output"' in utils
    assert 'duration: Number(d?.duration || 5)' in utils
    assert 'videoOperation: generatedStartFrameId ? "image_to_video" : "text_to_video"' in utils
    assert "startFrameNodeId: generatedStartFrameId" in utils
    assert "已配置的首帧图片未连接或不可用" in page
    assert "单张生成结果和资产会按画布连线上传" in page
