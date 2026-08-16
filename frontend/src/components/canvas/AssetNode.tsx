import { memo, useEffect, useState } from "react";
import { Handle, Position, type NodeProps } from "@xyflow/react";
import { AudioOutlined, FileImageOutlined } from "@ant-design/icons";

interface AssetNodeData {
  assetId: string;
  name: string;
  kind?: string;
  imageUrl?: string;
}

const KIND_CONFIG: Record<string, { label: string; color: string; bg: string }> = {
  character:  { label: "角色", color: "var(--color-character)", bg: "var(--color-character-soft)" },
  location:   { label: "场景", color: "var(--color-location)", bg: "var(--color-location-soft)" },
  prop:       { label: "道具", color: "var(--color-prop)", bg: "var(--color-prop-soft)" },
  vehicle:    { label: "载具", color: "var(--color-vehicle)", bg: "var(--color-vehicle-soft)" },
  sound:      { label: "声音", color: "var(--color-sound)", bg: "var(--color-sound-soft)" },
  other:      { label: "素材", color: "var(--text-muted)", bg: "rgba(148,163,184,0.10)" },
};

function AssetNode({ data, selected }: NodeProps) {
  const nodeData = data as unknown as AssetNodeData;
  const { assetId, name, imageUrl } = nodeData;
  const kind = nodeData.kind || "other";
  const cfg = KIND_CONFIG[kind] || KIND_CONFIG.other;
  const [imgError, setImgError] = useState(false);
  const [imageSize, setImageSize] = useState<{ width: number; height: number } | null>(null);

  useEffect(() => {
    setImgError(false);
    setImageSize(null);
  }, [imageUrl]);

  const isSound = kind === "sound";
  const showImage = imageUrl && !imgError && !isSound;
  const resolutionTip = imageSize
    ? `分辨率：${imageSize.width} × ${imageSize.height}（${(imageSize.width / imageSize.height).toFixed(2)}:1）`
    : undefined;
  const waveformBars = [10, 18, 26, 14, 34, 22, 16, 30, 20, 12, 28, 18, 24, 14];

  return (
    <div
      title={resolutionTip}
      style={{
        width: isSound ? 240 : 170,
        background: selected
          ? "linear-gradient(145deg, rgba(25,35,50,0.96), rgba(18,25,35,0.99))"
          : "linear-gradient(145deg, rgba(18,25,35,0.92), rgba(12,18,26,0.97))",
        border: selected
          ? `1.5px solid ${cfg.color}`
          : `1px solid rgba(167,139,250,0.25)`,
        borderRadius: isSound ? 8 : 10,
        fontSize: 12,
        backdropFilter: "blur(12px)",
        WebkitBackdropFilter: "blur(12px)",
        boxShadow: selected
          ? `0 0 0 1px ${cfg.color}22, 0 6px 22px rgba(0,0,0,0.5)`
          : "0 3px 12px rgba(0,0,0,0.35)",
        overflow: "hidden",
        position: "relative",
        transition: "border-color 0.15s, box-shadow 0.15s, background 0.15s",
      }}
    >
      {/* Handle — source only (right side, to connect to segment nodes) */}
      <Handle
        type="source"
        position={Position.Right}
        style={{
          background: cfg.color,
          border: "2px solid #141921",
          width: 9,
          height: 9,
          zIndex: 1,
        }}
      />

      {/* ── Image / audio preview area ── */}
      <div
        style={{
          height: isSound ? 58 : 100,
          background: "#0a0d12",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          overflow: "hidden",
          borderBottom: `1px solid ${cfg.color}22`,
          position: "relative",
        }}
      >
        {isSound ? (
          <div style={{ width: "100%", padding: "8px 10px 6px", display: "flex", alignItems: "center", gap: 8 }}>
            <AudioOutlined style={{ fontSize: 20, color: cfg.color, flex: "0 0 auto" }} />
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ height: 26, display: "flex", alignItems: "center", gap: 3 }}>
                {waveformBars.map((h, i) => (
                  <span
                    key={i}
                    style={{
                      width: 3,
                      height: h,
                      borderRadius: 2,
                      background: imageUrl ? cfg.color : "#263244",
                      opacity: imageUrl ? 0.8 : 0.45,
                    }}
                  />
                ))}
              </div>
              {imageUrl ? (
                <audio controls src={imageUrl} style={{ width: "100%", height: 22, marginTop: 2 }} />
              ) : (
                <span style={{ fontSize: 9, color: "#546072" }}>暂无音频样本</span>
              )}
            </div>
          </div>
        ) : showImage ? (
          <img
            src={imageUrl}
            alt={name}
            style={{ width: "100%", height: "100%", objectFit: "cover" }}
            onLoad={(event) => {
              setImageSize({ width: event.currentTarget.naturalWidth, height: event.currentTarget.naturalHeight });
            }}
            onError={() => setImgError(true)}
          />
        ) : (
          <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 3 }}>
            <FileImageOutlined style={{ fontSize: 30, color: imgError ? "#546072" : "#1e293b" }} />
            {imgError && (
              <span style={{ fontSize: 9, color: "#546072" }}>加载失败</span>
            )}
          </div>
        )}

        {/* Kind badge (top-left) */}
        <span
          style={{
            position: "absolute",
            top: 6,
            left: 6,
            fontSize: 9,
            color: cfg.color,
            background: cfg.bg,
            padding: "1px 6px",
            borderRadius: 3,
            fontWeight: 600,
            backdropFilter: "blur(4px)",
          }}
        >
          {cfg.label}
        </span>
      </div>

      {/* ── Label ── */}
      <div style={{ padding: isSound ? "5px 10px 6px" : "6px 10px" }}>
        <div
          style={{
            color: "#cbd5e1",
            fontSize: 11,
            fontWeight: 600,
            whiteSpace: "nowrap",
            overflow: "hidden",
            textOverflow: "ellipsis",
          }}
          title={name}
        >
          {name}
        </div>
        <div style={{ color: "#475569", fontSize: 9, marginTop: 1 }}>
          {assetId}
        </div>
      </div>
    </div>
  );
}

export default memo(AssetNode);
