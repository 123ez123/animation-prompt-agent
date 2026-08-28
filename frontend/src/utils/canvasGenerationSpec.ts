/**
 * 画布生成能力的纯函数定义。
 *
 * 此模块不关心供应商、计费或全局设置；调用方只需把已选模型的能力描述传入即可。
 */

export type GenerationOperation =
  | "text_to_image"
  | "image_to_image"
  | "text_to_video"
  | "image_to_video"
  | "reference_to_video";

export type GenerationMediaType = "images" | "videos" | "audios";
export type GenerationParameterField = "duration" | "resolution" | "ratio";

/** 媒体可以传入数量，也可以直接传入素材数组，便于画布调用方复用已有数据。 */
export type MediaInput = number | readonly unknown[] | null | undefined;

export interface GenerationInputSummary {
  text?: string | null;
  images?: MediaInput;
  videos?: MediaInput;
  audios?: MediaInput;
}

/** 最小模型能力描述。字段缺省代表该项能力尚未声明，而非明确禁止。 */
export interface ModelGenerationCapability {
  maxMediaInputs?: Partial<Record<GenerationMediaType, number>>;
  maxTotalMediaInputs?: number;
  allowedOperations?: readonly GenerationOperation[];
  supportedDurations?: readonly number[];
  supportedResolutions?: readonly string[];
  supportedRatios?: readonly string[];
}

export type ModelGenerationCapabilityRegistry = Readonly<Record<string, ModelGenerationCapability>>;

/** 当前画布已能由现有后端约束可靠描述的最小能力表；未列出的模型保守放行。 */
export const CANVAS_MODEL_CAPABILITIES: ModelGenerationCapabilityRegistry = {
  ark: {
    maxMediaInputs: { images: 12, videos: 0, audios: 12 },
    maxTotalMediaInputs: 12,
    allowedOperations: ["text_to_video", "image_to_video", "reference_to_video"],
    supportedResolutions: ["480p"],
    supportedRatios: ["16:9", "9:16", "1:1"],
  },
  "runninghub-cn-seedance-mini": {
    maxMediaInputs: { images: 9, videos: 3, audios: 3 },
    allowedOperations: ["text_to_video", "image_to_video", "reference_to_video"],
    supportedDurations: [4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15],
    supportedResolutions: ["480p", "720p"],
    supportedRatios: ["16:9", "9:16", "1:1"],
  },
  "runninghub-cn-seedance": {
    maxMediaInputs: { images: 9, videos: 3, audios: 3 },
    allowedOperations: ["text_to_video", "image_to_video", "reference_to_video"],
    supportedDurations: [4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15],
    supportedResolutions: ["480p", "720p", "1080p"],
    supportedRatios: ["16:9", "9:16", "1:1"],
  },
  "runninghub-cn-minimax-h3": {
    maxMediaInputs: { images: 9, videos: 3, audios: 3 },
    allowedOperations: ["text_to_video", "image_to_video", "reference_to_video"],
    supportedDurations: [5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15],
    supportedResolutions: ["2K"],
    supportedRatios: ["16:9", "9:16", "1:1"],
  },
  "runninghub-cn-wan-3.0": {
    maxMediaInputs: { images: 10, videos: 5, audios: 5 },
    allowedOperations: ["image_to_video", "reference_to_video"],
    supportedDurations: [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30],
    supportedResolutions: ["480p", "720p", "1080p"],
    supportedRatios: ["16:9", "9:16", "1:1"],
  },
  openai: {
    maxMediaInputs: { images: 14, videos: 0, audios: 0 },
    allowedOperations: ["text_to_image", "image_to_image"],
    supportedRatios: ["16:9", "9:16", "1:1", "4:3"],
  },
};

export interface GenerationParameters {
  duration?: number;
  resolution?: string;
  ratio?: string;
}

export interface GenerationParameterAdjustment {
  field: GenerationParameterField;
  requested: number | string;
  applied: number | string;
  reason: string;
}

export interface NormalizedGenerationParameters {
  parameters: GenerationParameters;
  adjustments: GenerationParameterAdjustment[];
}

export interface GenerationCompatibilityResult {
  compatible: boolean;
  /** 模型是否已在调用方提供的注册表中登记。未登记时仅校验输入本身是否合法。 */
  knownModel: boolean;
  reasons: string[];
}

export interface GenerationSpec {
  modelId?: string;
  input: GenerationInputSummary;
  operation: GenerationOperation;
  parameters?: GenerationParameters;
}

export interface EvaluatedGenerationSpec extends GenerationCompatibilityResult {
  capability?: ModelGenerationCapability;
  normalized: NormalizedGenerationParameters;
}

const OPERATION_LABELS: Record<GenerationOperation, string> = {
  text_to_image: "文生图",
  image_to_image: "图生图",
  text_to_video: "文生视频",
  image_to_video: "图生视频",
  reference_to_video: "参考生视频",
};

const MEDIA_LABELS: Record<GenerationMediaType, string> = {
  images: "图片",
  videos: "视频",
  audios: "音频",
};

const ALL_OPERATIONS: readonly GenerationOperation[] = [
  "text_to_image",
  "image_to_image",
  "text_to_video",
  "image_to_video",
  "reference_to_video",
];

function countMedia(input: MediaInput): number {
  if (Array.isArray(input)) return input.length;
  return typeof input === "number" && Number.isFinite(input) ? Math.max(0, input) : 0;
}

function hasText(input: GenerationInputSummary): boolean {
  return typeof input.text === "string" && input.text.trim().length > 0;
}

function hasReference(input: GenerationInputSummary): boolean {
  return countMedia(input.images) + countMedia(input.videos) + countMedia(input.audios) > 0;
}

function operationInputReason(operation: GenerationOperation, input: GenerationInputSummary): string | undefined {
  switch (operation) {
    case "text_to_image":
    case "text_to_video":
      return hasText(input) ? undefined : `缺少文本输入，无法执行“${OPERATION_LABELS[operation]}”。`;
    case "image_to_image":
    case "image_to_video":
      return countMedia(input.images) > 0 ? undefined : `缺少图片输入，无法执行“${OPERATION_LABELS[operation]}”。`;
    case "reference_to_video":
      return hasReference(input) ? undefined : "缺少图片、视频或音频参考，无法执行“参考生视频”。";
  }
}

function isSupported<T extends string | number>(value: T | undefined, values: readonly T[] | undefined): boolean {
  return value === undefined || values === undefined || values.includes(value);
}

function closestDuration(requested: number, supported: readonly number[]): number {
  return supported.reduce((best, candidate) =>
    Math.abs(candidate - requested) < Math.abs(best - requested) ? candidate : best,
  );
}

/** 返回指定模型的能力；找不到模型时返回 undefined，供调用方采取保守放行策略。 */
export function getModelGenerationCapability(
  modelId: string | undefined,
  registry: ModelGenerationCapabilityRegistry | undefined,
): ModelGenerationCapability | undefined {
  return modelId && registry ? registry[modelId] : undefined;
}

/** 根据当前输入与模型已声明的操作能力，推断可用的生成操作。 */
export function inferGenerationOperations(
  input: GenerationInputSummary,
  capability?: ModelGenerationCapability,
): GenerationOperation[] {
  const candidates = ALL_OPERATIONS.filter((operation) => !operationInputReason(operation, input));
  if (!capability?.allowedOperations) return candidates;
  return candidates.filter((operation) => capability.allowedOperations?.includes(operation));
}

/**
 * 校验输入、操作及参数是否兼容。能力描述缺失时不将模型视为不兼容，避免未登记模型阻断画布流程。
 */
export function validateGenerationCompatibility(
  input: GenerationInputSummary,
  operation: GenerationOperation,
  parameters: GenerationParameters = {},
  capability?: ModelGenerationCapability,
): GenerationCompatibilityResult {
  const reasons: string[] = [];
  const inputReason = operationInputReason(operation, input);
  if (inputReason) reasons.push(inputReason);

  if (capability?.allowedOperations && !capability.allowedOperations.includes(operation)) {
    reasons.push(`当前模型不支持“${OPERATION_LABELS[operation]}”。`);
  }

  for (const mediaType of ["images", "videos", "audios"] as const) {
    const maximum = capability?.maxMediaInputs?.[mediaType];
    const actual = countMedia(input[mediaType]);
    if (maximum !== undefined && actual > maximum) {
      reasons.push(`${MEDIA_LABELS[mediaType]}输入数量为 ${actual}，超过模型上限 ${maximum}。`);
    }
  }
  const totalMediaInputs = countMedia(input.images) + countMedia(input.videos) + countMedia(input.audios);
  if (capability?.maxTotalMediaInputs !== undefined && totalMediaInputs > capability.maxTotalMediaInputs) {
    reasons.push(`参考素材总数为 ${totalMediaInputs}，超过模型总上限 ${capability.maxTotalMediaInputs}。`);
  }

  if (!isSupported(parameters.duration, capability?.supportedDurations)) {
    reasons.push(`请求时长 ${parameters.duration} 秒，模型仅支持 ${capability?.supportedDurations?.join("、")} 秒。`);
  }
  if (!isSupported(parameters.resolution, capability?.supportedResolutions)) {
    reasons.push(`请求分辨率“${parameters.resolution}”，模型仅支持 ${capability?.supportedResolutions?.join("、")}。`);
  }
  if (!isSupported(parameters.ratio, capability?.supportedRatios)) {
    reasons.push(`请求比例“${parameters.ratio}”，模型仅支持 ${capability?.supportedRatios?.join("、")}。`);
  }

  return { compatible: reasons.length === 0, knownModel: capability !== undefined, reasons };
}

/**
 * 仅把模型不支持的时长、分辨率、比例替换为其首选可用值；其他参数和缺省值保持原样。
 */
export function normalizeGenerationParameters(
  parameters: GenerationParameters = {},
  capability?: ModelGenerationCapability,
): NormalizedGenerationParameters {
  const normalized: GenerationParameters = { ...parameters };
  const adjustments: GenerationParameterAdjustment[] = [];

  const durations = capability?.supportedDurations;
  if (parameters.duration !== undefined && durations && durations.length > 0 && !durations.includes(parameters.duration)) {
    const applied = closestDuration(parameters.duration, durations);
    normalized.duration = applied;
    adjustments.push({ field: "duration", requested: parameters.duration, applied, reason: `模型不支持 ${parameters.duration} 秒，已调整为 ${applied} 秒。` });
  }

  const resolutions = capability?.supportedResolutions;
  if (parameters.resolution !== undefined && resolutions && resolutions.length > 0 && !resolutions.includes(parameters.resolution)) {
    const applied = resolutions[0];
    normalized.resolution = applied;
    adjustments.push({ field: "resolution", requested: parameters.resolution, applied, reason: `模型不支持分辨率“${parameters.resolution}”，已调整为“${applied}”。` });
  }

  const ratios = capability?.supportedRatios;
  if (parameters.ratio !== undefined && ratios && ratios.length > 0 && !ratios.includes(parameters.ratio)) {
    const applied = ratios[0];
    normalized.ratio = applied;
    adjustments.push({ field: "ratio", requested: parameters.ratio, applied, reason: `模型不支持比例“${parameters.ratio}”，已调整为“${applied}”。` });
  }

  return { parameters: normalized, adjustments };
}

/** 以模型 ID 和注册表为入口的完整规格评估，未登记模型将保守放行。 */
export function evaluateGenerationSpec(
  spec: GenerationSpec,
  registry?: ModelGenerationCapabilityRegistry,
): EvaluatedGenerationSpec {
  const capability = getModelGenerationCapability(spec.modelId, registry);
  const parameters = spec.parameters ?? {};
  return {
    ...validateGenerationCompatibility(spec.input, spec.operation, parameters, capability),
    capability,
    normalized: normalizeGenerationParameters(parameters, capability),
  };
}
