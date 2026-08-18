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
  const showLabel = Boolean(label && (selected || highlighted));
  const [edgePath, labelX, labelY] = getBezierPath({
    sourceX,
    sourceY,
    sourcePosition,
    targetX,
    targetY,
    targetPosition,
  });

  // Shifted paths for glow layers
  return (
    <>
      {/* ── SVG defs ── */}
      <defs>
        <linearGradient
          id={`edge-grad-${id}`}
          gradientUnits="userSpaceOnUse"
          x1={sourceX}
          y1={sourceY}
          x2={targetX}
          y2={targetY}
        >
          <stop offset="0%" stopColor="#22d3ee" />
          <stop offset="50%" stopColor="#a78bfa" />
          <stop offset="100%" stopColor="#60a5fa" />
        </linearGradient>
      </defs>

      {/* ── Outer glow ── */}
      {/* ── Core edge ── */}
      <BaseEdge
        id={id}
        path={edgePath}
        style={{
          ...style,
          stroke: `url(#edge-grad-${id})`,
          strokeWidth: selected || highlighted ? 3 : 1.8,
          opacity: dimmed ? 0.16 : 1,
          transition: "stroke-width 0.15s, opacity 0.15s",
        }}
        markerEnd={markerEnd}
      />
      {showLabel && (
        <EdgeLabelRenderer>
          <div
            style={{
              position: "absolute",
              transform: `translate(-50%, -50%) translate(${labelX}px, ${labelY}px)`,
              pointerEvents: "none",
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
            {label}
          </div>
        </EdgeLabelRenderer>
      )}
    </>
  );
}

export default memo(GradientEdge);
