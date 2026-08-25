import { memo, useState, useCallback } from "react";
import { canvasPreviewUrl } from "../../api/utils";
import { Handle, Position, type NodeProps } from "@xyflow/react";
import { PictureOutlined } from "@ant-design/icons";

interface ExportImageNodeData {
  sourceNodeId: string;
  sourcePrompt?: string;
  model?: string;
  imageUrl?: string;
  status?: string;
  onSourceClick?: (sourceNodeId: string) => void;
  onImageClick?: (imageUrl: string, label: string) => void;
}

const NODE_W = 200;

/** 生成结果节点 — 每次 AI 生成产生一个新的结果节点，不覆盖源节点。 */
function ExportImageNode({ data, selected }: NodeProps) {
  const nodeData = data as unknown as ExportImageNodeData;
  const {
    sourceNodeId,
    sourcePrompt,
    model,
    imageUrl,
    status,
    onSourceClick,
    onImageClick,
  } = nodeData;

  const [imgError, setImgError] = useState(false);
  const hasImage = status === "ready" && !!imageUrl && !imgError;
  const isFailed = status === "failed";

  const handleImgError = useCallback(() => setImgError(true), []);

  const handleClick = useCallback(
    (e: React.MouseEvent) => {
      e.stopPropagation();
      if (hasImage && onImageClick) onImageClick(imageUrl!, sourceNodeId);
    },
    [hasImage, onImageClick, imageUrl, sourceNodeId],
  );

  const handleSourceClick = useCallback(
    (e: React.MouseEvent) => {
      e.stopPropagation();
      if (onSourceClick) onSourceClick(sourceNodeId);
    },
    [onSourceClick, sourceNodeId],
  );

  const relativeTime = (() => {
    // createdAt not persisted; show model or "刚刚" as fallback
    if (model) return model.length > 16 ? model.slice(0, 14) + "…" : model;
    return "已生成";
  })();

  return (
    <div
      className={`export-image-node-card${status === "generating" ? " canvas-node--running" : isFailed ? " canvas-node--failed" : hasImage ? " canvas-node--approved" : ""}`}
      style={{
        width: NODE_W,
        background: selected
          ? "linear-gradient(145deg, rgba(25,42,30,0.95) 0%, rgba(15,28,20,0.98) 100%)"
          : "linear-gradient(145deg, rgba(15,25,20,0.90) 0%, rgba(10,18,14,0.94) 100%)",
        border: selected
          ? "1.5px solid #4ade80"
          : "1.5px solid rgba(74,222,128,0.3)",
        borderRadius: 10,
        fontSize: 12,
        boxShadow: selected
          ? "0 0 0 1px rgba(74,222,128,0.25), 0 6px 22px rgba(0,0,0,0.5)"
          : "0 3px 12px rgba(0,0,0,0.35)",
        transition: "border-color 0.15s, box-shadow 0.15s, background 0.15s",
        overflow: "hidden",
        position: "relative",
      }}
    >
      {/* Glass sheen */}
      <div
        style={{
          position: "absolute",
          inset: 0,
          borderRadius: 10,
          background:
            "radial-gradient(ellipse at 50% 0%, rgba(74,222,128,0.05) 0%, transparent 60%)",
          pointerEvents: "none",
          zIndex: 0,
        }}
      />

      {/* Handles */}
      <Handle
        type="target"
        position={Position.Left}
        style={{
          background: "#4ade80",
          border: "2px solid #141921",
          width: 10,
          height: 10,
          zIndex: 1,
        }}
      />
      <Handle
        type="source"
        position={Position.Right}
        style={{
          background: "#4ade80",
          border: "2px solid #141921",
          width: 10,
          height: 10,
          zIndex: 1,
        }}
      />

      {/* Header */}
      <div
        style={{
          position: "relative",
          zIndex: 1,
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          padding: "6px 10px 4px",
          borderBottom: "1px solid rgba(74,222,128,0.15)",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 5 }}>
          <span
            style={{
              display: "inline-flex",
              alignItems: "center",
              justifyContent: "center",
              width: 16,
              height: 16,
              borderRadius: "50%",
              background: hasImage
                ? "linear-gradient(135deg, #1a4a2e, #2d6b4a)"
                : isFailed
                  ? "linear-gradient(135deg, #4a1a2e, #6b2d4a)"
                  : "linear-gradient(135deg, #1a2e3a, #1e3a4a)",
              color: hasImage ? "#4ade80" : isFailed ? "#f87171" : "#4ade80",
              fontSize: 9,
              fontWeight: 700,
            }}
          >
            {hasImage ? "✓" : isFailed ? "✗" : "○"}
          </span>
          <strong style={{ color: "#4ade80", fontSize: 11, letterSpacing: "0.02em" }}>
            生成结果
          </strong>
        </div>
      </div>

      {/* Image area */}
      <div
        style={{
          position: "relative",
          zIndex: 1,
          height: 130,
          background: "#060a08",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          overflow: "hidden",
          borderBottom: "1px solid rgba(0,0,0,0.3)",
          cursor: hasImage ? "pointer" : "default",
        }}
        onClick={handleClick}
      >
        {hasImage ? (
          <>
            <img
              src={canvasPreviewUrl(imageUrl, 640)}
              alt={`result-${sourceNodeId}`}
              style={{ width: "100%", height: "100%", objectFit: "cover" }}
              onError={handleImgError}
            />
            <span
              style={{
                position: "absolute",
                bottom: 4,
                right: 6,
                fontSize: 9,
                color: "rgba(255,255,255,0.5)",
                background: "rgba(0,0,0,0.5)",
                padding: "1px 4px",
                borderRadius: 3,
              }}
            >
              {relativeTime}
            </span>
          </>
        ) : isFailed ? (
          <div style={{ textAlign: "center", padding: 12 }}>
            <PictureOutlined style={{ fontSize: 28, color: "#f87171" }} />
            <div style={{ fontSize: 10, color: "#f87171", marginTop: 4 }}>生成失败</div>
          </div>
        ) : imgError ? (
          <div style={{ textAlign: "center", padding: 12 }}>
            <PictureOutlined style={{ fontSize: 28, color: "#546072" }} />
            <div style={{ fontSize: 10, color: "#546072", marginTop: 4 }}>图片加载失败</div>
          </div>
        ) : (
          <div style={{ textAlign: "center", padding: 12 }}>
            <PictureOutlined style={{ fontSize: 28, color: "#1a2e1a" }} />
            <div style={{ fontSize: 10, color: "#3a5a3a", marginTop: 4 }}>等待生成...</div>
          </div>
        )}
      </div>

      {/* Source link + prompt preview */}
      <div style={{ position: "relative", zIndex: 1, padding: "4px 8px" }}>
        <button
          onClick={handleSourceClick}
          title={sourcePrompt}
          style={{
            background: "none",
            border: "none",
            color: "#546072",
            cursor: "pointer",
            fontSize: 9,
            padding: 0,
            textDecoration: "underline",
            textUnderlineOffset: 2,
          }}
        >
          ← 来源: {sourceNodeId.length > 14 ? sourceNodeId.slice(0, 12) + "…" : sourceNodeId}
        </button>
        {sourcePrompt && (
          <div
            style={{
              fontSize: 9,
              color: "#3a4557",
              marginTop: 2,
              whiteSpace: "nowrap",
              overflow: "hidden",
              textOverflow: "ellipsis",
              maxWidth: NODE_W - 16,
            }}
            title={sourcePrompt}
          >
            {sourcePrompt.slice(0, 60)}
          </div>
        )}
      </div>
    </div>
  );
}

export default memo(ExportImageNode);
