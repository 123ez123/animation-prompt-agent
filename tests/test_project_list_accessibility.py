from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_project_cards_support_keyboard_and_lazy_thumbnails():
    source = (ROOT / "frontend/src/pages/ProjectListPage.tsx").read_text("utf-8")
    styles = (ROOT / "frontend/src/styles/global.css").read_text("utf-8")

    assert 'role="link"' in source
    assert "tabIndex={0}" in source
    assert 'event.key === "Enter" || event.key === " "' in source
    assert 'loading="lazy" decoding="async"' in source
    assert "canvasPreviewUrl(resolveUrl(p.thumbnail_url, p.id), 512)" in source
    assert 'aria-label="搜索项目"' in source
    assert 'aria-label="项目排序方式"' in source
    assert ".project-card:focus-visible" in styles
    assert ".project-card:focus-within .project-card-actions" in styles
