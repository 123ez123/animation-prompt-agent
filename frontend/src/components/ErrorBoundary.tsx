import React from "react";
import { Button, Result } from "antd";

interface Props {
  children: React.ReactNode;
  fallback?: React.ReactNode;
}

interface State {
  hasError: boolean;
  error: Error | null;
}

export class ErrorBoundary extends React.Component<Props, State> {
  constructor(props: Props) {
    super(props);
    this.state = { hasError: false, error: null };
  }

  static getDerivedStateFromError(error: Error): State {
    return { hasError: true, error };
  }

  componentDidCatch(error: Error, errorInfo: React.ErrorInfo) {
    console.error("ErrorBoundary caught:", error, errorInfo);
    if (this.isChunkLoadFailure(error)) {
      const key = "animation-platform:error-boundary-chunk-reload";
      if (!sessionStorage.getItem(key)) {
        sessionStorage.setItem(key, Date.now().toString());
        window.location.reload();
      }
    }
  }

  isChunkLoadFailure = (error: Error | null) =>
    /Failed to fetch dynamically imported module|Importing a module script failed|ChunkLoadError|Loading chunk .* failed/i.test(error?.message || "");

  handleReset = () => {
    if (this.isChunkLoadFailure(this.state.error)) {
      sessionStorage.removeItem("animation-platform:error-boundary-chunk-reload");
      window.location.reload();
      return;
    }
    this.setState({ hasError: false, error: null });
  };

  render() {
    if (this.state.hasError) {
      if (this.props.fallback) {
        return this.props.fallback;
      }
      return (
        <div
          style={{
            display: "flex",
            justifyContent: "center",
            alignItems: "center",
            minHeight: 200,
            padding: 24,
          }}
        >
          <Result
            status="error"
            title="页面出现了错误"
            subTitle={this.state.error?.message || "未知错误"}
            extra={
              <Button type="primary" onClick={this.handleReset}>
                {this.isChunkLoadFailure(this.state.error) ? "刷新并加载新版" : "重试"}
              </Button>
            }
          />
        </div>
      );
    }
    return this.props.children;
  }
}

export default ErrorBoundary;
