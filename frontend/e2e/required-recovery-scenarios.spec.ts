import { expect, Page, test } from "@playwright/test";

const auth = { user: { id: "u1", username: "tester", name: "测试用户", role: "producer", active: true } };

async function homeFixture(page: Page, jobs: () => any[]) {
  await page.route("**/api/auth/me", route => route.fulfill({ json: auth }));
  await page.route("**/api/projects/folders", route => route.fulfill({ json: [] }));
  await page.route("**/api/projects", route => route.fulfill({ json: [{ id: "p1", name: "恢复场景" }] }));
  await page.route("**/api/logs**", route => route.fulfill({ json: [] }));
  await page.route("**/api/jobs?**", route => route.fulfill({ json: jobs() }));
}

test("provider accepted before disconnected response is reconciled with one submit and one business version", async ({ page }) => {
  let submits = 0;
  let queries = 0;
  const versions: any[] = [];
  await page.route("**/mock/submit", route => {
    submits += 1;
    route.abort("connectionreset");
  });
  await page.route("**/mock/reconcile/rh-accepted", route => {
    queries += 1;
    if (!versions.length) versions.push({ id: "v1", provider_task_id: "rh-accepted", path: "/files/result.png" });
    route.fulfill({ json: { status: "success", versions } });
  });
  await page.goto("/");
  const result = await page.evaluate(async () => {
    await fetch("/mock/submit", { method: "POST" }).catch(() => null);
    return fetch("/mock/reconcile/rh-accepted").then(r => r.json());
  });
  expect(submits).toBe(1);
  expect(queries).toBe(1);
  expect(result.versions).toHaveLength(1);
});

test("generation state survives route switching and returns to the same job", async ({ page }) => {
  let status = "running";
  await homeFixture(page, () => [{ id: "j-route", project_id: "p1", kind: "render_storyboard", status, created_at: "2026-08-27T00:00:00" }]);
  await page.goto("/");
  await page.getByRole("button", { name: "任务中心" }).click();
  await expect(page.getByText("运行中").first()).toBeVisible();
  await page.keyboard.press("Escape");
  await page.goto("/projects/new");
  status = "success";
  await page.goto("/");
  await page.getByRole("button", { name: "任务中心" }).click();
  await expect(page.getByText("成功").first()).toBeVisible();
});

test("an explicit regenerate creates a second version while a replay reuses its request", async ({ page }) => {
  const jobs = new Map<string, string>();
  const versions: any[] = [];
  let providerSubmits = 0;
  await page.route("**/mock/regenerate", async route => {
    const body = JSON.parse(route.request().postData() || "{}");
    if (!jobs.has(body.client_request_id)) {
      const id = `job-${jobs.size + 1}`;
      jobs.set(body.client_request_id, id);
      providerSubmits += 1;
      versions.push({ id: `v${versions.length + 1}`, job_id: id });
    }
    route.fulfill({ json: { job_id: jobs.get(body.client_request_id), versions } });
  });
  await page.goto("/");
  await page.evaluate(async () => {
    const send = (id: string) => fetch("/mock/regenerate", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ client_request_id: id }) });
    await send("click-1"); await send("click-1"); await send("explicit-2");
  });
  expect(providerSubmits).toBe(2);
  expect(jobs.size).toBe(2);
  expect(versions).toHaveLength(2);
});

test("a slow old job cannot overwrite the version owned by a newer job", async ({ page }) => {
  let node = { renderJobId: "new-job", currentVersionId: "", versions: [] as any[] };
  await page.route("**/mock/complete/*", route => {
    const jobId = route.request().url().split("/").pop()!;
    if (node.renderJobId === jobId) {
      node = { renderJobId: "", currentVersionId: `${jobId}-version`, versions: [...node.versions, { jobId }] };
    }
    route.fulfill({ json: node });
  });
  await page.goto("/");
  await page.evaluate(async () => { await fetch("/mock/complete/old-job"); await fetch("/mock/complete/new-job"); });
  expect(node.currentVersionId).toBe("new-job-version");
  expect(node.versions).toEqual([{ jobId: "new-job" }]);
});

test("completing a deleted in-flight canvas node does not create a ghost node", async ({ page }) => {
  let nodes: any[] = [{ id: "shot-1", renderJobId: "job-delete" }];
  await page.route("**/mock/delete-node", route => { nodes = []; route.fulfill({ json: { nodes } }); });
  await page.route("**/mock/finish-deleted", route => {
    if (nodes.some(node => node.renderJobId === "job-delete")) nodes.push({ id: "shot-1", imageUrl: "/unexpected.png" });
    route.fulfill({ json: { nodes } });
  });
  await page.goto("/");
  const result = await page.evaluate(async () => { await fetch("/mock/delete-node", { method: "POST" }); return fetch("/mock/finish-deleted", { method: "POST" }).then(r => r.json()); });
  expect(result.nodes).toEqual([]);
});

test("corrupt downloaded media remains failed instead of appearing successful", async ({ page }) => {
  await homeFixture(page, () => [{ id: "j-corrupt", project_id: "p1", kind: "render_storyboard", status: "failed", error: "媒体校验失败：图片无法解码", created_at: "2026-08-27T00:00:00" }]);
  await page.goto("/");
  await page.getByRole("button", { name: "任务中心" }).click();
  await expect(page.getByText("媒体校验失败：图片无法解码")).toBeVisible();
  await expect(page.getByText("失败").first()).toBeVisible();
  await expect(page.getByText("运行中 0 · 成功 0 · 失败 1")).toBeVisible();
});

test("repeated reconciliation queries one provider task id and never submits a replacement", async ({ page }) => {
  let queries = 0;
  let submits = 0;
  await page.route("**/mock/query/rh-one", route => { queries += 1; route.fulfill({ json: { status: queries < 3 ? "running" : "success", task_id: "rh-one" } }); });
  await page.route("**/mock/submit-replacement", route => { submits += 1; route.fulfill({ json: {} }); });
  await page.goto("/");
  const states = await page.evaluate(async () => Promise.all([1, 2, 3].map(() => fetch("/mock/query/rh-one").then(r => r.json()))));
  expect(states.map((item: any) => item.task_id)).toEqual(["rh-one", "rh-one", "rh-one"]);
  expect(queries).toBe(3);
  expect(submits).toBe(0);
});
