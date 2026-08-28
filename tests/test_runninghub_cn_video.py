import asyncio
import pytest
from unittest.mock import patch

from backend.app.routers.storyboard import _normalize_video_duration, _normalize_video_resolution, _video_provider_and_model
from backend.app.services.ai_clients import RunningHubCNVideoClient


def test_runninghub_cn_model_routing_is_isolated_from_ark() -> None:
    assert _video_provider_and_model("ark") == ("ark", None)
    assert _video_provider_and_model("runninghub-cn-seedance") == ("runninghub_cn", "seedance-2.0")
    assert _video_provider_and_model("runninghub-cn-minimax-h3") == ("runninghub_cn", "minimax-h3")
    assert _video_provider_and_model("runninghub-cn-wan-3.0") == ("runninghub_cn", "wan-3.0")


def test_runninghub_cn_uses_documented_model_endpoints() -> None:
    assert RunningHubCNVideoClient.MODEL_ENDPOINTS == {
        "seedance-2.0-mini": "rhart-video/sparkvideo-2.0-mini/multimodal-video",
        "seedance-2.0": "rhart-video/sparkvideo-2.0/multimodal-video",
        "minimax-h3": "minimax/hailuo-h3/multimodal-to-video",
        "wan-3.0": "alibaba/wan-3.0/reference-to-video",
    }


def test_runninghub_cn_payloads_keep_each_provider_schema() -> None:
    inputs = dict(
        prompt="测试镜头", image_urls=["https://example.com/a.png"],
        video_urls=["https://example.com/a.mp4"], audio_urls=["https://example.com/a.mp3"],
        resolution="480p", ratio="16:9", duration=5, generate_audio=True,
    )
    seedance = RunningHubCNVideoClient.build_payload("seedance-2.0", **inputs)
    assert seedance["resolution"] == "480p"
    assert seedance["generateAudio"] is True
    assert seedance["imageUrls"] == inputs["image_urls"]

    seedance_1080p = RunningHubCNVideoClient.build_payload("seedance-2.0", **{**inputs, "resolution": "1080p"})
    assert seedance_1080p["resolution"] == "1080p"

    mini_1080p = RunningHubCNVideoClient.build_payload("seedance-2.0-mini", **{**inputs, "resolution": "1080p"})
    assert mini_1080p["resolution"] == "480p"

    minimax = RunningHubCNVideoClient.build_payload("minimax-h3", **inputs)
    assert minimax["resolution"] == "2K"
    assert minimax["aigc_watermark"] is True
    assert minimax["audioUrls"] == inputs["audio_urls"]

    wan = RunningHubCNVideoClient.build_payload("wan-3.0", **inputs)
    assert wan["resolution"] == "480P"
    assert wan["aspectRatio"] == "16:9"
    assert wan["audio"] is True


def test_standard_1080p_reaches_runninghub_http_payload(monkeypatch) -> None:
    """模拟最终 HTTP 边界，确保标准版 1080p 不在提交前被降级。"""
    captured: dict = {}

    class FakeResponse:
        status_code = 200
        text = ""

        @staticmethod
        def json() -> dict:
            return {"taskId": "task-resolution-contract"}

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url, **kwargs):
            captured["url"] = url
            captured["json"] = kwargs.get("json")
            return FakeResponse()

    client = RunningHubCNVideoClient()
    monkeypatch.setattr(RunningHubCNVideoClient, "is_configured", property(lambda self: True))
    monkeypatch.setattr(RunningHubCNVideoClient, "api_key", property(lambda self: "test-key"))
    monkeypatch.setattr(RunningHubCNVideoClient, "base_url", property(lambda self: "https://www.runninghub.cn"))
    async def submit() -> dict:
        with patch("backend.app.services.ai_clients.httpx.AsyncClient", FakeAsyncClient):
            return await client.create_video_task(
                content=[{"type": "text", "text": "分辨率透传测试"}],
                model="seedance-2.0",
                resolution="1080p",
                ratio="16:9",
                duration=5,
            )

    result = asyncio.run(submit())

    assert captured["url"].endswith("/openapi/v2/rhart-video/sparkvideo-2.0/multimodal-video")
    assert captured["json"]["resolution"] == "1080p"
    assert result["payload"]["resolution"] == "1080p"


def test_wan_reference_endpoint_rejects_reference_free_request() -> None:
    with pytest.raises(ValueError, match="至少需要"):
        RunningHubCNVideoClient.build_payload(
            "wan-3.0", "测试", [], [], [], resolution="720p", ratio="16:9",
            duration=5, generate_audio=True,
        )


def test_runninghub_cn_duration_limits_are_model_specific() -> None:
    assert _normalize_video_duration("seedance-2.0-mini", 1, "runninghub_cn") == 4
    assert _normalize_video_duration("seedance-2.0", 1, "runninghub_cn") == 4
    assert _normalize_video_duration("minimax-h3", 1, "runninghub_cn") == 5
    assert _normalize_video_duration("wan-3.0", 40, "runninghub_cn") == 30


def test_video_resolution_defaults_to_cheapest_supported_tier() -> None:
    assert _normalize_video_resolution("ark", None, "1080p") == "480p"
    assert _normalize_video_resolution("runninghub_cn", "seedance-2.0-mini", "") == "480p"
    assert _normalize_video_resolution("runninghub_cn", "seedance-2.0-mini", "720p") == "720p"
    assert _normalize_video_resolution("runninghub_cn", "seedance-2.0", "1080p") == "1080p"
    assert _normalize_video_resolution("runninghub_cn", "minimax-h3", "480p") == "2K"
    assert _normalize_video_resolution("runninghub_cn", "wan-3.0", "1080p") == "1080p"


def test_runninghub_cn_query_result_extracts_video_and_usage() -> None:
    response = {
        "status": "SUCCESS",
        "results": [{"url": "https://example.com/output.mp4", "outputType": "video"}],
        "usage": {"consumeMoney": 1.25, "taskCostTime": 42},
    }
    assert RunningHubCNVideoClient.task_status(response) == "success"
    assert RunningHubCNVideoClient.extract_video_url(response) == "https://example.com/output.mp4"
    assert RunningHubCNVideoClient.extract_usage(response)["consumeMoney"] == 1.25
