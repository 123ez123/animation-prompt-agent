from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def read(path: str) -> str:
    return (ROOT / path).read_text("utf-8")


def test_production_build_preserves_chunks_for_open_browser_sessions() -> None:
    vite = read("frontend/vite.config.ts")
    assert "emptyOutDir: false" in vite


def test_dynamic_import_failure_recovers_with_single_reload() -> None:
    main = read("frontend/src/main.tsx")
    boundary = read("frontend/src/components/ErrorBoundary.tsx")
    assert 'addEventListener("vite:preloadError"' in main
    assert "sessionStorage.getItem(CHUNK_RELOAD_KEY)" in main
    assert "window.location.reload()" in main
    assert "Failed to fetch dynamically imported module" in boundary
    assert "刷新并加载新版" in boundary


def test_spa_entry_is_never_cached() -> None:
    backend = read("backend/app/main.py")
    assert '"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"' in backend
