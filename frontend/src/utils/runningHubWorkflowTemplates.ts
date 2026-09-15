import type { RunningHubWorkflowParameter } from "../api/client";

export type WorkflowCatalogKind = "prompt" | "media" | "value";

export interface WorkflowParameterCatalogItem {
  nodeId: string;
  fieldName: string;
  nodeTitle: string;
  classType: string;
  valueType: RunningHubWorkflowParameter["valueType"];
  defaultValue?: unknown;
  kind: WorkflowCatalogKind;
}

export interface ParsedWorkflowDefinition {
  nodeCount: number;
  catalog: WorkflowParameterCatalogItem[];
  suggestedParameters: RunningHubWorkflowParameter[];
}

export interface RunningHubWorkflowTemplate {
  id: string;
  name: string;
  workflowMode: "workflow" | "ai_app";
  resourceId: string;
  prompt: string;
  parameters: RunningHubWorkflowParameter[];
  parameterCatalog: WorkflowParameterCatalogItem[];
  workflowSourceName?: string;
  createdAt: number;
  updatedAt: number;
}

export const WORKFLOW_TEMPLATE_STORAGE_KEY = "animation-prompt-agent:runninghub-workflow-templates:v1";

const PROMPT_FIELD = /(^|_)(prompt|text|positive|negative|caption|description)($|_)|提示词|描述/i;
const MEDIA_FIELD = /(^|_)(image|video|audio|file|filename|path|url)($|_)|图片|视频|音频|素材|文件/i;
const INTERNAL_FIELD = /(^|_)(upload|preview|control_after_generate)($|_)/i;

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function isConnectionValue(value: unknown): boolean {
  return Array.isArray(value)
    && value.length === 2
    && (typeof value[0] === "string" || typeof value[0] === "number")
    && typeof value[1] === "number";
}

function parameterType(value: unknown): RunningHubWorkflowParameter["valueType"] {
  if (typeof value === "boolean") return "boolean";
  if (typeof value === "number") return Number.isInteger(value) ? "integer" : "number";
  if (typeof value === "string" || value == null) return "string";
  return "json";
}

function catalogKind(fieldName: string, classType: string): WorkflowCatalogKind {
  if (PROMPT_FIELD.test(fieldName)) return "prompt";
  if (MEDIA_FIELD.test(fieldName) || /(LoadImage|LoadVideo|LoadAudio|VHS_Load)/i.test(classType)) return "media";
  return "value";
}

function workflowMapFrom(payload: unknown): Record<string, unknown> {
  if (!isRecord(payload)) throw new Error("JSON 顶层必须是对象。");
  const candidates = [payload.prompt, payload.workflow, payload];
  for (const candidate of candidates) {
    if (!isRecord(candidate)) continue;
    if (Array.isArray(candidate.nodes)) {
      throw new Error("检测到 ComfyUI 普通工作流格式；请在 ComfyUI 中选择“Save (API Format)”后重新导入。");
    }
    const nodeEntries = Object.entries(candidate).filter(([, value]) => isRecord(value) && isRecord(value.inputs));
    if (nodeEntries.length > 0) return candidate;
  }
  if (Array.isArray(payload.nodes)) {
    throw new Error("检测到 ComfyUI 普通工作流格式；请导入 API Format JSON。");
  }
  throw new Error("没有找到可识别的 ComfyUI API 节点。");
}

export function parameterFromCatalog(
  item: WorkflowParameterCatalogItem,
  id = `param-${Date.now()}-${Math.random().toString(16).slice(2, 7)}`,
): RunningHubWorkflowParameter {
  return {
    id,
    nodeId: item.nodeId,
    fieldName: item.fieldName,
    valueSource: item.kind === "prompt" ? "prompt" : item.kind === "media" ? "upstream_file" : "literal",
    valueType: item.valueType,
    value: item.defaultValue,
  };
}

export function parseComfyApiWorkflow(payload: unknown): ParsedWorkflowDefinition {
  const workflow = workflowMapFrom(payload);
  const nodeEntries = Object.entries(workflow)
    .filter(([, value]) => isRecord(value) && isRecord(value.inputs))
    .sort(([left], [right]) => left.localeCompare(right, undefined, { numeric: true }));
  const catalog: WorkflowParameterCatalogItem[] = [];

  for (const [nodeId, rawNode] of nodeEntries) {
    const node = rawNode as Record<string, unknown>;
    const inputs = node.inputs as Record<string, unknown>;
    const classType = String(node.class_type || node.type || "UnknownNode");
    const metadata = isRecord(node._meta) ? node._meta : {};
    const nodeTitle = String(metadata.title || node.title || classType || `Node ${nodeId}`);
    for (const [fieldName, value] of Object.entries(inputs)) {
      if (INTERNAL_FIELD.test(fieldName) || isConnectionValue(value)) continue;
      if (typeof value === "function" || typeof value === "symbol" || typeof value === "bigint") continue;
      catalog.push({
        nodeId,
        fieldName,
        nodeTitle,
        classType,
        valueType: parameterType(value),
        defaultValue: value,
        kind: catalogKind(fieldName, classType),
      });
    }
  }

  if (catalog.length === 0) throw new Error("工作流包含节点，但没有找到可配置的基础字段。");

  const promptCandidates = catalog.filter((item) => item.kind === "prompt");
  const preferredPrompt = promptCandidates.find((item) => !/negative|反向|负面/i.test(item.fieldName + item.nodeTitle)) || promptCandidates[0];
  const mediaCandidates = catalog.filter((item) => item.kind === "media").slice(0, 8);
  const suggested = [preferredPrompt, ...mediaCandidates]
    .filter((item): item is WorkflowParameterCatalogItem => Boolean(item))
    .filter((item, index, items) => items.findIndex((candidate) => candidate.nodeId === item.nodeId && candidate.fieldName === item.fieldName) === index)
    .map((item, index) => parameterFromCatalog(item, `import-${item.nodeId}-${item.fieldName}-${index}`));

  return { nodeCount: nodeEntries.length, catalog, suggestedParameters: suggested };
}

function validCatalogItem(value: unknown): value is WorkflowParameterCatalogItem {
  if (!isRecord(value)) return false;
  return typeof value.nodeId === "string"
    && typeof value.fieldName === "string"
    && typeof value.nodeTitle === "string"
    && typeof value.classType === "string"
    && ["string", "integer", "number", "boolean", "json"].includes(String(value.valueType))
    && ["prompt", "media", "value"].includes(String(value.kind));
}

function validTemplate(value: unknown): value is RunningHubWorkflowTemplate {
  if (!isRecord(value)) return false;
  return typeof value.id === "string"
    && typeof value.name === "string"
    && ["workflow", "ai_app"].includes(String(value.workflowMode))
    && typeof value.resourceId === "string"
    && Array.isArray(value.parameters)
    && Array.isArray(value.parameterCatalog)
    && value.parameterCatalog.every(validCatalogItem);
}

export function readWorkflowTemplates(storage: Pick<Storage, "getItem"> = window.localStorage): RunningHubWorkflowTemplate[] {
  try {
    const raw = storage.getItem(WORKFLOW_TEMPLATE_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.filter(validTemplate).sort((left, right) => right.updatedAt - left.updatedAt) : [];
  } catch {
    return [];
  }
}

export function writeWorkflowTemplates(
  templates: RunningHubWorkflowTemplate[],
  storage: Pick<Storage, "setItem"> = window.localStorage,
): void {
  storage.setItem(WORKFLOW_TEMPLATE_STORAGE_KEY, JSON.stringify(templates));
}

export function upsertWorkflowTemplate(
  input: Omit<RunningHubWorkflowTemplate, "id" | "createdAt" | "updatedAt"> & { id?: string },
  storage: Pick<Storage, "getItem" | "setItem"> = window.localStorage,
): RunningHubWorkflowTemplate {
  const templates = readWorkflowTemplates(storage);
  const existing = templates.find((item) => item.id === input.id || item.name === input.name);
  const now = Date.now();
  const template: RunningHubWorkflowTemplate = {
    ...input,
    id: existing?.id || input.id || `workflow-template-${now}`,
    createdAt: existing?.createdAt || now,
    updatedAt: now,
  };
  writeWorkflowTemplates([template, ...templates.filter((item) => item.id !== template.id)], storage);
  return template;
}

export function removeWorkflowTemplate(
  id: string,
  storage: Pick<Storage, "getItem" | "setItem"> = window.localStorage,
): void {
  writeWorkflowTemplates(readWorkflowTemplates(storage).filter((item) => item.id !== id), storage);
}
