"""应用设置路由 — 三个独立 API 配置 + Skill 文档管理。"""
from __future__ import annotations

import json
import re
import httpx
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..config import settings
from ..services.auth import require_admin

router = APIRouter(prefix="/api/settings", tags=["settings"], dependencies=[Depends(require_admin)])

SETTINGS_FILE = settings.data_dir / "settings.json"
SKILL_FILE = settings.data_dir / "prompt_skill.md"
DIRECTING_SKILLS_FILE = settings.data_dir / "directing_skills.json"
VIDEO_PROMPT_SKILLS_FILE = settings.data_dir / "video_prompt_skills.json"
ART_DIRECTION_SKILLS_FILE = settings.data_dir / "art_direction_skills.json"
ASSET_STYLE_SKILLS_FILE = settings.data_dir / "asset_style_skills.json"


def _resolve_secret_value(new_value: str, saved_value: str, env_value: str) -> str:
    """设置页未挂载的标签会提交空值；空值和脱敏值都必须保留原密钥。"""
    value = str(new_value or "").strip()
    if not value or "****" in value:
        return str(saved_value or env_value or "")
    return new_value

# settings.py 位于 backend/app/routers/；主动画 Skill 位于 backend/prompts/。
# 这里不能指向仓库根目录的 prompts/，否则 data/ 里还没有用户覆盖文件时会静默得到空 Skill。
_BUILTIN_SKILL = Path(__file__).resolve().parents[2] / "prompts" / "prompt_skill.md"

# 旧的主 Seedance Skill 继续作为“动画制作”默认值，确保已有项目不受影响。
LIVE_ACTION_VIDEO_PROMPT_SKILL = """# 实拍电影视频提示词 Skill

你是实拍影视视频提示词设计师。将剧本、确认后的导演阐述和参考资产转化为可执行的视频生成提示词。

硬规则：
- 输出中文、结构清晰、只写最终视频提示词，不写分析过程。
- 剧本锁定人物、事件、对白、地点、时间、关系和结果；导演阐述决定景别、镜头角度、运镜、调度、表演、光线和节奏。
- 已关联参考图锁定人物身份、脸部特征、年龄感、服装、发型、场景、道具和空间位置；必须在提示词中写清各资产引用与可见特征。
- 画面目标是可信实拍电影质感：真实摄影机、自然肤质与皮肤细节、符合场景的光源、物理可信的材质、景深和运动模糊；禁止写成三维动画、动漫、插画、玩具或游戏 CG。
- 人物表演要生活化、可拍摄：眼神、呼吸、停顿、重心、手部和视线都有明确动机；不要无理由夸张表情或镜头炫技。
- 多人和室内场景必须明确屏幕左右、前后景、门窗桌椅等地标、朝向、距离与移动路径，保持连续镜头之间的空间一致。
- 时长、资产引用、音色引用与音频规则是硬约束，禁止自行修改。
"""

_BUILTIN_VIDEO_PROMPT_SKILLS = [
    {"id": "live-action", "name": "实拍电影（基础版）", "description": "强调真实摄影、自然表演、人物肤质和物理可信的实拍质感。", "content": LIVE_ACTION_VIDEO_PROMPT_SKILL},
]

# 美术定调提示词起草的默认「美术指导」写法（与旧版硬编码 system 一致，保证旧项目不受影响）。
ART_DIRECTION_DEFAULT_SYSTEM = (
    "你是动画项目的美术指导。根据剧本与已确定的视觉资产，为一个场景写一段「美术定调提示词」。"
    "只写该场景的光位、主色调、色温、对比度、空气/氛围、人物如何融入环境；"
    "不写分镜、机位、景别、剪辑、对白或具体动作。输出中文，100 字以内，不要解释。"
)

_BUILTIN_ART_DIRECTION_SKILLS = [
    {
        "id": "default",
        "name": "默认美术指导",
        "description": "从剧本与资产推导场景的光位、主色调、色温、对比度与空气氛围，输出 100 字以内的中文定调提示词。",
        "content": ART_DIRECTION_DEFAULT_SYSTEM,
    },
]

# 截图反推的默认资产风格：保持角色、道具和载具在同一部作品中有统一的三维动画资产板语言。
ASSET_STYLE_DEFAULT = """- 采用高完成度、明亮干净的少儿向风格化三维动画渲染：视觉亲和、活泼、温暖，造型轮廓圆润清晰，形体简洁饱满，细节精致但不脏乱；拒绝写实摄影感、粗粝写实、厚重末世感和低清游戏资产感。
- 整体呈现柔和、可爱的动画质感：表情和视觉氛围自然友好，表面过渡平滑，边缘带适度圆角与柔光；不要真人皮肤毛孔、硬朗军事写实感或僵硬蜡像感。
- 材质为干净、细腻、可读的动画 PBR：塑胶、树脂、金属、布料、木材和玻璃都有清楚的边缘、高光、厚度与轻微接触阴影；整体表面平整、色块纯净，避免过度脏污、颗粒噪点、锈蚀和杂乱纹理。
- 色彩明快且控制统一：使用清晰的主色与少量对比点缀，整体中高明度、中高饱和；白色与浅色保持通透，深色保持干净层次，不使用灰暗、发黄、浑浊或过度电影调色。
- 光线采用柔和高键的动画棚拍或日光效果：大面积柔光、轻微轮廓光、柔和环境反射和干净的地面接触阴影，画面通透、无脏灰、无强烈硬阴影；场景仍按原有剧情光线要求执行。
- 禁止二维插画、赛璐璐、漫画线稿、照片级真人、恐怖写实、低多边形、廉价塑料玩具感、过强磨皮滤镜和杂乱背景；不得出现文字、标签、编号、水印、箭头、尺寸线、UI 或说明框。
"""

_BUILTIN_ASSET_STYLE_SKILLS = [
    {
        "id": "cinematic-stylized-3d",
        "name": "KS4 明亮少儿风格化 3D（当前）",
        "description": "基于 KS4_E06 已上传资产反推：明亮、干净、亲和的少儿向风格化 3D 动画视觉；只约束风格。",
        "content": ASSET_STYLE_DEFAULT,
        "built_in": True,
    },
]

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
    # RunningHub LLM（API Key 复用 image_api_key）
    runninghub_llm_api_base: str = "https://llm.runninghub.ai/v1"
    runninghub_llm_model: str = "google/gemini-3.7-flash"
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


def list_video_prompt_skills() -> list[dict]:
    """动画主 Skill + 可扩展实拍/自定义库，均可在设置中编辑。"""
    return [{
        "id": "animation",
        "name": "动画制作（当前）",
        "description": "当前主 Seedance Skill，适合三维动画、二维动画和风格化动画项目。",
        "content": load_skill_text(),
        "built_in": True,
    }, *_load_custom_video_prompt_skills()]


def load_video_prompt_skill(skill_id: str = "") -> str:
    """按项目选择视频提示词写法；未知值回退动画，保证旧项目可继续生成。"""
    for skill in _load_custom_video_prompt_skills():
        if skill.get("id") == skill_id:
            return str(skill.get("content", "")) or load_skill_text()
    return load_skill_text()


def _load_custom_video_prompt_skills() -> list[dict]:
    """实拍与用户新增 Skill 保存在本地数据目录，动画主 Skill 保持旧文件兼容。"""
    if not VIDEO_PROMPT_SKILLS_FILE.exists():
        VIDEO_PROMPT_SKILLS_FILE.parent.mkdir(parents=True, exist_ok=True)
        VIDEO_PROMPT_SKILLS_FILE.write_text(json.dumps(_BUILTIN_VIDEO_PROMPT_SKILLS, ensure_ascii=False, indent=2), "utf-8")
        return [dict(item) for item in _BUILTIN_VIDEO_PROMPT_SKILLS]
    try:
        data = json.loads(VIDEO_PROMPT_SKILLS_FILE.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return [dict(item) for item in _BUILTIN_VIDEO_PROMPT_SKILLS]
    return data if isinstance(data, list) else [dict(item) for item in _BUILTIN_VIDEO_PROMPT_SKILLS]


def _save_custom_video_prompt_skills(items: list[dict]) -> None:
    VIDEO_PROMPT_SKILLS_FILE.parent.mkdir(parents=True, exist_ok=True)
    VIDEO_PROMPT_SKILLS_FILE.write_text(json.dumps(items, ensure_ascii=False, indent=2), "utf-8")


def _load_art_direction_skills() -> list[dict]:
    """读取美术指导 Skill 库；首次使用写入可编辑的中文内置模板。"""
    if not ART_DIRECTION_SKILLS_FILE.exists():
        ART_DIRECTION_SKILLS_FILE.parent.mkdir(parents=True, exist_ok=True)
        ART_DIRECTION_SKILLS_FILE.write_text(json.dumps(_BUILTIN_ART_DIRECTION_SKILLS, ensure_ascii=False, indent=2), "utf-8")
        return [dict(item) for item in _BUILTIN_ART_DIRECTION_SKILLS]
    try:
        data = json.loads(ART_DIRECTION_SKILLS_FILE.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return [dict(item) for item in _BUILTIN_ART_DIRECTION_SKILLS]
    return data if isinstance(data, list) else [dict(item) for item in _BUILTIN_ART_DIRECTION_SKILLS]


def _save_art_direction_skills(items: list[dict]) -> None:
    ART_DIRECTION_SKILLS_FILE.parent.mkdir(parents=True, exist_ok=True)
    ART_DIRECTION_SKILLS_FILE.write_text(json.dumps(items, ensure_ascii=False, indent=2), "utf-8")


def load_art_direction_skill(skill_id: str = "") -> str:
    """按项目选择美术指导写法；未知值回退默认，保证旧项目可继续生成。"""
    for skill in _load_art_direction_skills():
        if skill.get("id") == skill_id:
            return str(skill.get("content", "")) or ART_DIRECTION_DEFAULT_SYSTEM
    return ART_DIRECTION_DEFAULT_SYSTEM


def _load_asset_style_skills() -> list[dict]:
    """资产风格 Skill 库。内置项始终保留，确保删除自定义项后仍可稳定生成。"""
    if not ASSET_STYLE_SKILLS_FILE.exists():
        ASSET_STYLE_SKILLS_FILE.parent.mkdir(parents=True, exist_ok=True)
        ASSET_STYLE_SKILLS_FILE.write_text(json.dumps(_BUILTIN_ASSET_STYLE_SKILLS, ensure_ascii=False, indent=2), "utf-8")
        return [dict(item) for item in _BUILTIN_ASSET_STYLE_SKILLS]
    try:
        data = json.loads(ASSET_STYLE_SKILLS_FILE.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return [dict(item) for item in _BUILTIN_ASSET_STYLE_SKILLS]
    items = data if isinstance(data, list) else []
    # 旧文件或用户误删内置项时，自动补回默认项。
    if not any(item.get("id") == "cinematic-stylized-3d" for item in items):
        items = [dict(_BUILTIN_ASSET_STYLE_SKILLS[0]), *items]
        _save_asset_style_skills(items)
    return items


def _save_asset_style_skills(items: list[dict]) -> None:
    ASSET_STYLE_SKILLS_FILE.parent.mkdir(parents=True, exist_ok=True)
    ASSET_STYLE_SKILLS_FILE.write_text(json.dumps(items, ensure_ascii=False, indent=2), "utf-8")


def load_asset_style_skill(skill_id: str = "") -> str:
    """读取项目选中的资产风格；不存在时回退截图反推的默认风格。"""
    for skill in _load_asset_style_skills():
        if skill.get("id") == skill_id:
            return str(skill.get("content", "")).strip() or ASSET_STYLE_DEFAULT
    return ASSET_STYLE_DEFAULT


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
        "runninghub_llm_ready": bool(settings.image_api_key),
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
        runninghub_llm_api_base=saved.get("runninghub_llm_api_base") or settings.runninghub_llm_api_base,
        runninghub_llm_model=saved.get("runninghub_llm_model") or settings.runninghub_llm_model,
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


@router.get("/runninghub-models")
async def get_runninghub_models():
    """读取 RunningHub LLM 网关当前可用模型，失败时返回默认模型。"""
    fallback = [settings.runninghub_llm_model]
    if not settings.image_api_key:
        return {"models": fallback, "live": False, "message": "请先配置 RunningHub Enterprise-Shared API Key"}

    url = settings.runninghub_llm_api_base.rstrip("/") + "/models"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=8.0)) as client:
            response = await client.get(
                url,
                headers={"Authorization": f"Bearer {settings.image_api_key}"},
            )
            response.raise_for_status()
            payload = response.json()
        models = sorted({
            str(item.get("id", "")).strip()
            for item in payload.get("data", [])
            if isinstance(item, dict) and item.get("id")
        })
        if settings.runninghub_llm_model not in models:
            models.insert(0, settings.runninghub_llm_model)
        return {"models": models or fallback, "live": bool(models), "message": ""}
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        return {"models": fallback, "live": False, "message": f"模型列表读取失败：{type(exc).__name__}"}


@router.put("")
def update_settings(body: AppSettings) -> AppSettings:
    """保存设置。脱敏 Key 保留原值。"""
    saved = _load_from_file()

    def resolve(new_val: str, saved_key: str, env_val: str) -> str:
        return _resolve_secret_value(new_val, saved.get(saved_key, ""), env_val)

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
        "runninghub_llm_api_base": body.runninghub_llm_api_base,
        "runninghub_llm_model": body.runninghub_llm_model,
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


class DirectingSkillDoc(BaseModel):
    id: str
    name: str
    description: str = ""
    content: str


class DirectingSkillCreate(BaseModel):
    name: str
    description: str = ""
    content: str = ""


class VideoPromptSkillDoc(BaseModel):
    id: str
    name: str
    description: str = ""
    content: str
    built_in: bool = False


class VideoPromptSkillCreate(BaseModel):
    name: str
    description: str = ""
    content: str = ""


class ArtDirectionSkillDoc(BaseModel):
    id: str
    name: str
    description: str = ""
    content: str


class ArtDirectionSkillCreate(BaseModel):
    name: str
    description: str = ""
    content: str = ""


class AssetStyleSkillDoc(BaseModel):
    id: str
    name: str
    description: str = ""
    content: str
    built_in: bool = False


class AssetStyleSkillCreate(BaseModel):
    name: str
    description: str = ""
    content: str = ""


_BUILTIN_DIRECTING_SKILLS = [
    {
        "id": "suspense-information-control",
        "name": "悬疑信息控制",
        "description": "用遮挡、视线和空间留白控制信息揭示。",
        "content": """# 悬疑信息控制
适用范围：摄影、构图、表演、剪辑节奏。
- 先让观众看见人物的反应或不安，再有限度展示原因；关键来源可用门缝、反射、前景遮挡或画外声保留。
- 构图保留可疑空白区和明确视线方向；镜头缓慢推进或克制横移，不用无动机的快速摇镜。
- 表演收敛：紧张通过停顿、呼吸、手指和眼神完成，不用夸张表情抢走悬念。
- 每段只揭示一个新增信息，结尾停在可读但未完全解释的状态。
禁止：改变剧情事实、时长、资产引用、输出结构或音频硬规则。""",
    },
    {
        "id": "restrained-realism",
        "name": "克制现实主义",
        "description": "自然调度与微表情，避免刻意炫技。",
        "content": """# 克制现实主义
适用范围：摄影、构图、表演、光线、节奏。
- 摄影优先观察人物关系：中近景与稳定机位为主，运镜只跟随明确动作或情绪变化。
- 表演保持生活化，情绪由呼吸、停顿、视线回避、手部小动作和说话速度变化表现。
- 光线遵循场景真实光源，色彩克制，环境保留生活痕迹；不使用无理由的强特效或夸张姿态。
- 镜头切换服务信息和反应，留出理解与沉默的节拍。
禁止：改变剧情事实、时长、资产引用、输出结构或音频硬规则。""",
    },
    {
        "id": "epic-spatial-staging",
        "name": "史诗空间调度",
        "description": "用尺度、地形和人物站位建立宏大叙事。",
        "content": """# 史诗空间调度
适用范围：摄影、构图、调度、光线、节奏。
- 新空间先用功能性全景建立地形、边界、主体尺度与行动方向，再进入人物反应或关键动作。
- 人物、载具和建筑必须有清楚前中后景层次与地面接触点；运动路径从起点到落点可读。
- 运镜保持单一主行为：缓慢推进、平移跟随、升降揭示或环绕其一，不在一镜内堆叠多种复杂运动。
- 表演以明确重心、停顿和群体站位呈现力量关系；光线强调轮廓、纵深与环境尺度。
禁止：改变剧情事实、时长、资产引用、输出结构或音频硬规则。""",
    },
    {
        "id": "kinetic-pursuit",
        "name": "动感追踪调度",
        "description": "适合追逐、逃跑、救援和高能行动。",
        "content": """# 动感追踪调度
适用范围：摄影、构图、动作节奏、表演。
- 先明确追逐双方的相对位置、方向和目标，再让镜头跟随一个清楚的主动作路径。
- 运镜使用贴身跟拍、侧向平移或前后追随之一；镜头运动与人物速度一致，避免无依据的乱晃。
- 动作分为起势、推进、接触或转折、结果四个可读阶段；每段结束留下稳定的最终站位。
- 表演强调重心、呼吸、反应和障碍物互动，镜头只突出一个关键风险点。
禁止：改变剧情事实、时长、资产引用、输出结构或音频硬规则。""",
    },
    {
        "id": "emotional-micro-performance",
        "name": "情绪微表情表演",
        "description": "用眼神、呼吸与细微动作承载情绪转折。",
        "content": """# 情绪微表情表演
适用范围：表演、构图、摄影、节奏。
- 景别优先服务情绪证据：需要读眼神时用近景或特写，需要读关系压力时保留双人空间。
- 每段只完成一个清楚情绪变化，例如强撑到动摇、警觉到确认、冷静到失控；变化必须在表情、呼吸、姿态或语速上可见。
- 镜头运动极少且有动机，可在情绪临界点缓慢靠近；不要用快速剪辑替代表演。
- 环境声和停顿为情绪留白服务，结尾停在可被下一段承接的表情或站位。
禁止：改变剧情事实、时长、资产引用、输出结构或音频硬规则。""",
    },
]


def _load_directing_skills() -> list[dict]:
    """读取风格 Skill 库；首次使用写入可编辑的中文内置模板。"""
    if not DIRECTING_SKILLS_FILE.exists():
        DIRECTING_SKILLS_FILE.parent.mkdir(parents=True, exist_ok=True)
        DIRECTING_SKILLS_FILE.write_text(json.dumps(_BUILTIN_DIRECTING_SKILLS, ensure_ascii=False, indent=2), "utf-8")
        return [dict(item) for item in _BUILTIN_DIRECTING_SKILLS]
    try:
        data = json.loads(DIRECTING_SKILLS_FILE.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return [dict(item) for item in _BUILTIN_DIRECTING_SKILLS]
    return data if isinstance(data, list) else [dict(item) for item in _BUILTIN_DIRECTING_SKILLS]


def _save_directing_skills(items: list[dict]) -> None:
    DIRECTING_SKILLS_FILE.parent.mkdir(parents=True, exist_ok=True)
    DIRECTING_SKILLS_FILE.write_text(json.dumps(items, ensure_ascii=False, indent=2), "utf-8")


def get_directing_skill(skill_id: str) -> dict | None:
    if not skill_id:
        return None
    return next((item for item in _load_directing_skills() if item.get("id") == skill_id), None)


def compose_prompt_skill(base_skill: str, directing_skill_id: str = "") -> str:
    """主 Seedance Skill 始终在前；风格 Skill 只作为受限的导演方法叠加。"""
    selected = get_directing_skill(directing_skill_id)
    if not selected:
        return base_skill
    return f"""{base_skill}

\n# 可选导演方法（次级规则）
名称：{selected.get('name', '未命名风格')}
{selected.get('content', '')}

该导演方法只能影响摄影、构图、调度、表演、节奏、光线和氛围。它与主 Seedance Skill、平台能力、时长、资产引用、音频硬规则或剧情事实冲突时，一律以主 Seedance Skill 和剧情事实为准。"""


@router.get("/skill")
def get_skill() -> SkillDoc:
    return SkillDoc(content=load_skill_text())


@router.put("/skill")
def update_skill(body: SkillDoc) -> SkillDoc:
    SKILL_FILE.parent.mkdir(parents=True, exist_ok=True)
    SKILL_FILE.write_text(body.content, "utf-8")
    _clear_skill_cache()
    return SkillDoc(content=body.content)


@router.get("/video-prompt-skills")
def get_video_prompt_skills() -> list[VideoPromptSkillDoc]:
    return [VideoPromptSkillDoc(**item) for item in list_video_prompt_skills()]


@router.put("/video-prompt-skills/{skill_id}")
def update_video_prompt_skill(skill_id: str, body: VideoPromptSkillDoc) -> VideoPromptSkillDoc:
    """编辑动画主 Skill 或实拍/自定义视频生成 Skill。"""
    if body.id != skill_id:
        raise HTTPException(400, "Skill id 不可修改")
    if skill_id == "animation":
        SKILL_FILE.parent.mkdir(parents=True, exist_ok=True)
        SKILL_FILE.write_text(body.content, "utf-8")
        _clear_skill_cache()
        return VideoPromptSkillDoc(
            id="animation", name="动画制作（当前）",
            description="当前主 Seedance Skill，适合三维动画、二维动画和风格化动画项目。",
            content=load_skill_text(), built_in=True,
        )
    items = _load_custom_video_prompt_skills()
    index = next((i for i, item in enumerate(items) if item.get("id") == skill_id), None)
    if index is None:
        raise HTTPException(404, "视频生成 Skill 不存在")
    items[index] = {**body.model_dump(), "built_in": skill_id == "live-action"}
    _save_custom_video_prompt_skills(items)
    return VideoPromptSkillDoc(**items[index])


@router.post("/video-prompt-skills")
def create_video_prompt_skill(body: VideoPromptSkillCreate) -> VideoPromptSkillDoc:
    """新增自定义视频生成 Skill，新增后会立即出现在提示词页的选择器中。"""
    items = _load_custom_video_prompt_skills()
    stem = re.sub(r"[^a-z0-9]+", "-", body.name.lower()).strip("-") or "custom-video"
    skill_id = stem
    number = 2
    existing = {"animation", *(str(item.get("id", "")) for item in items)}
    while skill_id in existing:
        skill_id = f"{stem}-{number}"
        number += 1
    item = VideoPromptSkillDoc(
        id=skill_id,
        name=body.name.strip() or "未命名视频 Skill",
        description=body.description.strip(),
        content=body.content.strip() or "# 自定义视频生成 Skill\n\n- 写清画面风格、摄影、表演和必须遵守的生成规则。\n",
        built_in=False,
    )
    items.append(item.model_dump())
    _save_custom_video_prompt_skills(items)
    return item


@router.get("/directing-skills")
def list_directing_skills() -> list[DirectingSkillDoc]:
    return [DirectingSkillDoc(**item) for item in _load_directing_skills()]


@router.put("/directing-skills/{skill_id}")
def update_directing_skill(skill_id: str, body: DirectingSkillDoc) -> DirectingSkillDoc:
    if body.id != skill_id:
        raise HTTPException(400, "Skill id 不可修改")
    items = _load_directing_skills()
    index = next((i for i, item in enumerate(items) if item.get("id") == skill_id), None)
    if index is None:
        raise HTTPException(404, "风格 Skill 不存在")
    items[index] = body.model_dump()
    _save_directing_skills(items)
    return body


@router.post("/directing-skills")
def create_directing_skill(body: DirectingSkillCreate) -> DirectingSkillDoc:
    items = _load_directing_skills()
    stem = re.sub(r"[^a-z0-9]+", "-", body.name.lower()).strip("-") or "custom-style"
    skill_id = stem
    number = 2
    existing = {str(item.get("id", "")) for item in items}
    while skill_id in existing:
        skill_id = f"{stem}-{number}"
        number += 1
    item = DirectingSkillDoc(
        id=skill_id,
        name=body.name.strip() or "未命名风格",
        description=body.description.strip(),
        content=body.content.strip() or "# 自定义导演方法\n适用范围：摄影、构图、表演与节奏。\n",
    )
    items.append(item.model_dump())
    _save_directing_skills(items)
    return item


@router.get("/art-direction-skills")
def list_art_direction_skills() -> list[ArtDirectionSkillDoc]:
    return [ArtDirectionSkillDoc(**item) for item in _load_art_direction_skills()]


@router.put("/art-direction-skills/{skill_id}")
def update_art_direction_skill(skill_id: str, body: ArtDirectionSkillDoc) -> ArtDirectionSkillDoc:
    if body.id != skill_id:
        raise HTTPException(400, "Skill id 不可修改")
    items = _load_art_direction_skills()
    index = next((i for i, item in enumerate(items) if item.get("id") == skill_id), None)
    if index is None:
        raise HTTPException(404, "美术指导 Skill 不存在")
    items[index] = body.model_dump()
    _save_art_direction_skills(items)
    return body


@router.post("/art-direction-skills")
def create_art_direction_skill(body: ArtDirectionSkillCreate) -> ArtDirectionSkillDoc:
    """新增自定义美术指导 Skill，新增后会立即出现在美术定调页的选择器中。"""
    items = _load_art_direction_skills()
    stem = re.sub(r"[^a-z0-9]+", "-", body.name.lower()).strip("-") or "custom-art-direction"
    skill_id = stem
    number = 2
    existing = {str(item.get("id", "")) for item in items}
    while skill_id in existing:
        skill_id = f"{stem}-{number}"
        number += 1
    item = ArtDirectionSkillDoc(
        id=skill_id,
        name=body.name.strip() or "未命名美术指导",
        description=body.description.strip(),
        content=body.content.strip() or "# 自定义美术指导\n\n- 写清光位、主色调、色温、对比度、空气/氛围与人物融入环境的规则。\n",
    )
    items.append(item.model_dump())
    _save_art_direction_skills(items)
    return item


@router.get("/asset-style-skills")
def list_asset_style_skills() -> list[AssetStyleSkillDoc]:
    return [AssetStyleSkillDoc(**item) for item in _load_asset_style_skills()]


@router.put("/asset-style-skills/{skill_id}")
def update_asset_style_skill(skill_id: str, body: AssetStyleSkillDoc) -> AssetStyleSkillDoc:
    if body.id != skill_id:
        raise HTTPException(400, "Skill id 不可修改")
    items = _load_asset_style_skills()
    index = next((i for i, item in enumerate(items) if item.get("id") == skill_id), None)
    if index is None:
        raise HTTPException(404, "资产风格 Skill 不存在")
    items[index] = {**body.model_dump(), "built_in": skill_id == "cinematic-stylized-3d"}
    _save_asset_style_skills(items)
    return AssetStyleSkillDoc(**items[index])


@router.post("/asset-style-skills")
def create_asset_style_skill(body: AssetStyleSkillCreate) -> AssetStyleSkillDoc:
    items = _load_asset_style_skills()
    stem = re.sub(r"[^a-z0-9]+", "-", body.name.lower()).strip("-") or "custom-asset-style"
    skill_id = stem
    number = 2
    existing = {str(item.get("id", "")) for item in items}
    while skill_id in existing:
        skill_id = f"{stem}-{number}"
        number += 1
    item = AssetStyleSkillDoc(
        id=skill_id,
        name=body.name.strip() or "未命名资产风格",
        description=body.description.strip(),
        content=body.content.strip() or "# 自定义资产风格\n\n- 写明角色、场景、道具和载具需要保持的统一视觉语言。\n",
    )
    items.append(item.model_dump())
    _save_asset_style_skills(items)
    return item


@router.delete("/asset-style-skills/{skill_id}")
def delete_asset_style_skill(skill_id: str) -> dict:
    if skill_id == "cinematic-stylized-3d":
        raise HTTPException(400, "当前默认资产风格不可删除，但可以编辑；请先新增一个风格再删除自定义项")
    items = _load_asset_style_skills()
    remaining = [item for item in items if item.get("id") != skill_id]
    if len(remaining) == len(items):
        raise HTTPException(404, "资产风格 Skill 不存在")
    _save_asset_style_skills(remaining)
    return {"ok": True, "fallback_id": "cinematic-stylized-3d"}
