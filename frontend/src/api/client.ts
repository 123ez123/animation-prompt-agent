import axios from "axios";

const api = axios.create({ baseURL: "/api" });
const clientRequestId = () => globalThis.crypto?.randomUUID?.() || `req_${Date.now()}_${Math.random().toString(36).slice(2)}`;

api.interceptors.response.use(
  (response) => response,
  (error) => {
    if (error?.response?.status === 401 && error?.config?.url !== "/auth/login") {
      window.dispatchEvent(new CustomEvent("auth-session-expired"));
    }
    return Promise.reject(error);
  },
);

export interface AuthUser { id: string; username: string; name: string; role: string; active: boolean; created_at: string; updated_at: string; }
export const login = (body: { username: string; password: string }) => api.post("/auth/login", body).then((r) => r.data as { token: string; user: AuthUser });
export const getMe = () => api.get("/auth/me").then((r) => r.data.user as AuthUser);
export const logout = () => api.post("/auth/logout").then((r) => r.data);
export const listUsers = () => api.get("/auth/users").then((r) => r.data.users as AuthUser[]);
export const createUser = (body: { username: string; name: string; password: string; role: string }) => api.post("/auth/users", body).then((r) => r.data.user as AuthUser);
export const updateUser = (id: string, body: Partial<{ name: string; password: string; role: string; active: boolean }>) => api.patch(`/auth/users/${id}`, body).then((r) => r.data.user as AuthUser);

// ── 项目 ──
export interface ProjectItem {
  id: string;
  folder_id?: string;
  name: string;
  visual_style: string;
  target_model: string;
  script_text: string;
  created_at: string;
  thumbnail_url?: string;
  deleted_at?: string;
}
export interface ProjectFolder {
  id: string;
  name: string;
  created_at: string;
}
export const listProjects = () => api.get("/projects").then((r) => r.data as ProjectItem[]);
export const listProjectFolders = () => api.get("/projects/folders").then((r) => r.data as ProjectFolder[]);
export const createProjectFolder = (body: { name: string }) =>
  api.post("/projects/folders", body).then((r) => r.data as ProjectFolder);
export const deleteProjectFolder = (folderId: string) =>
  api.delete(`/projects/folders/${folderId}`).then((r) => r.data as { ok: boolean; moved_projects: number });
export const listDeletedProjects = () => api.get("/projects/trash").then((r) => r.data as ProjectItem[]);
export const createProject = (body: {
  name: string;
  visual_style?: string;
  target_model?: string;
  script: string;
}) => api.post("/projects", body).then((r) => r.data);
export const getProject = (pid: string) =>
  api.get(`/projects/${pid}`).then((r) => r.data);
export const updateProject = (pid: string, body: { name?: string; folder_id?: string }) =>
  api.patch(`/projects/${pid}`, body).then((r) => r.data as ProjectItem);
export const deleteProject = (pid: string) =>
  api.delete(`/projects/${pid}`).then((r) => r.data);
export const restoreProject = (pid: string) =>
  api.post(`/projects/${pid}/restore`).then((r) => r.data as ProjectItem);

// ── 操作日志 ──
export interface OperationLogItem {
  id: number;
  project_id?: string | null;
  actor_id?: string | null;
  actor_name?: string;
  action: string;
  status: "success" | "failed" | "warning" | "running" | string;
  message: string;
  detail: Record<string, unknown>;
  created_at: string;
}
export const listOperationLogs = (params?: { project_id?: string; limit?: number }) =>
  api.get("/logs", { params }).then((r) => r.data as OperationLogItem[]);

export interface SystemStatus {
  server_pid: number;
  running_jobs: number;
  launcher: { online: boolean; status: Record<string, unknown> };
  control_request: Record<string, unknown>;
  backup_task: Record<string, unknown>;
  security: { auth_dev_bypass: boolean; login_required: boolean; settings_admin_only: boolean; tenant_isolation: boolean };
}
export interface SystemBackup { id: string; filename: string; created_at: string; mode: "core" | "full"; size: number; }
export const getSystemStatus = () => api.get("/admin/system/status").then((r) => r.data as SystemStatus);
export const restartSystem = () => api.post("/admin/system/restart").then((r) => r.data);
export const listSystemBackups = () => api.get("/admin/system/backups").then((r) => r.data as { items: SystemBackup[]; task: Record<string, any> });
export const createSystemBackup = (mode: "core" | "full") => api.post("/admin/system/backups", { mode }).then((r) => r.data);
export const restoreSystemBackup = (id: string) => api.post(`/admin/system/backups/${encodeURIComponent(id)}/restore`).then((r) => r.data);

// ── 文档 ──
export const getDocument = (pid: string, kind = "episode") =>
  api.get(`/projects/${pid}/documents`, { params: { kind } }).then((r) => r.data);
export const saveDocument = (
  pid: string,
  kind: string,
  data: unknown,
  version: number
) => api.put(`/projects/${pid}/documents`, { kind, data, version }).then((r) => r.data);
export const deletePromptCard = (pid: string, segmentId: string) =>
  api.delete(`/projects/${pid}/documents/prompts/${encodeURIComponent(segmentId)}`).then((r) => r.data);

// ── 资产 ──
export const listAssets = (pid: string) =>
  api.get(`/projects/${pid}/assets`).then((r) => r.data);
export const downloadFinalAssetVersions = (pid: string) =>
  api.get(`/projects/${pid}/assets/download-final`, { responseType: "blob" }).then((r) => r.data as Blob);
export const uploadAssetImage = (pid: string, aid: string, file: File) => {
  const fd = new FormData();
  fd.append("file", file);
  return api
    .post(`/projects/${pid}/assets/${aid}/image`, fd, {
      headers: { "X-Filename": encodeURIComponent(file.name) },
    })
    .then((r) => r.data);
};
export const uploadAssetFile = (
  pid: string,
  aid: string,
  file: File,
  metadata?: { source?: string; provider?: string; importMethod?: string }
) => {
  const fd = new FormData();
  fd.append("file", file);
  return api
    .post(`/projects/${pid}/assets/${aid}/file`, fd, {
      headers: {
        "X-Filename": encodeURIComponent(file.name),
        ...(metadata?.source ? { "X-Asset-Source": metadata.source } : {}),
        ...(metadata?.provider ? { "X-Asset-Provider": metadata.provider } : {}),
        ...(metadata?.importMethod ? { "X-Import-Method": metadata.importMethod } : {}),
      },
    })
    .then((r) => r.data);
};
export const markAssetNone = (pid: string, aid: string) =>
  api.post(`/projects/${pid}/assets/${aid}/none`).then((r) => r.data);
export const restoreAssetFromNone = (pid: string, aid: string) =>
  api.post(`/projects/${pid}/assets/${aid}/restore`).then((r) => r.data);
export const selectAssetVersion = (pid: string, aid: string, path: string) =>
  api.post(`/projects/${pid}/assets/${aid}/select-version`, { path }).then((r) => r.data);
export const deleteAssetVersion = (pid: string, aid: string, path: string) =>
  api.delete(`/projects/${pid}/assets/${aid}/versions`, { data: { path } }).then((r) => r.data);
export const deleteAssetCard = (pid: string, aid: string) =>
  api.delete(`/projects/${pid}/assets/${aid}`).then((r) => r.data as { ok: boolean; deleted_ids: string[]; version: number });
export const generateAssetImage = (pid: string, aid: string, prompt?: string) =>
  api.post(`/projects/${pid}/assets/${aid}/generate`, prompt ? { prompt } : {}).then((r) => r.data);
export const generateAssetImageJob = (pid: string, aid: string, prompt?: string) =>
  api.post(`/projects/${pid}/assets/${aid}/generate-job`, { ...(prompt ? { prompt } : {}), client_request_id: clientRequestId() }).then((r) => r.data);
export const rewriteAssetPromptByStyle = (pid: string, aid: string) =>
  api.post(`/projects/${pid}/assets/${aid}/rewrite-prompt-by-style`, { client_request_id: clientRequestId() }).then((r) => r.data as Promise<{ prompt: string; asset_id: string; style_skill_id: string }>);
export const rewriteAssetPromptByFeedback = (pid: string, aid: string, prompt: string, feedback: string) =>
  api.post(`/projects/${pid}/assets/${aid}/rewrite-prompt-by-feedback`, { prompt, feedback, client_request_id: clientRequestId() })
    .then((r) => r.data as Promise<{ prompt: string; asset_id: string; feedback: string; asset?: Record<string, unknown> }>);
export const createStateAsset = (
  pid: string,
  aid: string,
  body: { state_name: string; state_changes: string; name?: string }
) => api.post(`/projects/${pid}/assets/${aid}/state`, body).then((r) => r.data);
export const generateAssetVoiceDesign = (
  pid: string,
  aid: string,
  body?: { prompt?: string; preview_text?: string }
) => api.post(`/projects/${pid}/assets/${aid}/voice-design`, body || {}).then((r) => r.data);
export const generateAssetVoiceDesignJob = (
  pid: string,
  aid: string,
  body?: { prompt?: string; preview_text?: string }
) => api.post(`/projects/${pid}/assets/${aid}/voice-design-job`, { ...(body || {}), client_request_id: clientRequestId() }).then((r) => r.data);

// ── AI 音乐 ──
export const getMusicProject = (pid: string) =>
  api.get(`/projects/${pid}/music`).then((r) => r.data);
export const saveMusicProject = (pid: string, data: unknown) =>
  api.put(`/projects/${pid}/music`, { data }).then((r) => r.data);
export const analyzeMusicProject = (pid: string) =>
  api.post(`/projects/${pid}/music/analyze`).then((r) => r.data);
export const composeMusicPrompt = (pid: string, body: Record<string, unknown>) =>
  api.post(`/projects/${pid}/music/compose`, { ...body, client_request_id: clientRequestId() }).then((r) => r.data);
export const composeAllMusicPrompts = (pid: string) =>
  api.post(`/projects/${pid}/music/compose-all`).then((r) => r.data);
export const generateMusicProject = (pid: string, body: {
  title: string; styles: string; lyrics: string; vocal_mode: string;
  groups: number; batch_mode?: "same" | "explore"; prompt_version_id?: string; cue_id?: string; user_requirements?: Record<string, string>;
}) => api.post(`/projects/${pid}/music/generate`, { ...body, client_request_id: clientRequestId() }).then((r) => r.data);
export const generateAllMusicProject = (pid: string, body: { cues: Array<Record<string, unknown>>; groups: number }) =>
  api.post(`/projects/${pid}/music/generate-all`, { ...body, client_request_id: clientRequestId() }).then((r) => r.data);
export const createAsset = (
  pid: string,
  body: {
    type: string;
    name: string;
    notes?: string;
    segment_ids?: string[];
    voice_profile?: string;
    sample_text?: string;
    voice_scope?: "entity" | "global" | string;
    character_asset_id?: string;
  }
) => api.post(`/projects/${pid}/assets`, body).then((r) => r.data);
export const batchGenerateAssets = (pid: string) =>
  api.post(`/projects/${pid}/assets/batch-generate`, { client_request_id: clientRequestId() }).then((r) => r.data);

// ── AI ──
export const analyzeScript = (pid: string) =>
  api.post(`/projects/${pid}/ai/analyze`).then((r) => r.data);
export interface PromptGenerationPreflight {
  ready: boolean;
  blockers: Array<{ code: string; message: string; path: "analyze" | "director"; segment_ids?: string[] }>;
}
export const getPromptGenerationPreflight = (pid: string): Promise<PromptGenerationPreflight> =>
  api.get(`/projects/${pid}/ai/generate-prompts/preflight`).then((r) => r.data);
export interface PromptInputStatus {
  outdated_count: number;
  items: Array<{ segment_id: string; input_outdated: boolean; reasons: string[] }>;
}
export const getPromptInputStatus = (pid: string): Promise<PromptInputStatus> =>
  api.get(`/projects/${pid}/ai/prompt-input-status`).then((r) => r.data);
export const generatePrompts = (pid: string) =>
  api.post(`/projects/${pid}/ai/generate-prompts`).then((r) => r.data);
export const regeneratePrompt = (pid: string, segmentId: string) =>
  api.post(`/projects/${pid}/ai/regenerate-prompt`, { segment_id: segmentId, client_request_id: clientRequestId() }).then((r) => r.data);
export const rewriteVideoPromptByFeedback = (pid: string, segmentId: string, prompt: string, feedback: string) =>
  api.post(`/projects/${pid}/ai/rewrite-prompt-by-feedback`, {
    segment_id: segmentId,
    prompt,
    feedback,
    client_request_id: clientRequestId(),
  }).then((r) => r.data as Promise<{
    ok: boolean;
    segment_id: string;
    prompt: string;
    feedback: string;
    version: number;
  }>);
export interface DirectingSessionMessage {
  role: "user" | "assistant";
  content: string;
  questions?: string[];
  ideas?: string[];
  observations?: Array<{ asset_id: string; observation: string }>;
}
export interface DirectingSession {
  style_skill_id: string;
  messages: DirectingSessionMessage[];
  status: "discussing" | "generating" | "completed" | string;
  asset_warnings?: string[];
  allow_missing_assets?: boolean;
  visual_reference_count?: number;
}
export const getDirectingSession = (pid: string) =>
  api.get(`/projects/${pid}/ai/directing-session`).then((r) => r.data as { data: DirectingSession; version: number });
export const startDirectingSession = (pid: string, styleSkillId: string, message?: string, allowMissingAssets = false) =>
  api.post(`/projects/${pid}/ai/directing-session/start`, {
    style_skill_id: styleSkillId,
    message: message || "",
    allow_missing_assets: allowMissingAssets,
    client_request_id: clientRequestId(),
  }).then((r) => r.data as { session: DirectingSession });
export const continueDirectingSession = (pid: string, message: string) =>
  api.post(`/projects/${pid}/ai/directing-session/message`, { message, client_request_id: clientRequestId() }).then((r) => r.data as { session: DirectingSession });
export const generateDirectorStatements = (pid: string) =>
  api.post(`/projects/${pid}/ai/generate-director-statements`).then((r) => r.data as { job_id: string });
export const confirmDirectorOverview = (pid: string) =>
  api.post(`/projects/${pid}/ai/director-overview/confirm`).then((r) => r.data as {
    ok: boolean;
    version: number;
    status: "confirmed";
    confirmed_at: string;
    confirmed_by: string;
    confirmed_hash: string;
  });

// ── 美术定调 ──
export const generateArtDirectionAnchor = (pid: string, scene: string, prompt?: string) =>
  api.post(`/projects/${pid}/art-direction/generate`, { scene, prompt: prompt || undefined, client_request_id: clientRequestId() }).then((r) => r.data as { job_id: string });
export const uploadArtDirectionAnchor = (pid: string, scene: string, file: File) => {
  const fd = new FormData();
  fd.append("scene", scene);
  fd.append("file", file);
  return api.post(`/projects/${pid}/art-direction/upload`, fd).then((r) => r.data as { ok: boolean; anchor: any; version: number });
};
export const selectArtDirectionAnchorVersion = (pid: string, scene: string, versionId: string) =>
  api.post(`/projects/${pid}/art-direction/select-version`, { scene, version_id: versionId })
    .then((r) => r.data as { ok: boolean; anchor: any; version: number });
export const deleteArtDirectionVersion = (pid: string, scene: string, versionId: string) =>
  api.delete(`/projects/${pid}/art-direction/version`, { data: { scene, version_id: versionId } })
    .then((r) => r.data as { ok: boolean; anchor: any; version: number });
export const deleteArtDirectionCard = (pid: string, scene: string) =>
  api.delete(`/projects/${pid}/art-direction/card`, { data: { scene } })
    .then((r) => r.data as { ok: boolean; scene: string; version: number; deleted_scenes: string[] });

// ── 全局视觉定调 ──
export const getGlobalVisualDirection = (pid: string) =>
  api.get(`/projects/${pid}/global-visual-direction`).then((r) => r.data);
export const draftGlobalVisualPrompts = (pid: string) =>
  api.post(`/projects/${pid}/global-visual-direction/draft`).then((r) => r.data);
export const selectGlobalVisualSkill = (pid: string, skillId: string) =>
  api.post(`/projects/${pid}/global-visual-direction/select-skill`, { skill_id: skillId }).then((r) => r.data);
export const rewriteGlobalVisualPrompt = (pid: string, cardId: string, prompt: string, feedback: string) =>
  api.post(`/projects/${pid}/global-visual-direction/rewrite`, { card_id: cardId, prompt, feedback, client_request_id: clientRequestId() }).then((r) => r.data as { job_id: string; resumed?: boolean });
export const generateGlobalVisualImage = (pid: string, cardId: string, prompt: string) =>
  api.post(`/projects/${pid}/global-visual-direction/generate`, { card_id: cardId, prompt, client_request_id: clientRequestId() }).then((r) => r.data as { job_id: string });
export const uploadGlobalVisualImage = (pid: string, cardId: string, prompt: string, file: File) => {
  const fd = new FormData();
  fd.append("card_id", cardId);
  fd.append("prompt", prompt);
  fd.append("file", file);
  return api.post(`/projects/${pid}/global-visual-direction/upload`, fd).then((r) => r.data);
};
export const selectGlobalVisualVersion = (pid: string, cardId: string, versionId: string) =>
  api.post(`/projects/${pid}/global-visual-direction/select-version`, { card_id: cardId, version_id: versionId }).then((r) => r.data);
export const deleteGlobalVisualVersion = (pid: string, cardId: string, versionId: string) =>
  api.delete(`/projects/${pid}/global-visual-direction/version`, { data: { card_id: cardId, version_id: versionId } }).then((r) => r.data);
export const publishGlobalVisualDirection = (pid: string) =>
  api.post(`/projects/${pid}/global-visual-direction/publish`).then((r) => r.data);
export interface JobItem {
  id: string;
  project_id: string;
  kind: string;
  status: "pending" | "running" | "success" | "failed" | "canceled" | string;
  error?: string | null;
  progress?: string | null;
  result?: any;
  created_at: string;
  provider?: string;
  provider_task_id?: string;
  client_request_id?: string;
  reconcile_attempts?: number;
}
export const listJobs = (params?: { project_id?: string; limit?: number; active_only?: boolean; kinds?: string }) =>
  api.get("/jobs", { params }).then((r) => r.data as JobItem[]);
export const getJob = (jobId: string) =>
  api.get(`/jobs/${jobId}`).then((r) => r.data);
export const cancelJob = (jobId: string) =>
  api.post(`/jobs/${jobId}/cancel`).then((r) => r.data);
export const reconcileJob = (jobId: string) =>
  api.post(`/jobs/${jobId}/reconcile`).then((r) => r.data as Promise<{ ok: boolean; job_id: string; status: string; submitted_provider_task?: boolean }>);
export const allowJobResubmit = (jobId: string) =>
  api.post(`/jobs/${jobId}/allow-resubmit`).then((r) => r.data as Promise<{ ok: boolean; job_id: string; status: string; submitted_provider_task: false }>);

// ── 画布 ──
export const getStoryboard = (pid: string) =>
  api.get(`/projects/${pid}/storyboard`).then((r) => r.data);
export const saveStoryboard = (
  pid: string,
  data: unknown,
  options?: { silent?: boolean; expectedVersion?: number },
) => api.put(`/projects/${pid}/storyboard`, data, {
  params: {
    ...(options?.silent ? { silent: true } : {}),
    ...(options?.expectedVersion !== undefined ? { expected_version: options?.expectedVersion } : {}),
  },
}).then((r) => r.data as { ok: boolean; version: number });

/** 参考图描述（前端 → 后端） */
export interface RenderReference {
  url: string;
  role?: string;
  name?: string;
  media_type?: "image" | "audio" | "video";
  asset_id?: string;
  node_id?: string;
}

export const renderStoryboard = (
  pid: string,
  segmentId: string,
  prompt: string,
  model?: string,
  referenceImages?: RenderReference[],
  mode?: string,
  freeform?: boolean,
  ratio?: string,
) =>
  api.post(`/projects/${pid}/storyboard/render`, {
    segment_id: segmentId,
    prompt,
    model,
    reference_images: referenceImages,
    mode,
    freeform,
    ratio,
    client_request_id: clientRequestId(),
  }).then((r) => r.data);

export const batchRenderStoryboard = (
  pid: string,
  segments: Array<{
    segment_id: string;
    prompt: string;
    model?: string;
    reference_images?: RenderReference[];
    mode?: string;
  }>,
) =>
  api.post(`/projects/${pid}/storyboard/batch-render`, { segments, client_request_id: clientRequestId() }).then((r) => r.data);

export interface RenderVideoOptions {
  model?: string;
  duration?: number;
  resolution?: string;
  ratio?: string;
  segment_id?: string;
  active_asset_ids?: string[];
  generate_audio?: boolean;
}

export const buildVideoRenderRequest = (
  nodeId: string,
  prompt: string,
  referenceMedia: RenderReference[] = [],
  options: RenderVideoOptions = {},
) => ({
  node_id: nodeId,
  prompt,
  reference_media: referenceMedia,
  ...options,
});

export const renderVideo = (
  pid: string,
  nodeId: string,
  prompt: string,
  referenceMedia?: RenderReference[],
  options?: RenderVideoOptions,
) =>
  api.post(`/projects/${pid}/storyboard/video-render`, {
    ...buildVideoRenderRequest(nodeId, prompt, referenceMedia || [], options || {}),
    client_request_id: clientRequestId(),
  }).then((r) => r.data);

export interface RunningHubWorkflowParameter {
  id?: string;
  nodeId: string;
  fieldName: string;
  valueSource: "literal" | "prompt" | "upstream_file" | "upstream_url";
  valueType: "string" | "integer" | "number" | "boolean" | "json";
  value?: unknown;
  inputNodeId?: string;
}

export interface RunningHubWorkflowRunOptions {
  mode: "workflow" | "ai_app";
  resourceId: string;
  prompt?: string;
  accessPassword?: string;
  parameters: RunningHubWorkflowParameter[];
  referenceMedia?: RenderReference[];
}

export const runRunningHubWorkflow = (
  pid: string,
  nodeId: string,
  options: RunningHubWorkflowRunOptions,
) => api.post(`/projects/${pid}/storyboard/runninghub-workflow-run`, {
  node_id: nodeId,
  mode: options.mode,
  resource_id: options.resourceId,
  prompt: options.prompt || "",
  access_password: options.accessPassword || "",
  parameters: options.parameters,
  reference_media: options.referenceMedia || [],
  client_request_id: clientRequestId(),
}).then((r) => r.data);

// ── 连续多宫格分镜 ──
export type ContinuousStoryboardMode = "bw" | "color";
export interface ContinuousStoryboardPanel {
  panel_id: string;
  order: number;
  performance: boolean;
  bridge_type: "none" | "in" | "out" | "in_out" | string;
  shot_type: string;
  camera_angle: string;
  camera_motion: string;
  duration_sec: number;
  narrative_beat: string;
  status?: string;
  render_versions?: Record<string, Array<Record<string, any>>>;
  approved_version?: Record<string, string>;
  qa?: Record<string, any>;
  [key: string]: any;
}
export interface ContinuousStoryboardGroup {
  group_id: string;
  order: number;
  title: string;
  density_mode: string;
  layout: string;
  panel_capacity: number;
  performance_panel_count: number;
  status: string;
  panels: ContinuousStoryboardPanel[];
  sheet_versions?: Array<Record<string, any>>;
  video_prompt_versions?: Array<Record<string, any>>;
  current_sheet_version?: Record<string, string>;
  current_video_prompt_version?: Record<string, string>;
  [key: string]: any;
}
export interface ContinuousStoryboardState {
  planning_status: string;
  active_render_mode: ContinuousStoryboardMode;
  default_provider: string;
  groups: ContinuousStoryboardGroup[];
  character_scale_specs: Array<Record<string, any>>;
  scene_continuity_specs: Array<Record<string, any>>;
  source_stale?: boolean;
  source_stale_reason?: string;
  [key: string]: any;
}
export const getContinuousStoryboard = (pid: string) =>
  api.get(`/projects/${pid}/continuous-storyboard`).then((r) => r.data as Promise<{ data: ContinuousStoryboardState; version: number }>);
export const createContinuousStoryboardPlan = (pid: string) =>
  api.post(`/projects/${pid}/continuous-storyboard/plan`).then((r) => r.data as Promise<{ data: ContinuousStoryboardState; version: number }>);
export const compileContinuousStoryboardImagePrompts = (pid: string) =>
  api.post(`/projects/${pid}/continuous-storyboard/compile-image-prompts`).then((r) => r.data as Promise<{ job_id: string; total: number }>);
export const saveContinuousStoryboardPlan = (pid: string, data: ContinuousStoryboardState, version: number) =>
  api.put(`/projects/${pid}/continuous-storyboard/plan`, { data, version }).then((r) => r.data as Promise<{ ok: boolean; version: number }>);
export const confirmContinuousStoryboardPlan = (pid: string) =>
  api.post(`/projects/${pid}/continuous-storyboard/plan/confirm`).then((r) => r.data as Promise<{ ok: boolean; version: number }>);
export const renderContinuousStoryboardGroup = (pid: string, groupId: string, mode: ContinuousStoryboardMode, provider = "default") =>
  api.post(`/projects/${pid}/continuous-storyboard/groups/${encodeURIComponent(groupId)}/render`, { mode, provider, client_request_id: clientRequestId() }).then((r) => r.data as Promise<{ job_id: string }>);
export const previewContinuousStoryboardImagePrompt = (pid: string, groupId: string, mode: ContinuousStoryboardMode) =>
  api.get(`/projects/${pid}/continuous-storyboard/groups/${encodeURIComponent(groupId)}/image-prompt`, { params: { mode } }).then((r) => r.data as Promise<{ prompt: string; reference_tags: string[]; layout: string; panel_capacity: number }>);
export const renderContinuousStoryboardPanel = (pid: string, panelId: string, mode: ContinuousStoryboardMode, provider = "default") =>
  api.post(`/projects/${pid}/continuous-storyboard/panels/${encodeURIComponent(panelId)}/render`, { mode, provider, client_request_id: clientRequestId() }).then((r) => r.data as Promise<{ job_id: string }>);
export const batchRenderContinuousStoryboard = (pid: string, mode: ContinuousStoryboardMode, provider = "default", groupIds?: string[]) =>
  api.post(`/projects/${pid}/continuous-storyboard/batch-render`, { mode, provider, group_ids: groupIds, client_request_id: clientRequestId() }).then((r) => r.data as Promise<{ job_id: string; total: number }>);
export const approveContinuousStoryboardPanel = (pid: string, panelId: string, mode: ContinuousStoryboardMode, versionId?: string) =>
  api.post(`/projects/${pid}/continuous-storyboard/panels/${encodeURIComponent(panelId)}/approve`, { mode, version_id: versionId }).then((r) => r.data);
export const composeContinuousStoryboardSheet = (pid: string, groupId: string, mode: ContinuousStoryboardMode) =>
  api.post(`/projects/${pid}/continuous-storyboard/groups/${encodeURIComponent(groupId)}/compose-sheet`, { mode }).then((r) => r.data);
export const compileContinuousStoryboardVideoPrompt = (pid: string, groupId: string, mode: ContinuousStoryboardMode) =>
  api.post(`/projects/${pid}/continuous-storyboard/groups/${encodeURIComponent(groupId)}/compile-video-prompt`, { mode }).then((r) => r.data);
export const exportContinuousStoryboardGroup = (pid: string, groupId: string, mode: ContinuousStoryboardMode) =>
  api.get(`/projects/${pid}/continuous-storyboard/groups/${encodeURIComponent(groupId)}/export`, { params: { mode }, responseType: "blob" }).then((r) => r.data as Blob);
export const exportContinuousStoryboardEpisode = (pid: string, mode: ContinuousStoryboardMode) =>
  api.get(`/projects/${pid}/continuous-storyboard/export`, { params: { mode }, responseType: "blob" }).then((r) => r.data as Blob);

export const previewVideoManifest = (
  pid: string,
  nodeId: string,
  segmentId: string,
  referenceMedia?: RenderReference[],
  activeAssetIds?: string[],
) => api.post(`/projects/${pid}/storyboard/video-manifest-preview`, {
  node_id: nodeId,
  segment_id: segmentId,
  reference_media: referenceMedia || [],
  active_asset_ids: activeAssetIds || undefined,
}).then((r) => r.data);

// ── 画布图片上传 ──
export const uploadCanvasImage = (pid: string, file: File) => {
  const fd = new FormData();
  fd.append("file", file);
  return api.post(`/projects/${pid}/upload-image`, fd).then((r) => r.data);
};

// ── 参考视频导演蓝图 ──
export const getVideoBlueprint = (pid: string) => api.get(`/projects/${pid}/video-blueprint`).then((r) => r.data as Promise<{ data: any; version: number }>);
export const uploadVideoBlueprintReference = (pid: string, file: File) => { const fd = new FormData(); fd.append("file", file); return api.post(`/projects/${pid}/video-blueprint/upload`, fd).then((r) => r.data); };
export const analyzeVideoBlueprint = (pid: string) => api.post(`/projects/${pid}/video-blueprint/analyze`).then((r) => r.data as Promise<{ job_id: string }>);
export const selectVideoBlueprintReference = (pid: string, referenceId: string) => api.post(`/projects/${pid}/video-blueprint/select/${encodeURIComponent(referenceId)}`).then((r) => r.data);
export const deleteVideoBlueprintReference = (pid: string, referenceId: string) => api.delete(`/projects/${pid}/video-blueprint/references/${encodeURIComponent(referenceId)}`).then((r) => r.data);
export const compileVideoBlueprintPrompt = (pid: string, body: { story_text: string; selected_transfer_types: string[]; asset_bindings: Record<string, string>; target_model?: string }) => api.post(`/projects/${pid}/video-blueprint/compile`, body).then((r) => r.data as Promise<{ prompt: string; version: number }>);

// ── 设置 ──
export interface AppSettings {
  llm_api_key: string;
  llm_api_base: string;
  llm_model: string;
  llm_fallback_api_key: string;
  llm_fallback_api_base: string;
  llm_fallback_model: string;
  vision_api_key: string;
  vision_api_base: string;
  vision_model: string;
  qwen_api_key: string;
  qwen_api_base: string;
  qwen_model: string;
  runninghub_llm_api_base: string;
  runninghub_llm_model: string;
  image_api_key: string;
  image_api_base: string;
  image_endpoint: string;
  image_to_image_endpoint: string;
  image_to_image_alt_endpoint: string;
  minimax_api_key: string;
  minimax_api_base: string;
  minimax_llm_api_base: string;
  minimax_llm_model: string;
  prompt_detail_mode: string;
  ark_api_key: string;
  ark_api_base: string;
  ark_video_model: string;
  ark_video_price_per_mtok: number;
  runninghub_cn_video_api_key: string;
  runninghub_cn_video_api_base: string;
  runninghub_cn_video_model: string;
  asset_gen_style: string;
  asset_gen_system_prompt: string;
}
export const getSettings = () =>
  api.get("/settings").then((r) => r.data as Promise<AppSettings>);
export const updateSettings = (body: AppSettings) =>
  api.put("/settings", body).then((r) => r.data);
export const getRunningHubModels = () =>
  api.get("/settings/runninghub-models").then((r) => r.data as Promise<{
    models: string[];
    live: boolean;
    message: string;
  }>);
export const getSkill = () =>
  api.get("/settings/skill").then((r) => r.data);
export const updateSkill = (content: string) =>
  api.put("/settings/skill", { content }).then((r) => r.data);
export const getVideoReverseBlueprintSkill = () =>
  api.get("/settings/video-reverse-blueprint-skill").then((r) => r.data as Promise<{ content: string }>);
export const updateVideoReverseBlueprintSkill = (content: string) =>
  api.put("/settings/video-reverse-blueprint-skill", { content }).then((r) => r.data as Promise<{ content: string }>);
export interface VideoPromptSkill {
  id: string;
  name: string;
  description: string;
  content: string;
  built_in?: boolean;
}
export const listVideoPromptSkills = () =>
  api.get("/settings/video-prompt-skills").then((r) => r.data as VideoPromptSkill[]);
export const updateVideoPromptSkill = (skill: VideoPromptSkill) =>
  api.put(`/settings/video-prompt-skills/${skill.id}`, skill).then((r) => r.data as VideoPromptSkill);
export const createVideoPromptSkill = (body: Pick<VideoPromptSkill, "name" | "description"> & { content?: string }) =>
  api.post("/settings/video-prompt-skills", body).then((r) => r.data as VideoPromptSkill);
export const deleteVideoPromptSkill = (skillId: string) =>
  api.delete(`/settings/video-prompt-skills/${skillId}`).then((r) => r.data as Promise<{ ok: boolean; fallback_id: string; fallback_count: number }>);
export interface DirectingSkill {
  id: string;
  name: string;
  description: string;
  content: string;
}
export const listDirectingSkills = () =>
  api.get("/settings/directing-skills").then((r) => r.data as Promise<DirectingSkill[]>);
export const updateDirectingSkill = (skill: DirectingSkill) =>
  api.put(`/settings/directing-skills/${skill.id}`, skill).then((r) => r.data as Promise<DirectingSkill>);
export const createDirectingSkill = (body: Pick<DirectingSkill, "name" | "description"> & { content?: string }) =>
  api.post("/settings/directing-skills", body).then((r) => r.data as Promise<DirectingSkill>);
export interface ArtDirectionSkill {
  id: string;
  name: string;
  description: string;
  content: string;
}
export const listArtDirectionSkills = () =>
  api.get("/settings/art-direction-skills").then((r) => r.data as Promise<ArtDirectionSkill[]>);
export const updateArtDirectionSkill = (skill: ArtDirectionSkill) =>
  api.put(`/settings/art-direction-skills/${skill.id}`, skill).then((r) => r.data as Promise<ArtDirectionSkill>);
export const createArtDirectionSkill = (body: Pick<ArtDirectionSkill, "name" | "description"> & { content?: string }) =>
  api.post("/settings/art-direction-skills", body).then((r) => r.data as Promise<ArtDirectionSkill>);
export interface AssetStyleSkill {
  id: string;
  name: string;
  description: string;
  content: string;
  built_in?: boolean;
}
export const listAssetStyleSkills = () =>
  api.get("/settings/asset-style-skills").then((r) => r.data as Promise<AssetStyleSkill[]>);
export const updateAssetStyleSkill = (skill: AssetStyleSkill) =>
  api.put(`/settings/asset-style-skills/${skill.id}`, skill).then((r) => r.data as Promise<AssetStyleSkill>);
export const createAssetStyleSkill = (body: Pick<AssetStyleSkill, "name" | "description"> & { content?: string }) =>
  api.post("/settings/asset-style-skills", body).then((r) => r.data as Promise<AssetStyleSkill>);
export const deleteAssetStyleSkill = (skillId: string) =>
  api.delete(`/settings/asset-style-skills/${skillId}`).then((r) => r.data as Promise<{ ok: boolean; fallback_id: string }>);
export const getServiceStatus = () =>
  api.get("/settings/status").then((r) => r.data as Promise<{
    llm_ready: boolean;
    minimax_llm_ready: boolean;
    vision_ready: boolean;
    qwen_ready: boolean;
    runninghub_llm_ready: boolean;
    image_ready: boolean;
    voice_ready: boolean;
    ark_video_ready: boolean;
    runninghub_cn_video_ready: boolean;
  }>);

// ── Agent 对话 ──
export const agentChat = (pid: string, message: string) =>
  api.post(`/projects/${pid}/chat`, { message }).then((r) => r.data);
export const getChatHistory = (pid: string) =>
  api.get(`/projects/${pid}/chat/history`).then((r) => r.data);
export const reviewDirectorText = (pid: string, text: string, textType: "director_statement" | "video_prompt") =>
  api.post(`/projects/${pid}/chat/review-text`, { text, text_type: textType }).then((r) => r.data as Promise<{ reply: string }>);
export const reviewProjectText = (pid: string, textType: "director_statement" | "video_prompt") =>
  api.post(`/projects/${pid}/chat/review-project-text`, { text_type: textType }).then((r) => r.data as Promise<{ reply: string }>);

export default api;
