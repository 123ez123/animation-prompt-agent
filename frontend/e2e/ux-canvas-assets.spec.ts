import { expect, Page, test } from "@playwright/test";

const auth = { user: { id: "u1", username: "tester", name: "测试用户", role: "producer", active: true } };
const project = { id: "p1", name: "画布引用审计", created_at: "" };

async function canvasFixture(page: Page, initialStoryboard: any = { nodes: [], edges: [] }) {
  let storyboard = structuredClone(initialStoryboard);
  await page.route("**/api/auth/me", route => route.fulfill({ json: auth }));
  await page.route("**/api/projects", route => route.fulfill({ json: [project] }));
  await page.route("**/api/projects/p1", route => route.fulfill({ json: project }));
  await page.route("**/api/jobs?**", route => route.fulfill({ json: [] }));
  await page.route("**/api/projects/p1/documents?**", route => {
    const kind = new URL(route.request().url()).searchParams.get("kind");
    route.fulfill({ json: kind === "episode" ? { version: 1, data: {
      assets: [{ id: "C01", name: "阿青", type: "character", path: "/files/p1/a.svg" }],
      segments: [{ segment_id: "S01", scene: "公园", duration: 3, original_script_text: "阿青举起纸飞机", asset_ids: ["C01"] }],
    } } : { version: 1, data: { prompts: [{ segment_id: "S01", order: 1, scene: "公园", duration: 3, prompt: "阿青举起纸飞机" }] } } });
  });
  await page.route("**/files/p1/a.svg*", route => route.fulfill({ contentType: "image/svg+xml", body: '<svg xmlns="http://www.w3.org/2000/svg" width="320" height="180"><rect width="320" height="180" fill="#345"/></svg>' }));
  await page.route("**/api/projects/p1/storyboard**", async route => {
    if (route.request().method() === "PUT") storyboard = route.request().postDataJSON();
    await route.fulfill({ json: route.request().method() === "PUT" ? { ok: true } : storyboard });
  });
  return () => storyboard;
}

test("canvas @ asset selection binds an id, can be removed, rebound and restored", async ({ page }) => {
  const readStoryboard = await canvasFixture(page);
  await page.goto("/projects/p1/storyboard");
  const node = page.locator(".react-flow__node-storyboardNode").first();
  await expect(node).toBeVisible();
  await node.click();
  const editor = node.getByRole("textbox", { name: "新构图提示词" });
  await expect(editor).toHaveValue(/@阿青/);
  await node.getByRole("button", { name: "@阿青 移除引用" }).click();
  await expect(editor).not.toHaveValue(/@阿青/);
  await editor.press("End");
  await editor.type(" @阿");
  await node.locator(".canvas-mention-menu").getByText("阿青").click();
  await editor.blur();
  await expect.poll(() => readStoryboard().nodes?.find((item: any) => item.id === "S01")?.data?.promptDocument?.references?.[0]?.assetId).toBe("C01");

  await page.reload();
  const restored = page.locator(".react-flow__node-storyboardNode").first();
  await restored.click();
  await expect(restored.getByRole("textbox", { name: "新构图提示词" })).toHaveValue(/@阿青/);
});

test("a disconnected stored asset reference is visibly marked invalid", async ({ page }) => {
  await canvasFixture(page, { nodes: [{ id: "S01", type: "storyboardNode", position: { x: 400, y: 100 }, data: {
    segmentId: "S01", scene: "公园", duration: 3, prompt: "使用 @已删除资产", preview: "使用 @已删除资产",
    promptDocument: { text: "使用 @已删除资产", references: [{ assetId: "gone", nodeId: "asset-gone", label: "已删除资产", mediaType: "image" }] },
  } }], edges: [] });
  await page.goto("/projects/p1/storyboard");
  const node = page.locator(".react-flow__node-storyboardNode").first();
  await node.click();
  await expect(node.getByRole("button", { name: "@已删除资产 无效引用" })).toBeVisible();
});
