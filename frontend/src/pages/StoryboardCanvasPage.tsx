import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import {
  Button,
  Spin,
  Empty,
  Space,
  message,
  Modal,
  Tooltip,
  Dropdown,
  Input,
  Select,
  Alert,
} from "antd";
import {
  SaveOutlined,
  PictureOutlined,
  ExpandOutlined,
  AimOutlined,
  UndoOutlined,
  RedoOutlined,
  ZoomInOutlined,
  ZoomOutOutlined,
  LockOutlined,
  UnlockOutlined,
  CopyOutlined,
  DeleteOutlined,
  ScissorOutlined,
  FormOutlined,
  VideoCameraOutlined,
  FileImageOutlined,
  DragOutlined,
  PlayCircleOutlined,
  StepBackwardOutlined,
  StepForwardOutlined,
  EyeOutlined,
  ApiOutlined,
} from "@ant-design/icons";
import {
  ReactFlow,
  ReactFlowProvider,
  MiniMap,
  Controls,
  Background,
  useNodesState,
  useEdgesState,
  useReactFlow,
  applyNodeChanges,
  applyEdgeChanges,
  getBezierPath,
  MarkerType,
  ConnectionMode,
  Position,
  type Node,
  type Edge,
  type NodeChange,
  type EdgeChange,
  type ConnectionLineComponentProps,
  BackgroundVariant,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";

import {
  getProject,
  getDocument,
  getPromptInputStatus,
  type PromptInputStatus,
  getStoryboard,
  saveStoryboard,
  renderStoryboard,
  renderVideo,
  runRunningHubWorkflow,
  previewVideoManifest,
  batchRenderStoryboard,
  getJob,
  uploadCanvasImage,
  uploadAssetImage,
  uploadAssetFile,
} from "../api/client";
import { resolveUrl } from "../api/utils";
import ExpandableTextArea from "../components/common/ExpandableTextArea";
import { CANVAS_MODEL_CAPABILITIES, evaluateGenerationSpec, type GenerationOperation } from "../utils/canvasGenerationSpec";
import { evaluateCanvasConnection } from "../utils/canvasConnectionPolicy";
import { ACTIVE_JOB_STATUSES, isJobTerminal, jobStoppedMessage } from "../utils/jobLifecycle";
import {
  collectInputImages,
  collectInputMedia,
  createPromptDocument,
  appendPromptReference,
  extractNodeImage,
  getCanvasNodeLabel,
  getAvailableMedia,
  normalizePromptDocument,
  preparePromptForRender,
  prepareVideoPromptContext,
  resolveRefs,
  tokenizeRefs,
  createNode as createCanvasNode,
  canConnectNodes,
  inferEdgeType,
  getMarkerEnd,
  CONNECTABLE_KINDS,
  getConnectMenuMeta,
  NODE_W,
  ASSET_W,
  ASSET_H,
  RESULT_W,
  RESULT_H,
  RESULT_GAP,
  type InputImage,
  type NodeKind,
} from "../utils/canvasUtils";
import StoryboardNode from "../components/canvas/StoryboardNode";
import AssetNode from "../components/canvas/AssetNode";
import TextAnnotationNode from "../components/canvas/TextAnnotationNode";
import VideoNode from "../components/canvas/VideoNode";
import ExportImageNode from "../components/canvas/ExportImageNode";
import RunningHubWorkflowNode from "../components/canvas/RunningHubWorkflowNode";
import GradientEdge from "../components/canvas/GradientEdge";
import AssetEdge from "../components/canvas/AssetEdge";
import ImageViewer from "../components/canvas/ImageViewer";
import { getApiErrorMessage, showApiErrorModal } from "../utils/apiErrorModal";
import { useProjectTaskStatus } from "../hooks/useProjectTaskStatus";
import type { QuickConnectGestureDetail } from "../utils/quickConnectGesture";
import type { RunningHubWorkflowRunOptions } from "../api/client";
import { applyImageNodeTools, normalizeImageNodeTools } from "../utils/imageNodeTools";

// ── Types ──────────────────────────────────────────────

interface FrameData {
  segmentId: string;
  scene: string;
  duration: number;
  preview: string;
  imageUrl?: string;
  status?: string;
  versions?: CanvasMediaVersion[];
  currentVersionId?: string;
  approvedVersionId?: string;
  scriptText?: string;
  order: number;
}

type CanvasMediaVersion = {
  id: string;
  kind: "image" | "video";
  url: string;
  prompt?: string;
  model?: string;
  jobId?: string;
  provider?: string;
  arkTaskId?: string;
  duration?: number;
  resolution?: string;
  thumbnailUrl?: string;
  createdAt: number;
  status: "ready";
  usage?: Record<string, number>;
  estimatedCost?: { tokens: number; price_per_mtok: number; estimated_cost: number } | null;
};

const MAX_NODE_VERSIONS = 20;

function appendCanvasVersion(
  data: Record<string, any>,
  version: CanvasMediaVersion,
  currentField: "imageUrl" | "videoUrl",
  makeCurrent = true,
) {
  // imageUrl/videoUrl 仍然保留为“当前展示版本”，避免影响旧逻辑和已有节点。
  const existing = Array.isArray(data.versions) ? data.versions : [];
  const deduped = existing.filter((item: any) => item?.id !== version.id);
  const next: Record<string, any> = {
    ...data,
    versions: [...deduped, version].slice(-MAX_NODE_VERSIONS),
  };
  if (makeCurrent) {
    next[currentField] = version.url;
    next.currentVersionId = version.id;
    if (version.kind === "video") next.videoPosterUrl = version.thumbnailUrl || "";
  }
  return next;
}

interface HistoryEntry {
  nodes: Node[];
  edges: Edge[];
}

interface CanvasViewport {
  x: number;
  y: number;
  zoom: number;
}

type CanvasNodeDetail = "full" | "compact" | "minimal";

function canvasDetailForZoom(zoom: number): CanvasNodeDetail {
  return zoom < 0.3 ? "minimal" : zoom < 0.7 ? "compact" : "full";
}

const viewportCache = new Map<string, CanvasViewport>();

/**
 * The server is the durable source of truth, but a user can leave the canvas
 * before the debounced save reaches it. Keep the most recent viewport in this
 * browser session as an immediate recovery layer, so returning to the canvas
 * never jumps back to the global overview.
 */
function viewportStorageKey(pid: string) {
  return `animation-prompt-agent:storyboard-viewport:${pid}`;
}

function readCachedViewport(pid: string): CanvasViewport | undefined {
  const memoryViewport = viewportCache.get(pid);
  if (memoryViewport) return memoryViewport;
  try {
    const raw = window.sessionStorage.getItem(viewportStorageKey(pid));
    if (!raw) return undefined;
    const value = JSON.parse(raw);
    const x = Number(value?.x);
    const y = Number(value?.y);
    const zoom = Number(value?.zoom);
    if (Number.isFinite(x) && Number.isFinite(y) && Number.isFinite(zoom) && zoom > 0) {
      return { x, y, zoom };
    }
  } catch {
    // Storage is an optional recovery layer; a blocked/corrupt value must not
    // prevent the canvas itself from loading.
  }
  return undefined;
}

function cacheViewport(pid: string, viewport: CanvasViewport) {
  viewportCache.set(pid, viewport);
  try {
    window.sessionStorage.setItem(viewportStorageKey(pid), JSON.stringify(viewport));
  } catch {
    // The backend save below still persists the viewport when storage is full.
  }
}

// ── Column layout ──────────────────────────────────────

const NODE_H = 460;

/** Per-segment asset info for layout + connection. */
interface AssetInfo {
  id: string;
  name: string;
  kind?: string;
  imageUrl?: string;
  characterAssetId?: string;
}

const AUTO_VIDEO_EDGE_PREFIX = "ave-";

function soundAssetIsUsed(asset: AssetInfo, prompt: string, scriptText = "") {
  const baseName = asset.name.replace(/\s*(?:角色)?音色(?:参考)?\s*$/u, "").trim();
  if (!baseName) return false;
  const escapedName = baseName.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const relevantLines = String(prompt || "").split(/\r?\n/).filter((line) =>
    new RegExp(escapedName, "i").test(line),
  );

  // 结构化提示词中的“角色：『台词』”，或明确的可听表演，都需要音色参考。
  const silentPattern = /无台词|不发声|不得发声|保持沉默|不开口|嘴巴闭合/;
  const audibleLines = relevantLines.filter((line) => !silentPattern.test(line));
  const promptHasSpeech = audibleLines.some((line) =>
    /[：:]\s*[“「\"]/.test(line) || /对白|说话|喊叫|尖叫|哭声|笑声|喘息|气喘|呼吸声|呻吟/.test(line),
  );
  if (promptHasSpeech) return true;

  // 明确写明不发声时，以本段执行要求为准；人物即使出镜也不需要上传音色。
  if (relevantLines.some((line) => silentPattern.test(line))) return false;

  // 兼容早期提示词：它们可能只有资产目录，没有声音执行段；回退到本段剧本说话人判断。
  const scriptSpeaker = new RegExp(`${escapedName}(?:（[^）]*）|\([^)]*\))?\s*[：:]`);
  return scriptSpeaker.test(String(scriptText || ""));
}

function shouldAutoLinkVideoAsset(asset: AssetInfo, frame: FrameData) {
  if (asset.kind !== "sound") return true;
  return soundAssetIsUsed(asset, frame.preview, frame.scriptText);
}

function dagreLayout(
  frames: FrameData[],
  segAssets: Map<string, AssetInfo[]>,
): { nodes: Node[]; edges: Edge[] } {
  const nodes: Node[] = [];
  const edges: Edge[] = [];
  const assetById = new Map<string, AssetInfo>();
  for (const assets of segAssets.values()) {
    for (const asset of assets) {
      if (!assetById.has(asset.id)) assetById.set(asset.id, asset);
    }
  }

  const assetColumns: Array<{ kind: string; x: number }> = [
    { kind: "sound", x: 0 },
    { kind: "location", x: 230 },
    { kind: "character", x: 460 },
    { kind: "prop", x: 690 },
    { kind: "vehicle", x: 690 },
    { kind: "other", x: 690 },
  ];
  const columnY: Record<string, number> = {};
  const columnX = (kind?: string) => assetColumns.find((c) => c.kind === kind)?.x ?? 690;
  const storyboardX = 1040;
  const videoX = 1400;
  const rowY0 = 0;
  const rowGap = 340;

  for (const asset of assetById.values()) {
    const kind = asset.kind || "other";
    const key = ["sound", "location", "character", "prop", "vehicle"].includes(kind) ? kind : "other";
    const y = columnY[key] ?? rowY0;
    columnY[key] = y + ASSET_H + 36;
    nodes.push({
      id: `asset-${asset.id}`,
      type: "assetNode",
      position: { x: columnX(key), y },
      draggable: true,
      data: {
        assetId: asset.id,
        name: asset.name,
        kind: asset.kind,
        imageUrl: asset.imageUrl || "",
      },
    });
  }

  for (let i = 0; i < frames.length; i++) {
    const f = frames[i];
    const y = rowY0 + i * rowGap;
    nodes.push({
      id: f.segmentId,
      type: "storyboardNode",
      position: { x: storyboardX, y },
      draggable: true,
      data: {
        segmentId: f.segmentId,
        scene: f.scene,
        duration: f.duration,
        preview: f.preview,
        imageUrl: f.imageUrl || "",
        status: f.status || "none",
        versions: f.versions,
        currentVersionId: f.currentVersionId,
        approvedVersionId: f.approvedVersionId,
        assetChips: (segAssets.get(f.segmentId) || []).map((a) => ({
          id: a.id,
          name: a.name,
          kind: a.kind,
        })),
      },
    });

    nodes.push({
      id: `video-${f.segmentId}`,
      type: "videoNode",
      position: { x: videoX, y },
      draggable: true,
      data: {
        segmentId: f.segmentId,
        scene: f.scene,
        duration: f.duration,
        prompt: f.preview,
        videoUrl: "",
        videoPosterUrl: "",
        status: "none",
        model: "runninghub-cn-seedance-mini",
        resolution: "480p",
        ratio: "16:9",
      },
    });

    const assets = segAssets.get(f.segmentId) || [];
    assets.forEach((a) => {
      if (a.kind !== "sound") {
        edges.push({
          id: `ae-${a.id}-${f.segmentId}`,
          source: `asset-${a.id}`,
          target: f.segmentId,
          type: "assetEdge",
          style: { strokeDasharray: "6 4" },
          markerEnd: {
            type: MarkerType.ArrowClosed,
            color: "#a78bfa",
            width: 14,
            height: 14,
          },
        });
      }
      if (!shouldAutoLinkVideoAsset(a, f)) return;
      edges.push({
        id: `ave-${a.id}-video-${f.segmentId}`,
        source: `asset-${a.id}`,
        target: `video-${f.segmentId}`,
        type: "assetEdge",
        style: { strokeDasharray: "6 4" },
        markerEnd: {
          type: MarkerType.ArrowClosed,
          color: "#a78bfa",
          width: 14,
          height: 14,
        },
      });
    });
  }

  return { nodes, edges };
}

// ── Save debounce ─────────────────────────────────────

function serializeCanvasPayload(nodes: Node[], edges: Edge[], viewport?: CanvasViewport | null) {
  return {
    nodes: nodes.map((n: any) => {
      const nodeType = n.type || "storyboardNode";
      if (nodeType === "assetNode") {
        return {
          id: n.id, type: nodeType, position: n.position,
          data: { assetId: n.data?.assetId, name: n.data?.name, kind: n.data?.kind, imageUrl: n.data?.imageUrl },
        };
      }
      if (nodeType === "textAnnotationNode") {
        return {
          id: n.id, type: nodeType, position: n.position,
          data: { text: n.data?.text, _nodeId: n.data?._nodeId || n.id },
        };
      }
      if (nodeType === "videoNode") {
        return {
          id: n.id, type: nodeType, position: n.position,
          data: {
            segmentId: n.data?.segmentId, scene: n.data?.scene, duration: n.data?.duration,
            prompt: n.data?.prompt, promptDocument: n.data?.promptDocument, videoUrl: n.data?.videoUrl, videoPosterUrl: n.data?.videoPosterUrl, status: n.data?.status,
            renderJobId: n.data?.renderJobId, arkTaskId: n.data?.arkTaskId,
            generationError: n.data?.generationError, model: n.data?.model, resolution: n.data?.resolution, ratio: n.data?.ratio,
            generateAudio: n.data?.generateAudio !== false,
            startFrameNodeId: n.data?.startFrameNodeId, videoOperation: n.data?.videoOperation,
            versions: n.data?.versions, currentVersionId: n.data?.currentVersionId,
            approvedVersionId: n.data?.approvedVersionId,
          },
        };
      }
      if (nodeType === "runninghubWorkflowNode") {
        return {
          id: n.id, type: nodeType, position: n.position,
          data: {
            name: n.data?.name,
            workflowMode: n.data?.workflowMode,
            resourceId: n.data?.resourceId,
            accessPassword: n.data?.accessPassword,
            prompt: n.data?.prompt,
            parameters: n.data?.parameters,
            parameterCatalog: n.data?.parameterCatalog,
            workflowSourceName: n.data?.workflowSourceName,
            outputs: n.data?.outputs,
            primaryUrl: n.data?.primaryUrl,
            primaryMediaType: n.data?.primaryMediaType,
            status: n.data?.status,
            renderJobId: n.data?.renderJobId,
            runningHubTaskId: n.data?.runningHubTaskId,
            generationError: n.data?.generationError,
          },
        };
      }
      if (nodeType === "exportImageNode") {
        return {
          id: n.id, type: nodeType, position: n.position,
          data: {
            sourceNodeId: n.data?.sourceNodeId, sourcePrompt: n.data?.sourcePrompt,
            model: n.data?.model, imageUrl: n.data?.imageUrl, status: n.data?.status,
          },
        };
      }
      const { text: serializedPreview, pool: updatedPool } = tokenizeRefs(
        n.data?.preview || "",
        n.data?.imagePool || [],
      );
      return {
        id: n.id, type: nodeType, position: n.position,
        data: {
          segmentId: n.data?.segmentId, scene: n.data?.scene,
          duration: n.data?.duration, preview: serializedPreview,
          prompt: serializedPreview, promptDocument: n.data?.promptDocument, imageUrl: n.data?.imageUrl,
          status: n.data?.status, assetChips: n.data?.assetChips,
          renderJobId: n.data?.renderJobId, imagePool: updatedPool,
          generationMode: n.data?.generationMode,
          promptUserEdited: n.data?.promptUserEdited,
          mediaUsage: n.data?.mediaUsage, name: n.data?.name, model: n.data?.model, ratio: n.data?.ratio,
          imageTools: n.data?.imageTools,
          generationError: n.data?.generationError,
          versions: n.data?.versions, currentVersionId: n.data?.currentVersionId,
          approvedVersionId: n.data?.approvedVersionId,
        },
      };
    }),
    edges: edges.map((e) => ({
      id: e.id,
      source: e.source,
      target: e.target,
      type: e.type || "gradient",
      animated: e.animated,
      style: e.style,
      markerEnd: e.markerEnd,
    })),
    viewport: viewport || undefined,
  };
}

async function saveCanvasNow(
  pid: string,
  nodes: Node[],
  edges: Edge[],
  timerRef: React.MutableRefObject<ReturnType<typeof setTimeout> | null>,
  viewport?: CanvasViewport | null,
  silent = true,
) {
  if (timerRef.current) {
    clearTimeout(timerRef.current);
    timerRef.current = null;
  }
  if (viewport) cacheViewport(pid, viewport);
  window.dispatchEvent(new CustomEvent("canvas-save-status", { detail: "saving" }));
  await saveCanvasVersioned(pid, serializeCanvasPayload(nodes, edges, viewport || viewportCache.get(pid)), silent);
  window.dispatchEvent(new CustomEvent("canvas-save-status", { detail: "saved" }));
}

type CanvasSaveState = {
  version: number;
  conflicted: boolean;
  tail: Promise<unknown>;
};

// 每个浏览器标签页各自维护版本和写入队列：队列阻止本标签页的慢请求乱序，
// expected_version 则阻止其他标签页或 Worker 用旧快照覆盖新内容。
const canvasSaveStates = new Map<string, CanvasSaveState>();

function primeCanvasSaveVersion(pid: string, version: number) {
  canvasSaveStates.set(pid, { version, conflicted: false, tail: Promise.resolve() });
}

function adoptCanvasSaveVersion(pid: string, version: number) {
  if (!Number.isFinite(version) || version < 0) return;
  const state = canvasSaveStates.get(pid);
  if (!state) {
    primeCanvasSaveVersion(pid, version);
    return;
  }
  // Background renderers also update the storyboard document. Once their
  // fresh payload has been read and merged, future local saves must continue
  // from that newer server version instead of producing a false conflict.
  state.version = Math.max(state.version, version);
}

function isCanvasSaveConflict(error: unknown) {
  const detail = String((error as any)?.response?.data?.detail || "");
  return Number((error as any)?.response?.status || 0) === 409
    && (detail.includes("其他页面") || detail.includes("其他操作更新"));
}

async function saveCanvasVersioned(pid: string, payload: unknown, silent = true) {
  const state = canvasSaveStates.get(pid) || { version: 0, conflicted: false, tail: Promise.resolve() };
  canvasSaveStates.set(pid, state);
  const run = async () => {
    if (state.conflicted) {
      const error = new Error("canvas version conflict");
      (error as any).canvasConflict = true;
      throw error;
    }
    try {
      const result = await saveStoryboard(pid, payload, { silent, expectedVersion: state.version });
      state.version = Number(result.version || state.version + 1);
      return result;
    } catch (error) {
      if (isCanvasSaveConflict(error)) {
        state.conflicted = true;
        window.dispatchEvent(new CustomEvent("canvas-save-status", { detail: "conflict" }));
        message.warning("其他页面已更新，当前改动未覆盖服务器内容。请先保留本页文字，再刷新获取最新版。", 8);
      }
      throw error;
    }
  };
  const request = state.tail.then(run, run);
  state.tail = request.then(() => undefined, () => undefined);
  return request;
}

function debouncedSave(
  pid: string,
  nodes: Node[],
  edges: Edge[],
  timerRef: React.MutableRefObject<ReturnType<typeof setTimeout> | null>,
  viewport?: CanvasViewport | null,
) {
  if (viewport) cacheViewport(pid, viewport);
  window.dispatchEvent(new CustomEvent("canvas-save-status", { detail: "dirty" }));
  if (timerRef.current) clearTimeout(timerRef.current);
  timerRef.current = setTimeout(async () => {
    try {
      window.dispatchEvent(new CustomEvent("canvas-save-status", { detail: "saving" }));
      const payload = serializeCanvasPayload(nodes, edges, viewport || viewportCache.get(pid));
      await saveCanvasVersioned(pid, payload, true);
      window.dispatchEvent(new CustomEvent("canvas-save-status", { detail: "saved" }));
    } catch (error) {
      window.dispatchEvent(new CustomEvent("canvas-save-status", { detail: isCanvasSaveConflict(error) || (error as any)?.canvasConflict ? "conflict" : "failed" }));
    }
  }, 800);
}

function segmentOrderKey(node: Node): string {
  const sid = String((node.data as any)?.segmentId || node.id);
  const match = sid.match(/\d+/);
  return `${match ? String(match[0]).padStart(6, "0") : "999999"}-${sid}`;
}

function arrangeNodesInProductionColumns(nodes: Node[]): Node[] {
  const storyboards = nodes
    .filter((n) => n.type === "storyboardNode")
    .sort((a, b) => segmentOrderKey(a).localeCompare(segmentOrderKey(b)));
  const storyboardY = new Map<string, number>();
  storyboards.forEach((n, index) => {
    storyboardY.set(String((n.data as any)?.segmentId || n.id), index * 340);
  });

  const assetRow: Record<string, number> = {};
  const sideRow: Record<string, number> = {};
  const assetX: Record<string, number> = {
    sound: 0,
    location: 230,
    character: 460,
    prop: 690,
    vehicle: 690,
    other: 690,
  };

  return nodes.map((node) => {
    const data = node.data as any;
    if (node.type === "assetNode") {
      const kind = String(data?.kind || "other");
      const column = assetX[kind] ?? assetX.other;
      const rowKey = String(column);
      const row = assetRow[rowKey] ?? 0;
      assetRow[rowKey] = row + 1;
      return { ...node, position: { x: column, y: row * 180 } };
    }
    if (node.type === "storyboardNode") {
      const sid = String(data?.segmentId || node.id);
      return { ...node, position: { x: 1040, y: storyboardY.get(sid) ?? 0 } };
    }
    if (node.type === "videoNode") {
      const sid = String(data?.segmentId || node.id.replace(/^video-/, ""));
      return { ...node, position: { x: 1400, y: storyboardY.get(sid) ?? 0 } };
    }
    const sideKey = node.type || "other";
    const row = sideRow[sideKey] ?? 0;
    sideRow[sideKey] = row + 1;
    return { ...node, position: { x: 1740, y: row * 260 } };
  });
}

function enrichEdgesWithReferenceLabels(edges: Edge[], nodes: Node[]): Edge[] {
  const nodeById = new Map(nodes.map((node) => [node.id, node]));
  const incomingAssetSources = new Map<string, Node[]>();
  for (const edge of edges) {
    if (edge.type !== "assetEdge") continue;
    const source = nodeById.get(edge.source);
    if (!source) continue;
    const incoming = incomingAssetSources.get(edge.target) || [];
    incoming.push(source);
    incomingAssetSources.set(edge.target, incoming);
  }
  const selectedNodeIds = new Set(nodes.filter((node) => node.selected).map((node) => node.id));
  return edges.map((edge) => {
    const source = nodeById.get(edge.source);
    const target = nodeById.get(edge.target);
    let label = "";
    if (source && target && edge.type === "assetEdge") {
      const incoming = incomingAssetSources.get(edge.target) || [];
      const sameKind = incoming.filter((node) => Boolean((node.data as any)?.kind === "sound") === Boolean((source.data as any)?.kind === "sound"));
      const idx = Math.max(0, sameKind.findIndex((node) => node.id === source.id)) + 1;
      label = (source.data as any)?.kind === "sound" ? `@voice${idx}` : target.type === "videoNode" ? `@image${idx}` : `@图${idx}`;
    } else if (source?.type === "storyboardNode" && target?.type === "videoNode") {
      label = "流程确认·不上传";
    } else if (source?.type === "storyboardNode" && target?.type === "storyboardNode") {
      label = "下一段";
    }
    const highlighted = selectedNodeIds.has(edge.source) || selectedNodeIds.has(edge.target);
    return {
      ...edge,
      // 旧画布里缺失 animated 字段的边会被 React Flow 视为动画边。
      // 这里只影响绘制副本，不改动保存的原始关系数据。
      animated: false,
      data: {
        ...(edge.data || {}),
        ...(label ? { label } : {}),
        workflowOnly: source?.type === "storyboardNode" && target?.type === "videoNode",
        highlighted,
        dimmed: selectedNodeIds.size > 0 && !highlighted,
      },
    };
  });
}

function inferDroppedAssetKind(fileName: string): string {
  const name = fileName.toLowerCase();
  if (/角色|人物|character|char|person|face|body/.test(name)) return "character";
  if (/场景|地点|背景|location|scene|room|street|hospital|school|home|bg/.test(name)) return "location";
  if (/道具|物品|prop|item|object|weapon|bag|phone/.test(name)) return "prop";
  if (/载具|车|vehicle|car|ship|plane|bike/.test(name)) return "vehicle";
  return "other";
}

// ── Insert-node popover ──

function InsertMenuPopover({
  x, y, flowX, flowY, pid, nodes, edges, setNodes, setEdges, onLayoutChange, saveTimerRef, onClose,
}: {
  x: number; y: number; flowX: number; flowY: number; pid: string; nodes: Node[]; edges: Edge[];
  setNodes: React.Dispatch<React.SetStateAction<Node[]>>;
  setEdges: React.Dispatch<React.SetStateAction<Edge[]>>;
  onLayoutChange: (nodes: Node[], edges: Edge[]) => void;
  saveTimerRef: React.MutableRefObject<ReturnType<typeof setTimeout> | null>;
  onClose: () => void;
}) {
  const canvasPos = { x: flowX, y: flowY };

  const addOne = (node: Node) => {
    setNodes((nds) => {
      const updated = [...nds, node];
      onLayoutChange(updated, edges);
      if (pid) debouncedSave(pid, updated, edges, saveTimerRef);
      return updated;
    });
    onClose();
  };

  const items = [
    {
      key: "storyboard",
      icon: <PictureOutlined style={{ color: "#c5f955", fontSize: 14 }} />,
      label: "🎬 AI 生成构图",
      desc: "提示词 → AI 图片",
      color: "rgba(112,167,255,0.08)",
      action: () => addOne(createCanvasNode("storyboard", canvasPos ?? { x: 200, y: 200 })),
    },
    {
      key: "image",
      icon: <FileImageOutlined style={{ color: "#4ade80", fontSize: 14 }} />,
      label: "🖼️ 参考图片",
      desc: "拖入或上传参考素材",
      color: "rgba(74,222,128,0.08)",
      action: () => addOne(createCanvasNode("asset", canvasPos ?? { x: 200, y: 200 })),
    },
    {
      key: "video",
      icon: <VideoCameraOutlined style={{ color: "#a78bfa", fontSize: 14 }} />,
      label: "🎥 视频节点",
      desc: "视频片段占位",
      color: "rgba(167,139,250,0.08)",
      action: () => addOne(createCanvasNode("video", canvasPos ?? { x: 200, y: 200 })),
    },
    {
      key: "runninghub-workflow",
      icon: <ApiOutlined style={{ color: "#22d3ee", fontSize: 14 }} />,
      label: "⚙️ RH 工作流",
      desc: "ComfyUI / AI 应用动态节点",
      color: "rgba(34,211,238,0.08)",
      action: () => addOne(createCanvasNode("runninghubWorkflow", canvasPos ?? { x: 200, y: 200 })),
    },
    {
      key: "text",
      icon: <FormOutlined style={{ color: "#f4a54d", fontSize: 14 }} />,
      label: "📝 文字批注",
      desc: "笔记 / 对白 / 协作标注",
      color: "rgba(244,165,77,0.08)",
      action: () => addOne(createCanvasNode("text", canvasPos ?? { x: 200, y: 200 })),
    },
  ];

  return (
    <>
      <div style={{ position: "fixed", inset: 0, zIndex: 999 }} onClick={onClose} />
      <div style={{
        position: "fixed", left: x, top: y, zIndex: 1000,
        background: "rgba(15,19,25,0.96)", backdropFilter: "blur(16px)",
        WebkitBackdropFilter: "blur(16px)", border: "1px solid rgba(30,41,59,0.8)",
        borderRadius: 10, padding: "6px 8px", boxShadow: "0 8px 32px rgba(0,0,0,0.5)",
        display: "flex", flexDirection: "column", gap: 2, minWidth: 200,
      }}>
        <div style={{ fontSize: 10, color: "#546072", padding: "2px 8px 4px", fontWeight: 600, letterSpacing: "0.03em" }}>
          添加节点
        </div>
        {items.map((item) => (
          <button key={item.key} onClick={item.action}
            style={{
              display: "flex", alignItems: "center", gap: 10,
              padding: "8px 12px", borderRadius: 6, border: "none",
              background: "transparent", color: "#cbd3de", cursor: "pointer",
              fontSize: 13, textAlign: "left", transition: "background 0.1s",
            }}
            onMouseEnter={(e) => (e.currentTarget.style.background = item.color)}
            onMouseLeave={(e) => (e.currentTarget.style.background = "transparent")}
          >
            {item.icon}
            <div style={{ flex: 1 }}>
              <div style={{ fontSize: 13, fontWeight: 500 }}>{item.label}</div>
              <div style={{ fontSize: 10, color: "#546072" }}>{item.desc}</div>
            </div>
          </button>
        ))}
      </div>
    </>
  );
}

// ── Connect-menu popover (drag handle to empty) ──

function ConnectMenuPopover({
  screenX, screenY, flowX, flowY, sourceNodeId, side = "right", pid, nodes, edges, setNodes, setEdges, onLayoutChange, saveTimerRef, onClose,
}: {
  screenX: number; screenY: number; flowX: number; flowY: number; sourceNodeId: string; side?: "left" | "right"; pid: string; nodes: Node[]; edges: Edge[];
  setNodes: React.Dispatch<React.SetStateAction<Node[]>>;
  setEdges: React.Dispatch<React.SetStateAction<Edge[]>>;
  onLayoutChange: (nodes: Node[], edges: Edge[]) => void;
  saveTimerRef: React.MutableRefObject<ReturnType<typeof setTimeout> | null>;
  onClose: () => void;
}) {
  const sourceNode = nodes.find((n) => n.id === sourceNodeId);
  const kinds: NodeKind[] = sourceNode
    ? ((sourceNode.type === "assetNode" && (sourceNode.data as any)?.kind === "sound")
        ? ["video"]
        : (CONNECTABLE_KINDS[sourceNode.type as string] || ["storyboard", "asset", "video", "text"]))
    : ["storyboard", "asset", "video", "text"];

  const addOne = (kind: NodeKind) => {
    if (!sourceNode) return;
    // A node created downstream from an existing image must inherit that image
    // and enter reference-image mode; otherwise the saved edge exists but
    // generation incorrectly behaves as text-only freeform generation.
    const newNode = createCanvasNode(kind, { x: flowX, y: flowY }, side === "right" ? sourceNode : undefined);
    const edgeSource = side === "right" ? sourceNode : newNode;
    const edgeTarget = side === "right" ? newNode : sourceNode;
    const canAutoConnect = canConnectNodes(edgeSource, edgeTarget);
    const edgeType = canAutoConnect ? inferEdgeType(edgeSource, edgeTarget) : "gradient";
    const newEdge: Edge | null = canAutoConnect ? {
      id: `${edgeSource.id}->${edgeTarget.id}`,
      source: edgeSource.id,
      target: edgeTarget.id,
      type: edgeType,
      animated: false,
      markerEnd: getMarkerEnd(edgeType),
    } : null;
    const updatedNodes = [...nodes, newNode];
    const updatedEdges = newEdge ? [...edges, newEdge] : edges;
    setNodes(updatedNodes);
    if (newEdge) setEdges(updatedEdges);
    onLayoutChange(updatedNodes, updatedEdges);
    if (pid) debouncedSave(pid, updatedNodes, updatedEdges, saveTimerRef);
    if (!canAutoConnect) message.info("节点已创建；该类型不支持自动连接");
    onClose();
  };

  return (
    <>
      <div style={{ position: "fixed", inset: 0, zIndex: 999 }} onClick={onClose} />
      <div style={{
        position: "fixed", left: screenX, top: screenY, zIndex: 1000,
        background: "rgba(15,19,25,0.96)", backdropFilter: "blur(16px)",
        WebkitBackdropFilter: "blur(16px)", border: "1px solid rgba(30,41,59,0.8)",
        borderRadius: 10, padding: "6px 8px", boxShadow: "0 8px 32px rgba(0,0,0,0.5)",
        display: "flex", flexDirection: "column", gap: 2, minWidth: 200,
      }}>
        <div style={{ fontSize: 10, color: "#546072", padding: "2px 8px 4px", fontWeight: 600, letterSpacing: "0.03em" }}>
          {side === "right" ? "新建下游节点并连接" : "新建上游节点并连接"}
        </div>
        {kinds.map((kind) => {
          const meta = getConnectMenuMeta(kind);
          return (
            <button key={kind} onClick={() => addOne(kind)}
              style={{
                display: "flex", alignItems: "center", gap: 10,
                padding: "8px 12px", borderRadius: 6, border: "none",
                background: "transparent", color: "#cbd3de", cursor: "pointer",
                fontSize: 13, textAlign: "left", transition: "background 0.1s",
              }}
              onMouseEnter={(e) => (e.currentTarget.style.background = "rgba(112,167,255,0.08)")}
              onMouseLeave={(e) => (e.currentTarget.style.background = "transparent")}
            >
              {meta.label}
              <div style={{ flex: 1, textAlign: "right", fontSize: 10, color: "#546072" }}>{meta.desc}</div>
            </button>
          );
        })}
      </div>
    </>
  );
}

// ── Inner canvas component (needs ReactFlowProvider context) ──

const nodeTypes = { storyboardNode: StoryboardNode, assetNode: AssetNode, textAnnotationNode: TextAnnotationNode, videoNode: VideoNode, exportImageNode: ExportImageNode, runninghubWorkflowNode: RunningHubWorkflowNode };
const edgeTypes = { gradient: GradientEdge, assetEdge: AssetEdge, workflowEdge: GradientEdge };

const defaultEdgeOptions = {
  type: "gradient",
  animated: false,
  style: { stroke: "#1a2232", strokeWidth: 1, strokeDasharray: "4 6" },
  markerEnd: { type: MarkerType.ArrowClosed, color: "#1a2232", width: 10, height: 10 } as const,
};
const CANVAS_SNAP_GRID: [number, number] = [20, 20];
const CANVAS_FIT_VIEW_OPTIONS = { padding: 0.15 };

function CanvasConnectionLine({
  fromX,
  fromY,
  toX,
  toY,
  fromPosition,
  toPosition,
}: ConnectionLineComponentProps) {
  const [edgePath] = getBezierPath({
    sourceX: fromX,
    sourceY: fromY,
    sourcePosition: fromPosition,
    targetX: toX,
    targetY: toY,
    targetPosition: toPosition,
  });

  return (
    <g>
      {/* 这里必须使用 React Flow 的连接线组件，才能跟随画布缩放和平移。 */}
      <path
        d={edgePath}
        fill="none"
        stroke="#e8e8e8"
        strokeWidth={2.2}
        strokeOpacity={0.45}
        strokeDasharray="6 5"
        strokeLinecap="round"
      />
      <circle cx={toX} cy={toY} r={4} fill="#e8e8e8" opacity={0.65} />
    </g>
  );
}

interface InnerCanvasProps {
  pid: string;
  frames: FrameData[];
  initialNodes: Node[];
  initialEdges: Edge[];
  renderingJobs: Set<string>;
  onRender: (segmentId: string, prompt: string, model?: string) => void;
  onGenerateVideo: (nodeId: string, prompt: string) => void;
  onRunWorkflow: (nodeId: string, options: RunningHubWorkflowRunOptions) => void;
  onLayoutChange: (nodes: Node[], edges: Edge[], shouldSnapshot?: boolean) => void;
  // Undo/redo
  snapshotHistory: (nodes?: Node[], edges?: Edge[]) => void;
  history: HistoryEntry[];
  historyIndex: number;
  onUndo: () => void;
  onRedo: () => void;
  canUndo: boolean;
  canRedo: boolean;
  // Batch render
  onBatchRender: () => void;
  batchRendering: boolean;
  batchTotal: number;
  batchDone: number;
  onBatchVideoRender: () => void;
  batchVideoRendering: boolean;
  batchVideoTotal: number;
  batchVideoDone: number;
  // Save debounce timer ref (shared between page & InnerCanvas)
  saveTimerRef: React.MutableRefObject<ReturnType<typeof setTimeout> | null>;
  nodesVersion: number;
  savedViewport?: CanvasViewport;
  onViewportChange: (viewport: CanvasViewport) => void;
  onInteractionChange: (active: boolean) => void;
}

function InnerCanvas({
  pid,
  frames,
  initialNodes,
  initialEdges,
  renderingJobs,
  onRender,
  onGenerateVideo,
  onRunWorkflow,
  onLayoutChange,
  snapshotHistory,
  history,
  historyIndex,
  onUndo,
  onRedo,
  canUndo,
  canRedo,
  onBatchRender,
  batchRendering,
  batchTotal,
  batchDone,
  onBatchVideoRender,
  batchVideoRendering,
  batchVideoTotal,
  batchVideoDone,
  saveTimerRef,
  nodesVersion,
  savedViewport,
  onViewportChange,
  onInteractionChange,
}: InnerCanvasProps) {
  const [nodes, setNodes, onNodesChangeRaw] = useNodesState(initialNodes);
  const [edges, setEdges, onEdgesChangeRaw] = useEdgesState(initialEdges);
  const { fitView, setCenter, zoomIn, zoomOut, getZoom, screenToFlowPosition } = useReactFlow();
  const [zoomLevel, setZoomLevel] = useState(100);
  const [nodeDetail, setNodeDetail] = useState<CanvasNodeDetail>(
    () => canvasDetailForZoom(savedViewport?.zoom ?? 0.8),
  );
  const [saveStatus, setSaveStatus] = useState<"saved" | "dirty" | "saving" | "failed" | "conflict">("saved");
  const [isNodeDragging, setIsNodeDragging] = useState(false);
  const [draggingNodeId, setDraggingNodeId] = useState<string | null>(null);
  const [visibleNodeIds, setVisibleNodeIds] = useState<Set<string>>(new Set());
  const [edgeVisibility, setEdgeVisibility] = useState<"all" | "related">("all");
  const [viewportRevision, setViewportRevision] = useState(0);
  const [playlistOpen, setPlaylistOpen] = useState(false);
  const [playlistIndex, setPlaylistIndex] = useState(0);
  const playlistVideoRef = useRef<HTMLVideoElement>(null);

  // 连续看片只读取画布中已经确认可用的视频，不生成、也不合成新文件。
  // 排序以剧本分段顺序为准，避免用户自由拖动画布后影响成片观看顺序。
  const videoPlaylist = useMemo(() => {
    const frameOrder = new Map(frames.map((frame, index) => [frame.segmentId, index]));
    return nodes
      .filter((node) => node.type === "videoNode")
      .map((node) => {
        const data = node.data as Record<string, any>;
        const segmentId = String(data.segmentId || node.id.replace(/^video-/, ""));
        return {
          id: node.id,
          segmentId,
          scene: String(data.scene || ""),
          duration: Number(data.duration || 0),
          url: String(data.videoUrl || ""),
          status: String(data.status || ""),
          order: frameOrder.get(segmentId) ?? Number.MAX_SAFE_INTEGER,
        };
      })
      .filter((item) => item.status === "ready" && Boolean(item.url))
      .sort((a, b) => a.order - b.order || a.segmentId.localeCompare(b.segmentId));
  }, [frames, nodes]);

  const currentPlaylistItem = videoPlaylist[playlistIndex];
  const selectPlaylistItem = useCallback((nextIndex: number) => {
    if (nextIndex < 0 || nextIndex >= videoPlaylist.length) return;
    setPlaylistIndex(nextIndex);
    window.requestAnimationFrame(() => {
      void playlistVideoRef.current?.play().catch(() => {
        // 浏览器可能因策略拒绝自动播放；此时保留原生播放按钮供用户继续。
      });
    });
  }, [videoPlaylist.length]);

  useEffect(() => {
    if (playlistIndex >= videoPlaylist.length) setPlaylistIndex(Math.max(0, videoPlaylist.length - 1));
  }, [playlistIndex, videoPlaylist.length]);

  // ── Clipboard for copy/paste ──
  const clipboardRef = useRef<Node[]>([]);
  const [clipboardCount, setClipboardCount] = useState(0);

  // ── Canvas lock ──
  const [isLocked, setIsLocked] = useState(false);
  const [panMode, setPanMode] = useState(false);
  const initialViewportRef = useRef<CanvasViewport | undefined>(savedViewport);
  const didInitialFitRef = useRef(false);

  useEffect(() => {
    // A restored viewport is intentional user context. Do not overwrite it
    // with fitView when navigating back to this page.
    if (didInitialFitRef.current || initialViewportRef.current || nodes.length === 0) return;
    didInitialFitRef.current = true;
    // 首次进入画布时做一次全局适配：已有保存视角仍可继续保存，但不会让用户一进来就迷失在空白区域。
    window.setTimeout(() => fitView({ padding: 0.18, duration: 450 }), 80);
  }, [fitView, nodes.length]);

  useEffect(() => {
    const handler = (event: Event) => {
      const detail = (event as CustomEvent).detail || {};
      const ids = Array.isArray(detail.nodeIds) ? detail.nodeIds : [];
      if (ids.length === 0) return;
      const targetNodes = nodes.filter((n) => ids.includes(n.id) || ids.includes(String((n.data as any)?.segmentId || "")));
      if (targetNodes.length > 0) {
        fitView({ padding: 0.22, duration: 500, nodes: targetNodes });
      }
    };
    window.addEventListener("canvas-fit-nodes", handler);
    return () => window.removeEventListener("canvas-fit-nodes", handler);
  }, [fitView, nodes]);

  useEffect(() => {
    const handler = (event: Event) => {
      const detail = (event as CustomEvent).detail;
      if (detail === "saved" || detail === "dirty" || detail === "saving" || detail === "failed" || detail === "conflict") {
        setSaveStatus(detail);
      }
    };
    window.addEventListener("canvas-save-status", handler);
    return () => window.removeEventListener("canvas-save-status", handler);
  }, []);

  // ── Insert-node popover ──
  const [insertMenu, setInsertMenu] = useState<{ x: number; y: number; flowX: number; flowY: number } | null>(null);
  const closeInsertMenu = useCallback(() => setInsertMenu(null), []);

  // ── Connect-menu popover (drag handle to empty canvas) ──
  const [connectMenu, setConnectMenu] = useState<{
    screenX: number; screenY: number;   // popup position (screen coords)
    flowX: number; flowY: number;       // new node position (canvas coords)
    sourceNodeId: string;
    side?: "left" | "right";
  } | null>(null);
  const [quickConnectPreview, setQuickConnectPreview] = useState<QuickConnectGestureDetail | null>(null);
  const connectStartRef = useRef<{ nodeId: string; handleId: string } | null>(null);
  const closeConnectMenu = useCallback(() => setConnectMenu(null), []);

  useEffect(() => {
    const handler = (event: Event) => {
      const detail = (event as CustomEvent<{
        nodeId?: string;
        side?: "left" | "right";
        clientX?: number;
        clientY?: number;
      }>).detail;
      if (!detail?.nodeId) return;
      const source = nodes.find((node) => node.id === detail.nodeId);
      if (!source) return;
      const side = detail.side === "left" ? "left" : "right";
      const clientX = Number(detail.clientX || 0);
      const clientY = Number(detail.clientY || 0);
      const anchor = clientX || clientY
        ? screenToFlowPosition({ x: clientX, y: clientY })
        : source.position;
      setConnectMenu({
        screenX: clientX,
        screenY: clientY,
        flowX: anchor.x + (side === "right" ? 40 : -340),
        flowY: anchor.y - 80,
        sourceNodeId: detail.nodeId,
        side,
      });
    };
    window.addEventListener("canvas-quick-add", handler);
    return () => window.removeEventListener("canvas-quick-add", handler);
  }, [nodes, screenToFlowPosition]);

  // ── Shortcuts panel ──
  const [shortcutsOpen, setShortcutsOpen] = useState(false);

  // ── Image viewer state ──
  const [viewerOpen, setViewerOpen] = useState(false);
  const [viewerIndex, setViewerIndex] = useState(0);
  const viewerImages = useMemo(
    () => {
      // 图片预览关闭时无需在每次拖动节点都遍历整张画布。
      if (!viewerOpen) return [];
      return nodes
        .filter((n: any) => n.type !== "assetNode")
        .map((n: any) => ({
          src: n.data?.imageUrl || "",
          label: n.data?.segmentId || n.id,
        }))
        .filter((img) => img.src);
    },
    [nodes, viewerOpen],
  );

  const handleImageClick = useCallback(
    (imageUrl: string, label: string) => {
      // 用户实际点击预览时才计算图片列表，避免拖动节点时持续做 O(N) 扫描。
      const images = nodes
        .filter((n: any) => n.type !== "assetNode")
        .map((n: any) => ({ src: n.data?.imageUrl || "", label: n.data?.segmentId || n.id }))
        .filter((img) => img.src);
      const idx = images.findIndex((img) => img.src === imageUrl);
      setViewerIndex(idx >= 0 ? idx : 0);
      setViewerOpen(true);
    },
    [nodes],
  );

  // ── Context menu state ──
  const [ctxMenu, setCtxMenu] = useState<{
    x: number;
    y: number;
    nodeId?: string;
    edgeId?: string;
  } | null>(null);
  const closeCtxMenu = useCallback(() => setCtxMenu(null), []);

  // 缩放数字只在手势结束后更新；不能用 200ms 定时器驱动整个画布重渲染。
  const handleMoveEnd = useCallback((_: unknown, viewport: CanvasViewport) => {
    const nextViewport = { x: viewport.x, y: viewport.y, zoom: viewport.zoom };
    const previousViewport = viewportCache.get(pid);
    const nextZoomLevel = Math.round(viewport.zoom * 100);
    setZoomLevel((current) => current === nextZoomLevel ? current : nextZoomLevel);
    setViewportRevision((current) => current + 1);
    onInteractionChange(false);
    onViewportChange(nextViewport);
    const unchanged = previousViewport
      && Math.abs(previousViewport.x - nextViewport.x) < 0.5
      && Math.abs(previousViewport.y - nextViewport.y) < 0.5
      && Math.abs(previousViewport.zoom - nextViewport.zoom) < 0.001;
    if (!previousViewport) {
      // React Flow 初始化/首次 fitView 不是用户编辑，先只存浏览器会话；否则两个
      // 标签页仅仅打开就会互相制造一次无意义的版本冲突。
      cacheViewport(pid, nextViewport);
      return;
    }
    if (!unchanged && pid) debouncedSave(pid, nodes, edges, saveTimerRef, nextViewport);
  }, [edges, nodes, onInteractionChange, onViewportChange, pid, saveTimerRef]);

  const handleMoveStart = useCallback(() => {
    onInteractionChange(true);
  }, [onInteractionChange]);

  // 高频缩放事件只在跨越 LOD 阈值时更新 React 状态；不会逐帧重渲染画布。
  const handleMove = useCallback((_: unknown, viewport: CanvasViewport) => {
    const nextDetail = canvasDetailForZoom(viewport.zoom);
    setNodeDetail((current) => current === nextDetail ? current : nextDetail);
  }, []);

  useEffect(() => {
    const warnBeforeClose = (event: BeforeUnloadEvent) => {
      if (saveStatus === "saved") return;
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", warnBeforeClose);
    return () => window.removeEventListener("beforeunload", warnBeforeClose);
  }, [saveStatus]);

  // ── Re-sync only on explicit version bump (render completion / page load) ──
  // Does NOT trigger on drag → avoids fighting with onNodesChange
  useEffect(() => {
    setNodes(initialNodes);
    setEdges(initialEdges);
  }, [nodesVersion]); // eslint-disable-line react-hooks/exhaustive-deps

  // ── Node/edge changes ──
  // 拖动是 60fps 高频事件。磁吸逐帧遍历全部节点会让节点落后鼠标，
  // 拖动阶段只交给 React Flow 做轻量位置更新，保留 20px 网格对齐。
  const onNodesChange = useCallback(
    (changes: NodeChange[]) => {
      const isActiveDrag = changes.some(
        (change) => change.type === "position" && change.dragging,
      );
      const hasDurableChange = changes.some((change) =>
        (change.type === "position" && !change.dragging)
        || change.type === "add"
        || change.type === "remove"
        || change.type === "replace",
      );
      setNodes((nds) => {
        const next = applyNodeChanges(changes, nds);
        // React Flow 会在首次测量节点尺寸、选择节点时触发 change。这些只是本地
        // UI 状态，不能推进服务端版本，否则两个标签页仅打开就会互相冲突。
        if (!isActiveDrag && hasDurableChange) {
          onLayoutChange(next, edges, false);
          if (pid) debouncedSave(pid, next, edges, saveTimerRef);
        }
        return next;
      });
    },
    [pid, edges, onLayoutChange, setNodes],
  );

  const onEdgesChange = useCallback(
    (changes: EdgeChange[]) => {
      setEdges((eds) => {
        const next = applyEdgeChanges(changes, eds);
        return next;
      });
    },
    [setEdges],
  );

  // Selected edges expose an inline × action.  Disconnecting only removes the
  // canvas relation; PromptDocument references deliberately remain intact.
  useEffect(() => {
    const disconnect = (event: Event) => {
      const edgeId = String((event as CustomEvent<{ edgeId?: string }>).detail?.edgeId || "");
      if (!edgeId) return;
      const nextEdges = edges.filter((edge) => edge.id !== edgeId);
      if (nextEdges.length === edges.length) return;
      snapshotHistory(nodes, edges);
      setEdges(nextEdges);
      onLayoutChange(nodes, nextEdges);
      if (pid) debouncedSave(pid, nodes, nextEdges, saveTimerRef);
      message.success("已断开连线；已有 @资产引用仍被保留");
    };
    window.addEventListener("canvas-edge-disconnect", disconnect);
    return () => window.removeEventListener("canvas-edge-disconnect", disconnect);
  }, [edges, nodes, onLayoutChange, pid, saveTimerRef, setEdges, snapshotHistory]);

  // ── Connection handler (create edges between nodes) ──
  // Multi-connect: if multiple source nodes are selected, connect ALL of them to the target.
  const onConnectStart = useCallback((_event: unknown, params: { nodeId?: string | null; handleId?: string | null }) => {
    connectStartRef.current = params.nodeId
      ? { nodeId: params.nodeId, handleId: params.handleId || "" }
      : null;
  }, []);

  // React Flow calls this while a wire is hovering a target.  Returning the
  // policy result lets its built-in valid/invalid connection state communicate
  // before the user releases the pointer; onConnect remains the final UI gate.
  const isValidCanvasConnection = useCallback((connection: { source?: string | null; target?: string | null }) => {
    const source = nodes.find((node) => node.id === connection.source);
    const target = nodes.find((node) => node.id === connection.target);
    const direct = evaluateCanvasConnection(source, target, edges, CANVAS_MODEL_CAPABILITIES);
    if (direct.allowed) return true;
    // Loose mode can report the physical Handle order instead of the intended
    // semantic direction.  Accept the inverted form when the policy does.
    return evaluateCanvasConnection(target, source, edges, CANVAS_MODEL_CAPABILITIES).allowed;
  }, [nodes, edges]);

  const onConnect = useCallback(
    (connection: any) => {
      // Loose mode may swap source/target when both endpoints are source handles.
      // Always derive direction from the endpoint the user actually pressed.
      const start = connectStartRef.current;
      connectStartRef.current = null;
      const startNodeId = start?.nodeId && [connection.source, connection.target].includes(start.nodeId)
        ? start.nodeId
        : null;
      const startedFromLeft = (start?.handleId || connection.sourceHandle) === "quick-left";
      const otherNodeId = startNodeId
        ? (connection.source === startNodeId ? connection.target : connection.source)
        : null;
      const normalizedSource = startNodeId
        ? (startedFromLeft ? otherNodeId : startNodeId)
        : (startedFromLeft ? connection.target : connection.source);
      const normalizedTarget = startNodeId
        ? (startedFromLeft ? startNodeId : otherNodeId)
        : (startedFromLeft ? connection.source : connection.target);
      if (!normalizedSource || !normalizedTarget) return;
      const targetNode = nodes.find((n) => n.id === normalizedTarget);
      if (!targetNode) return;

      // Collect source nodes: the dragged one + any other selected nodes with source handles
      const draggedSource = normalizedSource;
      const selectedSources = nodes.filter(
        (n) => !startedFromLeft && n.selected && n.id !== draggedSource,
      );
      // Get unique source IDs (dragged source first)
      const allSourceIds = [draggedSource, ...selectedSources.map((n) => n.id)]
        .filter((id, i, arr) => arr.indexOf(id) === i); // dedup

      // Build edges for each source→target.  The policy is shared by normal
      // dragging and quick-connect, so invalid links explain themselves before
      // users reach a generation request.
      const newEdges: Edge[] = [];
      const rejectedReasons = new Set<string>();

      for (const sourceId of allSourceIds) {
        const srcNode = nodes.find((n) => n.id === sourceId);
        if (!srcNode) continue;
        const decision = evaluateCanvasConnection(srcNode, targetNode, [...edges, ...newEdges], CANVAS_MODEL_CAPABILITIES);
        if (!decision.allowed) {
          if (decision.reason) rejectedReasons.add(decision.reason);
          continue;
        }
        const key = `${sourceId}->${normalizedTarget}`;
        const edgeType = inferEdgeType(srcNode, targetNode);
        const marker = getMarkerEnd(edgeType);
        newEdges.push({
          id: key,
          source: sourceId,
          target: normalizedTarget,
          sourceHandle: "quick-right",
          targetHandle: "quick-left",
          type: edgeType,
          animated: false,
          markerEnd: marker,
        });
      }

      if (newEdges.length === 0) {
        const reason = [...rejectedReasons][0];
        if (reason) message.warning(reason);
        return;
      }
      if (rejectedReasons.size > 0) message.warning(`部分连线未建立：${[...rejectedReasons][0]}`);

      // 用户主动连到独立构图节点，说明这一次确实要使用上游素材；
      // 将它从“自由生图”切换为“分镜参考图”，避免和自动误连线混淆。
      const nodesForConnection = nodes.map((node) => {
        if (node.id !== targetNode.id) return node;
        const incomingVisualSources = allSourceIds
          .map((sourceId) => nodes.find((candidate) => candidate.id === sourceId))
          .filter((source): source is Node => Boolean(source && extractNodeImage(source)));
        if (!incomingVisualSources.length) {
          return (node.data as any)?.generationMode === "freeform"
            ? { ...node, data: { ...node.data, generationMode: "storyboard" } }
            : node;
        }
        let promptDocument = normalizePromptDocument(
          (node.data as any)?.promptDocument,
          String((node.data as any)?.prompt || (node.data as any)?.preview || ""),
        );
        for (const source of incomingVisualSources) {
          if (promptDocument.references.some((reference) => reference.nodeId === source.id)) continue;
          promptDocument = appendPromptReference(promptDocument, {
            nodeId: source.id,
            url: extractNodeImage(source) || "",
            name: getCanvasNodeLabel(source),
            role: source.type === "storyboardNode" ? "构图参考" : "素材参考",
            mediaType: "image",
          });
        }
        const prompt = promptDocument.text;
        return {
          ...node,
          data: {
            ...node.data,
            generationMode: node.type === "storyboardNode" ? "storyboard" : (node.data as any)?.generationMode,
            prompt,
            ...(node.type === "storyboardNode" ? { preview: prompt } : {}),
            promptDocument,
          },
        };
      });
      setNodes(nodesForConnection);

      setEdges((eds) => {
        const updated = [...eds, ...newEdges];
        onLayoutChange(nodesForConnection, updated);
        if (pid) debouncedSave(pid, nodesForConnection, updated, saveTimerRef);
        return updated;
      });
    },
    [pid, nodes, edges, onLayoutChange, saveTimerRef, setEdges],
  );

  // ── Connection end handler (drag handle to empty canvas → create node popup) ──
  const onConnectEnd = useCallback(
    (event: any, connectionState: any) => {
      // Only skip the menu when the gesture actually ended on another node.
      // In loose connection mode a left-side source handle can report
      // `isValid=true` while it is still hovering empty canvas.
      if (
        connectionState.isValid === true
        && connectionState.toNode
        && connectionState.toNode.id !== connectionState.fromNode?.id
      ) return;
      if (!connectionState.fromNode) return;

      const sourceId = connectionState.fromNode.id;
      const side = connectionState.fromHandle?.id === "quick-left"
        || connectionState.fromHandle?.position === Position.Left
        ? "left"
        : "right";
      connectStartRef.current = null;
      const clientX = event instanceof MouseEvent ? event.clientX : event?.touches?.[0]?.clientX ?? 0;
      const clientY = event instanceof MouseEvent ? event.clientY : event?.touches?.[0]?.clientY ?? 0;

      const flowPos = screenToFlowPosition({ x: clientX, y: clientY });
      setConnectMenu({
        screenX: clientX,
        screenY: clientY,
        flowX: flowPos.x,
        flowY: flowPos.y,
        sourceNodeId: sourceId,
        side,
      });
    },
    [screenToFlowPosition],
  );

  useEffect(() => {
    const handleGesture = (event: Event) => {
      const detail = (event as CustomEvent<QuickConnectGestureDetail>).detail;
      if (!detail?.nodeId) return;
      if (detail.phase === "start" || detail.phase === "move") {
        setQuickConnectPreview(detail);
        return;
      }

      setQuickConnectPreview(null);
      const targetElement = document
        .elementFromPoint(detail.clientX, detail.clientY)
        ?.closest(".react-flow__node") as HTMLElement | null;
      const targetNodeId = targetElement?.dataset.id;
      if (targetNodeId && targetNodeId !== detail.nodeId) {
        connectStartRef.current = null;
        onConnect({
          source: detail.nodeId,
          target: targetNodeId,
          sourceHandle: `quick-${detail.side}`,
        });
        return;
      }

      const sourceNode = nodes.find((node) => node.id === detail.nodeId);
      if (!sourceNode) return;
      const moved = Math.hypot(detail.clientX - detail.startX, detail.clientY - detail.startY) > 6;
      const flowPosition = moved
        ? screenToFlowPosition({ x: detail.clientX, y: detail.clientY })
        : {
            x: sourceNode.position.x + (detail.side === "right" ? 380 : -340),
            y: sourceNode.position.y,
          };
      setConnectMenu({
        screenX: Math.max(12, Math.min(detail.clientX, window.innerWidth - 224)),
        screenY: Math.max(12, Math.min(detail.clientY, window.innerHeight - 250)),
        flowX: flowPosition.x,
        flowY: flowPosition.y,
        sourceNodeId: detail.nodeId,
        side: detail.side,
      });
    };
    const cancelGesture = () => setQuickConnectPreview(null);
    window.addEventListener("canvas-quick-connect-gesture", handleGesture);
    window.addEventListener("canvas-quick-connect-cancel", cancelGesture);
    return () => {
      window.removeEventListener("canvas-quick-connect-gesture", handleGesture);
      window.removeEventListener("canvas-quick-connect-cancel", cancelGesture);
    };
  }, [nodes, onConnect, screenToFlowPosition]);

  // ── Delete handler (clean up edges too) ──
  const handleNodesDelete = useCallback(
    (deleted: Node[]) => {
      const deletedIds = new Set(deleted.map((n) => n.id));
      setEdges((eds) => eds.filter((e) => !deletedIds.has(e.source) && !deletedIds.has(e.target)));
      if (pid) {
        const remaining = nodes.filter((n) => !deletedIds.has(n.id));
        debouncedSave(pid, remaining, edges.filter((e) => !deletedIds.has(e.source) && !deletedIds.has(e.target)), saveTimerRef);
      }
    },
    [pid, nodes, edges, saveTimerRef],
  );

  // ── Copy / Paste ──
  const handleCopy = useCallback(() => {
    const selected = nodes.filter((n) => n.selected);
    if (selected.length > 0) {
      clipboardRef.current = selected.map((n) => JSON.parse(JSON.stringify(n)));
      setClipboardCount(clipboardRef.current.length);
      message.success(`已复制 ${selected.length} 个节点`);
    }
  }, [nodes]);

  const handlePaste = useCallback(() => {
    if (clipboardRef.current.length === 0) return;
    const pasted = clipboardRef.current.map((n, i) => {
      const newId = `${n.id}-copy-${Date.now()}-${i}`;
      const offsetX = 40 * (i + 1);
      const offsetY = 40 * (i + 1);
      // Rewire edge references
      const oldToNew = new Map<string, string>();
      clipboardRef.current.forEach((cn, ci) => {
        oldToNew.set(cn.id, `${cn.id}-copy-${Date.now()}-${ci}`);
      });
      return {
        ...n,
        id: newId,
        selected: false,
        position: { x: n.position.x + offsetX, y: n.position.y + offsetY },
        data: {
          ...(n.data as Record<string, unknown>),
          segmentId: (n.type === "storyboardNode" || n.type === "videoNode") ? newId : (n.data as any)?.segmentId,
          assetId: n.type === "assetNode" ? (n.data as any)?.assetId : undefined,
          _nodeId: n.type === "textAnnotationNode" ? newId : (n.data as any)?._nodeId,
        },
      };
    });
    setNodes((nds) => {
      const updated = [...nds.map((n) => ({ ...n, selected: false })), ...pasted];
      onLayoutChange(updated, edges);
      if (pid) debouncedSave(pid, updated, edges, saveTimerRef);
      return updated;
    });
    clipboardRef.current = pasted;
    setClipboardCount(pasted.length);
    message.success(`已粘贴 ${pasted.length} 个节点`);
  }, [edges, pid, onLayoutChange, saveTimerRef, setNodes]);

  const deleteSelectedElements = useCallback(() => {
    const selectedNodes = nodes.filter((n) => n.selected);
    const selectedEdges = edges.filter((ed) => ed.selected);
    if (selectedNodes.length === 0 && selectedEdges.length === 0) return;

    const selectedNodeIds = new Set(selectedNodes.map((n) => n.id));
    const selectedEdgeIds = new Set(selectedEdges.map((ed) => ed.id));

    setNodes((nds) => {
      const nextNodes = nds.filter((n) => !selectedNodeIds.has(n.id));
      setEdges((eds) => {
        // 删除节点时必须一起清理连线；单独选中连线时也要能删除。
        const nextEdges = eds.filter(
          (ed) =>
            !selectedNodeIds.has(ed.source) &&
            !selectedNodeIds.has(ed.target) &&
            !selectedEdgeIds.has(ed.id),
        );
        onLayoutChange(nextNodes, nextEdges);
        if (pid) debouncedSave(pid, nextNodes, nextEdges, saveTimerRef);
        return nextEdges;
      });
      return nextNodes;
    });
  }, [edges, nodes, onLayoutChange, pid, saveTimerRef, setEdges, setNodes]);

  const updateNodeData = useCallback(
    (nodeId: string, patch: Record<string, unknown>) => {
      setNodes((nds) => {
        const updated = nds.map((n) =>
          n.id === nodeId
            ? { ...n, data: { ...(n.data as Record<string, unknown>), ...patch } }
            : n,
        );
        onLayoutChange(updated, edges);
        if (pid) debouncedSave(pid, updated, edges, saveTimerRef);
        return updated;
      });
    },
    [edges, onLayoutChange, pid, saveTimerRef, setNodes],
  );

  const addNodeAtViewportCenter = useCallback(
    (kind: NodeKind) => {
      const pane = document.querySelector(".react-flow") as HTMLElement | null;
      const rect = pane?.getBoundingClientRect();
      const center = rect
        ? screenToFlowPosition({ x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 })
        : { x: 200, y: 200 };
      // Large workflow cards should be visually centered, not placed with
      // their top-left corner at the viewport center where the minimap covers
      // the primary controls and output.
      const position = kind === "runninghubWorkflow"
        ? { x: center.x - 176, y: center.y - 260 }
        : center;
      const node = createCanvasNode(kind, position);

      setNodes((nds) => {
        const updated = [...nds.map((n) => ({ ...n, selected: false })), { ...node, selected: true }];
        onLayoutChange(updated, edges);
        if (pid) debouncedSave(pid, updated, edges, saveTimerRef);
        return updated;
      });
    },
    [edges, onLayoutChange, pid, saveTimerRef, screenToFlowPosition, setNodes],
  );

  useEffect(() => {
    const handler = (event: Event) => {
      const detail = (event as CustomEvent).detail || {};
      if (detail.nodeId && typeof detail.text === "string") {
        updateNodeData(detail.nodeId, { text: detail.text });
      }
    };
    window.addEventListener("textnode-change", handler);
    return () => window.removeEventListener("textnode-change", handler);
  }, [updateNodeData]);

  // ── Listen for storyboard prompt changes (fired from StoryboardNode textarea) ──
  const updateNodeDataStable = updateNodeData; // stable ref for effect
  useEffect(() => {
    const handler = (event: Event) => {
      const detail = (event as CustomEvent).detail || {};
      if (detail.nodeId && typeof detail.prompt === "string") {
        updateNodeDataStable(detail.nodeId, {
          preview: detail.prompt,
          prompt: detail.prompt,
          promptUserEdited: true,
          ...(detail.promptDocument ? { promptDocument: detail.promptDocument } : {}),
          ...(typeof detail.name === "string" && detail.name.trim() ? { name: detail.name.trim() } : {}),
        });
      }
    };
    window.addEventListener("storyboard-prompt-change", handler);
    return () => window.removeEventListener("storyboard-prompt-change", handler);
  }, [updateNodeDataStable]);

  useEffect(() => {
    const handler = (event: Event) => {
      const detail = (event as CustomEvent).detail || {};
      if (detail.nodeId && detail.patch && typeof detail.patch === "object") {
        updateNodeDataStable(detail.nodeId, detail.patch);
      }
    };
    window.addEventListener("canvas-node-data-change", handler);
    return () => window.removeEventListener("canvas-node-data-change", handler);
  }, [updateNodeDataStable]);

  useEffect(() => {
    const handler = async (event: Event) => {
      const detail = (event as CustomEvent<{
        nodeId?: string;
        assetId?: string;
        kind?: "image" | "video" | "audio";
        file?: File;
        resolve?: (url: string) => void;
        reject?: (error: unknown) => void;
      }>).detail;
      if (!pid || !detail?.nodeId || !(detail.file instanceof File)) return;
      try {
        let nextUrl = "";
        if (detail.assetId) {
          const response = detail.kind === "audio"
            ? await uploadAssetFile(pid, detail.assetId, detail.file, { source: "canvas", importMethod: "manual_upload" })
            : await uploadAssetImage(pid, detail.assetId, detail.file);
          nextUrl = resolveUrl(String(response?.asset?.path || ""), pid);
        } else {
          const response = await uploadCanvasImage(pid, detail.file);
          nextUrl = String(response?.url || "");
        }
        if (!nextUrl) throw new Error("上传成功，但服务端没有返回媒体地址");
        setNodes((currentNodes) => {
          const updated = currentNodes.map((node) => {
            if (node.id !== detail.nodeId) return node;
            if (node.type === "storyboardNode") {
              const version: CanvasMediaVersion = {
                id: `manual-${Date.now()}`,
                kind: "image",
                url: nextUrl,
                provider: detail.assetId ? "asset_upload" : "canvas_editor",
                createdAt: Math.floor(Date.now() / 1000),
                status: "ready",
              };
              return { ...node, data: { ...appendCanvasVersion(node.data as Record<string, any>, version, "imageUrl"), status: "ready" } };
            }
            return { ...node, data: { ...(node.data as Record<string, unknown>), imageUrl: nextUrl } };
          });
          onLayoutChange(updated, edges);
          debouncedSave(pid, updated, edges, saveTimerRef);
          return updated;
        });
        detail.resolve?.(nextUrl);
      } catch (error) {
        detail.reject?.(new Error(getApiErrorMessage(error) || "媒体上传失败"));
      }
    };
    window.addEventListener("canvas-media-replace-request", handler);
    return () => window.removeEventListener("canvas-media-replace-request", handler);
  }, [edges, onLayoutChange, pid, saveTimerRef, setNodes]);

  // 外部页面（提示词页/后台任务）同步到画布时，只更新变更的节点；不能通过
  // nodesVersion 重置整个 React Flow，否则拖动和图片加载时会出现整块闪烁。
  useEffect(() => {
    const handler = (event: Event) => {
      const detail = (event as CustomEvent).detail || {};
      if (!detail.nodeId || !detail.patch || typeof detail.patch !== "object") return;
      setNodes((nds) => nds.map((node) =>
        node.id === detail.nodeId
          ? { ...node, data: { ...(node.data as Record<string, unknown>), ...detail.patch } }
          : node,
      ));
    };
    window.addEventListener("storyboard-external-node-patch", handler);
    return () => window.removeEventListener("storyboard-external-node-patch", handler);
  }, [setNodes]);

  useEffect(() => {
    const handler = (event: Event) => {
      const detail = (event as CustomEvent).detail || {};
      const version = detail.version as CanvasMediaVersion | undefined;
      if (!detail.nodeId || !version?.url) return;
      const currentField = version.kind === "video" ? "videoUrl" : "imageUrl";
      updateNodeDataStable(detail.nodeId, {
        [currentField]: version.url,
        ...(version.kind === "video" ? { videoPosterUrl: version.thumbnailUrl || "" } : {}),
        currentVersionId: version.id,
        status: "ready",
      });
      message.success("已切换到选中的版本");
    };
    window.addEventListener("canvas-version-select", handler);
    return () => window.removeEventListener("canvas-version-select", handler);
  }, [updateNodeDataStable]);

  useEffect(() => {
    const handler = (event: Event) => {
      const detail = (event as CustomEvent).detail || {};
      if (!detail.nodeId || !detail.versionId) return;
      updateNodeDataStable(detail.nodeId, { approvedVersionId: detail.versionId });
      message.success("已确认当前版本");
    };
    window.addEventListener("canvas-version-approve", handler);
    return () => window.removeEventListener("canvas-version-approve", handler);
  }, [updateNodeDataStable]);

  // ── Alt+drag duplicate ──
  const altCloneRef = useRef<Node | null>(null);
  const handleNodeDragStart = useCallback(
    (_e: any, node: Node) => {
      onInteractionChange(true);
      setIsNodeDragging(true);
      setDraggingNodeId(node.id);
      const evt = _e as MouseEvent | TouchEvent;
      if (evt && "altKey" in evt && evt.altKey) {
        altCloneRef.current = node;
      }
    },
    [onInteractionChange],
  );

  const handleNodeDragStop = useCallback(
    (_e: any, node: Node) => {
      onInteractionChange(false);
      setIsNodeDragging(false);
      setDraggingNodeId(null);
      // ── History snapshot on drag end ──
      if (!altCloneRef.current) {
        onLayoutChange(nodes, edges, false);
        snapshotHistory(nodes, edges);
        if (pid) debouncedSave(pid, nodes, edges, saveTimerRef);
        return;
      }
      const original = altCloneRef.current;
      altCloneRef.current = null;
      // Create clone at original position (the dragged node stayed there via Alt key)
      const clonedId = `${original.id}-altclone-${Date.now()}`;
      const cloned: Node = {
        ...JSON.parse(JSON.stringify(original)),
        id: clonedId,
        selected: false,
        position: { x: original.position.x + 50, y: original.position.y + 50 },
        data: {
          ...(original.data as Record<string, unknown>),
          segmentId: (original.type === "storyboardNode" || original.type === "videoNode") ? clonedId : (original.data as any)?.segmentId,
          assetId: original.type === "assetNode" ? (original.data as any)?.assetId : undefined,
          _nodeId: original.type === "textAnnotationNode" ? clonedId : (original.data as any)?._nodeId,
        },
      };
      setNodes((nds) => {
        const updated = [...nds, cloned];
        onLayoutChange(updated, edges, false);
        snapshotHistory(updated, edges);
        if (pid) debouncedSave(pid, updated, edges, saveTimerRef);
        return updated;
      });
    },
    [nodes, edges, pid, onInteractionChange, onLayoutChange, saveTimerRef, setNodes, snapshotHistory],
  );

  // ── Inject stable callbacks + rendering flag into node data ──
  // NOTE: connectedImages and onPromptChange are computed inside StoryboardNode
  // (via useReactFlow + window events) to avoid O(N×E) work on every drag frame.
  const injectedNodeCacheRef = useRef(new Map<string, {
    source: Node;
    sourceData: Node["data"];
    result: Node;
    injectedData: Node["data"];
    onRender: typeof onRender;
    onGenerateVideo: typeof onGenerateVideo;
    onRunWorkflow: typeof onRunWorkflow;
    onImageClick: typeof handleImageClick;
    busy: boolean;
    detail: "full" | "compact" | "minimal";
  }>());
  const nodesWithCallbacks = useMemo(
    () => {
      const activeIds = new Set(nodes.map((node) => node.id));
      for (const id of injectedNodeCacheRef.current.keys()) {
        if (!activeIds.has(id)) injectedNodeCacheRef.current.delete(id);
      }
      return nodes.map((n) => {
        const busy = renderingJobs.has(n.id);
        const cached = injectedNodeCacheRef.current.get(n.id);
        const cacheMatches = cached
          && cached.sourceData === n.data
          && cached.onRender === onRender
          && cached.onGenerateVideo === onGenerateVideo
          && cached.onRunWorkflow === onRunWorkflow
          && cached.onImageClick === handleImageClick
          && cached.busy === busy
          && cached.detail === nodeDetail;
        if (cacheMatches && cached.source === n) return cached.result;

        let injectedData = cacheMatches ? cached.injectedData : n.data;
        if (n.type === "storyboardNode") {
          if (!cacheMatches) injectedData = {
              ...(n.data as Record<string, unknown>),
              onRender,
              isRendering: busy,
              canvasDetail: nodeDetail,
              onImageClick: handleImageClick,
          };
        } else if (n.type === "videoNode") {
          if (!cacheMatches) injectedData = {
              ...(n.data as Record<string, unknown>),
              _nodeId: n.id,
              onGenerateVideo,
              isGenerating: busy,
              canvasDetail: nodeDetail,
          };
        } else if (n.type === "exportImageNode") {
          if (!cacheMatches) injectedData = {
              ...(n.data as Record<string, unknown>),
              onImageClick: handleImageClick,
          };
        } else if (n.type === "runninghubWorkflowNode") {
          if (!cacheMatches) injectedData = {
              ...(n.data as Record<string, unknown>),
              onRunWorkflow,
              isGenerating: busy,
              canvasDetail: nodeDetail,
          };
        }
        const result = injectedData === n.data ? n : { ...n, data: injectedData };
        injectedNodeCacheRef.current.set(n.id, {
          source: n, sourceData: n.data, result, injectedData,
          onRender, onGenerateVideo, onRunWorkflow, onImageClick: handleImageClick, busy,
          detail: nodeDetail,
        });
        return result;
      });
    },
    [nodes, onRender, onGenerateVideo, onRunWorkflow, renderingJobs, handleImageClick, nodeDetail],
  );
  const edgeNodeContextKey = nodes
    .map((node) => `${node.id}:${node.type}:${node.selected ? 1 : 0}:${String((node.data as any)?.kind || "")}`)
    .join("|");
  const edgesWithLabels = useMemo(
    () => enrichEdgesWithReferenceLabels(edges, nodes),
    // Node positions do not affect labels; avoid rebuilding all 237 edge objects while dragging.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [edges, edgeNodeContextKey],
  );
  // 大画布拖动时只保留与被拖节点直接相关的边。开始/结束各切换一次，
  // 不是逐帧 filter，从而显著降低 200+ 边的 SVG 重绘量。
  const renderedEdges = useMemo(() => {
    if (isNodeDragging && draggingNodeId && edgesWithLabels.length > 160) {
      return edgesWithLabels.filter((edge) => edge.source === draggingNodeId || edge.target === draggingNodeId);
    }
    const selectedNodeIds = new Set(nodes.filter((node) => node.selected).map((node) => node.id));
    if (edgeVisibility === "related" && selectedNodeIds.size > 0) {
      return edgesWithLabels.filter((edge) => selectedNodeIds.has(edge.source) || selectedNodeIds.has(edge.target));
    }
    const shouldCullEdges = nodes.length >= 120 && nodeDetail !== "full" && visibleNodeIds.size > 0;
    if (!shouldCullEdges) return edgesWithLabels;
    // 只有两端都在当前视图内的边才需要绘制；画布外节点的边会随节点一起被裁剪。
    return edgesWithLabels.filter((edge) => visibleNodeIds.has(edge.source) && visibleNodeIds.has(edge.target));
  }, [edgesWithLabels, isNodeDragging, draggingNodeId, nodes, edgeVisibility, nodeDetail, visibleNodeIds]);

  // React Flow 的节点裁剪完成后，从真实 DOM 读取仍挂载的节点 ID。该同步只在
  // 视图手势结束、缩放等级变化或节点列表变化后执行一次，不在 pointermove 中扫描。
  useEffect(() => {
    if (nodes.length < 120 || nodeDetail === "full" || isNodeDragging) {
      setVisibleNodeIds((current) => current.size === 0 ? current : new Set());
      return;
    }
    const frame = window.requestAnimationFrame(() => {
      const ids = new Set(
        Array.from(document.querySelectorAll<HTMLElement>(".react-flow__node[data-id]"))
          .map((element) => element.dataset.id)
          .filter((id): id is string => Boolean(id)),
      );
      setVisibleNodeIds((current) => {
        if (current.size === ids.size && [...current].every((id) => ids.has(id))) return current;
        return ids;
      });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [nodes.length, nodeDetail, isNodeDragging, viewportRevision, nodesVersion]);

  // ── Context menu items ──
  const ctxMenuItems = useMemo(() => {
    const items: any[] = [];
    const nodeData = ctxMenu?.nodeId
      ? (nodes.find((n) => n.id === ctxMenu.nodeId)?.data as Record<string, any> | undefined)
      : undefined;

    // ── Edge context menu ──
    if (ctxMenu?.edgeId) {
      items.push({
        key: "delete-edge",
        label: "删除连线",
        icon: <DeleteOutlined />,
        danger: true,
        onClick: () => {
          setEdges((eds) => {
            const next = eds.filter((e) => e.id !== ctxMenu.edgeId);
            onLayoutChange(nodes, next);
            if (pid) debouncedSave(pid, nodes, next, saveTimerRef);
            return next;
          });
          closeCtxMenu();
        },
      });
      return items;
    }

    if (ctxMenu?.nodeId && nodeData) {
      const isStoryboard = nodes.find((n) => n.id === ctxMenu.nodeId)?.type === "storyboardNode";
      if (isStoryboard) {
        items.push({
          key: "render",
          label: nodeData.imageUrl ? "🔄 重新生成构图" : "🎬 生成构图",
          icon: <PictureOutlined />,
          onClick: () => {
            onRender(ctxMenu.nodeId!, nodeData.preview || "");
            closeCtxMenu();
          },
        });
        items.push({ type: "divider" as const });
      }
      items.push({
        key: "copy",
        label: "复制节点",
        icon: <CopyOutlined />,
        onClick: () => {
          // Select only this node, then copy
          setNodes((nds) => nds.map((n) => ({ ...n, selected: n.id === ctxMenu.nodeId })));
          setTimeout(() => {
            handleCopy();
            closeCtxMenu();
          }, 50);
        },
      });
      items.push({
        key: "duplicate",
        label: "原地克隆 Ctrl+D",
        icon: <ScissorOutlined />,
        onClick: () => {
          setNodes((nds) => nds.map((n) => ({ ...n, selected: n.id === ctxMenu.nodeId })));
          setTimeout(() => {
            handleCopy();
            handlePaste();
            closeCtxMenu();
          }, 50);
        },
      });
      items.push({
        key: "delete",
        label: "删除节点 Del",
        icon: <DeleteOutlined />,
        danger: true,
        onClick: () => {
          setNodes((nds) => {
            const next = nds.filter((n) => n.id !== ctxMenu.nodeId);
            setEdges((eds) => {
              const nextEdges = eds.filter((e) => e.source !== ctxMenu.nodeId && e.target !== ctxMenu.nodeId);
              onLayoutChange(next, nextEdges);
              if (pid) debouncedSave(pid, next, nextEdges, saveTimerRef);
              return nextEdges;
            });
            return next;
          });
          closeCtxMenu();
        },
      });
      items.push({ type: "divider" as const });
      items.push({
        key: "focus",
        label: "定位到此节点",
        icon: <AimOutlined />,
        onClick: () => {
          const node = nodes.find((n) => n.id === ctxMenu.nodeId);
          if (node) {
            setCenter(node.position.x + NODE_W / 2, node.position.y + NODE_H / 2, {
              zoom: 1.2,
              duration: 400,
            });
          }
          closeCtxMenu();
        },
      });
    } else {
      items.push({
        key: "paste",
        label: `粘贴 (${clipboardCount || 0}) Ctrl+V`,
        icon: <CopyOutlined />,
        disabled: clipboardCount === 0,
        onClick: () => { handlePaste(); closeCtxMenu(); },
      });
      const hasSelection = nodes.some((n) => n.selected);
      if (hasSelection) {
        items.push({
          key: "fit-selection",
          label: "适应选中节点",
          icon: <AimOutlined />,
          onClick: () => {
            fitView({ padding: 0.2, duration: 400, nodes: nodes.filter((n) => n.selected) });
            closeCtxMenu();
          },
        });
      }
      items.push({ type: "divider" as const });
      items.push({
        key: "fit",
        label: "适应全部画布 Ctrl+0",
        icon: <ExpandOutlined />,
        onClick: () => {
          fitView({ padding: 0.15, duration: 400 });
          closeCtxMenu();
        },
      });
      items.push({
        key: "save",
        label: "保存布局",
        icon: <SaveOutlined />,
        onClick: () => {
          if (pid) debouncedSave(pid, nodes, edges, saveTimerRef);
          message.success("画布局已保存");
          closeCtxMenu();
        },
      });
      items.push({ type: "divider" as const });
      items.push({
        key: "lock",
        label: isLocked ? "🔓 解锁画布" : "🔒 锁定画布",
        icon: isLocked ? <UnlockOutlined /> : <LockOutlined />,
        onClick: () => {
          setIsLocked(!isLocked);
          message.info(isLocked ? "画布已解锁" : "画布已锁定（禁止拖拽/编辑）");
          closeCtxMenu();
        },
      });
    }
    return items;
  }, [ctxMenu, nodes, edges, pid, fitView, setCenter, onRender, onLayoutChange, saveTimerRef, closeCtxMenu]);

  // ── Pane context menu ──
  const handlePaneContextMenu = useCallback(
    (event: MouseEvent | React.MouseEvent) => {
      event.preventDefault();
      setCtxMenu({ x: (event as MouseEvent).clientX, y: (event as MouseEvent).clientY });
    },
    [],
  );

  // ── Edge context menu ──
  const handleEdgeContextMenu = useCallback(
    (event: MouseEvent | React.MouseEvent, edge: Edge) => {
      event.preventDefault();
      setCtxMenu({ x: (event as MouseEvent).clientX, y: (event as MouseEvent).clientY, edgeId: edge.id });
    },
    [],
  );

  // ── Drop external files onto canvas ──
  const handleDrop = useCallback(
    async (event: React.DragEvent) => {
      event.preventDefault();
      const allFiles = Array.from(event.dataTransfer.files);
      const files = allFiles.filter((f) => f.type.startsWith("image/"));
      const skippedCount = allFiles.length - files.length;
      if (files.length === 0) return;

      const dropPos = screenToFlowPosition({ x: event.clientX, y: event.clientY });
      const canvasX = dropPos.x;
      const canvasY = dropPos.y;

      message.loading({ content: `正在上传 ${files.length} 个文件...`, key: "drop-upload", duration: 0 });

      const results: Array<{ name: string; url: string; kind: string }> = [];
      for (const file of files) {
        try {
          const res = await uploadCanvasImage(pid!, file);
          results.push({ name: file.name, url: res.url, kind: inferDroppedAssetKind(file.name) });
        } catch {
          message.error(`${file.name} 上传失败`);
        }
      }

      message.destroy("drop-upload");

      if (results.length === 0) return;

      const newNodes: Node[] = [];
      results.forEach((r, i) => {
        const assetId = `drop-${Date.now()}-${i}`;
        const nodeId = `asset-${assetId}`;
        newNodes.push({
              id: nodeId,
              type: "assetNode",
          position: {
            x: canvasX + i * (ASSET_W + 16) - ASSET_W / 2,
            y: canvasY - ASSET_H / 2,
          },
          draggable: true,
          data: {
                assetId,
                name: r.name.replace(/\.[^.]+$/, "").slice(0, 20),
                kind: r.kind,
                imageUrl: r.url,
              },
            });
      });

      setNodes((nds) => {
        const updated = [...nds, ...newNodes];
        onLayoutChange(updated, edges);
        if (pid) debouncedSave(pid, updated, edges, saveTimerRef);
        return updated;
      });
      message.success(
        `已添加 ${results.length} 个图片素材节点${skippedCount ? `，跳过 ${skippedCount} 个非图片文件` : ""}。可选中节点后在右侧修改类型。`,
      );
    },
    [pid, edges, onLayoutChange, saveTimerRef, setNodes],
  );

  const handleDragOver = useCallback((event: React.DragEvent) => {
    event.preventDefault();
    event.dataTransfer.dropEffect = "copy";
  }, []);

  const handleAutoArrange = useCallback(() => {
    const arranged = arrangeNodesInProductionColumns(nodes);
    setNodes(arranged);
    onLayoutChange(arranged, edges);
    snapshotHistory(arranged, edges);
    if (pid) debouncedSave(pid, arranged, edges, saveTimerRef);
    window.setTimeout(() => fitView({ padding: 0.15, duration: 400 }), 0);
    message.success("已按生产列整理画布");
  }, [nodes, edges, setNodes, onLayoutChange, snapshotHistory, pid, saveTimerRef, fitView]);

  // ── Keyboard shortcuts ──
  const onKeyDown = useCallback(
    (e: React.KeyboardEvent) => {
      // Undo/Redo
      if ((e.metaKey || e.ctrlKey) && e.key === "z") {
        e.preventDefault();
        if (e.shiftKey) onRedo();
        else onUndo();
        return;
      }
      if ((e.metaKey || e.ctrlKey) && e.key === "y") {
        e.preventDefault();
        onRedo();
        return;
      }
      // Copy
      if ((e.metaKey || e.ctrlKey) && e.key === "c") {
        // Don't intercept if text is being selected in an input
        if ((e.target as HTMLElement)?.tagName === "INPUT" || (e.target as HTMLElement)?.tagName === "TEXTAREA") return;
        e.preventDefault();
        handleCopy();
        return;
      }
      // Paste
      if ((e.metaKey || e.ctrlKey) && e.key === "v") {
        if ((e.target as HTMLElement)?.tagName === "INPUT" || (e.target as HTMLElement)?.tagName === "TEXTAREA") return;
        e.preventDefault();
        handlePaste();
        return;
      }
      // Duplicate (Ctrl+D)
      if ((e.metaKey || e.ctrlKey) && e.key === "d") {
        if ((e.target as HTMLElement)?.tagName === "INPUT" || (e.target as HTMLElement)?.tagName === "TEXTAREA") return;
        e.preventDefault();
        handleCopy();
        handlePaste();
        return;
      }
      // Shortcuts panel
      if (e.key === "?") {
        if ((e.target as HTMLElement)?.tagName === "INPUT" || (e.target as HTMLElement)?.tagName === "TEXTAREA") return;
        e.preventDefault();
        setShortcutsOpen((v) => !v);
        return;
      }
      // Canvas navigation: inspired by common infinite-canvas tools.
      if (e.key.toLowerCase() === "h") {
        if ((e.target as HTMLElement)?.tagName === "INPUT" || (e.target as HTMLElement)?.tagName === "TEXTAREA") return;
        e.preventDefault();
        setPanMode((v) => !v);
        return;
      }
      if (e.key === "1") {
        if ((e.target as HTMLElement)?.tagName === "INPUT" || (e.target as HTMLElement)?.tagName === "TEXTAREA") return;
        e.preventDefault();
        fitView({ padding: 0.15, duration: 400 });
        return;
      }
      if (e.key === "2") {
        if ((e.target as HTMLElement)?.tagName === "INPUT" || (e.target as HTMLElement)?.tagName === "TEXTAREA") return;
        const selectedNodes = nodes.filter((n) => n.selected);
        if (selectedNodes.length > 0) {
          e.preventDefault();
          fitView({ padding: 0.25, duration: 400, nodes: selectedNodes });
        }
        return;
      }
      // Fit view
      if ((e.metaKey || e.ctrlKey) && e.key === "0") {
        e.preventDefault();
        fitView({ padding: 0.15, duration: 400 });
        return;
      }
      // Delete
      if (e.key === "Delete" || e.key === "Backspace") {
        if ((e.target as HTMLElement)?.tagName === "INPUT" || (e.target as HTMLElement)?.tagName === "TEXTAREA") return;
        e.preventDefault();
        deleteSelectedElements();
      }
    },
    [onUndo, onRedo, fitView, handleCopy, handlePaste, deleteSelectedElements, nodes],
  );

  const selectedNode = useMemo(() => nodes.find((n) => n.selected) || null, [nodes]);
  const selectedData = (selectedNode?.data || {}) as Record<string, any>;
  const selectedNodeLabel = selectedNode?.type === "storyboardNode"
    ? "构图节点"
    : selectedNode?.type === "videoNode"
      ? "视频节点"
      : selectedNode?.type === "assetNode"
        ? "资产节点"
        : selectedNode?.type === "exportImageNode"
          ? "结果节点"
          : selectedNode?.type === "runninghubWorkflowNode"
            ? "RH 工作流节点"
          : "文字节点";
  const selectedImages = useMemo(
    () => (selectedNode ? collectInputImages(selectedNode.id, nodes, edges) : []),
    // 坐标变化不会改变输入参考图，避免拖动时反复遍历节点/连线。
    [selectedNode?.id, selectedNode?.data, edges],
  );
  const selectedMedia = useMemo(
    () => (selectedNode?.type === "videoNode" ? collectInputMedia(selectedNode.id, nodes, edges) : []),
    [selectedNode?.id, selectedNode?.data, edges, nodesVersion],
  );

  // ── Inspector TextArea local state (debounced to avoid per-keystroke sync) ──
  const [inspectorPromptDraft, setInspectorPromptDraft] = useState<string | null>(null);
  const inspectorDebounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const selectedStoryboardPrompt =
    inspectorPromptDraft ?? (selectedData.preview || selectedData.prompt || "");
  // Reset draft when selection changes
  useEffect(() => {
    setInspectorPromptDraft(null);
  }, [selectedNode?.id]);

  return (
    <div style={{ width: "100%", height: "100%", position: "relative" }} onKeyDown={onKeyDown} tabIndex={0}>
      <ReactFlow
        className={isNodeDragging && edges.length > 120 ? "canvas-node-dragging" : undefined}
        nodes={nodesWithCallbacks}
        edges={renderedEdges}
        onNodesChange={onNodesChange}
        onEdgesChange={onEdgesChange}
        onNodesDelete={handleNodesDelete}
        onConnect={onConnect}
        isValidConnection={isValidCanvasConnection}
        onConnectStart={onConnectStart}
        onConnectEnd={onConnectEnd}
        connectionMode={ConnectionMode.Strict}
        connectionLineComponent={CanvasConnectionLine}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        defaultEdgeOptions={defaultEdgeOptions}
        snapToGrid
        snapGrid={CANVAS_SNAP_GRID}
        defaultViewport={initialViewportRef.current || { x: 0, y: 0, zoom: 0.8 }}
        fitView={!initialViewportRef.current}
        fitViewOptions={CANVAS_FIT_VIEW_OPTIONS}
        deleteKeyCode={isLocked ? null : ["Backspace", "Delete"]}
        multiSelectionKeyCode="Shift"
        selectionOnDrag={!isLocked && !panMode}
        panOnScroll={false}
        zoomOnScroll
        zoomOnDoubleClick={false}
        panOnDrag={panMode ? true : [1]}  // 手形模式可左键拖动画布；编辑模式保留中键平移。
        minZoom={0.08}
        maxZoom={3}
        nodesDraggable={!isLocked && !panMode}
        nodesConnectable={!isLocked && !panMode}
        elementsSelectable={!isLocked && !panMode}
        onNodeDragStart={handleNodeDragStart}
        onNodeDragStop={handleNodeDragStop}
        onPaneContextMenu={handlePaneContextMenu}
        onEdgeContextMenu={handleEdgeContextMenu}
        onDrop={handleDrop}
        onDragOver={handleDragOver}
        onMoveStart={handleMoveStart}
        onMove={handleMove}
        onMoveEnd={handleMoveEnd}
        // 仅在大画布缩小浏览时裁剪视口外节点，避开过去在 100% 拖动时的
        // Windows 黑闪，同时让总览状态不再渲染全部复杂节点。
        onlyRenderVisibleElements={nodes.length >= 120 && nodeDetail !== "full" && !isNodeDragging}
        // 大图节点在 Windows GPU 合成时，视区裁剪会在拖动边界反复卸载节点，表现为整块黑闪。
        // 当前画布规模优先保证稳定；节点数量明显增大后再以阈值方式启用该优化。
        onDoubleClick={(event: React.MouseEvent) => {
          if (panMode) return;
          const target = event.target as HTMLElement;
          if (target.closest(".react-flow__node, .react-flow__controls, .react-flow__minimap, button, input, textarea, select")) return;
          const flowPos = screenToFlowPosition({
            x: (event as unknown as MouseEvent).clientX,
            y: (event as unknown as MouseEvent).clientY,
          });
          // Double-click empty canvas → open insert menu
          setInsertMenu({
            x: (event as unknown as MouseEvent).clientX,
            y: (event as unknown as MouseEvent).clientY,
            flowX: flowPos.x,
            flowY: flowPos.y,
          });
        }}
        proOptions={{ hideAttribution: true }}
        style={{ cursor: panMode ? "grab" : "default" }}
      >
        <MiniMap
          nodeStrokeColor="#303947"
          nodeColor="#1e2d42"
          maskColor="rgba(0,0,0,0.65)"
          style={{
            background: "#0f1319",
            border: "1px solid #1e293b",
            borderRadius: 8,
          }}
          pannable
          zoomable
        />
        <Controls
          showInteractive={false}
          style={{
            background: "#1b1b1b",
            border: "1px solid #303030",
            borderRadius: 8,
          }}
        />
        <Background
          variant={BackgroundVariant.Dots}
          color="#1e293b"
          gap={24}
          size={1}
        />

      </ReactFlow>

      {quickConnectPreview && (() => {
        const { startX, startY, clientX, clientY, side } = quickConnectPreview;
        const direction = side === "right" ? 1 : -1;
        const bend = Math.max(70, Math.abs(clientX - startX) * 0.48);
        const path = `M ${startX} ${startY} C ${startX + direction * bend} ${startY}, ${clientX - direction * bend} ${clientY}, ${clientX} ${clientY}`;
        return (
          <svg
            aria-hidden="true"
            style={{ position: "fixed", inset: 0, width: "100vw", height: "100vh", zIndex: 998, pointerEvents: "none" }}
          >
            <defs>
              <marker id="quick-connect-arrow" markerWidth="8" markerHeight="8" refX="6" refY="3" orient="auto-start-reverse" markerUnits="strokeWidth">
                <path d="M0,0 L0,6 L7,3 z" fill="#c5f955" />
              </marker>
            </defs>
            <path
              d={path}
              fill="none"
              stroke="rgba(232,232,232,.82)"
              strokeWidth="2.2"
              strokeLinecap="round"
              markerStart={side === "left" ? "url(#quick-connect-arrow)" : undefined}
              markerEnd={side === "right" ? "url(#quick-connect-arrow)" : undefined}
            />
            <circle cx={clientX} cy={clientY} r="5" fill="#c5f955" stroke="#11161d" strokeWidth="2" />
          </svg>
        );
      })()}

      {/* ── Save status ── */}
      <div
        style={{
          position: "absolute",
          right: 16,
          bottom: 16,
          zIndex: 20,
          display: "flex",
          alignItems: "center",
          gap: 6,
          background: "rgba(15,19,25,0.82)",
          border: "1px solid rgba(30,41,59,0.7)",
          borderRadius: 8,
          padding: "5px 9px",
          color:
            saveStatus === "failed" || saveStatus === "conflict"
              ? "#f48771"
              : saveStatus === "saved"
                ? "#7dd3a8"
                : "#93a0b2",
          fontSize: 11,
          fontWeight: 600,
          backdropFilter: "blur(10px)",
          pointerEvents: "none",
        }}
      >
        <span
          className={`status-dot ${
            saveStatus === "failed" || saveStatus === "conflict" ? "warning" : saveStatus === "saved" ? "active" : "idle"
          }`}
        />
        {saveStatus === "conflict"
          ? "其他页面已修改，请刷新"
          : saveStatus === "failed"
          ? "保存失败"
          : saveStatus === "saving"
            ? "保存中..."
            : saveStatus === "dirty"
              ? "有改动"
              : "已保存"}
      </div>

      {/* ── Right inspector panel ── */}
      {selectedNode && !panMode && selectedNode.type !== "runninghubWorkflowNode" && (
        <div
          className="canvas-node-inspector nowheel nodrag"
          style={{
            position: "absolute",
            top: 48,
            right: 16,
            bottom: 72,
            width: 320,
            zIndex: 11,
            background: "rgba(15,19,25,0.94)",
            border: "1px solid rgba(30,41,59,0.8)",
            borderRadius: 10,
            boxShadow: "0 8px 30px rgba(0,0,0,0.45)",
            backdropFilter: "blur(16px)",
            padding: "12px 12px 68px",
            boxSizing: "border-box",
            overflowY: "auto",
          }}
        >
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 8, marginBottom: 10 }}>
            <div>
              <div style={{ color: "#e8edf4", fontSize: 13, fontWeight: 700 }}>
                {selectedNode.type === "storyboardNode"
                  ? "分镜节点"
                  : selectedNode.type === "assetNode"
                    ? "资产节点"
                    : selectedNode.type === "videoNode"
                      ? "视频节点"
                    : selectedNode.type === "textAnnotationNode"
                      ? "文字批注"
                      : selectedNode.type === "runninghubWorkflowNode"
                        ? "RunningHub 工作流"
                      : "生成结果"}
              </div>
              <div style={{ color: "#546072", fontSize: 10, marginTop: 2, wordBreak: "break-all" }}>
                {selectedNode.id}
              </div>
            </div>
            <Button
              aria-label="定位到选中节点"
              size="small"
              type="text"
              icon={<AimOutlined />}
              onClick={() => {
                const w = selectedNode.type === "assetNode" ? ASSET_W : NODE_W;
                const h = selectedNode.type === "assetNode" ? ASSET_H : NODE_H;
                setCenter(selectedNode.position.x + w / 2, selectedNode.position.y + h / 2, {
                  zoom: 1.15,
                  duration: 350,
                });
              }}
            />
          </div>

          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8, marginBottom: 12 }}>
            <div>
              <div style={{ color: "#546072", fontSize: 10, marginBottom: 4 }}>X</div>
              <Input size="small" value={Math.round(selectedNode.position.x)} readOnly />
            </div>
            <div>
              <div style={{ color: "#546072", fontSize: 10, marginBottom: 4 }}>Y</div>
              <Input size="small" value={Math.round(selectedNode.position.y)} readOnly />
            </div>
          </div>

          {selectedNode.type === "storyboardNode" && (
            <Space direction="vertical" size={10} style={{ width: "100%" }}>
              <div>
                <div style={{ color: "#93a0b2", fontSize: 11, marginBottom: 4 }}>场景</div>
                <Input
                  size="small"
                  value={selectedData.scene || ""}
                  onChange={(e) => updateNodeData(selectedNode.id, { scene: e.target.value })}
                />
              </div>
              <div>
                <div style={{ color: "#93a0b2", fontSize: 11, marginBottom: 4 }}>时长（秒）</div>
                <Input
                  size="small"
                  type="number"
                  value={selectedData.duration ?? 0}
                  onChange={(e) => updateNodeData(selectedNode.id, { duration: Number(e.target.value || 0) })}
                />
              </div>
              <div>
                <div style={{ color: "#93a0b2", fontSize: 11, marginBottom: 4 }}>视频提示词</div>
                <ExpandableTextArea
                  value={selectedStoryboardPrompt}
                  autoSize={{ minRows: 6, maxRows: 12 }}
                  expandTitle="放大编辑构图提示词"
                  onChange={(e) => {
                    setInspectorPromptDraft(e.target.value);
                    // Debounce sync to node data (avoids per-keystroke full state update)
                    if (inspectorDebounceRef.current) clearTimeout(inspectorDebounceRef.current);
                    inspectorDebounceRef.current = setTimeout(() => {
                      updateNodeData(selectedNode!.id, { preview: e.target.value, prompt: e.target.value, promptUserEdited: true });
                    }, 300);
                  }}
                  onCommit={(value) => {
                    if (inspectorDebounceRef.current) clearTimeout(inspectorDebounceRef.current);
                    setInspectorPromptDraft(value);
                    updateNodeData(selectedNode.id, { preview: value, prompt: value, promptUserEdited: true });
                  }}
                />
              </div>
              <div style={{ color: "#546072", fontSize: 11 }}>
                上游参考图：{selectedImages.length} 张
              </div>
            </Space>
          )}

          {selectedNode.type === "assetNode" && (
            <Space direction="vertical" size={10} style={{ width: "100%" }}>
              <div>
                <div style={{ color: "#93a0b2", fontSize: 11, marginBottom: 4 }}>名称</div>
                <Input
                  size="small"
                  value={selectedData.name || ""}
                  onChange={(e) => updateNodeData(selectedNode.id, { name: e.target.value })}
                />
              </div>
              <div>
                <div style={{ color: "#93a0b2", fontSize: 11, marginBottom: 4 }}>类型</div>
                <Select
                  size="small"
                  value={selectedData.kind || "other"}
                  style={{ width: "100%" }}
                  onChange={(kind) => {
                    updateNodeData(selectedNode.id, { kind });
                    if (kind === "sound") {
                      const nextEdges = edges.filter((edge) => {
                        if (edge.source !== selectedNode.id) return true;
                        const target = nodes.find((node) => node.id === edge.target);
                        return target?.type === "videoNode";
                      });
                      if (nextEdges.length !== edges.length) {
                        setEdges(nextEdges);
                        onLayoutChange(nodes, nextEdges);
                        if (pid) debouncedSave(pid, nodes, nextEdges, saveTimerRef);
                        message.info("声音资产只保留到视频节点的连线");
                      }
                    }
                  }}
                  options={[
                    { value: "character", label: "角色" },
                    { value: "location", label: "场景" },
                    { value: "prop", label: "道具" },
                    { value: "vehicle", label: "载具" },
                    { value: "sound", label: "声音" },
                    { value: "other", label: "素材" },
                  ]}
                />
              </div>
              <div>
                <div style={{ color: "#93a0b2", fontSize: 11, marginBottom: 4 }}>图片 URL</div>
                <ExpandableTextArea
                  value={selectedData.imageUrl || ""}
                  autoSize={{ minRows: 2, maxRows: 4 }}
                  expandTitle="放大编辑图片 URL"
                  onChange={(e) => updateNodeData(selectedNode.id, { imageUrl: e.target.value })}
                />
              </div>
            </Space>
          )}

          {selectedNode.type === "textAnnotationNode" && (
            <div>
              <div style={{ color: "#93a0b2", fontSize: 11, marginBottom: 4 }}>批注内容</div>
              <ExpandableTextArea
                value={selectedData.text || ""}
                autoSize={{ minRows: 8, maxRows: 16 }}
                expandTitle="放大编辑批注内容"
                onChange={(e) => updateNodeData(selectedNode.id, { text: e.target.value })}
              />
            </div>
          )}

          {selectedNode.type === "videoNode" && (
            <Space direction="vertical" size={10} style={{ width: "100%" }}>
              <div>
                <div style={{ color: "#93a0b2", fontSize: 11, marginBottom: 4 }}>场景</div>
                <Input
                  size="small"
                  value={selectedData.scene || ""}
                  onChange={(e) => updateNodeData(selectedNode.id, { scene: e.target.value })}
                />
              </div>
              <div>
                <div style={{ color: "#93a0b2", fontSize: 11, marginBottom: 4 }}>时长（秒）</div>
                <Input
                  size="small"
                  type="number"
                  min={3}
                  max={15}
                  value={selectedData.duration || frames.find((f) => f.segmentId === selectedData.segmentId)?.duration || 5}
                  onChange={(e) => updateNodeData(selectedNode.id, { duration: Number(e.target.value || 5) })}
                />
              </div>
              <div>
                <div style={{ color: "#93a0b2", fontSize: 11, marginBottom: 4 }}>视频提示词</div>
                <ExpandableTextArea
                  value={selectedData.prompt || ""}
                  autoSize={{ minRows: 6, maxRows: 12 }}
                  expandTitle="放大编辑视频提示词"
                  onChange={(e) => updateNodeData(selectedNode.id, { prompt: e.target.value })}
                />
              </div>
              <div style={{ color: selectedMedia.length ? "#86d6a8" : "#d8a36f", fontSize: 11 }}>
                {selectedMedia.length
                  ? `上游参考素材：${selectedMedia.filter((item) => item.mediaType === "image").length} 图 · ${selectedMedia.length === 1 && selectedMedia[0].mediaType === "image" ? "图生视频" : `${selectedMedia.length} 个参考`}`
                  : "上游参考素材：0 个 · 将按文生视频"}
              </div>
              {selectedData.startFrameNodeId && (
                <div style={{ color: "#718096", fontSize: 10 }}>
                  首帧来源：{selectedMedia.find((item) => item.nodeId === selectedData.startFrameNodeId)?.name || "已断开，请重新连接"}
                </div>
              )}
              <div>
                <div style={{ color: "#93a0b2", fontSize: 11, marginBottom: 4 }}>视频 URL</div>
                <ExpandableTextArea
                  value={selectedData.videoUrl || ""}
                  autoSize={{ minRows: 2, maxRows: 4 }}
                  expandTitle="放大编辑视频 URL"
                  onChange={(e) => updateNodeData(selectedNode.id, { videoUrl: e.target.value })}
                />
              </div>
            </Space>
          )}

          {selectedNode.type === "exportImageNode" && (
            <Space direction="vertical" size={8} style={{ width: "100%" }}>
              <div style={{ color: "#93a0b2", fontSize: 11 }}>来源节点</div>
              <Input size="small" value={selectedData.sourceNodeId || ""} readOnly />
              <div style={{ color: "#93a0b2", fontSize: 11 }}>图片 URL</div>
              <ExpandableTextArea value={selectedData.imageUrl || ""} autoSize={{ minRows: 2, maxRows: 4 }} readOnly expandTitle="放大查看图片 URL" />
            </Space>
          )}
        </div>
      )}

      {/* 操作按钮固定在抽屉底部，长提示词滚动时仍随时可点。 */}
      {selectedNode && !panMode && (selectedNode.type === "storyboardNode" || selectedNode.type === "videoNode") && (
        <div style={{
          position: "absolute", right: 28, bottom: 84, width: 296, zIndex: 12,
          padding: "10px 0 0", background: "rgba(15,19,25,0.98)",
          borderTop: "1px solid rgba(30,41,59,0.72)",
        }}>
          {selectedNode.type === "storyboardNode" ? (
            <Button
              type="primary" block icon={<PictureOutlined />}
              loading={renderingJobs.has(selectedNode.id)}
              onClick={() => onRender(selectedNode.id, selectedStoryboardPrompt)}
            >
              {selectedData.imageUrl ? "重新生成构图" : "生成构图"}
            </Button>
          ) : (
            <Button
              type="primary" block icon={<VideoCameraOutlined />}
              loading={renderingJobs.has(selectedNode.id)}
              onClick={() => onGenerateVideo(selectedNode.id, selectedData.prompt || "")}
            >
              {selectedData.videoUrl ? "重新生成视频" : "生成视频"}
            </Button>
          )}
        </div>
      )}

      {/* ── Left floating node palette ── */}
      <div
        className="canvas-node-palette"
        style={{
          position: "absolute",
          top: 96,
          left: 12,
          zIndex: 20,
          display: "flex",
          flexDirection: "column",
          gap: 4,
          background: "rgba(15,19,25,0.92)",
          backdropFilter: "blur(16px)",
          WebkitBackdropFilter: "blur(16px)",
          border: "1px solid rgba(30,41,59,0.7)",
          borderRadius: 10,
          padding: "4px",
          boxShadow: "0 4px 20px rgba(0,0,0,0.5)",
        }}
      >
        <div style={{ fontSize: 9, color: "#475569", textAlign: "center", padding: "2px 0", fontWeight: 600, letterSpacing: "0.05em" }}>
          新建节点
        </div>

        {/* ── Storyboard / AI Image ── */}
        <Tooltip title="AI 生成构图 (分镜节点)" placement="right">
          <button
            aria-label="新建分镜构图节点"
            onClick={() => addNodeAtViewportCenter("storyboard")}
            style={{
              width: 36, height: 36, borderRadius: 8, border: "none",
              background: "rgba(197,249,85,0.10)", color: "#c5f955",
              cursor: "pointer", display: "flex", alignItems: "center",
              justifyContent: "center", fontSize: 16, transition: "all 0.15s",
            }}
            onMouseEnter={(e) => (e.currentTarget.style.background = "rgba(112,167,255,0.18)")}
            onMouseLeave={(e) => (e.currentTarget.style.background = "rgba(112,167,255,0.08)")}
          >
            <PictureOutlined />
          </button>
        </Tooltip>

        {/* ── Reference Image ── */}
        <Tooltip title="添加参考图片" placement="right">
          <button
            aria-label="添加参考图片节点"
            onClick={() => addNodeAtViewportCenter("asset")}
            style={{
              width: 36, height: 36, borderRadius: 8, border: "none",
              background: "rgba(74,222,128,0.08)", color: "#4ade80",
              cursor: "pointer", display: "flex", alignItems: "center",
              justifyContent: "center", fontSize: 16, transition: "all 0.15s",
            }}
            onMouseEnter={(e) => (e.currentTarget.style.background = "rgba(74,222,128,0.18)")}
            onMouseLeave={(e) => (e.currentTarget.style.background = "rgba(74,222,128,0.08)")}
          >
            <FileImageOutlined />
          </button>
        </Tooltip>

        {/* ── Video ── */}
        <Tooltip title="添加视频节点" placement="right">
          <button
            aria-label="添加视频节点"
            onClick={() => addNodeAtViewportCenter("video")}
            style={{
              width: 36, height: 36, borderRadius: 8, border: "none",
              background: "rgba(167,139,250,0.08)", color: "#a78bfa",
              cursor: "pointer", display: "flex", alignItems: "center",
              justifyContent: "center", fontSize: 16, transition: "all 0.15s",
            }}
            onMouseEnter={(e) => (e.currentTarget.style.background = "rgba(167,139,250,0.18)")}
            onMouseLeave={(e) => (e.currentTarget.style.background = "rgba(167,139,250,0.08)")}
          >
            <VideoCameraOutlined />
          </button>
        </Tooltip>

        <Tooltip title="添加 RunningHub 工作流节点" placement="right">
          <button
            aria-label="添加 RunningHub 工作流节点"
            onClick={() => addNodeAtViewportCenter("runninghubWorkflow")}
            style={{
              width: 36, height: 36, borderRadius: 8, border: "none",
              background: "rgba(34,211,238,0.08)", color: "#22d3ee",
              cursor: "pointer", display: "flex", alignItems: "center",
              justifyContent: "center", fontSize: 16, transition: "all 0.15s",
            }}
            onMouseEnter={(e) => (e.currentTarget.style.background = "rgba(34,211,238,0.18)")}
            onMouseLeave={(e) => (e.currentTarget.style.background = "rgba(34,211,238,0.08)")}
          >
            <ApiOutlined />
          </button>
        </Tooltip>

        {/* ── Text Annotation ── */}
        <Tooltip title="添加文字批注" placement="right">
          <button
            aria-label="添加文字批注节点"
            onClick={() => addNodeAtViewportCenter("text")}
            style={{
              width: 36, height: 36, borderRadius: 8, border: "none",
              background: "rgba(244,165,77,0.08)", color: "#f4a54d",
              cursor: "pointer", display: "flex", alignItems: "center",
              justifyContent: "center", fontSize: 16, transition: "all 0.15s",
            }}
            onMouseEnter={(e) => (e.currentTarget.style.background = "rgba(244,165,77,0.18)")}
            onMouseLeave={(e) => (e.currentTarget.style.background = "rgba(244,165,77,0.08)")}
          >
            <FormOutlined />
          </button>
        </Tooltip>

      </div>

      {/* Selection dock: canvas-level actions stay consistent across node
          types, while generation-specific controls remain inside their nodes. */}
      {selectedNode && !isLocked && (
        <div
          className="canvas-selection-dock"
          role="toolbar"
          aria-label={`${selectedNodeLabel}操作`}
        >
          <span className="canvas-selection-dock-label">{selectedNodeLabel}</span>
          <Tooltip title="仅显示相关连线">
            <button aria-label="仅显示相关连线" onClick={() => setEdgeVisibility("related")}><EyeOutlined /></button>
          </Tooltip>
          <Tooltip title="定位到此节点">
            <button aria-label="定位到此节点" onClick={() => fitView({ padding: 0.3, duration: 320, nodes: [selectedNode] })}><AimOutlined /></button>
          </Tooltip>
          <Tooltip title="复制节点 Ctrl+C">
            <button aria-label="复制节点" onClick={handleCopy}><CopyOutlined /></button>
          </Tooltip>
          <Tooltip title="原地克隆">
            <button aria-label="原地克隆节点" onClick={() => { handleCopy(); window.setTimeout(handlePaste, 0); }}><ScissorOutlined /></button>
          </Tooltip>
          <Tooltip title="删除节点 Del">
            <button className="canvas-selection-dock-danger" aria-label="删除节点" onClick={deleteSelectedElements}><DeleteOutlined /></button>
          </Tooltip>
        </div>
      )}

      {/* ── Floating toolbar (bottom-center) ── */}
      <div
        style={{
          position: "absolute",
          bottom: 16,
          left: "50%",
          transform: "translateX(-50%)",
          zIndex: 10,
          display: "flex",
          alignItems: "center",
          gap: 4,
          background: "rgba(15,19,25,0.92)",
          backdropFilter: "blur(16px)",
          WebkitBackdropFilter: "blur(16px)",
          border: "1px solid rgba(30,41,59,0.8)",
          borderRadius: 10,
          padding: "4px 6px",
          boxShadow: "0 4px 20px rgba(0,0,0,0.5)",
        }}
      >
        {/* Undo */}
        <Tooltip title="撤销 Ctrl+Z">
          <button
            aria-label="撤销"
            onClick={onUndo}
            disabled={!canUndo}
            style={{
              width: 30,
              height: 30,
              borderRadius: 6,
              border: "none",
              background: canUndo ? "rgba(112,167,255,0.1)" : "transparent",
              color: canUndo ? "#70a7ff" : "#3a4557",
              cursor: canUndo ? "pointer" : "default",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              fontSize: 14,
              transition: "all 0.15s",
            }}
          >
            <UndoOutlined />
          </button>
        </Tooltip>

        {/* Redo */}
        <Tooltip title="重做 Ctrl+Y / Ctrl+Shift+Z">
          <button
            aria-label="重做"
            onClick={onRedo}
            disabled={!canRedo}
            style={{
              width: 30,
              height: 30,
              borderRadius: 6,
              border: "none",
              background: canRedo ? "rgba(112,167,255,0.1)" : "transparent",
              color: canRedo ? "#70a7ff" : "#3a4557",
              cursor: canRedo ? "pointer" : "default",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              fontSize: 14,
              transition: "all 0.15s",
            }}
          >
            <RedoOutlined />
          </button>
        </Tooltip>

        {/* Separator */}
        <div style={{ width: 1, height: 18, background: "#1e293b", margin: "0 2px" }} />

        {/* Zoom out */}
        <Tooltip title="缩小">
          <button
            aria-label="缩小画布"
            onClick={() => zoomOut({ duration: 150 })}
            style={{
              width: 30,
              height: 30,
              borderRadius: 6,
              border: "none",
              background: "transparent",
              color: "#93a0b2",
              cursor: "pointer",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              fontSize: 14,
              transition: "all 0.15s",
            }}
          >
            <ZoomOutOutlined />
          </button>
        </Tooltip>

        {/* 当前缩放仅作状态显示；适应画布由右侧展开图标负责，避免重复操作。 */}
        <span
          title="当前缩放"
          style={{
            minWidth: 42,
            height: 30,
            borderRadius: 6,
            background: "rgba(30,41,59,0.5)",
            color: "#93a0b2",
            fontSize: 11,
            fontFamily: "monospace",
            fontWeight: 600,
            padding: "0 6px",
            display: "inline-flex",
            alignItems: "center",
            justifyContent: "center",
          }}
        >
          {zoomLevel}%
        </span>

        {/* Zoom in */}
        <Tooltip title="放大">
          <button
            aria-label="放大画布"
            onClick={() => zoomIn({ duration: 150 })}
            style={{
              width: 30,
              height: 30,
              borderRadius: 6,
              border: "none",
              background: "transparent",
              color: "#93a0b2",
              cursor: "pointer",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              fontSize: 14,
              transition: "all 0.15s",
            }}
          >
            <ZoomInOutlined />
          </button>
        </Tooltip>

        {/* Separator */}
        <div style={{ width: 1, height: 18, background: "#1e293b", margin: "0 2px" }} />

        {/* Fit view */}
        <Tooltip title="适应画布 Ctrl+0">
          <button
            aria-label="适应全部画布"
            onClick={() => fitView({ padding: 0.15, duration: 400 })}
            style={{
              width: 30,
              height: 30,
              borderRadius: 6,
              border: "none",
              background: "transparent",
              color: "#93a0b2",
              cursor: "pointer",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              fontSize: 14,
              transition: "all 0.15s",
            }}
          >
            <ExpandOutlined />
          </button>
        </Tooltip>

        {/* Fit selected */}
        <Tooltip title="适应选中 2">
          <button
            aria-label="适应选中节点"
            onClick={() => {
              const selected = nodes.filter((n) => n.selected);
              if (selected.length > 0) fitView({ padding: 0.25, duration: 400, nodes: selected });
              else message.info("请先选中一个或多个节点");
            }}
            style={{
              width: 30,
              height: 30,
              borderRadius: 6,
              border: "none",
              background: "transparent",
              color: "#93a0b2",
              cursor: "pointer",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              fontSize: 14,
              transition: "all 0.15s",
            }}
          >
            <AimOutlined />
          </button>
        </Tooltip>

        {/* Edge focus: reduces visual noise without touching stored edges. */}
        <Tooltip title={edgeVisibility === "related" ? "显示全部连线" : "仅显示选中节点相关连线"}>
          <button
            aria-label={edgeVisibility === "related" ? "显示全部连线" : "仅显示相关连线"}
            onClick={() => {
              if (edgeVisibility === "all" && !nodes.some((node) => node.selected)) {
                message.info("请先选中节点，再查看相关连线");
                return;
              }
              setEdgeVisibility((mode) => mode === "all" ? "related" : "all");
            }}
            style={{
              width: 30, height: 30, borderRadius: 6, border: "none",
              background: edgeVisibility === "related" ? "rgba(112,167,255,0.14)" : "transparent",
              color: edgeVisibility === "related" ? "#93c5fd" : "#93a0b2", cursor: "pointer",
              display: "flex", alignItems: "center", justifyContent: "center", fontSize: 14, transition: "all 0.15s",
            }}
          >
            <EyeOutlined />
          </button>
        </Tooltip>

        {/* Separator */}
        <div style={{ width: 1, height: 18, background: "#1e293b", margin: "0 2px" }} />

        {/* Auto arrange */}
        <Tooltip title="按生产列整理节点">
          <button
            aria-label="按生产列整理节点"
            onClick={handleAutoArrange}
            style={{
              width: 30, height: 30, borderRadius: 6, border: "none",
              background: "transparent", color: "#93a0b2", cursor: "pointer",
              display: "flex", alignItems: "center", justifyContent: "center",
              fontSize: 13, transition: "all 0.15s",
            }}
          >
            <FileImageOutlined />
          </button>
        </Tooltip>

        {/* Separator */}
        <div style={{ width: 1, height: 18, background: "#1e293b", margin: "0 2px" }} />

        {/* Copy */}
        <Tooltip title="复制选中 Ctrl+C">
          <button
            aria-label="复制选中节点"
            onClick={handleCopy}
            style={{
              width: 30, height: 30, borderRadius: 6, border: "none",
              background: "transparent", color: "#93a0b2", cursor: "pointer",
              display: "flex", alignItems: "center", justifyContent: "center",
              fontSize: 13, transition: "all 0.15s",
            }}
          >
            <CopyOutlined />
          </button>
        </Tooltip>

        {/* Paste */}
        <Tooltip title={`粘贴 (${clipboardCount || 0}) Ctrl+V`}>
          <button
            aria-label="粘贴节点"
            onClick={handlePaste}
            disabled={clipboardCount === 0}
            style={{
              width: 30, height: 30, borderRadius: 6, border: "none",
              background: clipboardCount > 0 ? "rgba(112,167,255,0.08)" : "transparent",
              color: clipboardCount > 0 ? "#70a7ff" : "#3a4557",
              cursor: clipboardCount > 0 ? "pointer" : "default",
              display: "flex", alignItems: "center", justifyContent: "center",
              fontSize: 13, transition: "all 0.15s",
            }}
          >
            <ScissorOutlined />
          </button>
        </Tooltip>

        {/* Delete selected */}
        <Tooltip title="删除选中 Del">
          <button
            aria-label="删除选中节点"
            onClick={deleteSelectedElements}
            style={{
              width: 30, height: 30, borderRadius: 6, border: "none",
              background: "transparent", color: "#93a0b2", cursor: "pointer",
              display: "flex", alignItems: "center", justifyContent: "center",
              fontSize: 13, transition: "all 0.15s",
            }}
          >
            <DeleteOutlined />
          </button>
        </Tooltip>

        {/* Separator */}
        <div style={{ width: 1, height: 18, background: "#1e293b", margin: "0 2px" }} />

        {/* Pan / Select mode */}
        <Tooltip title={panMode ? "切回选择编辑 H" : "手形平移 H"}>
          <button
            aria-label={panMode ? "切回选择编辑" : "切换手形平移"}
            onClick={() => setPanMode((v) => !v)}
            style={{
              width: 30, height: 30, borderRadius: 6, border: "none",
              background: panMode ? "rgba(112,167,255,0.12)" : "transparent",
              color: panMode ? "#70a7ff" : "#93a0b2", cursor: "pointer",
              display: "flex", alignItems: "center", justifyContent: "center",
              fontSize: 13, transition: "all 0.15s",
            }}
          >
            <DragOutlined />
          </button>
        </Tooltip>

        {/* Lock / Unlock */}
        <Tooltip title={isLocked ? "解锁画布" : "锁定画布"}>
          <button
            aria-label={isLocked ? "解锁画布" : "锁定画布"}
            onClick={() => {
              setIsLocked(!isLocked);
              message.info(isLocked ? "画布已解锁" : "画布已锁定");
            }}
            style={{
              width: 30, height: 30, borderRadius: 6, border: "none",
              background: isLocked ? "rgba(244,135,113,0.12)" : "transparent",
              color: isLocked ? "#f48771" : "#93a0b2", cursor: "pointer",
              display: "flex", alignItems: "center", justifyContent: "center",
              fontSize: 13, transition: "all 0.15s",
            }}
          >
            {isLocked ? <LockOutlined /> : <UnlockOutlined />}
          </button>
        </Tooltip>

        <div style={{ width: 1, height: 18, background: "#1e293b", margin: "0 2px" }} />

        <Tooltip title="批量生成所有未渲染的构图图">
          <button
            onClick={onBatchRender}
            disabled={batchRendering}
            style={{
              height: 28,
              borderRadius: 6,
              border: "1px solid rgba(74,222,128,0.32)",
              background: batchRendering ? "rgba(74,222,128,0.12)" : "rgba(74,222,128,0.06)",
              color: batchRendering ? "#4ade80" : "#6ee7a0",
              cursor: batchRendering ? "default" : "pointer",
              display: "flex",
              alignItems: "center",
              fontSize: 11,
              fontWeight: 600,
              padding: "0 8px",
              whiteSpace: "nowrap",
            }}
          >
            {batchRendering ? `${batchDone}/${batchTotal}` : "批量构图"}
          </button>
        </Tooltip>

        <Tooltip title="批量生成可用视频，会先提示额度消耗">
          <button
            onClick={onBatchVideoRender}
            disabled={batchVideoRendering}
            style={{
              height: 28,
              borderRadius: 6,
              border: "1px solid rgba(167,139,250,0.35)",
              background: batchVideoRendering ? "rgba(167,139,250,0.12)" : "rgba(167,139,250,0.06)",
              color: batchVideoRendering ? "#a78bfa" : "#c4b5fd",
              cursor: batchVideoRendering ? "default" : "pointer",
              display: "flex",
              alignItems: "center",
              fontSize: 11,
              fontWeight: 600,
              padding: "0 8px",
              whiteSpace: "nowrap",
            }}
          >
            {batchVideoRendering ? `${batchVideoDone}/${batchVideoTotal}` : "批量视频"}
          </button>
        </Tooltip>

        <Tooltip title={videoPlaylist.length ? `按剧本顺序连续观看 ${videoPlaylist.length} 个已完成视频` : "暂无已完成的视频可连续观看"}>
          <button
            onClick={() => {
              if (!videoPlaylist.length) {
                message.info("暂无已完成的视频可连续观看");
                return;
              }
              setPlaylistIndex(0);
              setPlaylistOpen(true);
            }}
            style={{
              height: 28,
              borderRadius: 6,
              border: "1px solid rgba(96,165,250,0.38)",
              background: videoPlaylist.length ? "rgba(96,165,250,0.10)" : "transparent",
              color: videoPlaylist.length ? "#93c5fd" : "#3a4557",
              cursor: "pointer",
              display: "flex",
              alignItems: "center",
              fontSize: 11,
              fontWeight: 600,
              padding: "0 8px",
              whiteSpace: "nowrap",
            }}
          >
            <PlayCircleOutlined style={{ marginRight: 4 }} /> 连续观看
          </button>
        </Tooltip>

        {/* History indicator */}
        <div
          style={{
            fontSize: 10,
            color: "#3a4557",
            padding: "0 4px",
            fontFamily: "monospace",
          }}
        >
          {history.length > 0 ? `${historyIndex + 1}/${history.length}` : ""}
        </div>
      </div>

      <Modal
        open={playlistOpen}
        onCancel={() => setPlaylistOpen(false)}
        footer={null}
        width="min(980px, 96vw)"
        destroyOnClose
        title={<Space wrap size={8}><PlayCircleOutlined style={{ color: "#93c5fd" }} /><span>连续观看</span><span style={{ color: "#7b8797", fontSize: 12, fontWeight: 400 }}>按剧本镜头顺序播放，自动跳过未完成视频</span></Space>}
        styles={{ body: { paddingTop: 12 } }}
      >
        {currentPlaylistItem ? (
          <div className="canvas-playlist-layout">
            <div>
              <div style={{ borderRadius: 10, overflow: "hidden", background: "#050712", border: "1px solid #27344a" }}>
                <video key={currentPlaylistItem.id} ref={playlistVideoRef} src={currentPlaylistItem.url} controls autoPlay playsInline style={{ width: "100%", maxHeight: "68vh", display: "block", background: "#050712" }} onEnded={() => { if (playlistIndex < videoPlaylist.length - 1) selectPlaylistItem(playlistIndex + 1); }} />
              </div>
              <div className="canvas-playlist-footer">
                <div style={{ minWidth: 0 }}>
                  <div style={{ color: "#e2e8f0", fontWeight: 600 }}>{currentPlaylistItem.segmentId} · {currentPlaylistItem.scene || "未命名镜头"}</div>
                  <div style={{ color: "#7b8797", fontSize: 12, marginTop: 3 }}>第 {playlistIndex + 1} / {videoPlaylist.length} 个已完成视频{currentPlaylistItem.duration ? ` · ${currentPlaylistItem.duration} 秒` : ""}</div>
                </div>
                <Space size={6}>
                  <Button size="small" icon={<StepBackwardOutlined />} disabled={playlistIndex === 0} onClick={() => selectPlaylistItem(playlistIndex - 1)}>上一个</Button>
                  <Button size="small" type="primary" icon={<StepForwardOutlined />} disabled={playlistIndex >= videoPlaylist.length - 1} onClick={() => selectPlaylistItem(playlistIndex + 1)}>下一个</Button>
                </Space>
              </div>
            </div>
            <div className="canvas-playlist-items">
              {videoPlaylist.map((item, index) => {
                const active = index === playlistIndex;
                return <button key={item.id} onClick={() => selectPlaylistItem(index)} style={{ width: "100%", textAlign: "left", borderRadius: 8, padding: "9px 10px", marginBottom: 6, cursor: "pointer", border: active ? "1px solid #60a5fa" : "1px solid #27344a", background: active ? "rgba(59,130,246,0.16)" : "rgba(15,23,42,0.58)", color: "#dbeafe" }}><div style={{ fontSize: 12, fontWeight: 700 }}>{String(index + 1).padStart(2, "0")} · {item.segmentId}</div><div style={{ fontSize: 11, color: "#94a3b8", marginTop: 3, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{item.scene || "未命名镜头"}</div></button>;
              })}
            </div>
          </div>
        ) : <Empty description="暂无已完成的视频可连续观看" />}
      </Modal>

      {/* ── Fullscreen image viewer ── */}
      {viewerOpen && (
        <ImageViewer
          images={viewerImages}
          initialIndex={viewerIndex}
          onClose={() => setViewerOpen(false)}
        />
      )}

      {/* ── Context menu ── */}
      {ctxMenu && (
        <>
          <div
            style={{ position: "fixed", inset: 0, zIndex: 999 }}
            onClick={closeCtxMenu}
            onContextMenu={(e) => {
              e.preventDefault();
              closeCtxMenu();
            }}
          />
          <Dropdown
            menu={{ items: ctxMenuItems }}
            open
            onOpenChange={(open) => {
              if (!open) closeCtxMenu();
            }}
          >
            <div
              style={{
                position: "fixed",
                left: ctxMenu.x,
                top: ctxMenu.y,
                width: 1,
                height: 1,
                zIndex: 1000,
              }}
            />
          </Dropdown>
        </>
      )}

      {/* ── Insert-node popover (double-click empty canvas) ── */}
      {/* ── Insert-node popover (double-click empty canvas) ── */}
      {insertMenu && (
        <InsertMenuPopover
          x={insertMenu.x}
          y={insertMenu.y}
          flowX={insertMenu.flowX}
          flowY={insertMenu.flowY}
          pid={pid!}
          nodes={nodes}
          edges={edges}
          setNodes={setNodes}
          setEdges={setEdges}
          onLayoutChange={onLayoutChange}
          saveTimerRef={saveTimerRef}
          onClose={closeInsertMenu}
        />
      )}

      {/* ── Connect-menu popover (drag handle to empty canvas) ── */}
      {connectMenu && (
        <ConnectMenuPopover
          screenX={connectMenu.screenX}
          screenY={connectMenu.screenY}
          flowX={connectMenu.flowX}
          flowY={connectMenu.flowY}
          sourceNodeId={connectMenu.sourceNodeId}
          side={connectMenu.side}
          pid={pid!}
          nodes={nodes}
          edges={edges}
          setNodes={setNodes}
          setEdges={setEdges}
          onLayoutChange={onLayoutChange}
          saveTimerRef={saveTimerRef}
          onClose={closeConnectMenu}
        />
      )}

      {/* ── Pan mode hint ── */}
      {panMode && !isLocked && (
        <div
          style={{
            position: "absolute",
            top: 54,
            left: "50%",
            transform: "translateX(-50%)",
            zIndex: 9,
            background: "rgba(112,167,255,0.12)",
            color: "#9fc4ff",
            border: "1px solid rgba(112,167,255,0.24)",
            padding: "4px 12px",
            borderRadius: 6,
            fontSize: 11,
            fontWeight: 600,
            backdropFilter: "blur(8px)",
            pointerEvents: "none",
          }}
        >
          手形平移模式 · 按 H 切回编辑
        </div>
      )}

      {/* ── Lock overlay ── */}
      {isLocked && (
        <div
          style={{
            position: "absolute", inset: 0, zIndex: 5,
            border: "2px solid rgba(244,135,113,0.3)",
            borderRadius: 8, pointerEvents: "none",
          }}
        >
          <div style={{
            position: "absolute", top: 8, left: "50%", transform: "translateX(-50%)",
            background: "rgba(244,135,113,0.15)", color: "#f48771",
            padding: "3px 12px", borderRadius: 4, fontSize: 11, fontWeight: 600,
            backdropFilter: "blur(4px)",
          }}>
            🔒 画布已锁定
          </div>
        </div>
      )}

      {/* ── Keyboard shortcuts panel ── */}
      {shortcutsOpen && (
        <>
          <div
            style={{ position: "fixed", inset: 0, zIndex: 10000, background: "rgba(0,0,0,0.6)" }}
            onClick={() => setShortcutsOpen(false)}
          />
          <div
            style={{
              position: "fixed", top: "50%", left: "50%", transform: "translate(-50%, -50%)",
              zIndex: 10001, background: "rgba(15,19,25,0.97)", backdropFilter: "blur(24px)",
              border: "1px solid rgba(30,41,59,0.8)", borderRadius: 12,
              padding: "24px 28px", boxShadow: "0 16px 48px rgba(0,0,0,0.6)",
              width: "min(440px, calc(100vw - 24px))", maxHeight: "calc(100vh - 24px)", overflowY: "auto",
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
              <span style={{ color: "#ecf0f5", fontSize: 15, fontWeight: 700 }}>⌨️ 快捷键</span>
              <button
                onClick={() => setShortcutsOpen(false)}
                style={{ background: "none", border: "none", color: "#546072", cursor: "pointer", fontSize: 16 }}
              >
                ✕
              </button>
            </div>
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "3px 24px" }}>
              {[
                ["Ctrl+C", "复制选中节点"],
                ["Ctrl+V", "粘贴节点"],
                ["Ctrl+D", "原地克隆"],
                ["Ctrl+Z", "撤销"],
                ["Ctrl+Y / Ctrl+Shift+Z", "重做"],
                ["Ctrl+0", "适应全部画布"],
                ["1", "适应全部画布"],
                ["2", "适应选中节点"],
                ["H", "切换手形平移"],
                ["Delete / Backspace", "删除选中"],
                ["Alt + 拖拽节点", "克隆节点"],
                ["Shift + 拖拽", "框选多个节点"],
                ["中键拖拽", "平移画布"],
                ["滚轮", "缩放画布"],
                ["双击空白", "添加节点"],
                ["右键空白", "画布菜单"],
                ["右键连线", "删除连线"],
                ["拖入图片", "创建资源节点"],
                ["?", "显示/隐藏快捷键"],
              ].map(([key, desc]) => (
                <span key={key as string} style={{ display: "contents" }}>
                  <kbd style={{
                    fontSize: 11, fontWeight: 600, color: "#70a7ff",
                    background: "rgba(112,167,255,0.08)", border: "1px solid rgba(112,167,255,0.2)",
                    borderRadius: 4, padding: "2px 6px", fontFamily: "monospace", textAlign: "center",
                  }}>
                    {key}
                  </kbd>
                  <span style={{ fontSize: 12, color: "#93a0b2" }}>{desc as string}</span>
                </span>
              ))}
            </div>
          </div>
        </>
      )}
    </div>
  );
}

// ── Page component ────────────────────────────────────

const MAX_HISTORY = 30;

export default function StoryboardCanvasPage() {
  const { pid } = useParams<{ pid: string }>();
  const navigate = useNavigate();
  const [project, setProject] = useState<any>(null);
  const [promptInputStatus, setPromptInputStatus] = useState<PromptInputStatus | null>(null);
  const [frames, setFrames] = useState<FrameData[]>([]);
  const [loading, setLoading] = useState(true);
  const [renderingJobs, setRenderingJobs] = useState<Set<string>>(new Set());
  const [saving, setSaving] = useState(false);
  const [nodesVersion, setNodesVersion] = useState(0);
  const canvasJobPollersRef = useRef(new Map<string, { timer: ReturnType<typeof setTimeout> | null; waiters: Array<() => void>; running: boolean; pollOnce: () => Promise<boolean>; wake: () => void }>());

  const startCanvasJobPoll = useCallback((jobId: string, pollOnce: () => Promise<boolean>) => {
    const existing = canvasJobPollersRef.current.get(jobId);
    if (existing) return new Promise<void>((resolve) => existing.waiters.push(resolve));
    return new Promise<void>((resolve) => {
      const entry = { timer: null as ReturnType<typeof setTimeout> | null, waiters: [resolve], running: false, pollOnce, wake: () => {} };
      const run = async () => {
        if (entry.running) return;
        entry.running = true;
        let done = false;
        try { done = await entry.pollOnce(); } catch { done = false; }
        finally { entry.running = false; }
        if (done) {
          if (entry.timer) window.clearTimeout(entry.timer);
          canvasJobPollersRef.current.delete(jobId);
          entry.waiters.splice(0).forEach((waiter) => waiter());
          return;
        }
        entry.timer = window.setTimeout(run, document.hidden ? 12000 : 3000);
      };
      entry.wake = () => {
        if (entry.timer) window.clearTimeout(entry.timer);
        entry.timer = null;
        void run();
      };
      canvasJobPollersRef.current.set(jobId, entry);
      void run();
    });
  }, []);

  useEffect(() => {
    const onVisibility = () => {
      if (!document.hidden) canvasJobPollersRef.current.forEach((entry) => entry.wake());
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => document.removeEventListener("visibilitychange", onVisibility);
  }, []);

  useEffect(() => () => {
    canvasJobPollersRef.current.forEach((entry) => {
      if (entry.timer) window.clearTimeout(entry.timer);
      entry.waiters.splice(0).forEach((waiter) => waiter());
    });
    canvasJobPollersRef.current.clear();
  }, []);

  // Batch render state
  const [batchRendering, setBatchRendering] = useState(false);
  const [batchTotal, setBatchTotal] = useState(0);
  const [batchDone, setBatchDone] = useState(0);
  const [batchVideoRendering, setBatchVideoRendering] = useState(false);
  const [batchVideoTotal, setBatchVideoTotal] = useState(0);
  const [batchVideoDone, setBatchVideoDone] = useState(0);
  const mediaTaskStatus = useProjectTaskStatus(pid, ["render_storyboard", "render_video", "runninghub_workflow"]);
  const storyboardJobs = useMemo(
    () => mediaTaskStatus.jobs.filter((job) => job.kind === "render_storyboard"),
    [mediaTaskStatus.jobs],
  );
  const videoJobs = useMemo(
    () => mediaTaskStatus.jobs.filter((job) => job.kind === "render_video"),
    [mediaTaskStatus.jobs],
  );

  const [canvasNodes, setCanvasNodes] = useState<Node[]>([]);
  const [canvasEdges, setCanvasEdges] = useState<Edge[]>([]);
  const [savedViewport, setSavedViewport] = useState<CanvasViewport | undefined>();

  // ── Debounced save timer ref ──
  const saveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  // 画布正在拖动或缩放时，后台同步只能等待，绝不打断用户手势。
  const canvasInteractionRef = useRef(false);
  const setCanvasInteraction = useCallback((active: boolean) => {
    canvasInteractionRef.current = active;
  }, []);

  // ── Undo/redo history ──
  const [history, setHistory] = useState<HistoryEntry[]>([]);
  const [historyIndex, setHistoryIndex] = useState(-1);
  const historyRef = useRef({ history, historyIndex });
  historyRef.current = { history, historyIndex };

  const pushHistory = useCallback((nodes: Node[], edges: Edge[]) => {
    setHistory((prev) => {
      const idx = historyRef.current.historyIndex;
      // Truncate any "future" states if we're not at the end
      const base = idx < prev.length - 1 ? prev.slice(0, idx + 1) : prev;
      const entry = { nodes: JSON.parse(JSON.stringify(nodes)), edges: JSON.parse(JSON.stringify(edges)) };
      const next = [...base, entry].slice(-MAX_HISTORY);
      return next;
    });
    setHistoryIndex((prev) => {
      const idx = prev < historyRef.current.history.length - 1
        ? historyRef.current.history.slice(0, prev + 1).length
        : historyRef.current.history.length;
      return Math.min(idx, MAX_HISTORY - 1);
    });
  }, []);

  const handleUndo = useCallback(() => {
    const { history: h, historyIndex: idx } = historyRef.current;
    if (idx <= 0) return;
    const newIdx = idx - 1;
    const entry = h[newIdx];
    setCanvasNodes(entry.nodes);
    setCanvasEdges(entry.edges);
    setHistoryIndex(newIdx);
    setNodesVersion((v) => v + 1); // sync InnerCanvas
    if (pid) debouncedSave(pid, entry.nodes, entry.edges, saveTimerRef);
  }, [pid]);

  const handleRedo = useCallback(() => {
    const { history: h, historyIndex: idx } = historyRef.current;
    if (idx >= h.length - 1) return;
    const newIdx = idx + 1;
    const entry = h[newIdx];
    setCanvasNodes(entry.nodes);
    setCanvasEdges(entry.edges);
    setHistoryIndex(newIdx);
    setNodesVersion((v) => v + 1); // sync InnerCanvas
    if (pid) debouncedSave(pid, entry.nodes, entry.edges, saveTimerRef);
  }, [pid]);

  const canUndo = historyIndex > 0;
  const canRedo = historyIndex < history.length - 1;

  // ── Load data ──────────────────────────────────────

  const load = useCallback(async () => {
    if (!pid) return;
    setLoading(true);
    try {
      const [proj, epDoc, promptDoc, sbData, inputStatus] = await Promise.all([
        getProject(pid),
        getDocument(pid, "episode"),
        getDocument(pid, "prompts").catch(() => ({ data: { prompts: [] }, version: 0 })),
        getStoryboard(pid),
        getPromptInputStatus(pid).catch(() => null),
      ]);
      primeCanvasSaveVersion(pid, Number(sbData._version || 0));
      setProject(proj);
      setPromptInputStatus(inputStatus);
      const serverViewport = sbData.viewport && typeof sbData.viewport.zoom === "number"
        ? {
            x: Number(sbData.viewport.x || 0),
            y: Number(sbData.viewport.y || 0),
            zoom: Number(sbData.viewport.zoom || 1),
          }
        : undefined;
      // Prefer the current browser-session value: it is written immediately on
      // pan/zoom, while the server value is intentionally debounced. This makes
      // a quick page switch (or a refresh just after moving) return to exactly
      // the place the user was viewing.
      const loadedViewport = readCachedViewport(pid) || serverViewport;
      setSavedViewport(loadedViewport);
      if (loadedViewport) cacheViewport(pid, loadedViewport);

      const segments = epDoc.data?.segments || [];
      const prompts = promptDoc.data?.prompts || [];
      const deletedPromptIds = new Set<string>(promptDoc.data?.deleted_segment_ids || []);
      const pmap: Record<string, string> = {};
      for (const p of prompts) pmap[p.segment_id] = p.prompt;

      const savedNodeMap: Record<string, any> = {};
      if (sbData.nodes?.length) {
        for (const n of sbData.nodes) {
          savedNodeMap[n.id] = n;
        }
      }

      const frameList: FrameData[] = segments.map((seg: any, i: number) => ({
        segmentId: seg.segment_id,
        scene: seg.scene || "",
        duration: seg.duration || 0,
        preview: deletedPromptIds.has(seg.segment_id) ? "" : (pmap[seg.segment_id] || seg.director_description || ""),
        imageUrl: savedNodeMap[seg.segment_id]?.data?.imageUrl || "",
        status: savedNodeMap[seg.segment_id]?.data?.status || "none",
        versions: savedNodeMap[seg.segment_id]?.data?.versions,
        currentVersionId: savedNodeMap[seg.segment_id]?.data?.currentVersionId,
        approvedVersionId: savedNodeMap[seg.segment_id]?.data?.approvedVersionId,
        scriptText: seg.original_script_text || "",
        order: i,
      }));

      setFrames(frameList);

      // Build asset map: segment_id → AssetInfo[]
      const segAssets = new Map<string, AssetInfo[]>();
      const episodeAssets = epDoc.data?.assets || [];
      const episodeSegments = epDoc.data?.segments || [];
      const assetMap = new Map<string, any>();
      for (const a of episodeAssets) {
        assetMap.set(a.id, a);
      }
      for (const seg of episodeSegments) {
        const ids: string[] = seg.asset_ids || [];
        const infos: AssetInfo[] = [];
        for (const aid of ids) {
          const a = assetMap.get(aid);
          if (a) {
            infos.push({
              id: a.id,
              name: a.name || a.id,
              kind: a.type,  // 后端资产数据使用 type 字段
              imageUrl: a.path ? resolveUrl(a.path, pid) : undefined,
              characterAssetId: a.character_asset_id || "",
            });
          }
        }
        if (infos.length > 0) segAssets.set(seg.segment_id, infos);
      }
      // AI-generated legacy prompts only carry text.  Their source segment
      // already contains verified asset IDs, so migrate deterministically from
      // that relationship (never by parsing an @name string).
      const automaticPromptDocument = (segmentId: string, text: string, current?: unknown) => {
        if (current && typeof current === "object") return current;
        return createPromptDocument(text, (segAssets.get(segmentId) || []).map((asset) => ({
          assetId: asset.id,
          nodeId: `asset-${asset.id}`,
          label: asset.name,
          role: asset.kind,
          mediaType: asset.kind === "sound" ? "audio" : "image",
        })));
      };

      // Build nodes & edges
      const hasSavedPositions =
        sbData.nodes?.length > 0 &&
        sbData.nodes.some((n: any) => n.position?.x !== 0 || n.position?.y !== 0);

      let nodesToSet: Node[];
      let edgesToSet: Edge[];
      let removedNonDataFlowEdges = false;

      if (hasSavedPositions && sbData.nodes?.length) {
        const existingIds = new Set(sbData.nodes.map((n: any) => n.id));
        // Restore saved nodes, enriching segment nodes with assetChips + latest prompt
        const seenAssetIds = new Set<string>();
        const assetColumnX: Record<string, number> = { sound: 0, location: 230, character: 460, prop: 690, vehicle: 690, other: 690 };
        const assetColumnY: Record<string, number> = {};
        const nextAssetPos = (kind?: string) => {
          const key = ["sound", "location", "character", "prop", "vehicle"].includes(kind || "") ? (kind as string) : "other";
          const y = assetColumnY[key] ?? 0;
          assetColumnY[key] = y + ASSET_H + 36;
          return { x: assetColumnX[key] ?? 690, y };
        };
        nodesToSet = sbData.nodes.map((n: any) => {
          const nodeType = n.type || "storyboardNode";
          // Asset node
          if (nodeType === "assetNode") {
            const aid = n.data?.assetId || n.id.replace("asset-", "");
            if (seenAssetIds.has(aid)) return null; // 去重：同一资产被多分段引用时只保留一个节点
            seenAssetIds.add(aid);
            const latestAsset = assetMap.get(aid);
            return {
              id: n.id,
              type: "assetNode",
              position: n.position || { x: 0, y: 0 },
              draggable: true,
              data: {
                assetId: aid,
                name: latestAsset?.name || n.data?.name || "",
                kind: latestAsset?.type || n.data?.kind,
                imageUrl: latestAsset?.path ? resolveUrl(latestAsset.path, pid) : (n.data?.imageUrl || ""),
              },
            };
          }
          // Text annotation node
          if (nodeType === "textAnnotationNode") {
            return {
              id: n.id,
              type: "textAnnotationNode",
              position: n.position || { x: 0, y: 0 },
              draggable: true,
              data: {
                text: n.data?.text || "",
                _nodeId: n.data?._nodeId || n.id,
              },
            };
          }
          // Video node
          if (nodeType === "videoNode") {
            const matchedFrame = frameList.find((f) => f.segmentId === (n.data?.segmentId || n.id));
            return {
              id: n.id,
              type: "videoNode",
              position: n.position || { x: 0, y: 0 },
              draggable: true,
              data: {
                segmentId: n.data?.segmentId || n.id,
                scene: n.data?.scene || matchedFrame?.scene || "",
                duration: n.data?.duration || matchedFrame?.duration || 0,
                prompt: n.data?.prompt || matchedFrame?.preview || "",
                promptDocument: automaticPromptDocument(n.data?.segmentId || n.id, n.data?.prompt || matchedFrame?.preview || "", n.data?.promptDocument),
                videoUrl: n.data?.videoUrl || "",
                videoPosterUrl: n.data?.videoPosterUrl || "",
                status: n.data?.status || "none",
                renderJobId: n.data?.renderJobId || null,
                arkTaskId: n.data?.arkTaskId || "",
                versions: n.data?.versions,
                currentVersionId: n.data?.currentVersionId,
                approvedVersionId: n.data?.approvedVersionId,
                inputOutdated: n.data?.inputOutdated,
                inputChangeReasons: n.data?.inputChangeReasons,
                model: n.data?.model,
                resolution: n.data?.resolution,
                ratio: n.data?.ratio,
                startFrameNodeId: n.data?.startFrameNodeId,
                videoOperation: n.data?.videoOperation,
                generationError: n.data?.generationError,
                generateAudio: n.data?.generateAudio !== false,
              },
            };
          }
          if (nodeType === "runninghubWorkflowNode") {
            return {
              id: n.id,
              type: "runninghubWorkflowNode",
              position: n.position || { x: 0, y: 0 },
              draggable: true,
              data: {
                name: n.data?.name || "RunningHub 工作流",
                workflowMode: n.data?.workflowMode === "ai_app" ? "ai_app" : "workflow",
                resourceId: n.data?.resourceId || "",
                accessPassword: n.data?.accessPassword || "",
                prompt: n.data?.prompt || "",
                parameters: Array.isArray(n.data?.parameters) ? n.data.parameters : [],
                parameterCatalog: Array.isArray(n.data?.parameterCatalog) ? n.data.parameterCatalog : [],
                workflowSourceName: n.data?.workflowSourceName || "",
                outputs: Array.isArray(n.data?.outputs) ? n.data.outputs : [],
                primaryUrl: n.data?.primaryUrl || "",
                primaryMediaType: n.data?.primaryMediaType || "file",
                status: n.data?.status || "none",
                renderJobId: n.data?.renderJobId || null,
                runningHubTaskId: n.data?.runningHubTaskId || "",
                generationError: n.data?.generationError || "",
              },
            };
          }
          // exportImageNode
          if (nodeType === "exportImageNode") {
            return {
              id: n.id, type: "exportImageNode", position: n.position || { x: 0, y: 0 },
              draggable: true,
              data: {
                sourceNodeId: n.data?.sourceNodeId || "",
                sourcePrompt: n.data?.sourcePrompt || "",
                model: n.data?.model || "",
                imageUrl: n.data?.imageUrl || "",
                status: n.data?.status || "none",
              },
            };
          }
          // Storyboard node (default)
          const sid = n.data?.segmentId || n.id;
          const imagePool: string[] = n.data?.imagePool || [];
          const rawPreview = n.data?.preview || n.data?.prompt || "";
          const resolvedPreview = resolveRefs(rawPreview, imagePool);
          return {
            id: n.id,
            type: nodeType,
            position: n.position || { x: 0, y: 0 },
            draggable: true,
            data: {
              segmentId: sid,
              scene: n.data?.scene || "",
              duration: n.data?.duration || 0,
              preview: resolvedPreview || pmap[sid] || "",
              prompt: resolvedPreview || pmap[sid] || "",
              promptDocument: automaticPromptDocument(sid, resolvedPreview || pmap[sid] || "", n.data?.promptDocument),
              promptUserEdited: Boolean(n.data?.promptUserEdited),
              imageUrl: n.data?.imageUrl || "",
              status: n.data?.status || "none",
              renderJobId: n.data?.renderJobId,
              imagePool,
              versions: n.data?.versions,
              currentVersionId: n.data?.currentVersionId,
              approvedVersionId: n.data?.approvedVersionId,
              assetChips: (segAssets.get(sid) || []).map((a) => ({
                id: a.id, name: a.name, kind: a.kind,
              })),
              name: n.data?.name,
              model: n.data?.model,
              resolution: n.data?.resolution,
              ratio: n.data?.ratio,
              mediaUsage: n.data?.mediaUsage,
              imageTools: normalizeImageNodeTools(n.data?.imageTools),
              generationError: n.data?.generationError,
            },
          };
        }).filter((n: any) => n !== null);
        // Add new segment nodes
        for (const f of frameList) {
          if (!existingIds.has(f.segmentId)) {
            nodesToSet.push({
              id: f.segmentId,
              type: "storyboardNode",
              position: { x: nodesToSet.length * 320, y: 0 },
              draggable: true,
              data: {
                segmentId: f.segmentId,
                scene: f.scene,
                duration: f.duration,
                preview: f.preview,
                promptDocument: automaticPromptDocument(f.segmentId, f.preview),
                imageUrl: f.imageUrl || "",
                status: f.status || "none",
                versions: f.versions,
                currentVersionId: f.currentVersionId,
                approvedVersionId: f.approvedVersionId,
                assetChips: (segAssets.get(f.segmentId) || []).map((a) => ({
                  id: a.id, name: a.name, kind: a.kind,
                })),
              },
            });
          }
        }
        // Add new asset nodes (not in saved data)
        for (const [segId, assets] of segAssets) {
          for (const a of assets) {
            const assetNodeId = `asset-${a.id}`;
            if (!seenAssetIds.has(a.id)) {
              seenAssetIds.add(a.id);
              nodesToSet.push({
                id: assetNodeId,
                type: "assetNode",
                position: nextAssetPos(a.kind),
                draggable: true,
                data: {
                  assetId: a.id,
                  name: a.name,
                  kind: a.kind,
                  imageUrl: a.imageUrl || "",
                },
              });
            }
          }
        }
        // 构图到视频的线只表达“已确认构图”的流程关系，不传递生成数据。
        // 保留可视关系，并由 collectInputMedia 明确排除构图图。
        edgesToSet = (sbData.edges || [])
          .map((e: any) => ({
            id: e.id,
            source: e.source,
            target: e.target,
            type: e.type || "gradient",
            animated: e.animated ?? true,
            style: e.style || { stroke: "#70a7ff", strokeWidth: 2 },
            markerEnd: e.markerEnd || {
              type: MarkerType.ArrowClosed,
              color: e.type === "assetEdge" ? "#a78bfa" : "#70a7ff",
            },
          }))
          .filter((e: Edge) => {
            const source = nodesToSet.find((n) => n.id === e.source);
            const target = nodesToSet.find((n) => n.id === e.target);
            const isOldAutoVideoAssetEdge = e.id.startsWith(AUTO_VIDEO_EDGE_PREFIX) &&
              source?.type === "assetNode" && target?.type === "videoNode";
            if (isOldAutoVideoAssetEdge) {
              const segmentId = String((target.data as any)?.segmentId || target.id.replace(/^video-/, ""));
              const frame = frameList.find((item) => item.segmentId === segmentId);
              const asset = assetMap.get((source.data as any)?.assetId || source.id.replace(/^asset-/, ""));
              if (frame && asset?.type === "sound") {
                const latestPrompt = String((target.data as any)?.prompt || frame.preview || "");
                const shouldKeep = soundAssetIsUsed(
                  { id: asset.id, name: asset.name || asset.id, kind: asset.type, characterAssetId: asset.character_asset_id },
                  latestPrompt,
                  frame.scriptText,
                );
                if (!shouldKeep) {
                  removedNonDataFlowEdges = true;
                  return false;
                }
              }
            }
            return canConnectNodes(source, target);
          });
        // Add missing segment→segment edges
        // Add missing asset→segment edges
        const existingAssetEdges = new Set(
          edgesToSet
            .filter((e) => e.type === "assetEdge")
            .map((e) => `${e.source}->${e.target}`),
        );
        for (const [segId, assets] of segAssets) {
          for (const a of assets) {
            const key = `asset-${a.id}->${segId}`;
            if (a.kind !== "sound" && !existingAssetEdges.has(key)) {
              edgesToSet.push({
                id: `ae-${a.id}-${segId}`,
                source: `asset-${a.id}`,
                target: segId,
                type: "assetEdge",
                style: { strokeDasharray: "6 4" },
                markerEnd: {
                  type: MarkerType.ArrowClosed,
                  color: "#a78bfa",
                  width: 14,
                  height: 14,
                },
              });
            }
          }
        }
        // Add missing asset→video edges.  Storyboard results are review-only and
        // must never be auto-connected or uploaded as video-generation inputs.
        const existingEdgeKeys = new Set(edgesToSet.map((e: any) => `${e.source}->${e.target}`));
        const videoNodes = nodesToSet.filter((n: any) => n.type === "videoNode");
        for (const vn of videoNodes) {
          const rawSeg = (vn.data as any)?.segmentId || vn.id;
          const segId = String(rawSeg).replace(/^(vid|video)-/, "");
          const segNode = nodesToSet.find((n: any) =>
            n.type === "storyboardNode" && ((n.data as any)?.segmentId === segId || n.id === segId || (n.data as any)?.segmentId === rawSeg),
          );
          if (!segNode) continue;
          // asset → video
          const segAssetsList = segAssets.get(segNode.id) || segAssets.get(segId) || [];
          const frame = frameList.find((item) => item.segmentId === segId);
          for (const a of segAssetsList) {
            if (frame && !shouldAutoLinkVideoAsset(a, {
              ...frame,
              preview: String((vn.data as any)?.prompt || frame.preview || ""),
            })) continue;
            const assetVideoKey = `asset-${a.id}->${vn.id}`;
            if (!existingEdgeKeys.has(assetVideoKey)) {
              existingEdgeKeys.add(assetVideoKey);
              edgesToSet.push({
                id: `ave-${a.id}-${vn.id}`,
                source: `asset-${a.id}`,
                target: vn.id,
                type: "assetEdge",
                style: { strokeDasharray: "6 4" },
                markerEnd: { type: MarkerType.ArrowClosed, color: "#a78bfa", width: 14, height: 14 },
              });
            }
          }
        }
      } else {
        const layout = dagreLayout(frameList, segAssets);
        nodesToSet = layout.nodes;
        edgesToSet = layout.edges;
      }

      // Upgrade older direct image connections to visible, stable @ references.
      // Before this migration an empty PromptDocument accidentally meant
      // "send nothing", even though the user could see a valid canvas edge.
      let migratedConnectedReferences = false;
      nodesToSet = nodesToSet.map((node: any) => {
        if (node.type !== "storyboardNode" && node.type !== "videoNode") return node;
        const currentDocument = normalizePromptDocument(node.data?.promptDocument, String(node.data?.prompt || node.data?.preview || ""));
        if (currentDocument.references.length) return node;
        const sourceNodes = edgesToSet
          .filter((edge: any) => edge.target === node.id)
          .map((edge: any) => nodesToSet.find((candidate) => candidate.id === edge.source))
          .filter((source): source is Node => Boolean(source && extractNodeImage(source)));
        if (!sourceNodes.length) return node;
        let promptDocument = currentDocument;
        for (const source of sourceNodes) {
          promptDocument = appendPromptReference(promptDocument, {
            nodeId: source.id,
            url: extractNodeImage(source) || "",
            name: getCanvasNodeLabel(source),
            role: source.type === "storyboardNode" ? "构图参考" : "素材参考",
            mediaType: "image",
          });
        }
        migratedConnectedReferences = true;
        return {
          ...node,
          data: {
            ...node.data,
            prompt: promptDocument.text,
            ...(node.type === "storyboardNode" ? { preview: promptDocument.text, generationMode: "storyboard" } : {}),
            promptDocument,
          },
        };
      });

      // 任务是在后端持续运行的。页面重新进入时先把持久化的 jobId 映射为
      // 可见的进行中状态，再启动轮询；否则任务实际仍在跑，但按钮会瞬间恢复成
      // “生成构图/生成视频”，用户容易重复提交。
      nodesToSet = nodesToSet.map((node: any) => {
        if (!(node.data as any)?.renderJobId) return node;
        if (node.type === "storyboardNode") {
          return { ...node, data: { ...node.data, isRendering: true, status: "generating" } };
        }
        if (node.type === "videoNode") {
          return { ...node, data: { ...node.data, isGenerating: true, status: "generating" } };
        }
        if (node.type === "runninghubWorkflowNode") {
          return { ...node, data: { ...node.data, isGenerating: true, status: "generating" } };
        }
        return node;
      });
      // Older saved loose-mode edges did not persist their handle IDs. React
      // Flow then chose the first handle (the left side) after a reload, even
      // when the user dragged from the right. Normalize them at load time.
      edgesToSet = edgesToSet.map((edge) => ({
        ...edge,
        sourceHandle: edge.sourceHandle || "quick-right",
        targetHandle: edge.targetHandle || "quick-left",
      }));
      setCanvasNodes(nodesToSet);
      setCanvasEdges(edgesToSet);
      if (removedNonDataFlowEdges || migratedConnectedReferences) {
        void saveStoryboard(pid, { nodes: nodesToSet, edges: edgesToSet }, { silent: true });
      }
      setNodesVersion((v) => v + 1); // sync InnerCanvas on initial load

      // ── Resume any in-progress render jobs ──
      const activeJobs: Array<{ nodeId: string; jobId: string; kind: "storyboard" | "video" | "workflow" }> = [];
      for (const n of nodesToSet) {
        if (n.type === "storyboardNode" && (n.data as any)?.renderJobId) {
          activeJobs.push({ nodeId: n.id, jobId: (n.data as any).renderJobId, kind: "storyboard" });
        }
        if (n.type === "videoNode" && (n.data as any)?.renderJobId) {
          activeJobs.push({ nodeId: n.id, jobId: (n.data as any).renderJobId, kind: "video" });
        }
        if (n.type === "runninghubWorkflowNode" && (n.data as any)?.renderJobId) {
          activeJobs.push({ nodeId: n.id, jobId: (n.data as any).renderJobId, kind: "workflow" });
        }
      }
      if (activeJobs.length > 0) {
        setRenderingJobs(new Set(activeJobs.map((j) => j.nodeId)));
      }
      // Seed initial state as the first history entry so the first undo works
      const initialEntry: HistoryEntry = {
        nodes: JSON.parse(JSON.stringify(nodesToSet)),
        edges: JSON.parse(JSON.stringify(edgesToSet)),
      };
      setHistory([initialEntry]);
      setHistoryIndex(0);
    } catch (e) {
      console.error("Failed to load storyboard", e);
    }
    setLoading(false);
  }, [pid]);

  useEffect(() => {
    load();
  }, [load]);

  // 中文说明：任务可能由另一个页面、另一台设备或后台恢复流程提交。
  // 这时当前画布没有 renderJobId 可轮询，仍需轻量读取一次服务端结果。
  // 只合并媒体地址和任务状态，绝不覆盖用户正在编辑的提示词、连线或节点位置。
  useEffect(() => {
    if (!pid) return;
    let disposed = false;
    let syncing = false;

    const syncExternalMediaResults = async () => {
      // 后台轮询只在页面可见、且没有鼠标手势进行时工作；避免拖动节点时出现闪动。
      if (disposed || syncing || document.hidden || canvasInteractionRef.current) return;
      syncing = true;
      try {
        const remote = await getStoryboard(pid);
        if (disposed || !remote.nodes?.length) return;
        adoptCanvasSaveVersion(pid, Number(remote._version || 0));
        const remoteById = new Map<string, any>(remote.nodes.map((node: any) => [node.id, node]));
        const currentNodes = canvasNodesRef.current;
        let changed = false;
        const nodePatches: Array<{ nodeId: string; patch: Record<string, unknown> }> = [];
        const nextNodes = currentNodes.map((node: any) => {
          const remoteNode = remoteById.get(node.id);
          if (!remoteNode?.data) return node;
          const remoteData = remoteNode.data;
          const activeJobId = String(node.data?.renderJobId || "");
          const remoteVersions = Array.isArray(remoteData.versions) ? remoteData.versions : [];
          const selectedRemoteVersion = remoteVersions.find((version: any) => version?.id === remoteData.currentVersionId) || remoteVersions[remoteVersions.length - 1];
          const remoteResultJobId = String(selectedRemoteVersion?.jobId || remoteData.renderJobId || "");
          const mediaMayApply = !activeJobId || remoteResultJobId === activeJobId;
          let patch: Record<string, unknown> | null = null;

          // 只接受后端明确标记为“提示词页刚重生成”的新版本；这样不会覆盖画布
          // 中用户正在编辑但尚未保存的文字。
          if (
            node.type === "storyboardNode"
            && remoteData.promptUpdatedAt
            && Number(remoteData.promptUpdatedAt) > Number(node.data?.promptUpdatedAt || 0)
          ) {
            patch = {
              ...(patch || {}),
              prompt: remoteData.prompt || remoteData.preview || "",
              preview: remoteData.preview || remoteData.prompt || "",
              promptUpdatedAt: remoteData.promptUpdatedAt,
            };
          }

          if (node.type === "assetNode" && remoteData.imageUrl && remoteData.imageUrl !== node.data?.imageUrl) {
            patch = { ...(patch || {}), imageUrl: remoteData.imageUrl };
          } else if (node.type === "storyboardNode" && mediaMayApply && remoteData.imageUrl && remoteData.imageUrl !== node.data?.imageUrl) {
            patch = {
              ...(patch || {}),
              imageUrl: remoteData.imageUrl,
              status: remoteData.status || "ready",
              renderJobId: remoteData.renderJobId || null,
              versions: remoteData.versions,
              currentVersionId: remoteData.currentVersionId,
              approvedVersionId: remoteData.approvedVersionId,
            };
          } else if (node.type === "videoNode" && mediaMayApply && remoteData.videoUrl && remoteData.videoUrl !== node.data?.videoUrl) {
            patch = {
              ...(patch || {}),
              videoUrl: remoteData.videoUrl,
              videoPosterUrl: remoteData.videoPosterUrl || "",
              status: remoteData.status || "ready",
              renderJobId: remoteData.renderJobId || null,
              arkTaskId: remoteData.arkTaskId || "",
              versions: remoteData.versions,
              currentVersionId: remoteData.currentVersionId,
              approvedVersionId: remoteData.approvedVersionId,
              isGenerating: false,
            };
          } else if (node.type === "runninghubWorkflowNode" && mediaMayApply && remoteData.primaryUrl && remoteData.primaryUrl !== node.data?.primaryUrl) {
            patch = {
              ...(patch || {}),
              primaryUrl: remoteData.primaryUrl,
              primaryMediaType: remoteData.primaryMediaType || "file",
              outputs: remoteData.outputs || [],
              status: remoteData.status || "ready",
              renderJobId: remoteData.renderJobId || null,
              runningHubTaskId: remoteData.runningHubTaskId || "",
              isGenerating: false,
            };
          }
          if (node.type === "videoNode" && remoteData.inputOutdated !== node.data?.inputOutdated) {
            patch = {
              ...(patch || {}),
              inputOutdated: Boolean(remoteData.inputOutdated),
              inputChangeReasons: remoteData.inputChangeReasons || [],
            };
          }

          if (!patch) return node;
          changed = true;
          nodePatches.push({ nodeId: node.id, patch });
          return { ...node, data: { ...node.data, ...patch } };
        });

        if (changed && !disposed) {
          setCanvasNodes(nextNodes);
          // 内部画布按单节点打补丁，避免 setNodes(initialNodes) 造成画布一闪一闪。
          for (const item of nodePatches) {
            window.dispatchEvent(new CustomEvent("storyboard-external-node-patch", { detail: item }));
          }
        }

      } catch {
        // 同步失败不打断用户编辑；下一个周期会自动重试。
      } finally {
        syncing = false;
      }
    };

    void syncExternalMediaResults();
    const timer = window.setInterval(() => void syncExternalMediaResults(), 4000);
    return () => {
      disposed = true;
      window.clearInterval(timer);
    };
  }, [pid]);

  // ── Refs for canvas state (used by handleRender to stay stable during drag) ──
  const canvasNodesRef = useRef(canvasNodes);
  canvasNodesRef.current = canvasNodes;
  const canvasEdgesRef = useRef(canvasEdges);
  canvasEdgesRef.current = canvasEdges;

  // ── Render handler ────────────────────────────────
  // Uses refs for canvasNodes/canvasEdges so the callback stays stable during drag.

  const handleRender = useCallback(
    async (segmentId: string, prompt: string, _model?: string, promptDocumentOverride?: import("../utils/canvasUtils").PromptDocument) => {
      if (!pid) return;
      if (!prompt) {
        message.warning("请先在节点中输入提示词（点击 💬 编辑按钮）");
        return;
      }
      try {
        // ── Read current canvas state from refs (stable callback, no drag re-render) ──
        const currentNodes = canvasNodesRef.current;
        const currentEdges = canvasEdgesRef.current;

        // ── 收集上游图片 + 准备 prompt ──
        const sourceNode = currentNodes.find((n) => n.id === segmentId);
        const images = getAvailableMedia(segmentId, currentNodes, currentEdges).filter((item) => item.mediaType === "image");
        const imagePool = (sourceNode?.data as any)?.imagePool || [];
        const sourceData = (sourceNode?.data || {}) as Record<string, any>;
        // 兼容旧节点：手动添加、无时长的 shot 节点也按自由生图处理。
        const isFreeform = sourceData.generationMode === "freeform" || (
          !sourceData.generationMode &&
          String(segmentId).startsWith("shot-") &&
          sourceData.scene === "手动添加" &&
          Number(sourceData.duration || 0) === 0
        );
        const { prompt: finalPrompt, referenceImages, missingStableMentions, referenceLimitExceeded } = preparePromptForRender(
          prompt, images, imagePool, promptDocumentOverride || (sourceData.promptDocument ? normalizePromptDocument(sourceData.promptDocument, prompt) : undefined),
        );
        if (missingStableMentions.length) {
          message.error(`找不到引用素材：${missingStableMentions.map((item) => item.token).join("、")}`);
          return;
        }
        if (referenceLimitExceeded) {
          message.error("当前构图引用超过 14 张图片，请减少连接或显式 @ 需要的素材");
          return;
        }

        const refs = (isFreeform ? [] : referenceImages).map((img) => ({
          url: img.url,
          role: img.role,
          name: img.name,
        }));
        const basePrompt = isFreeform ? prompt : finalPrompt;
        const toolRun = applyImageNodeTools(basePrompt, sourceData.imageTools, { hasReferences: refs.length > 0 });
        if (toolRun.skipped.length) {
          message.warning(`已跳过 ${toolRun.skipped.length} 个需要参考图的节点工具`);
        }
        const imageCompatibility = evaluateGenerationSpec({
          modelId: _model,
          input: { text: toolRun.prompt, images: refs },
          operation: refs.length ? "image_to_image" : "text_to_image",
          parameters: { ratio: String(sourceData.ratio || "16:9") },
        }, CANVAS_MODEL_CAPABILITIES);
        if (!imageCompatibility.compatible) {
          message.error(imageCompatibility.reasons[0]);
          return;
        }

        // Persist model/tool/ratio edits before the backend atomically claims
        // the node for a paid task. Otherwise its renderJobId write advances
        // the document version first and the pending debounced edit is rejected.
        await saveCanvasNow(pid, currentNodes, currentEdges, saveTimerRef);

        // Do not show "generating" until all local validation has passed.
        // A rejected reference/model configuration has no backend job to poll.
        setRenderingJobs((prev) => new Set(prev).add(segmentId));
        setCanvasNodes((nds) =>
          nds.map((n: any) =>
            n.id === segmentId
              ? { ...n, data: { ...n.data, isRendering: true } }
              : n,
          ),
        );

        const res = await renderStoryboard(
          pid,
          segmentId,
          toolRun.prompt,
          _model,
          refs,
          undefined,
          isFreeform,
          String(sourceData.ratio || "16:9"),
        );
        const jobId: string = res.job_id;

        // The backend has persisted renderJobId and advanced the storyboard
        // version. Adopt that version; do not re-save the same job marker from
        // the stale pre-submit snapshot.
        try {
          const submittedStoryboard = await getStoryboard(pid);
          adoptCanvasSaveVersion(pid, Number(submittedStoryboard._version || 0));
        } catch {
          // The durable job marker is already on the server. Polling can
          // continue and the regular media sync will refresh the version.
        }

        setCanvasNodes((nds) =>
          nds.map((n: any) =>
            n.id === segmentId
              ? { ...n, data: { ...n.data, renderJobId: jobId } }
              : n,
          ),
        );

        const poll = async () => {
          try {
            const job = await getJob(jobId);
            if (isJobTerminal(job.status)) {
              setRenderingJobs((prev) => {
                const next = new Set(prev);
                next.delete(segmentId);
                return next;
              });

              if (job.status === "success") {
                message.success(`${segmentId} 构图图已生成`);
                // Reload storyboard to pick up backend changes (for inline mode)
                const sbData = await getStoryboard(pid);
                adoptCanvasSaveVersion(pid, Number(sbData._version || 0));
                const nodeData = sbData.nodes?.find(
                  (n: any) => n.id === segmentId,
                );
                if (nodeData?.data?.imageUrl) {
                  setCanvasNodes((nds) =>
                    nds.map((n: any) =>
                      n.id === segmentId
                        && (!n.data?.renderJobId || n.data.renderJobId === jobId)
                        ? {
                            ...n,
                            data: {
                              ...n.data,
                              imageUrl: nodeData.data.imageUrl,
                              status: "ready",
                              isRendering: false,
                              renderJobId: null,
                              versions: nodeData.data.versions || n.data?.versions,
                              currentVersionId: nodeData.data.currentVersionId || n.data?.currentVersionId,
                              approvedVersionId: nodeData.data.approvedVersionId || n.data?.approvedVersionId,
                            },
                          }
                        : n,
                    ),
                  );
                  setNodesVersion((v) => v + 1);
                }
              } else {
                const errorText = jobStoppedMessage(job.status, job.error, "图片生成失败");
                if (!showApiErrorModal(errorText, "image", `${segmentId} 生成失败`)) {
                  message.error(`${segmentId} 生成失败: ${errorText}`);
                }
                setCanvasNodes((nds) =>
                  nds.map((n: any) =>
                    n.id === segmentId
                      && (!n.data?.renderJobId || n.data.renderJobId === jobId)
                      ? { ...n, data: { ...n.data, isRendering: false, renderJobId: null, status: "failed", generationError: errorText } }
                              : n,
                          ),
                        );
              }
              return true; // done
            }
            return false; // still running
          } catch {
            return false;
          }
        };

        void startCanvasJobPoll(jobId, poll);
      } catch (e: any) {
        if (!showApiErrorModal(e, "image", "提交生成任务失败")) {
          message.error(getApiErrorMessage(e) || "提交生成任务失败");
        }
        setRenderingJobs((prev) => {
          const next = new Set(prev);
          next.delete(segmentId);
          return next;
        });
        setCanvasNodes((nds) =>
          nds.map((n: any) =>
            n.id === segmentId
              ? {
                  ...n,
                  data: {
                    ...n.data,
                    isRendering: false,
                    renderJobId: null,
                    status: "failed",
                    generationError: getApiErrorMessage(e) || "提交生成任务失败",
                  },
                }
              : n,
          ),
        );
      }
    },
    [pid, saveTimerRef, startCanvasJobPoll],
  );

  const handleGenerateVideo = useCallback(
    async (nodeId: string, prompt: string, promptDocumentOverride?: import("../utils/canvasUtils").PromptDocument) => {
      if (!pid) return;
      if (!prompt.trim()) {
        message.warning("请先在视频节点中输入提示词");
        return;
      }
      if (/(?:机器猫|哆啦A梦|doraemon)/i.test(prompt)) {
        message.warning("提示词含“机器猫”等可能关联受版权角色的名称，视频模型可能拦截。建议改为“机械小猫”或“机甲猫”。", 7);
      }

      const currentNodes = canvasNodesRef.current;
      const currentEdges = canvasEdgesRef.current;
      const sourceNode = currentNodes.find((n) => n.id === nodeId);
      const media = getAvailableMedia(nodeId, currentNodes, currentEdges);
      const promptDocument = promptDocumentOverride || (sourceNode?.data && (sourceNode.data as any).promptDocument
        ? normalizePromptDocument((sourceNode.data as any).promptDocument, prompt)
        : undefined);
      const preparedVideo = prepareVideoPromptContext(prompt, media, promptDocument);
      if (preparedVideo.missingStableMentions.length) {
        message.error(`找不到引用素材：${preparedVideo.missingStableMentions.map((item) => item.token).join("、")}`);
        return;
      }
      const finalPrompt = preparedVideo.prompt;
      const selectedMedia = preparedVideo.referenceMedia;
      const configuredStartFrameId = String((sourceNode?.data as any)?.startFrameNodeId || "");
      if (configuredStartFrameId && !selectedMedia.some((item) => item.nodeId === configuredStartFrameId)) {
        message.error("已配置的首帧图片未连接或不可用，请从图片节点重新连接视频节点");
        return;
      }
      const segmentId = String((sourceNode?.data as any)?.segmentId || "");
      const matchedFrame = frames.find((f) => f.segmentId === segmentId || f.segmentId === nodeId);
      const duration = Number((sourceNode?.data as any)?.duration || matchedFrame?.duration || 5) || 5;
      const videoCounts = selectedMedia.reduce((counts, item) => {
        counts[item.mediaType] += 1;
        return counts;
      }, { image: 0, video: 0, audio: 0 });
      const videoOperation: GenerationOperation = videoCounts.video || videoCounts.audio || videoCounts.image > 1
        ? "reference_to_video"
        : videoCounts.image === 1 ? "image_to_video" : "text_to_video";
      const selectedVideoModel = String((sourceNode?.data as any)?.model || "") || undefined;
      const selectedVideoResolution = String((sourceNode?.data as any)?.resolution || "480p");
      const generateAudio = (sourceNode?.data as any)?.generateAudio !== false;
      const videoCompatibility = evaluateGenerationSpec({
        modelId: selectedVideoModel === "default" ? undefined : selectedVideoModel,
        input: { text: finalPrompt, images: videoCounts.image, videos: videoCounts.video, audios: videoCounts.audio },
        operation: videoOperation,
        parameters: { duration, resolution: selectedVideoResolution, ratio: String((sourceNode?.data as any)?.ratio || "16:9") },
      }, CANVAS_MODEL_CAPABILITIES);
      if (!videoCompatibility.compatible) {
        message.error(videoCompatibility.reasons[0]);
        return;
      }

      const requestMedia = selectedMedia.map((item) => ({
        node_id: item.nodeId,
        url: item.url,
        role: item.role,
        name: item.name,
        media_type: item.mediaType,
        media_usage: item.mediaUsage,
        asset_id: item.assetId,
      }));
      try {
        const activeAssetIds = promptDocument?.references.map((reference) => reference.assetId).filter((value): value is string => Boolean(value));
        const manifest = await previewVideoManifest(pid, nodeId, segmentId, requestMedia, activeAssetIds);
        if (manifest.missing?.length) {
          message.error(`缺少必需资产：${manifest.missing.map((item: any) => item.name).join("、")}`);
          return;
        }
        const confirmed = await new Promise<boolean>((resolve) => {
          Modal.confirm({
            title: "确认本次视频输入",
            content: (
              <div style={{ maxHeight: 360, overflow: "auto", lineHeight: 1.7 }}>
                <div style={{ marginBottom: 8, color: "#8d99aa" }}>分镜宫格和美术定调图片不会上传；单张生成结果和资产会按画布连线上传，分段资产会自动继承。</div>
                {(manifest.items || []).map((item: any) => (
                  <div key={`${item.reference_tag}-${item.asset_id}-${item.url}`}>
                    <b>{item.reference_tag}</b> · {item.name} · {item.source === "segment_asset" ? "分段自动继承" : item.source === "canvas_override" ? "画布覆盖" : "画布补充"}
                  </div>
                ))}
                {!!manifest.dialogue_cues?.length && (
                  <div style={{ marginTop: 12, paddingTop: 8, borderTop: "1px solid #e5e7eb" }}>
                    <b>逐句音色绑定</b>
                    {(manifest.dialogue_cues || []).map((cue: any, index: number) => {
                      const audio = (manifest.items || []).find((item: any) => item.media_type === "audio" && String(item.name || "").replace(/\s*(?:角色)?音色(?:参考)?\s*$/, "") === String(cue.speaker || ""));
                      return <div key={`${cue.speaker}-${index}`}>{cue.speaker}：「{cue.text}」 → {audio ? `${audio.reference_tag}（${audio.name}）` : "未找到可用音色"}</div>;
                    })}
                  </div>
                )}
                {!!manifest.filtered_audio?.length && <div style={{ marginTop: 8, color: "#8d99aa" }}>未提交无台词角色音色：{manifest.filtered_audio.map((item: any) => item.name).join("、")}</div>}
              </div>
            ),
            okText: "确认生成",
            cancelText: "返回检查",
            onOk: () => resolve(true),
            onCancel: () => resolve(false),
          });
        });
        if (!confirmed) return;
      } catch (error: any) {
        message.error(getApiErrorMessage(error) || "无法核对视频参考清单");
        return;
      }

      try {
        await saveCanvasNow(pid, currentNodes, currentEdges, saveTimerRef);
      } catch (error: any) {
        message.error(getApiErrorMessage(error) || "视频节点配置保存失败，尚未提交生成任务");
        return;
      }

      setRenderingJobs((prev) => new Set(prev).add(nodeId));
      setCanvasNodes((nds) =>
        nds.map((n: any) =>
          n.id === nodeId
            ? { ...n, data: { ...n.data, status: "generating", prompt } }
            : n,
        ),
      );

      try {
        const res = await renderVideo(
          pid,
          nodeId,
          finalPrompt,
          requestMedia,
          {
            model: selectedVideoModel,
            duration,
            resolution: selectedVideoResolution,
            ratio: String((sourceNode?.data as any)?.ratio || "16:9"),
            segment_id: segmentId,
            active_asset_ids: promptDocument?.references.map((reference) => reference.assetId).filter((value): value is string => Boolean(value)),
            generate_audio: generateAudio,
          },
        );
        const jobId: string = res.job_id;

        try {
          const submittedStoryboard = await getStoryboard(pid);
          adoptCanvasSaveVersion(pid, Number(submittedStoryboard._version || 0));
        } catch {
          // Backend already owns the durable job marker.
        }

        setCanvasNodes((nds) =>
          nds.map((n: any) =>
            n.id === nodeId ? { ...n, data: { ...n.data, renderJobId: jobId } } : n,
          ),
        );

        void startCanvasJobPoll(jobId, async () => {
          try {
            const job = await getJob(jobId);
            if (job.status !== "success" && job.status !== "failed") return false;
            setRenderingJobs((prev) => {
              const next = new Set(prev);
              next.delete(nodeId);
              return next;
            });

            if (job.status === "success") {
              try {
                const completedStoryboard = await getStoryboard(pid);
                adoptCanvasSaveVersion(pid, Number(completedStoryboard._version || 0));
              } catch {
                // The next background sync will adopt the completed version.
              }
              const result = typeof job.result === "string" ? JSON.parse(job.result || "{}") : (job.result || {});
              const videoUrl = result.video_url || "";
              const thumbnailUrl = result.thumbnail_url || "";
              const usage = result.usage || {};
              const cost = result.estimated_cost || null;
              setCanvasNodes((nds) => {
                const updated = nds.map((n: any) =>
                  n.id === nodeId && (!n.data?.renderJobId || n.data.renderJobId === jobId)
                    ? {
                        ...n,
                        data: {
                          ...appendCanvasVersion(
                            n.data,
                            {
                              id: `${jobId}-video`,
                              kind: "video",
                        url: videoUrl,
                        thumbnailUrl,
                              prompt: finalPrompt,
                              jobId,
                              provider: String(result.provider || (selectedVideoModel?.startsWith("runninghub-cn") ? "runninghub_cn" : "volcengine")),
                              createdAt: Math.floor(Date.now() / 1000),
                              status: "ready",
                              duration,
                              resolution: String(result.resolution || selectedVideoResolution),
                              usage,
                              estimatedCost: cost,
                            },
                            "videoUrl",
                            !n.data?.renderJobId || n.data.renderJobId === jobId,
                          ),
                          status: "ready",
                          isGenerating: false,
                          renderJobId: null,
                        },
                      }
                    : n,
                );
                return updated;
              });
              const costText = cost && typeof cost.estimated_cost === "number"
                ? `，约 ¥${cost.estimated_cost.toFixed(2)}（${Number(cost.tokens || 0).toLocaleString()} tokens）`
                : "";
              message.success(`${nodeId} 视频已生成${costText}`);
            } else {
              setCanvasNodes((nds) => {
                const updated = nds.map((n: any) =>
                  n.id === nodeId && (!n.data?.renderJobId || n.data.renderJobId === jobId) ? { ...n, data: { ...n.data, status: "failed", renderJobId: null } } : n,
                );
                debouncedSave(pid, updated, currentEdges, saveTimerRef);
                return updated;
              });
              if (!showApiErrorModal(job.error || "视频生成失败", "video", "视频生成失败")) {
                message.error(job.error || "视频生成失败");
              }
            }
            return true;
          } catch {
            return false;
          }
        });
      } catch (e: any) {
        setRenderingJobs((prev) => {
          const next = new Set(prev);
          next.delete(nodeId);
          return next;
        });
        setCanvasNodes((nds) =>
          nds.map((n: any) =>
            n.id === nodeId ? { ...n, data: { ...n.data, status: "failed" } } : n,
          ),
        );
        if (!showApiErrorModal(e, "video", "视频生成失败")) {
          message.error(getApiErrorMessage(e) || "视频生成失败");
        }
      }
    },
    [pid, saveTimerRef, startCanvasJobPoll],
  );

  const handleRunWorkflow = useCallback(async (nodeId: string, options: RunningHubWorkflowRunOptions) => {
    if (!pid) return;
    if (!options.resourceId.trim()) {
      message.warning(options.mode === "workflow" ? "请填写 Workflow ID" : "请填写 WebApp ID");
      return;
    }
    const invalidParameter = options.parameters.find((item) => !item.nodeId.trim() || !item.fieldName.trim());
    if (invalidParameter) {
      message.warning("每个工作流参数都需要填写 Node ID 和 Field Name");
      return;
    }
    const missingBinding = options.parameters.find(
      (item) => (item.valueSource === "upstream_file" || item.valueSource === "upstream_url") && !item.inputNodeId,
    );
    if (missingBinding) {
      message.warning(`参数 ${missingBinding.nodeId}.${missingBinding.fieldName} 尚未选择上游素材`);
      return;
    }
    const confirmed = await new Promise<boolean>((resolve) => {
      Modal.confirm({
        title: "确认运行 RunningHub 工作流",
        content: (
          <div style={{ lineHeight: 1.7 }}>
            <div>{options.mode === "workflow" ? "Workflow ID" : "WebApp ID"}：{options.resourceId}</div>
            <div>动态参数：{options.parameters.length} 项，上游素材：{options.referenceMedia?.length || 0} 个</div>
            <div style={{ marginTop: 8, color: "#d8a36f" }}>提交后会消耗 RunningHub 算力/额度。</div>
          </div>
        ),
        okText: "确认运行",
        cancelText: "返回检查",
        onOk: () => resolve(true),
        onCancel: () => resolve(false),
      });
    });
    if (!confirmed) return;

    const currentNodes = canvasNodesRef.current;
    const currentEdges = canvasEdgesRef.current;
    try {
      await saveCanvasNow(pid, currentNodes, currentEdges, saveTimerRef);
    } catch (error: any) {
      message.error(getApiErrorMessage(error) || "工作流节点配置保存失败，尚未提交运行");
      return;
    }
    setRenderingJobs((previous) => new Set(previous).add(nodeId));
    setCanvasNodes((current) => current.map((node: any) =>
      node.id === nodeId ? { ...node, data: { ...node.data, status: "generating", generationError: "" } } : node,
    ));
    try {
      const response = await runRunningHubWorkflow(pid, nodeId, options);
      const jobId: string = response.job_id;

      try {
        const submittedStoryboard = await getStoryboard(pid);
        adoptCanvasSaveVersion(pid, Number(submittedStoryboard._version || 0));
      } catch {
        // Backend already owns the durable job marker.
      }

      setCanvasNodes((current) =>
        current.map((node: any) =>
          node.id === nodeId ? { ...node, data: { ...node.data, renderJobId: jobId } } : node,
        ),
      );
      window.dispatchEvent(new CustomEvent("storyboard-external-node-patch", {
        detail: { nodeId, patch: { renderJobId: jobId, status: "generating" } },
      }));

      void startCanvasJobPoll(jobId, async () => {
        try {
          const job = await getJob(jobId);
          if (!isJobTerminal(job.status)) return false;
          setRenderingJobs((previous) => {
            const next = new Set(previous);
            next.delete(nodeId);
            return next;
          });
          if (job.status === "success") {
            try {
              const completedStoryboard = await getStoryboard(pid);
              adoptCanvasSaveVersion(pid, Number(completedStoryboard._version || 0));
            } catch {
              // The next background sync will adopt the completed version.
            }
            const result = typeof job.result === "string" ? JSON.parse(job.result || "{}") : (job.result || {});
            const outputs = Array.isArray(result.outputs) ? result.outputs : [];
            const primary = outputs[0] || {};
            setCanvasNodes((current) => {
              const updated = current.map((node: any) =>
                node.id === nodeId && (!node.data?.renderJobId || node.data.renderJobId === jobId)
                  ? { ...node, data: { ...node.data, status: "ready", renderJobId: null, outputs, primaryUrl: primary.url || "", primaryMediaType: primary.mediaType || "file", runningHubTaskId: result.runninghub_task_id || "" } }
                  : node,
              );
              return updated;
            });
            window.dispatchEvent(new CustomEvent("storyboard-external-node-patch", {
              detail: {
                nodeId,
                patch: {
                  status: "ready",
                  renderJobId: null,
                  outputs,
                  primaryUrl: primary.url || "",
                  primaryMediaType: primary.mediaType || "file",
                  runningHubTaskId: result.runninghub_task_id || "",
                  generationError: "",
                },
              },
            }));
            message.success(`RunningHub 工作流已完成，返回 ${outputs.length} 个产物`);
          } else {
            const errorText = jobStoppedMessage(job.status, job.error, "RunningHub 工作流失败");
            setCanvasNodes((current) => current.map((node: any) =>
              node.id === nodeId && (!node.data?.renderJobId || node.data.renderJobId === jobId)
                ? { ...node, data: { ...node.data, status: "failed", renderJobId: null, generationError: errorText } }
                : node,
            ));
            window.dispatchEvent(new CustomEvent("storyboard-external-node-patch", {
              detail: { nodeId, patch: { status: "failed", renderJobId: null, generationError: errorText } },
            }));
            message.error(errorText);
          }
          return true;
        } catch {
          return false;
        }
      });
    } catch (error: any) {
      const errorText = getApiErrorMessage(error) || "RunningHub 工作流提交失败";
      setRenderingJobs((previous) => {
        const next = new Set(previous);
        next.delete(nodeId);
        return next;
      });
      setCanvasNodes((current) => current.map((node: any) =>
        node.id === nodeId ? { ...node, data: { ...node.data, status: "failed", renderJobId: null, generationError: errorText } } : node,
      ));
      window.dispatchEvent(new CustomEvent("storyboard-external-node-patch", {
        detail: { nodeId, patch: { status: "failed", renderJobId: null, generationError: errorText } },
      }));
      message.error(errorText);
    }
  }, [pid, saveTimerRef, startCanvasJobPoll]);

  // ── Batch render handler ──────────────────────────

  const handleBatchRender = useCallback(async () => {
    if (!pid || batchRendering) return;
    const currentEdges = canvasEdgesRef.current;
    const currentNodes = canvasNodesRef.current;

    // Collect segments that have prompts but no image (or we can regenerate all)
    const targets = frames.filter((f) => f.preview);
    if (targets.length === 0) {
      message.warning("没有可生成的分段（缺少提示词）");
      return;
    }

    const todo = targets.filter((f) => !f.imageUrl);
    const renderList = todo.length > 0 ? todo : targets; // if all have images, regenerate all

    setBatchRendering(true);
    setBatchTotal(renderList.length);
    setBatchDone(0);

    // 乐观设置 — API 调用前就显示 loading spinner
    setRenderingJobs(new Set(renderList.map((f) => f.segmentId)));

    try {
      const res = await batchRenderStoryboard(
        pid,
        renderList.map((f) => {
          const canvasNode = currentNodes.find((node) =>
            node.id === f.segmentId || String((node.data as any)?.segmentId || "") === f.segmentId,
          );
          const inputImages = canvasNode ? collectInputImages(canvasNode.id, currentNodes, currentEdges) : [];
          const imagePool = ((canvasNode?.data as any)?.imagePool || []) as string[];
          const { prompt, referenceImages } = preparePromptForRender(f.preview, inputImages, imagePool);
          return {
            segment_id: f.segmentId,
            prompt,
            // 与单张出图一致：画布上额外连接的构图图/手动素材必须真实传给后端。
            reference_images: referenceImages.map((image) => ({
              url: image.url,
              role: image.role,
              name: image.name,
            })),
          };
        }),
      );

      const jobList: Array<{ segmentId: string; jobId: string }> = res.jobs || [];
      setRenderingJobs((prev) => {
        const next = new Set(prev);
        for (const j of jobList) next.add(j.segmentId);
        return next;
      });

      // 批量任务同样必须立刻把 jobId 写入画布。
      // 否则用户切到别的页面再回来，新的页面实例不知道哪些节点仍在生成，
      // 就会出现 RunningHub 已完成而画布没有继续轮询、看起来像“丢图”的问题。
      const batchJobBySegment = new Map(jobList.map((item) => [item.segmentId, item.jobId]));
      setCanvasNodes((nds) => {
        const updated = nds.map((n: any) => {
          const segmentId = String(n.data?.segmentId || n.id);
          const jobId = batchJobBySegment.get(segmentId);
          return jobId
            ? { ...n, data: { ...n.data, isRendering: true, renderJobId: jobId } }
            : n;
        });
        saveCanvasNow(pid, updated, currentEdges, saveTimerRef).catch(() => {
          message.warning("批量任务已提交，但进度保存失败；请不要立刻关闭页面");
        });
        return updated;
      });

      // Poll each job
      let completed = 0;
      const successIds: string[] = [];
      const failedItems: Array<{ segmentId: string; error: string }> = [];
      await Promise.all(
        jobList.map(
          (j) =>
            new Promise<void>((resolve) => {
              void startCanvasJobPoll(j.jobId, async () => {
                try {
                  const job = await getJob(j.jobId);
                  if (isJobTerminal(job.status)) {
                    completed++;
                    setBatchDone(completed);
                    setRenderingJobs((prev) => {
                      const next = new Set(prev);
                      next.delete(j.segmentId);
                      return next;
                    });

                    if (job.status === "success") {
                      const imageUrl = job.result?.image_url || "";
                      successIds.push(j.segmentId);
                      if (imageUrl) {
                        setCanvasNodes((nds) =>
                          nds.map((n: any) =>
                            (n.id === j.segmentId || String((n.data as any)?.segmentId || "") === j.segmentId)
                              && (!n.data?.renderJobId || n.data.renderJobId === j.jobId)
                              ? {
                                  ...n,
                                  data: {
                                    ...n.data,
                                    imageUrl,
                                    status: "ready",
                                    isRendering: false,
                                    renderJobId: null,
                                  },
                                }
                              : n,
                          ),
                        );
                        setNodesVersion((v) => v + 1);
                      }
                    } else {
                      failedItems.push({ segmentId: j.segmentId, error: jobStoppedMessage(job.status, job.error, "图片生成失败") });
                    }
                    return true;
                  }
                  return false;
                } catch {
                  // 网络短断不能把后台任务误判为失败。保留 jobId 与轮询，下一轮会
                  // 自动补到后端已经完成的图片；用户不需要刷新页面。
                  // 真正的失败只以服务端 job.status === failed 为准。
                  return false;
                }
              }).then(resolve);
            }),
        ),
      );

      const sbData = await getStoryboard(pid);
      const backendNodes = sbData.nodes || [];
      const backendByKey = new Map<string, any>();
      backendNodes.forEach((n: any) => {
        backendByKey.set(String(n.id), n);
        const sid = String(n.data?.segmentId || "");
        if (sid) backendByKey.set(sid, n);
      });
      setCanvasNodes((nds) =>
        {
          const updated = nds.map((n: any) => {
          const sid = String(n.data?.segmentId || "");
          const fresh = (backendByKey.get(String(n.id)) || (sid ? backendByKey.get(sid) : null)) as any;
          // 后端会回写成功的图片；失败任务没有图片，也要保留失败状态，
          // 这样刷新/切页后用户仍能看到失败原因而不是误以为任务消失。
          const failed = failedItems.find((item) => item.segmentId === (sid || String(n.id)));
          if (fresh) return { ...n, data: { ...n.data, ...fresh.data, ...(failed ? { isRendering: false, renderJobId: null, status: "failed" } : {}) } };
          return failed ? { ...n, data: { ...n.data, isRendering: false, renderJobId: null, status: "failed" } } : n;
          });
          saveCanvasNow(pid, updated, sbData.edges || currentEdges, saveTimerRef).catch(() => {
            message.warning("批量结果已完成，但画布状态保存失败");
          });
          return updated;
        }
      );
      setCanvasEdges(sbData.edges || canvasEdgesRef.current);
      setNodesVersion((v) => v + 1);
      if (successIds.length > 0) {
        window.setTimeout(() => {
          window.dispatchEvent(new CustomEvent("canvas-fit-nodes", { detail: { nodeIds: successIds } }));
        }, 100);
      }

      if (failedItems.length > 0) {
        message.warning(
          `批量出图完成：成功 ${successIds.length} 张，失败 ${failedItems.length} 张（${failedItems.map((item) => item.segmentId).join("、")}）`,
          10,
        );
        showApiErrorModal(
          failedItems.map((item) => `${item.segmentId}: ${item.error}`).join("\n"),
          "image",
          "部分构图生成失败",
        );
      } else {
        message.success(`批量出图完成：成功 ${successIds.length}/${renderList.length} 张，已自动定位到构图节点`);
      }
    } catch (e: any) {
      if (!showApiErrorModal(e, "image", "批量生成请求失败")) {
        message.error(getApiErrorMessage(e) || "批量生成请求失败");
      }
    }
    setBatchRendering(false);
  }, [pid, frames, batchRendering, startCanvasJobPoll]);

  const runBatchVideoRender = useCallback(async () => {
    if (!pid || batchVideoRendering) return;

    const currentNodes = canvasNodesRef.current;
    const currentEdges = canvasEdgesRef.current;
    const videoNodes = currentNodes.filter((n) => n.type === "videoNode");
    const candidates = videoNodes
      .map((node) => {
        const data = (node.data || {}) as any;
        const prompt = String(data.prompt || "").trim();
        const media = collectInputMedia(node.id, currentNodes, currentEdges);
        return { node, data, prompt, media };
      })
      .filter((item) => item.prompt);

    if (candidates.length === 0) {
      message.warning("没有可批量生成的视频节点：请先填写视频提示词");
      return;
    }

    const todo = candidates.filter((item) => !item.data.videoUrl);
    const renderList = todo.length > 0 ? todo : candidates;

    setBatchVideoRendering(true);
    setBatchVideoTotal(renderList.length);
    setBatchVideoDone(0);
    setRenderingJobs((prev) => {
      const next = new Set(prev);
      for (const item of renderList) next.add(item.node.id);
      return next;
    });

    let completed = 0;
    try {
      const submitted = await Promise.all(
        renderList.map(async (item) => {
          const segmentId = String(item.data.segmentId || "");
          const matchedFrame = frames.find((f) => f.segmentId === segmentId || f.segmentId === item.node.id);
          const duration = Number(item.data.duration || matchedFrame?.duration || 5) || 5;
          const preparedVideo = prepareVideoPromptContext(item.prompt, item.media);
          if (preparedVideo.missingStableMentions.length) {
            throw new Error(`${item.node.id} 找不到引用素材：${preparedVideo.missingStableMentions.map((mention) => mention.token).join("、")}`);
          }
          const finalPrompt = preparedVideo.prompt;
          const selectedMedia = preparedVideo.referenceMedia;
          const counts = selectedMedia.reduce((summary, mediaItem) => {
            summary[mediaItem.mediaType] += 1;
            return summary;
          }, { image: 0, video: 0, audio: 0 });
          const operation: GenerationOperation = counts.video || counts.audio || counts.image > 1
            ? "reference_to_video"
            : counts.image === 1 ? "image_to_video" : "text_to_video";
          const selectedModel = String(item.data.model || "") || undefined;
          const selectedResolution = String(item.data.resolution || "480p");
          const ratio = String(item.data.ratio || "16:9");
          const compatibility = evaluateGenerationSpec({
            modelId: selectedModel === "default" ? undefined : selectedModel,
            input: { text: finalPrompt, images: counts.image, videos: counts.video, audios: counts.audio },
            operation,
            parameters: { duration, resolution: selectedResolution, ratio },
          }, CANVAS_MODEL_CAPABILITIES);
          if (!compatibility.compatible) throw new Error(`${item.node.id}：${compatibility.reasons[0]}`);
          const res = await renderVideo(
            pid,
            item.node.id,
            finalPrompt,
            selectedMedia.map((mediaItem) => ({
              url: mediaItem.url,
              role: mediaItem.role,
              name: mediaItem.name,
              media_type: mediaItem.mediaType,
              asset_id: mediaItem.assetId,
            })),
            {
              model: selectedModel,
              duration,
              resolution: selectedResolution,
              ratio,
              segment_id: segmentId,
              generate_audio: item.data.generateAudio !== false,
            },
          );
          return { nodeId: item.node.id, jobId: String(res.job_id), finalPrompt, userPrompt: item.prompt, model: selectedModel, resolution: selectedResolution };
        }),
      );

      setCanvasNodes((nds) => {
        const updated = nds.map((n: any) => {
          const submittedJob = submitted.find((job) => job.nodeId === n.id);
          return submittedJob
            ? { ...n, data: { ...n.data, status: "generating", prompt: submittedJob.userPrompt, renderJobId: submittedJob.jobId } }
            : n;
        });
        saveCanvasNow(pid, updated, currentEdges, saveTimerRef).catch(() => {
          message.warning("批量视频任务已提交，但进度保存失败；请不要立刻关闭页面");
        });
        return updated;
      });

      await Promise.all(
        submitted.map(
          (item) =>
            new Promise<void>((resolve) => {
              void startCanvasJobPoll(item.jobId, async () => {
                try {
                  const job = await getJob(item.jobId);
                  if (job.status !== "success" && job.status !== "failed") return false;
                  completed++;
                  setBatchVideoDone(completed);
                  setRenderingJobs((prev) => {
                    const next = new Set(prev);
                    next.delete(item.nodeId);
                    return next;
                  });

                  if (job.status === "success") {
                    const result = typeof job.result === "string" ? JSON.parse(job.result || "{}") : (job.result || {});
                    const videoUrl = result.video_url || "";
                    const thumbnailUrl = result.thumbnail_url || "";
                    setCanvasNodes((nds) => {
                      const updated = nds.map((n: any) =>
                        n.id === item.nodeId && (!n.data?.renderJobId || n.data.renderJobId === item.jobId)
                          ? {
                              ...n,
                              data: {
                                ...appendCanvasVersion(
                                  n.data,
                                  {
                                    id: `${item.jobId}-video`,
                                    kind: "video",
                                    url: videoUrl,
                                    thumbnailUrl,
                                    prompt: item.finalPrompt,
                                    jobId: item.jobId,
                                    provider: String(result.provider || (item.model?.startsWith("runninghub-cn") ? "runninghub_cn" : "volcengine")),
                                    createdAt: Math.floor(Date.now() / 1000),
                                    status: "ready",
                                    resolution: String(result.resolution || item.resolution),
                                  },
                                  "videoUrl",
                                  !n.data?.renderJobId || n.data.renderJobId === item.jobId,
                                ),
                                status: "ready",
                                isGenerating: false,
                                renderJobId: null,
                              },
                            }
                          : n,
                      );
                      debouncedSave(pid, updated, currentEdges, saveTimerRef);
                      return updated;
                    });
                  } else {
                    setCanvasNodes((nds) => {
                      const updated = nds.map((n: any) =>
                        n.id === item.nodeId && (!n.data?.renderJobId || n.data.renderJobId === item.jobId) ? { ...n, data: { ...n.data, status: "failed", renderJobId: null } } : n,
                      );
                      debouncedSave(pid, updated, currentEdges, saveTimerRef);
                      return updated;
                    });
                    showApiErrorModal(job.error || "视频生成失败", "video", "视频生成失败");
                  }
                  return true;
                } catch {
                  return false;
                }
              }).then(resolve);
            }),
        ),
      );

      message.success(`批量视频完成: ${completed}/${renderList.length} 个视频`);
    } catch (e: any) {
      if (!showApiErrorModal(e, "video", "批量视频生成失败")) {
        message.error(getApiErrorMessage(e) || "批量视频生成失败");
      }
      setRenderingJobs((prev) => {
        const next = new Set(prev);
        for (const item of renderList) next.delete(item.node.id);
        return next;
      });
    } finally {
      setBatchVideoRendering(false);
    }
  }, [pid, batchVideoRendering, frames, saveTimerRef, startCanvasJobPoll]);

  const handleBatchVideoRender = useCallback(() => {
    if (!pid || batchVideoRendering) return;
    const currentNodes = canvasNodesRef.current;
    const currentEdges = canvasEdgesRef.current;
    const candidates = currentNodes
      .filter((node) => node.type === "videoNode")
      .filter((node) => {
        const data = (node.data || {}) as any;
        return Boolean(String(data.prompt || "").trim());
      });

    if (candidates.length === 0) {
      message.warning("没有可批量生成的视频节点：请先填写视频提示词");
      return;
    }

    Modal.confirm({
      title: "确认批量生成视频？",
      content: `将批量提交 ${candidates.length} 个可用视频节点。视频生成会调用火山方舟接口并消耗算力/额度，确认后才会开始。`,
      okText: "确认生成视频",
      cancelText: "取消",
      okButtonProps: { danger: true },
      onOk: runBatchVideoRender,
    });
  }, [pid, batchVideoRendering, runBatchVideoRender]);

  // ── Layout change callback ─────────────────────────
  // ONLY syncs canvasNodes/canvasEdges. History is pushed at specific
  // mutation points (drag stop, delete, connect, node create) — not
  // on every intermediate drag move.

  const handleLayoutChange = useCallback(
    (nodes: Node[], edges: Edge[], shouldSnapshot = true) => {
      // Child-node controls dispatch changes from inside React Flow. Keep the
      // render callbacks' refs current synchronously so an immediate Generate
      // click sees the just-selected model/tool configuration.
      canvasNodesRef.current = nodes;
      canvasEdgesRef.current = edges;
      setCanvasNodes(nodes);
      setCanvasEdges(edges);
      if (shouldSnapshot) {
        pushHistory(nodes, edges);
      }
    },
    [pushHistory],
  );

  // ── History snapshot (called at mutation points) ──
  const snapshotHistory = useCallback((nodes?: Node[], edges?: Edge[]) => {
    pushHistory(
      nodes ?? canvasNodesRef.current,
      edges ?? canvasEdgesRef.current,
    );
  }, [pushHistory]);

  // ── Drag stop → push history ────────────────────────
  const handleDragStop = useCallback(
    (_event: any, _node: any) => {
      snapshotHistory();
    },
    [snapshotHistory],
  );

  // ── Manual save ────────────────────────────────────

  const handleSaveLayout = async () => {
    if (!pid) return;
    setSaving(true);
    window.dispatchEvent(new CustomEvent("canvas-save-status", { detail: "saving" }));
    try {
      // Manual save must use the same complete serializer as autosave. Keeping
      // a second abbreviated mapper once dropped renderJobId/promptDocument
      // fields and made refresh recovery depend on which save path ran last.
      const payload = serializeCanvasPayload(canvasNodes, canvasEdges, savedViewport || viewportCache.get(pid));
      await saveCanvasVersioned(pid, payload, false);
      window.dispatchEvent(new CustomEvent("canvas-save-status", { detail: "saved" }));
      message.success("画布局已保存");
    } catch (error) {
      window.dispatchEvent(new CustomEvent("canvas-save-status", { detail: "failed" }));
      if (isCanvasSaveConflict(error) || (error as any)?.canvasConflict) {
        window.dispatchEvent(new CustomEvent("canvas-save-status", { detail: "conflict" }));
      } else {
        message.error("保存失败");
      }
    }
    setSaving(false);
  };

  // ── Render ──────────────────────────────────────────

  if (loading) {
    return (
      <Spin size="large" style={{ display: "block", margin: "100px auto" }} />
    );
  }

  const totalDuration = frames.reduce((s, f) => s + f.duration, 0);

  return (
    <div
      style={{
        margin: -24,
        height: "100vh",
        position: "relative",
        overflow: "hidden",
      }}
    >
      {frames.length === 0 && canvasNodes.length === 0 ? (
        <div
          style={{
            height: "100%",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            background: "var(--bg-app)",
          }}
        >
          <Empty description="暂无分段数据，请先完成剧本分析与提示词生成" />
        </div>
      ) : (
        <>
          {!!promptInputStatus?.outdated_count && (
            <Alert
              type="warning"
              showIcon
              message={`${promptInputStatus.outdated_count} 段提示词的上游内容已变化`}
              description="生成构图或视频前请核对这些分段。"
              action={<Button size="small" onClick={() => navigate(`/projects/${pid}/prompts`)}>查看提示词</Button>}
              style={{ position: "absolute", top: 12, right: 16, zIndex: 70, maxWidth: 390, boxShadow: "0 10px 28px rgba(0,0,0,.32)" }}
            />
          )}
          {/* ── Full-screen canvas ── */}
          <div
            style={{
              position: "absolute",
              inset: 0,
              background: "#0e0e0e",
            }}
          >
            <ReactFlowProvider>
              <InnerCanvas
                pid={pid!}
                frames={frames}
                initialNodes={canvasNodes}
                initialEdges={canvasEdges}
                renderingJobs={renderingJobs}
                onRender={handleRender}
                onGenerateVideo={handleGenerateVideo}
                onRunWorkflow={handleRunWorkflow}
                onLayoutChange={handleLayoutChange}
                snapshotHistory={snapshotHistory}
                history={history}
                historyIndex={historyIndex}
                onUndo={handleUndo}
                onRedo={handleRedo}
                canUndo={canUndo}
                canRedo={canRedo}
                onBatchRender={handleBatchRender}
                batchRendering={batchRendering || storyboardJobs.some((job) => ACTIVE_JOB_STATUSES.has(job.status))}
                batchTotal={batchTotal || storyboardJobs.filter((job) => ACTIVE_JOB_STATUSES.has(job.status)).length}
                batchDone={batchDone}
                onBatchVideoRender={handleBatchVideoRender}
                batchVideoRendering={batchVideoRendering || videoJobs.some((job) => ACTIVE_JOB_STATUSES.has(job.status))}
                batchVideoTotal={batchVideoTotal || videoJobs.filter((job) => ACTIVE_JOB_STATUSES.has(job.status)).length}
                batchVideoDone={batchVideoDone}
                saveTimerRef={saveTimerRef}
                nodesVersion={nodesVersion}
                savedViewport={savedViewport}
                onViewportChange={setSavedViewport}
                onInteractionChange={setCanvasInteraction}
              />
            </ReactFlowProvider>
          </div>

        </>
      )}
    </div>
  );
}
