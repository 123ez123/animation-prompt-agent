import { useCallback, useEffect, useRef, useState } from "react";
import { Button, Input, Modal, Select, Space, Tooltip, message } from "antd";
import { DownloadOutlined, EditOutlined, FullscreenOutlined, UploadOutlined } from "@ant-design/icons";

type MediaKind = "image" | "video" | "audio";

interface MediaReplaceRequestDetail {
  nodeId: string;
  assetId?: string;
  kind: MediaKind;
  file: File;
  resolve: (url: string) => void;
  reject: (error: unknown) => void;
}

declare global {
  interface WindowEventMap {
    "canvas-media-replace-request": CustomEvent<MediaReplaceRequestDetail>;
  }
}

interface CanvasMediaToolbarProps {
  nodeId: string;
  sourceUrl: string;
  label: string;
  kind: MediaKind;
  assetId?: string;
  allowReplace?: boolean;
  onPreview?: () => void;
}

interface CanvasImageEditorProps {
  open: boolean;
  sourceUrl: string;
  label: string;
  saving: boolean;
  onCancel: () => void;
  onSave: (file: File) => Promise<unknown>;
}

const RATIO_VALUES = ["原图", "16:9", "9:16", "1:1", "4:3"] as const;

function centeredCrop(width: number, height: number, ratio: string) {
  if (ratio === "原图") return { sx: 0, sy: 0, sw: width, sh: height };
  const [rw, rh] = ratio.split(":").map(Number);
  const targetRatio = rw / rh;
  if (width / height > targetRatio) {
    const sw = height * targetRatio;
    return { sx: (width - sw) / 2, sy: 0, sw, sh: height };
  }
  const sh = width / targetRatio;
  return { sx: 0, sy: (height - sh) / 2, sw: width, sh };
}

function loadImage(sourceUrl: string): Promise<HTMLImageElement> {
  return fetch(sourceUrl)
    .then((response) => {
      if (!response.ok) throw new Error(`图片读取失败（${response.status}）`);
      return response.blob();
    })
    .then((blob) => new Promise<HTMLImageElement>((resolve, reject) => {
      const objectUrl = URL.createObjectURL(blob);
      const image = new Image();
      image.onload = () => {
        URL.revokeObjectURL(objectUrl);
        resolve(image);
      };
      image.onerror = () => {
        URL.revokeObjectURL(objectUrl);
        reject(new Error("无法解码图片"));
      };
      image.src = objectUrl;
    }));
}

function CanvasImageEditor({ open, sourceUrl, label, saving, onCancel, onSave }: CanvasImageEditorProps) {
  const [ratio, setRatio] = useState<(typeof RATIO_VALUES)[number]>("原图");
  const [rotation, setRotation] = useState(0);
  const [annotation, setAnnotation] = useState("");
  const [loadError, setLoadError] = useState("");

  useEffect(() => {
    if (!open) return;
    setRatio("原图");
    setRotation(0);
    setAnnotation("");
    setLoadError("");
  }, [open, sourceUrl]);

  const exportEditedImage = useCallback(async () => {
    try {
      const image = await loadImage(sourceUrl);
      const crop = centeredCrop(image.naturalWidth, image.naturalHeight, ratio);
      const rotated = rotation % 180 !== 0;
      const longEdge = Math.min(2048, Math.max(crop.sw, crop.sh));
      const scale = Math.min(1, longEdge / Math.max(crop.sw, crop.sh));
      const baseWidth = Math.max(1, Math.round(crop.sw * scale));
      const baseHeight = Math.max(1, Math.round(crop.sh * scale));
      const canvas = document.createElement("canvas");
      canvas.width = rotated ? baseHeight : baseWidth;
      canvas.height = rotated ? baseWidth : baseHeight;
      const context = canvas.getContext("2d");
      if (!context) throw new Error("浏览器不支持图片编辑");
      context.fillStyle = "#000";
      context.fillRect(0, 0, canvas.width, canvas.height);
      context.save();
      context.translate(canvas.width / 2, canvas.height / 2);
      context.rotate(rotation * Math.PI / 180);
      context.drawImage(image, crop.sx, crop.sy, crop.sw, crop.sh, -baseWidth / 2, -baseHeight / 2, baseWidth, baseHeight);
      context.restore();
      if (annotation.trim()) {
        const fontSize = Math.max(18, Math.round(Math.min(canvas.width, canvas.height) * 0.045));
        context.font = `600 ${fontSize}px sans-serif`;
        context.textBaseline = "bottom";
        context.lineJoin = "round";
        context.lineWidth = Math.max(3, fontSize * 0.16);
        context.strokeStyle = "rgba(0,0,0,.78)";
        context.fillStyle = "#fff";
        const text = annotation.trim().slice(0, 80);
        const x = Math.round(fontSize * 0.65);
        const y = canvas.height - Math.round(fontSize * 0.55);
        context.strokeText(text, x, y, canvas.width - x * 2);
        context.fillText(text, x, y, canvas.width - x * 2);
      }
      const blob = await new Promise<Blob>((resolve, reject) => canvas.toBlob((value) => value ? resolve(value) : reject(new Error("图片导出失败")), "image/png", 0.94));
      await onSave(new File([blob], `${label || "canvas-image"}-edited.png`, { type: "image/png" }));
    } catch (error) {
      const reason = error instanceof Error ? error.message : "图片编辑失败";
      setLoadError(reason);
      message.error(reason);
    }
  }, [annotation, label, onSave, ratio, rotation, sourceUrl]);

  return (
    <Modal
      title={`编辑图片 · ${label}`}
      open={open}
      onCancel={onCancel}
      width={760}
      footer={<Space><Button onClick={onCancel}>取消</Button><Button type="primary" loading={saving} onClick={exportEditedImage}>保存为当前版本</Button></Space>}
      destroyOnClose
    >
      <div className="canvas-image-editor" onMouseDown={(event) => event.stopPropagation()}>
        <div className="canvas-image-editor-preview">
          <img src={sourceUrl} alt={`${label} 编辑预览`} style={{ transform: `rotate(${rotation}deg)`, aspectRatio: ratio === "原图" ? undefined : ratio.replace(":", " / ") }} />
        </div>
        <div className="canvas-image-editor-controls">
          <label><span>居中裁剪</span><Select aria-label="图片裁剪比例" value={ratio} options={RATIO_VALUES.map((value) => ({ value, label: value }))} onChange={setRatio} /></label>
          <label><span>旋转</span><Select aria-label="图片旋转角度" value={rotation} options={[0, 90, 180, 270].map((value) => ({ value, label: `${value}°` }))} onChange={setRotation} /></label>
          <label className="canvas-image-editor-annotation"><span>文字标注（可选）</span><Input aria-label="图片文字标注" value={annotation} maxLength={80} placeholder="例如：角色表情参考" onChange={(event) => setAnnotation(event.target.value)} /></label>
        </div>
        {loadError && <div role="alert" className="canvas-image-editor-error">{loadError}</div>}
        <p className="canvas-image-editor-hint">编辑会生成一个新文件并保留原版本；裁剪采用画面中心区域。</p>
      </div>
    </Modal>
  );
}

export default function CanvasMediaToolbar({ nodeId, sourceUrl, label, kind, assetId, allowReplace = false, onPreview }: CanvasMediaToolbarProps) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [previewOpen, setPreviewOpen] = useState(false);
  const [editorOpen, setEditorOpen] = useState(false);
  const [saving, setSaving] = useState(false);

  const requestReplace = useCallback((file: File) => {
    setSaving(true);
    return new Promise<string>((resolve, reject) => {
      window.dispatchEvent(new CustomEvent<MediaReplaceRequestDetail>("canvas-media-replace-request", {
        detail: { nodeId, assetId, kind, file, resolve, reject },
      }));
    }).then((url) => {
      message.success("已保存为当前版本");
      setEditorOpen(false);
      return url;
    }).catch((error) => {
      message.error(error instanceof Error ? error.message : "上传失败");
      throw error;
    }).finally(() => setSaving(false));
  }, [assetId, kind, nodeId]);

  const download = useCallback((event: React.MouseEvent) => {
    event.stopPropagation();
    const link = document.createElement("a");
    link.href = sourceUrl;
    link.download = label || `canvas-${kind}`;
    document.body.appendChild(link);
    link.click();
    link.remove();
  }, [kind, label, sourceUrl]);

  const openPreview = useCallback((event: React.MouseEvent) => {
    event.stopPropagation();
    if (onPreview) onPreview();
    else setPreviewOpen(true);
  }, [onPreview]);

  return (
    <>
      <div className="canvas-media-actions canvas-media-actions-rich nodrag nopan">
        <Tooltip title={kind === "video" ? "放大播放" : kind === "audio" ? "试听" : "放大查看"}><button type="button" aria-label={`预览${label}`} onClick={openPreview}><FullscreenOutlined /></button></Tooltip>
        {kind === "image" && <Tooltip title="裁剪、旋转或添加文字"><button type="button" aria-label={`编辑${label}`} onClick={(event) => { event.stopPropagation(); setEditorOpen(true); }}><EditOutlined /></button></Tooltip>}
        {allowReplace && <Tooltip title="替换当前素材"><button type="button" aria-label={`替换${label}`} disabled={saving} onClick={(event) => { event.stopPropagation(); inputRef.current?.click(); }}><UploadOutlined /></button></Tooltip>}
        <Tooltip title="下载当前版本"><button type="button" aria-label={`下载${label}`} onClick={download}><DownloadOutlined /></button></Tooltip>
        {allowReplace && <input ref={inputRef} type="file" accept={kind === "image" ? "image/*" : kind === "video" ? "video/*" : "audio/*"} hidden onChange={(event) => { const file = event.target.files?.[0]; event.target.value = ""; if (file) void requestReplace(file).catch(() => undefined); }} />}
      </div>

      {!onPreview && <Modal title={label} open={previewOpen} footer={null} width={kind === "audio" ? 520 : 920} onCancel={() => setPreviewOpen(false)} destroyOnClose>
        {kind === "image" ? <img src={sourceUrl} alt={label} style={{ width: "100%", maxHeight: "76vh", objectFit: "contain", background: "#05070a" }} /> : kind === "video" ? <video src={sourceUrl} controls autoPlay style={{ width: "100%", maxHeight: "76vh", background: "#05070a" }} /> : <audio src={sourceUrl} controls autoPlay style={{ width: "100%" }} />}
      </Modal>}
      {kind === "image" && <CanvasImageEditor open={editorOpen} sourceUrl={sourceUrl} label={label} saving={saving} onCancel={() => setEditorOpen(false)} onSave={requestReplace} />}
    </>
  );
}
