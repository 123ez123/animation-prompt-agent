import type { Edge, Node } from "@xyflow/react";
import { getModelGenerationCapability, type ModelGenerationCapabilityRegistry } from "./canvasGenerationSpec";
import { canConnectNodes } from "./canvasUtils";

export type CanvasConnectionRelation = "reference" | "audio" | "sequence" | "result";

export interface CanvasConnectionDecision {
  allowed: boolean;
  relation?: CanvasConnectionRelation;
  reason?: string;
  warning?: string;
  remainingCapacity?: number;
}

/**
 * 画布拖线的前置判定。这里只提供即时反馈，后端仍是生成请求的最终裁决者。
 * 纯函数使快速连接、普通 Handle 拖线和后续批量连接可以使用同一套规则。
 */
export function evaluateCanvasConnection(
  source: Node | undefined,
  target: Node | undefined,
  edges: readonly Edge[],
  capabilities?: ModelGenerationCapabilityRegistry,
): CanvasConnectionDecision {
  if (!source || !target) return { allowed: false, reason: "请连接到一个有效节点。" };
  if (source.id === target.id) return { allowed: false, reason: "节点不能连接到自身。" };
  if (edges.some((edge) => edge.source === source.id && edge.target === target.id)) {
    return { allowed: false, reason: "这两个节点已经连接。" };
  }
  if (!canConnectNodes(source, target)) {
    const sourceData = source.data as Record<string, unknown>;
    if (source.type === "assetNode" && sourceData.kind === "sound") {
      return { allowed: false, reason: "声音资产只能连接到视频节点。" };
    }
    return { allowed: false, reason: "这两类节点不能按当前方向连接。" };
  }

  if (target.type === "exportImageNode") return { allowed: true, relation: "result" };
  if (source.type === "assetNode") {
    const sourceData = source.data as Record<string, unknown>;
    if (sourceData.kind === "sound") {
      const targetModel = String((target.data as Record<string, unknown>).model || "");
      const maximum = getModelGenerationCapability(targetModel, capabilities)?.maxMediaInputs?.audios;
      // 当前项目的真实媒体清单会在生成前再计算；此处仅在能力表明确为 0 时提前阻止。
      if (maximum === 0) return { allowed: false, reason: "当前视频模型不支持参考音频。" };
      return { allowed: true, relation: "audio" };
    }
    return { allowed: true, relation: "reference" };
  }
  if (source.type === "exportImageNode") return { allowed: true, relation: "reference" };
  return { allowed: true, relation: "sequence" };
}
