import type { Edge, Node } from "@xyflow/react";
import { evaluateCanvasConnection } from "./canvasConnectionPolicy.ts";

function expect(condition: unknown, message: string): asserts condition {
  if (!condition) throw new Error(message);
}

const node = (id: string, type: string, data: Record<string, unknown> = {}): Node => ({
  id, type, position: { x: 0, y: 0 }, data,
});

export function runCanvasConnectionPolicyUnitTests(): void {
  const audio = node("audio", "assetNode", { kind: "sound" });
  const image = node("image", "assetNode", { kind: "character" });
  const storyboard = node("shot", "storyboardNode");
  const video = node("video", "videoNode", { model: "silent" });

  expect(!evaluateCanvasConnection(audio, storyboard, []).allowed, "声音不应连接到构图节点");
  expect(evaluateCanvasConnection(audio, video, []).relation === "audio", "声音到视频应被标为音频关系");
  expect(evaluateCanvasConnection(image, storyboard, []).relation === "reference", "图片资产到构图应被标为参考关系");
  expect(!evaluateCanvasConnection(storyboard, storyboard, []).allowed, "不应允许自连接");
  const existing: Edge[] = [{ id: "image->shot", source: "image", target: "shot" }];
  expect(!evaluateCanvasConnection(image, storyboard, existing).allowed, "不应允许重复连接");
  expect(!evaluateCanvasConnection(audio, video, [], { silent: { maxMediaInputs: { audios: 0 } } }).allowed, "不支持音频的模型应在拖线时阻止");
}

runCanvasConnectionPolicyUnitTests();
