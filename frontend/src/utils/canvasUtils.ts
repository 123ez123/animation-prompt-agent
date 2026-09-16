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
  /** 资产节点的稳定素材 ID；非资产节点没有此字段。 */
  assetId?: string;
}

export interface InputMedia extends InputImage {
  mediaType: "image" | "audio" | "video";
  /** 媒体在生成链路中的用途；用于区分单张产物和只供审核的分镜宫格。 */
  mediaUsage?: "generation_output" | "storyboard_confirmation";
}

/**
 * The canvas always identifies a usable media item by an assetId or a nodeId.
 * `label` is deliberately presentation-only: renaming an asset must never
 * change what an existing prompt points at.
 */
export interface AssetReference {
  assetId?: string;
  nodeId?: string;
  label: string;
  role?: string;
  mediaType?: InputMedia["mediaType"];
}

export type PromptSegment =
  | { type: "text"; text: string }
  | ({ type: "asset" } & AssetReference);

/** Persisted with a generation node.  Old nodes simply have no document. */
export interface PromptDocument {
  text: string;
  segments: PromptSegment[];
  references: AssetReference[];
}

export function createPromptDocument(text = "", references: AssetReference[] = []): PromptDocument {
  return {
    text,
    // Text remains for backward compatibility and native textarea editing.
    // References are the source of truth for generation, never the labels.
    segments: text ? [{ type: "text", text }] : [],
    references: references.map((reference) => ({ ...reference })),
  };
}

export function normalizePromptDocument(value: unknown, legacyText = ""): PromptDocument {
  const raw = value as Partial<PromptDocument> | undefined;
  if (!raw || typeof raw !== "object") return createPromptDocument(legacyText);
  const text = typeof raw.text === "string" ? raw.text : legacyText;
  const references = Array.isArray(raw.references)
    ? raw.references.filter((item): item is AssetReference => Boolean(
      item && typeof item === "object" && (typeof item.assetId === "string" || typeof item.nodeId === "string"),
    )).map((item) => ({ ...item, label: String(item.label || item.assetId || item.nodeId || "素材") }))
    : [];
  const segments: PromptSegment[] = Array.isArray(raw.segments)
    ? raw.segments as PromptSegment[]
    : (text ? [{ type: "text" as const, text }] : []);
  return { text, segments, references };
}

export function referenceFromInput(item: InputMedia): AssetReference {
  return {
    assetId: item.assetId,
    nodeId: item.nodeId,
    label: String(item.name || item.assetId || item.nodeId),
    role: item.role,
    mediaType: item.mediaType,
  };
}

export function appendPromptReference(document: PromptDocument, item: InputMedia): PromptDocument {
  const reference = referenceFromInput(item);
  const duplicate = document.references.some((existing) =>
    reference.assetId ? existing.assetId === reference.assetId : existing.nodeId === reference.nodeId,
  );
  const mention = `@${reference.label}`;
  return {
    text: `${document.text}${document.text && !/\s$/.test(document.text) ? " " : ""}${mention} `,
    segments: [...document.segments, { type: "asset", ...reference }, { type: "text", text: " " }],
    references: duplicate ? document.references : [...document.references, reference],
  };
}

export function removePromptReference(document: PromptDocument, reference: AssetReference): PromptDocument {
  const matches = (item: AssetReference) => reference.assetId
    ? item.assetId === reference.assetId
    : item.nodeId === reference.nodeId;
  const mention = `@${reference.label}`;
  return {
    text: document.text.replace(mention, "").replace(/ {2,}/g, " ").trimStart(),
    segments: document.segments.filter((segment) => segment.type !== "asset" || !matches(segment)),
    references: document.references.filter((item) => !matches(item)),
  };
}

/** Refresh only the visible label after an asset rename; the ID binding is untouched. */
export function displayPromptDocument<T extends InputImage>(document: PromptDocument | undefined, inputs: T[], fallback = ""): string {
  if (!document) return fallback;
  let text = document.text || fallback;
  for (const reference of document.references) {
    const input = inputs.find((item) => reference.assetId ? item.assetId === reference.assetId : item.nodeId === reference.nodeId);
    if (!input?.name || input.name === reference.label) continue;
    text = text.split(`@${reference.label}`).join(`@${input.name}`);
  }
  return text;
}

export type NodeKind = "storyboard" | "asset" | "video" | "text" | "exportImage" | "runninghubWorkflow";

export const IMG_REF_TOKEN = "__img_ref__";

/** 可持久化的参考素材标记。它们使用节点/资产的真实 ID，不受画布连线排序影响。 */
export type StableMentionKind = "node" | "asset";

export interface StableMention {
  kind: StableMentionKind;
  id: string;
  /** 原始 token，可直接呈现在「找不到的参考」提示中。 */
  token: string;
}

export interface StableReferenceSelection<T extends InputImage> {
  /** 是否写入过至少一个稳定标记；false 时 items 保持全部有效输入的原始顺序。 */
  hasExplicitMentions: boolean;
  /** 已按稳定标记首次出现的顺序解析，重复标记只保留一次。 */
  items: T[];
  /** 未能解析的稳定标记；调用方应提示用户修正，而不是尝试按临时编号重映射。 */
  missing: StableMention[];
}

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
  if (node.type === "runninghubWorkflowNode") return "工作流产物";
  return ROLE_CN.other;
}

/** 从节点中提取图片 URL。返回 null 表示无图片可用。 */
export function extractNodeImage(node: Node | undefined): string | null {
  if (!node) return null;
  const d = node.data as Record<string, any>;

  if (node.type === "storyboardNode") return d?.imageUrl || null;
  if (node.type === "assetNode") return d?.kind === "sound" ? null : d?.imageUrl || null;
  if (node.type === "exportImageNode") return d?.imageUrl || null;
  if (node.type === "runninghubWorkflowNode" && d?.primaryMediaType === "image") return d?.primaryUrl || null;
  // video / textAnnotation → 不作为图片参考
  return null;
}

/** A human-readable node label for headers and @ menus.  Older manually
 * created nodes stored only a timestamp ID, so use their prompt as a safe
 * presentation fallback without changing the underlying stable ID. */
export function getCanvasNodeLabel(node: Node): string {
  const data = node.data as Record<string, any>;
  const explicit = String(data?.name || "").trim();
  if (explicit) return explicit;
  if (node.type === "storyboardNode") {
    const prompt = String(data?.prompt || data?.preview || "")
      .replace(/\s+/g, " ")
      .replace(/@[^\s@]+/g, "")
      .trim();
    if (prompt) return prompt.slice(0, 18);
    if (String(node.id).startsWith("shot-")) return "未命名构图";
  }
  return String(data?.segmentId || data?.assetId || node.id);
}

/**
 * 判断分镜节点里的图片是否是可继续生成的单张产物。
 *
 * 自动剧本分段生成的宫格构图仍然只用于确认镜头，不能直接上传给视频模型；
 * 手动创建并实际生成成功的单张图片则和普通图片资产一样，可以继续图生视频。
 * `shot-* + ready image version` 是给旧画布数据保留的兼容判断。
 */
export function isGeneratedCanvasImage(n: Node | undefined): boolean {
  if (!n || n.type !== "storyboardNode") return false;
  const d = n.data as Record<string, any>;
  if (!d?.imageUrl || d?.mediaUsage === "storyboard_confirmation") return false;
  if (d?.mediaUsage === "generation_output") return true;

  const hasReadyImageVersion = Array.isArray(d?.versions) && d.versions.some(
    (version: Record<string, any>) =>
      version?.kind === "image"
      && version?.status !== "failed"
      && Boolean(version?.url),
  );
  return String(n.id).startsWith("shot-") && hasReadyImageVersion;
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
      name: getCanvasNodeLabel(n),
      role: roleForNode(n),
      assetId: n.type === "assetNode" ? String(d?.assetId || n.id.replace(/^asset-/, "")) : undefined,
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
    const name = getCanvasNodeLabel(n);
    // 剧本分段的宫格构图仍不上传；手动生成的单张图片产物可以继续图生视频。
    // 这与参考画布的设计一致：能否成为输入取决于节点是否持有可生成媒体，
    // 而不是粗粒度地排除整个图片节点类型。
    if (n.type === "storyboardNode" && !isGeneratedCanvasImage(n)) continue;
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
    if (n.type === "videoNode" && d?.videoUrl) {
      results.push({
        nodeId: n.id,
        url: String(d.videoUrl),
        name,
        role: roleForNode(n),
        mediaType: "video",
        mediaUsage: "generation_output",
      });
      continue;
    }
    if (n.type === "runninghubWorkflowNode" && d?.primaryUrl && ["image", "audio", "video"].includes(String(d?.primaryMediaType))) {
      results.push({
        nodeId: n.id,
        url: String(d.primaryUrl),
        name,
        role: roleForNode(n),
        mediaType: d.primaryMediaType as InputMedia["mediaType"],
        mediaUsage: "generation_output",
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
        mediaUsage: n.type === "storyboardNode" && isGeneratedCanvasImage(n)
          ? "generation_output"
          : d?.mediaUsage,
        assetId: n.type === "assetNode" ? String(d?.assetId || n.id.replace(/^asset-/, "")) : undefined,
      });
    }
  }
  return results;
}

/** Assets a target node may mention. Direct incomers appear before all other canvas media. */
export function getAvailableMedia(
  targetNodeId: string,
  nodes: Node[],
  edges: Edge[],
): Array<InputMedia & { connected: boolean }> {
  const connected = collectInputMedia(targetNodeId, nodes, edges);
  const connectedNodeIds = new Set(connected.map((item) => item.nodeId));
  const canvasMedia: InputMedia[] = [];
  for (const node of nodes) {
    if (node.id === targetNodeId || connectedNodeIds.has(node.id)) continue;
    const data = node.data as Record<string, any>;
    const name = getCanvasNodeLabel(node);
    if (node.type === "assetNode" && data?.kind === "sound" && data?.imageUrl) {
      canvasMedia.push({ nodeId: node.id, assetId: String(data?.assetId || node.id.replace(/^asset-/, "")), url: String(data.imageUrl), name, role: roleForNode(node), mediaType: "audio" });
      continue;
    }
    if (node.type === "videoNode" && data?.videoUrl) {
      canvasMedia.push({ nodeId: node.id, url: String(data.videoUrl), name, role: roleForNode(node), mediaType: "video", mediaUsage: "generation_output" });
      continue;
    }
    if (node.type === "runninghubWorkflowNode" && data?.primaryUrl && ["image", "audio", "video"].includes(String(data?.primaryMediaType))) {
      canvasMedia.push({ nodeId: node.id, url: String(data.primaryUrl), name, role: roleForNode(node), mediaType: data.primaryMediaType, mediaUsage: "generation_output" });
      continue;
    }
    const url = extractNodeImage(node);
    if (url) canvasMedia.push({
      nodeId: node.id,
      assetId: node.type === "assetNode" ? String(data?.assetId || node.id.replace(/^asset-/, "")) : undefined,
      url,
      name,
      role: roleForNode(node),
      mediaType: "image",
      mediaUsage: node.type === "storyboardNode" && isGeneratedCanvasImage(node) ? "generation_output" : data?.mediaUsage,
    });
  }
  return [...connected.map((item) => ({ ...item, connected: true })), ...canvasMedia.map((item) => ({ ...item, connected: false }))];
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
    .replace(/^@(图|图片|image|voice|audio)\d+[：:].*(?:\n|$)/gim, "")
    .replace(/^@资产[：:].*(?:\n|$)/gm, "")
    .replace(/当前参考素材\s*\n(?:^@(图|图片|image|voice|audio)\d+[：:].*(?:\n|$)|^@资产[：:].*(?:\n|$))+/gim, "")
    .replace(/^当前参考素材\s*$/gm, "")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

/** 从 prompt 中解析所有 @图N 引用，返回去重排序的索引数组。 */
export function parseImageRefs(prompt: string): number[] {
  const seen = new Set<number>();
  const re = /@(?:图|图片)(\d+)/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(prompt)) !== null) {
    const n = Number(m[1]);
    if (n >= 1 && n <= 14) seen.add(n);
  }
  return [...seen].sort((a, b) => a - b);
}

// ═══════════════════════════════════════════════════════
// 稳定引用（@[node:<id>] / @[asset:<id>]）
// ═══════════════════════════════════════════════════════

/** 创建可写入提示词的稳定引用 token。 */
export function formatStableMention(kind: StableMentionKind, id: string): string {
  return `@[${kind}:${id}]`;
}

/** 用户可读的资产引用。提交前会被确定性编译成 @imageN / @voiceN。 */
export function formatReadableMention(input: Pick<InputImage, "name" | "assetId" | "nodeId">): string {
  const name = String(input.name || "").trim();
  return name ? `@${name}` : formatStableMention(input.assetId ? "asset" : "node", input.assetId || input.nodeId);
}

function escapeMentionName(name: string): string {
  return name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function namedMentionItems<T extends InputImage>(prompt: string, inputs: T[]): Array<{ item: T; index: number }> {
  const source = prompt || "";
  const hits: Array<{ item: T; index: number }> = [];
  for (const item of inputs) {
    const name = String(item.name || "").trim();
    if (!name) continue;
    const match = new RegExp(`@${escapeMentionName(name)}(?=$|[\\s，,。；;、：:！!？?）)】\\]])`, "u").exec(source);
    if (match) hits.push({ item, index: match.index });
  }
  return hits.sort((left, right) => left.index - right.index);
}

/**
 * 按文本出现顺序读取稳定引用。此函数刻意不处理 @图N / @imageN 等临时编号：
 * 临时编号由当前连线决定，不能作为跨编辑的稳定定位依据。
 */
export function parseStableMentions(prompt: string): StableMention[] {
  const mentions: StableMention[] = [];
  const re = /@\[(node|asset):([^\]\r\n]*)\]/g;
  let match: RegExpExecArray | null;
  while ((match = re.exec(prompt || "")) !== null) {
    mentions.push({
      kind: match[1] as StableMentionKind,
      id: match[2].trim(),
      token: match[0],
    });
  }
  return mentions;
}

/** 提示词中是否明确指定了稳定引用。 */
export function hasExplicitStableMentions(prompt: string): boolean {
  return parseStableMentions(prompt).length > 0;
}

/**
 * 依稳定 token 首次出现的顺序选择输入素材。
 *
 * 没有稳定 token 时，保留全部有效输入及其原顺序，以继续兼容已有的 @图N、@图片N、
 * @imageN、@voiceN 提示词工作流。存在稳定 token 时不会退回临时编号，因此失效 token
 * 会明确保留在 missing 中，而不会被悄悄重映射到另一张图或另一段音频。
 */
export function selectInputsByStableMentions<T extends InputImage>(
  prompt: string,
  inputs: T[],
): StableReferenceSelection<T> {
  const mentions = parseStableMentions(prompt);
  const validInputs = inputs.filter((item) => Boolean(item?.nodeId && item?.url));
  const namedItems = namedMentionItems(prompt, validInputs);
  if (mentions.length === 0 && namedItems.length === 0) {
    return { hasExplicitMentions: false, items: validInputs, missing: [] };
  }

  const items: T[] = [];
  const missing: StableMention[] = [];
  const seenMentions = new Set<string>();
  const seenNodes = new Set<string>();

  for (const mention of mentions) {
    const mentionKey = `${mention.kind}:${mention.id}`;
    if (seenMentions.has(mentionKey)) continue;
    seenMentions.add(mentionKey);

    const item = validInputs.find((candidate) =>
      mention.kind === "node"
        ? candidate.nodeId === mention.id
        : candidate.assetId === mention.id,
    );
    if (!item) {
      missing.push(mention);
      continue;
    }
    // 同一输入可同时写作 node 和 asset token；传给模型时只保留一次。
    if (seenNodes.has(item.nodeId)) continue;
    seenNodes.add(item.nodeId);
    items.push(item);
  }

  for (const { item } of namedItems) {
    if (seenNodes.has(item.nodeId)) continue;
    seenNodes.add(item.nodeId);
    items.push(item);
  }

  return { hasExplicitMentions: true, items, missing };
}

/** 为图片参考提供语义化别名，方便调用侧保持类型清晰。 */
export function selectImagesByStableMentions(
  prompt: string,
  inputImages: InputImage[],
): StableReferenceSelection<InputImage> {
  return selectInputsByStableMentions(prompt, inputImages);
}

/** 为视频输入（图片、音频、视频）提供语义化别名。 */
export function selectMediaByStableMentions(
  prompt: string,
  inputMedia: InputMedia[],
): StableReferenceSelection<InputMedia> {
  return selectInputsByStableMentions(prompt, inputMedia);
}

/** Resolve only persisted IDs. Labels are never used as lookup keys. */
export function selectInputsByPromptDocument<T extends InputImage>(
  document: PromptDocument | undefined,
  inputs: T[],
): StableReferenceSelection<T> {
  if (!document) return selectInputsByStableMentions("", inputs);
  const validInputs = inputs.filter((item) => Boolean(item?.nodeId && item?.url));
  const references = document.references || [];
  // A blank reference list means no explicit selection. Never let it turn a
  // real canvas connection into a silent text-only request.
  if (!references.length) return selectInputsByStableMentions(document.text || "", validInputs);
  const items: T[] = [];
  const missing: StableMention[] = [];
  const seenNodes = new Set<string>();
  for (const reference of references) {
    const item = validInputs.find((candidate) =>
      reference.assetId ? candidate.assetId === reference.assetId : candidate.nodeId === reference.nodeId,
    );
    if (!item) {
      missing.push({ kind: reference.assetId ? "asset" : "node", id: reference.assetId || reference.nodeId || "", token: `@${reference.label}` });
      continue;
    }
    if (!seenNodes.has(item.nodeId)) {
      seenNodes.add(item.nodeId);
      items.push(item);
    }
  }
  return { hasExplicitMentions: true, items, missing };
}

/** 将持久化稳定 token 编译为模型能理解的临时标签，仅在提交请求时使用。 */
export function compileStableMentionText<T extends InputImage>(
  prompt: string,
  selectedInputs: T[],
  labelForInput: (input: T, index: number) => string,
): string {
  let compiled = (prompt || "").replace(/@\[(node|asset):([^\]\r\n]*)\]/g, (token, kind: StableMentionKind, rawId: string) => {
    const id = rawId.trim();
    const index = selectedInputs.findIndex((input) =>
      kind === "node" ? input.nodeId === id : input.assetId === id,
    );
    return index >= 0 ? labelForInput(selectedInputs[index], index) : token;
  });
  for (const [index, item] of selectedInputs.entries()) {
    const name = String(item.name || "").trim();
    if (!name) continue;
    compiled = compiled.replace(
      new RegExp(`@${escapeMentionName(name)}(?=$|[\\s，,。；;、：:！!？?）)】\\]])`, "gu"),
      labelForInput(item, index),
    );
  }
  return compiled;
}

export interface PreparedVideoRender {
  prompt: string;
  referenceMedia: InputMedia[];
  missingStableMentions: StableMention[];
}

export function prepareVideoPromptContext(prompt: string, inputMedia: InputMedia[], document?: PromptDocument): PreparedVideoRender {
  const selection = document
    ? selectInputsByPromptDocument(document, inputMedia)
    : selectMediaByStableMentions(prompt, inputMedia);
  let imageIndex = 0;
  let voiceIndex = 0;
  const labels = selection.items.map((item) =>
    item.mediaType === "audio" ? `@voice${++voiceIndex}` : `@image${++imageIndex}`,
  );
  const compiled = compileStableMentionText(prompt || "", selection.items, (_item, index) => labels[index]);
  const cleaned = stripAutoReferenceText(compiled);
  const refs = buildVideoReferenceText(selection.items);
  return {
    prompt: [cleaned, refs ? `当前参考素材\n${refs}` : ""].filter(Boolean).join("\n\n"),
    referenceMedia: selection.items,
    missingStableMentions: selection.missing,
  };
}

/** 兼容旧调用方；新生成链路应使用 prepareVideoPromptContext。 */
export function prepareVideoPromptForRender(prompt: string, inputMedia: InputMedia[]): string {
  return prepareVideoPromptContext(prompt, inputMedia).prompt;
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
  missingStableMentions: StableMention[];
  referenceLimitExceeded: boolean;
}

/** 为渲染做准备：清理旧自动引用 → 拼接当前连线生成的新鲜 Ace 块 → 收集参考图。 */
export function preparePromptForRender(
  prompt: string,
  inputImages: InputImage[],
  imagePool?: string[],
  document?: PromptDocument,
): PreparedRender {
  // A storyboard image uses visual assets only. A shared prompt document can
  // also contain voice references for the downstream video node; those must
  // neither block image rendering nor leak into the image-model prompt.
  const isAvailableImage = (reference: AssetReference) => inputImages.some((image) =>
    reference.assetId ? image.assetId === reference.assetId : image.nodeId === reference.nodeId,
  );
  const ignoredReferences = document?.references.filter((reference) => !isAvailableImage(reference)) || [];
  const imageDocument = document
    ? { ...document, references: document.references.filter(isAvailableImage) }
    : undefined;
  let base = resolveRefs(prompt, imagePool);
  for (const reference of ignoredReferences) {
    const mention = `@${reference.label}`;
    base = base.split(mention).join("");
  }
  const selection = imageDocument
    ? selectInputsByPromptDocument(imageDocument, inputImages)
    : selectImagesByStableMentions(base, inputImages);
  const imgs = selection.items.slice(0, 14); // Runninghub API 最多 14 张参考图
  const compiled = compileStableMentionText(base, imgs, (_image, index) => `@图${index + 1}`);
  const cleaned = stripAutoReferenceText(compiled);
  const ace = buildAceText(imgs);
  return {
    prompt: [cleaned, ace].filter(Boolean).join("\n\n"),
    referenceImages: imgs,
    missingStableMentions: selection.missing,
    referenceLimitExceeded: selection.items.length > 14,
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
  const name = getCanvasNodeLabel(sourceNode);
  return [
    `请根据 @${name} 作为主要视觉参考，生成一张 16:9 动画预生产分镜构图图。`,
    "要求：保留参考图中的主体视觉特征，画面构图清晰，适合后续视频生成；补充镜头景别、人物/物体位置、动作状态、环境氛围和光影方向。",
  ].join("\n");
}

/** The visible @name is for people; the source node ID keeps generation stable. */
function sourceImageReference(sourceNode?: Node): AssetReference[] {
  if (!sourceNode || !extractNodeImage(sourceNode)) return [];
  return [{
    nodeId: sourceNode.id,
    label: getCanvasNodeLabel(sourceNode),
    role: roleForNode(sourceNode),
    mediaType: "image",
  }];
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
        : kind === "runninghubWorkflow"
          ? "workflow"
          : kind === "exportImage"
            ? "result"
            : "shot";
  const id = `${baseId}-${suffix}`;

  switch (kind) {
    case "storyboard": {
      const defaultPrompt = defaultStoryboardPromptForSource(sourceNode);
      const sourceReferences = sourceImageReference(sourceNode);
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
          promptDocument: createPromptDocument(defaultPrompt, sourceReferences),
          imageUrl: "",
          status: "none",
          assetChips: [],
          imagePool: [],
          // 独立新建的节点是自由生图；从已有素材拖出时才按分镜参考图处理。
          generationMode: sourceNode ? "storyboard" : "freeform",
          // 与剧本分段的宫格确认图区分；成功生成后可作为下游视频参考。
          mediaUsage: "generation_output",
          imageTools: [],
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
        const sourceReferences = sourceImageReference(sourceNode);
        const sourceMention = sourceReferences[0] ? `@${sourceReferences[0].label}` : "";
        const inheritedPrompt = String(d?.prompt || d?.preview || "").trim();
        const prompt = sourceMention && !inheritedPrompt.includes(sourceMention)
          ? [inheritedPrompt, `以 ${sourceMention} 作为首帧和主体外观参考。`].filter(Boolean).join("\n")
          : inheritedPrompt;
        const inheritedSegmentId = String(d?.segmentId || id);
        const generatedStartFrameId = isGeneratedCanvasImage(sourceNode) ? sourceNode?.id : undefined;
        return {
          id,
          type: "videoNode",
          position,
          draggable: true,
          data: {
            segmentId: inheritedSegmentId,
            scene: String(d?.scene || "视频片段"),
            duration: Number(d?.duration || 5),
            prompt,
            promptDocument: createPromptDocument(prompt, sourceReferences),
            videoUrl: "",
            status: "none",
            videoOperation: generatedStartFrameId ? "image_to_video" : "text_to_video",
            startFrameNodeId: generatedStartFrameId,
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
    case "runninghubWorkflow":
      return {
        id,
        type: "runninghubWorkflowNode",
        position,
        draggable: true,
        data: {
          name: "RunningHub 工作流",
          workflowMode: "workflow",
          resourceId: "",
          accessPassword: "",
          prompt: "",
          parameters: [{
            id: `param-${suffix}`,
            nodeId: "",
            fieldName: "text",
            valueSource: "prompt",
            valueType: "string",
            value: "",
          }],
          parameterCatalog: [],
          workflowSourceName: "",
          outputs: [],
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
  storyboardNode: ["storyboard", "video", "text", "asset", "runninghubWorkflow"],
  assetNode: ["storyboard", "video", "runninghubWorkflow"],
  exportImageNode: ["storyboard", "video", "runninghubWorkflow"],
  videoNode: ["storyboard", "video", "text", "runninghubWorkflow"],
  textAnnotationNode: ["video", "runninghubWorkflow"],
  runninghubWorkflowNode: ["storyboard", "video", "text", "runninghubWorkflow"],
};

const CONNECT_MENU_META: Record<NodeKind, { label: string; icon: string; desc: string }> = {
  storyboard:   { label: "🎬 AI 生成构图", icon: "pic", desc: "提示词 → AI 图片" },
  asset:        { label: "🖼️ 参考图片", icon: "img", desc: "拖入或上传参考素材" },
  video:        { label: "🎥 视频节点", icon: "vid", desc: "视频片段占位" },
  text:         { label: "📝 文字批注", icon: "text", desc: "笔记 / 对白 / 协作标注" },
  exportImage:  { label: "📸 生成结果", icon: "result", desc: "展示 AI 生成结果" },
  runninghubWorkflow: { label: "⚙️ RH 工作流", icon: "api", desc: "运行 ComfyUI / AI 应用" },
};

export function getConnectMenuMeta(kind: NodeKind) {
  return CONNECT_MENU_META[kind];
}

export function canConnectNodes(sourceNode: Node | undefined, targetNode: Node | undefined): boolean {
  if (!sourceNode || !targetNode || sourceNode.id === targetNode.id) return false;
  const sourceData = sourceNode.data as Record<string, any>;
  if (sourceNode.type === "assetNode" && sourceData?.kind === "sound") {
    return targetNode.type === "videoNode" || targetNode.type === "runninghubWorkflowNode";
  }
  if (sourceNode.type === "assetNode") {
    return targetNode.type === "storyboardNode" || targetNode.type === "videoNode" || targetNode.type === "runninghubWorkflowNode";
  }
  if (sourceNode.type === "storyboardNode") {
    // 顺序/确认线可以连接后续构图、视频或批注；只有资产线才作为生成参考读取。
    return targetNode.type === "storyboardNode"
      || targetNode.type === "videoNode"
      || targetNode.type === "textAnnotationNode"
      || targetNode.type === "runninghubWorkflowNode";
  }
  if (sourceNode.type === "exportImageNode") {
    return targetNode.type === "storyboardNode" || targetNode.type === "videoNode";
  }
  if (targetNode.type === "exportImageNode") return true;
  if (sourceNode.type === "textAnnotationNode") {
    return targetNode.type === "storyboardNode" || targetNode.type === "videoNode" || targetNode.type === "runninghubWorkflowNode";
  }
  if (sourceNode.type === "runninghubWorkflowNode") {
    return targetNode.type === "storyboardNode" || targetNode.type === "videoNode" || targetNode.type === "textAnnotationNode" || targetNode.type === "runninghubWorkflowNode";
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
  if (s === "assetNode" && t === "runninghubWorkflowNode") return "assetEdge";
  if (t === "runninghubWorkflowNode" || s === "runninghubWorkflowNode") return "workflowEdge";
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
