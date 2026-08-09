"""应用设置路由 — 三个独立 API 配置 + Skill 文档管理。"""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter
from pydantic import BaseModel

from ..config import settings

router = APIRouter(prefix="/api/settings", tags=["settings"])

SETTINGS_FILE = settings.data_dir / "settings.json"
SKILL_FILE = settings.data_dir / "prompt_skill.md"

_BUILTIN_SKILL = Path(__file__).resolve().parents[3] / "prompts" / "prompt_skill.md"


class AppSettings(BaseModel):
    # Kimi LLM (primary)
    llm_api_key: str = ""
    llm_api_base: str = "https://api.kimi.com/coding/v1"
    llm_model: str = "kimi-for-coding"
    # DeepSeek LLM (fallback)
    llm_fallback_api_key: str = ""
    llm_fallback_api_base: str = "https://api.deepseek.com/v1"
    llm_fallback_model: str = "deepseek-chat"
    # Kimi Vision (multimodal, same API as LLM)
    vision_api_key: str = ""
    vision_api_base: str = "https://api.kimi.com/coding/v1"
    vision_model: str = "kimi-for-coding"
    # Runninghub 图片生成（默认最便宜的全能图片V2）
    image_api_key: str = ""
    image_api_base: str = "https://www.runninghub.ai"
    image_endpoint: str = "rhart-image-n-g31-flash/text-to-image"           # 文生图（最便宜）
    image_to_image_endpoint: str = "rhart-image-n-g31-flash/image-to-image" # 图生图（最便宜）
    image_to_image_alt_endpoint: str = "rhart-image-n-pro/text-to-image"    # 图生图备选（PRO 品质）
    # 资产概念图生成
    asset_gen_style: str = "3D 渲染风格"                                    # 资产概念图默认视觉风格
    asset_gen_system_prompt: str = (
        "你是专业的动画概念设计师。请根据资产信息，用中文写一条 text-to-image prompt，"
        "用于生成 {style} 的概念设计图。\n\n"
        "关键构图要求：\n{type_layout}\n\n"
        "额外要求：\n"
        "- 中文提示词，适合 Flux / Kolors 等支持中文的生图模型\n"
        "- 突出设计细节，材质，比例，氛围\n"
        "- 纯色或简洁背景（concept art / reference sheet 风格）\n"
        "- 约 80-150 字\n"
        "- 只输出提示词文本，不要加引号，代码块或解释"
    )


def _load_from_file() -> dict:
    if SETTINGS_FILE.exists():
        try:
            return json.loads(SETTINGS_FILE.read_text("utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    return {}


def _save_to_file(data: dict) -> None:
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")


def _mask_key(key: str) -> str:
    if key and len(key) > 8:
        return key[:4] + "*" * (len(key) - 8) + key[-4:]
    return key


def load_skill_text() -> str:
    """读取当前 Skill 文档内容（带内存缓存）。"""
    global _skill_cache
    if _skill_cache is not None:
        return _skill_cache
    if SKILL_FILE.exists():
        _skill_cache = SKILL_FILE.read_text("utf-8")
    elif _BUILTIN_SKILL.exists():
        _skill_cache = _BUILTIN_SKILL.read_text("utf-8")
    else:
        _skill_cache = ""
    return _skill_cache


def _clear_skill_cache():
    """清除 Skill 缓存（保存新 Skill 后调用）。"""
    global _skill_cache
    _skill_cache = None


_skill_cache: str | None = None


def _get_service_status() -> dict:
    """返回各服务配置状态。"""
    from ..services.ai_clients import llm_client, vision_client, image_gen_client
    return {
        "llm_ready": llm_client.is_configured,
        "vision_ready": vision_client.is_configured,
        "image_ready": image_gen_client.is_configured,
    }


@router.get("")
def get_settings() -> AppSettings:
    """读取当前设置（API Key 脱敏）。"""
    saved = _load_from_file()
    return AppSettings(
        llm_api_key=_mask_key(saved.get("llm_api_key", "") or settings.llm_api_key),
        llm_api_base=saved.get("llm_api_base") or settings.llm_api_base,
        llm_model=saved.get("llm_model") or settings.llm_model,
        llm_fallback_api_key=_mask_key(saved.get("llm_fallback_api_key", "") or settings.llm_fallback_api_key),
        llm_fallback_api_base=saved.get("llm_fallback_api_base") or settings.llm_fallback_api_base,
        llm_fallback_model=saved.get("llm_fallback_model") or settings.llm_fallback_model,
        vision_api_key=_mask_key(saved.get("vision_api_key", "") or settings.vision_api_key),
        vision_api_base=saved.get("vision_api_base") or settings.vision_api_base,
        vision_model=saved.get("vision_model") or settings.vision_model,
        image_api_key=_mask_key(saved.get("image_api_key", "") or settings.image_api_key),
        image_api_base=saved.get("image_api_base") or settings.image_api_base,
        image_endpoint=saved.get("image_endpoint") or settings.image_endpoint,
        image_to_image_endpoint=saved.get("image_to_image_endpoint") or settings.image_to_image_endpoint,
        image_to_image_alt_endpoint=saved.get("image_to_image_alt_endpoint") or settings.image_to_image_alt_endpoint,
        asset_gen_style=saved.get("asset_gen_style") or "3D 渲染风格",
        asset_gen_system_prompt=saved.get("asset_gen_system_prompt") or (
            "你是专业的动画概念设计师。请根据资产信息，用中文写一条 text-to-image prompt，"
            "用于生成 {style} 的概念设计图。\n\n"
            "关键构图要求：\n{type_layout}\n\n"
            "额外要求：\n"
            "- 中文提示词，适合 Flux / Kolors 等支持中文的生图模型\n"
            "- 突出设计细节，材质，比例，氛围\n"
            "- 纯色或简洁背景（concept art / reference sheet 风格）\n"
            "- 约 80-150 字\n"
            "- 只输出提示词文本，不要加引号，代码块或解释"
        ),
    )


@router.get("/status")
def get_service_status():
    """返回各 AI 服务配置状态。"""
    return _get_service_status()


@router.put("")
def update_settings(body: AppSettings) -> AppSettings:
    """保存设置。脱敏 Key 保留原值。"""
    saved = _load_from_file()

    def resolve(new_val: str, saved_key: str, env_val: str) -> str:
        if new_val and "****" in new_val:
            return saved.get(saved_key, "") or env_val
        return new_val

    data = {
        "llm_api_key": resolve(body.llm_api_key, "llm_api_key", settings.llm_api_key),
        "llm_api_base": body.llm_api_base,
        "llm_model": body.llm_model,
        "llm_fallback_api_key": resolve(body.llm_fallback_api_key, "llm_fallback_api_key", settings.llm_fallback_api_key),
        "llm_fallback_api_base": body.llm_fallback_api_base,
        "llm_fallback_model": body.llm_fallback_model,
        "vision_api_key": resolve(body.vision_api_key, "vision_api_key", settings.vision_api_key),
        "vision_api_base": body.vision_api_base,
        "vision_model": body.vision_model,
        "image_api_key": resolve(body.image_api_key, "image_api_key", settings.image_api_key),
        "image_api_base": body.image_api_base,
        "image_endpoint": body.image_endpoint,
        "image_to_image_endpoint": body.image_to_image_endpoint,
        "image_to_image_alt_endpoint": body.image_to_image_alt_endpoint,
        "asset_gen_style": body.asset_gen_style,
        "asset_gen_system_prompt": body.asset_gen_system_prompt,
    }
    _save_to_file(data)

    # 动态更新内存 settings
    for k, v in data.items():
        setattr(settings, k, v)

    return get_settings()


# ── Skill 文档 ──

class SkillDoc(BaseModel):
    content: str


@router.get("/skill")
def get_skill() -> SkillDoc:
    return SkillDoc(content=load_skill_text())


@router.put("/skill")
def update_skill(body: SkillDoc) -> SkillDoc:
    SKILL_FILE.parent.mkdir(parents=True, exist_ok=True)
    SKILL_FILE.write_text(body.content, "utf-8")
    _clear_skill_cache()
    return SkillDoc(content=body.content)
