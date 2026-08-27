import {
  compileStableMentionText,
  createPromptDocument,
  formatStableMention,
  preparePromptForRender,
  prepareVideoPromptContext,
  selectImagesByStableMentions,
  selectInputsByPromptDocument,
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

const imageDocumentWithVoice = createPromptDocument("@角色参考 @下胖 音色，角色转身", [
  { assetId: "asset-a", nodeId: "node-a", label: "角色参考", mediaType: "image" },
  { assetId: "voice-asset", nodeId: "voice-a", label: "下胖 音色", mediaType: "audio" },
]);
const preparedImageWithVoice = preparePromptForRender(imageDocumentWithVoice.text, images, undefined, imageDocumentWithVoice);
expect(preparedImageWithVoice.missingStableMentions.length === 0, "构图图不应因音色引用而被拦截");
expect(preparedImageWithVoice.referenceImages.map((item) => item.assetId).join(",") === "asset-a", "构图图只能发送图片资产");
expect(!preparedImageWithVoice.prompt.includes("下胖 音色"), "构图图提示词不应包含音色引用");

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

const duplicateNamedImages: InputImage[] = [
  { nodeId: "character-a", assetId: "character-a", url: "/a.png", name: "角色" },
  { nodeId: "character-b", assetId: "character-b", url: "/b.png", name: "角色" },
];
const documentWithDuplicateNames = createPromptDocument("@角色 转身", [{ assetId: "character-b", nodeId: "character-b", label: "角色" }]);
const duplicateSelection = selectInputsByPromptDocument(documentWithDuplicateNames, duplicateNamedImages);
expect(duplicateSelection.items[0]?.assetId === "character-b", "同名资产必须依据 assetId 而非名称解析");
const renamedDocument = createPromptDocument("@小明 奔跑", [{ assetId: "character-a", nodeId: "character-a", label: "小明" }]);
const renamedSelection = selectInputsByPromptDocument(renamedDocument, [{ ...images[0], assetId: "character-a", name: "男主角" }]);
expect(renamedSelection.items[0]?.name === "男主角", "改名后仍应使用同一个 assetId");

// A connected node created by an older canvas version may have a PromptDocument
// but no saved references. It must still submit its connected source image.
const emptyReferenceDocument = createPromptDocument("把猫变得更毛茸茸");
const emptyReferenceSelection = selectInputsByPromptDocument(emptyReferenceDocument, images);
expect(emptyReferenceSelection.items.length === 2, "空引用清单不得过滤已经连入画布的图片");
