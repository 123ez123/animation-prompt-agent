import { memo, useState } from "react";
import { Handle, Position, type NodeProps } from "@xyflow/react";
import { PlayCircleOutlined, VideoCameraOutlined } from "@ant-design/icons";

interface VideoNodeData {
  segmentId?: string;
  scene?: string;
  duration?: number;
  prompt?: string;
  videoUrl?: string;
  status?: "none" | "generating" | "ready" | "failed";
  /** Callbacks injected by parent canvas */
  onGenerateVideo?: (nodeId: string, prompt: string) => void;
  isGenerating?: boolean;
}

const NODE_W = 300;

function VideoNode({ data, selected }: NodeProps) {
  const nodeData = data as unknown as VideoNodeData;
  const {
    segmentId = "",
    scene = "",
    duration = 0,
    prompt: savedPrompt = "",
    videoUrl,
    status = "none",
    onGenerateVideo,
    isGenerating = false,
  } = nodeData;

  const [promptExpanded, setPromptExpanded] = useState(false);
  const hasVideo = status === "ready" && !!videoUrl;
  const isGen = status === "generating" || isGenerating;

  return (
    <div
      className="video-node-card"
      style={{
        width: NODE_W,
        background: selected
          ? "linear-gradient(145deg, rgba(35,28,48,0.95) 0%, rgba(22,18,35,0.98) 100%)"
          : "linear-gradient(145deg, rgba(22,18,35,0.90) 0%, rgba(14,12,24,0.94) 100%)",
        border: selected
          ? "1.5px solid #a78bfa"
          : "1.5px solid rgba(167,139,250,0.35)",
        borderRadius: 12,
        fontSize: 13,
        backdropFilter: "blur(12px)",
        WebkitBackdropFilter: "blur(12px)",
        boxShadow: selected
          ? "0 0 0 1px rgba(167,139,250,0.25), 0 8px 32px rgba(0,0,0,0.5)"
          : "0 4px 16px rgba(0,0,0,0.4)",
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
          borderRadius: 12,
          background:
            "radial-gradient(ellipse at 50% 0%, rgba(167,139,250,0.05) 0%, transparent 60%)",
          pointerEvents: "none",
          zIndex: 0,
        }}
      />

      {/* ── Handles ── */}
      <Handle
        type="target"
        position={Position.Left}
        style={{
          background: "#a78bfa",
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
          background: "#a78bfa",
          border: "2px solid #141921",
          width: 10,
          height: 10,
          zIndex: 1,
        }}
      />

      {/* ── Header ── */}
      <div
        style={{
          position: "relative",
          zIndex: 1,
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          padding: "10px 12px 6px",
          borderBottom: "1px solid rgba(167,139,250,0.25)",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
          <span
            style={{
              display: "inline-flex",
              alignItems: "center",
              justifyContent: "center",
              width: 22,
              height: 22,
              borderRadius: "50%",
              background: hasVideo
                ? "linear-gradient(135deg, #2d1a4a, #4a2d7a)"
                : "linear-gradient(135deg, #1e1a2e, #2a1e3e)",
              color: hasVideo ? "#c4b5fd" : "#a78bfa",
              fontSize: 11,
              fontWeight: 700,
              boxShadow: hasVideo
                ? "0 0 8px rgba(167,139,250,0.3)"
                : "0 0 8px rgba(167,139,250,0.15)",
            }}
          >
            <VideoCameraOutlined />
          </span>
          <strong style={{ color: "#a78bfa", fontSize: 12, letterSpacing: "0.02em" }}>
            {segmentId || "视频片段"}
          </strong>
        </div>
        {duration > 0 && (
          <span
            style={{
              color: "#c4b5fd",
              fontSize: 11,
              background: "rgba(167,139,250,0.1)",
              padding: "1px 6px",
              borderRadius: 4,
              fontWeight: 500,
            }}
          >
            {duration}s
          </span>
        )}
      </div>

      {/* ── Video preview area ── */}
      <div
        style={{
          position: "relative",
          zIndex: 1,
          height: 170,
          background: "#0a0912",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          overflow: "hidden",
          borderTop: "1px solid rgba(255,255,255,0.02)",
          borderBottom: "1px solid rgba(0,0,0,0.3)",
        }}
      >
        {isGen ? (
          <div style={{ textAlign: "center", padding: 16 }}>
            <div
              style={{
                width: 36,
                height: 36,
                borderRadius: "50%",
                border: "3px solid rgba(167,139,250,0.2)",
                borderTopColor: "#a78bfa",
                animation: "spin 1s linear infinite",
                margin: "0 auto",
              }}
            />
            <div style={{ fontSize: 11, color: "#c4b5fd", marginTop: 8 }}>
              AI 视频生成中...
            </div>
          </div>
        ) : hasVideo ? (
          <video
            src={videoUrl}
            controls
            style={{ width: "100%", height: "100%", objectFit: "cover" }}
          />
        ) : scene ? (
          <div style={{ textAlign: "center", padding: 16 }}>
            <PlayCircleOutlined style={{ fontSize: 40, color: "#2a2040" }} />
            <div
              style={{
                fontSize: 10,
                color: "#546072",
                marginTop: 8,
                lineHeight: 1.4,
                maxWidth: 240,
                overflow: "hidden",
                display: "-webkit-box",
                WebkitLineClamp: 2,
                WebkitBoxOrient: "vertical",
              }}
            >
              {scene}
            </div>
          </div>
        ) : (
          <div style={{ textAlign: "center", padding: 16 }}>
            <PlayCircleOutlined style={{ fontSize: 40, color: "#1a1530" }} />
            <div style={{ fontSize: 10, color: "#475569", marginTop: 8 }}>
              暂无提示词
            </div>
          </div>
        )}
      </div>

      {/* ── Prompt preview ── */}
      {savedPrompt && (
        <div
          style={{
            position: "relative",
            zIndex: 1,
            borderBottom: "1px solid rgba(167,139,250,0.15)",
          }}
        >
          <div
            onClick={(e) => {
              e.stopPropagation();
              setPromptExpanded(!promptExpanded);
            }}
            style={{
              display: "flex",
              alignItems: "center",
              gap: 4,
              padding: "4px 10px",
              cursor: "pointer",
              userSelect: "none",
              color: "#546072",
              fontSize: 10,
              fontWeight: 600,
            }}
          >
            {promptExpanded ? "▾" : "▸"} 🎬 视频提示词
          </div>
          {promptExpanded && (
            <div
              style={{
                padding: "2px 10px 8px",
                fontSize: 11,
                color: "#93a0b2",
                lineHeight: 1.5,
                whiteSpace: "pre-wrap",
                wordBreak: "break-word",
                maxHeight: 200,
                overflowY: "auto",
              }}
            >
              {savedPrompt}
            </div>
          )}
        </div>
      )}

      {/* ── Scene label ── */}
      {scene && (
        <div
          style={{
            position: "relative",
            zIndex: 1,
            padding: "6px 12px",
            fontSize: 11,
            color: "#93a0b2",
            whiteSpace: "nowrap",
            overflow: "hidden",
            textOverflow: "ellipsis",
            borderBottom: "1px solid rgba(167,139,250,0.15)",
          }}
          title={scene}
        >
          {scene}
        </div>
      )}

      {/* ── Footer ── */}
      <div
        style={{
          position: "relative",
          zIndex: 1,
          padding: "6px 12px",
          fontSize: 9,
          color: "#475569",
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
        }}
      >
        <span>🎥 视频节点</span>
        <button
          disabled={isGen || !savedPrompt}
          onClick={(e) => {
            e.stopPropagation();
            onGenerateVideo?.(String((data as any)?._nodeId || segmentId), savedPrompt);
          }}
          style={{
            border: "1px solid rgba(167,139,250,0.35)",
            background: isGen ? "rgba(167,139,250,0.12)" : "rgba(167,139,250,0.08)",
            color: hasVideo ? "#22c55e" : isGen ? "#a78bfa" : "#c4b5fd",
            borderRadius: 4,
            fontSize: 9,
            padding: "1px 6px",
            cursor: isGen || !savedPrompt ? "not-allowed" : "pointer",
          }}
        >
          {hasVideo ? "重生成" : isGen ? "生成中" : "生成"}
        </button>
      </div>
    </div>
  );
}

export default memo(VideoNode);
