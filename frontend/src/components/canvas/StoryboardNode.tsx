import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Handle, Position, useReactFlow, type NodeProps } from "@xyflow/react";
import { Button, Modal, Space, Tag, Tooltip } from "antd";
import { PictureOutlined, CaretDownOutlined, CaretRightOutlined, DownloadOutlined, EditOutlined, FullscreenOutlined, HistoryOutlined, StarFilled } from "@ant-design/icons";
import { appendPromptReference, collectInputImages, displayPromptDocument, getAvailableMedia, normalizePromptDocument, removePromptReference, type InputImage, type InputMedia, type PromptDocument } from "../../utils/canvasUtils";
import { canvasPreviewUrl } from "../../api/utils";
import { startQuickConnectGesture } from "../../utils/quickConnectGesture";
import { CANVAS_MODEL_CAPABILITIES, evaluateGenerationSpec } from "../../utils/canvasGenerationSpec";

interface StoryboardNodeData {
  segmentId: string;
  name?: string;
  scene: string;
  duration: number;
  preview: string;
  prompt?: string;
  promptDocument?: PromptDocument;
  imageUrl?: string;
  status?: string;
  imagePool?: string[];
  onRender?: (segmentId: string, prompt: string, model?: string, promptDocument?: PromptDocument) => void;
  isRendering?: boolean;
  canvasDetail?: "full" | "compact" | "minimal";
  onImageClick?: (imageUrl: string, label: string) => void;
  /** Connected asset metadata — displayed as small chips */
  assetChips?: Array<{ id: string; name: string; kind?: string }>;
  versions?: CanvasMediaVersion[];
  currentVersionId?: string;
  approvedVersionId?: string;
  model?: string;
  ratio?: string;
}

interface CanvasMediaVersion {
  id: string;
  kind: "image" | "video";
  url: string;
  prompt?: string;
  model?: string;
  jobId?: string;
  provider?: string;
  createdAt?: number;
  status?: string;
}

const NODE_W = 280;

function promptTitle(prompt: string): string {
  const compact = prompt.replace(/\s+/g, " ").replace(/@[^\s@]+/g, "").trim();
  return compact ? compact.slice(0, 18) : "未命名构图";
}

function StoryboardNode({ data, selected, id }: NodeProps) {
  const nodeData = data as unknown as StoryboardNodeData;
  const {
    segmentId,
    name,
    scene,
    duration,
    preview,
    prompt: savedPrompt,
    promptDocument: savedPromptDocument,
    imageUrl,
    onRender,
    isRendering,
    canvasDetail = "full",
    onImageClick,
    assetChips,
    versions = [],
    currentVersionId,
    approvedVersionId,
    model = "default",
    ratio = "16:9",
  } = nodeData;
  const displayName = name || (segmentId.startsWith("shot-") ? promptTitle(savedPrompt || preview || "") : segmentId);

  // ── Lazy compute connectedImages using ReactFlow state (avoids O(N×E) in parent) ──
  const { getNodes, getEdges } = useReactFlow();
  const promptText = savedPrompt || preview || "";
  const [promptExpanded, setPromptExpanded] = useState(false);
  const [editingPrompt, setEditingPrompt] = useState(false);
  const [draftPrompt, setDraftPrompt] = useState(promptText);
  const [draftPromptDocument, setDraftPromptDocument] = useState<PromptDocument>(() => normalizePromptDocument(savedPromptDocument, promptText));
  const [versionOpen, setVersionOpen] = useState(false);
  const [compareVersionId, setCompareVersionId] = useState<string | null>(null);
  const [imageSize, setImageSize] = useState<{ width: number; height: number } | null>(null);
  const [mentionMenuOpen, setMentionMenuOpen] = useState(false);
  const [hovered, setHovered] = useState(false);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    setImageSize(null);
  }, [imageUrl]);

  useEffect(() => {
    if (!selected) {
      setEditingPrompt(false);
      setMentionMenuOpen(false);
    }
  }, [selected]);

  // Only compute connectedImages when prompt is expanded (avoids work during drag)
  const connectedImages: InputImage[] = useMemo(() => {
    if (!promptExpanded && !selected) return [];
    return collectInputImages(id, getNodes(), getEdges());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, getNodes(), getEdges(), promptExpanded, selected]);
  const availableImages = useMemo(() => getAvailableMedia(id, getNodes(), getEdges()).filter((item) => item.mediaType === "image"), [id, getNodes(), getEdges(), promptExpanded, selected]);
  const mentionQuery = (draftPrompt.slice(0, textareaRef.current?.selectionStart ?? draftPrompt.length).match(/@([^\s@]*)$/)?.[1] || "").toLocaleLowerCase();
  const pickerImages = availableImages.filter((item) => !mentionQuery || `${item.name} ${item.role || ""}`.toLocaleLowerCase().includes(mentionQuery));

  // ── Fire prompt change via window event (avoids per-keystroke state sync) ──
  const firePromptChange = useCallback(
    (newPrompt: string) => {
      window.dispatchEvent(
        new CustomEvent("storyboard-prompt-change", {
          detail: {
            nodeId: id,
            prompt: newPrompt,
            promptDocument: { ...draftPromptDocument, text: newPrompt },
            ...(name ? {} : { name: promptTitle(newPrompt) }),
          },
        }),
      );
    },
    [id, draftPromptDocument, name],
  );

  const handleRenderClick = useCallback(
    (e: React.MouseEvent) => {
      e.stopPropagation();
      // Auto-commit draft if still in editing mode
      if (editingPrompt && draftPrompt.trim()) {
        firePromptChange(draftPrompt);
        setEditingPrompt(false);
      }
      const textToUse = editingPrompt ? draftPrompt : promptText;
      if (onRender) onRender(segmentId, textToUse || promptText, model === "default" ? undefined : model, editingPrompt ? { ...draftPromptDocument, text: textToUse } : normalizePromptDocument(savedPromptDocument, textToUse));
    },
    [onRender, segmentId, promptText, editingPrompt, draftPrompt, draftPromptDocument, savedPromptDocument, firePromptChange, model],
  );

  const patchNode = useCallback((patch: Record<string, unknown>) => {
    window.dispatchEvent(new CustomEvent("canvas-node-data-change", { detail: { nodeId: id, patch } }));
  }, [id]);

  const handleImgError = useCallback(
    (e: React.SyntheticEvent<HTMLImageElement>) => {
      e.currentTarget.style.display = "none";
      const fallback = e.currentTarget.parentElement?.querySelector(
        ".sn-img-fallback",
      ) as HTMLElement;
      if (fallback) fallback.style.display = "flex";
    },
    [],
  );

  const commitEdit = useCallback(() => {
    setEditingPrompt(false);
    if (draftPrompt !== promptText) {
      firePromptChange(draftPrompt);
    }
  }, [firePromptChange, draftPrompt, promptText]);

  const insertAtCursor = useCallback(
    (text: string) => {
      const ta = textareaRef.current;
      if (!ta) return;
      const start = ta.selectionStart ?? ta.value.length;
      const end = ta.selectionEnd ?? ta.value.length;
      const before = ta.value.slice(0, start);
      const after = ta.value.slice(end);
      const newText = before + text + after;
      setDraftPrompt(newText);
      // Restore cursor after React re-render
      requestAnimationFrame(() => {
        ta.focus();
        const pos = start + text.length;
        ta.setSelectionRange(pos, pos);
      });
    },
    [],
  );

  const insertMentionAtCursor = useCallback((item: InputMedia) => {
    const ta = textareaRef.current;
    if (!ta) return;
    const cursor = ta.selectionStart ?? ta.value.length;
    const prefix = ta.value.slice(0, cursor);
    const match = prefix.match(/@[^\s@]*$/);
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

  const downloadCurrentImage = useCallback((event: React.MouseEvent) => {
    event.stopPropagation();
    if (!imageUrl) return;
    const link = document.createElement("a");
    link.href = imageUrl;
    link.download = `${segmentId || "构图"}.png`;
    document.body.appendChild(link);
    link.click();
    link.remove();
  }, [imageUrl, segmentId]);

  const isReady = !!imageUrl;
  const compact = canvasDetail !== "full";
  const minimal = canvasDetail === "minimal";
  const resolutionTip = imageSize
    ? `分辨率：${imageSize.width} × ${imageSize.height}（${(imageSize.width / imageSize.height).toFixed(2)}:1）`
    : undefined;
  const imageVersions = versions.filter((item) => item.kind === "image" && item.url);
  const displayLines = promptText.substring(0, promptExpanded ? 3000 : 120);
  const promptTruncated = promptText.length > (promptExpanded ? 3000 : 120);
  const imageCompatibility = useMemo(() => evaluateGenerationSpec({
    modelId: model === "default" ? undefined : model,
    input: { text: editingPrompt ? draftPrompt : promptText, images: connectedImages },
    operation: connectedImages.length ? "image_to_image" : "text_to_image",
    parameters: { ratio },
  }, CANVAS_MODEL_CAPABILITIES), [connectedImages, draftPrompt, editingPrompt, model, promptText, ratio]);
  const imageCompatibilityReason = imageCompatibility.reasons.find((reason) => !reason.startsWith("缺少文本输入"));
  const openAiCompatibility = useMemo(() => evaluateGenerationSpec({
    modelId: "openai",
    input: { text: "模型选择", images: connectedImages },
    operation: connectedImages.length ? "image_to_image" : "text_to_image",
    parameters: { ratio },
  }, CANVAS_MODEL_CAPABILITIES), [connectedImages, ratio]);
  const currentImageVersion = imageVersions.find((version) => version.id === currentVersionId) || imageVersions[imageVersions.length - 1];
  const compareImageVersion = imageVersions.find((version) => version.id === compareVersionId);
  // A fresh node has no media to inspect.  Its primary surface should be the
  // prompt input and generate action, not an empty image placeholder.
  const isEmptyDraft = !imageUrl && !isRendering;

  return (
    <div
      className={`storyboard-node-card${isRendering ? " canvas-node--running" : status === "failed" ? " canvas-node--failed" : approvedVersionId ? " canvas-node--approved" : ""}`}
      title={resolutionTip}
      aria-busy={isRendering || undefined}
      aria-invalid={status === "failed" || undefined}
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
      style={{
        width: NODE_W,
        background: selected
          ? "linear-gradient(145deg, rgba(30,45,66,0.95) 0%, rgba(20,30,46,0.98) 100%)"
          : "linear-gradient(145deg, rgba(20,28,40,0.92) 0%, rgba(14,20,30,0.96) 100%)",
        border: selected ? "1.5px solid #c5f955" : "1.5px solid rgba(255,255,255,0.12)",
        borderRadius: 12,
        fontSize: 13,
        boxShadow: selected
          ? "0 0 0 1px rgba(112,167,255,0.25), 0 8px 32px rgba(0,0,0,0.5), inset 0 1px 0 rgba(255,255,255,0.03)"
          : "0 4px 16px rgba(0,0,0,0.4), inset 0 1px 0 rgba(255,255,255,0.02)",
        transition: "border-color 0.15s, box-shadow 0.15s, background 0.15s",
        overflow: "visible",
        position: "relative",
      }}
    >
      {/* Glass reflection sheen */}
      <div
        style={{
          position: "absolute",
          inset: 0,
          borderRadius: 12,
          background:
            "radial-gradient(ellipse at 50% 0%, rgba(112,167,255,0.06) 0%, transparent 60%)",
          pointerEvents: "none",
          zIndex: 0,
        }}
      />

      {/* ── ReactFlow handles ── */}
      {(["left", "right"] as const).map((side) => {
        return (
          <Handle
            key={side}
            id={`quick-${side}`}
            type={side === "left" ? "target" : "source"}
            position={side === "left" ? Position.Left : Position.Right}
            className="canvas-quick-connect-handle"
            aria-label={`${side === "left" ? "上游" : "下游"}新建节点`}
            title={`拖动新建${side === "left" ? "上游" : "下游"}节点；点击打开菜单`}
            style={{
              background: "#c5f955",
              border: "2px solid #181818",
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
            border: "1px solid rgba(197,249,85,.8)", background: "#161b18", color: "#c5f955",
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
          borderBottom: "1px solid rgba(30,41,59,0.6)",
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
              background: isReady
                ? "linear-gradient(135deg, #1a4a2e, #2d6b4a)"
                : "linear-gradient(135deg, #1e2d42, #1a2840)",
              color: isReady ? "#a8ea74" : "#c5f955",
              fontSize: 11,
              fontWeight: 700,
              boxShadow: isReady
                ? "0 0 8px rgba(74,222,128,0.3)"
                : "0 0 8px rgba(112,167,255,0.2)",
            }}
          >
            {isReady ? "✓" : (segmentId.match(/(?:^|[^A-Z])(S\d+)$/)?.[1] || "AI")}
          </span>
          <strong style={{ color: "#c5f955", fontSize: 12, letterSpacing: "0.02em" }}>
            {displayName}
          </strong>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
          {approvedVersionId && (
            <Tooltip title="已有确认版本">
              <StarFilled style={{ color: "#facc15", fontSize: 13 }} />
            </Tooltip>
          )}
          {imageVersions.length > 0 && (
            <Tooltip title="查看生成版本">
              <button
                aria-label="查看图片生成版本"
                onClick={(e) => {
                  e.stopPropagation();
                  setVersionOpen(true);
                }}
                style={{
                  width: 22,
                  height: 22,
                  borderRadius: 5,
                  border: "1px solid rgba(112,167,255,0.35)",
                  background: "rgba(112,167,255,0.12)",
                  color: "#b8d6ff",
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
          <span
            style={{
              color: "#ffc66d",
              fontSize: 11,
              background: "rgba(255,198,109,0.12)",
              padding: "1px 6px",
              borderRadius: 4,
              fontWeight: 500,
            }}
          >
            {duration}s
          </span>
        </div>
      </div>

      {/* ── Image / placeholder area ── */}
      <div
        style={{
          position: "relative",
          zIndex: 1,
          height: 155,
          background: "#0b0e13",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          overflow: "hidden",
          borderTop: "1px solid rgba(255,255,255,0.02)",
          borderBottom: "1px solid rgba(0,0,0,0.3)",
        }}
      >
        {minimal ? (
          <div style={{ color: "#93a0b2", fontSize: 10 }}>{segmentId}</div>
        ) : isRendering ? (
          <div className="canvas-generation-stage">
            {imageUrl && <img className="canvas-generation-backdrop" src={canvasPreviewUrl(imageUrl, 640)} alt="" loading="lazy" decoding="async" />}
            <div className="canvas-generation-glass canvas-generation-glass-image">
              <div className="canvas-generation-orbit"><PictureOutlined /></div>
              <div className="canvas-generation-title">AI 图片生成中...</div>
              <div className="canvas-generation-subtitle">约 30-90 秒 · 可切换页面</div>
            </div>
          </div>
        ) : imageUrl ? (
          <>
            <img
              src={canvasPreviewUrl(imageUrl, 640)}
              alt={displayName}
              style={{
                width: "100%",
                height: "100%",
                objectFit: "cover",
                // Clicking the image is a normal node-selection gesture. The
                // explicit top-right fullscreen action is the only way to open
                // the image viewer, so canvas navigation remains predictable.
                cursor: "default",
              }}
              onLoad={(event) => {
                setImageSize({ width: event.currentTarget.naturalWidth, height: event.currentTarget.naturalHeight });
              }}
              onError={handleImgError}
            />
            <div
              className="sn-img-fallback"
              style={{
                display: "none",
                flexDirection: "column",
                alignItems: "center",
                gap: 4,
              }}
            >
              <PictureOutlined style={{ fontSize: 28, color: "#f4a54d" }} />
              <span style={{ fontSize: 10, color: "#f4a54d" }}>图片加载失败</span>
            </div>
          </>
        ) : selected && !compact ? (
          <div className="canvas-empty-prompt" onClick={(event) => event.stopPropagation()} onMouseDown={(event) => event.stopPropagation()}>
            <div className="canvas-empty-prompt-title"><PictureOutlined /> 新构图</div>
            <textarea
              ref={textareaRef}
              aria-label="新构图提示词"
              autoFocus
              value={draftPrompt}
              onFocus={() => setEditingPrompt(true)}
              onChange={(event) => {
                const next = event.target.value;
                setDraftPrompt(next);
                setDraftPromptDocument((document) => ({ ...document, text: next }));
                const cursor = event.target.selectionStart ?? next.length;
                setMentionMenuOpen(/@[^\s@]*$/.test(next.slice(0, cursor)));
              }}
              onBlur={() => {
                if (draftPrompt !== promptText && draftPrompt.trim()) firePromptChange(draftPrompt);
                setEditingPrompt(false);
              }}
              onKeyDown={(event) => {
                if (event.key === "Escape") {
                  setDraftPrompt(promptText);
                  setEditingPrompt(false);
                }
              }}
              placeholder="描述想生成的画面；输入 @ 可引用资产"
            />
            {mentionMenuOpen && pickerImages.length > 0 && (
              <div className="canvas-mention-menu">
                {pickerImages.map((img) => (
                  <button key={img.nodeId} onPointerDown={(event) => { event.preventDefault(); event.stopPropagation(); insertMentionAtCursor(img); }}>
                    <span>{img.connected ? "已连接" : "当前画布"}</span>{img.name || img.nodeId}
                  </button>
                ))}
              </div>
            )}
            {!mentionMenuOpen && draftPromptDocument.references.length > 0 && (
              <div className="canvas-reference-chips" style={{ marginTop: 4, display: "flex", flexWrap: "wrap", gap: 3, fontSize: 9 }}>
                <span style={{ color: "#3a4557", lineHeight: "18px" }}>已引用: </span>
                {draftPromptDocument.references.map((reference) => {
                  const image = availableImages.find((candidate) => reference.assetId ? candidate.assetId === reference.assetId : candidate.nodeId === reference.nodeId);
                  const missing = !image;
                  return <button
                    key={reference.assetId || reference.nodeId}
                    aria-label={`@${image?.name || reference.label}${missing ? " 无效引用" : " 移除引用"}`}
                    onPointerDown={(event) => {
                      event.preventDefault();
                      event.stopPropagation();
                      setDraftPromptDocument((document) => removePromptReference(document, reference));
                      setDraftPrompt((text) => text.replace(`@${reference.label}`, "").replace(/ {2,}/g, " "));
                    }}
                    title={missing ? "资产不可用，点击移除" : "点击移除引用"}
                    style={{
                      background: missing ? "rgba(248,113,113,0.10)" : "rgba(112,167,255,0.08)",
                      border: missing ? "1px solid rgba(248,113,113,0.45)" : "1px solid rgba(112,167,255,0.2)",
                      borderRadius: 3, color: missing ? "#fca5a5" : "#70a7ff", cursor: "pointer", padding: "1px 5px", fontSize: 9,
                    }}
                  >@{image?.name || reference.label}{missing ? " ⚠" : " ×"}</button>;
                })}
              </div>
            )}
            <div className="canvas-empty-prompt-hint">先写提示词，再选择模型并生成</div>
          </div>
        ) : (
          <div style={{ textAlign: "center", padding: 16 }}>
            <PictureOutlined style={{ fontSize: 32, color: "#303947" }} />
            <div
              style={{
                fontSize: 10,
                color: "#546072",
                marginTop: 6,
                lineHeight: 1.4,
                maxWidth: 230,
                overflow: "hidden",
                display: "-webkit-box",
                WebkitLineClamp: 2,
                WebkitBoxOrient: "vertical",
              }}
            >
              {preview ? `💬 ${preview.substring(0, 80)}...` : "暂无提示词，请先生成"}
            </div>
          </div>
        )}

        {imageUrl && (
          <div className="canvas-media-actions">
            <Tooltip title="放大查看"><button aria-label="放大查看图片" onClick={(event) => { event.stopPropagation(); onImageClick?.(imageUrl, displayName); }}><FullscreenOutlined /></button></Tooltip>
            <Tooltip title="下载当前版本"><button aria-label="下载当前图片版本" onClick={downloadCurrentImage}><DownloadOutlined /></button></Tooltip>
          </div>
        )}
      </div>

      {/* ── Prompt preview / editor ── */}
      {selected && !compact && !isEmptyDraft && <div
        style={{
          position: "relative",
          zIndex: 1,
          borderBottom: "1px solid rgba(30,41,59,0.5)",
        }}
      >
        {/* Header row */}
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
            letterSpacing: "0.03em",
          }}
        >
          {promptExpanded ? <CaretDownOutlined /> : <CaretRightOutlined />}
          💬 提示词
          <span style={{ flex: 1 }} />
          {promptExpanded && (
            <button
              onClick={(e) => {
                e.stopPropagation();
                if (editingPrompt) {
                  commitEdit();
                  } else {
                    const document = normalizePromptDocument(savedPromptDocument, promptText);
                    const displayText = displayPromptDocument(document, availableImages, promptText);
                    setDraftPrompt(displayText);
                    setDraftPromptDocument({ ...document, text: displayText, references: document.references.map((reference) => {
                      const item = availableImages.find((candidate) => reference.assetId ? candidate.assetId === reference.assetId : candidate.nodeId === reference.nodeId);
                      return item?.name ? { ...reference, label: item.name } : reference;
                    }) });
                    setEditingPrompt(true);
                }
              }}
              style={{
                background: editingPrompt ? "rgba(74,222,128,0.12)" : "transparent",
                border: editingPrompt ? "1px solid rgba(74,222,128,0.3)" : "1px solid rgba(112,167,255,0.2)",
                borderRadius: 4,
                color: editingPrompt ? "#4ade80" : "#93a0b2",
                cursor: "pointer",
                fontSize: 9,
                padding: "1px 6px",
                transition: "all 0.15s",
              }}
            >
              <EditOutlined style={{ marginRight: 2 }} />
              {editingPrompt ? "完成" : "编辑"}
            </button>
          )}
          <span style={{ color: "#3a4557", fontSize: 9 }}>
            {editingPrompt ? draftPrompt.length : promptText.length}字
          </span>
        </div>

        {editingPrompt && promptExpanded ? (
          <div style={{ padding: "2px 10px 6px" }}>
            <textarea
              ref={textareaRef}
              aria-label="图片提示词"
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
                // Auto-commit on blur if text changed
                if (draftPrompt !== promptText && draftPrompt.trim()) {
                  firePromptChange(draftPrompt);
                }
                setEditingPrompt(false);
              }}
              onKeyDown={(e) => {
                if (e.key === "Escape") {
                  setDraftPrompt(promptText);
                  setEditingPrompt(false);
                }
              }}
              placeholder="输入提示词；输入 @ 选择已连接或当前画布资产..."
              style={{
                width: "100%",
                minHeight: 80,
                maxHeight: 200,
                resize: "vertical",
                background: "rgba(0,0,0,0.35)",
                border: "1px solid rgba(112,167,255,0.25)",
                borderRadius: 6,
                color: "#cbd3de",
                fontSize: 11,
                lineHeight: 1.55,
                padding: "6px 8px",
                outline: "none",
                fontFamily: "inherit",
                overflowY: "auto",
              }}
            />
            {mentionMenuOpen && pickerImages.length > 0 && (
              <div className="canvas-mention-menu">
                {pickerImages.map((img) => (
                  <button key={img.nodeId} onPointerDown={(event) => {
                    event.preventDefault();
                    event.stopPropagation();
                    insertMentionAtCursor(img);
                  }} onMouseDown={(event) => { event.preventDefault(); event.stopPropagation(); }} onClick={(event) => {
                    event.preventDefault();
                    event.stopPropagation();
                  }}>
                    <span>{img.connected ? "已连接" : "当前画布"}</span>{img.name || img.nodeId}
                  </button>
                ))}
              </div>
            )}
            {!mentionMenuOpen && draftPromptDocument.references.length > 0 && (
              <div style={{
                marginTop: 4, display: "flex", flexWrap: "wrap", gap: 3,
                fontSize: 9, color: "#546072",
              }}>
                <span style={{ color: "#3a4557", lineHeight: "18px" }}>已引用: </span>
                {draftPromptDocument.references.map((reference) => {
                  const img = availableImages.find((candidate) => reference.assetId ? candidate.assetId === reference.assetId : candidate.nodeId === reference.nodeId);
                  const missing = !img;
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
                    title={missing ? "资产不可用，点击移除" : `${img?.role || "参考"} — ${img?.name || img?.nodeId}`}
                    style={{
                      background: missing ? "rgba(248,113,113,0.10)" : "rgba(112,167,255,0.08)",
                      border: missing ? "1px solid rgba(248,113,113,0.45)" : "1px solid rgba(112,167,255,0.2)",
                      borderRadius: 3,
                      color: missing ? "#fca5a5" : "#70a7ff",
                      cursor: "pointer",
                      padding: "1px 5px",
                      fontSize: 9,
                      whiteSpace: "nowrap",
                    }}
                  >
                    @{img?.name || reference.label}{missing ? " ⚠" : " ×"}
                  </button>
                  );
                })}
              </div>
            )}
          </div>
        ) : !compact && promptText ? (
          <div
            style={{
              padding: promptExpanded ? "2px 10px 8px" : "2px 10px 6px",
              fontSize: 11,
              color: "#93a0b2",
              lineHeight: 1.5,
              whiteSpace: promptExpanded ? "pre-wrap" : "nowrap",
              overflow: "hidden",
              textOverflow: promptExpanded ? undefined : "ellipsis",
              maxHeight: promptExpanded ? 240 : 36,
              overflowY: promptExpanded ? "auto" : "hidden",
              wordBreak: "break-word",
            }}
          >
            {displayLines}
            {promptTruncated && !promptExpanded && (
              <span style={{ color: "#546072" }}>…</span>
            )}
          </div>
        ) : null}
      </div>}
      {/* End of prompt section */}

      {/* ── Scene label ── */}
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
          borderBottom: "1px solid rgba(30,41,59,0.5)",
        }}
        title={scene}
      >
        {scene || "未命名场景"}
      </div>

      {/* ── Connected asset chips ── */}
      {selected && !compact && assetChips && assetChips.length > 0 && (
        <div
          style={{
            position: "relative",
            zIndex: 1,
            padding: "4px 10px",
            display: "flex",
            flexWrap: "wrap",
            gap: 4,
            borderBottom: "1px solid rgba(30,41,59,0.5)",
          }}
        >
          <span style={{ fontSize: 9, color: "#475569", marginRight: 2, lineHeight: "20px" }}>
            📎
          </span>
          {assetChips.map((chip) => (
            <Tag
              key={chip.id}
              style={{
                fontSize: 9,
                lineHeight: "18px",
                padding: "0 6px",
                margin: 0,
                borderRadius: 3,
                background: "rgba(167,139,250,0.08)",
                border: "1px solid rgba(167,139,250,0.2)",
                color: "#c4b5fd",
              }}
            >
              {chip.name.length > 8 ? chip.name.slice(0, 8) + "…" : chip.name}
            </Tag>
          ))}
        </div>
      )}

      {/* ── Action bar ── */}
      {selected && !compact && onRender && (
        <div style={{ position: "relative", zIndex: 1, padding: "6px 10px" }}>
          <div className="nodrag nowheel" style={{ display: "grid", gridTemplateColumns: "1fr 78px", gap: 6, marginBottom: 6 }}>
            <select aria-label="图片生成模型" value={model} onChange={(event) => patchNode({ model: event.target.value })} style={{ minWidth: 0, background: "#111821", color: "#aeb8c6", border: "1px solid #303947", borderRadius: 6, padding: "4px 6px", fontSize: 10 }}>
              <option value="default">默认图片模型</option><option value="runninghub">RunningHub</option><option value="openai" disabled={!openAiCompatibility.compatible} title={openAiCompatibility.reasons[0]}>OpenAI Image</option>
            </select>
            <select aria-label="图片生成比例" value={ratio} onChange={(event) => patchNode({ ratio: event.target.value })} style={{ background: "#111821", color: "#aeb8c6", border: "1px solid #303947", borderRadius: 6, padding: "4px 6px", fontSize: 10 }}>
              <option>16:9</option><option>9:16</option><option>1:1</option><option>4:3</option>
            </select>
          </div>
          {connectedImages.length > 0 && <div style={{ color: "#708098", fontSize: 9, marginBottom: 5 }}>{connectedImages.length} 图 · {connectedImages.length ? "参考生图" : "文生图"}</div>}
          {imageCompatibilityReason && <div role="alert" style={{ color: "#fca5a5", fontSize: 9, marginBottom: 5 }}>{imageCompatibilityReason}</div>}
          <Button
            block
            size="small"
            icon={<PictureOutlined />}
            onClick={handleRenderClick}
            loading={isRendering}
            disabled={!preview && !(editingPrompt && draftPrompt.trim())}
            style={{
              fontSize: 12,
              borderRadius: 6,
              background: isReady
                ? "rgba(30,41,59,0.6)"
                : "linear-gradient(135deg, #1a3a5c, #1e4d7a)",
              border: isReady ? "1px solid #303947" : "1px solid #2d5a8a",
              color: isReady ? "#93a0b2" : "#70a7ff",
            }}
          >
            {imageUrl ? "🔄 重新生成" : "🎬 生成构图"}
          </Button>
        </div>
      )}
      <Modal
        title={`${segmentId} 构图版本`}
        open={versionOpen}
        footer={null}
        width={760}
        onCancel={() => setVersionOpen(false)}
      >
        <div style={{ display: "grid", gap: 10, maxHeight: "70vh", overflow: "auto" }}>
          {currentImageVersion && compareImageVersion && currentImageVersion.id !== compareImageVersion.id && (
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10, padding: 10, border: "1px solid rgba(112,167,255,.34)", borderRadius: 8, background: "rgba(30,58,95,.18)" }}>
              {[{ label: "当前版本", version: currentImageVersion }, { label: "对比版本", version: compareImageVersion }].map(({ label, version }) => (
                <div key={version.id} style={{ minWidth: 0 }}>
                  <div style={{ color: "#bfdbfe", fontSize: 11, fontWeight: 700, marginBottom: 5 }}>{label}</div>
                  <img src={version.url} alt={label} style={{ width: "100%", aspectRatio: "16 / 9", objectFit: "cover", borderRadius: 5 }} />
                  <div style={{ color: "#94a3b8", fontSize: 10, marginTop: 4, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{version.prompt || "未记录提示词"}</div>
                </div>
              ))}
            </div>
          )}
          {imageVersions.length === 0 ? (
            <div style={{ color: "#6b7280" }}>还没有生成版本</div>
          ) : (
            [...imageVersions].reverse().map((version, index) => (
              <div
                key={version.id}
	                style={{
	                  display: "grid",
	                  gridTemplateColumns: "180px 1fr auto",
                  gap: 12,
                  alignItems: "center",
                  border: version.id === currentVersionId ? "1px solid #70a7ff" : "1px solid #263244",
                  borderRadius: 8,
                  padding: 10,
                  background: version.id === currentVersionId ? "rgba(112,167,255,0.08)" : "#0f172a",
                }}
              >
                <img src={version.url} alt={`版本 ${imageVersions.length - index}`} style={{ width: 180, aspectRatio: "16 / 9", objectFit: "cover", borderRadius: 6 }} />
                <div style={{ minWidth: 0 }}>
	                  <div style={{ color: "#dbeafe", fontWeight: 600, marginBottom: 4 }}>
	                    版本 {imageVersions.length - index}
	                    {version.id === currentVersionId ? " · 当前使用" : ""}
	                    {version.id === approvedVersionId ? " · 已确认" : ""}
                  </div>
                  <div style={{ color: "#94a3b8", fontSize: 12, marginBottom: 6 }}>
                    {version.createdAt ? new Date(version.createdAt * 1000).toLocaleString() : "未知时间"}
                    {version.provider ? ` · ${version.provider}` : ""}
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

export default memo(StoryboardNode);
