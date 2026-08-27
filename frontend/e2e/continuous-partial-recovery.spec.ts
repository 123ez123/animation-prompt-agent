import { expect, test } from "@playwright/test";

test("continuous storyboard shows recovered successful child while another group remains pending", async ({ page }) => {
  await page.route("**/api/auth/me", route => route.fulfill({ json: { user: { id: "u1", username: "tester", name: "测试用户", role: "producer", active: true } } }));
  await page.route("**/api/projects/p1", route => route.fulfill({ json: { id: "p1", name: "连续分镜恢复" } }));
  await page.route("**/api/projects/p1/continuous-storyboard/groups/G001/image-prompt**", route => route.fulfill({ json: { prompt: "九宫格雨夜追逐", reference_tags: [], layout: "3x3", panel_capacity: 9 } }));
  await page.route("**/api/projects/p1/continuous-storyboard", route => route.fulfill({ json: { version: 5, data: {
    active_render_mode: "bw", default_provider: "default", image_prompt_status: "ready",
    image_prompt_system: "system", character_scale_specs: [], scene_continuity_specs: [],
    groups: [
      { group_id: "G001", title: "雨夜追逐", status: "review", layout: "3x3", panel_capacity: 9, performance_panel_count: 7, density_mode: "action", panels: [], image_prompt_versions: [{ id: "ip1", mode: "bw", prompt: "九宫格雨夜追逐" }], current_image_prompt_version: { bw: "ip1" }, sheet_versions: [{ id: "sheet1", mode: "bw", clean_path: "/files/p1/continuous/g001.png", review_path: "/files/p1/continuous/g001.png", provider_task_id: "rh-g1" }], current_sheet_version: { bw: "sheet1" }, video_prompt_versions: [] },
      { group_id: "G002", title: "天台对峙", status: "generating", layout: "2x2", panel_capacity: 4, performance_panel_count: 2, density_mode: "dialogue", panels: [], image_prompt_versions: [{ id: "ip2", mode: "bw", prompt: "四宫格天台" }], current_image_prompt_version: { bw: "ip2" }, sheet_versions: [], current_sheet_version: {}, video_prompt_versions: [] },
    ],
  } } }));

  await page.goto("/projects/p1/continuous-storyboard");
  await expect(page.getByAltText("G001 连续多宫格分镜板")).toBeVisible();
  await page.getByTitle("大戏 · 3x3 · 雨夜追逐").click();
  await expect(page.getByText("G002 · 天台对峙")).toBeVisible();
  await page.keyboard.press("Escape");
  await page.reload();
  await expect(page.getByAltText("G001 连续多宫格分镜板")).toBeVisible();
});
