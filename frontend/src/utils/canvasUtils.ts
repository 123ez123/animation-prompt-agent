/**
 * 画布工具函数 — 连线数据流 / @图N 引用 / 序列化 / 节点工厂
 *
 * 与 ReactFlow 解耦（仅依赖 @xyflow/react 的类型），可在组件外单独测试。
 */

import { getIncomers, type Edge, type Node, type XYPosition } from "@xyflow/react";
import { MarkerType } from "@xyflow/react";

// ═══════════════════════════════════════════════════════
// 类型
// ═══════════════════════════════════════════════════════

export interface InputImage {
  nodeId: string;
  url: string;
  name?: string;
  role?: string; // "角色参考" | "场景参考" | "道具参考" | "载具参考" | "构图参考" ...
}

export interface InputMedia extends InputImage {
  mediaType: "image" | "audio" | "video";
  assetId?: string;
}

export type NodeKind = "storyboard" | "asset" | "video" | "text" | "exportImage";

export const IMG_REF_TOKEN = "__img_ref__";

// ═══════════════════════════════════════════════════════
// 角色映射
// ═══════════════════════════════════════════════════════

const ROLE_CN: Record<string, string> = {
  character: "角色参考",
  location: "场景参考",
  prop: "道具参考",
  vehicle: "载具参考",
  sound: "角色音色参考",
  other: "素材参考",
  storyboard: "构图参考",
  export: "生成结果参考",
  video: "画面参考",
};

// ═══════════════════════════════════════════════════════
// collectInputImages — 连线 = 数据流的核心
// ═══════════════════════════════════════════════════════

/** 根据节点类型返回其参考角色标签。 */
export function roleForNode(node: Node): string {
  const d = node.data as Record<string, any>;
  if (node.type === "assetNode") return ROLE_CN[d?.kind] || ROLE_CN.other;
  if (node.type === "storyboardNode") return ROLE_CN.storyboard;
  if (node.type === "exportImageNode") return ROLE_CN.export;
  if (node.type === "videoNode") return ROLE_CN.video;
  return ROLE_CN.other;
}

/** 从节点中提取图片 URL。返回 null 表示无图片可用。 */
export function extractNodeImage(node: Node | undefined): string | null {
  if (!node) return null;
  const d = node.data as Record<string, any>;

  if (node.type === "storyboardNode") return d?.imageUrl || null;
  if (node.type === "assetNode") return d?.kind === "sound" ? null : d?.imageUrl || null;
  if (node.type === "exportImageNode") return d?.imageUrl || null;
  // video / textAnnotation → 不作为图片参考
  return null;
}

/** 收集目标节点的所有直接上游节点图片（1-hop，不递归）。 */
export function collectInputImages(
  targetNodeId: string,
  nodes: Node[],
  edges: Edge[],
): InputImage[] {
  const target = nodes.find((n) => n.id === targetNodeId);
  if (!target) return [];

  const results: InputImage[] = [];
  for (const n of getIncomers(target, nodes, edges)) {
    const d = n.data as Record<string, any>;
    const url = extractNodeImage(n);
    if (!url) continue;
    results.push({
      nodeId: n.id,
      url,
      name: String(d?.name || d?.segmentId || d?.assetId || n.id),
      role: roleForNode(n),
    });
  }
  return results;
}

/** 收集目标节点的所有直接上游素材；声音资产也会进入视频节点。 */
export function collectInputMedia(
  targetNodeId: string,
  nodes: Node[],
  edges: Edge[],
): InputMedia[] {
  const target = nodes.find((n) => n.id === targetNodeId);
  if (!target) return [];

  const results: InputMedia[] = [];
  for (const n of getIncomers(target, nodes, edges)) {
    const d = n.data as Record<string, any>;
    const name = String(d?.name || d?.segmentId || d?.assetId || n.id);
    // 构图图只用于用户在画布中确认镜头，不是视频生成参考。视频必须从
    // 角色/场景/道具/载具等真实资产读取视觉信息，避免把检查用的宫格图传给模型。
    if (n.type === "storyboardNode") continue;
    if (n.type === "assetNode" && d?.kind === "sound" && d?.imageUrl) {
      results.push({
        nodeId: n.id,
        url: String(d.imageUrl),
        name,
        role: roleForNode(n),
        mediaType: "audio",
        assetId: String(d?.assetId || n.id.replace(/^asset-/, "")),
      });
      continue;
    }
    const imageUrl = extractNodeImage(n);
    if (imageUrl) {
      results.push({
        nodeId: n.id,
        url: imageUrl,
        name,
        role: roleForNode(n),
        mediaType: "image",
        assetId: n.type === "assetNode" ? String(d?.assetId || n.id.replace(/^asset-/, "")) : undefined,
      });
    }
  }
  return results;
}

// ═══════════════════════════════════════════════════════
// @图N Ace 文本生成（参考项目的 Ace() 函数）
// ═══════════════════════════════════════════════════════

/** 根据上游图片列表构建 @图N 参考块。 */
export function buildAceText(images: InputImage[]): string {
  if (images.length === 0) return "";
  return images
    .map((img, i) => {
      const role = img.role || ROLE_CN.other;
      const extra = img.name ? ` — ${img.name}` : "";
      return `@图${i + 1}：${role}${extra}`;
    })
    .join("\n");
}

export function buildVideoReferenceText(media: InputMedia[]): string {
  let imageIndex = 0;
  let voiceIndex = 0;
  return media
    .map((item) => {
      if (item.mediaType === "audio") {
        voiceIndex += 1;
        return `@voice${voiceIndex}：${item.role || "角色音色参考"} — ${item.name || item.nodeId}`;
      }
      imageIndex += 1;
      return `@image${imageIndex}：${item.role || ROLE_CN.other} — ${item.name || item.nodeId}`;
    })
    .join("\n");
}

export function stripAutoReferenceText(prompt: string): string {
  return (prompt || "")
    // 后端会把声音参考转成火山方舟识别的 @AudioN；编辑器必须一并清掉旧编号，
    // 再依据当前连线重新编号，避免删除/换线后文字与真正提交的素材错位。
    .replace(/^@(图|image|voice|audio)\d+[：:].*(?:\n|$)/gim, "")
    .replace(/^@资产[：:].*(?:\n|$)/gm, "")
    .replace(/当前参考素材\s*\n(?:^@(图|image|voice|audio)\d+[：:].*(?:\n|$)|^@资产[：:].*(?:\n|$))+/gim, "")
    .replace(/^当前参考素材\s*$/gm, "")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

export function prepareVideoPromptForRender(prompt: string, inputMedia: InputMedia[]): string {
  const cleaned = stripAutoReferenceText(prompt || "");
  const refs = buildVideoReferenceText(inputMedia);
  return [cleaned, refs ? `当前参考素材\n${refs}` : ""].filter(Boolean).join("\n\n");
}

/** 从 prompt 中解析所有 @图N 引用，返回去重排序的索引数组。 */
export function parseImageRefs(prompt: string): number[] {
  const seen = new Set<number>();
  const re = /@图(\d+)/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(prompt)) !== null) {
    const n = Number(m[1]);
    if (n >= 1 && n <= 14) seen.add(n);
  }
  return [...seen].sort((a, b) => a - b);
}

// ═══════════════════════════════════════════════════════
// __img_ref__:N 序列化
// ═══════════════════════════════════════════════════════

/**
 * 保存前：将 prompt 中的图片 URL 替换为 __img_ref__:N token。
 * 返回替换后的文本和更新后的 imagePool。
 */
export function tokenizeRefs(
  prompt: string,
  imagePool: string[],
): { text: string; pool: string[] } {
  if (!prompt || imagePool.length === 0) return { text: prompt || "", pool: imagePool };
  const pool = [...imagePool];
  let text = prompt;
  for (const url of pool) {
    if (!url || !text.includes(url)) continue;
    let idx = pool.indexOf(url);
    if (idx === -1) {
      pool.push(url);
      idx = pool.length - 1;
    }
    text = text.split(url).join(`${IMG_REF_TOKEN}:${idx}`);
  }
  return { text, pool };
}

/**
 * 加载后：将 prompt 中的 __img_ref__:N token 还原为图片 URL。
 */
export function resolveRefs(text: string, imagePool?: string[]): string {
  if (!imagePool?.length) return text || "";
  return (text || "").replace(
    new RegExp(`${IMG_REF_TOKEN.replace(/__/g, "__")}:(\\d+)`, "g"),
    (_m, i) => imagePool[Number(i)] ?? _m,
  );
}

// ═══════════════════════════════════════════════════════
// 渲染前准备：合并 prompt + @图N 块 + 收集参考图
// ═══════════════════════════════════════════════════════

export interface PreparedRender {
  prompt: string;
  referenceImages: InputImage[];
}

/** 为渲染做准备：清理旧自动引用 → 拼接当前连线生成的新鲜 Ace 块 → 收集参考图。 */
export function preparePromptForRender(
  prompt: string,
  inputImages: InputImage[],
  imagePool?: string[],
): PreparedRender {
  const imgs = inputImages.slice(0, 14); // Runninghub API 最多 14 张参考图
  const base = resolveRefs(prompt, imagePool);
  const cleaned = stripAutoReferenceText(base);
  const ace = buildAceText(imgs);
  return {
    prompt: [cleaned, ace].filter(Boolean).join("\n\n"),
    referenceImages: imgs,
  };
}

// ═══════════════════════════════════════════════════════
// 节点工厂
// ═══════════════════════════════════════════════════════

export const NODE_W = 280;
export const ASSET_W = 170;
export const ASSET_H = 150;
export const RESULT_W = 200;
export const RESULT_H = 220;
export const RESULT_GAP = 80;

/** 从资产/结果节点拉出分镜时，给一个可直接生成的基础提示词。 */
export function defaultStoryboardPromptForSource(sourceNode?: Node): string {
  if (!sourceNode) return "";
  const imageUrl = extractNodeImage(sourceNode);
  if (!imageUrl) return "";
  const d = sourceNode.data as Record<string, any>;
  const name = String(d?.name || d?.segmentId || d?.sourceNodeId || sourceNode.id);
  return [
    `请根据 @图1（${name}）作为主要视觉参考，生成一张 16:9 动画预生产分镜构图图。`,
    "要求：保留参考图中的主体视觉特征，画面构图清晰，适合后续视频生成；补充镜头景别、人物/物体位置、动作状态、环境氛围和光影方向。",
  ].join("\n");
}

/** 创建标准节点（供拖线创建 / 面板 / 插入菜单共用）。 */
export function createNode(
  kind: NodeKind,
  position: XYPosition,
  sourceNode?: Node,
): Node {
  const suffix = Date.now();
  const baseId =
    kind === "asset"
      ? "img"
      : kind === "video"
        ? "vid"
        : kind === "text"
          ? "note"
          : kind === "exportImage"
            ? "result"
            : "shot";
  const id = `${baseId}-${suffix}`;

  switch (kind) {
    case "storyboard": {
      const defaultPrompt = defaultStoryboardPromptForSource(sourceNode);
      return {
        id,
        type: "storyboardNode",
        position,
        draggable: true,
        data: {
          segmentId: id,
          scene: "手动添加",
          duration: 0,
          preview: defaultPrompt,
          prompt: defaultPrompt,
          imageUrl: "",
          status: "none",
          assetChips: [],
          imagePool: [],
          // 独立新建的节点是自由生图；从已有素材拖出时才按分镜参考图处理。
          generationMode: sourceNode ? "storyboard" : "freeform",
        },
      };
    }
    case "asset":
      return {
        id,
        type: "assetNode",
        position,
        draggable: true,
        data: { assetId: id, name: "参考图片", kind: "other", imageUrl: "" },
      };
    case "video":
      {
        const d = (sourceNode?.data || {}) as Record<string, any>;
        const inheritedPrompt = String(d?.prompt || d?.preview || "");
        const inheritedSegmentId = String(d?.segmentId || id);
        return {
          id,
          type: "videoNode",
          position,
          draggable: true,
          data: {
            segmentId: inheritedSegmentId,
            scene: String(d?.scene || "视频片段"),
            duration: Number(d?.duration || 0),
            prompt: inheritedPrompt,
            videoUrl: "",
            status: "none",
          },
        };
      }
    case "text":
      return {
        id,
        type: "textAnnotationNode",
        position,
        draggable: true,
        data: { text: "", _nodeId: id },
      };
    case "exportImage":
      return {
        id,
        type: "exportImageNode",
        position,
        draggable: true,
        data: {
          sourceNodeId: sourceNode?.id || "",
          sourcePrompt: "",
          model: "",
          imageUrl: "",
          status: "none",
        },
      };
  }
}

// ═══════════════════════════════════════════════════════
// 连线规则 & 类型推断
// ═══════════════════════════════════════════════════════

/** 每种源节点类型拖线到空白时可以创建的目标节点种类。 */
export const CONNECTABLE_KINDS: Record<string, NodeKind[]> = {
  storyboardNode: ["storyboard", "video", "text", "asset"],
  assetNode: ["storyboard", "video"],
  exportImageNode: ["storyboard", "video"],
  videoNode: ["storyboard", "video", "text"],
  textAnnotationNode: ["video"],
};

const CONNECT_MENU_META: Record<NodeKind, { label: string; icon: string; desc: string }> = {
  storyboard:   { label: "🎬 AI 生成构图", icon: "pic", desc: "提示词 → AI 图片" },
  asset:        { label: "🖼️ 参考图片", icon: "img", desc: "拖入或上传参考素材" },
  video:        { label: "🎥 视频节点", icon: "vid", desc: "视频片段占位" },
  text:         { label: "📝 文字批注", icon: "text", desc: "笔记 / 对白 / 协作标注" },
  exportImage:  { label: "📸 生成结果", icon: "result", desc: "展示 AI 生成结果" },
};

export function getConnectMenuMeta(kind: NodeKind) {
  return CONNECT_MENU_META[kind];
}

export function canConnectNodes(sourceNode: Node | undefined, targetNode: Node | undefined): boolean {
  if (!sourceNode || !targetNode || sourceNode.id === targetNode.id) return false;
  const sourceData = sourceNode.data as Record<string, any>;
  if (sourceNode.type === "assetNode" && sourceData?.kind === "sound") {
    return targetNode.type === "videoNode";
  }
  if (sourceNode.type === "assetNode") {
    return targetNode.type === "storyboardNode" || targetNode.type === "videoNode";
  }
  if (sourceNode.type === "storyboardNode") {
    // 顺序/确认线可以连接后续构图、视频或批注；只有资产线才作为生成参考读取。
    return targetNode.type === "storyboardNode"
      || targetNode.type === "videoNode"
      || targetNode.type === "textAnnotationNode";
  }
  if (sourceNode.type === "exportImageNode") {
    return targetNode.type === "storyboardNode" || targetNode.type === "videoNode";
  }
  if (targetNode.type === "exportImageNode") return true;
  if (sourceNode.type === "textAnnotationNode") {
    return targetNode.type === "storyboardNode" || targetNode.type === "videoNode";
  }
  if (sourceNode.type === "videoNode") return targetNode.type !== "assetNode";
  return false;
}

/** 根据源/目标节点类型推断连线类型。 */
export function inferEdgeType(sourceNode: Node, targetNode: Node): string {
  const s = sourceNode.type;
  const t = targetNode.type;

  if (s === "assetNode" && t === "storyboardNode") return "assetEdge";
  if (s === "exportImageNode" && t === "storyboardNode") return "assetEdge";
  if (t === "exportImageNode") return "assetEdge"; // source → result
  if (s === "storyboardNode" && t === "videoNode") return "workflowEdge";
  // 默认 segment→segment
  return "gradient";
}

/** 根据连线类型生成合适的 markerEnd。 */
export function getMarkerEnd(edgeType: string) {
  if (edgeType === "assetEdge") {
    return {
      type: MarkerType.ArrowClosed,
      color: "#a78bfa",
      width: 12,
      height: 12,
    };
  }
  if (edgeType === "workflowEdge") {
    return {
      type: MarkerType.ArrowClosed,
      color: "#ffffff",
      width: 9,
      height: 9,
    };
  }
  // 默认 gradient
  return {
    type: MarkerType.ArrowClosed,
    color: "#70a7ff",
    width: 10,
    height: 10,
  };
}

// ═══════════════════════════════════════════════════════
// 屏幕坐标 → 画布坐标
// ═══════════════════════════════════════════════════════

/** 从屏幕坐标转换为画布坐标（兼容旧版手动解析 transform）。 */
export function screenToCanvas(
  clientX: number,
  clientY: number,
  viewportEl: HTMLElement | null,
): XYPosition | null {
  if (!viewportEl) return null;
  const rfRect = (viewportEl.parentElement as HTMLElement)?.getBoundingClientRect();
  if (!rfRect) return null;
  const transform = viewportEl.style.transform || "";
  const scaleMatch = transform.match(/scale\(([^)]+)\)/);
  const scale = scaleMatch ? parseFloat(scaleMatch[1]) : 1;
  const translateMatch = transform.match(
    /translate\(([^,]+),\s*([^)]+)\)/,
  );
  const tx = translateMatch ? parseFloat(translateMatch[1]) : 0;
  const ty = translateMatch ? parseFloat(translateMatch[2]) : 0;
  return {
    x: (clientX - (rfRect.left || 0) - tx) / scale,
    y: (clientY - (rfRect.top || 0) - ty) / scale,
  };
}
