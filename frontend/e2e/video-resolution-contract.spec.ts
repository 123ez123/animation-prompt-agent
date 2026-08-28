import { expect, test } from "@playwright/test";
import { buildVideoRenderRequest } from "../src/api/client";
import { CANVAS_MODEL_CAPABILITIES } from "../src/utils/canvasGenerationSpec";

test("Seedance 标准版用户选择的 1080p 原样进入视频请求", () => {
  const selectedByUser = "1080p";
  expect(CANVAS_MODEL_CAPABILITIES["runninghub-cn-seedance"].supportedResolutions).toContain(selectedByUser);

  const request = buildVideoRenderRequest(
    "video-resolution-contract",
    "分辨率透传测试",
    [],
    {
      model: "runninghub-cn-seedance",
      duration: 5,
      resolution: selectedByUser,
      ratio: "16:9",
    },
  );

  expect(request.resolution).toBe("1080p");
  expect(request.model).toBe("runninghub-cn-seedance");
});
