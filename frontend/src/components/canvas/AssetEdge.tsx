import { memo } from "react";
import {
  BaseEdge,
  getBezierPath,
  type EdgeProps,
} from "@xyflow/react";

/**
 * Dashed edge for asset → segment connections.
 * Visually distinct from the glowing gradient segment→segment edges.
 */
function AssetEdge({
  id,
  sourceX,
  sourceY,
  targetX,
  targetY,
  sourcePosition,
  targetPosition,
  selected,
  markerEnd,
}: EdgeProps) {
  const [edgePath] = getBezierPath({
    sourceX,
    sourceY,
    sourcePosition,
    targetX,
    targetY,
    targetPosition,
  });

  return (
    <BaseEdge
      id={id}
      path={edgePath}
      style={{
        stroke: "#a78bfa",
        strokeWidth: selected ? 2 : 1.2,
        strokeDasharray: "6 4",
        opacity: selected ? 0.85 : 0.55,
        transition: "stroke-width 0.15s, opacity 0.15s",
      }}
      markerEnd={markerEnd}
    />
  );
}

export default memo(AssetEdge);
