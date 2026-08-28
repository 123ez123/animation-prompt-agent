import { expect, test } from "@playwright/test";

const user = { user: { id: "u1", username: "tester", name: "测试用户", role: "producer", active: true, created_at: "", updated_at: "" } };
const project = { id: "p1", name: "图片恢复验证", visual_style: "", target_model: "", script_text: "", created_at: "" };

test("background image success is persisted and remains visible after a browser refresh", async ({ page }) => {
  let assetReads = 0;
  let jobReads = 0;
  await page.route("**/api/auth/me", route => route.fulfill({ json: user }));
  await page.route("**/api/projects/p1", route => route.fulfill({ json: project }));
  await page.route("**/api/projects/p1/documents?kind=episode", route => route.fulfill({ json: { data: { assets: [] }, version: 1 } }));
  await page.route("**/api/settings/asset-style-skills", route => route.fulfill({ json: [] }));
  await page.route("**/api/projects/p1/global-visual-direction", route => route.fulfill({ json: { data: {} } }));
  await page.route("**/files/p1/assets/xiaoyu.png*", route => route.fulfill({
    contentType: "image/svg+xml",
    body: '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360"><defs><linearGradient id="g"><stop stop-color="#16243b"/><stop offset="1" stop-color="#8bd3ff"/></linearGradient></defs><rect width="640" height="360" fill="url(#g)"/><circle cx="320" cy="138" r="58" fill="#ffe0bd"/><path d="M220 350 Q240 215 320 215 Q400 215 420 350" fill="#24364f"/><text x="320" y="330" text-anchor="middle" fill="white" font-size="28">小雨 · 已持久化资产图</text></svg>',
  }));
  await page.route("**/api/jobs/**", route => {
    jobReads += 1;
    if (jobReads === 1) {
      route.fulfill({ status: 503, json: { detail: "temporary provider query failure" } });
      return;
    }
    const status = jobReads === 2 ? "running" : "success";
    route.fulfill({ json: { id: "job-image-1", status, result: status === "success" ? { stage: "done", asset: {
      id: "C01", name: "小雨", type: "character", notes: "主角", status: "ready", path: "/files/p1/assets/xiaoyu.png", generation_status: "ready", renderJobId: "", generation_error: "",
    } } : { stage: "polling" } } });
  });
  await page.route("**/api/projects/p1/assets", route => {
    assetReads += 1;
    // React mounts may read the asset list more than once; keep the durable
    // job-backed state until the polling path has observed its completion.
    const completed = assetReads > 3;
    route.fulfill({ json: [{
      id: "C01", name: "小雨", type: "character", notes: "主角", status: completed ? "ready" : "pending",
      path: completed ? "/files/p1/assets/xiaoyu.png" : "", generation_status: completed ? "ready" : "generating",
      renderJobId: completed ? "" : "job-image-1", generation_error: "",
    }] });
  });

  await page.goto("/projects/p1/assets");
  await expect(page.getByText("资产图片生成中").first()).toBeVisible();
  await expect.poll(() => jobReads, { timeout: 12_000 }).toBeGreaterThan(2);
  await expect(page.getByRole("textbox", { name: "资产名称" })).toHaveValue("小雨");
  await expect(page.getByRole("button", { name: "重新生成" })).toBeVisible();
  await expect(page.getByAltText("小雨")).toBeVisible();
  await expect(page.getByRole("button", { name: "查看 小雨 原图" })).toHaveCount(2);
  await expect(page.getByRole("button", { name: "查看 小雨 的历史版本" })).toBeVisible();
  await expect(page.getByRole("button", { name: "编辑 小雨 的提示词" })).toBeVisible();
  await expect.poll(() => page.getByAltText("小雨").evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(0);
  await page.screenshot({ path: "test-results/asset-persisted-before-reload.png", fullPage: true });

  await page.reload();
  await expect(page.getByRole("textbox", { name: "资产名称" })).toHaveValue("小雨");
  await expect(page.getByRole("button", { name: "重新生成" })).toBeVisible();
  await expect(page.getByText("资产图片生成中")).toHaveCount(0);
  await expect(page.getByAltText("小雨")).toBeVisible();
  await expect.poll(() => page.getByAltText("小雨").evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(0);
  await page.screenshot({ path: "test-results/asset-persisted-after-reload.png", fullPage: true });
});

test("a stale success payload cannot restart asset polling or repeat success messages", async ({ page }) => {
  let jobReads = 0;
  const staleAsset = {
    id: "C02", name: "罗刚", type: "character", notes: "赛车手", status: "ready",
    path: "/files/p1/assets/xiaoyu.png", generation_status: "generating",
    renderJobId: "job-stale-success", generation_error: "",
  };
  await page.route("**/api/auth/me", route => route.fulfill({ json: user }));
  await page.route("**/api/projects/p1", route => route.fulfill({ json: project }));
  await page.route("**/api/projects/p1/documents?kind=episode", route => route.fulfill({ json: { data: { assets: [] }, version: 1 } }));
  await page.route("**/api/settings/asset-style-skills", route => route.fulfill({ json: [] }));
  await page.route("**/api/projects/p1/global-visual-direction", route => route.fulfill({ json: { data: {} } }));
  await page.route("**/api/projects/p1/assets", route => route.fulfill({ json: [staleAsset] }));
  await page.route("**/files/p1/assets/xiaoyu.png*", route => route.fulfill({
    contentType: "image/svg+xml",
    body: '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><rect width="10" height="10" fill="red"/></svg>',
  }));
  await page.route("**/api/jobs?**", route => route.fulfill({ json: [] }));
  await page.route("**/api/jobs/job-stale-success", route => {
    jobReads += 1;
    route.fulfill({ json: { id: "job-stale-success", status: "success", result: { stage: "done", asset: staleAsset } } });
  });

  await page.goto("/projects/p1/assets");
  await expect(page.getByText("C02 AI 概念图已生成")).toBeVisible();
  await expect(page.getByText("资产图片生成中")).toHaveCount(0);
  await page.waitForTimeout(3500);
  expect(jobReads).toBe(1);
  await expect(page.getByText("C02 AI 概念图已生成")).toHaveCount(0);
});
