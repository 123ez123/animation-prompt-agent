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
  const [glowPath] = getBezierPath({
    sourceX,
    sourceY: sourceY + 1,
    sourcePosition,
    targetX,
    targetY: targetY + 1,
    targetPosition,
  });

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
        <filter
          id={`edge-glow-${id}`}
          x="-50%"
          y="-50%"
          width="200%"
          height="200%"
        >
          <feGaussianBlur in="SourceGraphic" stdDeviation={selected ? 4 : 2} result="blur" />
          <feMerge>
            <feMergeNode in="blur" />
            <feMergeNode in="blur" />
            <feMergeNode in="SourceGraphic" />
          </feMerge>
        </filter>
      </defs>

      {/* ── Outer glow ── */}
      <path
        d={glowPath}
        fill="none"
        stroke={`url(#edge-grad-${id})`}
        strokeWidth={selected || highlighted ? 9 : 5}
        strokeOpacity={dimmed ? 0.04 : selected || highlighted ? 0.38 : 0.25}
        filter={`url(#edge-glow-${id})`}
        style={{ pointerEvents: "none" }}
      />

      {/* ── Core edge ── */}
      <BaseEdge
        id={id}
        path={edgePath}
        style={{
          ...style,
          stroke: `url(#edge-grad-${id})`,
          strokeWidth: selected || highlighted ? 3 : 1.8,
          opacity: dimmed ? 0.16 : 1,
          filter: selected || highlighted ? `url(#edge-glow-${id})` : undefined,
          transition: "stroke-width 0.15s, filter 0.15s",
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
