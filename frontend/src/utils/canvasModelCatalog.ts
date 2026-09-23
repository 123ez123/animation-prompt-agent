import {
  CANVAS_MODEL_CAPABILITIES,
  type GenerationOperation,
  type ModelGenerationCapability,
} from "./canvasGenerationSpec";

export type CanvasGenerationMedia = "image" | "video";

export interface CanvasModelDefinition {
  id: string;
  label: string;
  provider: string;
  media: CanvasGenerationMedia;
  description: string;
  economical?: boolean;
  capability?: ModelGenerationCapability;
}

const IMAGE_MODELS: readonly CanvasModelDefinition[] = [
  {
    id: "default",
    label: "默认图片模型",
    provider: "项目设置",
    media: "image",
    description: "跟随项目中当前配置的图片生成模型。",
  },
  {
    id: "runninghub",
    label: "RunningHub 图片工作流",
    provider: "RunningHub",
    media: "image",
    description: "使用项目里已经配置的 RunningHub 图片工作流。",
  },
  {
    id: "openai",
    label: "OpenAI Image",
    provider: "OpenAI",
    media: "image",
    description: "适合文生图及多图参考生成。",
    capability: CANVAS_MODEL_CAPABILITIES.openai,
  },
];

const VIDEO_MODELS: readonly CanvasModelDefinition[] = [
  {
    id: "default",
    label: "默认视频模型",
    provider: "项目设置",
    media: "video",
    description: "跟随项目设置；当前默认走火山方舟。",
  },
  {
    id: "ark",
    label: "Seedance（火山方舟）",
    provider: "火山方舟",
    media: "video",
    description: "稳定的 480p 生成通道，支持文本、图片和音频参考。",
    capability: CANVAS_MODEL_CAPABILITIES.ark,
  },
  {
    id: "runninghub-cn-seedance-mini",
    label: "Seedance 2.0 Mini",
    provider: "RunningHub 国内",
    media: "video",
    description: "成本优先，支持 480p / 720p 与多模态参考。",
    economical: true,
    capability: CANVAS_MODEL_CAPABILITIES["runninghub-cn-seedance-mini"],
  },
  {
    id: "runninghub-cn-seedance",
    label: "Seedance 2.0 标准版",
    provider: "RunningHub 国内",
    media: "video",
    description: "质量优先，最高支持 1080p。",
    capability: CANVAS_MODEL_CAPABILITIES["runninghub-cn-seedance"],
  },
  {
    id: "runninghub-cn-minimax-h3",
    label: "MiniMax H3",
    provider: "RunningHub 国内",
    media: "video",
    description: "固定 2K 输出，适合追求清晰度的镜头。",
    capability: CANVAS_MODEL_CAPABILITIES["runninghub-cn-minimax-h3"],
  },
  {
    id: "runninghub-cn-wan-3.0",
    label: "Wan 3.0",
    provider: "RunningHub 国内",
    media: "video",
    description: "支持最长 30 秒、最高 1080p 和更丰富的参考输入。",
    capability: CANVAS_MODEL_CAPABILITIES["runninghub-cn-wan-3.0"],
  },
];

export function getCanvasModels(media: CanvasGenerationMedia): readonly CanvasModelDefinition[] {
  return media === "image" ? IMAGE_MODELS : VIDEO_MODELS;
}

export function getCanvasModel(media: CanvasGenerationMedia, modelId: string): CanvasModelDefinition {
  const models = getCanvasModels(media);
  return models.find((model) => model.id === modelId) || models[0];
}

export function getModelResolutionOptions(modelId: string): string[] {
  const model = getCanvasModel("video", modelId);
  return [...(model.capability?.supportedResolutions || ["480p"])];
}

export function getModelDurationOptions(modelId: string, currentDuration = 5): number[] {
  const model = getCanvasModel("video", modelId);
  const declared = model.capability?.supportedDurations;
  if (declared?.length) return [...declared];
  const common = [4, 5, 6, 8, 10, 12, 15];
  return common.includes(currentDuration) ? common : [...common, currentDuration].sort((a, b) => a - b);
}

export function normalizeVideoModelSettings(
  modelId: string,
  current: { resolution: string; duration: number; ratio: string },
): { resolution: string; duration: number; ratio: string } {
  const model = getCanvasModel("video", modelId);
  const resolutions = getModelResolutionOptions(modelId);
  const durations = getModelDurationOptions(modelId, current.duration);
  const ratios = [...(model.capability?.supportedRatios || ["16:9", "9:16", "1:1"])];
  return {
    resolution: resolutions.includes(current.resolution) ? current.resolution : resolutions[0],
    duration: durations.includes(current.duration) ? current.duration : durations.reduce((best, value) =>
      Math.abs(value - current.duration) < Math.abs(best - current.duration) ? value : best,
    ),
    ratio: ratios.includes(current.ratio) ? current.ratio : ratios[0],
  };
}

export const GENERATION_OPERATION_LABELS: Record<GenerationOperation, string> = {
  text_to_image: "文生图",
  image_to_image: "参考生图",
  text_to_video: "文生视频",
  image_to_video: "图生视频",
  reference_to_video: "多参考生视频",
};
