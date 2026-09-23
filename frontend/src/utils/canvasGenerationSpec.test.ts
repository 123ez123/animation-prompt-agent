import {
  evaluateGenerationSpec,
  inferGenerationOperations,
  normalizeGenerationParameters,
  validateGenerationCompatibility,
  type ModelGenerationCapability,
} from "./canvasGenerationSpec.ts";

function expect(condition: unknown, message: string): asserts condition {
  if (!condition) throw new Error(message);
}

/**
 * 纯函数测试用例。当前前端未配置测试运行器，因此由 TypeScript build 保证编译；
 * 后续接入 Vitest/Jest 时可直接在测试入口调用此函数。
 */
export function runCanvasGenerationSpecUnitTests(): void {
  const capability: ModelGenerationCapability = {
    maxMediaInputs: { images: 1, videos: 0, audios: 1 },
    allowedOperations: ["text_to_image", "image_to_video", "reference_to_video"],
    supportedDurations: [5, 10],
    supportedResolutions: ["720p", "1080p"],
    supportedRatios: ["16:9", "9:16"],
  };

  const operations = inferGenerationOperations({ text: "镜头描述", images: 1 }, capability);
  expect(operations.includes("text_to_image"), "有文本时应推断出模型允许的文生图");
  expect(operations.includes("image_to_video"), "有图片时应推断出模型允许的图生视频");
  expect(!operations.includes("text_to_video"), "不应返回模型未允许的文生视频");

  const incompatible = validateGenerationCompatibility(
    { text: "", images: 2, videos: 1 },
    "text_to_image",
    { duration: 8, resolution: "4K", ratio: "1:1" },
    capability,
  );
  expect(!incompatible.compatible, "超限、不支持参数和缺少输入应判定为不兼容");
  expect(incompatible.reasons.some((reason) => reason.includes("缺少文本")), "应返回中文输入原因");
  expect(incompatible.reasons.some((reason) => reason.includes("超过模型上限")), "应返回中文媒体上限原因");
  expect(incompatible.reasons.some((reason) => reason.includes("仅支持")), "应返回中文参数原因");

  const normalized = normalizeGenerationParameters(
    { duration: 8, resolution: "4K", ratio: "1:1" },
    capability,
  );
  expect(normalized.parameters.duration === 10, "时长应归一到最近的受支持值");
  expect(normalized.parameters.resolution === "720p", "分辨率应归一到首个受支持值");
  expect(normalized.parameters.ratio === "16:9", "比例应归一到首个受支持值");
  expect(normalized.adjustments.length === 3, "仅不支持参数应产生调整记录");

  const unknownModel = evaluateGenerationSpec(
    { modelId: "not-registered", input: { text: "镜头描述" }, operation: "text_to_video", parameters: { duration: 60 } },
    { registered: capability },
  );
  expect(unknownModel.compatible && !unknownModel.knownModel, "未登记模型应保守放行");
  expect(unknownModel.normalized.parameters.duration === 60, "未登记模型不得擅自调整参数");
}

runCanvasGenerationSpecUnitTests();
