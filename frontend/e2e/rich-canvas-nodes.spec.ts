import { expect, Page, test } from "@playwright/test";

const auth = { user: { id: "u1", username: "tester", name: "测试用户", role: "producer", active: true } };
const project = { id: "p-rich", name: "富节点交互验证", created_at: "" };
const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360"><rect width="640" height="360" fill="#243b55"/><circle cx="320" cy="180" r="90" fill="#c5f955"/></svg>';

async function richCanvasFixture(page: Page, rejectUpload = false) {
  let workflowRequest: any = null;
  let workflowTerminal = false;
  let workflowOutcome: "success" | "failed" = "success";
  let storyboard = {
    nodes: [
      { id: "S01", type: "storyboardNode", position: { x: 360, y: 80 }, data: { segmentId: "S01", name: "镜头一", scene: "天台", duration: 5, prompt: "阿青看向远方", preview: "阿青看向远方", imageUrl: "/files/p-rich/frame.svg", status: "ready", model: "default", ratio: "16:9" } },
      { id: "video-S01", type: "videoNode", position: { x: 760, y: 80 }, data: { segmentId: "S01", scene: "天台", duration: 5, prompt: "镜头缓慢推进", status: "none", model: "default", resolution: "480p", ratio: "16:9" } },
    ],
    edges: [],
    viewport: { x: 0, y: 0, zoom: 1 },
  };
  await page.route("**/api/auth/me", route => route.fulfill({ json: auth }));
  await page.route("**/api/projects", route => route.fulfill({ json: [project] }));
  await page.route("**/api/projects/p-rich", route => route.fulfill({ json: project }));
  await page.route("**/api/jobs?**", route => route.fulfill({ json: [] }));
  await page.route("**/api/projects/p-rich/documents?**", route => {
    const kind = new URL(route.request().url()).searchParams.get("kind");
    route.fulfill({ json: kind === "episode" ? { version: 1, data: {
      assets: [{ id: "C01", name: "阿青", type: "character", path: "/files/p-rich/asset.svg", status: "ready" }],
      segments: [{ segment_id: "S01", scene: "天台", duration: 5, original_script_text: "阿青看向远方", asset_ids: ["C01"] }],
    } } : { version: 1, data: { prompts: [{ segment_id: "S01", order: 1, scene: "天台", duration: 5, prompt: "阿青看向远方" }] } } });
  });
  await page.route("**/files/p-rich/*.svg*", route => route.fulfill({ contentType: "image/svg+xml", body: svg }));
  await page.route("**/files/p-rich/edited.png*", route => route.fulfill({ contentType: "image/svg+xml", body: svg }));
  await page.route("**/files/p-rich/workflow.png*", route => route.fulfill({ contentType: "image/svg+xml", body: svg }));
  await page.route("**/api/projects/p-rich/upload-image", route => rejectUpload
    ? route.fulfill({ status: 422, json: { detail: "测试拒绝替换" } })
    : route.fulfill({ json: { url: "/files/p-rich/edited.png" } }));
  await page.route("**/api/projects/p-rich/storyboard**", async route => {
    if (route.request().method() === "PUT") storyboard = route.request().postDataJSON();
    await route.fulfill({ json: route.request().method() === "PUT" ? { ok: true } : storyboard });
  });
  await page.route("**/api/projects/p-rich/storyboard/runninghub-workflow-run", async route => {
    workflowRequest = route.request().postDataJSON();
    await route.fulfill({ json: { job_id: "job-workflow" } });
  });
  await page.route("**/api/jobs/job-workflow", route => route.fulfill({ json: workflowTerminal
    ? workflowOutcome === "success"
      ? {
          id: "job-workflow", kind: "runninghub_workflow", status: "success", error: null,
          result: { stage: "done", runninghub_task_id: "rh-task-1", outputs: [{ url: "/files/p-rich/workflow.png", mediaType: "image", outputType: "png" }] },
        }
      : { id: "job-workflow", kind: "runninghub_workflow", status: "failed", error: "测试工作流执行失败", result: { stage: "failed" } }
    : { id: "job-workflow", kind: "runninghub_workflow", status: "running", error: null, result: { stage: "processing" } } }));
  return {
    readStoryboard: () => storyboard,
    readWorkflowRequest: () => workflowRequest,
    releaseWorkflow: (outcome: "success" | "failed" = "success") => { workflowOutcome = outcome; workflowTerminal = true; },
  };
}

test("rich image and video nodes persist model, duration, audio and edited media", async ({ page }) => {
  test.setTimeout(60_000);
  await page.setViewportSize({ width: 1440, height: 1100 });
  const pageErrors: string[] = [];
  page.on("pageerror", error => pageErrors.push(error.message));
  const { readStoryboard } = await richCanvasFixture(page);
  await page.goto("/projects/p-rich/storyboard");

  const imageNode = page.locator(".react-flow__node-storyboardNode").first();
  await expect(imageNode).toBeVisible();
  await imageNode.click();
  const mediaAction = imageNode.getByRole("button", { name: "预览镜头一" });
  const actionBox = await mediaAction.boundingBox();
  const actionIconBox = await mediaAction.locator("svg").boundingBox();
  expect(actionBox?.width).toBeCloseTo(30, 0);
  expect(actionBox?.height).toBeCloseTo(30, 0);
  expect(actionIconBox?.width).toBeCloseTo(14, 0);
  await imageNode.getByRole("combobox", { name: "图片生成模型" }).selectOption("runninghub");
  await imageNode.getByRole("button", { name: "模型详情" }).click();
  await expect(imageNode.locator(".canvas-model-details").getByText("使用项目里已经配置的 RunningHub 图片工作流。", { exact: true })).toBeVisible();
  await page.screenshot({ path: "../test-results/rich-canvas-node-settings.png", fullPage: true });

  await imageNode.getByRole("button", { name: "编辑镜头一" }).click();
  const editor = page.getByRole("dialog", { name: /编辑图片/ });
  await expect(editor).toBeVisible();
  await editor.locator(".canvas-image-editor-controls .ant-select").first().click();
  await page.locator(".ant-select-item-option").filter({ hasText: /^1:1$/ }).click();
  await editor.getByRole("textbox", { name: "图片文字标注" }).fill("表情参考");
  await editor.getByRole("button", { name: "保存为当前版本" }).click();
  await expect(editor).toBeHidden();

  const videoNode = page.locator(".react-flow__node-videoNode").first();
  await page.locator(".react-flow__pane").click({ position: { x: 12, y: 12 } });
  await videoNode.click();
  await videoNode.getByRole("combobox", { name: "视频生成模型" }).selectOption("runninghub-cn-wan-3.0");
  await videoNode.getByRole("combobox", { name: "视频生成分辨率" }).selectOption("1080p");
  await videoNode.getByRole("combobox", { name: "视频生成时长" }).selectOption("30");
  await videoNode.getByRole("checkbox", { name: /同步生成声音/ }).uncheck();

  await expect.poll(() => {
    const nodes = readStoryboard().nodes || [];
    return {
      image: nodes.find((node: any) => node.id === "S01")?.data,
      video: nodes.find((node: any) => node.id === "video-S01")?.data,
    };
  }).toMatchObject({
    image: { model: "runninghub", imageUrl: "/files/p-rich/edited.png" },
    video: { model: "runninghub-cn-wan-3.0", resolution: "1080p", duration: 30, generateAudio: false },
  });
  expect(pageErrors).toEqual([]);
});

test("RunningHub workflow node persists dynamic parameters and renders returned media", async ({ page }) => {
  test.setTimeout(60_000);
  await page.setViewportSize({ width: 1440, height: 1100 });
  const pageErrors: string[] = [];
  page.on("pageerror", error => pageErrors.push(error.message));
  const { readStoryboard, readWorkflowRequest, releaseWorkflow } = await richCanvasFixture(page);
  await page.goto("/projects/p-rich/storyboard");

  await page.getByRole("button", { name: "添加 RunningHub 工作流节点" }).click();
  const workflowNode = page.locator(".react-flow__node-runninghubWorkflowNode").first();
  await expect(workflowNode).toBeVisible();
  const workflowCard = workflowNode.getByTestId("runninghub-workflow-card");
  const cardBox = await workflowCard.boundingBox();
  expect(cardBox?.width).toBeCloseTo(352, 0);
  const markBox = await workflowNode.locator(".runninghub-workflow-mark").boundingBox();
  const runBox = await workflowNode.getByRole("button", { name: "运行 RunningHub 工作流" }).boundingBox();
  expect(markBox?.width).toBeCloseTo(30, 0);
  expect(markBox?.height).toBeCloseTo(30, 0);
  expect(runBox?.width).toBeCloseTo(32, 0);
  expect(runBox?.height).toBeCloseTo(32, 0);

  const renameButton = workflowNode.getByRole("button", { name: /重命名 RunningHub 工作流/ });
  await renameButton.focus();
  expect(Number.parseFloat(await renameButton.evaluate((element) => getComputedStyle(element).outlineWidth))).toBeGreaterThanOrEqual(2);
  await page.keyboard.press("F2");
  const nameInput = workflowNode.getByRole("textbox", { name: "工作流节点名称" });
  await nameInput.fill("角色光效工作流");
  await page.keyboard.press("Enter");
  await expect(workflowNode.getByRole("button", { name: "重命名 角色光效工作流" })).toBeVisible();
  await workflowNode.getByRole("textbox", { name: "Workflow ID" }).fill("1980468315921559554");
  await workflowNode.getByRole("textbox", { name: "工作流提示词" }).fill("原创蓝色发光圆点");
  await workflowNode.getByRole("textbox", { name: "参数 1 Node ID" }).fill("6");
  await workflowCard.screenshot({ path: "../test-results/runninghub-workflow-config.png" });
  await workflowNode.getByRole("button", { name: "运行 RunningHub 工作流" }).click();
  await page.getByRole("button", { name: "确认运行" }).click();
  await expect(page.getByRole("dialog", { name: /确认运行 RunningHub 工作流/ })).toBeHidden();
  await expect(workflowCard).toHaveAttribute("aria-busy", "true");
  await workflowCard.screenshot({ path: "../test-results/runninghub-workflow-loading.png" });

  await expect.poll(() => readWorkflowRequest()).toMatchObject({
    mode: "workflow",
    resource_id: "1980468315921559554",
    prompt: "原创蓝色发光圆点",
    parameters: [{ nodeId: "6", fieldName: "text", valueSource: "prompt", valueType: "string" }],
  });
  releaseWorkflow();
  await expect(workflowNode.getByAltText("工作流输出")).toBeVisible();
  await workflowNode.getByAltText("工作流输出").scrollIntoViewIfNeeded();
  await workflowCard.screenshot({ path: "../test-results/runninghub-workflow-output.png" });
  await page.screenshot({ path: "../test-results/runninghub-workflow-node.png", fullPage: true });
  await expect.poll(() => readStoryboard().nodes.find((node: any) => node.type === "runninghubWorkflowNode")?.data).toMatchObject({
    name: "角色光效工作流",
    resourceId: "1980468315921559554",
    status: "ready",
    primaryMediaType: "image",
    primaryUrl: "/files/p-rich/workflow.png",
  });
  expect(pageErrors).toEqual([]);
});

test("RunningHub workflow node exposes a recoverable failed state", async ({ page }) => {
  test.setTimeout(60_000);
  await page.setViewportSize({ width: 1440, height: 1000 });
  const pageErrors: string[] = [];
  page.on("pageerror", error => pageErrors.push(error.message));
  const { releaseWorkflow } = await richCanvasFixture(page);
  await page.goto("/projects/p-rich/storyboard");
  await page.getByRole("button", { name: "添加 RunningHub 工作流节点" }).click();
  const workflowNode = page.locator(".react-flow__node-runninghubWorkflowNode").first();
  await workflowNode.getByRole("textbox", { name: "Workflow ID" }).fill("1980468315921559554");
  await workflowNode.getByRole("textbox", { name: "参数 1 Node ID" }).fill("6");
  await workflowNode.getByRole("button", { name: "运行 RunningHub 工作流" }).click();
  await page.getByRole("button", { name: "确认运行" }).click();
  await expect(page.getByRole("dialog", { name: /确认运行 RunningHub 工作流/ })).toBeHidden();
  await expect(workflowNode.getByTestId("runninghub-workflow-card")).toHaveAttribute("aria-busy", "true");
  releaseWorkflow("failed");
  await expect(workflowNode.getByRole("alert")).toContainText("测试工作流执行失败");
  await workflowNode.getByRole("alert").scrollIntoViewIfNeeded();
  await workflowNode.getByTestId("runninghub-workflow-card").screenshot({ path: "../test-results/runninghub-workflow-error.png" });
  await expect(workflowNode.getByRole("status")).toContainText("失败");
  await expect(workflowNode.getByRole("button", { name: "运行 RunningHub 工作流" })).toBeEnabled();
  expect(pageErrors).toEqual([]);
});

test("image editor reports an upload failure and stays recoverable", async ({ page }) => {
  const pageErrors: string[] = [];
  page.on("pageerror", error => pageErrors.push(error.message));
  await richCanvasFixture(page, true);
  await page.goto("/projects/p-rich/storyboard");
  const imageNode = page.locator(".react-flow__node-storyboardNode").first();
  await imageNode.click();
  await imageNode.getByRole("button", { name: "编辑镜头一" }).click();
  const editor = page.getByRole("dialog", { name: /编辑图片/ });
  await editor.getByRole("button", { name: "保存为当前版本" }).click();
  await expect(page.getByText("测试拒绝替换").first()).toBeVisible();
  await expect(editor).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(editor).toBeHidden();
  expect(pageErrors).toEqual([]);
});

test("rich node settings remain usable at a narrow desktop viewport", async ({ page }) => {
  const pageErrors: string[] = [];
  page.on("pageerror", error => pageErrors.push(error.message));
  await page.setViewportSize({ width: 720, height: 900 });
  await richCanvasFixture(page);
  await page.goto("/projects/p-rich/storyboard");
  const videoNode = page.locator(".react-flow__node-videoNode").first();
  await videoNode.click();
  await expect(videoNode.getByRole("combobox", { name: "视频生成模型" })).toBeVisible();
  await videoNode.getByRole("button", { name: "模型详情" }).focus();
  await page.keyboard.press("Enter");
  await expect(videoNode.getByText("模型详情")).toHaveAttribute("aria-expanded", "true");
  await page.getByRole("button", { name: "添加 RunningHub 工作流节点" }).click();
  const workflowNode = page.locator(".react-flow__node-runninghubWorkflowNode").first();
  await expect(workflowNode.getByRole("textbox", { name: "Workflow ID" })).toBeVisible();
  const workflowBox = await workflowNode.getByTestId("runninghub-workflow-card").boundingBox();
  expect(workflowBox?.x).toBeGreaterThanOrEqual(0);
  expect(workflowBox?.y).toBeGreaterThanOrEqual(0);
  expect((workflowBox?.x || 0) + (workflowBox?.width || 0)).toBeLessThanOrEqual(720);
  await expect(page.locator(".react-flow__minimap")).toBeHidden();
  await page.screenshot({ path: "../test-results/rich-canvas-narrow.png", fullPage: true });
  expect(pageErrors).toEqual([]);
});
