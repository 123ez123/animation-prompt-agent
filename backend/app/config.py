"""应用配置，从 .env 和环境变量读取。设置页面可动态覆盖。"""
from __future__ import annotations

import json
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / "backend" / ".env")


def _load_json_settings(data_dir: Path) -> dict:
    """从 data/settings.json 加载运行时保存的设置（优先级高于 .env）。"""
    sf = data_dir / "settings.json"
    if sf.exists():
        try:
            return json.loads(sf.read_text("utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    return {}


# 旧版 .env 变量名映射 (RUNNINGHUB_* → 新版名称)
_LEGACY_MAP: dict[str, str] = {
    "RUNNINGHUB_API_KEY": "LLM_API_KEY",
    "RUNNINGHUB_LLM_MODEL": "LLM_MODEL",
    "RUNNINGHUB_IMAGE_ENDPOINT": "IMAGE_ENDPOINT",
    "RUNNINGHUB_IMAGE_TO_IMAGE_ENDPOINT": "IMAGE_TO_IMAGE_ENDPOINT",
    "RUNNINGHUB_IMAGE_TO_IMAGE_ALT_ENDPOINT": "IMAGE_TO_IMAGE_ALT_ENDPOINT",
}


def _env(key: str, default: str = "") -> str:
    """读取环境变量，兼容旧 RUNNINGHUB_ 前缀变量名。"""
    val = os.getenv(key, "")
    if val:
        return val
    # 反向查找：当前 key 是否在旧版映射中
    for legacy_name, new_name in _LEGACY_MAP.items():
        if new_name == key:
            val = os.getenv(legacy_name, "")
            if val:
                return val
            break
    return default


class Settings:
    # Authentication must fail closed.  Local development can opt in explicitly
    # with AUTH_DEV_BYPASS=true, but a missing environment variable must never
    # turn a production deployment into an anonymous write-enabled service.
    auth_dev_bypass: bool = _env("AUTH_DEV_BYPASS", "false").strip().lower() in {"1", "true", "yes", "on"}
    # Explicit opt-in for trusted LAN demos. Keep false by default because
    # bypass mode grants every visitor administrator-equivalent access.
    allow_lan_dev_bypass: bool = _env("ALLOW_LAN_DEV_BYPASS", "false").strip().lower() in {"1", "true", "yes", "on"}
    bootstrap_admin_password: str = _env("BOOTSTRAP_ADMIN_PASSWORD", "")
    # The fixed-credential account exists only for deliberate local test runs.
    # It is disabled (and its sessions revoked) in every normal deployment.
    enable_codex_test_account: bool = _env("ENABLE_CODEX_TEST_ACCOUNT", "false").strip().lower() in {"1", "true", "yes", "on"}
    # ── Kimi LLM (primary) ──
    llm_api_key: str = _env("LLM_API_KEY", "")
    llm_api_base: str = _env("LLM_API_BASE", "https://api.kimi.com/coding/v1")
    llm_model: str = _env("LLM_MODEL", "kimi-for-coding")

    # ── DeepSeek LLM (fallback) ──
    llm_fallback_api_key: str = _env("LLM_FALLBACK_API_KEY", "")
    llm_fallback_api_base: str = _env("LLM_FALLBACK_API_BASE", "https://api.deepseek.com/v1")
    llm_fallback_model: str = _env("LLM_FALLBACK_MODEL", "deepseek-chat")

    # ── Kimi Vision (multimodal, same API as LLM) ──
    vision_api_key: str = _env("VISION_API_KEY", "")
    vision_api_base: str = _env("VISION_API_BASE", "https://api.kimi.com/coding/v1")
    vision_model: str = _env("VISION_MODEL", "kimi-for-coding")

    # ── Qwen / 通义千问 (多模态，含图片消息的兜底 + 看图理解) ──
    qwen_api_key: str = _env("QWEN_API_KEY", "")
    qwen_api_base: str = _env("QWEN_API_BASE", "https://dashscope.aliyuncs.com/compatible-mode/v1")
    qwen_model: str = _env("QWEN_MODEL", "qwen3.8-max")

    # ── RunningHub LLM（复用 RunningHub 图片 API Key）──
    runninghub_llm_api_base: str = _env("RUNNINGHUB_LLM_API_BASE", "https://llm.runninghub.ai/v1")
    runninghub_llm_model: str = _env("RUNNINGHUB_LLM_MODEL", "google/gemini-3.7-flash")

    # ── Runninghub 图片生成 ──
    image_api_key: str = _env("IMAGE_API_KEY", "")
    image_api_base: str = _env("IMAGE_API_BASE", "https://www.runninghub.ai")
    # 图片模型可在前端设置里切换预设；默认使用 GPT Image 2.0 经济版。
    image_endpoint: str = _env("IMAGE_ENDPOINT", "rhart-image-g-2/text-to-image")                              # 文生图（GPT Image 2.0 低价）
    image_to_image_endpoint: str = _env("IMAGE_TO_IMAGE_ENDPOINT", "rhart-image-g-2/image-to-image")            # 图生图（GPT Image 2.0 低价）
    image_to_image_alt_endpoint: str = _env("IMAGE_TO_IMAGE_ALT_ENDPOINT", "rhart-image-n-pro/text-to-image")  # 图生图备选（PRO 品质）

    # ── MiniMax 音色设计 ──
    minimax_api_key: str = _env("MINIMAX_API_KEY", "")
    minimax_api_base: str = _env("MINIMAX_API_BASE", "https://api.minimaxi.com")

    # ── MiniMax M3 LLM（多模态默认主模型，复用 minimax_api_key）──
    minimax_llm_api_base: str = _env("MINIMAX_LLM_API_BASE", "https://api.minimaxi.com/v1")
    minimax_llm_model: str = _env("MINIMAX_LLM_MODEL", "MiniMax-M3")

    # ── 视频提示词生成详情模式（auto / 精简 / 标准 / 电影）──
    prompt_detail_mode: str = _env("PROMPT_DETAIL_MODE", "电影")

    # ── 火山方舟 Seedance 视频生成 ──
    ark_api_key: str = _env("ARK_API_KEY", "")
    ark_api_base: str = _env("ARK_API_BASE", "https://ark.cn-beijing.volces.com/api/v3")
    ark_video_model: str = _env("ARK_VIDEO_MODEL", "doubao-seedance-2-0-mini-260615")
    # 视频计费单价（元/百万 tokens，输入不含视频）。刊例价 23.00，限时 4 折 9.2。
    ark_video_price_per_mtok: float = float(_env("ARK_VIDEO_PRICE_PER_MTOK", "9.2"))

    # ── RunningHub 国内站视频生成（与 runninghub.ai 图片通道完全独立）──
    runninghub_cn_video_api_key: str = _env("RUNNINGHUB_CN_VIDEO_API_KEY", "")
    runninghub_cn_video_api_base: str = _env("RUNNINGHUB_CN_VIDEO_API_BASE", "https://www.runninghub.cn")
    runninghub_cn_video_model: str = _env("RUNNINGHUB_CN_VIDEO_MODEL", "seedance-2.0-mini")

    # ── 存储后端 ──
    storage_backend: str = _env("STORAGE_BACKEND", "local")   # "local" | "cos"
    # 腾讯云 COS 配置（仅 storage_backend=cos 时生效）
    cos_secret_id: str = _env("COS_SECRET_ID", "")
    cos_secret_key: str = _env("COS_SECRET_KEY", "")
    cos_bucket: str = _env("COS_BUCKET", "")
    cos_region: str = _env("COS_REGION", "ap-guangzhou")

    # ── 服务 ──
    host: str = os.getenv("HOST", "0.0.0.0")
    port: int = int(os.getenv("PORT", "8866"))
    data_dir: Path = ROOT / "data"
    db_url: str = f"sqlite:///{ROOT / 'data' / 'app.db'}"


settings = Settings()

# 启动时合并 data/settings.json 中的运行时设置（覆盖 .env 默认值）
_json_override = _load_json_settings(settings.data_dir)
_field_names = [
    "llm_api_key", "llm_api_base", "llm_model",
    "llm_fallback_api_key", "llm_fallback_api_base", "llm_fallback_model",
    "vision_api_key", "vision_api_base", "vision_model",
    "qwen_api_key", "qwen_api_base", "qwen_model",
    "runninghub_llm_api_base", "runninghub_llm_model",
    "image_api_key", "image_api_base",
    "image_endpoint", "image_to_image_endpoint", "image_to_image_alt_endpoint",
    "minimax_api_key", "minimax_api_base",
    "minimax_llm_api_base", "minimax_llm_model",
    "prompt_detail_mode",
    "ark_api_key", "ark_api_base", "ark_video_model", "ark_video_price_per_mtok",
    "runninghub_cn_video_api_key", "runninghub_cn_video_api_base", "runninghub_cn_video_model",
    "storage_backend", "cos_secret_id", "cos_secret_key", "cos_bucket", "cos_region",
]
for _k in _field_names:
    if _json_override.get(_k):
        setattr(settings, _k, _json_override[_k])
