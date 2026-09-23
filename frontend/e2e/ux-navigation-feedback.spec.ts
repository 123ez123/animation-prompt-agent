import { expect, Page, test } from "@playwright/test";

const auth = { user: { id: "u1", username: "tester", name: "测试用户", role: "producer", active: true } };
const project = { id: "p1", name: "体验审计项目", created_at: "2026-08-27T00:00:00" };

async function baseFixture(page: Page, jobs: any[] = []) {
  await page.route("**/api/auth/me", route => route.fulfill({ json: auth }));
  await page.route("**/api/projects/folders", route => route.fulfill({ json: [] }));
  await page.route("**/api/projects", route => route.fulfill({ json: [project] }));
  await page.route("**/api/projects/p1", route => route.fulfill({ json: project }));
  await page.route("**/api/logs**", route => route.fulfill({ json: [] }));
  await page.route("**/api/jobs?**", route => route.fulfill({ json: jobs }));
  await page.route("**/api/projects/p1/continuous-storyboard", route => route.fulfill({ json: { data: { groups: [], status: "draft" }, version: 1 } }));
}

test("every core workflow page has a discoverable sidebar entry", async ({ page }) => {
  await baseFixture(page);
  await page.goto("/projects/p1/continuous-storyboard");
  await expect(page.getByRole("menuitem", { name: /连续分镜/ })).toBeVisible();
  await page.getByRole("menuitem", { name: /连续分镜/ }).click();
  await expect(page).toHaveURL(/\/projects\/p1\/continuous-storyboard$/);
});

test("completed task offers a direct return to its business result", async ({ page }) => {
  await baseFixture(page, [{
    id: "job-success",
    project_id: "p1",
    kind: "continuous_storyboard_render_group",
    status: "success",
    result: { group_id: "G001", mode: "color" },
    created_at: "2026-08-27T00:00:00",
  }]);
  await page.goto("/projects/p1/analyze");
  await page.getByRole("button", { name: "任务中心" }).click();
  await page.getByRole("button", { name: "查看结果" }).click();
  await expect(page).toHaveURL(/\/projects\/p1\/continuous-storyboard$/);
});

test("leaving an edited prompt commits the latest text before navigation", async ({ page }) => {
  await baseFixture(page);
  let savedText = "";
  await page.route("**/api/settings/video-prompt-skills", route => route.fulfill({ json: [{ id: "animation", name: "动画", description: "", content: "" }] }));
  await page.route("**/api/projects/p1/documents?**", route => {
    const kind = new URL(route.request().url()).searchParams.get("kind");
    route.fulfill({ json: kind === "prompts"
      ? { data: { prompts: [{ segment_id: "S01", order: 1, prompt: "旧提示词", scene: "公园", duration: 5 }] }, version: 1 }
      : { data: { skill_id: "animation" }, version: 1 } });
  });
  await page.route("**/api/projects/p1/documents", async route => {
    if (route.request().method() !== "PUT") return route.fallback();
    const body = route.request().postDataJSON();
    savedText = body.data.prompts[0].prompt;
    await route.fulfill({ json: { ok: true, version: 2 } });
  });

  await page.goto("/projects/p1/prompts");
  const editor = page.locator("textarea").first();
  await expect(editor).toBeVisible();
  await editor.fill("离开前必须保存的新提示词");
  await page.getByRole("menuitem", { name: /连续分镜/ }).click();
  await expect(page).toHaveURL(/\/projects\/p1\/continuous-storyboard$/);
  await expect.poll(() => savedText).toBe("离开前必须保存的新提示词");
});

for (const [name, error] of [
  ["provider authentication", "供应商鉴权失败（401）：请检查对应 API Key"],
  ["provider throttling", "供应商限流（429）：请稍后返回原入口重试"],
  ["provider timeout", "供应商查询超时：原任务 ID 已保留，可安全对账"],
  ["malformed provider payload", "供应商返回格式异常：未写入损坏结果"],
] as const) {
  test(`failed ${name} stays understandable and actionable`, async ({ page }) => {
    await baseFixture(page, [{ id: `job-${name}`, project_id: "p1", kind: "render_video", status: "failed", error, created_at: "2026-08-27T00:00:00" }]);
    await page.goto("/");
    await page.getByRole("button", { name: "任务中心" }).click();
    await expect(page.getByText(error)).toBeVisible();
    await expect(page.getByRole("button", { name: "返回入口" })).toBeVisible();
  });
}

test("task center remains inside a 1366x768 viewport at 125 percent equivalent", async ({ page }) => {
  await page.setViewportSize({ width: 1093, height: 614 });
  await baseFixture(page, [{ id: "job-small", project_id: "p1", kind: "render_storyboard", status: "running", progress: "正在查询供应商", created_at: "2026-08-27T00:00:00" }]);
  await page.goto("/");
  await page.getByRole("button", { name: "任务中心" }).click();
  const dialog = page.getByRole("dialog", { name: /任务中心/ });
  await expect(dialog).toBeVisible();
  const box = await dialog.boundingBox();
  expect(box).not.toBeNull();
  expect(box!.x).toBeGreaterThanOrEqual(0);
  expect(box!.y).toBeGreaterThanOrEqual(0);
  expect(box!.x + box!.width).toBeLessThanOrEqual(1093);
  expect(box!.y + box!.height).toBeLessThanOrEqual(614);
  await page.screenshot({ path: "test-results/ux-125pct-task-center.png", fullPage: true });
});
