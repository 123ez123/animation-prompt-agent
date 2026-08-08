/** 将存储路径解析为可用图片 URL。
 *
 * - http(s):// 开头 → 直接返回（云存储 URL）
 * - /files/ 开头    → 直接返回（本地文件服务 URL）
 * - 纯相对路径       → 补全为 /files/{pid}/{path}
 *
 * 兼容旧数据（数据库存的是相对路径）和新数据（存完整 URL）。
 */
export function resolveUrl(pathOrUrl: string | undefined | null, pid: string): string {
  if (!pathOrUrl) return "";
  if (pathOrUrl.startsWith("http://") || pathOrUrl.startsWith("https://")) {
    return pathOrUrl;
  }
  if (pathOrUrl.startsWith("/files/")) {
    return pathOrUrl;
  }
  return `/files/${pid}/${pathOrUrl}`;
}
