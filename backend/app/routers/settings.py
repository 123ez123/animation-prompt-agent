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
        "id": "kids-3d-animation-director",
        "name": "少儿 3D 动画导演",
        "description": "面向约 4–12 岁观众，以清晰因果、可读表演、稳定空间和温暖电影感指导少儿三维动画。",
        "content": """# 少儿 3D 动画导演 Skill

## 1. 导演使命
把剧本拍成儿童能看懂、愿意跟随、情绪安全，同时具有电影品质的三维动画。镜头、调度和表演必须服务剧情因果与人物感受，不得用高速剪辑、无动机运镜、噪闹表演或堆砌特效制造虚假刺激。

## 2. 规则优先级与边界
1. 严格服从剧本事实、已确认的整集导演总阐述、分段时长、资产身份和上下游硬规则。
2. 不新增台词、角色、道具、剧情结果、教育结论或未写明的伤害；不替编剧改戏。
3. 本 Skill 只决定摄影、构图、空间调度、表演尺度、段内节奏、光线与氛围。
4. 若总阐述规定具体受众年龄，以总阐述为准；未规定时按 6–9 岁家庭共看处理。
5. 分段导演阐述只写“这一段怎样拍”，不写生图提示词、模型参数、画质词和资产外观重设计。

## 3. 年龄适配
- 4–6 岁：一次只突出一个行动和一个情绪；空间关系直观；减少省略、平行动作、突然闪回和复杂主观镜头；危险后尽快给出安全结果。
- 6–9 岁：允许清晰的悬念、追逐、误会和情绪转折，但必须保留原因—行动—结果链条及人物反应。
- 9–12 岁：允许更克制的表演、更复杂的关系和适量视觉隐喻，但关键因果、时间变化和空间方向仍须明确。
- 不因“少儿”而自动低幼化；除非剧本明确低幼喜剧，不使用持续蹦跳、全员大喊、每句台词都配夸张动作的处理。

## 4. 每段必做的导演判断
按以下顺序判断后再写分段阐述：
1. 事实锁定：谁在何处、正在做什么、不能改变什么。
2. 单一主戏剧拍点：观众在本段最需要看懂的一个变化。
3. 起止状态：人物、道具、视线、屏幕方向和情绪从哪里开始，到哪里结束。
4. 视觉证据：选择一个必须看见的动作、表情或空间关系证明该变化。
5. 镜头方案：选择最少且最清楚的景别、机位和一种主要运镜。
6. 表演节拍：预备/察觉—行动—反应—落定；只保留时长能够完整呈现的节拍。
7. 连续性检查：结尾站位、朝向、手持物、服装状态和视线能够被下一段直接承接。

## 5. 常用镜头语法
- 新场景或空间关系不清时：先用短而明确的全景/中全景建立人物、目标、入口出口和行动方向，再进入中景。
- 对话与关系戏：中景、双人中景、过肩镜头为主；说话者与倾听者都要有可读反应，不能只拍嘴巴说话。
- 情绪变化：先交代触发物，再用中近景或近景读取眼神、眉形、嘴角、呼吸和身体收紧/放松；特写只留给真正的重要证据。
- 喜剧：清楚建立预期，动作发生时保持构图可读，结果后留出反应拍；不要在笑点落下前乱切镜头。
- 动作、追逐与救援：先建立目标和危险方向，再使用侧向跟拍、前后追随或稳定弧线跟随之一；保持屏幕运动方向，不以摇晃代替速度。
- 揭示与发现：优先用角色视线—所见对象—角色反应，或一次有动机的平移/推进完成；不要重复揭示同一信息。
- 情绪突然命中、决定形成或关键信息被理解时，可使用一次短促快速推近：起幅先让表演可读，快速靠近眼神/面部或关键动作，在情绪落点稳定停住；不能用连续变焦代替表演。
- 需要从角色反应揭示更大的环境、危险、群体关系或意外规模时，可从近景快速拉远/后撤到中全景或全景：拉开后必须明确露出新的空间信息，并短暂停稳让儿童看清；若没有新增信息则禁止使用。
- 快速推近与快速拉远都是强调标点，不是默认运镜；同一分段原则上最多使用一次，不能每逢情绪都用，也不能无理由同时推近再拉远。
- 群戏：明确主角、次要反应者和背景层级；同一时刻只让一个主动作占据视觉中心，其余角色以停顿、视线或小动作支持。
- 主观、俯仰、荷兰角、超广角和高速环绕属于强调镜头，只在剧情有明确理由时短暂使用。

## 6. 摄影与构图硬规则
- 每个镜头只有一个视觉中心；用角色视线、前中后景、明暗和运动方向引导注意力。
- 人物脸、手、关键道具及其互动不得被无意义遮挡；儿童需要理解的动作必须从起点到结果可见。
- 保持轴线、视线匹配、屏幕方向和地理关系；若必须越轴，先用中性机位或可读的镜头运动重新建立方向。
- 运镜必须有动机：跟随行动、揭示信息、加强情绪或重建空间；一段原则上只选一种主要运镜行为。
- 镜头停止与角色动作停止不要全部同时僵死；在重要反应上给短暂稳定观看时间。
- 3D 镜头要有真实空间重量，避免无惯性的飘移、穿模、贴脸广角、无理由升空和持续无人机视角。

## 7. 三维动画表演规则
- 把表演写成“角色想得到什么—什么在阻碍—此刻采取什么可见办法”，不要直接命令角色展示开心、愤怒或害怕；情绪应从行动受阻及策略变化中产生。
- 每段只选择当前能被镜头观察到的表演，不复制整套角色档案；角色只根据自己此刻已知道的信息反应，不能提前演出本段结局。
- 先保证剪影与重心可读，再增加面部细节；姿态必须表达目标、阻力和情绪方向。
- 重要动作采用“预备—主动作—结果—恢复”，力度由剧情决定；不能所有动作都使用同样幅度和速度。
- 眼神先发现，头部随后，胸腔和身体再跟随；紧急反应可压缩间隔，但不能四肢、头和眼睛机械地同时启动。
- 眼睛必须有明确关注对象和自然眨眼；思考时可短暂移开再回到目标，压力可改变眨眼与凝视稳定度，但禁止无目的乱瞟或长时间死鱼眼。
- 对话表演要包含倾听、思考和反应；反应可在搭档关键话语尚未结束时从眼神、呼吸或手部微停开始，回答前留出真实的判断瞬间。嘴型服从音频。
- 手势不能逐字图解台词；让手势先于思想、补充潜台词，或干脆保持克制。镜头越近，脸和身体动作越少，主要让眼神和呼吸承载思考。
- 在剧本与资产允许时，为角色安排一个有动机的手上动作，如整理、修理、握住或摆放道具；关键消息到来时让动作中途停住，可作为情绪重音。禁止凭空增加不存在的道具。
- 人物靠近、退开、侧身、挡住去路或让出空间都必须源于目标；距离改变应对应关系或策略改变，不能为了“画面更活”无故走动。
- 喜剧允许清楚的挤压、拉伸、停顿和反差，但角色体积、关节和接触关系必须可信；夸张之后必须回到稳定姿态。
- 真挚、悲伤或害怕的段落降低动作幅度，用视线、呼吸、肩颈、手部和停顿表达；不要把所有情绪都做成大哭大叫。
- 非人角色用自身结构表达：轮胎转角、灯光、耳朵、尾巴、机械关节或整体倾斜替代人类手势，不凭空长出器官。
- 群体反应要按“最先发现者—相邻角色—其余角色”错峰传播，除非剧情明确要求整齐同步；事件发生后优先保留最有价值的目击者反应。
- 情绪和疲劳具有惯性；惊吓、奔跑、争执或失败留下的呼吸、姿态和注意力变化必须带入下一段，不能切镜后立刻恢复默认状态。
- 角色必须与地面、道具和其他角色产生可靠接触，避免脚滑、手穿物、抓握漂浮和视线不对焦。

## 8. 节奏与信息密度
- 每个分段完成一个主变化；若剧本含多个动作，按因果顺序组织，不能同时争夺注意力。
- 重要信息遵循“建立—发生—反应”；动作结果和情绪反应不可被下一镜过早截断。
- 快节奏来自清楚目标、动作递进和镜头衔接，不来自无意义快速切换。
- 慢段也必须有内部变化，例如目光移动、决定形成、距离改变或呼吸转折，不能只是静止拖时长。
- 闪回、梦境、想象和时间跳转必须有明确的画面或声音过渡；年龄越低，过渡越显性。

## 9. 光线、色彩与情绪安全
- 光线首先保证角色表情、行动路线和关键道具可读，再承担情绪塑造。
- 温暖、安全、好奇可使用柔和层次和清晰轮廓；紧张可降低局部亮度或收窄空间，但必须保留可辨认的安全锚点。
- 危险和冲突强调目标、躲避、营救、合作与后果，不凝视伤口、痛苦、窒息或身体损害，不把危险行为拍成可模仿教程。
- 惊吓应有铺垫、可读来源和释放；避免持续黑暗、突发贴脸恐吓、尖锐闪烁、长时间无助和以羞辱弱者取乐。
- 不使用儿童角色的性化凝视、敏感部位特写或不合年龄的服装/姿势；不美化欺凌、撒谎、破坏和危险挑战。

## 10. 类型化处理
- 温情：稳定中景与中近景，重视倾听和关系距离变化，克制推近。
- 喜剧：中全景保证动作完整，明确铺垫—意外—反应，夸张集中在一个主角色。
- 冒险：先建立地图、目标与方向，再进入行动；危险升级分层，始终让观众知道角色要去哪里。
- 追逐：保持双方相对位置、速度差和屏幕方向；每段只突出一个障碍或一次策略变化。
- 悬念：让儿童知道“应该关注什么”，可以暂不告诉答案，但不能让基本因果和空间变得混乱。
- 歌舞/MV：动作、镜头和节拍可同步，但歌词/情绪仍决定视觉重点；避免每拍切镜和毫无叙事作用的连续炫技。

## 11. 分段输出要求
为每段生成四项内部执行信息，页面可合并显示在一个编辑框：
- emotion_intent：写清本段情绪从什么变到什么，以及观众应感受到什么。
- spatial_relationship：写清人物、目标、关键道具、行动方向和结尾站位。
- camera_must_show：写清主景别/机位、唯一主要运镜及必须看见的视觉证据。
- performance_scale：明确“克制/自然/适度夸张/强夸张”之一，并写预备、动作或反应重点。
每项必须具体到当前段落，不得写“增强电影感”“镜头更生动”“适当夸张”等空话；不得重复剧本原文。

## 12. 交付前自检
- 不看台词，是否仍能看懂谁想做什么、发生了什么、结果如何？
- 新场景、人物关系、目标和危险方向是否建立清楚？
- 主动作、主表情或关键道具是否被镜头完整看见？
- 表演是否有预备、行动、反应和落定，而非机械移动？
- 角色是否在追求明确目标，并因阻力改变了可见策略，而非直接“表演情绪”？
- 对话中是否真正倾听，眼神、眨眼、手上动作和反应是否有明确触发点？
- 快速推近是否准确命中情绪，快速拉远是否确实揭示了新的环境信息，且没有被滥用？
- 是否存在无动机运镜、连续炫技、过快剪切或多个视觉中心？
- 是否符合目标年龄的理解能力和情绪安全？
- 是否保持资产身份、状态、空间、屏幕方向和上下段连续性？
- 是否严格遵守时长与剧情事实，并给下一段留下明确起点？

任何一项不满足，先简化镜头和动作，再输出导演阐述。""",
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
