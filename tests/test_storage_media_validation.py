from io import BytesIO

import pytest
from PIL import Image

from backend.app.services.storage_backend import validate_downloaded_media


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
