export type ImageNodeToolType = "character_consistency" | "composition_lock" | "cinematic_finish";
export type ImageNodeToolStrength = "subtle" | "balanced" | "strong";

export interface ImageNodeToolConfig {
  id: string;
  type: ImageNodeToolType;
  enabled: boolean;
  strength: ImageNodeToolStrength;
}

export interface ImageNodeToolDefinition {
  type: ImageNodeToolType;
  label: string;
  shortLabel: string;
  description: string;
  requiresReference: boolean;
  promptByStrength: Record<ImageNodeToolStrength, string>;
}

export interface AppliedImageNodeTools {
  prompt: string;
  applied: ImageNodeToolConfig[];
  skipped: ImageNodeToolConfig[];
}

export const IMAGE_NODE_TOOL_DEFINITIONS: readonly ImageNodeToolDefinition[] = [
  {
    type: "character_consistency",
    label: "角色一致性",
    shortLabel: "角色",
    description: "保持参考角色的身份、发型、服装识别点和年龄感。",
    requiresReference: true,
    promptByStrength: {
      subtle: "保持参考图中角色的核心身份特征。",
      balanced: "严格保持参考图中角色的脸部特征、发型、服装识别点与年龄感，避免身份漂移。",
      strong: "以参考图角色为唯一身份标准，锁定五官比例、发型、服装识别点、年龄感与体态，不得替换角色或改变身份。",
    },
  },
  {
    type: "composition_lock",
    label: "构图锁定",
    shortLabel: "构图",
    description: "沿用参考图的机位、主体位置和空间层次。",
    requiresReference: true,
    promptByStrength: {
      subtle: "沿用参考图的主体位置与相机视角。",
      balanced: "锁定参考图的主体位置、相机视角、景别与前中后景关系，仅调整提示词明确要求的内容。",
      strong: "严格复刻参考图的机位、透视、景别、主体占比、肢体轮廓与空间层次，禁止无关的构图漂移。",
    },
  },
  {
    type: "cinematic_finish",
    label: "电影质感",
    shortLabel: "电影感",
    description: "补充光影、色彩、材质和画面完成度要求。",
    requiresReference: false,
    promptByStrength: {
      subtle: "自然光影，色彩协调，画面干净。",
      balanced: "电影级光影与色彩层次，材质细节真实，主体边缘干净，画面完整统一。",
      strong: "高完成度电影画面，精准布光，丰富动态范围与色彩层次，真实材质细节，清晰主体分离，避免塑料感、脏边和多余元素。",
    },
  },
] as const;

export const IMAGE_NODE_TOOL_STRENGTH_LABELS: Record<ImageNodeToolStrength, string> = {
  subtle: "轻",
  balanced: "标准",
  strong: "强",
};

export function getImageNodeToolDefinition(type: ImageNodeToolType): ImageNodeToolDefinition {
  return IMAGE_NODE_TOOL_DEFINITIONS.find((item) => item.type === type) || IMAGE_NODE_TOOL_DEFINITIONS[0];
}

export function createImageNodeTool(type: ImageNodeToolType): ImageNodeToolConfig {
  return {
    id: `image-tool-${type}-${Date.now()}-${Math.random().toString(16).slice(2, 6)}`,
    type,
    enabled: true,
    strength: "balanced",
  };
}

function isToolType(value: unknown): value is ImageNodeToolType {
  return IMAGE_NODE_TOOL_DEFINITIONS.some((item) => item.type === value);
}

function isStrength(value: unknown): value is ImageNodeToolStrength {
  return value === "subtle" || value === "balanced" || value === "strong";
}

export function normalizeImageNodeTools(value: unknown): ImageNodeToolConfig[] {
  if (!Array.isArray(value)) return [];
  const seen = new Set<ImageNodeToolType>();
  return value.flatMap((item, index) => {
    if (!item || typeof item !== "object") return [];
    const raw = item as Partial<ImageNodeToolConfig>;
    if (!isToolType(raw.type) || seen.has(raw.type)) return [];
    seen.add(raw.type);
    return [{
      id: typeof raw.id === "string" && raw.id ? raw.id : `image-tool-${raw.type}-${index}`,
      type: raw.type,
      enabled: raw.enabled !== false,
      strength: isStrength(raw.strength) ? raw.strength : "balanced",
    }];
  });
}

export function applyImageNodeTools(
  prompt: string,
  value: unknown,
  context: { hasReferences: boolean },
): AppliedImageNodeTools {
  const tools = normalizeImageNodeTools(value).filter((item) => item.enabled);
  const applied = tools.filter((item) => !getImageNodeToolDefinition(item.type).requiresReference || context.hasReferences);
  const skipped = tools.filter((item) => !applied.includes(item));
  if (!applied.length) return { prompt, applied, skipped };
  const instructions = applied.map((item, index) => {
    const definition = getImageNodeToolDefinition(item.type);
    return `${index + 1}. ${definition.label}：${definition.promptByStrength[item.strength]}`;
  });
  return {
    prompt: `${prompt.trim()}\n\n[节点工具执行要求]\n${instructions.join("\n")}`,
    applied,
    skipped,
  };
}
