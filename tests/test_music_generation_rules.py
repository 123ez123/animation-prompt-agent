from pathlib import Path

from backend.app.routers.music import _collect_audio_urls, _default_music_data


ROOT = Path(__file__).resolve().parents[1]


def test_music_data_keeps_suno_custom_mode_fields_separate() -> None:
    data = _default_music_data()
    assert set(data["draft"]) == {"title", "styles", "lyrics", "vocal_mode"}
    assert data["draft"]["vocal_mode"] == "instrumental"

    source = (ROOT / "backend/app/routers/music.py").read_text("utf-8")
    assert '"title": title' in source
    assert '"prompt": submit_prompt' in source
    assert '"tags": submit_tags' in source
    assert 'if mode == "instrumental":' in source
    assert 'submit_prompt = "[Instrumental]"' in source


def test_audio_url_extractor_keeps_only_audio_links() -> None:
    payload = {
        "results": [
            {"url": "https://example.test/a.mp3"},
            {"nested": {"audio": "https://example.test/b.wav?token=1"}},
            {"image": "https://example.test/cover.png"},
        ]
    }
    assert _collect_audio_urls(payload) == [
        "https://example.test/a.mp3",
        "https://example.test/b.wav?token=1",
    ]
