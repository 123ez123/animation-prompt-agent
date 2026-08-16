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

ASSET_GEN_SYSTEM_PROMPT_V2 = (
    "ASSET_PROMPT_SYSTEM_V2\n"
    "你是影视动画资产参考图提示词设计师。请根据资产信息和故事上下文，用中文写一条可直接用于生图的 prompt。\n\n"
    "硬性总规则：\n"
    "- 只输出最终 prompt，不要解释，不要代码块，不要编号列表。\n"
    "- 画面绝对不能出现任何文字、标签、标题、编号、水印、签名、UI、标尺、注释线、箭头或说明框。\n"
    "- 资产图必须是固定版式的生产参考图，不要做海报、剧照、宣传图或氛围插画。\n"
    "- 必须是高端 3D 动画电影质感：PBR 材质、真实体积光、全局光照、柔和棚拍或电影级布光、清晰三维体积、可读厚度和真实阴影。\n"
    "- 禁止二维动画、赛璐璐、扁平插画、漫画线稿、手绘草图、水彩、油画、厚涂概念插画、平面卡通、Q版、贴纸风、低多边形玩具感。\n"
    "- 锁定故事设定中的身份、比例、材质、时代、职业、环境逻辑和关键道具；不要生成与故事无关的通用 stock 概念图。\n"
    "- 纯色或极简背景只用于角色、道具、载具参考板；场景资产必须服务故事地点，展示可用于分镜和运镜的空间结构。\n\n"
    "关键构图要求：\n{type_layout}\n\n"
    "输出 prompt 必须包含：资产名称、故事功能、固定版式、主体外观/材质/比例、背景要求、灯光要求、禁止文字标签。"
)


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
    # Qwen / 通义千问 (多模态，含图片消息的兜底 + 看图理解)
    qwen_api_key: str = ""
    qwen_api_base: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    qwen_model: str = "qwen3.8-max"
    # Runninghub 图片生成（默认 GPT Image 2.0 经济版）
    image_api_key: str = ""
    image_api_base: str = "https://www.runninghub.ai"
    image_endpoint: str = "rhart-image-g-2/text-to-image"                   # 文生图（GPT Image 2.0 低价）
    image_to_image_endpoint: str = "rhart-image-g-2/image-to-image"         # 图生图（GPT Image 2.0 低价）
    image_to_image_alt_endpoint: str = "rhart-image-n-pro/text-to-image"    # 图生图备选（PRO 品质）
    # MiniMax 音色设计
    minimax_api_key: str = ""
    minimax_api_base: str = "https://api.minimaxi.com"
    # MiniMax M3 LLM（多模态默认主模型，复用 minimax_api_key）
    minimax_llm_api_base: str = "https://api.minimaxi.com/v1"
    minimax_llm_model: str = "MiniMax-M3"
    # 视频提示词生成详情模式（auto / 精简 / 标准 / 电影）
    prompt_detail_mode: str = "电影"
    # 火山方舟 Seedance 视频生成
    ark_api_key: str = ""
    ark_api_base: str = "https://ark.cn-beijing.volces.com/api/v3"
    ark_video_model: str = "doubao-seedance-2-0-mini-260615"
    ark_video_price_per_mtok: float = 9.2
    # 资产概念图生成
    asset_gen_style: str = "高端 3D 动画电影资产参考图，PBR 材质，电影级布光，真实三维体积，非二维插画"  # 资产概念图默认视觉风格
    asset_gen_system_prompt: str = ASSET_GEN_SYSTEM_PROMPT_V2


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


def _asset_prompt_or_builtin(saved_prompt: str = "") -> str:
    """旧版资产提示词会导致文字标签和排版漂移，自动回退到新版内置模板。"""
    return saved_prompt if "ASSET_PROMPT_SYSTEM_V2" in saved_prompt else ASSET_GEN_SYSTEM_PROMPT_V2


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
    from ..services.ai_clients import llm_client, vision_client, image_gen_client, voice_design_client, ark_video_client
    return {
        "llm_ready": llm_client.is_configured,
        "minimax_llm_ready": bool(settings.minimax_api_key),
        "vision_ready": vision_client.is_configured,
        "qwen_ready": bool(settings.qwen_api_key),
        "image_ready": image_gen_client.is_configured,
        "voice_ready": voice_design_client.is_configured,
        "ark_video_ready": ark_video_client.is_configured,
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
        qwen_api_key=_mask_key(saved.get("qwen_api_key", "") or settings.qwen_api_key),
        qwen_api_base=saved.get("qwen_api_base") or settings.qwen_api_base,
        qwen_model=saved.get("qwen_model") or settings.qwen_model,
        image_api_key=_mask_key(saved.get("image_api_key", "") or settings.image_api_key),
        image_api_base=saved.get("image_api_base") or settings.image_api_base,
        image_endpoint=saved.get("image_endpoint") or settings.image_endpoint,
        image_to_image_endpoint=saved.get("image_to_image_endpoint") or settings.image_to_image_endpoint,
        image_to_image_alt_endpoint=saved.get("image_to_image_alt_endpoint") or settings.image_to_image_alt_endpoint,
        minimax_api_key=_mask_key(saved.get("minimax_api_key", "") or settings.minimax_api_key),
        minimax_api_base=saved.get("minimax_api_base") or settings.minimax_api_base,
        minimax_llm_api_base=saved.get("minimax_llm_api_base") or settings.minimax_llm_api_base,
        minimax_llm_model=saved.get("minimax_llm_model") or settings.minimax_llm_model,
        prompt_detail_mode=saved.get("prompt_detail_mode") or settings.prompt_detail_mode,
        ark_api_key=_mask_key(saved.get("ark_api_key", "") or settings.ark_api_key),
        ark_api_base=saved.get("ark_api_base") or settings.ark_api_base,
        ark_video_model=saved.get("ark_video_model") or settings.ark_video_model,
        ark_video_price_per_mtok=float(saved.get("ark_video_price_per_mtok") or settings.ark_video_price_per_mtok),
        asset_gen_style=saved.get("asset_gen_style") or "高端 3D 动画电影资产参考图，PBR 材质，电影级布光，真实三维体积，非二维插画",
        asset_gen_system_prompt=_asset_prompt_or_builtin(saved.get("asset_gen_system_prompt", "")),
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
        "qwen_api_key": resolve(body.qwen_api_key, "qwen_api_key", settings.qwen_api_key),
        "qwen_api_base": body.qwen_api_base,
        "qwen_model": body.qwen_model,
        "image_api_key": resolve(body.image_api_key, "image_api_key", settings.image_api_key),
        "image_api_base": body.image_api_base,
        "image_endpoint": body.image_endpoint,
        "image_to_image_endpoint": body.image_to_image_endpoint,
        "image_to_image_alt_endpoint": body.image_to_image_alt_endpoint,
        "minimax_api_key": resolve(body.minimax_api_key, "minimax_api_key", settings.minimax_api_key),
        "minimax_api_base": body.minimax_api_base,
        "minimax_llm_api_base": body.minimax_llm_api_base,
        "minimax_llm_model": body.minimax_llm_model,
        "prompt_detail_mode": body.prompt_detail_mode,
        "ark_api_key": resolve(body.ark_api_key, "ark_api_key", settings.ark_api_key),
        "ark_api_base": body.ark_api_base,
        "ark_video_model": body.ark_video_model,
        "ark_video_price_per_mtok": body.ark_video_price_per_mtok,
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
