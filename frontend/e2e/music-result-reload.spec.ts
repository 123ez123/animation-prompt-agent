import { expect, test } from "@playwright/test";

test("reconciled music remains available after leaving and reloading the page", async ({ page }) => {
  await page.route("**/api/auth/me", route => route.fulfill({ json: { user: { id: "u1", username: "tester", name: "测试用户", role: "producer", active: true } } }));
  await page.route("**/api/projects/p1", route => route.fulfill({ json: { id: "p1", name: "音乐恢复项目" } }));
  await page.route("**/api/jobs?**", route => route.fulfill({ json: [{ id: "music-job", project_id: "p1", kind: "music_generate", status: "success", created_at: "2026-08-27T00:00:00" }] }));
  await page.route("**/api/projects/p1/music", route => route.fulfill({ json: { version: 3, data: {
    prompt_ready: true, analysis: { theme: "雨夜" },
    cues: [{ id: "cue-1", title: "雨夜主题", styles: "cinematic piano", vocal_mode: "instrumental", lyrics: "", segment_ids: ["S01"] }],
    groups: [{ id: "group-1", task_id: "rh-music-original", cue_id: "cue-1", title: "雨夜主题", styles: "cinematic piano", tracks: [{ id: "track-1", path: "/files/p1/music/recovered.mp3", status: "candidate" }] }],
  } } }));

  await page.goto("/projects/p1/music");
  await expect(page.getByText("第 1 组 · 1 首候选")).toBeVisible();
  await page.getByText("第 1 组 · 1 首候选").click();
  await expect(page.locator("audio")).toHaveCount(1);
  await page.goto("/");
  await page.goto("/projects/p1/music");
  await expect(page.getByText("第 1 组 · 1 首候选")).toBeVisible();
  await page.getByText("第 1 组 · 1 首候选").click();
  await expect(page.locator("audio")).toHaveAttribute("src", /recovered\.mp3/);
  await page.screenshot({ path: "test-results/music-recovered-after-reload.png", fullPage: true });
});
