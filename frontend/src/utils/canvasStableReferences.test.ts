import {
  compileStableMentionText,
  formatStableMention,
  preparePromptForRender,
  prepareVideoPromptContext,
  selectImagesByStableMentions,
  type InputImage,
  type InputMedia,
} from "./canvasUtils.ts";

function expect(condition: unknown, message: string): asserts condition {
  if (!condition) throw new Error(message);
}

const images: InputImage[] = [
  { nodeId: "node-a", assetId: "asset-a", url: "/a.png", name: "A" },
  { nodeId: "node-b", assetId: "asset-b", url: "/b.png", name: "B" },
];

const ordered = selectImagesByStableMentions(
  `${formatStableMention("node", "node-b")} ${formatStableMention("asset", "asset-a")} ${formatStableMention("node", "node-b")}`,
  images,
);
expect(ordered.hasExplicitMentions, "稳定 token 应开启显式引用模式");
expect(ordered.items.map((item) => item.nodeId).join(",") === "node-b,node-a", "引用应按首次出现顺序选择并去重");

const missing = selectImagesByStableMentions(formatStableMention("node", "missing"), images);
expect(missing.items.length === 0 && missing.missing[0]?.id === "missing", "失效引用不得回退到其他素材");

const legacy = selectImagesByStableMentions("使用 @图2", images);
expect(!legacy.hasExplicitMentions && legacy.items.length === 2, "旧编号语法应继续使用全部有效入边");
expect(preparePromptForRender("使用 @图片2", images).referenceImages.length === 2, "旧 @图片N 语法应继续兼容");

const compiled = compileStableMentionText(
  `${formatStableMention("asset", "asset-b")} 在前，${formatStableMention("asset", "asset-a")} 在后`,
  ordered.items,
  (_item, index) => `@图${index + 1}`,
);
expect(compiled.includes("@图1") && compiled.includes("@图2"), "提交前应将稳定 token 编译为临时编号");

const preparedImage = preparePromptForRender(`${formatStableMention("asset", "asset-b")} 特写`, images);
expect(preparedImage.referenceImages.length === 1 && preparedImage.referenceImages[0].assetId === "asset-b", "图片生成应只发送显式 Mention 素材");
expect(preparedImage.prompt.includes("@图1") && !preparedImage.prompt.includes("@[asset:"), "图片请求不得泄漏内部稳定 token");

const media: InputMedia[] = [
  { ...images[0], mediaType: "image" },
  { nodeId: "voice-a", assetId: "voice-asset", url: "/voice.mp3", name: "Voice", mediaType: "audio" },
  { ...images[1], mediaType: "image" },
];
const preparedVideo = prepareVideoPromptContext(
  `${formatStableMention("asset", "voice-asset")} 配音，${formatStableMention("asset", "asset-b")} 作为画面`,
  media,
);
expect(preparedVideo.referenceMedia.map((item) => item.mediaType).join(",") === "audio,image", "视频媒体应按 Mention 顺序发送");
expect(preparedVideo.prompt.includes("@voice1") && preparedVideo.prompt.includes("@image1"), "图片和音频应独立编号");
