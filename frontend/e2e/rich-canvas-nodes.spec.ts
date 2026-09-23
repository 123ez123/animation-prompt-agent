import { expect, Page, test } from "@playwright/test";

const auth = { user: { id: "u1", username: "tester", name: "测试用户", role: "producer", active: true } };
const project = { id: "p-rich", name: "富节点交互验证", created_at: "" };
const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360"><rect width="640" height="360" fill="#243b55"/><circle cx="320" cy="180" r="90" fill="#c5f955"/></svg>';
const workflowApiJson = JSON.stringify({
  "4": { class_type: "CheckpointLoaderSimple", inputs: { ckpt_name: "animation.safetensors" }, _meta: { title: "基础模型" } },
  "6": { class_type: "CLIPTextEncode", inputs: { text: "默认提示词", clip: ["4", 1] }, _meta: { title: "正向提示词" } },
  "9": { class_type: "LoadImage", inputs: { image: "reference.png", upload: "image" }, _meta: { title: "参考图片" } },
});

async function richCanvasFixture(page: Page, rejectUpload = false, emulateServerSideJobMutation = false) {
  let workflowRequest: any = null;
  let imageRenderRequest: any = null;
  let workflowTerminal = false;
  let workflowOutcome: "success" | "failed" = "success";
  let storyboardVersion = 1;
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
    if (route.request().method() === "PUT") {
      if (emulateServerSideJobMutation) {
        const expectedVersion = Number(new URL(route.request().url()).searchParams.get("expected_version"));
        if (expectedVersion !== storyboardVersion) {
          await route.fulfill({ status: 409, json: { detail: `画布已被其他页面更新（当前版本 ${storyboardVersion}）` } });
          return;
        }
      }
      storyboard = route.request().postDataJSON();
      storyboardVersion += 1;
      await route.fulfill({ json: { ok: true, version: storyboardVersion } });
      return;
    }
    await route.fulfill({ json: { ...storyboard, _version: storyboardVersion } });
  });
  await page.route("**/api/projects/p-rich/storyboard/render", async route => {
    imageRenderRequest = route.request().postDataJSON();
    if (emulateServerSideJobMutation) {
      storyboard = {
        ...storyboard,
        nodes: storyboard.nodes.map((node: any) => node.id === imageRenderRequest.segment_id
          ? { ...node, data: { ...node.data, renderJobId: "job-image-tools", status: "generating" } }
          : node),
      };
      storyboardVersion += 1;
    }
    await route.fulfill({ json: { job_id: "job-image-tools" } });
  });
  await page.route("**/api/jobs/job-image-tools", route => route.fulfill({ json: {
    id: "job-image-tools", kind: "storyboard_render", status: "running", error: null, result: { stage: "processing" },
  } }));
  await page.route("**/api/projects/p-rich/storyboard/runninghub-workflow-run", async route => {
    workflowRequest = route.request().postDataJSON();
    if (emulateServerSideJobMutation) {
      storyboard = {
        ...storyboard,
        nodes: storyboard.nodes.map((node: any) => node.id === workflowRequest.node_id
          ? { ...node, data: { ...node.data, renderJobId: "job-workflow", status: "generating" } }
          : node),
      };
      storyboardVersion += 1;
    }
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
    readImageRenderRequest: () => imageRenderRequest,
    readWorkflowRequest: () => workflowRequest,
    releaseWorkflow: (outcome: "success" | "failed" = "success") => {
      workflowOutcome = outcome;
      workflowTerminal = true;
      if (outcome === "success") {
        storyboard = {
          ...storyboard,
          nodes: storyboard.nodes.map((node: any) => node.type === "runninghubWorkflowNode"
            ? {
                ...node,
                data: {
                  ...node.data,
                  status: "ready",
                  renderJobId: null,
                  runningHubTaskId: "rh-task-1",
                  outputs: [{ url: "/files/p-rich/workflow.png", mediaType: "image", outputType: "png" }],
                  primaryUrl: "/files/p-rich/workflow.png",
                  primaryMediaType: "image",
                },
              }
            : node),
        };
        storyboardVersion += 1;
      }
    },
  };
}

test("image node saves a newly added tool before the backend claims the render job", async ({ page }) => {
  test.setTimeout(60_000);
  await page.setViewportSize({ width: 1440, height: 1100 });
  const { readStoryboard, readImageRenderRequest } = await richCanvasFixture(page, false, true);
  await page.goto("/projects/p-rich/storyboard");

  const imageNode = page.locator(".react-flow__node-storyboardNode").first();
  await imageNode.click();
  await imageNode.getByTestId("image-node-tool-panel").getByRole("button", { name: /添加生成前处理/ }).click();
  await imageNode.getByRole("button", { name: /重新生成/ }).click();

  await expect.poll(() => readImageRenderRequest()).not.toBeNull();
  expect(readImageRenderRequest().prompt).toContain("电影质感：");
  await expect.poll(() => readStoryboard().nodes[0].data.imageTools).toHaveLength(1);
  await page.reload();
  await imageNode.click();
  await expect(imageNode.getByTestId("image-node-tool-panel").locator(".image-node-tool")).toHaveCount(1);
});

test("image node composes model capabilities and ordered tools into the real render request", async ({ page }) => {
  test.setTimeout(60_000);
  await page.setViewportSize({ width: 1440, height: 1100 });
  const pageErrors: string[] = [];
  page.on("pageerror", error => pageErrors.push(error.message));
  const { readStoryboard, readImageRenderRequest } = await richCanvasFixture(page);
  await page.goto("/projects/p-rich/storyboard");

  const imageNode = page.locator(".react-flow__node-storyboardNode").first();
  await imageNode.click();
  await expect(imageNode.getByLabel("当前模型能力")).toContainText("项目设置");
  await expect(imageNode.getByLabel("当前模型能力")).toContainText("继承项目能力");
  await imageNode.getByRole("combobox", { name: "图片生成模型" }).selectOption("openai");
  await expect(imageNode.getByLabel("当前模型能力")).toContainText("OpenAI");
  await expect(imageNode.getByLabel("当前模型能力")).toContainText("最多 14 图");
  await imageNode.getByRole("combobox", { name: "图片生成比例" }).selectOption("4:3");

  const toolPanel = imageNode.getByTestId("image-node-tool-panel");
  await toolPanel.getByRole("button", { name: /添加生成前处理/ }).click();
  await expect(toolPanel.locator(".image-node-tool")).toHaveCount(1);
  await toolPanel.getByRole("combobox", { name: "电影质感强度" }).selectOption("strong");
  const addTool = toolPanel.getByRole("button", { name: "添加图片节点工具" });
  await addTool.focus();
  await page.keyboard.press("Enter");
  await page.getByText("角色一致性", { exact: true }).last().click();
  await expect(toolPanel.locator(".image-node-tool")).toHaveCount(2);
  await expect(toolPanel.getByText("角色处理")).toBeVisible();
  const characterSwitch = toolPanel.getByRole("switch", { name: "停用角色一致性" });
  await characterSwitch.click();
  await expect(toolPanel.getByRole("switch", { name: "启用角色一致性" })).toHaveAttribute("aria-checked", "false");
  await toolPanel.getByRole("switch", { name: "启用角色一致性" }).click();
  await toolPanel.getByRole("button", { name: "上移角色一致性" }).click();
  await expect(toolPanel.locator(".image-node-tool").first()).toContainText("角色一致性");
  await page.mouse.move(1200, 1000);
  await expect(page.locator(".ant-tooltip:visible")).toHaveCount(0);
  await imageNode.screenshot({ path: "../test-results/image-node-model-tools.png" });

  await expect.poll(() => readStoryboard().nodes.find((node: any) => node.id === "S01")?.data).toMatchObject({
    model: "openai",
    ratio: "4:3",
    imageTools: [
      { type: "character_consistency", enabled: true, strength: "balanced" },
      { type: "cinematic_finish", enabled: true, strength: "strong" },
    ],
  });
  await page.reload();
  await imageNode.click();
  await expect(imageNode.getByRole("combobox", { name: "图片生成模型" })).toHaveValue("openai");
  await expect(toolPanel.locator(".image-node-tool").first()).toContainText("角色一致性");
  await expect(toolPanel.getByRole("combobox", { name: "电影质感强度" })).toHaveValue("strong");

  await imageNode.getByRole("button", { name: /重新生成/ }).click();
  await expect.poll(() => readImageRenderRequest()).not.toBeNull();
  expect(readImageRenderRequest()).toMatchObject({ model: "openai", ratio: "4:3" });
  expect(readImageRenderRequest().prompt).toContain("阿青看向远方");
  expect(readImageRenderRequest().prompt).toContain("[节点工具执行要求]");
  expect(readImageRenderRequest().prompt).toContain("角色一致性：严格保持参考图中角色");
  expect(readImageRenderRequest().prompt).toContain("电影质感：高完成度电影画面");
  expect(readImageRenderRequest().prompt.indexOf("角色一致性：")).toBeLessThan(readImageRenderRequest().prompt.indexOf("电影质感："));

  expect(pageErrors).toEqual([]);
});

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
  const { readStoryboard, readWorkflowRequest, releaseWorkflow } = await richCanvasFixture(page, false, true);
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

test("RunningHub workflow imports an API JSON catalog and reuses a personal template", async ({ page }) => {
  test.setTimeout(60_000);
  await page.setViewportSize({ width: 1440, height: 1100 });
  const pageErrors: string[] = [];
  page.on("pageerror", error => pageErrors.push(error.message));
  const { readStoryboard } = await richCanvasFixture(page);
  await page.goto("/projects/p-rich/storyboard");

  await page.getByRole("button", { name: "添加 RunningHub 工作流节点" }).click();
  const firstNode = page.locator(".react-flow__node-runninghubWorkflowNode").first();
  await firstNode.getByLabel("选择工作流 API JSON 文件").setInputFiles({ name: "portrait-api.json", mimeType: "application/json", buffer: Buffer.from(workflowApiJson) });
  await expect(firstNode.getByRole("status").filter({ hasText: "portrait-api.json" })).toContainText("3 个字段");
  await expect(firstNode.getByText("已识别 3 个节点、3 个可配置字段。")).toBeVisible();
  const importedRows = firstNode.getByTestId("workflow-parameter-row");
  await expect(importedRows).toHaveCount(2);
  await expect(importedRows.nth(0).locator(".ant-select-selection-item").nth(0)).toContainText("6");
  await expect(importedRows.nth(0).locator(".ant-select-selection-item").nth(1)).toContainText("text");
  await expect(importedRows.nth(1).locator(".ant-select-selection-item").nth(0)).toContainText("9");
  await expect(importedRows.nth(1).locator(".ant-select-selection-item").nth(1)).toContainText("image");
  await firstNode.getByRole("button", { name: "添加工作流参数" }).click();
  await expect(firstNode.getByTestId("workflow-parameter-row")).toHaveCount(3);
  await expect(firstNode.getByTestId("workflow-parameter-row").nth(2).locator(".ant-select-selection-item").nth(0)).toContainText("4");

  await firstNode.getByRole("textbox", { name: "Workflow ID" }).fill("1980468315921559554");
  await firstNode.getByRole("textbox", { name: "工作流提示词" }).fill("角色肖像，电影光效");
  await expect(firstNode.getByRole("button", { name: "运行 RunningHub 工作流" })).toBeDisabled();
  await expect(firstNode.getByText("请选择上游素材")).toBeVisible();
  await firstNode.getByRole("button", { name: /访问密码/ }).click();
  await firstNode.getByLabel("工作流访问密码").fill("do-not-store-this-secret");
  await firstNode.getByRole("button", { name: "保存个人工作流模板" }).click();
  const saveDialog = page.getByRole("dialog", { name: "保存个人工作流模板" });
  await saveDialog.getByRole("textbox", { name: "个人工作流模板名称" }).fill("人物肖像工作流");
  await saveDialog.getByRole("button", { name: "保存模板" }).click();
  await expect(saveDialog).toBeHidden();
  await expect(firstNode.getByText("个人模板“人物肖像工作流”已保存在当前浏览器。")).toBeVisible();
  const savedTemplateJson = await page.evaluate(() => localStorage.getItem("animation-prompt-agent:runninghub-workflow-templates:v1"));
  expect(savedTemplateJson).toContain("人物肖像工作流");
  expect(savedTemplateJson).not.toContain("do-not-store-this-secret");

  await page.getByRole("button", { name: "添加 RunningHub 工作流节点" }).click();
  const secondNode = page.locator(".react-flow__node-runninghubWorkflowNode").last();
  await secondNode.getByRole("button", { name: /访问密码/ }).click();
  await secondNode.getByLabel("工作流访问密码").fill("old-node-secret");
  await secondNode.getByRole("combobox", { name: "个人工作流模板" }).click();
  await page.locator(".ant-select-item-option").filter({ hasText: "人物肖像工作流" }).click();
  await expect(secondNode.getByRole("textbox", { name: "Workflow ID" })).toHaveValue("1980468315921559554");
  await expect(secondNode.getByRole("textbox", { name: "工作流提示词" })).toHaveValue("角色肖像，电影光效");
  await expect(secondNode.getByRole("status").filter({ hasText: "portrait-api.json" })).toBeVisible();
  await expect(secondNode.getByLabel("工作流访问密码")).toHaveCount(0);
  await secondNode.getByRole("button", { name: /访问密码/ }).click();
  await expect(secondNode.getByLabel("工作流访问密码")).toHaveValue("");
  await secondNode.getByRole("button", { name: /访问密码/ }).click();
  await expect(page.locator(".ant-select-dropdown:visible")).toHaveCount(0);
  await secondNode.getByTestId("runninghub-workflow-card").screenshot({ path: "../test-results/runninghub-workflow-template.png" });

  await expect.poll(() => {
    const importedNodes = readStoryboard().nodes.filter((node: any) => node.type === "runninghubWorkflowNode");
    return importedNodes.at(-1)?.data;
  }).toMatchObject({
    name: "人物肖像工作流",
    resourceId: "1980468315921559554",
    workflowSourceName: "portrait-api.json",
    parameterCatalog: [
      { nodeId: "4", fieldName: "ckpt_name" },
      { nodeId: "6", fieldName: "text" },
      { nodeId: "9", fieldName: "image" },
    ],
  });
  await secondNode.getByRole("button", { name: "删除个人工作流模板" }).click();
  const deleteDialog = page.getByRole("dialog", { name: /删除模板“人物肖像工作流”/ });
  await deleteDialog.getByRole("button", { name: /取\s*消/ }).click();
  await expect(deleteDialog).toBeHidden();
  expect(await page.evaluate(() => localStorage.getItem("animation-prompt-agent:runninghub-workflow-templates:v1"))).toContain("人物肖像工作流");
  await secondNode.getByRole("button", { name: "删除个人工作流模板" }).click();
  await page.getByRole("dialog", { name: /删除模板“人物肖像工作流”/ }).getByRole("button", { name: /删\s*除/ }).click();
  await expect(page.getByRole("dialog", { name: /删除模板“人物肖像工作流”/ })).toBeHidden();
  expect(await page.evaluate(() => localStorage.getItem("animation-prompt-agent:runninghub-workflow-templates:v1"))).not.toContain("人物肖像工作流");
  expect(pageErrors).toEqual([]);
});

test("RunningHub workflow import rejects broken and non-API JSON without losing the node", async ({ page }) => {
  await page.setViewportSize({ width: 1200, height: 900 });
  const pageErrors: string[] = [];
  page.on("pageerror", error => pageErrors.push(error.message));
  await richCanvasFixture(page);
  await page.goto("/projects/p-rich/storyboard");
  await page.getByRole("button", { name: "添加 RunningHub 工作流节点" }).click();
  const workflowNode = page.locator(".react-flow__node-runninghubWorkflowNode").first();
  const fileInput = workflowNode.getByLabel("选择工作流 API JSON 文件");

  await fileInput.setInputFiles({ name: "broken.json", mimeType: "application/json", buffer: Buffer.from("{broken") });
  await expect(workflowNode.getByRole("alert")).toContainText("JSON 文件无法解析");
  await fileInput.setInputFiles({ name: "ui-workflow.json", mimeType: "application/json", buffer: Buffer.from(JSON.stringify({ nodes: [] })) });
  await expect(workflowNode.getByRole("alert")).toContainText("API Format");
  await expect(workflowNode.getByRole("textbox", { name: "Workflow ID" })).toBeVisible();
  await workflowNode.getByTestId("runninghub-workflow-card").screenshot({ path: "../test-results/runninghub-workflow-import-error.png" });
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
  await workflowNode.getByRole("textbox", { name: "工作流提示词" }).fill("失败状态验证");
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
  const imageNode = page.locator(".react-flow__node-storyboardNode").first();
  await imageNode.click();
  await expect(imageNode.getByTestId("image-node-tool-panel")).toBeVisible();
  await expect(page.locator(".canvas-node-inspector")).toBeHidden();
  const imageBox = await imageNode.boundingBox();
  expect(imageBox?.x).toBeGreaterThanOrEqual(0);
  expect((imageBox?.x || 0) + (imageBox?.width || 0)).toBeLessThanOrEqual(720);
  await page.screenshot({ path: "../test-results/image-node-tools-narrow.png", fullPage: true });
  await page.locator(".react-flow__pane").click({ position: { x: 12, y: 12 } });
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
