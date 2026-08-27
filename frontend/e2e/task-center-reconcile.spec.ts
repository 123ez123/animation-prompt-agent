import { expect, test } from "@playwright/test";

test("unknown paid task exposes safe reconciliation and never submits a provider task", async ({ page }) => {
  let reconcileCalls = 0;
  let reconciled = false;
  await page.route("**/api/auth/me", route => route.fulfill({ json: { user: { id: "u1", username: "tester", name: "测试用户", role: "producer", active: true } } }));
  await page.route("**/api/projects/folders", route => route.fulfill({ json: [] }));
  await page.route("**/api/projects", route => route.fulfill({ json: [{ id: "p1", name: "对账项目", created_at: "" }] }));
  await page.route("**/api/logs**", route => route.fulfill({ json: [] }));
  await page.route("**/api/jobs?**", route => route.fulfill({ json: [{
    id: "job-unknown", project_id: "p1", kind: "render_storyboard",
    status: reconciled ? "reconciling" : "unknown", result: { stage: reconciled ? "reconciling" : "unknown" }, created_at: "2026-08-27T00:00:00",
  }] }));
  await page.route("**/api/jobs/job-unknown/reconcile", route => {
    reconcileCalls += 1;
    reconciled = true;
    route.fulfill({ json: { ok: true, job_id: "job-unknown", status: "reconciling", submitted_provider_task: false } });
  });

  await page.goto("/");
  await page.getByRole("button", { name: "任务中心" }).click();
  await expect(page.getByText("状态未知")).toBeVisible();
  await page.getByRole("button", { name: "使用原任务 ID 对账" }).click();
  await expect.poll(() => reconcileCalls).toBe(1);
  await expect(page.getByText("正在对账")).toBeVisible();
});
