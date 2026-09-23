from pathlib import Path


PAGE = Path("frontend/src/pages/StoryboardCanvasPage.tsx")
PROMPT_PAGE = Path("frontend/src/pages/PromptGenerationPage.tsx")


def test_large_canvas_virtualization_uses_restored_zoom_on_first_render():
    source = PAGE.read_text(encoding="utf-8")

    assert "function canvasDetailForZoom" in source
    assert "() => canvasDetailForZoom(savedViewport?.zoom ?? 0.8)" in source
    assert 'onlyRenderVisibleElements={nodes.length >= 120 && nodeDetail !== "full" && !isNodeDragging}' in source


def test_react_flow_measurement_and_selection_events_do_not_trigger_full_save():
    source = PAGE.read_text(encoding="utf-8")

    assert "if (!isActiveDrag && hasDurableChange)" in source
    assert 'change.type === "dimensions"' not in source[source.index("const hasDurableChange"):source.index("setNodes((nds)")]
    assert 'change.type === "select"' not in source[source.index("const hasDurableChange"):source.index("setNodes((nds)")]


def test_long_prompt_navigation_renders_a_bounded_page():
    source = PROMPT_PAGE.read_text(encoding="utf-8")
    assert "const PROMPT_INDEX_PAGE_SIZE = 60" in source
    assert "prompts.slice(visiblePromptStart, visiblePromptStart + PROMPT_INDEX_PAGE_SIZE)" in source
    assert "{visiblePrompts.map(" in source
    assert "pageSize={PROMPT_INDEX_PAGE_SIZE}" in source
