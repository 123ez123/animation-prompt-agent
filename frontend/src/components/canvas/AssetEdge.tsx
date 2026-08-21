import { memo } from "react";
import {
  BaseEdge,
  EdgeLabelRenderer,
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

  return (
    <>
      <BaseEdge
        id={id}
        path={edgePath}
        style={{
          stroke: selected || highlighted ? "#aab5c6" : "#596273",
          strokeWidth: selected || highlighted ? 2 : 1.25,
          strokeDasharray: "none",
          animation: "none",
          opacity: dimmed ? 0.16 : selected || highlighted ? 1 : 0.6,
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
              border: "1px solid rgba(167,139,250,0.35)",
              background: selected || highlighted ? "rgba(35,28,48,0.96)" : "rgba(15,19,25,0.88)",
              color: "#c4b5fd",
              opacity: dimmed ? 0.25 : 1,
              fontSize: 10,
              fontWeight: 700,
              boxShadow: "0 2px 8px rgba(0,0,0,0.35)",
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

export default memo(AssetEdge);
