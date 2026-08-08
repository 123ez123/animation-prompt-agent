"""存储后端抽象层 — 本地文件系统 / 腾讯云 COS。

所有图片写入统一走此模块。切换存储后端只需改配置 `storage_backend` 字段：
  "local"  → 本地文件系统（默认）
  "cos"    → 腾讯云 COS 对象存储

用法:
    from backend.app.services.storage_backend import storage
    url = await storage.save(pid, "assets/character/C01.png", content)
    # url = "/files/p_xxx/assets/character/C01.png"          (local)
    # url = "https://bucket.cos.ap-guangzhou.myqcloud.com/..." (COS)
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from io import BytesIO
from pathlib import Path

import httpx

from ..config import settings


class StorageBackend(ABC):
    """统一的文件存储接口。"""

    @abstractmethod
    async def save(self, project_id: str, relative_path: str, content: bytes) -> str:
        """保存文件，返回完整访问 URL。"""
        ...

    @abstractmethod
    async def save_from_url(self, project_id: str, relative_path: str, source_url: str) -> str:
        """从远程 URL 下载后保存，返回完整访问 URL。"""
        ...


# ═══════════════════════════════════════════════════════════════════════
# 本地文件系统
# ═══════════════════════════════════════════════════════════════════════

class LocalStorageBackend(StorageBackend):
    """本地文件系统 — 图片写入 data/projects/{pid}/ 目录。"""

    def _target(self, project_id: str, relative_path: str) -> Path:
        return settings.data_dir / "projects" / project_id / relative_path

    async def save(self, project_id: str, relative_path: str, content: bytes) -> str:
        target = self._target(project_id, relative_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return f"/files/{project_id}/{relative_path}"

    async def save_from_url(self, project_id: str, relative_path: str, source_url: str) -> str:
        target = self._target(project_id, relative_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.get(source_url)
            resp.raise_for_status()
            target.write_bytes(resp.content)
        return f"/files/{project_id}/{relative_path}"


# ═══════════════════════════════════════════════════════════════════════
# 腾讯云 COS
# ═══════════════════════════════════════════════════════════════════════

class COSStorageBackend(StorageBackend):
    """腾讯云 COS 对象存储。

    需要: pip install cos-python-sdk-v5
    配置: 在设置页面填入 cos_secret_id / cos_secret_key / cos_bucket / cos_region
    """

    def __init__(self):
        self._client = None
        self._bucket = ""
        self._region = ""

    def _ensure_client(self):
        if self._client is not None:
            return
        secret_id = settings.cos_secret_id
        secret_key = settings.cos_secret_key
        self._region = settings.cos_region or "ap-guangzhou"
        self._bucket = settings.cos_bucket
        if not secret_id or not secret_key:
            raise RuntimeError("COS 未配置：请在设置页面填入 SecretId 和 SecretKey")
        if not self._bucket:
            raise RuntimeError("COS 未配置：请在设置页面填入 Bucket 名称")
        try:
            from qcloud_cos import CosConfig, CosS3Client
        except ImportError:
            raise RuntimeError(
                "COS SDK 未安装，请运行: pip install cos-python-sdk-v5"
            )
        config = CosConfig(
            Region=self._region,
            SecretId=secret_id,
            SecretKey=secret_key,
        )
        self._client = CosS3Client(config)

    def _key(self, project_id: str, relative_path: str) -> str:
        return f"{project_id}/{relative_path}"

    def _url(self, key: str) -> str:
        return f"https://{self._bucket}.cos.{self._region}.myqcloud.com/{key}"

    async def save(self, project_id: str, relative_path: str, content: bytes) -> str:
        self._ensure_client()
        key = self._key(project_id, relative_path)
        self._client.put_object(
            Bucket=self._bucket,
            Key=key,
            Body=BytesIO(content),
            ContentType="image/png",
        )
        return self._url(key)

    async def save_from_url(self, project_id: str, relative_path: str, source_url: str) -> str:
        # 下载到内存 → 上传 COS（不落盘）
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.get(source_url)
            resp.raise_for_status()
            content = resp.content
        return await self.save(project_id, relative_path, content)


# ═══════════════════════════════════════════════════════════════════════
# 单例
# ═══════════════════════════════════════════════════════════════════════

_storage: StorageBackend | None = None


def get_storage() -> StorageBackend:
    """根据配置返回当前存储后端（单例）。"""
    global _storage
    if _storage is None:
        backend_type = getattr(settings, "storage_backend", "local") or "local"
        if backend_type == "cos":
            _storage = COSStorageBackend()
        else:
            _storage = LocalStorageBackend()
    return _storage
