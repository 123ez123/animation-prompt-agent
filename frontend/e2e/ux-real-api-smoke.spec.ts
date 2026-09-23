import { expect, test } from "@playwright/test";

test.describe.configure({ mode: "serial" });

test("real Chrome creates a synthetic project and completes the first paid analysis", async ({ page }) => {
  test.skip(process.env.REAL_UX_AUDIT !== "1", "explicit real-provider audit only");
  test.setTimeout(8 * 60_000);
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on("console", message => { if (message.type() === "error") consoleErrors.push(message.text()); });
  page.on("pageerror", error => pageErrors.push(error.message));

  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto("/projects/new");
  await expect(page.getByRole("heading", { name: "新建项目" })).toBeVisible();
  const suffix = Date.now().toString().slice(-8);
  await page.getByPlaceholder("例如：夏日回忆").fill(`UX审计合成项目-${suffix}`);
  await page.getByPlaceholder("例如：3D 动画 / 赛博朋克 / 水墨风").fill("简洁二维动画，柔和自然光");
  await page.getByPlaceholder(/01 小女孩家/).fill("01 公园长椅 外 日\n人物：阿青、机器人圆圆\n△阿青把一张纸飞机放在长椅上。\n阿青：圆圆，我们让它飞起来。\n△圆圆点头，轻轻托起纸飞机。\n");
  await page.getByRole("button", { name: "创建项目并开始分析" }).click();
  await expect(page).toHaveURL(/\/projects\/p_[^/]+\/analyze/);
  await expect(page.getByText("AI 正在分析剧本")).toBeVisible();
  await expect(page.getByText(/剧本分析已完成|剧本完整性校验已通过/).first()).toBeVisible({ timeout: 7 * 60_000 });
  await expect(page.getByText(/个段落/).first()).toBeVisible();
  await page.screenshot({ path: "test-results/ux-real-analysis-complete.png", fullPage: true });

  expect(pageErrors).toEqual([]);
  expect(consoleErrors.filter(item => !item.includes("favicon"))).toEqual([]);
});

test("real Chrome generates one minimum-spec synthetic asset image and keeps persistent feedback", async ({ page }) => {
  test.skip(process.env.REAL_UX_AUDIT !== "1" || !process.env.UX_PROJECT_ID, "explicit real-provider audit only");
  test.setTimeout(10 * 60_000);
  const pageErrors: string[] = [];
  page.on("pageerror", error => pageErrors.push(error.message));
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto(`/projects/${process.env.UX_PROJECT_ID}/assets`);
  await expect(page.getByRole("heading", { name: /资产设定/ })).toBeVisible();
  const generate = page.getByRole("button", { name: /AI 生成/ }).first();
  await expect(generate).toBeVisible();
  await generate.click();
  await expect(page.getByText("资产图片生成中").first()).toBeVisible();
  await expect(page.getByText("可离开页面，回来后状态会继续保留").first()).toBeVisible();
  await expect(page.getByRole("button", { name: /重新生成/ }).first()).toBeVisible({ timeout: 9 * 60_000 });
  const image = page.getByAltText("阿青");
  await expect(image).toBeVisible();
  await expect.poll(() => image.evaluate((element: HTMLImageElement) => element.naturalWidth), { timeout: 30_000 }).toBeGreaterThan(0);
  await page.reload();
  await expect(page.getByAltText("阿青")).toBeVisible();
  await page.screenshot({ path: "test-results/ux-real-asset-after-reload.png", fullPage: true });
  expect(pageErrors).toEqual([]);
});

test("real Chrome completes the synthetic director discussion and produces segment direction", async ({ page }) => {
  test.skip(process.env.REAL_UX_AUDIT !== "1" || !process.env.UX_PROJECT_ID, "explicit real-provider audit only");
  test.setTimeout(12 * 60_000);
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto(`/projects/${process.env.UX_PROJECT_ID}/director`);
  await expect(page.getByRole("heading", { name: /导演阐述/ })).toBeVisible();
  const openAssistant = page.getByRole("button", { name: /确认总阐述并打开导演助手|AI 帮我写分段阐述/ });
  await expect(openAssistant).toBeEnabled();
  await openAssistant.click();
  await expect(page.getByText("请先选择导演 Skill")).toBeVisible();
  const skill = page.getByRole("combobox");
  await skill.click();
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Enter");
  await page.getByRole("button", { name: "让导演阅读剧本与资产" }).click();
  const missingDialog = page.getByRole("dialog", { name: "关联资产还不完整" });
  await expect(missingDialog).toBeVisible({ timeout: 10_000 });
  await missingDialog.getByRole("button", { name: "仍然开始讨论" }).click();
  await expect(page.getByText("导演想法")).toBeVisible({ timeout: 5 * 60_000 });
  await page.getByRole("button", { name: "确认方向并生成" }).click();
  await page.getByRole("button", { name: "确认生成" }).click();
  await expect(page.getByText("分段导演阐述已生成")).toBeVisible({ timeout: 6 * 60_000 });
  await page.screenshot({ path: "test-results/ux-real-director-complete.png", fullPage: true });
});

test("real Chrome generates prompts and one minimum continuous-storyboard sheet", async ({ page }) => {
  test.skip(process.env.REAL_UX_AUDIT !== "1" || !process.env.UX_PROJECT_ID, "explicit real-provider audit only");
  test.setTimeout(18 * 60_000);
  const pid = process.env.UX_PROJECT_ID!;
  const pageErrors: string[] = [];
  page.on("pageerror", error => pageErrors.push(error.message));
  await page.setViewportSize({ width: 1366, height: 768 });

  await page.goto(`/projects/${pid}/prompts`);
  await expect(page.getByRole("heading", { name: /提示词生成/ })).toBeVisible();
  const promptComplete = page.getByText(/提示词已全部生成完成|最近一次提示词生成已完成/).first();
  if (!(await promptComplete.isVisible().catch(() => false))) {
    const generatePrompts = page.getByRole("button", { name: /生成提示词/ }).first();
    await expect(generatePrompts).toBeVisible();
    await generatePrompts.click();
  }
  await expect(promptComplete).toBeVisible({ timeout: 7 * 60_000 });

  await page.goto(`/projects/${pid}/continuous-storyboard`);
  await expect(page.getByRole("heading", { name: /连续分镜/ })).toBeVisible();
  const planButton = page.getByRole("button", { name: /自动规划本集/ }).last();
  if (await planButton.isVisible().catch(() => false)) {
    await planButton.click();
  }
  await expect(page.getByText(/G\d+ ·/).first()).toBeVisible({ timeout: 3 * 60_000 });
  const compile = page.getByRole("button", { name: /生成全部宫格提示词/ });
  if (await compile.isEnabled()) await compile.click();
  await expect(page.getByText("提示词可用").first()).toBeVisible({ timeout: 7 * 60_000 });
  const sheet = page.getByAltText(/连续多宫格分镜板/);
  if (!(await sheet.isVisible().catch(() => false))) await page.getByRole("button", { name: "生成此宫格" }).click();
  await expect(sheet).toBeVisible({ timeout: 10 * 60_000 });
  await page.reload();
  await expect(page.getByAltText(/连续多宫格分镜板/)).toBeVisible();
  await page.screenshot({ path: "test-results/ux-real-continuous-storyboard-after-reload.png", fullPage: true });
  expect(pageErrors).toEqual([]);
});

test("real Chrome generates one minimum music group and restores audio after reload", async ({ page }) => {
  test.skip(process.env.REAL_UX_AUDIT !== "1" || !process.env.UX_PROJECT_ID, "explicit real-provider audit only");
  test.setTimeout(20 * 60_000);
  const pid = process.env.UX_PROJECT_ID!;
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto(`/projects/${pid}/music`);
  await expect(page.getByRole("heading", { name: /AI 音乐/ })).toBeVisible();

  const generate = page.getByRole("button", { name: /生成当前段落/ });
  if (!(await generate.isVisible().catch(() => false))) {
    const analyze = page.getByRole("button", { name: /开始分析剧本/ });
    if (await analyze.isVisible().catch(() => false)) {
      await analyze.click();
      await expect(page.getByRole("button", { name: /生成全剧提示词/ })).toBeVisible({ timeout: 7 * 60_000 });
    }
    await page.getByRole("button", { name: /^.*生成全剧提示词$/ }).first().click();
    await expect(generate).toBeVisible({ timeout: 7 * 60_000 });
  }
  if (!(await page.locator("audio").first().isVisible().catch(() => false))) {
    await generate.click();
    await page.getByRole("button", { name: "确认生成", exact: true }).click();
  }
  await expect(page.locator("audio").first()).toBeVisible({ timeout: 12 * 60_000 });
  await page.reload();
  await expect(page.locator("audio").first()).toBeVisible();
  await page.screenshot({ path: "test-results/ux-real-music-after-reload.png", fullPage: true });
});

test("real Chrome loads connected canvas references and generates one minimum video", async ({ page }) => {
  test.skip(process.env.REAL_UX_AUDIT !== "1" || !process.env.UX_PROJECT_ID, "explicit real-provider audit only");
  test.setTimeout(20 * 60_000);
  const pid = process.env.UX_PROJECT_ID!;
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto(`/projects/${pid}/storyboard`);
  await expect(page.locator(".react-flow__node-storyboardNode").first()).toBeVisible({ timeout: 30_000 });
  await expect(page.locator(".react-flow__node-assetNode").first()).toBeVisible();
  const videoNode = page.locator(".react-flow__node-videoNode").first();
  await expect(videoNode).toBeVisible();
  await videoNode.click();
  await expect(page.getByText("视频节点", { exact: true }).first()).toBeVisible();
  const duration = page.locator('input[type="number"]').last();
  await duration.fill("3");
  await duration.blur();
  await expect(page.getByText(/上游参考素材：/)).toBeVisible();
  const generate = page.getByRole("button", { name: /生成视频|重新生成视频/ }).last();
  if ((await generate.textContent())?.includes("生成视频") && !(await generate.textContent())?.includes("重新")) {
    await generate.click();
    const confirm = page.getByRole("button", { name: /确认生成视频|确认生成/ }).last();
    await expect(confirm).toBeVisible();
    await confirm.click();
  }
  await expect(page.locator("video").first()).toBeVisible({ timeout: 15 * 60_000 });
  await page.reload();
  await expect(page.locator("video").first()).toBeVisible({ timeout: 30_000 });
  await page.screenshot({ path: "test-results/ux-real-canvas-video-after-reload.png", fullPage: true });
});
