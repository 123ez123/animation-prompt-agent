import { memo, useCallback, useMemo, type MouseEvent } from "react";
import { Handle, Position, useReactFlow, type NodeProps } from "@xyflow/react";
import { Button, Input, Select, Space, Tooltip } from "antd";
import { ApiOutlined, DeleteOutlined, PlusOutlined, PlayCircleOutlined } from "@ant-design/icons";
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
  const upstreamMedia: InputMedia[] = useMemo(
    () => collectInputMedia(id, getNodes(), getEdges()),
    // React Flow returns fresh state through these stable accessors when the node re-renders.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [id, getNodes, getEdges, selected, parameters.length],
  );
  const busy = isGenerating || status === "generating";
  const minimal = canvasDetail === "minimal";
  const compact = canvasDetail === "compact";

  const patchNode = useCallback((patch: Record<string, unknown>) => {
    window.dispatchEvent(new CustomEvent("canvas-node-data-change", { detail: { nodeId: id, patch } }));
  }, [id]);

  const updateParameter = useCallback((parameterId: string | undefined, patch: Partial<RunningHubWorkflowParameter>) => {
    patchNode({
      parameters: parameters.map((parameter, index) =>
        (parameter.id || String(index)) === (parameterId || String(index)) ? { ...parameter, ...patch } : parameter,
      ),
    });
  }, [parameters, patchNode]);

  const submit = useCallback((event: MouseEvent) => {
    event.stopPropagation();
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
  }, [accessPassword, id, onRunWorkflow, parameters, prompt, resourceId, upstreamMedia, workflowMode]);

  const preview = primaryUrl || outputs[0]?.url || "";
  const previewType = primaryMediaType || outputs[0]?.mediaType || "file";

  return (
    <div
      className={`runninghub-workflow-node${busy ? " canvas-node--running" : status === "failed" ? " canvas-node--failed" : ""}`}
      aria-busy={busy || undefined}
      style={{
        width: 370,
        borderRadius: 12,
        overflow: "hidden",
        color: "#dbeafe",
        background: selected
          ? "linear-gradient(145deg, rgba(18,46,58,.98), rgba(11,25,34,.98))"
          : "linear-gradient(145deg, rgba(14,35,45,.95), rgba(9,22,30,.96))",
        border: selected ? "1.5px solid #22d3ee" : "1.5px solid rgba(34,211,238,.35)",
        boxShadow: selected ? "0 0 0 1px rgba(34,211,238,.18), 0 10px 32px rgba(0,0,0,.5)" : "0 5px 18px rgba(0,0,0,.38)",
      }}
    >
      <Handle type="target" position={Position.Left} style={{ width: 10, height: 10, background: "#22d3ee", border: "2px solid #0b1820" }} />
      <Handle type="source" position={Position.Right} style={{ width: 10, height: 10, background: "#22d3ee", border: "2px solid #0b1820" }} />

      <div style={{ display: "flex", alignItems: "center", gap: 8, padding: "10px 12px", borderBottom: "1px solid rgba(34,211,238,.14)" }}>
        <ApiOutlined style={{ color: "#22d3ee" }} />
        <Input
          className="nodrag nowheel"
          aria-label="工作流节点名称"
          value={name}
          variant="borderless"
          onChange={(event) => patchNode({ name: event.target.value })}
          style={{ flex: 1, minWidth: 0, padding: 0, color: "#ecfeff", fontWeight: 700 }}
        />
        <span style={{ fontSize: 10, color: busy ? "#67e8f9" : status === "ready" ? "#86efac" : status === "failed" ? "#fca5a5" : "#64748b" }}>
          {busy ? "运行中" : status === "ready" ? "已完成" : status === "failed" ? "失败" : "未运行"}
        </span>
        <Tooltip title="运行工作流">
          <Button
            aria-label="运行 RunningHub 工作流"
            type="primary"
            size="small"
            shape="circle"
            icon={<PlayCircleOutlined />}
            loading={busy}
            disabled={!resourceId || parameters.some((item) => !item.nodeId || !item.fieldName)}
            onClick={submit}
          />
        </Tooltip>
      </div>

      {minimal ? (
        <div style={{ padding: 12, fontSize: 11, color: "#8ca3b2" }}>
          {resourceId ? `${workflowMode === "workflow" ? "Workflow" : "AI App"} · ${resourceId}` : "尚未配置 ID"}
        </div>
      ) : (
        <div className="nodrag nowheel" style={{ padding: compact ? 10 : 12, display: "flex", flexDirection: "column", gap: 10 }}>
          <div style={{ display: "grid", gridTemplateColumns: "112px 1fr", gap: 8 }}>
            <Select
              aria-label="RunningHub 任务类型"
              size="small"
              value={workflowMode}
              onChange={(value) => patchNode({ workflowMode: value })}
              options={[{ value: "workflow", label: "工作流" }, { value: "ai_app", label: "AI 应用" }]}
            />
            <Input
              aria-label={workflowMode === "workflow" ? "Workflow ID" : "WebApp ID"}
              size="small"
              value={resourceId}
              placeholder={workflowMode === "workflow" ? "Workflow ID" : "WebApp ID"}
              onChange={(event) => patchNode({ resourceId: event.target.value.trim() })}
            />
          </div>
          {workflowMode === "workflow" && (
            <Input.Password
              aria-label="工作流访问密码"
              size="small"
              value={accessPassword}
              placeholder="访问密码（没有可留空）"
              onChange={(event) => patchNode({ accessPassword: event.target.value })}
            />
          )}
          {!compact && (
            <Input.TextArea
              aria-label="工作流提示词"
              value={prompt}
              placeholder="主提示词；参数来源选“主提示词”时会自动注入"
              autoSize={{ minRows: 2, maxRows: 6 }}
              onChange={(event) => patchNode({ prompt: event.target.value })}
            />
          )}

          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <span style={{ fontSize: 11, color: "#91a9b8" }}>节点参数 · {parameters.length}</span>
            <Button
              aria-label="添加工作流参数"
              size="small"
              type="text"
              icon={<PlusOutlined />}
              onClick={() => patchNode({ parameters: [...parameters, makeParameter()] })}
            >添加
            </Button>
          </div>

          {!compact && parameters.map((parameter, index) => {
            const key = parameter.id || String(index);
            const mediaSource = parameter.valueSource === "upstream_file" || parameter.valueSource === "upstream_url";
            return (
              <div key={key} data-testid="workflow-parameter-row" style={{ border: "1px solid rgba(34,211,238,.12)", borderRadius: 8, padding: 8, display: "flex", flexDirection: "column", gap: 6 }}>
                <div style={{ display: "grid", gridTemplateColumns: "82px 1fr 28px", gap: 6 }}>
                  <Input aria-label={`参数 ${index + 1} Node ID`} size="small" value={parameter.nodeId} placeholder="Node ID" onChange={(event) => updateParameter(key, { nodeId: event.target.value })} />
                  <Input aria-label={`参数 ${index + 1} Field Name`} size="small" value={parameter.fieldName} placeholder="Field Name" onChange={(event) => updateParameter(key, { fieldName: event.target.value })} />
                  <Tooltip title="删除参数">
                    <Button aria-label={`删除参数 ${index + 1}`} size="small" danger type="text" icon={<DeleteOutlined />} onClick={() => patchNode({ parameters: parameters.filter((_, itemIndex) => itemIndex !== index) })} />
                  </Tooltip>
                </div>
                <div style={{ display: "grid", gridTemplateColumns: "132px 92px 1fr", gap: 6 }}>
                  <Select
                    aria-label={`参数 ${index + 1} 来源`}
                    size="small"
                    value={parameter.valueSource}
                    onChange={(value) => updateParameter(key, { valueSource: value })}
                    options={[
                      { value: "literal", label: "固定值" },
                      { value: "prompt", label: "主提示词" },
                      { value: "upstream_file", label: "上游文件" },
                      { value: "upstream_url", label: "上游链接" },
                    ]}
                  />
                  <Select
                    aria-label={`参数 ${index + 1} 类型`}
                    size="small"
                    value={parameter.valueType}
                    disabled={mediaSource}
                    onChange={(value) => updateParameter(key, { valueType: value })}
                    options={["string", "integer", "number", "boolean", "json"].map((value) => ({ value, label: value }))}
                  />
                  {mediaSource ? (
                    <Select
                      aria-label={`参数 ${index + 1} 上游素材`}
                      size="small"
                      value={parameter.inputNodeId || undefined}
                      placeholder={upstreamMedia.length ? "选择上游素材" : "请先连接素材"}
                      onChange={(value) => updateParameter(key, { inputNodeId: value, valueType: "string" })}
                      options={upstreamMedia.map((item) => ({ value: item.nodeId, label: `${item.name || item.nodeId} · ${item.mediaType}` }))}
                    />
                  ) : parameter.valueSource === "prompt" ? (
                    <Input size="small" value="使用主提示词" disabled />
                  ) : (
                    <Input aria-label={`参数 ${index + 1} 值`} size="small" value={String(parameter.value ?? "")} placeholder="Field Value" onChange={(event) => updateParameter(key, { value: event.target.value })} />
                  )}
                </div>
              </div>
            );
          })}

          {preview && (
            <div style={{ borderRadius: 8, overflow: "hidden", background: "#071017", minHeight: 80 }}>
              {previewType === "image" ? <img src={preview} alt="工作流输出" style={{ width: "100%", display: "block", maxHeight: 220, objectFit: "contain" }} /> : null}
              {previewType === "video" ? <video src={preview} controls preload="metadata" style={{ width: "100%", display: "block", maxHeight: 220 }} /> : null}
              {previewType === "audio" ? <audio src={preview} controls style={{ width: "100%", marginTop: 22 }} /> : null}
              {previewType === "file" ? <a href={preview} target="_blank" rel="noreferrer" style={{ display: "block", padding: 12, color: "#67e8f9" }}>打开输出文件</a> : null}
            </div>
          )}
          {generationError && <div role="alert" style={{ color: "#fca5a5", fontSize: 11 }}>{generationError}</div>}
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
            <span style={{ fontSize: 10, color: upstreamMedia.length ? "#86efac" : "#64748b" }}>上游素材 {upstreamMedia.length} 个 · 输出 {outputs.length} 个</span>
            <span style={{ fontSize: 10, color: "#64748b" }}>右上角运行</span>
          </div>
        </div>
      )}
    </div>
  );
}

export default memo(RunningHubWorkflowNode);
