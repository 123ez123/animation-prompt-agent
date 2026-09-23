import { expect, test } from "@playwright/test";

test("authenticated project data survives a route reload using only local API fixtures", async ({ page }) => {
  await page.route("**/api/auth/me", (route) => route.fulfill({ json: { user: { id: "u1", username: "tester", name: "测试用户", role: "producer", active: true, created_at: "", updated_at: "" } } }));
  await page.route("**/api/projects/folders", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/projects", (route) => route.fulfill({ json: [{ id: "p1", name: "恢复测试项目", visual_style: "", target_model: "", script_text: "", created_at: "" }] }));
  await page.goto("/");
  await expect(page.getByText("恢复测试项目")).toBeVisible();
  await page.reload();
  await expect(page.getByText("恢复测试项目")).toBeVisible();
});
