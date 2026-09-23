import asyncio
from io import BytesIO

import pytest
from PIL import Image

from backend.app.config import settings
from backend.app.services.storage_backend import LocalStorageBackend, validate_downloaded_media


def _png() -> bytes:
    output = BytesIO()
    Image.new("RGB", (2, 2), "red").save(output, format="PNG")
    return output.getvalue()


def test_valid_provider_image_is_accepted():
    validate_downloaded_media("assets/result.png", _png())


@pytest.mark.parametrize("path,content,message", [
    ("assets/empty.png", b"", "空媒体"),
    ("assets/corrupt.png", b"not-an-image", "损坏"),
    ("music/corrupt.mp3", b"not-an-audio-file", "音频"),
])
def test_invalid_provider_media_is_rejected_before_persistence(path, content, message):
    with pytest.raises(RuntimeError, match=message):
        validate_downloaded_media(path, content)


def test_minimal_recognized_audio_header_is_accepted():
    validate_downloaded_media("music/track.mp3", b"ID3" + b"\0" * 32)


def test_local_storage_rejects_relative_path_escape(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    storage = LocalStorageBackend()

    with pytest.raises(ValueError, match="不安全"):
        asyncio.run(storage.save("p_safe", "../outside.txt", b"private"))

    assert not (settings.data_dir / "projects" / "outside.txt").exists()
