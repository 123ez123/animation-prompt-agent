"""AI 客户端封装 — RunningHub LLM (primary) + MiniMax/Qwen/DeepSeek/Kimi (fallback)。"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import threading
import time
import weakref
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import httpx
from openai import AsyncOpenAI

from ..config import settings

logger = logging.getLogger(__name__)

_video_submit_gates: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()
_video_submit_gates_lock = threading.Lock()


def _video_submit_gate() -> asyncio.Semaphore:
    """Return a loop-local gate shared by every paid video provider."""
    loop = asyncio.get_running_loop()
    with _video_submit_gates_lock:
        gate = _video_submit_gates.get(loop)
        if gate is None:
            gate = asyncio.Semaphore(3)
            _video_submit_gates[loop] = gate
        return gate


class LLMClient:
    """RunningHub LLM (primary) + MiniMax/Qwen/DeepSeek/Kimi (fallback) — OpenAI 兼容 API。

    调用 chat() 时优先使用 MiniMax M3，若失败则自动降级到 Qwen/DeepSeek/Kimi。
    """

    def __init__(self):
        self._primary_client: AsyncOpenAI | None = None
        self._fallback_client: AsyncOpenAI | None = None
        self._qwen_client: AsyncOpenAI | None = None
        self._minimax_client: AsyncOpenAI | None = None
        self._runninghub_client: AsyncOpenAI | None = None

    @property
    def is_configured(self) -> bool:
        return bool(
            settings.minimax_api_key
            or settings.image_api_key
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
                max_retries=0,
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
                max_retries=0,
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
                max_retries=0,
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
                max_retries=0,
                # 每批 10 段电影模式提示词耗时可达数分钟，读超时放宽到 20 分钟。
                timeout=httpx.Timeout(1200.0, connect=10.0),
            )
        return self._minimax_client

    def _get_runninghub_client(self) -> AsyncOpenAI | None:
        """RunningHub LLM 网关，复用图片生成使用的 Enterprise-Shared Key。"""
        if not settings.image_api_key:
            return None
        if self._runninghub_client is None:
            self._runninghub_client = AsyncOpenAI(
                base_url=settings.runninghub_llm_api_base,
                api_key=settings.image_api_key,
                max_retries=0,
                timeout=httpx.Timeout(180.0, connect=10.0),
            )
        return self._runninghub_client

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

        - RunningHub 是默认主模型，使用设置页选择的模型。
        - MiniMax M3 是第一兜底模型。
        - 含图片：RunningHub → MiniMax → Qwen → Kimi。DeepSeek 不支持看图，不参与。
        - 纯文字：RunningHub → MiniMax → 夜间 DeepSeek、白天 Qwen → Kimi → 剩余那家。
        """
        minimax = self._get_minimax_client()
        qwen = self._get_qwen_client()
        kimi = self._get_primary_client()
        deepseek = self._get_fallback_client()
        runninghub = self._get_runninghub_client()

        cands: list[tuple[str, AsyncOpenAI, str]] = []
        if runninghub is not None:
            cands.append(("RunningHub", runninghub, model or settings.runninghub_llm_model))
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
                max_retries=0,
            )
        return AsyncOpenAI(
            base_url=settings.vision_api_base,
            api_key=settings.vision_api_key,
            max_retries=0,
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
        response_format: dict[str, Any] | None = None,
        max_tokens: int | None = None,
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

        kwargs: dict[str, Any] = {
            "model": model or self._default_model(),
            "messages": [{"role": "user", "content": content}],
            "max_tokens": max_tokens or (8192 if response_format else 2048),
        }
        if response_format:
            kwargs["response_format"] = response_format
        response = await client.chat.completions.create(**kwargs)
        return response.choices[0].message.content or ""


def _network_error(e: Exception, action: str) -> RuntimeError | None:
    """把 httpx 网络层异常翻译成用户可读的『网络原因』错误；非网络异常返回 None。

    默认透传会得到 WriteTimeout('') / ReadError('') 这类 str 为空的报错，
    界面上看不出是网络问题，误以为参数或图片有误。这里统一收口。
    """
    if isinstance(e, httpx.ConnectTimeout):
        reason = "连接超时（代理节点慢 / 线路不通）"
    elif isinstance(e, (httpx.ReadTimeout, httpx.WriteTimeout, httpx.PoolTimeout)):
        reason = "请求超时（线路慢，与参数/图片无关）"
    elif isinstance(e, httpx.ConnectError):
        reason = "无法建立连接（DNS / 代理 / 线路问题）"
    elif isinstance(e, (httpx.ReadError, httpx.WriteError)):
        reason = "连接被中断（线路不稳定）"
    elif isinstance(e, httpx.TimeoutException):
        reason = "请求超时"
    elif isinstance(e, httpx.NetworkError):
        reason = "网络错误"
    elif isinstance(e, httpx.TransportError):
        reason = "网络传输错误"
    else:
        return None
    return RuntimeError(f"网络原因：{action}时{reason}")


async def _guard_network(action: str, coro):
    """执行一次网络调用，把 httpx 网络异常翻译成『网络原因』错误；其他异常原样抛出。"""
    try:
        return await coro
    except httpx.HTTPError as e:
        err = _network_error(e, action)
        if err:
            raise err from e
        raise


class ImageGenClient:
    """Runninghub 图片生成 — 异步任务 API。"""

    # 限制并发提交：批量渲染多段时并发提交会撑爆连接导致 ReadTimeout
    _submit_semaphore = asyncio.Semaphore(6)
    # 限制并发上传：本地参考图需先上传换 download_url，多图并发上传避免打爆连接
    _upload_semaphore = asyncio.Semaphore(4)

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
        # Never retry a paid create-task POST without a provider-supported
        # idempotency key. A gateway error may happen after upstream accepted
        # the task, so a silent retry can buy the same generation twice.
        async with self._submit_semaphore:
            async with httpx.AsyncClient(timeout=httpx.Timeout(connect=15, read=120, write=120, pool=15)) as client:
                resp = await _guard_network("提交任务到 RunningHub", client.post(url, headers=headers, json=payload))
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
                try:
                    resp = await _guard_network(
                        "查询 RunningHub 任务结果",
                        client.post(
                            f"{self.base_url}/openapi/v2/query",
                            headers=headers,
                            json={"taskId": task_id},
                        ),
                    )
                except RuntimeError as e:
                    # 任务已经提交成功，查询时的网络抖动（超时/中断）不应判死：
                    # RunningHub 侧任务仍在跑，重试查询即可。
                    if str(e).startswith("网络原因"):
                        print(f"[poll_task] {task_id} 查询网络抖动，稍后重试：{e}", flush=True)
                        await asyncio.sleep(interval)
                        elapsed += interval
                        continue
                    raise
                resp.raise_for_status()
                data = resp.json()
                status = data.get("status", "")
                if status in ("SUCCESS", "FAILED", "CANCEL"):
                    return data
                await asyncio.sleep(interval)
                elapsed += interval
        return {"status": "TIMEOUT", "errorMessage": f"任务 {task_id} 查询超时（{max_wait}s），任务可能仍在 RunningHub 运行或已生成，请稍后重试"}

    @staticmethod
    def _data_uri_to_bytes(uri: str) -> tuple[bytes, str, str] | None:
        """解析 data:image/...;base64,... 为 (bytes, mime, 扩展名)；非 data: URI 返回 None。"""
        if not uri.startswith("data:"):
            return None
        try:
            header, b64 = uri.split(",", 1)
            mime = header[5:].split(";")[0].strip() or "image/png"
            ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}.get(mime, ".png")
            return base64.b64decode(b64), mime, ext
        except Exception:
            return None

    async def upload_file(self, file_bytes: bytes, filename: str, mime_type: str) -> str:
        """上传本地文件到 RunningHub，返回可直接用于 imageUrls 的 download_url。

        RunningHub 标准模型 API 的 imageUrls 只接受公网 URL，不接受 base64 data URI；
        本地图片需先 POST /openapi/v2/media/upload/binary 换取 download_url。
        上传是幂等操作，网络抖动（超时/中断）时退避重试，最多 3 次。
        """
        url = f"{self.base_url}/openapi/v2/media/upload/binary"
        headers = {"Authorization": f"Bearer {self.api_key}"}
        last_net_err: RuntimeError | None = None
        for attempt in range(3):
            try:
                async with self._upload_semaphore:
                    async with httpx.AsyncClient(timeout=httpx.Timeout(connect=15, read=60, write=60, pool=15)) as client:
                        resp = await _guard_network("上传参考图到 RunningHub", client.post(url, headers=headers, files={"file": (filename, file_bytes, mime_type)}))
                        if resp.status_code >= 400:
                            raise RuntimeError(f"Runninghub 上传返回 {resp.status_code}: {resp.text[:500]}")
                        data = resp.json()
                        if data.get("code") != 0:
                            raise RuntimeError(f"Runninghub 上传失败: {data.get('message') or data.get('msg') or data}")
                        download_url = (data.get("data") or {}).get("download_url")
                        if not download_url:
                            raise RuntimeError(f"Runninghub 上传响应缺少 download_url: {json.dumps(data, ensure_ascii=False)[:500]}")
                        return download_url
            except RuntimeError as e:
                if str(e).startswith("网络原因") and attempt < 2:
                    last_net_err = e
                    print(f"[upload_file] {filename} 上传网络抖动，第 {attempt + 1} 次重试：{e}", flush=True)
                    await asyncio.sleep(2 * (attempt + 1))
                    continue
                raise
        raise last_net_err if last_net_err else RuntimeError("上传参考图到 RunningHub 失败")

    async def _to_remote_urls(self, image_urls: list[str]) -> list[str]:
        """把 imageUrls 里的 base64 data URI 先上传换 download_url；公网 http(s) URL 原样保留。"""
        out: list[str] = list(image_urls)
        pending: list[tuple[int, bytes, str, str]] = []  # (index, bytes, mime, ext)
        for i, uri in enumerate(out):
            parsed = self._data_uri_to_bytes(uri)
            if parsed:
                pending.append((i, parsed[0], parsed[1], parsed[2]))
        if pending:
            results = await asyncio.gather(
                *(self.upload_file(b, f"ref_{i}{ext}", mime) for i, b, mime, ext in pending)
            )
            for (i, _b, _m, _e), url in zip(pending, results):
                out[i] = url
        return out

    async def generate_image(
        self,
        prompt: str,
        endpoint: str | None = None,
        aspect_ratio: str = "16:9",
        resolution: str = "2k",
        extra_params: dict[str, Any] | None = None,
        on_task_submitted: Callable[[str], None] | None = None,
        existing_task_id: str = "",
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
        task_id = existing_task_id or await self.submit_task(ep, params)
        if on_task_submitted and not existing_task_id:
            on_task_submitted(task_id)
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
        on_task_submitted: Callable[[str], None] | None = None,
        existing_task_id: str = "",
    ) -> dict[str, Any]:
        """提交图生图任务并等待完成。默认 16:9, 2K。
        参数遵循 Runninghub 标准模型 API：imageUrls (公网 URL 数组, ≤10), prompt, resolution, aspectRatio。
        传入的 base64 data URI 会自动先上传到 RunningHub 换取 download_url。"""
        ep = endpoint or settings.image_to_image_endpoint
        if not ep:
            raise ValueError("未配置图生图端点")
        # 本地 base64 参考图先上传换 download_url（imageUrls 只接受公网 URL，不接受 data URI）
        remote_urls = [] if existing_task_id else await self._to_remote_urls(image_urls)
        params: dict[str, Any] = {
            "imageUrls": remote_urls[:10],  # API 限制最多 10 张
            "prompt": prompt,
            "aspectRatio": aspect_ratio,
            "resolution": resolution,
        }
        if extra_params:
            params.update(extra_params)
        task_id = existing_task_id or await self.submit_task(ep, params)
        if on_task_submitted and not existing_task_id:
            on_task_submitted(task_id)
        result = await self.poll_task(task_id)
        return {"task_id": task_id, **result}

    async def download_image(self, url: str, save_path: str) -> None:
        """下载生成的图片到本地。"""
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await _guard_network("下载生成图片", client.get(url))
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


class RunningHubCNVideoClient:
    """RunningHub 国内站标准视频模型客户端。

    该客户端只读取 ``RUNNINGHUB_CN_VIDEO_*``，不会复用海外图片通道的
    ``IMAGE_API_*``，从配置层保证国内、海外链路互不串线。
    """

    MODEL_ENDPOINTS = {
        "seedance-2.0-mini": "rhart-video/sparkvideo-2.0-mini/multimodal-video",
        "seedance-2.0": "rhart-video/sparkvideo-2.0/multimodal-video",
        "minimax-h3": "minimax/hailuo-h3/multimodal-to-video",
        "wan-3.0": "alibaba/wan-3.0/reference-to-video",
    }
    MODEL_ALIASES = {
        "runninghub": "seedance-2.0-mini",
        "runninghub_cn": "seedance-2.0-mini",
        "runninghub-cn": "seedance-2.0-mini",
        "runninghub-cn-seedance-mini": "seedance-2.0-mini",
        "runninghub-cn-seedance": "seedance-2.0",
        "runninghub-cn-minimax-h3": "minimax-h3",
        "runninghub-cn-wan-3.0": "wan-3.0",
    }
    _upload_semaphore = asyncio.Semaphore(3)

    @property
    def is_configured(self) -> bool:
        hostname = (urlparse(self.base_url).hostname or "").lower()
        return bool(getattr(settings, "runninghub_cn_video_api_key", "")) and (hostname == "runninghub.cn" or hostname.endswith(".runninghub.cn"))

    @property
    def api_key(self) -> str:
        return getattr(settings, "runninghub_cn_video_api_key", "")

    @property
    def base_url(self) -> str:
        return (getattr(settings, "runninghub_cn_video_api_base", "") or "https://www.runninghub.cn").rstrip("/")

    @property
    def default_model(self) -> str:
        return self.canonical_model(getattr(settings, "runninghub_cn_video_model", "") or "seedance-2.0-mini")

    @classmethod
    def canonical_model(cls, model: str | None) -> str:
        value = str(model or "").strip().lower()
        value = cls.MODEL_ALIASES.get(value, value)
        if value not in cls.MODEL_ENDPOINTS:
            raise ValueError(f"不支持的 RunningHub 国内视频模型：{model}")
        return value

    def _headers(self, *, json_content: bool = True) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self.api_key}"}
        if json_content:
            headers["Content-Type"] = "application/json"
        return headers

    @staticmethod
    def _decode_data_uri(uri: str) -> tuple[bytes, str, str]:
        try:
            header, encoded = uri.split(",", 1)
            mime = header[5:].split(";", 1)[0] or "application/octet-stream"
            suffix = {
                "image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp",
                "audio/mpeg": ".mp3", "audio/wav": ".wav", "audio/mp4": ".m4a",
                "video/mp4": ".mp4", "video/quicktime": ".mov", "video/webm": ".webm",
            }.get(mime, ".bin")
            return base64.b64decode(encoded), mime, suffix
        except Exception as exc:
            raise ValueError("RunningHub 国内视频参考素材不是有效的 data URI") from exc

    async def upload_data_uri(self, uri: str, index: int) -> str:
        raw, mime, suffix = self._decode_data_uri(uri)
        return await self.upload_bytes(raw, f"video_ref_{index}{suffix}", mime)

    async def upload_bytes(self, raw: bytes, filename: str, mime: str) -> str:
        url = f"{self.base_url}/openapi/v2/media/upload/binary"
        async with self._upload_semaphore:
            async with httpx.AsyncClient(timeout=httpx.Timeout(connect=15, read=120, write=120, pool=15)) as client:
                response = await _guard_network(
                    "上传素材到 RunningHub 国内站",
                    client.post(url, headers=self._headers(json_content=False), files={"file": (filename, raw, mime)}),
                )
        if response.status_code >= 400:
            raise RuntimeError(f"RunningHub 国内站素材上传返回 {response.status_code}: {response.text[:500]}")
        data = response.json()
        payload = data.get("data") if isinstance(data.get("data"), dict) else {}
        remote_url = payload.get("download_url") or payload.get("downloadUrl") or payload.get("url")
        if not remote_url:
            raise RuntimeError(f"RunningHub 国内站素材上传响应缺少 URL: {json.dumps(data, ensure_ascii=False)[:500]}")
        return str(remote_url)

    async def _content_inputs(self, content: list[dict[str, Any]]) -> tuple[str, list[str], list[str], list[str]]:
        prompt = ""
        buckets: dict[str, list[str]] = {"image": [], "video": [], "audio": []}
        pending: list[tuple[str, str, int, str]] = []
        for item in content:
            kind = str(item.get("type") or "")
            if kind == "text":
                prompt = str(item.get("text") or prompt)
                continue
            media_kind = "image" if kind == "image_url" else "video" if kind == "video_url" else "audio" if kind == "audio_url" else ""
            if not media_kind:
                continue
            source = item.get(f"{media_kind}_url")
            source_url = str(source.get("url") or "") if isinstance(source, dict) else str(source or "")
            source_path = str(source.get("path") or "") if isinstance(source, dict) else ""
            if source_url.startswith("data:"):
                pending.append((media_kind, source_url, len(pending) + 1, "data"))
            elif source_url.startswith(("http://", "https://")):
                buckets[media_kind].append(source_url)
            elif source_path:
                pending.append((media_kind, source_path, len(pending) + 1, "path"))
        if pending:
            async def upload(item: tuple[str, str, int, str]) -> str:
                _kind, value, index, source_type = item
                if source_type == "data":
                    return await self.upload_data_uri(value, index)
                path = Path(value)
                mime = {".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm", ".mkv": "video/x-matroska"}.get(path.suffix.lower(), "application/octet-stream")
                return await self.upload_bytes(path.read_bytes(), path.name, mime)
            uploaded = await asyncio.gather(*(upload(item) for item in pending))
            for (kind, _value, _index, _source_type), remote_url in zip(pending, uploaded):
                buckets[kind].append(remote_url)
        return prompt, buckets["image"], buckets["video"], buckets["audio"]

    async def create_video_task(
        self, *, content: list[dict[str, Any]], model: str | None, resolution: str,
        ratio: str, duration: int, generate_audio: bool = True,
    ) -> dict[str, Any]:
        if not self.is_configured:
            raise RuntimeError("RunningHub 国内站视频 API Key 未配置，请先到设置 → 视频生成中配置")
        model_id = self.canonical_model(model or self.default_model)
        prompt, image_urls, video_urls, audio_urls = await self._content_inputs(content)
        payload = self.build_payload(
            model_id, prompt, image_urls, video_urls, audio_urls,
            resolution=resolution, ratio=ratio, duration=duration, generate_audio=generate_audio,
        )
        endpoint = self.MODEL_ENDPOINTS[model_id]
        async with _video_submit_gate():
            async with httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=15.0)) as client:
                response = await _guard_network(
                    "提交视频任务到 RunningHub 国内站",
                    client.post(f"{self.base_url}/openapi/v2/{endpoint}", headers=self._headers(), json=payload),
                )
        if response.status_code >= 400:
            raise RuntimeError(f"RunningHub 国内站创建视频任务返回 {response.status_code}: {response.text[:500]}")
        data = response.json()
        task_id = data.get("taskId") or (data.get("data") or {}).get("taskId")
        if not task_id:
            raise RuntimeError(f"RunningHub 国内站未返回 taskId: {json.dumps(data, ensure_ascii=False)[:500]}")
        return {"task_id": str(task_id), "raw": data, "payload": payload, "model": model_id}

    @classmethod
    def build_payload(
        cls, model_id: str, prompt: str, image_urls: list[str], video_urls: list[str],
        audio_urls: list[str], *, resolution: str, ratio: str, duration: int,
        generate_audio: bool,
    ) -> dict[str, Any]:
        """把平台统一参数转换为三个官方端点各自的请求 Schema。"""
        model_id = cls.canonical_model(model_id)
        duration_text = str(duration)
        if model_id in {"seedance-2.0-mini", "seedance-2.0"}:
            requested_resolution = str(resolution or "480p").lower()
            supported_resolutions = {"480p", "720p", "1080p"} if model_id == "seedance-2.0" else {"480p", "720p"}
            applied_resolution = requested_resolution if requested_resolution in supported_resolutions else "480p"
            payload: dict[str, Any] = {
                "prompt": prompt, "resolution": applied_resolution, "duration": duration_text,
                "imageUrls": image_urls[:9], "videoUrls": video_urls[:3], "audioUrls": audio_urls[:3],
                "generateAudio": bool(generate_audio), "ratio": ratio or "adaptive",
                "realPersonMode": False, "conversionSlots": ["all"], "returnLastFrame": False, "seed": -1,
            }
        elif model_id == "minimax-h3":
            payload = {
                "prompt": prompt, "imageUrls": image_urls[:9], "videoUrls": video_urls[:3],
                "audioUrls": audio_urls[:3], "resolution": "2K", "duration": duration_text,
                "ratio": ratio or "adaptive", "aigc_watermark": True,
            }
        else:
            if not (image_urls or video_urls or audio_urls):
                raise ValueError("Wan 3.0 参考生视频至少需要一项图片、视频或音频参考素材")
            requested_resolution = str(resolution or "480p").upper()
            applied_resolution = requested_resolution if requested_resolution in {"480P", "720P", "1080P"} else "480P"
            payload = {
                "prompt": prompt, "imageUrls": image_urls[:10], "videoUrls": video_urls[:5],
                "audioUrls": audio_urls[:5], "resolution": applied_resolution, "aspectRatio": ratio or "adaptive",
                "duration": duration_text, "audio": bool(generate_audio),
            }
        return payload

    async def get_video_task(self, task_id: str) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=10.0)) as client:
            response = await _guard_network(
                "查询 RunningHub 国内站视频任务",
                client.post(f"{self.base_url}/openapi/v2/query", headers=self._headers(), json={"taskId": task_id}),
            )
        if response.status_code >= 400:
            raise RuntimeError(f"RunningHub 国内站查询视频任务返回 {response.status_code}: {response.text[:500]}")
        return response.json()

    @staticmethod
    def task_status(data: dict[str, Any]) -> str:
        return str(data.get("status") or (data.get("data") or {}).get("status") or "").lower()

    @staticmethod
    def extract_video_url(data: dict[str, Any]) -> str:
        for result in data.get("results") or (data.get("data") or {}).get("results") or []:
            if isinstance(result, dict) and isinstance(result.get("url"), str) and result["url"]:
                if str(result.get("outputType") or "").lower() == "video" or re.search(r"\.(mp4|mov|webm)(\?|$)", result["url"], re.I):
                    return result["url"]
        return ""

    @staticmethod
    def extract_usage(data: dict[str, Any]) -> dict[str, Any]:
        usage = data.get("usage") or (data.get("data") or {}).get("usage")
        return usage if isinstance(usage, dict) else {}


class RunningHubWorkflowClient:
    """RunningHub 国内站 ComfyUI 工作流 / AI 应用客户端。

    无限画布工作流节点复用国内站凭证，但与标准视频模型端点保持独立，
    这样动态 ``nodeInfoList`` 不会污染现有图片或视频参数转换逻辑。
    """

    @property
    def is_configured(self) -> bool:
        hostname = (urlparse(self.base_url).hostname or "").lower()
        return bool(self.api_key) and (hostname == "runninghub.cn" or hostname.endswith(".runninghub.cn"))

    @property
    def api_key(self) -> str:
        return getattr(settings, "runninghub_cn_video_api_key", "")

    @property
    def base_url(self) -> str:
        return (getattr(settings, "runninghub_cn_video_api_base", "") or "https://www.runninghub.cn").rstrip("/")

    def _headers(self, *, json_content: bool = True) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self.api_key}"}
        if json_content:
            headers["Content-Type"] = "application/json"
        return headers

    async def upload_bytes(self, raw: bytes, filename: str, mime: str) -> dict[str, Any]:
        if not self.is_configured:
            raise RuntimeError("RunningHub 国内站 API Key 未配置")
        async with httpx.AsyncClient(timeout=httpx.Timeout(connect=15, read=120, write=120, pool=15)) as client:
            response = await _guard_network(
                "上传工作流素材到 RunningHub 国内站",
                client.post(
                    f"{self.base_url}/openapi/v2/media/upload/binary",
                    headers=self._headers(json_content=False),
                    files={"file": (filename, raw, mime)},
                ),
            )
        if response.status_code >= 400:
            raise RuntimeError(f"RunningHub 工作流素材上传返回 {response.status_code}: {response.text[:500]}")
        data = response.json()
        payload = data.get("data") if isinstance(data.get("data"), dict) else {}
        file_name = payload.get("fileName") or payload.get("file_name")
        if not file_name:
            raise RuntimeError(f"RunningHub 工作流素材上传响应缺少 fileName: {json.dumps(data, ensure_ascii=False)[:500]}")
        return {"file_name": str(file_name), "download_url": str(payload.get("download_url") or ""), "raw": data}

    async def create_task(
        self,
        *,
        mode: str,
        resource_id: str,
        node_info_list: list[dict[str, Any]],
        access_password: str = "",
    ) -> dict[str, Any]:
        if not self.is_configured:
            raise RuntimeError("RunningHub 国内站 API Key 未配置")
        if mode not in {"workflow", "ai_app"}:
            raise ValueError("RunningHub 任务类型必须是 workflow 或 ai_app")
        payload: dict[str, Any] = {
            "apiKey": self.api_key,
            "nodeInfoList": node_info_list,
            "workflowId" if mode == "workflow" else "webappId": resource_id,
        }
        if access_password and mode == "workflow":
            payload["accessPassword"] = access_password
        endpoint = "/task/openapi/create" if mode == "workflow" else "/task/openapi/ai-app/run"
        async with _video_submit_gate():
            async with httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=15.0)) as client:
                response = await _guard_network(
                    "提交 RunningHub 工作流任务",
                    client.post(f"{self.base_url}{endpoint}", headers=self._headers(), json=payload),
                )
        if response.status_code >= 400:
            raise RuntimeError(f"RunningHub 工作流创建任务返回 {response.status_code}: {response.text[:500]}")
        data = response.json()
        nested = data.get("data") if isinstance(data.get("data"), dict) else {}
        task_id = data.get("taskId") or nested.get("taskId")
        if not task_id:
            raise RuntimeError(f"RunningHub 工作流未返回 taskId: {json.dumps(data, ensure_ascii=False)[:500]}")
        return {"task_id": str(task_id), "raw": data}

    async def get_task(self, task_id: str) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=10.0)) as client:
            response = await _guard_network(
                "查询 RunningHub 工作流任务",
                client.post(
                    f"{self.base_url}/openapi/v2/query",
                    headers=self._headers(),
                    json={"taskId": task_id},
                ),
            )
        if response.status_code >= 400:
            raise RuntimeError(f"RunningHub 工作流查询返回 {response.status_code}: {response.text[:500]}")
        return response.json()

    @staticmethod
    def task_status(data: dict[str, Any]) -> str:
        return str(data.get("status") or (data.get("data") or {}).get("status") or "").lower()

    @staticmethod
    def extract_results(data: dict[str, Any]) -> list[dict[str, Any]]:
        values = data.get("results") or (data.get("data") or {}).get("results") or []
        return [item for item in values if isinstance(item, dict) and str(item.get("url") or "")]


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
        async with _video_submit_gate():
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
runninghub_cn_video_client = RunningHubCNVideoClient()
runninghub_workflow_client = RunningHubWorkflowClient()
