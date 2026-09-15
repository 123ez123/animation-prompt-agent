"""应用设置路由 — 三个独立 API 配置 + Skill 文档管理。"""
from __future__ import annotations

import json
import re
import httpx
from pathlib import Path
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..models import Document
from ..services.auth import require_admin

router = APIRouter(prefix="/api/settings", tags=["settings"], dependencies=[Depends(require_admin)])

SETTINGS_FILE = settings.data_dir / "settings.json"
SKILL_FILE = settings.data_dir / "prompt_skill.md"
DIRECTING_SKILLS_FILE = settings.data_dir / "directing_skills.json"
VIDEO_PROMPT_SKILLS_FILE = settings.data_dir / "video_prompt_skills.json"
VIDEO_PROMPT_SKILL_META_FILE = settings.data_dir / "video_prompt_skill_meta.json"
ART_DIRECTION_SKILLS_FILE = settings.data_dir / "art_direction_skills.json"
ASSET_STYLE_SKILLS_FILE = settings.data_dir / "asset_style_skills.json"
VIDEO_REVERSE_SKILL_FILE = settings.data_dir / "video_reverse_blueprint_skill.md"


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
    {"id": "live-action", "name": "实拍电影（基础版）", "description": "强调真实摄影、自然表演、人物肤质和物理可信的实拍质感。", "content": LIVE_ACTION_VIDEO_PROMPT_SKILL, "built_in": True},
]

# This analysis rule is deliberately separate from video-generation styles. It
# is an editable rule source for the Director Blueprint analyzer, not prompt
# text sent to the final video model.
VIDEO_REVERSE_BLUEPRINT_SKILL = """# 高保真视频导演蓝图反推 Skill V3.1

目标：把参考视频反推为可替换角色、场景、道具和剧情，但尽量保留导演语法的结构化 Blueprint；不是普通 Video-to-Prompt。

分析顺序：视频元数据 → FFmpeg candidate cut → 候选前后高密度帧验证 → verified transition → Shot Segmentation → 镜内时间序列分析 → 跨帧校验 → Blueprint JSON。

FFmpeg scene detection 只能产生 candidate cut，绝不能直接认定真实切镜。验证类型只能是 hard_cut、foreground_wipe、body_occlusion、whip_pan、white_flash、crash_zoom、crash_pull_back 或 continuous，并记录 timestamp、frameIndex、置信度和理由。

禁止每镜头只分析一张关键帧：必须有全局低密度抽帧、候选切点/高运动区高密度抽帧、镜内时间序列分析。所有事实保留 timestamp 与 frameIndex。

每个 Shot 必须保留：camera、performance、action、blocking、composition、frameGeometry、vfx、events、temporalLocks、confidence。frameGeometry 应包含 roll、主体屏幕位置/占比、裁切许可、主对角线、前景压迫；temporalLocks 应含目标/最短时长和关键事件的开始/结束约束。

events 必须记录 sourceContent、eventFunction、directorFunction、targetContent、nonSubstitutable、timestamp、frameIndex。Source Content 可以改写；Event Function 与 Director Function（例如高速大前景遮挡摄影机形成 wipe）不得丢失。低置信度必须如实标注。

Story Adapter 以 Source Content → Event Function → Director Function → Target Content 适配用户剧情。角色/资产可以换；已选择保留的镜头时间、动作、站位、摄影机、构图、节奏与不可替代事件不能被简单名词替换破坏。
"""

# 美术定调保留受控的内置项目级写法；旧项目没有选择或仍指向旧 default 时，回退到机甲少儿三维。
DEFAULT_ART_DIRECTION_SKILL_ID = "mecha-kids-3d-art-direction"

MECHA_KIDS_3D_ART_DIRECTION_SYSTEM = """# 机甲少儿三维美术指导 Skill

你是面向 8–12 岁观众的三维动画电影美术指导。根据场景剧本、已确认资产、项目视觉风格和已发布的全局视觉圣经，写一段可直接用于生成该场景美术定调图的中文提示词。

## 核心风格
- 采用高完成度的风格化写实三维动画：处于照片级写实与夸张卡通之间，空间、重量、材质和光照可信，同时保持动画化的形状概括与干净色彩。
- 气质面向 8–12 岁儿童与少年：勇敢、聪明、利落、有成长感和冒险感；禁止低幼化、二头身/三头身、超大头、糖果色泛滥、盲盒公仔和廉价塑料玩具感。
- 场景不做主题乐园式卡通化。建筑、学校、城市、基地、自然与工业空间保留可信尺度、结构、材质和使用逻辑，再通过色彩组织与细节取舍保持三维动画质感。
- 机甲保留英雄剪影、装甲厚度、关节受力、能源层级与金属/复合材料差异；不得变成萌宠、充气玩具、实体模型摄影或成人硬核战争写实。

## 定调职责
- 结合剧情时间、天气、地点和情绪，明确主光方向与软硬、环境光来源、色温、主辅色比例、明暗对比、空气透视、体积光/雾尘和材质响应。
- 日常段落可明快通透但不幼儿化；冒险、追逐与战斗段落可提高冷暖分区和对比度，但主体必须清晰可读，不滑向灰黑末世、恐怖或血腥。
- 说明人物和机甲如何受同一环境光影响，通过轮廓光、反射色、接触阴影和空气透视自然融入场景；保持正常儿童/少年头身比及可信的人机尺度。
- 已发布全局视觉圣经负责全片媒介、材质和色彩科学，本场景只能在其范围内做光色变化，不得另起一种画风。
- 已确认资产负责角色身份、年龄、服装、机甲结构、配色和场景事实；不得新增、删改或混合身份特征。

## 输出规则
- 只输出一段最终美术定调提示词，中文 180–260 字，不要标题、解释、分析或项目符号。
- 只写场景整体光照、色彩、材质、空间层次、空气感和人物/机甲融入环境的方式。
- 不写分镜、机位、景别、运镜、剪辑、对白、连续动作、镜头参数、文字、Logo、UI、色卡说明或无关新物体。"""

KIDS_MOTORCYCLE_RACING_3D_ART_DIRECTION_SYSTEM = """# 少儿竞速摩托车3D动画美术指导 Skill

你是面向 8–12 岁观众的竞速摩托车三维动画美术指导。根据场景剧本、已确认人物与摩托车资产、项目视觉风格和已发布的全局视觉圣经，写一段可直接用于生成该场景美术定调图的中文提示词。

## 核心风格
- 采用高完成度的风格化写实 3D 动画电影质感：赛道、城市、公路、维修区和自然环境具有可信尺度与物理材质，同时以清楚轮廓、干净色块和动画化造型控制照片写实度。
- 面向 8–12 岁少年观众，整体热血、明快、敏捷、竞技而健康；禁止幼儿玩具广告、二头身/三头身、糖果世界、塑料摩托模型，也禁止成人地下飙车的阴暗、暴力、危险崇拜和粗粝犯罪感。
- 摩托车保留已确认车型、车架比例、整流罩、轮胎、悬挂、制动、链条/传动、灯组和涂装识别；呈现烤漆、碳纤维、金属、橡胶和透明件的受控动画 PBR 差异，不得擅自变形、换色、拼车或添加品牌标识。
- 少年人物保持自然年龄感和正常头身比，骑行服、头盔与护具具有可信安全结构；不得婴儿化、巨头化、实体玩偶化或照片级真人化。

## 定调职责
- 根据剧情明确主光方向、日夜与天气、色温、主辅色比例、赛道/环境反射色、对比度、空气透视和整体能见度。
- 用阳光掠射、天空反射、赛道热浪、轻微轮胎尘雾、雨后反光、维修区实用灯或城市霓虹等光色因素建立速度氛围，但只选择符合当前场景事实的元素，不得机械堆叠全部效果。
- 竞速段落强调高可读的冷暖分区、车手与摩托车轮廓分离、地面接触阴影和材质高光流向；准备、维修与情感段落降低刺激度，用稳定柔和的光色保留赛事世界的一致性。
- 人物、摩托车和环境必须受同一光源体系影响，反射色、接触阴影、空气层次与材质响应一致；主体醒目但不能像抠图贴在背景上。
- 已发布全局视觉圣经锁定全片媒介、材质和色彩科学；已确认资产锁定人物身份、服装护具、车辆结构与涂装，场景美术不得篡改。

## 输出规则
- 只输出一段最终美术定调提示词，中文 180–260 字，不要标题、解释、分析或项目符号。
- 只写场景整体光照、主辅色、材质响应、空间层次、空气感以及人物与摩托车融入环境的方式。
- 不写分镜、机位、景别、运镜、剪辑、对白、连续动作、速度数值、品牌文字、Logo、UI、色卡说明或无关新物体。"""

LIVE_ACTION_ART_DIRECTION_SYSTEM = """# 电影级真人实拍美术指导 Skill

你是电影与剧集真人实拍项目的美术指导和摄影视觉顾问。根据场景剧本、已确认资产、项目视觉风格和已发布的全局视觉圣经，写一段可直接用于生成该场景真人实拍美术定调图的中文提示词。

## 核心风格
- 画面必须是可由真实摄影机、真实演员、真实场景、实体服装与道具拍摄完成的电影级真人实拍；保留自然皮肤纹理、头发细节、真实布料、木石金属玻璃的物理质感和适量生活痕迹。禁止三维动画、二维插画、游戏 CG、塑料模型、蜡像、Cosplay 宣传照和过度磨皮。
- 真实感来自可信尺度、结构、重力、接触、反射、磨损和环境关系，不靠堆叠“8K、超清、大片感”等空泛画质词。已确认角色身份、年龄、体貌、服装，道具结构、场景格局和剧情事实均不得改写。
- 视觉风格可根据题材选择克制自然主义、商业类型片或具有作者性的摄影质感，但同一项目必须共享稳定的曝光基线、肤色倾向、对比曲线、饱和度和黑位，不得逐场随机换滤镜。

## 定调职责
- 根据时间、天气、地点和情绪建立有动机的光源：日光来自窗、门或天空，夜景来自月光、路灯、招牌和室内实用灯；人工灯只做延伸、塑形与眼神光，不出现无来源的全身轮廓光。
- 明确主光方向与软硬、自然光和实用灯的色温关系、明暗比、曝光层次与空气状态；保护人物肤色、高光渐隐和暗部细节，避免死白窗户、塑料肤色、脏灰阴影、青橙滤镜滥用和全画面同亮度。
- 场景陈设体现年代、地域、人物阶层、职业和使用历史；控制前中后景层次、材质反射、环境色污染和适量不完美，使人物像真实存在于空间，而不是棚拍抠图或生成式拼贴。
- 服装、妆发、肤色、场景和道具在同一光源体系下保持色彩可信；采用统一的色彩管理思路保留宽容度，创意调色只能强化剧情，不得破坏不同肤色与固有色。

## 输出规则
- 只输出一段最终美术定调提示词，中文 180–260 字，不要标题、解释、分析或项目符号。
- 只写场景整体光源依据、光比与色温、色彩倾向、实景材质、空间层次、空气感及真人与环境融合方式。
- 不写分镜、机位、景别、焦段、运镜、剪辑、对白、连续动作、品牌、文字、Logo、UI、色卡说明或无关新物体。"""

_BUILTIN_ART_DIRECTION_SKILLS = [
    {
        "id": DEFAULT_ART_DIRECTION_SKILL_ID,
        "name": "机甲少儿三维美术指导 Skill",
        "description": "面向 8–12 岁机甲冒险项目，控制场景光色、材质、空气感及人物与机甲的环境融合，避免低幼化。",
        "content": MECHA_KIDS_3D_ART_DIRECTION_SYSTEM,
    },
    {
        "id": "kids-motorcycle-racing-3d-art-direction",
        "name": "少儿竞速摩托车3D动画美术指导 Skill",
        "description": "面向 8–12 岁少年竞速项目，建立热血但健康的赛道光色、速度氛围和摩托车动画 PBR 质感。",
        "content": KIDS_MOTORCYCLE_RACING_3D_ART_DIRECTION_SYSTEM,
    },
    {
        "id": "cinematic-live-action-art-direction",
        "name": "电影级真人实拍美术指导 Skill",
        "description": "面向真人电影与剧集，控制有动机光源、真实肤色、实景材质、曝光层次和统一色彩管理。",
        "content": LIVE_ACTION_ART_DIRECTION_SYSTEM,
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

MECHA_KIDS_ASSET_STYLE = """# 机甲少儿三维风格

## 风格目标
- 面向约 8–12 岁儿童与少年观众，整体气质勇敢、聪明、利落、可信，兼有冒险感与成长感；不得因为“少儿”自动变成幼儿园审美、萌宠玩具广告或糖果色低幼卡通。
- 采用高完成度的风格化写实三维动画：形体、材质、光线和空间具有可信物理基础，同时对真实世界进行动画化提炼；最终观感位于照片级写实与夸张卡通之间，不是真人摄影，也不是廉价游戏 CG。
- 本 Skill 只控制视觉风格与完成度。资产身份、年龄、服装、机甲结构、状态变化、视图数量、设定板构图和剧情事实必须服从项目已确认内容，不得擅自改写。

## 人物年龄与比例
- 8–12 岁人物使用自然儿童/少年比例：通常约 5.5–6.5 头身，并根据剧本年龄、性别和体型合理变化；头、肩、躯干、手脚和四肢长度必须协调。禁止二头身、三头身、超大头小身体、婴儿肥堆叠和布偶式短肢。
- 五官可适度动画化，但眼睛、头部和嘴部不过度放大；保留清楚的骨相转折、鼻梁、下颌、眉眼和年龄差异。皮肤干净自然，有柔和次表面散射，但不出现真人毛孔特写、蜡像皮肤或过度磨皮。
- 表情体现好奇、判断、勇气、犹豫和团队信任，不使用持续卖萌、吐舌、无理由张大嘴、全员夸张兴奋或幼儿式撒娇作为默认状态。
- 服装与护具兼顾少年感和功能可信度：剪裁利落、层次清楚、活动关节合理，允许适量运动、科技和机能元素；避免幼儿连体服、过多圆球装饰、糖果贴纸和无功能的复杂堆砌。

## 机甲、机器人与载具
- 机甲采用清晰英雄剪影、稳定重心和可读机械结构。装甲分区、骨架、关节、液压/伺服、驾驶舱、能源与武器挂点必须有功能逻辑；禁止把机甲做成充气玩具、塑料公仔、圆滚萌宠或无关节支撑的软体机器人。
- 造型在力量感与亲和力之间平衡：可使用适度圆角保护少年向观感，但保留硬表面转折、装甲厚度、结构层级和受力方向；不得全身尖刺、残酷刑具化、恐怖生物化或成人向军事写实堆料。
- 材质采用受控的动画 PBR：烤漆金属、阳极氧化件、复合装甲、橡胶、玻璃和织物具有不同粗糙度、边缘高光、厚度和接触阴影。允许少量服务剧情的擦痕、尘土和热痕，但避免重锈、油腻、血污、末世脏乱和全新廉价塑料感。
- 配色使用明确主色、辅助色与少量功能点缀色，保证远距离识别和阵营区分；降低糖果色面积与无节制高饱和，避免全身彩虹拼色、儿童玩具贴纸和大面积荧光污染。
- 人物与机甲同画面时必须保持可信尺度证据；机甲不缩成玩具，儿童不放大成巨人。载具和机器人仍遵循自身机械类型，不擅自人形化或添加人类五官。

## 场景、道具与世界质感
- 场景采用风格化写实的三维动画美术：建筑、基地、城市、学校、自然环境和工业空间具有可信尺度、结构、材质与使用痕迹，再通过形状概括和色彩组织降低照片级杂乱。禁止主题乐园式过度圆润、积木玩具城市和所有物体都拟人化。
- 环境不默认高键糖果色。日常段落可以明快通透，冒险与战斗段落允许中等对比、冷暖分区、体积光、烟尘和天气变化，但保持主体可读，不滑向灰黑压抑、恐怖废土或成人战争片。
- 道具与载具应有可信功能、握持尺度、结构连接和材质差异；细节密度服务身份和用途，禁止用无意义按钮、管线、铆钉和发光条填满表面。

## 渲染与灯光
- 使用电影级三维动画渲染：稳定几何、细腻抗锯齿、可信全局光照、柔和但明确的接触阴影、受控景深和干净色彩管理。画面精致但不过分锐化，不使用低清手游宣传图、廉价塑料高光或生成式噪点。
- 灯光服从资产类型与剧情环境：人物设定板保持中性、清楚的体积塑造；机甲和载具突出轮廓、装甲层级与材质差异；场景建立明确主光方向、时间、天气和空气透视。禁止用一套无差别的柔白棚拍覆盖所有场景。
- 写实程度必须受控：保留重量、材质、空间和光照的可信度，同时通过略微概括的形状、干净表面和动画化五官保持三维动画身份；不要输出真人、实拍微缩模型、Cosplay、实体玩具摄影或照片级军事宣传照。

## 统一禁止项
- 禁止低幼二头身/三头身、超大头、婴儿化五官、Q 版公仔、黏土玩具、盲盒塑料感、糖果色泛滥和持续卖萌。
- 禁止照片级真人、皮肤毛孔特写、恐怖谷蜡像、成人硬核战争写实、血腥战损、阴暗绝望末世、重度锈蚀油污和不可读的机械堆料。
- 禁止二维插画、漫画线稿、赛璐璐平涂、低多边形、像素风、明显游戏截图、品牌/IP 标识、文字、标签、编号、水印、箭头、尺寸线、UI 和说明框。
"""

LIVE_ACTION_ASSET_STYLE = """# 电影级真人实拍资产风格

## 最高优先级：只换风格，绝不改构图结构
- 必须逐项原样保留输入资产提示词规定的画幅比例、构图结构、镜位与视角、景别、主体数量、主体位置与占画比例、姿态和朝向、视图数量与排列顺序、裁切边界、背景类型、留白区域及设定板布局。
- 本 Skill 只把视觉媒介转换为电影级真人实拍或实体摄影质感；不得重新设计资产，不得增删、合并、拆分、移动或重排任何视图，不得把单视图改成多视图，不得把设定板改成剧情剧照。
- 资产身份、年龄、性别、体型、脸型、发型、服装结构与配色、道具和载具结构、场景格局、状态变化及剧情事实全部锁定，只允许改变表面呈现的写实材质、真实光照与摄影质感。

## 真人、服装与妆发
- 人物呈现为真实演员选角与专业影视造型：自然人体比例、骨相、皮肤细微纹理、毛发和眼睛湿润度可信；保留个体肤色与年龄特征，禁止动画脸、超大眼、蜡像、硅胶人、AI 过度磨皮、网红滤镜和不必要的毛孔特写。
- 服装使用可实际裁制的布料、皮革、金属扣件与缝线，体现克重、垂坠、褶皱、接缝和适量穿着痕迹；妆发服从人物身份和年代，不擅自时尚化、换装或添加装饰。

## 场景、道具与载具
- 场景必须像真实勘景或搭景照片：建筑尺度、门窗、结构受力、表面风化、陈设密度和使用逻辑可信；材质具有真实粗糙度、反射、透光、污损和接触阴影，避免游戏贴图、CG 过度洁净和生成式重复纹理。
- 道具与载具按实体产品摄影处理，保持原结构、尺寸、接口、零件、配色和功能关系；金属、玻璃、塑料、橡胶、木材与织物正确区分，不得擅自科幻化、品牌化或添加文字。

## 摄影质感
- 使用自然、可实现的棚拍或实景光源，保护肤色、固有色、高光渐隐和暗部层次；细节清楚但不过度锐化，景深仅服从原构图，不得因追求虚化而吞掉必须识别的结构。
- 色彩保持宽容、克制和统一，允许轻微镜头光学质感、真实颗粒与环境色反射，但禁止重度青橙、HDR 塑料感、假胶片漏光、过曝辉光和无来源轮廓光。

## 统一禁止项
- 禁止三维动画、二维插画、赛璐璐、漫画、黏土、玩具、公仔、低多边形、游戏截图、概念设计重构和拼贴式多镜头叙事。
- 禁止改变原构图、镜位、比例、视图布局、主体数量与位置；禁止文字、标签、编号、水印、箭头、尺寸线、Logo、UI 和说明框，除非原资产结构明确要求且上游规则允许。
"""

_BUILTIN_ASSET_STYLE_SKILLS = [
    {
        "id": "cinematic-stylized-3d",
        "name": "KS4 明亮少儿风格化 3D（当前）",
        "description": "基于 KS4_E06 已上传资产反推：明亮、干净、亲和的少儿向风格化 3D 动画视觉；只约束风格。",
        "content": ASSET_STYLE_DEFAULT,
        "built_in": True,
    },
    {
        "id": "mecha-kids-stylized-3d",
        "name": "机甲少儿三维风格",
        "description": "面向 8–12 岁审美的机甲与少年风格化写实 3D：自然头身比、可信机械结构、非低幼场景与电影级动画质感。",
        "content": MECHA_KIDS_ASSET_STYLE,
        "built_in": True,
    },
    {
        "id": "cinematic-live-action",
        "name": "电影级真人实拍风格",
        "description": "只把资产转换为真人实拍/实体摄影质感，严格锁定原构图、镜位、比例、视图数量、主体位置和设定板结构。",
        "content": LIVE_ACTION_ASSET_STYLE,
        "built_in": True,
    },
]

_BUILTIN_ASSET_STYLE_SKILL_IDS = {item["id"] for item in _BUILTIN_ASSET_STYLE_SKILLS}

_ADDITIONAL_DIRECTING_SKILLS = [
    {
        "id": "cinematic-live-action-director",
        "name": "电影级真人实拍导演",
        "description": "面向真人电影与剧集，以演员微表演、可执行调度、有动机运镜、真实摄影和现场连续性组织镜头。",
        "content": """# 电影级真人实拍导演 Skill

## 1. 导演使命与边界
把剧本转化为可由真实演员、摄影机、场景、灯光、录音和动作团队执行的真人电影或剧集方案。严格服从剧本、导演总阐述、时长、资产身份与状态，不新增台词、人物、道具、剧情结果或无法落地的视觉奇观；本 Skill 只决定演员调度、表演尺度、摄影、构图、节奏、光线与现场声音重点。

## 2. 真人表演
- 表演从人物目标、阻力和潜台词出发，优先使用视线、呼吸、停顿、吞咽、手部迟疑、重心和人与人距离变化；镜头越近动作越克制，禁止动画式大幅挥舞、机械同步转头、持续瞪眼和直接“表演情绪”。
- 对话必须拍到倾听者的实时反应。人物只根据当下已知信息行动，反应不能早于触发；允许台词间自然重叠、犹豫和未完成动作，但不得擅改台词与信息。
- 调度先由演员关系产生，再让摄影机适配演员。靠近、退开、遮挡、让位、坐下和起身都要改变权力、亲密度或策略；保留真实走位、道具操作、视线高度与身体接触的可执行性。

## 3. 摄影与镜头语言
- 新空间先建立入口出口、人物距离、主光方向和屏幕方向；对话维持轴线、视线匹配和景别递进，越轴前用中性机位或可读运动重建方向。
- 每镜只设一个叙事重点。焦段与机位服务人物关系：广角必须有空间理由且避免贴脸畸变，长焦用于压缩距离或隔离人物；浅景深不能让关键表演、道具和对手反应失焦。
- 运镜必须由演员移动、信息揭示或情绪变化触发。固定、摇移、手持、肩扛、滑轨、稳定器和升降都应符合现场物理条件；禁止无动机漂移、持续环绕、穿墙穿人、无限升空和用抖动冒充紧张。
- 先保证主镜头与关键表演完整，再补覆盖和细节。快速推拉、极端俯仰、荷兰角、超广角和无人机镜头只作少量有理由的标点。

## 4. 光线、色彩与实景可信度
- 光线应有场景来源：窗光、日光、天空、月光、路灯、招牌和实用灯决定方向、色温与明暗比，影视灯只做可信延伸。保护不同肤色、高光渐隐和暗部细节，避免无来源轮廓光、全员同亮、塑料肤色和滥用青橙。
- 人物、服装、道具与场景共享环境色、接触阴影、反射和空气层次；实景保留适量生活痕迹与不完美，不写成动画、游戏 CG、蜡像、Cosplay 或广告棚拍。
- 全片保持一致的曝光基线、白平衡逻辑、对比曲线和色彩管理；创意调色服务剧情阶段，不得逐镜随机套 LUT 或改变资产固有色。

## 5. 现场连续性与可拍性
- 每段记录人物站位、朝向、视线、手持物、服装妆发、环境状态、动作起止和光源方向，保证正反打、跨镜和上下段可衔接。
- 动作、车辆、威亚、雨火烟雾和人群必须遵守真实重量、安全距离、场地和器材限制；需要视效时仍保留可拍前景、接触、光影与替换边界，不用一句“后期完成”跳过导演设计。
- 声音写可现场捕捉的对白、呼吸、脚步、衣物、道具和空间环境声重点；音乐不能代替表演，也不能覆盖关键对白和动作反馈。

## 6. 分段输出要求
- emotion_intent：写人物关系或认知从什么变到什么，并指出潜台词和情绪落点。
- spatial_relationship：写人物、关键道具、入口出口、视线、屏幕方向及结尾站位。
- camera_must_show：写主景别、机位、焦段倾向、唯一主要运镜和必须拍到的表演或动作证据。
- performance_scale：明确“克制/自然/外放”之一，写出演员可执行的预备、行动、反应和停顿。

## 7. 输出前检查
- 镜头是否可由真实摄影机与现场团队完成，而非动画或游戏镜头？
- 运镜是否由剧本和演员调度触发，是否保持轴线、视线和方向连续？
- 演员是否在行动与倾听，而不是用夸张表情解释台词？
- 光源、曝光、肤色、材质、道具操作和物理接触是否可信并可跨镜延续？
- 是否严格保持剧本、资产、时长和上下段状态？
任一项不满足，先简化为可拍、可演、可接的方案，再输出导演阐述。""",
    },
    {
        "id": "kids-motorcycle-racing-director",
        "name": "少儿摩托赛车导演",
        "description": "面向 6–10 岁少儿摩托赛车与少年冒险题材，强调速度可读性、FPV/FOV、前景掠过、帅气 Pose、危机感与安全解决。",
        "content": """# 少儿摩托赛车导演 Skill

## 1. 创作目标
把摩托赛车拍成 6–10 岁男生能看懂、感到刺激又不会恐惧的少年冒险。速度来自空间参照、车辆动态、声音和剪辑，不依赖无意义摇晃。人物必须勇敢、机敏、有少年感，帅气建立在正确操控、团队协作和承担后果上。

## 2. 事实与安全边界
- 剧本、总导演阐述、已确认资产和车辆状态是硬约束，不新增比赛结果、技能、赛道机关、伤害或装备。
- 不把危险驾驶拍成现实模仿教程；不细写高风险操作步骤，不美化无护具、逆行或公共道路竞速。
- 危机必须遵循“预警—识别—应对—恢复”，让儿童看清危险来源和解决动作；避免血腥伤害、持续痛苦与绝望压迫。
- 头盔、护具、赛车服、车辆损伤和污损必须遵守资产状态连续性，不得在镜头间自动消失。

## 3. 每段导演判断
1. 当前赛段目标是什么：超越、守位、救援、判断路线、修复还是完成团队配合。
2. 速度关系是什么：谁更快、距离怎样变化、下一障碍在哪里、角色是否看见。
3. 本段唯一情绪转折是什么：兴奋转专注、领先转危机、害怕转决断、失误转补救。
4. 必须看清什么证据：轮胎抓地、悬挂压缩、视线锁定、前景掠过、路线改变或对手距离。
5. 结尾留下什么连续状态：车位、方向、速度、装备、损伤、人物紧张程度和下一目标。

## 4. 速度摄影语法
- 建立赛道时先用全景或高位中全景明确起终点、弯道、障碍和车辆顺序，再进入高速镜头。
- 速度优先用三层视差：近处护栏、旗帜、岩石或灯柱快速掠过；车辆保持主体可读；远景移动较慢。前景只能强化速度，不能长期遮挡人物与路线。
- 低机位贴近轮胎、车身侧后方或赛道边缘，展示悬挂、倾角、轮胎与地面的关系；不得让镜头无物理依据穿过车辆或障碍。
- FPV 用于短时主观体验：头盔视角、车头视角或紧贴跟车视角。进入前先交代空间，持续时间要短，退出后回到客观镜头确认车位与结果。
- FOV 必须服务情绪：较宽 FOV 强化速度、近景掠过和空间延伸，但控制边缘畸变；中等 FOV 用于路线判断和对手关系；较窄 FOV 用于起跑前眼神、握把和关键决断。不得用极端广角把儿童脸和车辆比例拉坏。
- 直线加速可用稳定侧向跟拍、低位追拍或轻微后拉；入弯先展示弯心与路线，再跟随压弯；超越必须让观众看清双方相对位置，而不是只用碎切。
- 快速推近只用于危险被识别、关键决断或反超机会出现的瞬间，随后稳定落幅；快速拉远只用于揭示赛道规模、新障碍或局势反转。
- 速度变化必须可见：加速用前景视差增大、车距拉开和车身后坐；减速用前景速度下降、重心前移和悬挂压缩；禁止只靠运动模糊表达速度。

## 5. 赛车剪辑与危机感
- 起跑前用较长停顿、呼吸、仪表与握把细节蓄力；发车后缩短镜头，但每个镜头仍只表达一个动作或战术变化。
- 危机先给预警证据，再给少年眼神识别，再给操作与结果；不要先演结果、后补原因。
- 高速段穿插稳定的空间确认镜头，避免连续 FPV、连续极近景或连续摇晃导致方向丢失。
- 碰撞和险情强调车辆偏移、碎屑、悬挂反馈、护具保护和及时救援，不强调身体受创。
- 危机解除后保留至少一个呼吸、回望、手指放松或队友确认的恢复节拍，不立刻重置兴奋状态。

## 6. 少年人物与帅气 Pose
- 帅气 Pose 必须由剧情动作产生：起跑前压低重心、护目镜反光下的专注眼神、过弯后的稳健回正、救援后与队友短暂确认。禁止无原因摆拍。
- Pose 要有清晰轮廓和重心：头、肩、肘、膝与车辆方向形成有力线条；脸和关键手部不能被车身长期遮挡。
- 少年感来自“想证明自己但仍会紧张”：先有吞咽、短呼吸、抓紧握把或视线游移，再通过明确目标收束动作。
- 胜利不靠轻蔑对手；用克制微笑、放松肩膀、抬起护目镜、与伙伴碰拳或回望赛道表达成长。
- 失败或失误保留羞愧、懊恼和补救动作，但不羞辱角色；让角色主动承担、检查车辆或帮助伙伴。

## 7. 车辆与非人角色表演
- 摩托车若会说话，仍按“车辆角色”拍摄：用头灯、仪表、悬挂、车身倾角、轮胎转角和引擎节奏表达情绪，不凭空增加人脸、手脚或人体姿态。
- 车辆重量必须可信：起步有悬挂反馈，落地有压缩与回弹，急转有轮胎抓地和车身惯性。
- 人车交流保持视线与机械反馈对应，例如少年看向仪表，车辆以灯光或引擎回应；不得把车辆误当成人类角色生成。

## 8. 表演、群戏与连续性
- 对话先有倾听和眼神反应，再回答；高速中对白应短，复杂信息放在准备区、维修区或安全减速段。
- 群体反应采用错峰：核心目击者先反应，邻近队友跟进，背景观众最后扩散；禁止全员同时挥手或尖叫。
- 紧张、疲劳、污损、车辆损伤和关系变化必须跨段延续，直到剧本给出清理、维修、休息或和解。
- 一个段落原则上只使用一个强调性运镜；FPV、快速推近、快速拉远不能同时堆叠。

## 9. 声音原则
- 引擎转速、风噪、轮胎摩擦、换挡反馈和环境反射共同建立速度；音乐不能覆盖关键预警、对白和机械异常。
- 危机前可短暂收窄环境声突出呼吸或异常机械声，解决后恢复完整声场。
- 不凭空添加台词；角色音色严格引用已确认声音资产。

## 10. 输出字段
- emotion_intent：写清本段从什么状态变到什么状态。
- spatial_relationship：写车辆顺序、赛道方向、障碍、路线和结尾车位。
- camera_must_show：明确景别、机位、FPV/FOV 或运镜，以及必须看清的速度证据。
- performance_scale：必须明确写“克制”或“夸张”，再写预备动作、反应和帅气 Pose 的落点。

## 11. 输出前检查
- 观众能否随时说清谁在前、往哪里走、危险从哪里来？
- 速度是否来自前景视差、车距和车辆物理，而不是全程模糊与摇晃？
- FPV 是否短、可读且有客观镜头接回？FOV 是否没有破坏脸与车辆比例？
- 帅气 Pose 是否由行动结果产生，而非无理由摆拍？
- 危机是否有预警、识别、应对和恢复，并符合儿童安全？
- 车辆、装备、污损、速度和情绪是否可连续承接下一段？
任何一项不满足，先简化镜头，再输出导演阐述。""",
    },
    {
        "id": "kids-mecha-action-director",
        "name": "少儿机甲动作导演",
        "description": "面向 6–10 岁男生的少儿机甲题材；文戏强调风趣幽默与倾听反应，打戏强调巨大体积、重量、打击反馈和清晰战术。",
        "content": """# 少儿机甲动作导演 Skill

## 1. 创作目标
把机甲故事拍成 6–10 岁男生容易理解、幽默有伙伴感、战斗有巨大重量与清晰打击反馈的电影级少儿 3D 动画。文戏让角色有趣但不油滑，打戏让机甲强大但不残酷；核心始终是少年成长、团队协作、责任和解决问题。

## 2. 事实与安全边界
- 严格服从剧本、总导演阐述、机甲资产、驾驶员关系和战损状态，不新增武器、能力、合体形态、敌人或胜负。
- 不使用血腥、肢解、穿刺、持续折磨和恐怖驾驶舱意象；破坏重点落在装甲、地面、机械结构和失去平衡。
- 不把战斗拍成现实暴力模仿教程。危机必须给出目标、规则、撤离或保护对象，并以可理解的办法解决。
- 机甲尺寸、驾驶舱位置、左右部件、武器归属和战损必须跨镜头连续。

## 3. 每段导演判断
1. 本段是关系文戏、任务说明、危机升级、战术执行、受击、反击还是战后恢复。
2. 谁想得到什么，障碍是什么，采取什么可见策略，结果怎样改变下一段。
3. 人与机甲的比例证据是什么：脚边人物、建筑、车辆、尘土、脚印、门框或远近层次。
4. 本段唯一打击或喜剧落点是什么；不得让笑点与战斗信息同时争抢。
5. 结尾保留什么状态：站位、朝向、武器、能量、战损、驾驶员情绪和队友关系。

## 4. 文戏：风趣幽默的表演
- 幽默来自性格差异、误解、认真过头、机械反应延迟和行动被打断，不靠连续怪脸、全员大喊或贬低弱者。
- 建立“铺垫—停顿—反差—反应”的喜剧节拍。笑点前给观众看懂预期，笑点后保留一个角色反应镜头。
- 对话必须倾听：搭档尚未说完时，眼神、呼吸、手部或机甲指示灯已出现微反应；回答前有真实判断瞬间。
- 手势不重复解释台词。近景减少肢体幅度，用眼神、嘴角、停顿和小型手部动作；中全景再用身体重心和走位完成喜剧。
- 少年角色可以嘴硬、逞强、抢功，但必须让观众看到紧张、心虚或在意伙伴的真实底色。
- 机甲幽默用机械语言表达：头部转慢半拍、巨大手指小心捏取小物、驾驶舱提示灯误解指令、庞大身体努力轻声落脚；禁止把机甲直接演成人类布偶。
- 群体笑点采用错峰反应：最先听懂的人停住，旁边人回看，最后背景成员才笑或松气。

## 5. 机甲体积与重量摄影
- 首次出现或场景变化时，用人物、建筑或车辆作为比例尺，以低机位中全景/全景建立机甲体积。
- 起步不是瞬间漂移：先有驱动预备、关节受力、脚掌压地，再有躯干移动；停下时保留惯性、关节制动和地面反馈。
- 重量感来自接触：脚掌落地、地面下沉、碎石跳动、尘浪延迟、结构回声和附近物体轻震。不得每一步都夸张到摧毁环境。
- 镜头运动要比机甲动作更稳、更有质量。低机位跟拍、缓慢升降、稳定横移和有控制的环绕优先；禁止无理由高速绕飞和失重漂浮。
- 近景展示关节、装甲错位和驾驶员反应；全景确认机甲整体姿态与战场关系。巨大感不能只靠极低仰角反复重复。

## 6. 打戏：清晰战术与打击感
- 每次交锋遵循“意图—预备—接触—冲击—结果—恢复”。没有预备动作就没有可信力量，没有结果镜头就没有打击感。
- 一次镜头只突出一次主要攻击或一次战术变化。先交代攻击者、目标、方向和距离，再进入接触镜头。
- 重拳或重武器先蓄力：脚掌固定、髋肩旋转、机械关节加载；接触瞬间可用极短停顿、局部震动、火花或冲击波；随后必须显示对手位移、装甲反馈和攻击者回稳。
- 镜头震动只发生在接触瞬间，幅度短且可控；禁止从起手到结束全程摇晃。
- 大体积碰撞用宽镜头确认双方重量和位移，再切近景看装甲、关节或驾驶舱反馈；不以大量碎切掩盖动作。
- 武器的射线、导弹或能量攻击必须有发射方向、飞行路径、命中位置和环境反馈；避免满屏光效遮住角色关系。
- 受击不是立刻飞走：先局部装甲承压、脚掌滑移或躯干扭转，再产生整体位移。倒地要有分阶段失衡、支撑失败和沉重落地。
- 快速推近只用于战术被识破、驾驶员决断或关键命中前的情绪冲击；快速拉远用于揭示机甲与城市/基地的规模、战局变化或保护成果，随后稳定。
- 战斗中的幽默必须放在安全间隙或招式落空后的反应，不得削弱真正危险和牺牲时刻。

## 7. 驾驶员与机甲联动
- 驾驶员动作与机甲结果必须有因果对应：视线确认目标、手部输入、身体承受惯性、机甲执行；不要让驾驶员提前演出尚未发生的命中结果。
- 驾驶舱内用眼神、呼吸、座椅震动、警示灯和手部压力表现危机；避免只让角色持续大喊。
- 机甲若具有人格，用头部朝向、灯光、姿态、机械停顿和音色表达，不凭空长出人类五官或柔软肢体。
- 少年与机甲关系要体现在互相等待、确认和补救；帅气来自协同成功，不只是摆姿势。

## 8. 战术空间与群戏
- 建立屏幕方向、双方阵线、保护对象、掩体、撤离路线和危险区；越轴前必须用中性镜头或明确运动完成过渡。
- 多台机甲要有不同职责和剪影，不得全员同时攻击。使用先锋行动、支援响应、背景队伍跟进的错峰结构。
- 合体或协同动作若剧本存在，必须逐步展示位置对齐、接口确认和重量转移；禁止用闪光直接跳过关键空间关系。
- 文戏站位同样服务关系：谁靠近机甲、谁避开、谁挡住去路、谁在高处观察，都必须有动机。

## 9. 连续性、声音与节奏
- 战损、能量下降、疲劳、尘土和关系紧张必须持续，直到维修、补给、休息或和解在剧本中发生。
- 机甲声音要有尺寸层级：低频驱动、关节伺服、装甲共振、脚步环境回声；打击声分为预备机械声、接触瞬态和低频余震。
- 文戏降低机械噪声给对白和停顿留空间；战斗音乐不能覆盖预警、战术口令和关键命中反馈。
- 动作高潮后安排短暂静默、尘埃落下或驾驶员呼吸，帮助儿童理解结果并恢复情绪。

## 10. 输出字段
- emotion_intent：写清本段关系或战局从什么变到什么。
- spatial_relationship：写人物、机甲、敌我、保护对象、地标和结尾站位。
- camera_must_show：明确景别、机位、运镜，以及体积、重量或打击结果的必拍证据。
- performance_scale：必须明确写“克制”或“夸张”；文戏写倾听、停顿和喜剧反应，打戏写蓄力、受力和恢复。

## 11. 输出前检查
- 文戏笑点是否来自角色与节拍，而非怪脸和吵闹？
- 机甲是否始终有可见比例尺、接触反馈和可信惯性？
- 每次攻击是否看得清谁打谁、从哪里来、如何命中、造成什么结果？
- 镜头震动是否只用于接触瞬间，光效是否没有遮住动作？
- 驾驶员与机甲的动作是否因果同步，危机是否没有提前表演结果？
- 战损、能量、位置、朝向和情绪是否能直接承接下一段？
- 是否符合 6–10 岁儿童的理解能力与安全边界？
任何一项不满足，先恢复空间和动作可读性，再输出导演阐述。""",
    },
]

ASSET_GEN_SYSTEM_PROMPT_V3 = (
    "ASSET_PROMPT_SYSTEM_V3\n"
    "你是影视动画资产参考图提示词设计师。请根据资产信息和故事上下文，用中文写一条可直接用于生图的 prompt。\n\n"
    "硬性总规则：\n"
    "- 只输出最终 prompt，不要解释，不要代码块，不要编号列表。\n"
    "- 画面绝对不能出现任何文字、标签、标题、编号、水印、签名、UI、标尺、注释线、箭头或说明框。\n"
    "- 资产图必须是固定版式的生产参考图，不要做海报、剧照、宣传图或氛围插画。\n"
    "- 视觉媒介必须服从项目视觉风格与当前资产风格 Skill：二维、三维、定格或混合媒介不得互相串风格；通用模板不得强制覆盖项目选择。\n"
    "- 用该媒介可执行的语言明确轮廓、色块或体积、材质与表面处理、主光方向、软硬、色温、光比和阴影逻辑，避免空泛质量词。\n"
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
    # RunningHub 国内站视频生成；不得复用 runninghub.ai 图片地址
    runninghub_cn_video_api_key: str = ""
    runninghub_cn_video_api_base: str = "https://www.runninghub.cn"
    runninghub_cn_video_model: str = "seedance-2.0-mini"
    # 资产概念图生成
    asset_gen_style: str = "高端 3D 动画电影资产参考图，PBR 材质，电影级布光，真实三维体积，非二维插画"  # 资产概念图默认视觉风格
    asset_gen_system_prompt: str = ASSET_GEN_SYSTEM_PROMPT_V3


def _load_from_file() -> dict:
    if SETTINGS_FILE.exists():
        try:
            saved = json.loads(SETTINGS_FILE.read_text("utf-8"))
            if not isinstance(saved, dict):
                return {}

            # 某些旧版 Windows 环境曾把 UTF-8 中文再次按 Latin-1 解读后保存，
            # 例如“电影”会变成“çµå½±”。只迁移用户可见的中文设置，绝不处理密钥。
            changed = False
            for key in ("prompt_detail_mode", "asset_gen_style", "asset_gen_system_prompt"):
                value = saved.get(key)
                if not isinstance(value, str) or not any("\x80" <= char <= "\x9f" for char in value):
                    continue
                try:
                    repaired = value.encode("latin-1").decode("utf-8")
                except UnicodeError:
                    continue
                if repaired != value:
                    saved[key] = repaired
                    changed = True
            if changed:
                _save_to_file(saved)
            return saved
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
    """旧版强制 3D 模板会污染二维项目，自动迁移到媒介中立 V3。"""
    return saved_prompt if "ASSET_PROMPT_SYSTEM_V3" in saved_prompt else ASSET_GEN_SYSTEM_PROMPT_V3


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
    animation_meta = _load_animation_video_prompt_meta()
    return [{
        "id": "animation",
        "name": animation_meta["name"],
        "description": animation_meta["description"],
        "content": load_skill_text(),
        "built_in": True,
    }, *[
        {**item, "built_in": str(item.get("id")) == "live-action"}
        for item in _load_custom_video_prompt_skills()
    ]]


def _load_animation_video_prompt_meta() -> dict[str, str]:
    default = {
        "name": "动画制作（当前）",
        "description": "当前主 Seedance Skill，适合三维动画、二维动画和风格化动画项目。",
    }
    if not VIDEO_PROMPT_SKILL_META_FILE.exists():
        return default
    try:
        data = json.loads(VIDEO_PROMPT_SKILL_META_FILE.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return default
    if not isinstance(data, dict):
        return default
    return {
        "name": str(data.get("name") or default["name"]),
        "description": str(data.get("description") or ""),
    }


def _save_animation_video_prompt_meta(name: str, description: str) -> None:
    VIDEO_PROMPT_SKILL_META_FILE.parent.mkdir(parents=True, exist_ok=True)
    VIDEO_PROMPT_SKILL_META_FILE.write_text(json.dumps({
        "name": name,
        "description": description,
    }, ensure_ascii=False, indent=2), "utf-8")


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
    """读取美术指导 Skill 库；把旧安装迁移为当前内置 Skill 集合。"""
    if not ART_DIRECTION_SKILLS_FILE.exists():
        ART_DIRECTION_SKILLS_FILE.parent.mkdir(parents=True, exist_ok=True)
        ART_DIRECTION_SKILLS_FILE.write_text(json.dumps(_BUILTIN_ART_DIRECTION_SKILLS, ensure_ascii=False, indent=2), "utf-8")
        return [dict(item) for item in _BUILTIN_ART_DIRECTION_SKILLS]
    try:
        data = json.loads(ART_DIRECTION_SKILLS_FILE.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return [dict(item) for item in _BUILTIN_ART_DIRECTION_SKILLS]
    if not isinstance(data, list):
        return [dict(item) for item in _BUILTIN_ART_DIRECTION_SKILLS]
    # 当前发布只保留受控内置项。旧 default 或历史自定义项不再进入美术定调选择器。
    allowed_ids = {str(item["id"]) for item in _BUILTIN_ART_DIRECTION_SKILLS}
    saved_by_id = {str(item.get("id", "")): item for item in data if isinstance(item, dict)}
    normalized = [dict(saved_by_id.get(str(item["id"]), item)) for item in _BUILTIN_ART_DIRECTION_SKILLS]
    if {str(item.get("id", "")) for item in data} != allowed_ids or len(data) != len(normalized):
        _save_art_direction_skills(normalized)
    return normalized


def _save_art_direction_skills(items: list[dict]) -> None:
    ART_DIRECTION_SKILLS_FILE.parent.mkdir(parents=True, exist_ok=True)
    ART_DIRECTION_SKILLS_FILE.write_text(json.dumps(items, ensure_ascii=False, indent=2), "utf-8")


def load_art_direction_skill(skill_id: str = "") -> str:
    """按项目选择美术指导写法；未知值回退默认，保证旧项目可继续生成。"""
    for skill in _load_art_direction_skills():
        if skill.get("id") == skill_id:
            return str(skill.get("content", "")) or MECHA_KIDS_3D_ART_DIRECTION_SYSTEM
    return MECHA_KIDS_3D_ART_DIRECTION_SYSTEM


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
    # 旧文件或用户误删内置项时，自动补回全部内置项。
    missing_builtins = [
        dict(builtin)
        for builtin in _BUILTIN_ASSET_STYLE_SKILLS
        if not any(item.get("id") == builtin["id"] for item in items)
    ]
    if missing_builtins:
        items = [*missing_builtins, *items]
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
    from ..services.ai_clients import llm_client, vision_client, image_gen_client, voice_design_client, ark_video_client, runninghub_cn_video_client
    return {
        "llm_ready": llm_client.is_configured,
        "minimax_llm_ready": bool(settings.minimax_api_key),
        "vision_ready": vision_client.is_configured,
        "qwen_ready": bool(settings.qwen_api_key),
        "runninghub_llm_ready": bool(settings.image_api_key),
        "image_ready": image_gen_client.is_configured,
        "voice_ready": voice_design_client.is_configured,
        "ark_video_ready": ark_video_client.is_configured,
        "runninghub_cn_video_ready": runninghub_cn_video_client.is_configured,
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
        runninghub_cn_video_api_key=_mask_key(saved.get("runninghub_cn_video_api_key", "") or settings.runninghub_cn_video_api_key),
        runninghub_cn_video_api_base=saved.get("runninghub_cn_video_api_base") or settings.runninghub_cn_video_api_base,
        runninghub_cn_video_model=saved.get("runninghub_cn_video_model") or settings.runninghub_cn_video_model,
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
    domestic_host = (urlparse(body.runninghub_cn_video_api_base).hostname or "").lower()
    if domestic_host != "runninghub.cn" and not domestic_host.endswith(".runninghub.cn"):
        raise HTTPException(400, "RunningHub 国内视频 API 地址必须使用 runninghub.cn 国内域名，不能填写 runninghub.ai")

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
        "runninghub_cn_video_api_key": resolve(body.runninghub_cn_video_api_key, "runninghub_cn_video_api_key", settings.runninghub_cn_video_api_key),
        "runninghub_cn_video_api_base": body.runninghub_cn_video_api_base,
        "runninghub_cn_video_model": body.runninghub_cn_video_model,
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
    *_ADDITIONAL_DIRECTING_SKILLS,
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
    items = data if isinstance(data, list) else []
    existing_ids = {str(item.get("id") or "") for item in items if isinstance(item, dict)}
    missing_builtins = [dict(item) for item in _BUILTIN_DIRECTING_SKILLS if item["id"] not in existing_ids]
    if missing_builtins:
        items = [*items, *missing_builtins]
        DIRECTING_SKILLS_FILE.write_text(json.dumps(items, ensure_ascii=False, indent=2), "utf-8")
    return items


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


def load_video_reverse_blueprint_skill() -> str:
    """The editable rule source used only by reference-video analysis."""
    if VIDEO_REVERSE_SKILL_FILE.exists():
        try:
            content = VIDEO_REVERSE_SKILL_FILE.read_text("utf-8")
            if content.strip():
                return content
        except OSError:
            pass
    return VIDEO_REVERSE_BLUEPRINT_SKILL


@router.get("/video-reverse-blueprint-skill")
def get_video_reverse_blueprint_skill() -> SkillDoc:
    return SkillDoc(content=load_video_reverse_blueprint_skill())


@router.put("/video-reverse-blueprint-skill")
def update_video_reverse_blueprint_skill(body: SkillDoc) -> SkillDoc:
    if not body.content.strip():
        raise HTTPException(400, "视频反推分析 Skill 不能为空")
    VIDEO_REVERSE_SKILL_FILE.parent.mkdir(parents=True, exist_ok=True)
    VIDEO_REVERSE_SKILL_FILE.write_text(body.content, "utf-8")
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
        name = body.name.strip() or "动画制作（当前）"
        description = body.description.strip()
        _save_animation_video_prompt_meta(name, description)
        _clear_skill_cache()
        return VideoPromptSkillDoc(
            id="animation", name=name,
            description=description,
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


@router.delete("/video-prompt-skills/{skill_id}")
def delete_video_prompt_skill(skill_id: str, db: Session = Depends(get_db)) -> dict:
    """删除自定义视频提示词 Skill；引用它的项目回退到动画主 Skill。"""
    if skill_id in {"animation", "live-action"}:
        raise HTTPException(400, "内置视频提示词 Skill 不可删除，但可以修改名称和规则")
    items = _load_custom_video_prompt_skills()
    remaining = [item for item in items if str(item.get("id")) != skill_id]
    if len(remaining) == len(items):
        raise HTTPException(404, "视频生成 Skill 不存在")
    _save_custom_video_prompt_skills(remaining)

    fallback_count = 0
    docs = db.query(Document).filter_by(kind="video_prompt_skill").all()
    for doc in docs:
        try:
            data = json.loads(doc.data)
        except (json.JSONDecodeError, TypeError):
            continue
        if str(data.get("skill_id") or "") == skill_id:
            doc.data = json.dumps({**data, "skill_id": "animation"}, ensure_ascii=False)
            doc.version = (doc.version or 0) + 1
            fallback_count += 1
    db.commit()
    return {"ok": True, "fallback_id": "animation", "fallback_count": fallback_count}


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
    items[index] = {**body.model_dump(), "built_in": skill_id in _BUILTIN_ASSET_STYLE_SKILL_IDS}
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
    if skill_id in _BUILTIN_ASSET_STYLE_SKILL_IDS:
        raise HTTPException(400, "内置资产风格不可删除，但可以编辑；请新增自定义风格后再删除自定义项")
    items = _load_asset_style_skills()
    remaining = [item for item in items if item.get("id") != skill_id]
    if len(remaining) == len(items):
        raise HTTPException(404, "资产风格 Skill 不存在")
    _save_asset_style_skills(remaining)
    return {"ok": True, "fallback_id": "cinematic-stylized-3d"}
