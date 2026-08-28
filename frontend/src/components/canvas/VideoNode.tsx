import { memo, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Handle, Position, useReactFlow, type NodeProps } from "@xyflow/react";
import { Button, Modal, Space, Tooltip } from "antd";
import { AudioOutlined, DownloadOutlined, EditOutlined, FullscreenOutlined, HistoryOutlined, PictureOutlined, PlayCircleOutlined, StarFilled, VideoCameraOutlined } from "@ant-design/icons";
import { appendPromptReference, buildVideoReferenceText, collectInputMedia, displayPromptDocument, getAvailableMedia, normalizePromptDocument, removePromptReference, type InputMedia, type PromptDocument } from "../../utils/canvasUtils";
import { startQuickConnectGesture } from "../../utils/quickConnectGesture";
import { CANVAS_MODEL_CAPABILITIES, evaluateGenerationSpec, type GenerationOperation } from "../../utils/canvasGenerationSpec";

interface VideoNodeData {
  segmentId?: string;
  scene?: string;
  duration?: number;
  prompt?: string;
  promptDocument?: PromptDocument;
  videoUrl?: string;
  videoPosterUrl?: string;
  status?: "none" | "generating" | "ready" | "failed";
  /** Callbacks injected by parent canvas */
  onGenerateVideo?: (nodeId: string, prompt: string, promptDocument?: PromptDocument) => void;
  isGenerating?: boolean;
  canvasDetail?: "full" | "compact" | "minimal";
  versions?: CanvasMediaVersion[];
  currentVersionId?: string;
  approvedVersionId?: string;
  model?: string;
  resolution?: string;
  ratio?: string;
  inputOutdated?: boolean;
  inputChangeReasons?: string[];
  generationError?: string;
}

interface CanvasMediaVersion {
  id: string;
  kind: "image" | "video";
  url: string;
  prompt?: string;
  provider?: string;
  createdAt?: number;
  duration?: number;
  resolution?: string;
  status?: string;
  thumbnailUrl?: string;
}

const NODE_W = 300;

function renderPromptMentions(prompt: string, media: InputMedia[]): ReactNode[] {
  const names = media.map((item) => String(item.name || "").trim()).filter(Boolean).sort((a, b) => b.length - a.length);
  if (!names.length) return [prompt];
  const escaped = names.map((name) => name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|");
  const parts = prompt.split(new RegExp(`(@(?:${escaped}))`, "g"));
  return parts.map((part, index) => {
    const matched = media.find((item) => part === `@${String(item.name || "").trim()}`);
    return matched ? <mark key={`${part}-${index}`} style={{ background: matched.mediaType === "audio" ? "rgba(45,212,191,.16)" : "rgba(167,139,250,.18)", color: matched.mediaType === "audio" ? "#5eead4" : "#c4b5fd", borderRadius: 3, padding: "0 2px" }}>{part}</mark> : part;
  });
}

function VideoNode({ data, selected, id }: NodeProps) {
  const nodeData = data as unknown as VideoNodeData;
  const {
    segmentId = "",
    scene = "",
    duration = 0,
    prompt: savedPrompt = "",
    promptDocument: savedPromptDocument,
    videoUrl,
    videoPosterUrl,
    status = "none",
    onGenerateVideo,
    isGenerating = false,
    canvasDetail = "full",
    versions = [],
    currentVersionId,
    approvedVersionId,
    model = "default",
    resolution = "480p",
    ratio = "16:9",
    inputOutdated = false,
    inputChangeReasons = [],
    generationError = "",
  } = nodeData;

  const [promptExpanded, setPromptExpanded] = useState(false);
  const [editingPrompt, setEditingPrompt] = useState(false);
  const [draftPrompt, setDraftPrompt] = useState(savedPrompt);
  const [draftPromptDocument, setDraftPromptDocument] = useState<PromptDocument>(() => normalizePromptDocument(savedPromptDocument, savedPrompt));
  const [versionOpen, setVersionOpen] = useState(false);
  const [compareVersionId, setCompareVersionId] = useState<string | null>(null);
  // 视频解码器是画布扩容后最昂贵的资源。默认只画 poster，用户明确播放时
  // 才挂载真实 video；节点离开完整视图时会由父级卸载整个节点内容。
  const [videoPlayerOpen, setVideoPlayerOpen] = useState(false);
  const [videoSize, setVideoSize] = useState<{ width: number; height: number; duration: number } | null>(null);
  const [mentionMenuOpen, setMentionMenuOpen] = useState(false);
  const [hovered, setHovered] = useState(false);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const { getNodes, getEdges } = useReactFlow();
  const hasVideo = status === "ready" && !!videoUrl;
  useEffect(() => {
    setVideoSize(null);
    setVideoPlayerOpen(false);
  }, [videoUrl]);
  useEffect(() => {
    if (!editingPrompt) {
      setDraftPrompt(savedPrompt);
      setDraftPromptDocument(normalizePromptDocument(savedPromptDocument, savedPrompt));
    }
  }, [editingPrompt, savedPrompt, savedPromptDocument]);
  useEffect(() => {
    if (!selected) {
      setEditingPrompt(false);
      setMentionMenuOpen(false);
    }
  }, [selected]);
  const resolutionTip = videoSize
    ? `分辨率：${videoSize.width} × ${videoSize.height}（${(videoSize.width / videoSize.height).toFixed(2)}:1）｜实际时长：${videoSize.duration.toFixed(1)} 秒`
    : undefined;
  const isGen = status === "generating" || isGenerating;
  const compact = canvasDetail !== "full";
  const minimal = canvasDetail === "minimal";
  const videoVersions = versions.filter((item) => item.kind === "video" && item.url);
  const currentVideoVersion = videoVersions.find((version) => version.id === currentVersionId) || videoVersions[videoVersions.length - 1];
  const compareVideoVersion = videoVersions.find((version) => version.id === compareVersionId);
  const referenceMedia: InputMedia[] = useMemo(() => {
    if (!promptExpanded && !selected) return [];
    return collectInputMedia(id, getNodes(), getEdges());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, getNodes(), getEdges(), promptExpanded, selected]);
  const availableMedia = useMemo(() => {
    if (!promptExpanded && !selected) return [];
    return getAvailableMedia(id, getNodes(), getEdges());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, getNodes(), getEdges(), promptExpanded, selected]);
  const mentionQuery = (draftPrompt.slice(0, textareaRef.current?.selectionStart ?? draftPrompt.length).match(/@([^\s@]*)$/)?.[1] || "").toLocaleLowerCase();
  const pickerMedia = availableMedia.filter((item) => !mentionQuery || `${item.name} ${item.mediaType} ${item.role || ""}`.toLocaleLowerCase().includes(mentionQuery));
  const referenceText = useMemo(() => buildVideoReferenceText(referenceMedia), [referenceMedia]);
  const referenceCounts = useMemo(() => referenceMedia.reduce((counts, item) => {
    counts[item.mediaType] += 1;
    return counts;
  }, { image: 0, video: 0, audio: 0 }), [referenceMedia]);
  const videoOperation: GenerationOperation = referenceCounts.video || referenceCounts.audio || referenceCounts.image > 1
    ? "reference_to_video"
    : referenceCounts.image === 1 ? "image_to_video" : "text_to_video";
  const resolutionOptions = model === "runninghub-cn-minimax-h3"
    ? [{ value: "2K", label: "2K（模型固定）" }]
    : model === "runninghub-cn-wan-3.0"
      ? [{ value: "480p", label: "480p（省钱）" }, { value: "720p", label: "720p" }, { value: "1080p", label: "1080p" }]
      : model === "runninghub-cn-seedance"
        ? [{ value: "480p", label: "480p" }, { value: "720p", label: "720p" }, { value: "1080p", label: "1080p（高清）" }]
      : model === "runninghub-cn-seedance-mini"
        ? [{ value: "480p", label: "480p（省钱）" }, { value: "720p", label: "720p" }]
        : [{ value: "480p", label: "480p Mini（省钱）" }];
  const effectiveResolution = resolutionOptions.some((item) => item.value.toLowerCase() === resolution.toLowerCase())
    ? resolutionOptions.find((item) => item.value.toLowerCase() === resolution.toLowerCase())!.value
    : resolutionOptions[0].value;
  const videoCompatibility = useMemo(() => evaluateGenerationSpec({
    modelId: model === "default" ? undefined : model,
    input: { text: editingPrompt ? draftPrompt : savedPrompt, images: referenceCounts.image, videos: referenceCounts.video, audios: referenceCounts.audio },
    operation: videoOperation,
    parameters: { duration: duration || undefined, resolution: effectiveResolution, ratio },
  }, CANVAS_MODEL_CAPABILITIES), [draftPrompt, duration, editingPrompt, effectiveResolution, model, ratio, referenceCounts, savedPrompt, videoOperation]);
  const videoCompatibilityReason = videoCompatibility.reasons.find((reason) => !reason.startsWith("缺少文本输入"));
  const arkCompatibility = useMemo(() => evaluateGenerationSpec({
    modelId: "ark",
    input: { text: "模型选择", images: referenceCounts.image, videos: referenceCounts.video, audios: referenceCounts.audio },
    operation: videoOperation,
    parameters: { duration: duration || undefined, resolution: "480p", ratio },
  }, CANVAS_MODEL_CAPABILITIES), [duration, ratio, referenceCounts, videoOperation]);

  const firePromptChange = useCallback(
    (newPrompt: string) => {
      window.dispatchEvent(
        new CustomEvent("storyboard-prompt-change", {
          detail: { nodeId: id, prompt: newPrompt, promptDocument: { ...draftPromptDocument, text: newPrompt } },
        }),
      );
    },
    [id, draftPromptDocument],
  );

  const commitEdit = useCallback(() => {
    setEditingPrompt(false);
    if (draftPrompt !== savedPrompt || draftPromptDocument !== savedPromptDocument) {
      firePromptChange(draftPrompt);
    }
  }, [draftPrompt, savedPrompt, draftPromptDocument, savedPromptDocument, firePromptChange]);

  const insertAtCursor = useCallback((text: string) => {
    const ta = textareaRef.current;
    if (!ta) return;
    const start = ta.selectionStart ?? ta.value.length;
    const end = ta.selectionEnd ?? ta.value.length;
    const nextText = ta.value.slice(0, start) + text + ta.value.slice(end);
    setDraftPrompt(nextText);
    requestAnimationFrame(() => {
      ta.focus();
      const pos = start + text.length;
      ta.setSelectionRange(pos, pos);
    });
  }, []);

  const insertMentionAtCursor = useCallback((item: InputMedia) => {
    const ta = textareaRef.current;
    if (!ta) return;
    const cursor = ta.selectionStart ?? ta.value.length;
    const match = ta.value.slice(0, cursor).match(/@[^\s@]*$/);
    const start = match ? cursor - match[0].length : cursor;
    const token = `@${String(item.name || item.assetId || item.nodeId)}`;
    const nextText = ta.value.slice(0, start) + token + " " + ta.value.slice(cursor);
    setDraftPrompt(nextText);
    setDraftPromptDocument((document) => ({ ...appendPromptReference(document, item), text: nextText }));
    setMentionMenuOpen(false);
    requestAnimationFrame(() => {
      ta.focus();
      ta.setSelectionRange(start + token.length + 1, start + token.length + 1);
    });
  }, []);

  const downloadCurrentVideo = useCallback((event: React.MouseEvent) => {
    event.stopPropagation();
    if (!videoUrl) return;
    const link = document.createElement("a");
    link.href = videoUrl;
    link.download = `${segmentId || "视频"}.mp4`;
    document.body.appendChild(link);
    link.click();
    link.remove();
  }, [segmentId, videoUrl]);

  const handleGenerateClick = useCallback(
    (e: React.MouseEvent) => {
      e.stopPropagation();
      const textToUse = editingPrompt ? draftPrompt : savedPrompt;
      if (editingPrompt) commitEdit();
      onGenerateVideo?.(id, textToUse, editingPrompt ? { ...draftPromptDocument, text: textToUse } : normalizePromptDocument(savedPromptDocument, textToUse));
    },
    [editingPrompt, draftPrompt, savedPrompt, draftPromptDocument, savedPromptDocument, commitEdit, onGenerateVideo, id],
  );
  const patchNode = useCallback((patch: Record<string, unknown>) => {
    window.dispatchEvent(new CustomEvent("canvas-node-data-change", { detail: { nodeId: id, patch } }));
  }, [id]);

  return (
    <div
      className={`video-node-card${isGen ? " canvas-node--running" : status === "failed" ? " canvas-node--failed" : approvedVersionId ? " canvas-node--approved" : ""}`}
      title={resolutionTip}
      aria-busy={isGen || undefined}
      aria-invalid={status === "failed" || undefined}
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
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
        boxShadow: selected
          ? "0 0 0 1px rgba(167,139,250,0.25), 0 8px 32px rgba(0,0,0,0.5)"
          : "0 4px 16px rgba(0,0,0,0.4)",
        transition: "border-color 0.15s, box-shadow 0.15s, background 0.15s",
        overflow: "visible",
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
      {(["left", "right"] as const).map((side) => {
        return (
          <Handle
            key={side}
            id={`quick-${side}`}
            type={side === "left" ? "target" : "source"}
            position={side === "left" ? Position.Left : Position.Right}
            className="canvas-quick-connect-handle"
            title={`拖动新建${side === "left" ? "上游" : "下游"}节点；点击打开菜单`}
            style={{
              background: "#a78bfa",
              border: "2px solid #141921",
              width: 10,
              height: 10,
              zIndex: 1,
              cursor: "crosshair",
            }}
          />
        );
      })}
      {(hovered || selected) && (["left", "right"] as const).map((side) => (
        <button
          key={side}
          type="button"
          className="nodrag nopan"
          aria-label={`${side === "left" ? "上游" : "下游"}新建节点`}
          title={`拖动新建${side === "left" ? "上游" : "下游"}节点；点击打开菜单`}
          onMouseDown={(event) => startQuickConnectGesture(event, id, side)}
          onClick={(event) => {
            event.stopPropagation();
            window.dispatchEvent(new CustomEvent("canvas-quick-add", {
              detail: { nodeId: id, side, clientX: event.clientX, clientY: event.clientY },
            }));
          }}
          style={{
            position: "absolute", top: "50%", [side]: -17, transform: "translateY(-50%)",
            width: 28, height: 28, borderRadius: "50%", zIndex: 9,
            border: "1px solid rgba(167,139,250,.8)", background: "#181421", color: "#c4b5fd",
            display: "grid", placeItems: "center", cursor: "crosshair", fontSize: 18, lineHeight: 1,
            boxShadow: "0 4px 14px rgba(0,0,0,.45)",
          }}
        >+</button>
      ))}

      {/* ── Header ── */}
      <div
        style={{
          position: "relative",
          zIndex: 1,
          display: selected && !compact ? "flex" : "none",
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
        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
          {approvedVersionId && (
            <Tooltip title="已有确认版本">
              <StarFilled style={{ color: "#facc15", fontSize: 13 }} />
            </Tooltip>
          )}
          {inputOutdated && (
            <Tooltip title={`输入已变化：${inputChangeReasons.join("；")}。旧视频仍保留，建议重新生成。`}>
              <span style={{ color: "#f59e0b", fontSize: 11, border: "1px solid rgba(245,158,11,.45)", borderRadius: 5, padding: "1px 5px" }}>
                输入已变化
              </span>
            </Tooltip>
          )}
          {status === "failed" && (
            <Tooltip title={generationError || "视频生成失败，请检查提示词和参考素材后重试。"}>
              <span style={{ color: "#fca5a5", fontSize: 11, border: "1px solid rgba(248,113,113,.45)", borderRadius: 5, padding: "1px 5px" }}>
                生成失败
              </span>
            </Tooltip>
          )}
          {videoVersions.length > 0 && (
            <Tooltip title="查看视频版本">
              <button
                aria-label="查看视频生成版本"
                onClick={(e) => {
                  e.stopPropagation();
                  setVersionOpen(true);
                }}
                style={{
                  width: 22,
                  height: 22,
                  borderRadius: 5,
                  border: "1px solid rgba(167,139,250,0.4)",
                  background: "rgba(167,139,250,0.12)",
                  color: "#ddd6fe",
                  cursor: "pointer",
                  display: "inline-flex",
                  alignItems: "center",
                  justifyContent: "center",
                  fontSize: 12,
                }}
              >
                <HistoryOutlined />
              </button>
            </Tooltip>
          )}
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
      </div>

      {/* ── Video preview area ── */}
      <div
        style={{
          position: "relative",
          zIndex: 1,
          height: minimal ? 42 : compact ? 76 : 170,
          background: "#0a0912",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          overflow: "hidden",
          borderTop: "1px solid rgba(255,255,255,0.02)",
          borderBottom: "1px solid rgba(0,0,0,0.3)",
        }}
      >
        {minimal ? (
          <PlayCircleOutlined style={{ fontSize: 20, color: "#a78bfa" }} />
        ) : isGen ? (
          <div className="canvas-generation-stage">
            {videoPosterUrl && <img className="canvas-generation-backdrop" src={videoPosterUrl} alt="" loading="lazy" decoding="async" />}
            <div className="canvas-generation-glass canvas-generation-glass-video">
              <div className="canvas-generation-orbit"><VideoCameraOutlined /></div>
              <div className="canvas-generation-title">AI 视频生成中...</div>
              <div className="canvas-generation-subtitle">任务将在后台持续运行</div>
            </div>
          </div>
        ) : hasVideo && videoPlayerOpen ? (
          <video
            src={videoUrl}
            preload="metadata"
            controls
            autoPlay
            style={{ width: "100%", height: "100%", objectFit: "cover" }}
            onLoadedMetadata={(event) => {
              setVideoSize({
                width: event.currentTarget.videoWidth,
                height: event.currentTarget.videoHeight,
                duration: event.currentTarget.duration,
              });
            }}
          />
        ) : hasVideo && videoPosterUrl ? (
          <button
            type="button"
            className="canvas-video-poster"
            onClick={(event) => {
              event.stopPropagation();
              setVideoPlayerOpen(true);
            }}
            title="点击播放视频"
          >
            <img src={videoPosterUrl} alt={`${segmentId} 视频封面`} loading="lazy" decoding="async" />
            <span className="canvas-video-poster-play"><PlayCircleOutlined /></span>
          </button>
        ) : hasVideo ? (
          <button
            type="button"
            onClick={(event) => {
              event.stopPropagation();
              setVideoPlayerOpen(true);
            }}
            style={{
              width: "100%", height: "100%", border: 0, cursor: "pointer",
              background: "linear-gradient(145deg, #171225, #0a0912)", color: "#c4b5fd",
              display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", gap: 8,
            }}
            title="点击播放视频"
          >
            <PlayCircleOutlined style={{ fontSize: 38 }} />
            <span style={{ fontSize: 11 }}>点击播放</span>
          </button>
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
        {videoUrl && (
          <div className="canvas-media-actions">
            <Tooltip title="放大播放"><button aria-label="放大播放视频" onClick={(event) => { event.stopPropagation(); setVideoPlayerOpen(true); }}><FullscreenOutlined /></button></Tooltip>
            <Tooltip title="下载当前版本"><button aria-label="下载当前视频版本" onClick={downloadCurrentVideo}><DownloadOutlined /></button></Tooltip>
          </div>
        )}
      </div>

      {/* ── Prompt preview / editor ── */}
      {selected && !compact && (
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
              if (!editingPrompt) setPromptExpanded(!promptExpanded);
            }}
            style={{
              display: "flex",
              alignItems: "center",
              gap: 4,
              padding: "4px 10px",
              cursor: editingPrompt ? "default" : "pointer",
              userSelect: "none",
              color: "#546072",
              fontSize: 10,
              fontWeight: 600,
            }}
          >
            {promptExpanded ? "▾" : "▸"} 🎬 视频提示词
            <span style={{ flex: 1 }} />
            {promptExpanded && (
              <button
                onClick={(e) => {
                  e.stopPropagation();
                  if (editingPrompt) {
                    commitEdit();
                  } else {
                    const document = normalizePromptDocument(savedPromptDocument, savedPrompt);
                    const displayText = displayPromptDocument(document, availableMedia, savedPrompt);
                    setDraftPrompt(displayText);
                    setDraftPromptDocument({ ...document, text: displayText, references: document.references.map((reference) => {
                      const item = availableMedia.find((candidate) => reference.assetId ? candidate.assetId === reference.assetId : candidate.nodeId === reference.nodeId);
                      return item?.name ? { ...reference, label: item.name } : reference;
                    }) });
                    setEditingPrompt(true);
                  }
                }}
                style={{
                  background: editingPrompt ? "rgba(74,222,128,0.12)" : "transparent",
                  border: editingPrompt ? "1px solid rgba(74,222,128,0.3)" : "1px solid rgba(167,139,250,0.25)",
                  borderRadius: 4,
                  color: editingPrompt ? "#4ade80" : "#a78bfa",
                  cursor: "pointer",
                  fontSize: 9,
                  padding: "1px 6px",
                }}
              >
                <EditOutlined style={{ marginRight: 2 }} />
                {editingPrompt ? "完成" : "编辑"}
              </button>
            )}
            <span style={{ color: "#3a4557", fontSize: 9 }}>
              {(editingPrompt ? draftPrompt : savedPrompt).length}字
            </span>
          </div>
          {editingPrompt && promptExpanded ? (
            <div style={{ padding: "2px 10px 8px" }}>
              <textarea
                ref={textareaRef}
                aria-label="视频提示词"
                autoFocus
                value={draftPrompt}
                onChange={(e) => {
                  const next = e.target.value;
                  setDraftPrompt(next);
                  setDraftPromptDocument((document) => ({ ...document, text: next }));
                  const cursor = e.target.selectionStart ?? next.length;
                  setMentionMenuOpen(/@[^\s@]*$/.test(next.slice(0, cursor)));
                }}
                onClick={(e) => e.stopPropagation()}
                onMouseDown={(e) => e.stopPropagation()}
                onBlur={() => {
                  if (draftPrompt !== savedPrompt && draftPrompt.trim()) {
                    firePromptChange(draftPrompt);
                  }
                  setEditingPrompt(false);
                }}
                onKeyDown={(e) => {
                  if (e.key === "Escape") {
                    setDraftPrompt(savedPrompt);
                    setEditingPrompt(false);
                  }
                }}
                placeholder="输入视频提示词；输入 @ 可选择资产，也可直接写 @资产名..."
                style={{
                  width: "100%",
                  minHeight: 92,
                  maxHeight: 220,
                  resize: "vertical",
                  background: "rgba(0,0,0,0.35)",
                  border: "1px solid rgba(167,139,250,0.28)",
                  borderRadius: 6,
                  color: "#d8d1f7",
                  fontSize: 11,
                  lineHeight: 1.55,
                  padding: "6px 8px",
                  outline: "none",
                  fontFamily: "inherit",
                  overflowY: "auto",
                }}
                />
              {mentionMenuOpen && pickerMedia.length > 0 && (
                <div className="canvas-mention-menu">
                  {pickerMedia.map((item) => {
                    return (
                      <button key={item.nodeId} onPointerDown={(event) => {
                        event.preventDefault();
                        event.stopPropagation();
                        insertMentionAtCursor(item);
                      }} onMouseDown={(event) => { event.preventDefault(); event.stopPropagation(); }} onClick={(event) => {
                        event.preventDefault();
                        event.stopPropagation();
                      }}><span>{item.connected ? "已连接" : "当前画布"}</span>{item.name} · {item.mediaType}</button>
                    );
                  })}
                </div>
              )}
              {!mentionMenuOpen && draftPromptDocument.references.length > 0 && (
                <div style={{ marginTop: 5, display: "flex", flexWrap: "wrap", gap: 4 }}>
                  {draftPromptDocument.references.map((reference) => {
                    const item = availableMedia.find((candidate) => reference.assetId ? candidate.assetId === reference.assetId : candidate.nodeId === reference.nodeId);
                    const isMissing = !item;
                    return (
                      <button
                        key={reference.assetId || reference.nodeId}
                        onPointerDown={(e) => {
                          e.preventDefault();
                          e.stopPropagation();
                          setDraftPromptDocument((document) => removePromptReference(document, reference));
                          setDraftPrompt((text) => text.replace(`@${reference.label}`, "").replace(/ {2,}/g, " "));
                        }}
                        onMouseDown={(e) => { e.preventDefault(); e.stopPropagation(); }}
                        onClick={(e) => { e.preventDefault(); e.stopPropagation(); }}
                        title={isMissing ? "引用的资产已删除或不可用，点击移除" : `${item?.role || "参考素材"} — ${item?.name || item?.nodeId}`}
                        style={{
                          background: isMissing ? "rgba(248,113,113,0.12)" : item?.mediaType === "audio" ? "rgba(45,212,191,0.10)" : "rgba(167,139,250,0.10)",
                          border: isMissing ? "1px solid rgba(248,113,113,0.5)" : item?.mediaType === "audio" ? "1px solid rgba(45,212,191,0.24)" : "1px solid rgba(167,139,250,0.25)",
                          borderRadius: 4,
                          color: isMissing ? "#fca5a5" : item?.mediaType === "audio" ? "#5eead4" : "#c4b5fd",
                          cursor: "pointer",
                          padding: "1px 6px",
                          fontSize: 9,
                          whiteSpace: "nowrap",
                        }}
                      >
                        {item?.mediaType === "audio" ? <AudioOutlined /> : <PictureOutlined />} @{item?.name || reference.label}{isMissing ? " ⚠" : " ×"}
                      </button>
                    );
                  })}
                </div>
              )}
              {referenceText && (
                <div style={{ marginTop: 5, color: "#6b7280", fontSize: 9, lineHeight: 1.45, whiteSpace: "pre-wrap" }}>
                  生成时会自动附加：{"\n"}{referenceText}
                </div>
              )}
            </div>
          ) : promptExpanded && (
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
              {renderPromptMentions(savedPrompt, referenceMedia)}
            </div>
          )}
        </div>
      )}

      {/* ── Scene label ── */}
      {selected && !compact && scene && (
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
      {selected && !compact && <div
        style={{
          position: "relative",
          zIndex: 1,
          padding: "6px 12px",
          fontSize: 9,
          color: "#475569",
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          flexWrap: "wrap",
          gap: 6,
        }}
      >
        <div className="nodrag nowheel" style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6, width: "100%" }}>
          <select aria-label="视频生成模型" value={model} onChange={(event) => {
            const nextModel = event.target.value;
            const nextResolution = nextModel === "runninghub-cn-minimax-h3" ? "2K" : "480p";
            patchNode({ model: nextModel, resolution: nextResolution });
          }} style={{ gridColumn: "1 / -1", minWidth: 0, background: "#151121", color: "#c4b5fd", border: "1px solid #3c3150", borderRadius: 5, padding: "3px 5px", fontSize: 9 }}>
            <option value="default">默认视频模型（火山）</option>
            <option value="ark" disabled={!arkCompatibility.compatible} title={arkCompatibility.reasons[0]}>火山方舟 Seedance</option>
            <option value="runninghub-cn-seedance-mini">RunningHub 国内 · Seedance 2.0 Mini（省钱）</option>
            <option value="runninghub-cn-seedance">RunningHub 国内 · Seedance 2.0 标准版</option>
            <option value="runninghub-cn-minimax-h3">RunningHub 国内 · MiniMax H3</option>
            <option value="runninghub-cn-wan-3.0">RunningHub 国内 · Wan 3.0</option>
          </select>
          <select aria-label="视频生成分辨率" value={effectiveResolution} onChange={(event) => patchNode({ resolution: event.target.value })} style={{ background: "#151121", color: "#c4b5fd", border: "1px solid #3c3150", borderRadius: 5, padding: "3px 5px", fontSize: 9 }}>
            {resolutionOptions.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
          </select>
          <select aria-label="视频生成比例" value={ratio} onChange={(event) => patchNode({ ratio: event.target.value })} style={{ background: "#151121", color: "#c4b5fd", border: "1px solid #3c3150", borderRadius: 5, padding: "3px 5px", fontSize: 9 }}>
            <option>16:9</option><option>9:16</option><option>1:1</option>
          </select>
        </div>
        {(referenceMedia.length > 0 || selected) && <div style={{ color: "#81749e", fontSize: 9, marginTop: 4 }}>
          {referenceCounts.image} 图{referenceCounts.video ? ` · ${referenceCounts.video} 视频` : ""}{referenceCounts.audio ? ` · ${referenceCounts.audio} 音频` : ""} · {videoOperation === "text_to_video" ? "文生视频" : videoOperation === "image_to_video" ? "图生视频" : "参考生视频"}
        </div>}
        {videoCompatibilityReason && <div role="alert" style={{ color: "#fca5a5", fontSize: 9, marginTop: 4 }}>{videoCompatibilityReason}</div>}
        <span>🎥 视频节点</span>
        <button
          disabled={isGen || !savedPrompt}
          onClick={handleGenerateClick}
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
      </div>}
      <Modal
        title={`${segmentId || "视频节点"} 视频版本`}
        open={versionOpen}
        footer={null}
        width={820}
        onCancel={() => setVersionOpen(false)}
      >
        <div style={{ display: "grid", gap: 10, maxHeight: "70vh", overflow: "auto" }}>
          {currentVideoVersion && compareVideoVersion && currentVideoVersion.id !== compareVideoVersion.id && (
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10, padding: 10, border: "1px solid rgba(167,139,250,.36)", borderRadius: 8, background: "rgba(76,47,122,.16)" }}>
              {[{ label: "当前版本", version: currentVideoVersion }, { label: "对比版本", version: compareVideoVersion }].map(({ label, version }) => (
                <div key={version.id} style={{ minWidth: 0 }}>
                  <div style={{ color: "#ddd6fe", fontSize: 11, fontWeight: 700, marginBottom: 5 }}>{label}</div>
                  {version.thumbnailUrl ? <img src={version.thumbnailUrl} alt={label} style={{ width: "100%", aspectRatio: "16 / 9", objectFit: "cover", borderRadius: 5 }} /> : <video src={version.url} preload="metadata" muted controls style={{ width: "100%", aspectRatio: "16 / 9", objectFit: "cover", borderRadius: 5 }} />}
                  <div style={{ color: "#a5b4fc", fontSize: 10, marginTop: 4, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{version.prompt || "未记录提示词"}</div>
                </div>
              ))}
            </div>
          )}
          {videoVersions.length === 0 ? (
            <div style={{ color: "#6b7280" }}>还没有生成版本</div>
          ) : (
            [...videoVersions].reverse().map((version, index) => (
              <div
                key={version.id}
                style={{
                  display: "grid",
                  gridTemplateColumns: "220px 1fr auto",
                  gap: 12,
                  alignItems: "center",
                  border: version.id === currentVersionId ? "1px solid #a78bfa" : "1px solid #2f2542",
                  borderRadius: 8,
                  padding: 10,
                  background: version.id === currentVersionId ? "rgba(167,139,250,0.08)" : "#111827",
                }}
              >
                {version.thumbnailUrl ? (
                  <img src={version.thumbnailUrl} alt="视频版本封面" loading="lazy" decoding="async" style={{ width: 220, aspectRatio: "16 / 9", objectFit: "cover", borderRadius: 6, background: "#050712" }} />
                ) : (
                  <video src={version.url} preload="metadata" controls style={{ width: 220, aspectRatio: "16 / 9", objectFit: "cover", borderRadius: 6, background: "#050712" }} />
                )}
                <div style={{ minWidth: 0 }}>
                  <div style={{ color: "#ede9fe", fontWeight: 600, marginBottom: 4 }}>
                    版本 {videoVersions.length - index}
                    {version.id === currentVersionId ? " · 当前使用" : ""}
                    {version.id === approvedVersionId ? " · 已确认" : ""}
                  </div>
                  <div style={{ color: "#a78bfa", fontSize: 12, marginBottom: 6 }}>
                    {version.createdAt ? new Date(version.createdAt * 1000).toLocaleString() : "未知时间"}
                    {version.provider ? ` · ${version.provider}` : ""}
                    {version.resolution ? ` · ${version.resolution}` : ""}
                  </div>
                  <div style={{ color: "#9ca3af", fontSize: 12, lineHeight: 1.5, maxHeight: 58, overflow: "hidden" }}>
                    {version.prompt || "没有记录提示词"}
                  </div>
                </div>
                <Space direction="vertical" size={6}>
                  <Button size="small" onClick={(e) => { e.stopPropagation(); setCompareVersionId(version.id); }}>比较</Button>
                  <Button
                    size="small"
                    disabled={version.id === currentVersionId}
                    onClick={(e) => {
                      e.stopPropagation();
                      window.dispatchEvent(new CustomEvent("canvas-version-select", { detail: { nodeId: id, version } }));
                      setVersionOpen(false);
                    }}
                  >
                    使用
                  </Button>
                  <Button
                    size="small"
                    type={version.id === approvedVersionId ? "primary" : "default"}
                    icon={<StarFilled />}
                    disabled={version.id === approvedVersionId}
                    onClick={(e) => {
                      e.stopPropagation();
                      window.dispatchEvent(new CustomEvent("canvas-version-approve", { detail: { nodeId: id, versionId: version.id } }));
                    }}
                  >
                    {version.id === approvedVersionId ? "已确认" : "确认"}
                  </Button>
                </Space>
              </div>
            ))
          )}
        </div>
      </Modal>
    </div>
  );
}

export default memo(VideoNode);
