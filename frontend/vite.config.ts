import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  build: {
    // 平台可能在用户保持页面打开时原地更新 dist。保留旧哈希 chunk，
    // 让旧会话仍能完成懒加载；下一次完整发布可在停服窗口统一清理。
    emptyOutDir: false,
  },
  server: {
    port: 3000,
    proxy: {
      "/api": "http://127.0.0.1:8866",
      "/files": "http://127.0.0.1:8866",
    },
  },
});
