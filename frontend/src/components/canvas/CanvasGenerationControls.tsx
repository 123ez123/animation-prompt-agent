import { useMemo, useState, type CSSProperties } from "react";
import { CaretDownOutlined, CaretRightOutlined, SoundOutlined } from "@ant-design/icons";
import {
  GENERATION_OPERATION_LABELS,
  getCanvasModel,
  getCanvasModels,
  getModelDurationOptions,
  getModelResolutionOptions,
  normalizeVideoModelSettings,
  type CanvasGenerationMedia,
} from "../../utils/canvasModelCatalog";
import type { GenerationOperation } from "../../utils/canvasGenerationSpec";

interface CanvasGenerationControlsProps {
  media: CanvasGenerationMedia;
  model: string;
  ratio: string;
  operation: GenerationOperation;
  resolution?: string;
  duration?: number;
  generateAudio?: boolean;
  referenceSummary?: string;
  error?: string;
  accent?: string;
  onChange: (patch: Record<string, unknown>) => void;
  disabledModelIds?: ReadonlySet<string>;
}

const fieldStyle = {
  minWidth: 0,
  width: "100%",
  background: "#111821",
  color: "#cbd5e1",
  border: "1px solid #303947",
  borderRadius: 6,
  padding: "5px 6px",
  fontSize: 10,
} as const;

export default function CanvasGenerationControls({
  media,
  model,
  ratio,
  operation,
  resolution = "480p",
  duration = 5,
  generateAudio = true,
  referenceSummary,
  error,
  accent = "#70a7ff",
  onChange,
  disabledModelIds,
}: CanvasGenerationControlsProps) {
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const definition = getCanvasModel(media, model);
  const models = getCanvasModels(media);
  const resolutions = media === "video" ? getModelResolutionOptions(model) : [];
  const durations = media === "video" ? getModelDurationOptions(model, duration) : [];
  const ratios = useMemo(
    () => [...(definition.capability?.supportedRatios || (media === "image" ? ["16:9", "9:16", "1:1", "4:3"] : ["16:9", "9:16", "1:1"]))],
    [definition, media],
  );

  return (
    <div className="canvas-generation-controls nodrag nowheel" style={{ "--canvas-node-accent": accent } as CSSProperties}>
      <label className="canvas-control-field canvas-control-model">
        <span>模型</span>
        <select
          aria-label={`${media === "image" ? "图片" : "视频"}生成模型`}
          value={model}
          onChange={(event) => {
            const nextModel = event.target.value;
            if (media === "video") {
              onChange({ model: nextModel, ...normalizeVideoModelSettings(nextModel, { resolution, duration, ratio }) });
            } else {
              onChange({ model: nextModel });
            }
          }}
          style={fieldStyle}
        >
          {models.map((item) => (
            <option key={item.id} value={item.id} disabled={disabledModelIds?.has(item.id)}>
              {item.provider === "项目设置" ? "" : `${item.provider} · `}{item.label}{item.economical ? "（省钱）" : ""}
            </option>
          ))}
        </select>
      </label>

      <div className="canvas-model-capability-strip" aria-label="当前模型能力">
        <b>{definition.provider}</b>
        <span>{GENERATION_OPERATION_LABELS[operation]}</span>
        {definition.capability?.maxMediaInputs?.images !== undefined
          ? <span>最多 {definition.capability.maxMediaInputs.images} 图</span>
          : <span>{definition.provider === "项目设置" ? "继承项目能力" : "按工作流配置"}</span>}
        {definition.economical && <em>省钱</em>}
      </div>

      <div className={`canvas-control-grid canvas-control-grid-${media}`}>
        {media === "video" && (
          <label className="canvas-control-field">
            <span>清晰度</span>
            <select aria-label="视频生成分辨率" value={resolution} onChange={(event) => onChange({ resolution: event.target.value })} style={fieldStyle}>
              {resolutions.map((value) => <option key={value} value={value}>{value}</option>)}
            </select>
          </label>
        )}
        <label className="canvas-control-field">
          <span>画幅</span>
          <select aria-label={`${media === "image" ? "图片" : "视频"}生成比例`} value={ratio} onChange={(event) => onChange({ ratio: event.target.value })} style={fieldStyle}>
            {ratios.map((value) => <option key={value} value={value}>{value}</option>)}
          </select>
        </label>
        {media === "video" && (
          <label className="canvas-control-field">
            <span>时长</span>
            <select aria-label="视频生成时长" value={duration} onChange={(event) => onChange({ duration: Number(event.target.value) })} style={fieldStyle}>
              {durations.map((value) => <option key={value} value={value}>{value} 秒</option>)}
            </select>
          </label>
        )}
      </div>

      {media === "video" && (
        <label className="canvas-audio-toggle">
          <input type="checkbox" checked={generateAudio} onChange={(event) => onChange({ generateAudio: event.target.checked })} />
          <SoundOutlined /> 同步生成声音
        </label>
      )}

      <button type="button" className="canvas-advanced-toggle" aria-expanded={advancedOpen} onClick={() => setAdvancedOpen((open) => !open)}>
        {advancedOpen ? <CaretDownOutlined /> : <CaretRightOutlined />} 模型详情
      </button>
      {advancedOpen && (
        <div className="canvas-model-details">
          <div><b>{definition.provider}</b><span>{GENERATION_OPERATION_LABELS[operation]}</span></div>
          <p>{definition.description}</p>
          {definition.capability?.maxMediaInputs && (
            <small>
              输入上限：图片 {definition.capability.maxMediaInputs.images ?? "—"} · 视频 {definition.capability.maxMediaInputs.videos ?? "—"} · 音频 {definition.capability.maxMediaInputs.audios ?? "—"}
            </small>
          )}
        </div>
      )}
      {referenceSummary && <div className="canvas-control-summary">{referenceSummary} · {GENERATION_OPERATION_LABELS[operation]}</div>}
      {error && <div role="alert" className="canvas-control-error">{error}</div>}
    </div>
  );
}
