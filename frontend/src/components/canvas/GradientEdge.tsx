import { memo } from "react";
import {
  BaseEdge,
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
}: EdgeProps) {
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
        strokeWidth={selected ? 8 : 5}
        strokeOpacity={0.25}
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
          strokeWidth: selected ? 2.5 : 1.8,
          filter: selected ? `url(#edge-glow-${id})` : undefined,
          transition: "stroke-width 0.15s, filter 0.15s",
        }}
        markerEnd={markerEnd}
      />
    </>
  );
}

export default memo(GradientEdge);
