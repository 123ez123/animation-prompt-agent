import {
  memo,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type MouseEvent,
} from "react";
import { Handle, Position, useReactFlow, type NodeProps } from "@xyflow/react";
import { Input, Select, Tooltip, type InputRef } from "antd";
import {
  ApiOutlined,
  CaretDownOutlined,
  CaretRightOutlined,
  DeleteOutlined,
  LoadingOutlined,
  LockOutlined,
  PlusOutlined,
  PlayCircleFilled,
} from "@ant-design/icons";
import { collectInputMedia, type InputMedia } from "../../utils/canvasUtils";
import type { RunningHubWorkflowParameter, RunningHubWorkflowRunOptions } from "../../api/client";

type WorkflowOutput = {
  url: string;
  mediaType: "image" | "video" | "audio" | "file";
  outputType?: string;
  nodeId?: string;
};

interface WorkflowNodeData {
  name?: string;
  workflowMode?: "workflow" | "ai_app";
  resourceId?: string;
  accessPassword?: string;
  prompt?: string;
  parameters?: RunningHubWorkflowParameter[];
  outputs?: WorkflowOutput[];
  primaryUrl?: string;
  primaryMediaType?: WorkflowOutput["mediaType"];
  status?: "none" | "generating" | "ready" | "failed";
  generationError?: string;
  isGenerating?: boolean;
  canvasDetail?: "full" | "compact" | "minimal";
  onRunWorkflow?: (nodeId: string, options: RunningHubWorkflowRunOptions) => void;
}

const makeParameter = (): RunningHubWorkflowParameter => ({
  id: `param-${Date.now()}-${Math.random().toString(16).slice(2, 7)}`,
  nodeId: "",
  fieldName: "",
  valueSource: "literal",
  valueType: "string",
  value: "",
});

function RunningHubWorkflowNode({ id, data, selected }: NodeProps) {
  const nodeData = data as unknown as WorkflowNodeData;
  const {
    name = "RunningHub 工作流",
    workflowMode = "workflow",
    resourceId = "",
    accessPassword = "",
    prompt = "",
    parameters = [],
    outputs = [],
    primaryUrl = "",
    primaryMediaType = "file",
    status = "none",
    generationError = "",
    isGenerating = false,
    canvasDetail = "full",
    onRunWorkflow,
  } = nodeData;
  const { getNodes, getEdges } = useReactFlow();
  const [editingName, setEditingName] = useState(false);
  const [draftName, setDraftName] = useState(name);
  const [connectionOpen, setConnectionOpen] = useState(Boolean(accessPassword));
  const [parametersOpen, setParametersOpen] = useState(true);
  const nameInputRef = useRef<InputRef>(null);
  const upstreamMedia: InputMedia[] = useMemo(
    () => collectInputMedia(id, getNodes(), getEdges()),
    // React Flow returns fresh state through these stable accessors when the node re-renders.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [id, getNodes, getEdges, selected, parameters.length],
  );
  const busy = isGenerating || status === "generating";
  const minimal = canvasDetail === "minimal";
  const compact = canvasDetail === "compact";
  const invalidParameters = parameters.some((item) => !item.nodeId || !item.fieldName);
  const runDisabled = !resourceId || invalidParameters || busy;

  const patchNode = useCallback((patch: Record<string, unknown>) => {
    window.dispatchEvent(new CustomEvent("canvas-node-data-change", { detail: { nodeId: id, patch } }));
  }, [id]);

  useEffect(() => {
    if (!editingName) setDraftName(name);
  }, [editingName, name]);

  useEffect(() => {
    if (!editingName) return;
    nameInputRef.current?.focus();
    nameInputRef.current?.input?.select();
  }, [editingName]);

  const commitName = useCallback(() => {
    const nextName = draftName.trim();
    setEditingName(false);
    if (nextName && nextName !== name) patchNode({ name: nextName });
    else setDraftName(name);
  }, [draftName, name, patchNode]);

  const handleNameKeyDown = useCallback((event: KeyboardEvent<HTMLInputElement>) => {
    event.stopPropagation();
    if (event.nativeEvent.isComposing) return;
    if (event.key === "Enter") {
      event.preventDefault();
      commitName();
    } else if (event.key === "Escape") {
      event.preventDefault();
      setDraftName(name);
      setEditingName(false);
    }
  }, [commitName, name]);

  const updateParameter = useCallback((parameterId: string | undefined, patch: Partial<RunningHubWorkflowParameter>) => {
    patchNode({
      parameters: parameters.map((parameter, index) =>
        (parameter.id || String(index)) === (parameterId || String(index)) ? { ...parameter, ...patch } : parameter,
      ),
    });
  }, [parameters, patchNode]);

  const submit = useCallback((event: MouseEvent) => {
    event.stopPropagation();
    if (runDisabled) return;
    onRunWorkflow?.(id, {
      mode: workflowMode,
      resourceId,
      accessPassword,
      prompt,
      parameters,
      referenceMedia: upstreamMedia.map((item) => ({
        node_id: item.nodeId,
        asset_id: item.assetId,
        url: item.url,
        name: item.name,
        role: item.role,
        media_type: item.mediaType,
        media_usage: item.mediaUsage,
      })),
    });
  }, [accessPassword, id, onRunWorkflow, parameters, prompt, resourceId, runDisabled, upstreamMedia, workflowMode]);

  const preview = primaryUrl || outputs[0]?.url || "";
  const previewType = primaryMediaType || outputs[0]?.mediaType || "file";
  const statusLabel = busy ? "运行中" : status === "ready" ? "已完成" : status === "failed" ? "失败" : "待配置";
  const modeLabel = workflowMode === "workflow" ? "工作流" : "AI 应用";

  return (
    <div
      className={`runninghub-workflow-node${selected ? " is-selected" : ""}${busy ? " canvas-node--running" : status === "failed" ? " canvas-node--failed" : ""}`}
      aria-busy={busy || undefined}
      data-testid="runninghub-workflow-card"
    >
      <Handle type="target" position={Position.Left} className="runninghub-workflow-handle" />
      <Handle type="source" position={Position.Right} className="runninghub-workflow-handle" />

      <header className="runninghub-workflow-header">
        <span className="runninghub-workflow-mark" aria-hidden="true"><ApiOutlined /></span>
        <div className="runninghub-workflow-heading">
          <span className="runninghub-workflow-kicker">RUNNINGHUB · {workflowMode === "workflow" ? "WORKFLOW" : "AI APP"}</span>
          {editingName ? (
            <Input
              ref={nameInputRef}
              className="nodrag nowheel runninghub-workflow-name-input"
              aria-label="工作流节点名称"
              value={draftName}
              variant="borderless"
              onChange={(event) => setDraftName(event.target.value)}
              onBlur={commitName}
              onKeyDown={handleNameKeyDown}
            />
          ) : (
            <button
              type="button"
              className="nodrag runninghub-workflow-name"
              aria-label={`重命名 ${name}`}
              title="双击重命名"
              onDoubleClick={(event) => { event.stopPropagation(); setEditingName(true); }}
              onKeyDown={(event) => {
                if (event.key === "Enter" || event.key === "F2") {
                  event.preventDefault();
                  event.stopPropagation();
                  setEditingName(true);
                }
              }}
            >{name}</button>
          )}
        </div>
        <span className={`runninghub-workflow-status is-${busy ? "running" : status}`} role="status" aria-live="polite">
          <i aria-hidden="true" />{statusLabel}
        </span>
        <Tooltip title={runDisabled ? (!resourceId ? "请先填写 ID" : invalidParameters ? "请补全参数映射" : "工作流正在运行") : "运行工作流"}>
          <button
            type="button"
            aria-label="运行 RunningHub 工作流"
            className="nodrag runninghub-workflow-run"
            disabled={runDisabled}
            onClick={submit}
          >
            {busy ? <LoadingOutlined spin /> : <PlayCircleFilled />}
          </button>
        </Tooltip>
      </header>

      {minimal ? (
        <div className="runninghub-workflow-summary is-minimal">
          <span>{resourceId ? `${modeLabel} · ${resourceId}` : "尚未配置 ID"}</span>
          <b>{parameters.length} 参数</b>
        </div>
      ) : compact ? (
        <div className="runninghub-workflow-summary">
          <span>{resourceId ? `${modeLabel} · ${resourceId}` : "尚未配置 ID"}</span>
          <b>{upstreamMedia.length} 输入 · {parameters.length} 参数 · {outputs.length} 输出</b>
        </div>
      ) : (
        <div className="nodrag nowheel runninghub-workflow-body">
          <section className="runninghub-workflow-section">
            <div className="runninghub-workflow-section-title">
              <span>运行入口</span><small>选择 RunningHub 资源</small>
            </div>
            <div className="runninghub-workflow-resource-row">
              <div className="runninghub-workflow-mode" role="group" aria-label="RunningHub 任务类型">
                <button type="button" aria-pressed={workflowMode === "workflow"} onClick={() => patchNode({ workflowMode: "workflow" })}>工作流</button>
                <button type="button" aria-pressed={workflowMode === "ai_app"} onClick={() => patchNode({ workflowMode: "ai_app" })}>AI 应用</button>
              </div>
              <label className="runninghub-workflow-field is-resource-id">
                <span>{workflowMode === "workflow" ? "Workflow ID" : "WebApp ID"}</span>
                <Input aria-label={workflowMode === "workflow" ? "Workflow ID" : "WebApp ID"} value={resourceId} placeholder="粘贴资源 ID" onChange={(event) => patchNode({ resourceId: event.target.value.trim() })} />
              </label>
            </div>
            {workflowMode === "workflow" && (
              <>
                <button type="button" className="runninghub-workflow-disclosure" aria-expanded={connectionOpen} aria-controls={`${id}-workflow-access`} onClick={() => setConnectionOpen((open) => !open)}>
                  {connectionOpen ? <CaretDownOutlined /> : <CaretRightOutlined />}<LockOutlined />访问密码 <span>{accessPassword ? "已配置" : "可选"}</span>
                </button>
                {connectionOpen && (
                  <label id={`${id}-workflow-access`} className="runninghub-workflow-field">
                    <span>访问密码</span>
                    <Input.Password aria-label="工作流访问密码" value={accessPassword} placeholder="公开工作流可留空" onChange={(event) => patchNode({ accessPassword: event.target.value })} />
                  </label>
                )}
              </>
            )}
          </section>

          <section className="runninghub-workflow-section">
            <label className="runninghub-workflow-field is-prompt">
              <span>主提示词 <small>映射为“主提示词”的参数会自动使用这里的内容</small></span>
              <Input.TextArea aria-label="工作流提示词" value={prompt} placeholder="描述你希望工作流生成的内容…" autoSize={{ minRows: 3, maxRows: 6 }} onChange={(event) => patchNode({ prompt: event.target.value })} />
            </label>
          </section>

          <section className="runninghub-workflow-section is-parameters">
            <div className="runninghub-workflow-parameter-heading">
              <button type="button" className="runninghub-workflow-section-toggle" aria-expanded={parametersOpen} aria-controls={`${id}-workflow-parameters`} onClick={() => setParametersOpen((open) => !open)}>
                {parametersOpen ? <CaretDownOutlined /> : <CaretRightOutlined />}参数映射 <span>{parameters.length}</span>
              </button>
              <button type="button" className="runninghub-workflow-add" aria-label="添加工作流参数" onClick={() => { setParametersOpen(true); patchNode({ parameters: [...parameters, makeParameter()] }); }}><PlusOutlined />添加</button>
            </div>

            {parametersOpen && (
              <div id={`${id}-workflow-parameters`} className="runninghub-workflow-parameter-list">
                {parameters.length === 0 && <div className="runninghub-workflow-empty">暂无参数；无入参工作流可直接运行。</div>}
                {parameters.map((parameter, index) => {
                  const key = parameter.id || String(index);
                  const mediaSource = parameter.valueSource === "upstream_file" || parameter.valueSource === "upstream_url";
                  return (
                    <div key={key} data-testid="workflow-parameter-row" className="runninghub-workflow-parameter">
                      <div className="runninghub-workflow-parameter-index">
                        <span>#{String(index + 1).padStart(2, "0")}</span>
                        <small>{parameter.nodeId && parameter.fieldName ? `${parameter.nodeId} / ${parameter.fieldName}` : "待补全映射"}</small>
                        <Tooltip title="删除参数"><button type="button" aria-label={`删除参数 ${index + 1}`} className="runninghub-workflow-delete" onClick={() => patchNode({ parameters: parameters.filter((_, itemIndex) => itemIndex !== index) })}><DeleteOutlined /></button></Tooltip>
                      </div>
                      <div className="runninghub-workflow-parameter-grid is-binding">
                        <label className="runninghub-workflow-field"><span>Node ID</span><Input aria-label={`参数 ${index + 1} Node ID`} value={parameter.nodeId} placeholder="例如 6" onChange={(event) => updateParameter(key, { nodeId: event.target.value })} /></label>
                        <label className="runninghub-workflow-field"><span>Field Name</span><Input aria-label={`参数 ${index + 1} Field Name`} value={parameter.fieldName} placeholder="例如 text" onChange={(event) => updateParameter(key, { fieldName: event.target.value })} /></label>
                      </div>
                      <div className="runninghub-workflow-parameter-grid is-value">
                        <label className="runninghub-workflow-field"><span>来源</span><Select aria-label={`参数 ${index + 1} 来源`} value={parameter.valueSource} onChange={(value) => updateParameter(key, { valueSource: value })} options={[{ value: "literal", label: "固定值" }, { value: "prompt", label: "主提示词" }, { value: "upstream_file", label: "上游文件" }, { value: "upstream_url", label: "上游链接" }]} /></label>
                        <label className="runninghub-workflow-field"><span>类型</span><Select aria-label={`参数 ${index + 1} 类型`} value={parameter.valueType} disabled={mediaSource} onChange={(value) => updateParameter(key, { valueType: value })} options={["string", "integer", "number", "boolean", "json"].map((value) => ({ value, label: value }))} /></label>
                        <label className="runninghub-workflow-field is-value-control">
                          <span>{mediaSource ? "上游素材" : "参数值"}</span>
                          {mediaSource ? (
                            <Select aria-label={`参数 ${index + 1} 上游素材`} value={parameter.inputNodeId || undefined} placeholder={upstreamMedia.length ? "选择素材" : "请先连接素材"} onChange={(value) => updateParameter(key, { inputNodeId: value, valueType: "string" })} options={upstreamMedia.map((item) => ({ value: item.nodeId, label: `${item.name || item.nodeId} · ${item.mediaType}` }))} />
                          ) : parameter.valueSource === "prompt" ? (
                            <Input aria-label={`参数 ${index + 1} 值`} value="使用主提示词" disabled />
                          ) : (
                            <Input aria-label={`参数 ${index + 1} 值`} value={String(parameter.value ?? "")} placeholder="输入值" onChange={(event) => updateParameter(key, { value: event.target.value })} />
                          )}
                        </label>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </section>

          {preview && (
            <section className="runninghub-workflow-output">
              <div className="runninghub-workflow-output-label"><span>最近输出</span><small>{outputs.length} 个产物</small></div>
              {previewType === "image" ? <img src={preview} alt="工作流输出" width={640} height={360} /> : null}
              {previewType === "video" ? <video src={preview} aria-label="工作流视频输出" controls preload="metadata" /> : null}
              {previewType === "audio" ? <audio src={preview} aria-label="工作流音频输出" controls /> : null}
              {previewType === "file" ? <a href={preview} target="_blank" rel="noreferrer">打开输出文件</a> : null}
            </section>
          )}
          {generationError && <div role="alert" className="runninghub-workflow-error">{generationError}</div>}
          <footer className="runninghub-workflow-footer">
            <span className={upstreamMedia.length ? "has-input" : ""}>{upstreamMedia.length} 输入</span><span>{parameters.length} 参数</span><span>{outputs.length} 输出</span>
            <small>{!resourceId ? "填写资源 ID 后运行" : invalidParameters ? "补全参数映射后运行" : "已就绪"}</small>
          </footer>
        </div>
      )}
    </div>
  );
}

export default memo(RunningHubWorkflowNode);
