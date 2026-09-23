import {
  memo,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type KeyboardEvent,
  type MouseEvent,
} from "react";
import { Handle, Position, useReactFlow, type NodeProps } from "@xyflow/react";
import { Input, Modal, Select, Tooltip, message, type InputRef } from "antd";
import {
  ApiOutlined,
  CaretDownOutlined,
  CaretRightOutlined,
  CheckCircleOutlined,
  DeleteOutlined,
  FileAddOutlined,
  LoadingOutlined,
  LockOutlined,
  PlusOutlined,
  PlayCircleFilled,
  SaveOutlined,
} from "@ant-design/icons";
import { collectInputMedia, type InputMedia } from "../../utils/canvasUtils";
import type { RunningHubWorkflowParameter, RunningHubWorkflowRunOptions } from "../../api/client";
import {
  parameterFromCatalog,
  parseComfyApiWorkflow,
  readWorkflowTemplates,
  removeWorkflowTemplate,
  upsertWorkflowTemplate,
  type RunningHubWorkflowTemplate,
  type WorkflowParameterCatalogItem,
} from "../../utils/runningHubWorkflowTemplates";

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
  parameterCatalog?: WorkflowParameterCatalogItem[];
  workflowSourceName?: string;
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
    parameterCatalog = [],
    workflowSourceName = "",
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
  const [templates, setTemplates] = useState<RunningHubWorkflowTemplate[]>(() => readWorkflowTemplates());
  const [selectedTemplateId, setSelectedTemplateId] = useState<string>();
  const [templateModalOpen, setTemplateModalOpen] = useState(false);
  const [templateName, setTemplateName] = useState(name);
  const [configurationNotice, setConfigurationNotice] = useState<{ type: "success" | "error"; text: string }>();
  const nameInputRef = useRef<InputRef>(null);
  const workflowFileRef = useRef<HTMLInputElement>(null);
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
  const missingPrompt = parameters.some((item) => item.valueSource === "prompt") && !prompt.trim();
  const missingMediaBinding = parameters.some((item) => ["upstream_file", "upstream_url"].includes(item.valueSource) && !item.inputNodeId);
  const runBlockedReason = !resourceId
    ? "请先填写 ID"
    : invalidParameters
      ? "请补全参数映射"
      : missingPrompt
        ? "请填写主提示词"
        : missingMediaBinding
          ? "请选择上游素材"
          : busy
            ? "工作流正在运行"
            : "";
  const runDisabled = Boolean(runBlockedReason);
  const catalogNodeOptions = useMemo(() => {
    const nodes = new Map<string, WorkflowParameterCatalogItem>();
    parameterCatalog.forEach((item) => { if (!nodes.has(item.nodeId)) nodes.set(item.nodeId, item); });
    return [...nodes.values()].map((item) => ({ value: item.nodeId, label: `${item.nodeId} · ${item.nodeTitle}` }));
  }, [parameterCatalog]);

  const patchNode = useCallback((patch: Record<string, unknown>) => {
    window.dispatchEvent(new CustomEvent("canvas-node-data-change", { detail: { nodeId: id, patch } }));
  }, [id]);

  const refreshTemplates = useCallback(() => setTemplates(readWorkflowTemplates()), []);

  useEffect(() => {
    const refresh = () => refreshTemplates();
    window.addEventListener("storage", refresh);
    window.addEventListener("canvas-workflow-templates-change", refresh);
    return () => {
      window.removeEventListener("storage", refresh);
      window.removeEventListener("canvas-workflow-templates-change", refresh);
    };
  }, [refreshTemplates]);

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

  const addParameter = useCallback(() => {
    const used = new Set(parameters.map((item) => `${item.nodeId}:${item.fieldName}`));
    const discovered = parameterCatalog.find((item) => !used.has(`${item.nodeId}:${item.fieldName}`));
    setParametersOpen(true);
    patchNode({ parameters: [...parameters, discovered ? parameterFromCatalog(discovered) : makeParameter()] });
  }, [parameterCatalog, parameters, patchNode]);

  const importWorkflowFile = useCallback(async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    try {
      if (file.size > 4 * 1024 * 1024) throw new Error("工作流 JSON 不能超过 4 MB。");
      const parsed = parseComfyApiWorkflow(JSON.parse(await file.text()));
      patchNode({
        parameterCatalog: parsed.catalog,
        parameters: parsed.suggestedParameters,
        workflowSourceName: file.name,
        accessPassword: "",
        outputs: [],
        primaryUrl: "",
        primaryMediaType: "file",
        status: "none",
        generationError: "",
      });
      setParametersOpen(true);
      setConnectionOpen(false);
      setConfigurationNotice({ type: "success", text: `已识别 ${parsed.nodeCount} 个节点、${parsed.catalog.length} 个可配置字段。` });
      message.success("工作流参数目录已导入");
    } catch (error) {
      const reason = error instanceof SyntaxError
        ? "JSON 文件无法解析，请检查文件是否完整。"
        : error instanceof Error ? error.message : "工作流导入失败。";
      setConfigurationNotice({ type: "error", text: reason });
      message.error(reason);
    }
  }, [patchNode]);

  const applyTemplate = useCallback((templateId: string) => {
    const template = templates.find((item) => item.id === templateId);
    if (!template) return;
    setSelectedTemplateId(template.id);
    setTemplateName(template.name);
    setParametersOpen(true);
    setConnectionOpen(false);
    setConfigurationNotice({ type: "success", text: `已应用个人模板“${template.name}”；访问密码和上游素材需单独设置。` });
    patchNode({
      name: template.name,
      workflowMode: template.workflowMode,
      resourceId: template.resourceId,
      accessPassword: "",
      prompt: template.prompt,
      parameters: template.parameters.map((item) => ({ ...item, id: `${item.id || "param"}-${Date.now()}-${Math.random().toString(16).slice(2, 6)}` })),
      parameterCatalog: template.parameterCatalog.map((item) => ({ ...item })),
      workflowSourceName: template.workflowSourceName || "",
      outputs: [],
      primaryUrl: "",
      primaryMediaType: "file",
      status: "none",
      generationError: "",
    });
  }, [patchNode, templates]);

  const saveTemplate = useCallback(() => {
    const normalizedName = templateName.trim();
    if (!normalizedName) return;
    const saved = upsertWorkflowTemplate({
      id: selectedTemplateId,
      name: normalizedName,
      workflowMode,
      resourceId,
      prompt,
      parameters: parameters.map((item) => ({ ...item, inputNodeId: undefined })),
      parameterCatalog: parameterCatalog.map((item) => ({ ...item })),
      workflowSourceName: workflowSourceName || undefined,
    });
    setSelectedTemplateId(saved.id);
    setTemplateModalOpen(false);
    setConfigurationNotice({ type: "success", text: `个人模板“${saved.name}”已保存在当前浏览器。` });
    refreshTemplates();
    window.dispatchEvent(new CustomEvent("canvas-workflow-templates-change"));
    message.success("个人工作流模板已保存");
  }, [parameterCatalog, parameters, prompt, refreshTemplates, resourceId, selectedTemplateId, templateName, workflowMode, workflowSourceName]);

  const deleteSelectedTemplate = useCallback(() => {
    const template = templates.find((item) => item.id === selectedTemplateId);
    if (!template) return;
    Modal.confirm({
      title: `删除模板“${template.name}”？`,
      content: "只会删除当前浏览器中的个人模板，不会删除画布节点或 RunningHub 工作流。",
      okText: "删除",
      cancelText: "取消",
      okButtonProps: { danger: true },
      onOk: () => {
        removeWorkflowTemplate(template.id);
        setSelectedTemplateId(undefined);
        refreshTemplates();
        window.dispatchEvent(new CustomEvent("canvas-workflow-templates-change"));
        message.success("个人模板已删除");
      },
    });
  }, [refreshTemplates, selectedTemplateId, templates]);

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
        <Tooltip title={runBlockedReason || "运行工作流"}>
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
            <div className="runninghub-workflow-config-tools">
              <Select
                aria-label="个人工作流模板"
                value={selectedTemplateId}
                placeholder="个人模板"
                allowClear
                showSearch
                optionFilterProp="label"
                onClear={() => setSelectedTemplateId(undefined)}
                onChange={applyTemplate}
                options={templates.map((item) => ({ value: item.id, label: item.name }))}
              />
              <Tooltip title="导入 ComfyUI API Format JSON">
                <button type="button" aria-label="导入工作流 API JSON" onClick={() => workflowFileRef.current?.click()}><FileAddOutlined /></button>
              </Tooltip>
              <Tooltip title="将当前配置保存为个人模板（不含访问密码）">
                <button type="button" aria-label="保存个人工作流模板" onClick={() => { setTemplateName(templates.find((item) => item.id === selectedTemplateId)?.name || name); setTemplateModalOpen(true); }}><SaveOutlined /></button>
              </Tooltip>
              <Tooltip title={selectedTemplateId ? "删除所选个人模板" : "先选择个人模板"}>
                <button type="button" aria-label="删除个人工作流模板" disabled={!selectedTemplateId} onClick={deleteSelectedTemplate}><DeleteOutlined /></button>
              </Tooltip>
              <input ref={workflowFileRef} aria-label="选择工作流 API JSON 文件" type="file" accept=".json,application/json" hidden onChange={importWorkflowFile} />
            </div>
            {workflowSourceName && (
              <div className="runninghub-workflow-imported" role="status">
                <CheckCircleOutlined /><span>{workflowSourceName}</span><small>{parameterCatalog.length} 个字段</small>
              </div>
            )}
            {configurationNotice && <div className={`runninghub-workflow-config-notice is-${configurationNotice.type}`} role={configurationNotice.type === "error" ? "alert" : "status"}>{configurationNotice.text}</div>}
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
                {parametersOpen ? <CaretDownOutlined /> : <CaretRightOutlined />}参数映射 <span>{parameters.length}</span>{parameterCatalog.length > 0 && <small>目录 {parameterCatalog.length}</small>}
              </button>
              <button type="button" className="runninghub-workflow-add" aria-label="添加工作流参数" onClick={addParameter}><PlusOutlined />添加</button>
            </div>

            {parametersOpen && (
              <div id={`${id}-workflow-parameters`} className="runninghub-workflow-parameter-list">
                {parameters.length === 0 && <div className="runninghub-workflow-empty">暂无参数；无入参工作流可直接运行。</div>}
                {parameters.map((parameter, index) => {
                  const key = parameter.id || String(index);
                  const mediaSource = parameter.valueSource === "upstream_file" || parameter.valueSource === "upstream_url";
                  const nodeCatalog = parameterCatalog.filter((item) => item.nodeId === parameter.nodeId);
                  return (
                    <div key={key} data-testid="workflow-parameter-row" className="runninghub-workflow-parameter">
                      <div className="runninghub-workflow-parameter-index">
                        <span>#{String(index + 1).padStart(2, "0")}</span>
                        <small>{parameter.nodeId && parameter.fieldName ? `${parameter.nodeId} / ${parameter.fieldName}` : "待补全映射"}</small>
                        <Tooltip title="删除参数"><button type="button" aria-label={`删除参数 ${index + 1}`} className="runninghub-workflow-delete" onClick={() => patchNode({ parameters: parameters.filter((_, itemIndex) => itemIndex !== index) })}><DeleteOutlined /></button></Tooltip>
                      </div>
                      <div className="runninghub-workflow-parameter-grid is-binding">
                        <label className="runninghub-workflow-field">
                          <span>Node ID</span>
                          {parameterCatalog.length > 0 ? (
                            <Select
                              aria-label={`参数 ${index + 1} Node ID`}
                              value={parameter.nodeId || undefined}
                              placeholder="选择节点"
                              showSearch
                              optionFilterProp="label"
                              options={catalogNodeOptions}
                              onChange={(nodeId) => {
                                const discovered = parameterCatalog.find((item) => item.nodeId === nodeId);
                                updateParameter(key, discovered ? parameterFromCatalog(discovered, parameter.id || key) : { nodeId, fieldName: "" });
                              }}
                            />
                          ) : (
                            <Input aria-label={`参数 ${index + 1} Node ID`} value={parameter.nodeId} placeholder="例如 6" onChange={(event) => updateParameter(key, { nodeId: event.target.value })} />
                          )}
                        </label>
                        <label className="runninghub-workflow-field">
                          <span>Field Name</span>
                          {parameterCatalog.length > 0 ? (
                            <Select
                              aria-label={`参数 ${index + 1} Field Name`}
                              value={parameter.fieldName || undefined}
                              placeholder={parameter.nodeId ? "选择字段" : "先选择节点"}
                              disabled={!parameter.nodeId}
                              showSearch
                              optionFilterProp="label"
                              options={nodeCatalog.map((item) => ({ value: item.fieldName, label: `${item.fieldName} · ${item.kind === "prompt" ? "提示词" : item.kind === "media" ? "素材" : item.valueType}` }))}
                              onChange={(fieldName) => {
                                const discovered = nodeCatalog.find((item) => item.fieldName === fieldName);
                                updateParameter(key, discovered ? parameterFromCatalog(discovered, parameter.id || key) : { fieldName });
                              }}
                            />
                          ) : (
                            <Input aria-label={`参数 ${index + 1} Field Name`} value={parameter.fieldName} placeholder="例如 text" onChange={(event) => updateParameter(key, { fieldName: event.target.value })} />
                          )}
                        </label>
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
            <small>{runBlockedReason || "已就绪"}</small>
          </footer>
        </div>
      )}
      <Modal
        title="保存个人工作流模板"
        open={templateModalOpen}
        okText="保存模板"
        cancelText="取消"
        okButtonProps={{ disabled: !templateName.trim() }}
        onOk={saveTemplate}
        onCancel={() => setTemplateModalOpen(false)}
        destroyOnClose
      >
        <label className="runninghub-workflow-template-name">
          <span>模板名称</span>
          <Input aria-label="个人工作流模板名称" value={templateName} maxLength={40} autoFocus onChange={(event) => setTemplateName(event.target.value)} onPressEnter={saveTemplate} />
        </label>
        <p className="runninghub-workflow-template-hint">保存资源 ID、提示词、参数映射和导入目录；访问密码与画布上游节点不会写入模板。</p>
      </Modal>
    </div>
  );
}

export default memo(RunningHubWorkflowNode);
