import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ConfigProvider, theme, App as AntdApp } from "antd";
import zhCN from "antd/locale/zh_CN";
import App from "./App";
import "./styles/global.css";

const CHUNK_RELOAD_KEY = "animation-platform:chunk-reload";
const isChunkLoadFailure = (message: string) =>
  /Failed to fetch dynamically imported module|Importing a module script failed|ChunkLoadError|Loading chunk .* failed/i.test(message);

// Vite 在懒加载 chunk 失效时发出该事件。页面更新后只自动刷新一次，
// 避免用户看到错误页，也避免网络故障造成无限刷新。
window.addEventListener("vite:preloadError", (event) => {
  const error = (event as Event & { payload?: Error }).payload;
  if (!isChunkLoadFailure(String(error?.message || error || ""))) return;
  event.preventDefault();
  if (sessionStorage.getItem(CHUNK_RELOAD_KEY)) return;
  sessionStorage.setItem(CHUNK_RELOAD_KEY, Date.now().toString());
  window.location.reload();
});

window.setTimeout(() => {
  sessionStorage.removeItem(CHUNK_RELOAD_KEY);
  sessionStorage.removeItem("animation-platform:error-boundary-chunk-reload");
}, 10_000);

const queryClient = new QueryClient({
  defaultOptions: {
    queries: { retry: 1, refetchOnWindowFocus: false },
  },
});

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <ConfigProvider
        locale={zhCN}
        theme={{
          algorithm: theme.darkAlgorithm,
          token: {
            colorPrimary: "#c5f955",
            colorInfo: "#c5f955",
            colorSuccess: "#a8ea74",
            colorWarning: "#ffcc63",
            borderRadius: 10,
            colorText: "#eeeeee",
            colorTextSecondary: "#989898",
            colorBorder: "#303030",
            colorBgContainer: "#1b1b1b",
            colorBgElevated: "#232323",
            colorBgLayout: "#0e0e0e",
          },
        }}
      >
        <AntdApp>
          <BrowserRouter>
            <App />
          </BrowserRouter>
        </AntdApp>
      </ConfigProvider>
    </QueryClientProvider>
  </React.StrictMode>
);
