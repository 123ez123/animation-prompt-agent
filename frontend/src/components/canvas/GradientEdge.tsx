import { memo } from "react";
import {
  BaseEdge,
  EdgeLabelRenderer,
  getBezierPath,
  type EdgeProps,
} from "@xyflow/react";

function GradientEdge({
  id,
  sourceX,
  sourceY,
  targetX,
  targetY,
  sourcePosition,
  targetPosition,
  selected,
  style,
  markerEnd,
  data,
}: EdgeProps) {
  const highlighted = Boolean(data?.highlighted);
  const dimmed = Boolean(data?.dimmed);
  const label = data?.label ? String(data.label) : "";
  const workflowOnly = Boolean(data?.workflowOnly);
  const showLabel = Boolean(label && (selected || highlighted));
  const disconnect = typeof data?.onDisconnect === "function"
    ? data.onDisconnect as () => void
    : () => window.dispatchEvent(new CustomEvent("canvas-edge-disconnect", { detail: { edgeId: id } }));
  const [edgePath, labelX, labelY] = getBezierPath({
    sourceX,
    sourceY,
    sourcePosition,
    targetX,
    targetY,
    targetPosition,
  });

  return (
    <>
      <BaseEdge
        id={id}
        path={edgePath}
        style={{
          ...style,
          stroke: workflowOnly ? "#ffffff" : (selected || highlighted ? "#b9c6d8" : "#667084"),
          strokeWidth: selected || highlighted ? 2.2 : 1.5,
          strokeDasharray: workflowOnly ? "6 5" : "none",
          animation: "none",
          opacity: dimmed ? 0.16 : (workflowOnly ? 0.72 : 1),
        }}
        markerEnd={markerEnd}
      />
      {(showLabel || selected) && (
        <EdgeLabelRenderer>
          <div
            style={{
              position: "absolute",
              transform: `translate(-50%, -50%) translate(${labelX}px, ${labelY}px)`,
              pointerEvents: selected ? "all" : "none",
              padding: "1px 6px",
              borderRadius: 5,
              border: "1px solid rgba(96,165,250,0.25)",
              background: selected || highlighted ? "rgba(20,30,46,0.96)" : "rgba(15,19,25,0.78)",
              color: selected || highlighted ? "#bfdbfe" : "#7f8da3",
              opacity: dimmed ? 0.25 : 1,
              fontSize: 10,
              fontWeight: 700,
              boxShadow: "0 2px 8px rgba(0,0,0,0.28)",
              whiteSpace: "nowrap",
            }}
          >
            {label && <span>{label}</span>}
            {selected && (
              <button
                type="button"
                aria-label="断开连线"
                title="断开连线"
                onClick={(event) => { event.stopPropagation(); disconnect(); }}
                style={{ marginLeft: label ? 5 : 0, border: 0, borderRadius: 4, width: 16, height: 16, padding: 0, color: "#fecaca", background: "rgba(248,113,113,.16)", cursor: "pointer", lineHeight: 1 }}
              >×</button>
            )}
          </div>
        </EdgeLabelRenderer>
      )}
    </>
  );
}

export default memo(GradientEdge);
