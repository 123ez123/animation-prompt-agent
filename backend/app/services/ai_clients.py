"""AI 客户端封装 — MiniMax M3 LLM (primary) + Qwen/DeepSeek/Kimi (fallback) + Runninghub 图片生成。"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from pathlib import Path
from typing import Any

import httpx
from openai import AsyncOpenAI

from ..config import settings

logger = logging.getLogger(__name__)


class LLMClient:
    """MiniMax M3 LLM (primary) + Qwen/DeepSeek/Kimi (fallback) — OpenAI 兼容 API。

    调用 chat() 时优先使用 MiniMax M3，若失败则自动降级到 Qwen/DeepSeek/Kimi。
    """

    def __init__(self):
        self._primary_client: AsyncOpenAI | None = None
        self._fallback_client: AsyncOpenAI | None = None
        self._qwen_client: AsyncOpenAI | None = None
        self._minimax_client: AsyncOpenAI | None = None

    @property
    def is_configured(self) -> bool:
        return bool(
            settings.minimax_api_key
            or settings.qwen_api_key
            or settings.llm_api_key
            or settings.llm_fallback_api_key
        )

    def _get_primary_client(self) -> AsyncOpenAI | None:
        if not settings.llm_api_key:
            return None
        if self._primary_client is None:
            self._primary_client = AsyncOpenAI(
                base_url=settings.llm_api_base,
                api_key=settings.llm_api_key,
                timeout=httpx.Timeout(180.0, connect=10.0),
            )
        return self._primary_client

    def _get_fallback_client(self) -> AsyncOpenAI | None:
        if not settings.llm_fallback_api_key:
            return None
        if self._fallback_client is None:
            self._fallback_client = AsyncOpenAI(
                base_url=settings.llm_fallback_api_base,
                api_key=settings.llm_fallback_api_key,
                timeout=httpx.Timeout(180.0, connect=10.0),
            )
        return self._fallback_client

    def _get_qwen_client(self) -> AsyncOpenAI | None:
        if not settings.qwen_api_key:
            return None
        if self._qwen_client is None:
            self._qwen_client = AsyncOpenAI(
                base_url=settings.qwen_api_base,
                api_key=settings.qwen_api_key,
                timeout=httpx.Timeout(180.0, connect=10.0),
            )
        return self._qwen_client

    def _get_minimax_client(self) -> AsyncOpenAI | None:
        """MiniMax M3（OpenAI 兼容端点 /v1），复用音色设计的 minimax_api_key。"""
        if not settings.minimax_api_key:
            return None
        if self._minimax_client is None:
            self._minimax_client = AsyncOpenAI(
                base_url=settings.minimax_llm_api_base,
                api_key=settings.minimax_api_key,
                # 每批 10 段电影模式提示词耗时可达数分钟，读超时放宽到 20 分钟。
                timeout=httpx.Timeout(1200.0, connect=10.0),
            )
        return self._minimax_client

    @staticmethod
    def _is_kimi_model(model: str) -> bool:
        """Kimi 模型（kimi-for-coding / k3 / k3-256k）要求 temperature=1。"""
        return bool(model and (model.startswith("kimi-") or model.startswith("k3")))

    @staticmethod
    def _is_minimax_model(model: str) -> bool:
        """MiniMax 模型（MiniMax-M3 等）用 max_completion_tokens + thinking 字段。"""
        return bool(model and model.lower().startswith("minimax"))

    @staticmethod
    def _clamp_max_tokens(model: str, max_tokens: int) -> int:
        """不同模型 max_tokens 上限不同。

        DeepSeek / Qwen-VL 系列为 8192；qwen3.8-max 等旗舰文本模型为 128K；
        Kimi / MiniMax-M3 上限更大，不额外限制。
        """
        if model.startswith("deepseek"):
            return min(max_tokens, 8192)
        if model.startswith("qwen"):
            if "max" in model and "vl" not in model:
                return min(max_tokens, 131072)
            return min(max_tokens, 8192)
        return max_tokens

    async def _do_chat(
        self,
        client: AsyncOpenAI,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
        response_format: dict[str, Any] | None,
        reasoning_effort: str | None = None,
    ) -> str:
        # Kimi 模型只接受 temperature=1
        effective_temp = 1.0 if self._is_kimi_model(model) else temperature
        effective_max_tokens = self._clamp_max_tokens(model, max_tokens)
        if self._is_minimax_model(model):
            # MiniMax-M3 用 max_completion_tokens；默认 adaptive thinking 会额外消耗
            # 输出 token，资产描述/提示词等确定性任务直接禁用思考，更快更省。
            kwargs: dict[str, Any] = {
                "model": model,
                "messages": messages,
                "temperature": effective_temp,
                "max_completion_tokens": effective_max_tokens,
                "extra_body": {"thinking": {"type": "disabled"}},
            }
        else:
            kwargs: dict[str, Any] = {
                "model": model,
                "messages": messages,
                "temperature": effective_temp,
                "max_tokens": effective_max_tokens,
            }
        if response_format:
            kwargs["response_format"] = response_format
        # reasoning_effort 是 Kimi 特有参数，Qwen/DeepSeek 不识别，仅对 Kimi 模型下发
        if reasoning_effort and self._is_kimi_model(model):
            kwargs["extra_body"] = {"reasoning_effort": reasoning_effort}
        response = await client.chat.completions.create(**kwargs)
        msg = response.choices[0].message
        content = msg.content or ""
        # 推理模型可能把输出放在 reasoning_content 中
        if not content and hasattr(msg, "reasoning_content") and msg.reasoning_content:
            content = msg.reasoning_content or ""
        return content

    @staticmethod
    def _has_images(messages: list[dict[str, Any]]) -> bool:
        """检测消息中是否包含图片（多模态内容）。"""
        for m in messages:
            content = m.get("content", "")
            if isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "image_url":
                        return True
        return False

    @staticmethod
    def _is_night() -> bool:
        """当前是否为夜间（18:00–次日 8:00），用于文字模型峰谷路由。

        按服务器本地时区判断（国内部署即北京时间）。
        """
        hour = time.localtime().tm_hour
        return hour >= 18 or hour < 8

    def _model_candidates(
        self, has_images: bool, model: str | None
    ) -> list[tuple[str, AsyncOpenAI, str]]:
        """按优先级返回 (标签, 客户端, 模型名) 候选列表，chat() 依次尝试。

        - MiniMax M3 是默认主模型（多模态 + 1M 上下文），始终排最前。
        - 含图片：MiniMax → Qwen → Kimi 兜底。DeepSeek 不支持看图，不参与。
        - 纯文字：MiniMax → 夜间 DeepSeek、白天 Qwen 主；兜底 Kimi → 剩余那家。
        """
        minimax = self._get_minimax_client()
        qwen = self._get_qwen_client()
        kimi = self._get_primary_client()
        deepseek = self._get_fallback_client()

        cands: list[tuple[str, AsyncOpenAI, str]] = []
        if minimax is not None:
            cands.append(("MiniMax", minimax, model or settings.minimax_llm_model))

        if has_images:
            if qwen is not None:
                cands.append(("Qwen", qwen, model or settings.qwen_model))
            if kimi is not None:
                cands.append(("Kimi", kimi, model or settings.llm_model))
            return cands

        if self._is_night():
            # 夜间主：DeepSeek（空闲时段便宜）
            if deepseek is not None:
                cands.append(("DeepSeek", deepseek, model or settings.llm_fallback_model))
            if qwen is not None:
                cands.append(("Qwen", qwen, model or settings.qwen_model))
            if kimi is not None:
                cands.append(("Kimi", kimi, model or settings.llm_model))
        else:
            # 白天主：Qwen（最省）
            if qwen is not None:
                cands.append(("Qwen", qwen, model or settings.qwen_model))
            if kimi is not None:
                cands.append(("Kimi", kimi, model or settings.llm_model))
            if deepseek is not None:
                cands.append(("DeepSeek", deepseek, model or settings.llm_fallback_model))
        return cands

    async def chat(
        self,
        messages: list[dict[str, Any]],
        model: str | None = None,
        temperature: float = 0,
        max_tokens: int = 8192,
        response_format: dict[str, Any] | None = None,
        reasoning_effort: str | None = None,
    ) -> str:
        has_images = self._has_images(messages)
        candidates = self._model_candidates(has_images, model)
        if not candidates:
            raise RuntimeError(
                "没有可用的大模型：请至少配置 MiniMax / Qwen / Kimi / DeepSeek 其中之一的 API Key"
            )

        errors: list[str] = []
        for idx, (label, client, m) in enumerate(candidates):
            try:
                if idx > 0:
                    logger.warning("主模型失败，降级到 %s 模型: %s", label, m)
                else:
                    logger.info("使用主模型 %s: %s", label, m)
                return await self._do_chat(
                    client, m, messages, temperature, max_tokens, response_format,
                    reasoning_effort=reasoning_effort,
                )
            except Exception as e:
                errors.append(f"{label}: {e}")
                logger.warning("%s 调用失败: %s", label, e)
        raise RuntimeError("所有候选模型均调用失败。 " + "  ".join(errors))


class VisionClient:
    """Kimi Vision — 看图理解，OpenAI 兼容 API（Kimi 原生支持多模态）。

    如果未配置 Vision API Key，analyze_image 会返回空字符串，
    让调用方改用 LLM 文字描述代替图片分析。
    """

    @property
    def is_configured(self) -> bool:
        return bool(settings.qwen_api_key or settings.vision_api_key)

    def _get_client(self) -> AsyncOpenAI | None:
        if not self.is_configured:
            return None
        # 优先使用 Qwen（千问）看图；未配置 Qwen 时回退到 Kimi Vision。
        if settings.qwen_api_key:
            return AsyncOpenAI(
                base_url=settings.qwen_api_base,
                api_key=settings.qwen_api_key,
            )
        return AsyncOpenAI(
            base_url=settings.vision_api_base,
            api_key=settings.vision_api_key,
        )

    def _default_model(self) -> str:
        return settings.qwen_model if settings.qwen_api_key else settings.vision_model

    async def analyze_image(
        self,
        image_url: str,
        prompt: str = "请详细描述这张图片的内容。",
        model: str | None = None,
    ) -> str:
        """分析单张图片。image_url 可以是 http URL 或 base64 data URI。
        如果 Kimi Vision 未配置，返回空字符串（调用方应回退到 LLM 文字描述）。"""
        if not self.is_configured:
            return ""
        client = self._get_client()
        if client is None:
            return ""
        response = await client.chat.completions.create(
            model=model or self._default_model(),
            messages=[{
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": image_url}},
                    {"type": "text", "text": prompt},
                ],
            }],
            max_tokens=2048,
        )
        return response.choices[0].message.content or ""

    async def analyze_images(
        self,
        image_urls: list[str],
        prompt: str = "请详细描述这些图片的内容。",
        model: str | None = None,
    ) -> str:
        """分析多张图片。如果 Kimi Vision 未配置，返回空字符串。"""
        if not self.is_configured:
            return ""
        client = self._get_client()
        if client is None:
            return ""
        content: list[dict] = []
        for url in image_urls:
            content.append({"type": "image_url", "image_url": {"url": url}})
        content.append({"type": "text", "text": prompt})

        response = await client.chat.completions.create(
            model=model or self._default_model(),
            messages=[{"role": "user", "content": content}],
            max_tokens=2048,
        )
        return response.choices[0].message.content or ""


class ImageGenClient:
    """Runninghub 图片生成 — 异步任务 API。"""

    @property
    def is_configured(self) -> bool:
        return bool(settings.image_api_key)

    @property
    def api_key(self) -> str:
        return settings.image_api_key

    @property
    def base_url(self) -> str:
        return settings.image_api_base

    async def submit_task(self, endpoint: str, payload: dict[str, Any]) -> str:
        """提交异步任务，返回 taskId。"""
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        url = f"{self.base_url}/openapi/v2/{endpoint}"
        # write 超时放大：图生图会传 base64 参考图，body 大，默认 5s 写超时会 WriteTimeout
        async with httpx.AsyncClient(timeout=httpx.Timeout(connect=15, read=120, write=120, pool=15)) as client:
            resp = await client.post(url, headers=headers, json=payload)
            print(f"[submit_task] {endpoint} status={resp.status_code} body={resp.text[:200]}", flush=True)
            if resp.status_code >= 400:
                detail = resp.text[:500]
                raise RuntimeError(f"Runninghub API 返回 {resp.status_code}: {detail}")
            data = resp.json()
            task_id = data.get("taskId") or data.get("data", {}).get("taskId", "")
            if not task_id:
                raise RuntimeError(f"Runninghub 返回中未找到 taskId: {json.dumps(data, ensure_ascii=False)[:500]}")
            return task_id

    async def poll_task(
        self,
        task_id: str,
        max_wait: int = 300,
        interval: float = 3.0,
    ) -> dict[str, Any]:
        """轮询任务结果。"""
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        elapsed = 0.0
        async with httpx.AsyncClient(timeout=15) as client:
            while elapsed < max_wait:
                resp = await client.post(
                    f"{self.base_url}/openapi/v2/query",
                    headers=headers,
                    json={"taskId": task_id},
                )
                resp.raise_for_status()
                data = resp.json()
                status = data.get("status", "")
                if status in ("SUCCESS", "FAILED", "CANCEL"):
                    return data
                await asyncio.sleep(interval)
                elapsed += interval
        return {"status": "TIMEOUT", "errorMessage": f"任务 {task_id} 超时（{max_wait}s）"}

    async def generate_image(
        self,
        prompt: str,
        endpoint: str | None = None,
        aspect_ratio: str = "16:9",
        resolution: str = "2k",
        extra_params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """提交文生图任务并等待完成。默认 16:9, 2K。
        参数遵循 Runninghub 标准模型 API：prompt, resolution, aspectRatio。"""
        ep = endpoint or settings.image_endpoint
        if not ep:
            raise ValueError("未配置文生图端点")
        params: dict[str, Any] = {
            "prompt": prompt,
            "aspectRatio": aspect_ratio,
            "resolution": resolution,
        }
        if extra_params:
            params.update(extra_params)
        task_id = await self.submit_task(ep, params)
        result = await self.poll_task(task_id)
        return {"task_id": task_id, **result}

    async def generate_image_to_image(
        self,
        prompt: str,
        image_urls: list[str],
        endpoint: str | None = None,
        aspect_ratio: str = "16:9",
        resolution: str = "2k",
        extra_params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """提交图生图任务并等待完成。默认 16:9, 2K。
        参数遵循 Runninghub 标准模型 API：imageUrls (数组, ≤14), prompt, resolution, aspectRatio。"""
        ep = endpoint or settings.image_to_image_endpoint
        if not ep:
            raise ValueError("未配置图生图端点")
        params: dict[str, Any] = {
            "imageUrls": image_urls[:14],  # API 限制最多 14 张
            "prompt": prompt,
            "aspectRatio": aspect_ratio,
            "resolution": resolution,
        }
        if extra_params:
            params.update(extra_params)
        task_id = await self.submit_task(ep, params)
        result = await self.poll_task(task_id)
        return {"task_id": task_id, **result}

    async def download_image(self, url: str, save_path: str) -> None:
        """下载生成的图片到本地。"""
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            Path(save_path).parent.mkdir(parents=True, exist_ok=True)
            Path(save_path).write_bytes(resp.content)


class MiniMaxVoiceDesignClient:
    """MiniMax 音色设计 API。

    官方 voice_design 接口返回 trial_audio 的 hex 字符串，不是下载链接。
    调用方需要把 hex 解码成音频二进制后再保存到资产库。
    """

    @property
    def is_configured(self) -> bool:
        return bool(getattr(settings, "minimax_api_key", ""))

    @property
    def base_url(self) -> str:
        return (getattr(settings, "minimax_api_base", "") or "https://api.minimaxi.com").rstrip("/")

    @property
    def api_key(self) -> str:
        return getattr(settings, "minimax_api_key", "")

    async def design_voice(
        self,
        *,
        prompt: str,
        preview_text: str,
        voice_id: str = "",
        aigc_watermark: bool = False,
    ) -> dict[str, Any]:
        if not self.is_configured:
            raise RuntimeError("MiniMax API Key 未配置，请先在设置或 .env 中配置")
        payload: dict[str, Any] = {
            "prompt": prompt,
            "preview_text": preview_text,
            "aigc_watermark": aigc_watermark,
        }
        if voice_id:
            payload["voice_id"] = voice_id
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        async with httpx.AsyncClient(timeout=httpx.Timeout(90.0, connect=10.0)) as client:
            resp = await client.post(f"{self.base_url}/v1/voice_design", headers=headers, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"MiniMax 音色设计返回 {resp.status_code}: {resp.text[:500]}")
        data = resp.json()
        base_resp = data.get("base_resp") or {}
        status_code = base_resp.get("status_code", 0)
        if status_code not in (0, "0", None):
            raise RuntimeError(f"MiniMax 音色设计失败: {base_resp.get('status_msg') or data}")
        if not data.get("trial_audio"):
            raise RuntimeError("MiniMax 未返回 trial_audio 音频数据")
        return data

    @staticmethod
    def decode_trial_audio(trial_audio: str) -> bytes:
        """把 MiniMax 返回的 hex 音频转成二进制。"""
        compact = "".join(str(trial_audio or "").split())
        if not compact:
            raise ValueError("trial_audio 为空")
        try:
            return bytes.fromhex(compact)
        except ValueError as exc:
            raise ValueError("trial_audio 不是有效的 hex 编码") from exc

    @staticmethod
    def audio_extension(audio: bytes) -> str:
        """根据文件头判断扩展名；MiniMax 常见返回为 MP3。"""
        if audio.startswith(b"RIFF") and audio[8:12] == b"WAVE":
            return ".wav"
        if audio.startswith(b"ID3") or audio[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
            return ".mp3"
        if audio.startswith(b"OggS"):
            return ".ogg"
        if audio.startswith(b"fLaC"):
            return ".flac"
        return ".mp3"


class ArkVideoClient:
    """火山方舟 Seedance 视频生成客户端。

    使用官方异步任务接口：
    POST /contents/generations/tasks 创建任务，GET /contents/generations/tasks/{id} 查询。
    """

    @property
    def is_configured(self) -> bool:
        return bool(getattr(settings, "ark_api_key", ""))

    @property
    def api_key(self) -> str:
        return getattr(settings, "ark_api_key", "")

    @property
    def base_url(self) -> str:
        return (getattr(settings, "ark_api_base", "") or "https://ark.cn-beijing.volces.com/api/v3").rstrip("/")

    @property
    def default_model(self) -> str:
        return getattr(settings, "ark_video_model", "") or "doubao-seedance-2-0-mini-260615"

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    async def create_video_task(
        self,
        *,
        content: list[dict[str, Any]],
        model: str | None = None,
        resolution: str = "480p",
        ratio: str = "16:9",
        duration: int = 5,
        watermark: bool = True,
        generate_audio: bool = True,
    ) -> dict[str, Any]:
        if not self.is_configured:
            raise RuntimeError("火山方舟 ARK_API_KEY 未配置")
        payload = {
            "model": model or self.default_model,
            "content": content,
            "resolution": resolution,
            "ratio": ratio,
            "duration": duration,
            "watermark": watermark,
            "generate_audio": generate_audio,
        }
        async with httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=10.0)) as client:
            resp = await client.post(
                f"{self.base_url}/contents/generations/tasks",
                headers=self._headers(),
                json=payload,
            )
        if resp.status_code >= 400:
            raise RuntimeError(f"火山方舟创建视频任务返回 {resp.status_code}: {resp.text[:500]}")
        data = resp.json()
        task_id = data.get("id") or data.get("task_id") or data.get("data", {}).get("id") or data.get("data", {}).get("task_id")
        if not task_id:
            raise RuntimeError(f"火山方舟未返回任务 ID: {json.dumps(data, ensure_ascii=False)[:500]}")
        return {"task_id": task_id, "raw": data, "payload": payload}

    async def get_video_task(self, task_id: str) -> dict[str, Any]:
        if not self.is_configured:
            raise RuntimeError("火山方舟 ARK_API_KEY 未配置")
        async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=10.0)) as client:
            resp = await client.get(
                f"{self.base_url}/contents/generations/tasks/{task_id}",
                headers=self._headers(),
            )
        if resp.status_code >= 400:
            raise RuntimeError(f"火山方舟查询视频任务返回 {resp.status_code}: {resp.text[:500]}")
        return resp.json()

    @staticmethod
    def extract_video_url(data: dict[str, Any]) -> str:
        """兼容 SDK/REST 常见返回结构，递归找 video_url/url。"""
        def walk(value: Any) -> str:
            if isinstance(value, dict):
                for key in ("video_url", "videoUrl"):
                    if isinstance(value.get(key), str) and value[key]:
                        return value[key]
                if isinstance(value.get("url"), str) and re.search(r"\.(mp4|mov|webm)(\?|$)", value["url"], re.I):
                    return value["url"]
                for child in value.values():
                    found = walk(child)
                    if found:
                        return found
            elif isinstance(value, list):
                for item in value:
                    found = walk(item)
                    if found:
                        return found
            return ""

        return walk(data)

    @staticmethod
    def extract_usage(data: dict[str, Any]) -> dict[str, int]:
        """从查询任务返回里提取 usage（completion_tokens/total_tokens）。

        计费对账依据是 usage.completion_tokens；视频生成不统计输入 token，
        故 total_tokens == completion_tokens。任务完成后该字段才会出现。
        """
        usage = data.get("usage")
        if not isinstance(usage, dict):
            usage = data.get("data", {})
            if isinstance(usage, dict):
                usage = usage.get("usage")
        if not isinstance(usage, dict):
            return {}
        out: dict[str, int] = {}
        for key in ("completion_tokens", "total_tokens"):
            val = usage.get(key)
            if isinstance(val, (int, float)):
                out[key] = int(val)
        return out

    @staticmethod
    def task_status(data: dict[str, Any]) -> str:
        return str(data.get("status") or data.get("data", {}).get("status") or "").lower()


# 全局单例
llm_client = LLMClient()
vision_client = VisionClient()
image_gen_client = ImageGenClient()
voice_design_client = MiniMaxVoiceDesignClient()
ark_video_client = ArkVideoClient()
