import { memo, useCallback, useState } from "react";
import { Handle, Position, type NodeProps } from "@xyflow/react";
import { FormOutlined } from "@ant-design/icons";

interface TextAnnotationNodeData {
  text?: string;
  /** Callback: fires after user edits text (saved via parent canvas) */
  onTextChange?: (nodeId: string, text: string) => void;
}

const NODE_W = 240;

function TextAnnotationNode({ data, selected }: NodeProps) {
  const nodeData = data as unknown as TextAnnotationNodeData;
  const { text: savedText, onTextChange } = nodeData;

  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(savedText || "");

  const commitEdit = useCallback(() => {
    setEditing(false);
    if (onTextChange && draft !== (savedText || "")) {
      // The node id is passed from the canvas via the callback closure
    }
    (data as any)._draftText = draft;
    // Dispatch a custom event so the canvas can pick up the change
    window.dispatchEvent(
      new CustomEvent("textnode-change", {
        detail: { nodeId: (data as any)._nodeId, text: draft },
      })
    );
  }, [draft, savedText, data, onTextChange]);

  const hasText = !!(savedText || draft);

  return (
    <div
      className="text-annotation-node-card"
      style={{
        width: NODE_W,
        minHeight: 120,
        background: selected
          ? "linear-gradient(145deg, rgba(40,36,28,0.95) 0%, rgba(30,26,18,0.98) 100%)"
          : "linear-gradient(145deg, rgba(28,24,18,0.90) 0%, rgba(20,16,12,0.94) 100%)",
        border: selected
          ? "1.5px solid #f4a54d"
          : "1.5px solid rgba(244,165,77,0.35)",
        borderRadius: 10,
        fontSize: 12,
        backdropFilter: "blur(12px)",
        WebkitBackdropFilter: "blur(12px)",
        boxShadow: selected
          ? "0 0 0 1px rgba(244,165,77,0.25), 0 6px 24px rgba(0,0,0,0.5)"
          : "0 3px 12px rgba(0,0,0,0.35)",
        transition: "border-color 0.15s, box-shadow 0.15s, background 0.15s",
        overflow: "hidden",
        position: "relative",
        display: "flex",
        flexDirection: "column",
      }}
    >
      {/* Glass sheen */}
      <div
        style={{
          position: "absolute",
          inset: 0,
          borderRadius: 10,
          background:
            "radial-gradient(ellipse at 50% 0%, rgba(244,165,77,0.04) 0%, transparent 60%)",
          pointerEvents: "none",
          zIndex: 0,
        }}
      />

      {/* ── Handles ── */}
      <Handle
        type="target"
        position={Position.Left}
        style={{
          background: "#f4a54d",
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
          background: "#f4a54d",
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
          padding: "8px 12px 6px",
          borderBottom: "1px solid rgba(244,165,77,0.2)",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
          <span
            style={{
              display: "inline-flex",
              alignItems: "center",
              justifyContent: "center",
              width: 20,
              height: 20,
              borderRadius: 6,
              background: "rgba(244,165,77,0.12)",
              color: "#f4a54d",
              fontSize: 11,
            }}
          >
            <FormOutlined />
          </span>
          <strong style={{ color: "#f4a54d", fontSize: 11, letterSpacing: "0.02em" }}>
            文字批注
          </strong>
        </div>
        <button
          onClick={(e) => {
            e.stopPropagation();
            setEditing(!editing);
            if (editing) commitEdit();
            else setDraft(savedText || draft || "");
          }}
          style={{
            background: editing
              ? "rgba(74,222,128,0.12)"
              : "transparent",
            border: editing
              ? "1px solid rgba(74,222,128,0.3)"
              : "1px solid rgba(244,165,77,0.2)",
            borderRadius: 4,
            color: editing ? "#4ade80" : "#93a0b2",
            cursor: "pointer",
            fontSize: 10,
            padding: "2px 8px",
            transition: "all 0.15s",
          }}
        >
          {editing ? "完成" : "编辑"}
        </button>
      </div>

      {/* ── Text content area ── */}
      <div
        style={{
          position: "relative",
          zIndex: 1,
          flex: 1,
          padding: editing ? "6px 10px" : "8px 12px",
        }}
      >
        {editing ? (
          <textarea
            autoFocus
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onClick={(e) => e.stopPropagation()}
            onMouseDown={(e) => e.stopPropagation()}
            onKeyDown={(e) => {
              if (e.key === "Escape") {
                setDraft(savedText || "");
                setEditing(false);
              }
            }}
            placeholder="输入批注内容..."
            style={{
              width: "100%",
              minHeight: 70,
              resize: "vertical",
              background: "rgba(0,0,0,0.3)",
              border: "1px solid rgba(244,165,77,0.2)",
              borderRadius: 6,
              color: "#cbd3de",
              fontSize: 12,
              lineHeight: 1.6,
              padding: "6px 8px",
              outline: "none",
              fontFamily: "inherit",
            }}
          />
        ) : hasText ? (
          <div
            style={{
              color: "#cbd3de",
              fontSize: 12,
              lineHeight: 1.7,
              whiteSpace: "pre-wrap",
              wordBreak: "break-word",
              minHeight: 40,
            }}
          >
            {savedText || draft}
          </div>
        ) : (
          <div
            style={{
              color: "#546072",
              fontSize: 11,
              fontStyle: "italic",
              minHeight: 40,
              display: "flex",
              alignItems: "center",
            }}
          >
            双击或点击"编辑"输入批注...
          </div>
        )}
      </div>

      {/* ── Footer ── */}
      <div
        style={{
          position: "relative",
          zIndex: 1,
          padding: "4px 12px 6px",
          fontSize: 9,
          color: "#475569",
          borderTop: "1px solid rgba(244,165,77,0.1)",
          display: "flex",
          justifyContent: "flex-end",
        }}
      >
        📝 文字节点
      </div>
    </div>
  );
}

export default memo(TextAnnotationNode);
