from pathlib import Path

from backend.app.routers.music import _analysis_prompt, _collect_audio_urls, _default_music_data, _director_overview_text, _preserve_explicit_bpm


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
            {"runninghub_suno": "https://example.test/audio-only.mov"},
        ]
    }
    assert _collect_audio_urls(payload) == [
        "https://example.test/a.mp3",
        "https://example.test/b.wav?token=1",
        "https://example.test/audio-only.mov",
    ]


def test_music_prompt_rewrite_preserves_explicit_bpm() -> None:
    source = "warm electronic folk, 92 BPM, glockenspiel, instrumental"
    generated = "minimal ambient folk, 82 bpm, soft synth, no vocals"
    assert _preserve_explicit_bpm(source, generated) == (
        "minimal ambient folk, 92 BPM, soft synth, no vocals"
    )


def test_music_prompt_rewrite_appends_missing_locked_bpm() -> None:
    source = "warm electronic folk, 92 BPM, glockenspiel, instrumental"
    generated = "minimal ambient folk, soft synth, no vocals"
    assert _preserve_explicit_bpm(source, generated).endswith(", 92 BPM")


def test_director_overview_accepts_current_plain_text_storage() -> None:
    assert _director_overview_text({"episode": "严格锁定 92 BPM"}) == "严格锁定 92 BPM"
    assert _director_overview_text({"episode": {"director_overview": "88 BPM"}}) == "88 BPM"


def test_music_analysis_marks_director_tempo_as_authoritative() -> None:
    project = type("ProjectStub", (), {"name": "测试", "visual_style": "3D", "script_text": "场景一：角色入场"})()
    prompt = _analysis_prompt(project, {"episode": "配乐严格锁定 92 BPM", "segments": []})
    assert "不要从这里提取或推断 BPM" in prompt
    assert "配乐的 BPM、曲风、配器和节奏设计以此处为最高依据" in prompt
    assert "配乐严格锁定 92 BPM" in prompt
