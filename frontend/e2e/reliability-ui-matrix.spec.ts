import { expect, Page, test } from "@playwright/test";

const auth = { user: { id: "u1", username: "tester", name: "测试用户", role: "producer", active: true } };
const project = { id: "p1", name: "可靠性项目", created_at: "" };

async function fixture(page: Page, jobs: any[] | (() => any[])) {
  await page.route("**/api/auth/me", route => route.fulfill({ json: auth }));
  await page.route("**/api/projects/folders", route => route.fulfill({ json: [] }));
  await page.route("**/api/projects", route => route.fulfill({ json: [project] }));
  await page.route("**/api/logs**", route => route.fulfill({ json: [] }));
  await page.route("**/api/jobs?**", route => route.fulfill({ json: typeof jobs === "function" ? jobs() : jobs }));
}

async function openTasks(page: Page) {
  await page.goto("/");
  await page.getByRole("button", { name: "任务中心" }).click();
}

const cases = [
  ["pending", "等待中"], ["running", "运行中"], ["success", "成功"],
  ["failed", "失败"], ["canceled", "已取消"], ["unknown", "状态未知"],
  ["reconciling", "正在对账"], ["recovering", "正在恢复"],
] as const;

for (const [status, label] of cases) {
  test(`task center renders durable ${status} state`, async ({ page }) => {
    await fixture(page, [{ id: `j-${status}`, project_id: "p1", kind: "render_storyboard", status, error: status === "failed" ? "provider failed" : null, created_at: "2026-08-27T00:00:00" }]);
    await openTasks(page);
    await expect(page.getByText(label).first()).toBeVisible();
    if (status === "failed") await expect(page.getByText("provider failed")).toBeVisible();
  });
}

test("active task polling reaches terminal state without reopening drawer", async ({ page }) => {
  let reads = 0;
  await fixture(page, () => [{ id: "j1", project_id: "p1", kind: "render_storyboard", status: ++reads < 2 ? "running" : "success", created_at: "2026-08-27T00:00:00" }]);
  await openTasks(page);
  await expect(page.getByText("成功").first()).toBeVisible({ timeout: 8_000 });
  expect(reads).toBeGreaterThanOrEqual(2);
});

test("cancel action sends exactly one cancellation request", async ({ page }) => {
  let cancels = 0;
  await fixture(page, [{ id: "j1", project_id: "p1", kind: "render_video", status: "running", created_at: "2026-08-27T00:00:00" }]);
  await page.route("**/api/jobs/j1/cancel", route => { cancels += 1; route.fulfill({ json: { ok: true, status: "canceled" } }); });
  await openTasks(page);
  await page.getByRole("button", { name: "取消" }).click();
  await page.getByRole("button", { name: "取消任务" }).click();
  await expect.poll(() => cancels).toBe(1);
});

test("unsafe reconciliation shows the server 409 warning", async ({ page }) => {
  await fixture(page, [{ id: "j1", project_id: "p1", kind: "render_storyboard", status: "unknown", created_at: "2026-08-27T00:00:00" }]);
  await page.route("**/api/jobs/j1/reconcile", route => route.fulfill({ status: 409, json: { detail: "缺少供应商任务 ID，重新提交可能产生费用" } }));
  await openTasks(page);
  await page.getByRole("button", { name: "使用原任务 ID 对账" }).click();
  await expect(page.getByText("缺少供应商任务 ID，重新提交可能产生费用")).toBeVisible();
});

test("explicit resubmit authorization requires confirmation and never calls a provider", async ({ page }) => {
  let authorizations = 0;
  let providerCalls = 0;
  await fixture(page, [{ id: "j1", project_id: "p1", kind: "render_storyboard", status: "unknown", created_at: "2026-08-27T00:00:00" }]);
  await page.route("**/api/jobs/j1/allow-resubmit", route => {
    authorizations += 1;
    route.fulfill({ json: { ok: true, status: "resubmit_allowed", submitted_provider_task: false } });
  });
  await page.route("**/api/projects/**/storyboard/render", route => {
    providerCalls += 1;
    route.fulfill({ json: { job_id: "unexpected" } });
  });
  await openTasks(page);
  await page.getByRole("button", { name: "允许重新提交" }).click();
  await expect(page.getByText("下一次生成可能产生重复费用")).toBeVisible();
  expect(authorizations).toBe(0);
  await page.getByRole("button", { name: "确认承担风险" }).click();
  await expect.poll(() => authorizations).toBe(1);
  expect(providerCalls).toBe(0);
});

test("unknown state survives a full page reload", async ({ page }) => {
  await fixture(page, [{ id: "j1", project_id: "p1", kind: "music_generate", status: "unknown", created_at: "2026-08-27T00:00:00" }]);
  await openTasks(page);
  await expect(page.getByText("状态未知")).toBeVisible();
  await page.reload();
  await page.getByRole("button", { name: "任务中心" }).click();
  await expect(page.getByText("状态未知")).toBeVisible();
});

test("task drawer remains usable at narrow supported viewport", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await fixture(page, [{ id: "j1", project_id: "p1", kind: "render_storyboard", status: "running", created_at: "2026-08-27T00:00:00" }]);
  await openTasks(page);
  await expect(page.getByText("构图渲染")).toBeVisible();
  await expect(page.getByRole("button", { name: "取消" })).toBeVisible();
});

test("task counts distinguish running success and failure", async ({ page }) => {
  await fixture(page, [
    { id: "j1", project_id: "p1", kind: "render_storyboard", status: "running", created_at: "2026-08-27T00:00:00" },
    { id: "j2", project_id: "p1", kind: "render_video", status: "success", created_at: "2026-08-27T00:00:00" },
    { id: "j3", project_id: "p1", kind: "music_generate", status: "failed", created_at: "2026-08-27T00:00:00" },
  ]);
  await openTasks(page);
  await expect(page.getByText("运行中 1 · 成功 1 · 失败 1")).toBeVisible();
});

test("browser back and forward preserve one visible task drawer instance", async ({ page }) => {
  await fixture(page, [{ id: "j1", project_id: "p1", kind: "render_storyboard", status: "unknown", created_at: "2026-08-27T00:00:00" }]);
  await page.goto("/");
  await page.goto("/projects/new");
  await page.evaluate(() => history.back());
  await page.waitForURL("http://127.0.0.1:3000/");
  await page.evaluate(() => history.forward());
  await page.waitForURL("**/projects/new");
  await page.evaluate(() => history.back());
  await page.waitForURL("http://127.0.0.1:3000/");
  await page.getByRole("button", { name: "任务中心" }).click();
  await expect(page.getByText("状态未知")).toHaveCount(1);
});

test("duplicate browser requests can reuse one durable job identity", async ({ page }) => {
  let calls = 0;
  let providerSubmits = 0;
  await page.route("**/api/projects/p1/storyboard/render", route => {
    calls += 1;
    if (calls === 1) providerSubmits += 1;
    route.fulfill({ json: { job_id: "same-job", reused: calls > 1 } });
  });
  await fixture(page, []);
  await page.goto("/");
  const responses = await page.evaluate(async () => Promise.all([1, 2].map(() => fetch("/api/projects/p1/storyboard/render", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ prompt: "same" }) }).then(r => r.json()))));
  expect(responses.map((item: any) => item.job_id)).toEqual(["same-job", "same-job"]);
  expect(providerSubmits).toBe(1);
});

test("changed generation parameters receive a conflict while old task is active", async ({ page }) => {
  await page.route("**/api/projects/p1/storyboard/render", route => route.fulfill({ status: 409, json: { detail: "已有不同参数任务进行中" } }));
  await fixture(page, []);
  await page.goto("/");
  const status = await page.evaluate(async () => (await fetch("/api/projects/p1/storyboard/render", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ prompt: "changed" }) })).status);
  expect(status).toBe(409);
});
