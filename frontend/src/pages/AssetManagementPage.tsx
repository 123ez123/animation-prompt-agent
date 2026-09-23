import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import {
  Typography,
  Card,
  Input,
  InputNumber,
  Button,
  Tag,
  Upload,
  App,
  Dropdown,
  Spin,
  Space,
  Empty,
  Tooltip,
  Modal,
  Popconfirm,
  Divider,
  Select,
  Switch,
  Progress,
  Alert,
  Collapse,
} from "antd";
import { AppstoreOutlined, AudioOutlined, CommentOutlined, DeleteOutlined, DownloadOutlined, EditOutlined, FullscreenOutlined, HistoryOutlined, InboxOutlined, CheckCircleOutlined, CloseCircleOutlined, MoreOutlined, RobotOutlined, ArrowLeftOutlined, ArrowRightOutlined, LoadingOutlined } from "@ant-design/icons";
import type { MenuProps } from "antd";
import {
  getProject,
  getDocument,
  saveDocument,
  listAssets,
  uploadAssetFile,
  uploadAssetImage,
  markAssetNone,
  restoreAssetFromNone,
  selectAssetVersion,
  deleteAssetVersion,
  deleteAssetCard,
  generateAssetVoiceDesignJob,
  generateAssetImageJob,
  rewriteAssetPromptByFeedback,
  rewriteAssetPromptByStyle,
  getJob,
  createStateAsset,
  createAsset,
  batchGenerateAssets,
  downloadFinalAssetVersions,
  getGlobalVisualDirection,
  listAssetStyleSkills,
  selectGlobalVisualSkill,
  type AssetStyleSkill,
} from "../api/client";
import { canvasPreviewUrl, resolveUrl } from "../api/utils";
import PageHeader from "../components/layout/PageHeader";
import ExpandableTextArea from "../components/common/ExpandableTextArea";
import { getApiErrorMessage, showApiErrorModal } from "../utils/apiErrorModal";
import { useProjectTaskStatus } from "../hooks/useProjectTaskStatus";
import { PersistentOperationReceipt, usePersistentOperationReceipt } from "../components/common/PersistentOperationReceipt";
import { isJobTerminal, jobStoppedMessage } from "../utils/jobLifecycle";

const { Dragger } = Upload;

interface AssetItem {
  id: string;
  type: string;
  name: string;
  name_edited?: boolean;
  status?: string;
  path?: string;
  notes?: string;
  original_filename?: string;
  state_variant?: boolean;
  base_asset_id?: string;
  state_name?: string;
  state_changes?: string;
  state_kind?: "appearance" | "transformation" | string;
  scale_mode?: "inherit" | "override" | "unknown" | string;
  scale_evidence?: string;
  scale_confidence?: "low" | "medium" | "high" | string;
  scale_requires_confirmation?: boolean;
  series_id?: string;
  library_asset_id?: string;
  reuse_status?: "new" | "reused" | string;
  reused_from_project_id?: string;
  reused_from_asset_id?: string;
  source_project_id?: string;
  source_episode_id?: string;
  storage?: "local" | "cloud" | string;
  sound_kind?: string;
  voice_scope?: "entity" | "global" | string;
  character_asset_id?: string;
  voice_profile?: string;
  sample_text?: string;
  provider?: string;
  source_app?: string;
  import_method?: string;
  provider_voice_id?: string;
  voice_design_prompt?: string;
  gen_prompt?: string;
  gen_history?: Array<{ path?: string; prompt?: string; created_at?: string }>;
  generation_status?: "generating" | "ready" | "failed" | string;
  generation_error?: string;
  renderJobId?: string;
  generation_started_at?: string;
  prompt_stale_reasons?: string[];
  canonical_height_m?: number | null;
  height_measurement_note?: string;
  height_confirmed?: boolean;
}

const ASSET_TYPE_ORDER: Record<string, number> = {
  character: 0,
  location: 1,
  prop: 2,
  vehicle: 2,
  sound: 3,
};

function sortAssetsForDisplay(items: AssetItem[]): AssetItem[] {
  const originalIndex = new Map(items.map((asset, index) => [asset.id, index]));
  const typeGroups = [...items].sort((left, right) => {
    const typeDelta = (ASSET_TYPE_ORDER[left.type] ?? 4) - (ASSET_TYPE_ORDER[right.type] ?? 4);
    return typeDelta || (originalIndex.get(left.id)! - originalIndex.get(right.id)!);
  });
  const result: AssetItem[] = [];

  for (const typeRank of [0, 1, 2, 3, 4]) {
    const group = typeGroups.filter((asset) => (ASSET_TYPE_ORDER[asset.type] ?? 4) === typeRank);
    if (!group.length) continue;
    const groupIds = new Set(group.map((asset) => asset.id));
    const children = new Map<string, AssetItem[]>();
    for (const asset of group) {
      if (!asset.base_asset_id || !groupIds.has(asset.base_asset_id)) continue;
      const siblings = children.get(asset.base_asset_id) || [];
      siblings.push(asset);
      children.set(asset.base_asset_id, siblings);
    }
    const appended = new Set<string>();
    const appendTree = (asset: AssetItem) => {
      if (appended.has(asset.id)) return;
      appended.add(asset.id);
      result.push(asset);
      for (const child of children.get(asset.id) || []) appendTree(child);
    };
    for (const asset of group) {
      if (!asset.base_asset_id || !groupIds.has(asset.base_asset_id)) appendTree(asset);
    }
    // 防止异常循环引用导致资产从页面消失。
    for (const asset of group) appendTree(asset);
  }
  return result;
}

const TRANSFORMATION_TEXT_RE = /变身|变形|巨大化|巨化|缩小|微缩|迷你|兽形|机甲形态|完全体|终极形态|合体/;

function isTransformationScaleAsset(asset: AssetItem): boolean {
  if (asset.type !== "character" || !asset.base_asset_id) return false;
  if (asset.state_kind === "transformation" || ["override", "unknown"].includes(asset.scale_mode || "")) return true;
  return TRANSFORMATION_TEXT_RE.test(`${asset.name || ""} ${asset.state_name || ""} ${asset.state_changes || ""}`);
}

function effectiveCharacterHeight(asset: AssetItem, items: AssetItem[]): number | null {
  let current: AssetItem | undefined = asset;
  const visited = new Set<string>();
  while (current && !visited.has(current.id)) {
    visited.add(current.id);
    if (current.base_asset_id && current.scale_mode === "unknown") return null;
    if (!(current.base_asset_id && current.scale_mode === "inherit") && current.canonical_height_m != null) {
      return Number(current.canonical_height_m);
    }
    current = current.base_asset_id ? items.find((item) => item.id === current?.base_asset_id) : undefined;
  }
  return null;
}

const TYPE_CONFIG: Record<string, { label: string; color: string; bg: string }> = {
  character: { label: "角色", color: "var(--color-character)", bg: "var(--color-character-soft)" },
  location:  { label: "场景", color: "var(--color-location)", bg: "var(--color-location-soft)" },
  prop:      { label: "道具", color: "var(--color-prop)", bg: "var(--color-prop-soft)" },
  vehicle:   { label: "载具", color: "var(--color-vehicle)", bg: "var(--color-vehicle-soft)" },
  sound:     { label: "声音", color: "var(--color-sound)", bg: "var(--color-sound-soft)" },
};

const SOURCE_LABELS: Record<string, string> = {
  minimax_audio_web: "MiniMax Audio 网页端",
  minimax_web: "MiniMax Audio 网页端",
  minimax_voice_design_api: "MiniMax 音色设计 API",
  minimax_api: "MiniMax 音色设计 API",
  manual: "手动上传",
};

function isAssetGenerating(asset?: AssetItem | null) {
  return !!asset && asset.generation_status === "generating" && !!asset.renderJobId;
}

export default function AssetManagementPage() {
  const { pid } = useParams<{ pid: string }>();
  const navigate = useNavigate();
  const { message, modal } = App.useApp();
  const [project, setProject] = useState<any>(null);
  const [episodeData, setEpisodeData] = useState<any>(null);
  const [docVersion, setDocVersion] = useState(0);
  const [assets, setAssets] = useState<AssetItem[]>([]);
  const [assetStyleSkills, setAssetStyleSkills] = useState<AssetStyleSkill[]>([]);
  const [globalVisual, setGlobalVisual] = useState<any>(null);
  const [assetTypeFilter, setAssetTypeFilter] = useState<string>("all");
  const [assetStateFilter, setAssetStateFilter] = useState<string>("all");
  const [showAssetDetails, setShowAssetDetails] = useState(() => localStorage.getItem("asset-card-show-details") === "true");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [downloadingFinalAssets, setDownloadingFinalAssets] = useState(false);
  const [isDirty, setIsDirty] = useState(false);
  // 保存请求期间仍可能继续输入。用修订号区分“本次已保存的快照”和
  // 请求发出后产生的新编辑，避免旧请求成功时误清除新改动。
  const editRevisionRef = useRef(0);

  const load = useCallback(async () => {
    if (!pid) return;
    setLoading(true);
    try {
      const [proj, doc, asts, styles, visual] = await Promise.all([
        getProject(pid),
        getDocument(pid, "episode"),
        listAssets(pid),
        listAssetStyleSkills(),
        getGlobalVisualDirection(pid),
      ]);
      setProject(proj);
      const epData = doc.data || {};
      setEpisodeData(epData);
      setDocVersion(doc.version || 0);
      setAssets(asts);
      setAssetStyleSkills(styles);
      setGlobalVisual(visual.data || null);
      editRevisionRef.current = 0;
      setIsDirty(false);
    } catch {}
    setLoading(false);
  }, [pid]);

  useEffect(() => { load(); }, [load]);

  const handleNameChange = (aid: string, name: string) => {
    editRevisionRef.current += 1;
    setAssets((prev) =>
      prev.map((a) => (a.id === aid ? { ...a, name, name_edited: true } : a))
    );
    setIsDirty(true);
  };

  const handleUpload = async (aid: string, file: File) => {
    try {
      const asset = assets.find((a) => a.id === aid);
      const res = asset?.type === "sound"
        ? await uploadAssetFile(pid!, aid, file, {
            source: "minimax_audio_web",
            provider: "minimax_web",
            importMethod: "manual_download_upload",
          })
        : await uploadAssetImage(pid!, aid, file);
      setAssets((prev) =>
        prev.map((a) => (a.id === aid ? { ...a, ...res.asset } : a))
      );
      operationReceipt.recordSuccess(`${aid} ${asset?.type === "sound" ? "音频" : "图片"}已上传`, "新文件已经保存为当前资产版本");
      message.success(`${aid} ${asset?.type === "sound" ? "音频" : "图片"}已上传`);
    } catch (e: any) {
      const detail = e?.response?.data?.detail || e.message;
      operationReceipt.recordError(`${aid} 上传失败`, String(detail || "未知错误"));
      message.error(`上传失败: ${detail}`);
    }
  };

  const handleMarkNone = async (aid: string) => {
    try {
      const res = await markAssetNone(pid!, aid);
      setAssets((prev) =>
        prev.map((a) => (a.id === aid ? { ...a, ...res.asset } : a))
      );
      message.success(`${aid} 已标记为无资产`);
    } catch {
      message.error("操作失败");
    }
  };

  const handleRestoreNone = async (aid: string) => {
    try {
      const res = await restoreAssetFromNone(pid!, aid);
      setAssets((prev) => prev.map((a) => (a.id === aid ? { ...a, ...res.asset } : a)));
      message.success(`${aid} 已撤销无资产标记，可以拖入新素材`);
    } catch {
      message.error("撤销无资产标记失败");
    }
  };

  const handleImageDrop = (aid: string, event: React.DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDropTargetId("");
    const file = event.dataTransfer.files?.[0];
    if (file) void handleUpload(aid, file);
  };

  const [genLoading, setGenLoading] = useState<Record<string, boolean>>({});
  const [voiceLoading, setVoiceLoading] = useState<Record<string, boolean>>({});
  const assetJobTimers = useRef<Record<string, ReturnType<typeof setInterval>>>({});
  const completedAssetJobs = useRef<Set<string>>(new Set());
  // 当前批量生成的聚合 job id：逐资产轮询应跳过它（由 pollBatch 的 listAssets 增量刷新）
  const batchJobIdRef = useRef<string>("");
  const [viewAsset, setViewAsset] = useState<AssetItem | null>(null);
  const [previewAsset, setPreviewAsset] = useState<AssetItem | null>(null);
  const [previewList, setPreviewList] = useState<AssetItem[]>([]);
  const [previewPath, setPreviewPath] = useState("");
  const [versionAsset, setVersionAsset] = useState<AssetItem | null>(null);
  const [hoveredImageId, setHoveredImageId] = useState("");
  const [dropTargetId, setDropTargetId] = useState("");
  const [editPrompt, setEditPrompt] = useState("");
  const [rewritingPromptId, setRewritingPromptId] = useState("");
  const [feedbackAsset, setFeedbackAsset] = useState<AssetItem | null>(null);
  const [feedbackText, setFeedbackText] = useState("");
  const [feedbackRewriting, setFeedbackRewriting] = useState(false);
  const [voiceEditAsset, setVoiceEditAsset] = useState<AssetItem | null>(null);
  const [voicePrompt, setVoicePrompt] = useState("");
  const [voicePreviewText, setVoicePreviewText] = useState("");
  const [stateBaseAsset, setStateBaseAsset] = useState<AssetItem | null>(null);
  const [stateName, setStateName] = useState("");
  const [stateChanges, setStateChanges] = useState("");
  const [createOpen, setCreateOpen] = useState(false);
  const [createType, setCreateType] = useState("character");
  const [createName, setCreateName] = useState("");
  const [createNotes, setCreateNotes] = useState("");
  const [createVoiceProfile, setCreateVoiceProfile] = useState("");
  const [createSampleText, setCreateSampleText] = useState("");
  const [createSegmentIds, setCreateSegmentIds] = useState<string[]>([]);
  const [batchGenerating, setBatchGenerating] = useState(false);
  const batchTaskStatus = useProjectTaskStatus(pid, ["asset_batch_generate"]);
  const batchRunning = batchGenerating || batchTaskStatus.isRunning;
  const batchProgressMatch = batchTaskStatus.runningJob?.progress?.match(/(\d+(?:\.\d+)?)\s*\/\s*(\d+(?:\.\d+)?)/);
  const batchProgressPercent = batchProgressMatch
    ? Math.min(100, Math.round((Number(batchProgressMatch[1]) / Number(batchProgressMatch[2])) * 100))
    : 0;
  const hasUnresolvedAssetFailure = assets.some((asset) =>
    asset.generation_status === "failed" || Boolean(asset.generation_error)
  );
  const operationReceipt = usePersistentOperationReceipt(pid, "assets");

  const openEditor = (asset: AssetItem) => {
    setViewAsset(asset);
    setEditPrompt((asset as any).gen_prompt || "");
  };

  const handleAssetPromptChange = (prompt: string) => {
    setEditPrompt(prompt);
    if (!viewAsset) return;
    const updated = { ...viewAsset, gen_prompt: prompt };
    editRevisionRef.current += 1;
    setViewAsset(updated);
    setAssets((prev) => prev.map((asset) => (asset.id === updated.id ? updated : asset)));
    setIsDirty(true);
  };

  const openImagePreview = (asset: AssetItem) => {
    if (!asset.path) return;
    // 全屏查看可左右切换：列表 = 有可用主图的可视资产（声音除外）。
    const list = assets.filter((a) => a.type !== "sound" && a.status === "ready" && !!a.path);
    setPreviewList(list);
    setPreviewAsset(asset);
    setPreviewPath(asset.path);
  };

  const movePreview = useCallback((dir: 1 | -1) => {
    if (previewList.length <= 1 || !previewAsset) return;
    const idx = previewList.findIndex((a) => a.id === previewAsset.id);
    if (idx < 0) return;
    const next = previewList[(idx + dir + previewList.length) % previewList.length];
    setPreviewAsset(next);
    setPreviewPath(next.path || "");
  }, [previewList, previewAsset]);

  useEffect(() => {
    if (!previewAsset || previewList.length <= 1) return;
    const handler = (e: KeyboardEvent) => {
      if (e.key === "ArrowRight") { e.preventDefault(); movePreview(1); }
      else if (e.key === "ArrowLeft") { e.preventDefault(); movePreview(-1); }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [previewAsset, previewList, movePreview]);

  const openVersionManager = (asset: AssetItem) => {
    setVersionAsset(asset);
  };

  const useAssetVersion = async (asset: AssetItem, version: { path?: string; prompt?: string }) => {
    if (!version.path) return;
    try {
      const res = await selectAssetVersion(pid!, asset.id, version.path);
      const updated = { ...asset, ...res.asset } as AssetItem;
      setAssets((prev) => prev.map((item) => (item.id === asset.id ? updated : item)));
      setViewAsset((prev) => (prev?.id === asset.id ? updated : prev));
      setVersionAsset(updated);
      setEditPrompt(updated.gen_prompt || "");
      message.success("已切换并保存为当前版本");
    } catch (e: any) {
      message.error(`切换版本失败: ${e?.response?.data?.detail || e.message}`);
    }
  };

  const handleCharacterScaleChange = (aid: string, patch: Partial<AssetItem>) => {
    editRevisionRef.current += 1;
    setAssets((previous) => previous.map((asset) => asset.id === aid ? { ...asset, ...patch } : asset));
    setIsDirty(true);
  };

  const handleAssetStyleChange = async (skillId: string) => {
    if (!pid) return;
    try {
      const result = await selectGlobalVisualSkill(pid, skillId);
      setGlobalVisual(result.data || null);
      if (result.data?.published_snapshot) {
        message.warning("已保存为待发布风格；重新起草并发布全局视觉定调后，才会替换当前发布版");
      } else {
        message.success("基础风格已更新，后续资产生成会立即使用；定调图片仍需发布后才会传给资产");
      }
    } catch (error: any) {
      message.error(error?.response?.data?.detail || "更新资产基础风格失败");
    }
  };

  const handleRewritePromptByStyle = async () => {
    if (!pid || !viewAsset) return;
    setRewritingPromptId(viewAsset.id);
    try {
      const result = await rewriteAssetPromptByStyle(pid, viewAsset.id);
      handleAssetPromptChange(result.prompt);
      operationReceipt.recordSuccess(`${viewAsset.id} 提示词已按风格改写`, "改写结果已填入编辑框，确认后再生成图片");
      message.success("已按发布的全局视觉定调改写提示词；请确认后再生成图片");
    } catch (error: any) {
      const detail = error?.response?.data?.detail || "按风格改写提示词失败";
      operationReceipt.recordError(`${viewAsset.id} 提示词改写失败`, detail);
      message.error(detail);
    } finally {
      setRewritingPromptId("");
    }
  };

  const openFeedbackRewrite = (asset: AssetItem) => {
    setFeedbackAsset(asset);
    setFeedbackText("");
  };

  const handleRewritePromptByFeedback = async () => {
    if (!pid || !feedbackAsset || !feedbackText.trim()) return;
    setFeedbackRewriting(true);
    try {
      const result = await rewriteAssetPromptByFeedback(
        pid,
        feedbackAsset.id,
        feedbackAsset.gen_prompt || "",
        feedbackText.trim(),
      );
      const updated = { ...feedbackAsset, ...(result.asset || {}), gen_prompt: result.prompt };
      editRevisionRef.current += 1;
      setAssets((prev) => prev.map((asset) => asset.id === updated.id ? updated : asset));
      setViewAsset(updated);
      setEditPrompt(result.prompt);
      setIsDirty(true);
      setFeedbackAsset(null);
      operationReceipt.recordSuccess(`${updated.id} 已按客户意见改写提示词`, "请确认提示词后再生成新版本；旧版本不会被覆盖");
      message.success("提示词已改写，请确认后生成新版本");
    } catch (error: any) {
      const detail = error?.response?.data?.detail || "按客户意见改写提示词失败";
      operationReceipt.recordError(`${feedbackAsset.id} 客户意见改写失败`, detail);
      message.error(detail);
    } finally {
      setFeedbackRewriting(false);
    }
  };

  const handleDeleteAssetVersion = async (asset: AssetItem, path: string) => {
    try {
      const res = await deleteAssetVersion(pid!, asset.id, path);
      const updated = { ...asset, ...res.asset } as AssetItem;
      setAssets((prev) => prev.map((item) => (item.id === asset.id ? updated : item)));
      setVersionAsset(updated);
      setViewAsset((prev) => (prev?.id === asset.id ? updated : prev));
      message.success(updated.path ? "版本已删除，已自动切换到可用版本" : "最后一个版本已删除，资产现在为空");
    } catch (error: any) {
      message.error(error?.response?.data?.detail || "删除版本失败");
    }
  };

  const confirmDeleteAsset = (asset: AssetItem) => {
    const dependents = assets.filter((item) => item.base_asset_id === asset.id);
    modal.confirm({
      title: `删除资产卡片「${asset.id} ${asset.name}」？`,
      content: dependents.length
        ? `该资产还有 ${dependents.length} 个状态变体，删除母体时会一并删除这些变体，并从相关分段和无限画布解除引用。`
        : "删除后会从相关分段和无限画布解除引用。底层文件暂时保留，便于从备份恢复。",
      okText: "确认删除",
      cancelText: "取消",
      okButtonProps: { danger: true },
      async onOk() {
        const result = await deleteAssetCard(pid!, asset.id);
        const removed = new Set(result.deleted_ids || [asset.id]);
        setAssets((prev) => prev.filter((item) => !removed.has(item.id)));
        setVersionAsset((prev) => prev && removed.has(prev.id) ? null : prev);
        setViewAsset((prev) => prev && removed.has(prev.id) ? null : prev);
        message.success(result.deleted_ids?.length > 1 ? `已删除 ${result.deleted_ids.length} 张关联资产卡片` : "资产卡片已删除");
      },
    });
  };

  const stopAssetJobPoll = useCallback((aid: string) => {
    const timer = assetJobTimers.current[aid];
    if (timer) clearInterval(timer);
    delete assetJobTimers.current[aid];
  }, []);

  const mergeAssetState = useCallback((aid: string, patch: Partial<AssetItem>) => {
    setAssets((prev) => prev.map((a) => (a.id === aid ? { ...a, ...patch } : a)));
    setViewAsset((prev) => (prev?.id === aid ? { ...prev, ...patch } : prev));
    setVersionAsset((prev) => (prev?.id === aid ? { ...prev, ...patch } : prev));
  }, []);

  const pollAssetJob = useCallback((aid: string, jobId: string, notifyOnFailure = false) => {
    if (!pid || !jobId || assetJobTimers.current[aid] || completedAssetJobs.current.has(jobId)) return;

    const pollOnce = async () => {
      try {
        const job = await getJob(jobId);
        if (job.status === "success") {
          completedAssetJobs.current.add(jobId);
          stopAssetJobPoll(aid);
          const nextAsset = job.result?.asset;
          if (nextAsset) {
            mergeAssetState(aid, {
              ...nextAsset,
              generation_status: nextAsset.path ? "ready" : "failed",
              generation_error: nextAsset.path ? "" : "任务已完成但没有返回资产文件",
              renderJobId: "",
            });
            if (nextAsset.gen_prompt) setEditPrompt(nextAsset.gen_prompt);
          } else {
            mergeAssetState(aid, { generation_status: "ready", generation_error: "", renderJobId: "" });
            load();
          }
          setGenLoading((prev) => ({ ...prev, [aid]: false }));
          setVoiceLoading((prev) => ({ ...prev, [aid]: false }));
          const assetType = nextAsset?.type || assets.find((a) => a.id === aid)?.type;
          message.success(`${aid} ${assetType === "sound" ? "音色样本" : "AI 概念图"}已生成`);
        } else if (isJobTerminal(job.status)) {
          completedAssetJobs.current.add(jobId);
          stopAssetJobPoll(aid);
          const errorText = jobStoppedMessage(job.status, job.error, "生成失败，请检查 API 配置或余额");
          mergeAssetState(aid, { generation_status: "failed", generation_error: errorText, renderJobId: "" });
          setGenLoading((prev) => ({ ...prev, [aid]: false }));
          setVoiceLoading((prev) => ({ ...prev, [aid]: false }));
          const assetType = assets.find((a) => a.id === aid)?.type;
          if (notifyOnFailure && !showApiErrorModal(errorText, assetType === "sound" ? "voice" : "image", "生成失败")) {
            message.error(errorText);
          }
        }
      } catch {
        // 查询偶发失败不立刻打断任务，下一轮继续查。
      }
    };

    assetJobTimers.current[aid] = setInterval(pollOnce, 3000);
    pollOnce();
  }, [load, mergeAssetState, message, pid, stopAssetJobPoll]);

  useEffect(() => {
    assets.forEach((asset) => {
      if (isAssetGenerating(asset)) {
        const jobId = (asset.renderJobId || "").replace(/^batch:/, "");
        if (completedAssetJobs.current.has(jobId)) return;
        // 批量生成中的资产：后端 renderJobId 是聚合 job，逐资产轮询会重复查同一个聚合 job，
        // 全部完成时触发 N 次 load 整页刷新。这里跳过，交给 pollBatch 的 listAssets 增量刷新。
        if (batchJobIdRef.current && jobId === batchJobIdRef.current) return;
        setGenLoading((prev) => ({ ...prev, [asset.id]: true }));
        if (asset.type === "sound") setVoiceLoading((prev) => ({ ...prev, [asset.id]: true }));
        pollAssetJob(asset.id, asset.renderJobId!);
      }
    });
  }, [assets, pollAssetJob]);

  // 生成任务可能在用户离开页面后继续执行。重新进入页面时，本地只知道聚合 job id，
  // 不能从聚合 job 的结果里获得每张已完成图片，因此在仍有生成中资产时增量同步资产列表。
  // 这样单张图片一完成就立即出现在卡片上，无需等待整批结束或手动刷新网址。
  const hasGeneratingAssets = assets.some((asset) => isAssetGenerating(asset));
  useEffect(() => {
    if (!pid || !hasGeneratingAssets) return;
    let disposed = false;
    let syncing = false;
    const syncAssets = async () => {
      if (syncing) return;
      syncing = true;
      try {
        const latestAssets = await listAssets(pid);
        if (!disposed) {
          setAssets(latestAssets.map((asset: AssetItem) => {
            const jobId = String(asset.renderJobId || "").replace(/^batch:/, "");
            if (!jobId || !completedAssetJobs.current.has(jobId)) return asset;
            return {
              ...asset,
              generation_status: asset.path ? "ready" : "failed",
              generation_error: asset.path ? "" : "任务已完成但没有返回资产文件",
              renderJobId: "",
            };
          }));
        }
      } catch {
        // 短暂网络失败留给下一轮同步，不打断正在进行的生成任务。
      } finally {
        syncing = false;
      }
    };
    const timer = setInterval(syncAssets, 3000);
    void syncAssets();
    return () => {
      disposed = true;
      clearInterval(timer);
    };
  }, [hasGeneratingAssets, pid]);

  useEffect(() => {
    return () => {
      Object.values(assetJobTimers.current).forEach((timer) => clearInterval(timer));
      assetJobTimers.current = {};
    };
  }, []);

  const handleGenerateAsset = async (aid: string, prompt?: string) => {
    const asset = assets.find((a) => a.id === aid);
    // 显式传入的 prompt 优先；否则回退到资产已保存的 gen_prompt，
    // 避免用户手改过的提示词被忽略、又走 LLM 重新生成出一张“没改”的图。
    const effectivePrompt = prompt ?? (asset?.gen_prompt || undefined);
    setGenLoading((prev) => ({ ...prev, [aid]: true }));
    try {
      const res = await generateAssetImageJob(pid!, aid, effectivePrompt);
      if (res.asset) mergeAssetState(aid, res.asset);
      if (res.job_id) {
        pollAssetJob(aid, res.job_id, true);
        message.success(`${aid} 已提交生成，离开页面后进度也会保留`);
      }
    } catch (e: any) {
      const detail = e?.response?.data?.detail || e?.message || "生成失败";
      mergeAssetState(aid, { generation_status: "failed", generation_error: String(detail), renderJobId: "" });
      if (!showApiErrorModal(e, "image", "生成失败")) {
        message.error(typeof detail === "string" ? detail : "生成失败，请重试");
      }
      setGenLoading((prev) => ({ ...prev, [aid]: false }));
    }
  };

  const handleGenerateVoiceDesign = async (asset: AssetItem) => {
    const prompt = (voicePrompt || asset.voice_profile || asset.notes || "").trim();
    const previewText = (voicePreviewText || asset.sample_text || "你好，我在这里。").trim();
    if (!prompt) {
      message.warning("这个音色资产缺少 voice_profile 或 notes，先补一句音色描述");
      return;
    }
    setVoiceLoading((prev) => ({ ...prev, [asset.id]: true }));
    try {
      const res = await generateAssetVoiceDesignJob(pid!, asset.id, {
        prompt,
        preview_text: previewText,
      });
      const runningAsset = {
        ...asset,
        ...res.asset,
        voice_profile: res.asset?.voice_profile || prompt,
        voice_design_prompt: res.asset?.voice_design_prompt || prompt,
        sample_text: res.asset?.sample_text || previewText,
      };
      setAssets((prev) => prev.map((a) => (a.id === asset.id ? { ...a, ...runningAsset } : a)));
      setVoiceEditAsset((prev) => (prev?.id === asset.id ? { ...prev, ...runningAsset } : prev));
      setVoicePrompt((res.asset?.voice_design_prompt || res.asset?.voice_profile || prompt) as string);
      setVoicePreviewText((res.asset?.sample_text || previewText) as string);
      if (res.job_id) {
        pollAssetJob(asset.id, res.job_id, true);
        message.success(`${asset.id} 已提交音色生成，离开页面后进度也会保留`);
      }
    } catch (e: any) {
      if (!showApiErrorModal(e, "voice", "MiniMax 音色生成失败")) {
        message.error(getApiErrorMessage(e) || "MiniMax 音色生成失败");
      }
    } finally {
      if (!isAssetGenerating(asset)) {
        setVoiceLoading((prev) => ({ ...prev, [asset.id]: false }));
      }
    }
  };

  const openVoiceEditor = (asset: AssetItem) => {
    setVoiceEditAsset(asset);
    setVoicePrompt(asset.voice_design_prompt || asset.voice_profile || asset.notes || "");
    setVoicePreviewText(asset.sample_text || "你好，我在这里。");
  };

  const openStateCreator = (asset: AssetItem) => {
    setStateBaseAsset(asset);
    setStateName("");
    setStateChanges("");
  };

  const handleCreateStateAsset = async () => {
    if (!pid || !stateBaseAsset) return;
    try {
      const res = await createStateAsset(pid, stateBaseAsset.id, {
        state_name: stateName,
        state_changes: stateChanges,
      });
      setAssets(res.assets || ((prev: AssetItem[]) => [...prev, res.asset]));
      setStateBaseAsset(null);
      message.success("状态资产已创建，可点击“派生生成”生成图片");
    } catch (e: any) {
      if (!showApiErrorModal(e, "image", "创建状态资产失败")) {
        message.error(getApiErrorMessage(e) || "创建状态资产失败");
      }
    }
  };

  const handleCreateAsset = async () => {
    if (!pid) return;
    if (!createName.trim()) {
      message.warning("请填写资产名称");
      return;
    }
    try {
      const body: any = {
        type: createType,
        name: createName.trim(),
        notes: createNotes.trim(),
        segment_ids: createSegmentIds,
      };
      if (createType === "sound") {
        body.voice_profile = createVoiceProfile.trim();
        body.sample_text = createSampleText.trim();
      }
      const res = await createAsset(pid, body);
      setAssets(res.assets || [...assets, res.asset]);
      setCreateOpen(false);
      setCreateName("");
      setCreateNotes("");
      setCreateVoiceProfile("");
      setCreateSampleText("");
      setCreateSegmentIds([]);
      setCreateType("character");
      message.success(`资产 ${res.asset.id} 已创建`);
    } catch (e: any) {
      if (!showApiErrorModal(e, "image", "创建资产失败")) {
        message.error(getApiErrorMessage(e) || "创建资产失败");
      }
    }
  };

  const handleDownloadFinalAssets = async () => {
    if (!pid) return;
    setDownloadingFinalAssets(true);
    try {
      const archive = await downloadFinalAssetVersions(pid);
      const objectUrl = URL.createObjectURL(archive);
      const link = document.createElement("a");
      link.href = objectUrl;
      link.download = `${project?.name || "资产"}-最终版本.zip`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(objectUrl);
      message.success("已开始下载资产最终版本压缩包");
    } catch (e) {
      message.error(getApiErrorMessage(e) || "资产最终版本下载失败");
    } finally {
      setDownloadingFinalAssets(false);
    }
  };

  const handleBatchGenerate = async () => {
    if (!pid || batchRunning) return;
    setBatchGenerating(true);
    try {
      const res = await batchGenerateAssets(pid);
      void batchTaskStatus.refresh();
      batchJobIdRef.current = res.job_id || "";
      // 本地标记待生成资产为 generating，卡片立即显示毛玻璃动画。
      // 增量刷新由下方 pollBatch 的 listAssets 完成（生成一个显示一个，不触发整页 load）；
      // batchJobIdRef 已记录聚合 job，useEffect 会跳过对这些资产的逐资产轮询。
      if (res.todo?.length) {
        const todoSet = new Set(res.todo);
        setAssets((prev) => prev.map((a) =>
          todoSet.has(a.id) ? { ...a, generation_status: "generating", generation_error: "", renderJobId: res.job_id } : a,
        ));
      }
      message.success(`已提交批量生成，共 ${res.total} 个资产待生成`);
      const pollBatch = setInterval(async () => {
        try {
          const job = await getJob(res.job_id);
          // 实时拉取资产状态，让每个资产生成完立即显示「成功/失败」
          try {
            const asts = await listAssets(pid);
            setAssets(asts);
          } catch {
            // 拉取失败不打断轮询
          }
          if (isJobTerminal(job.status)) {
            clearInterval(pollBatch);
            setBatchGenerating(false);
            void batchTaskStatus.refresh();
            batchJobIdRef.current = "";
            if (job.status === "success") {
              const r = typeof job.result === "string" ? JSON.parse(job.result || "{}") : (job.result || {});
              message.success(
                `批量生成完成：成功 ${r.succeeded?.length || 0}，失败 ${r.failed?.length || 0}，跳过 ${r.skipped?.length || 0}`,
              );
            } else {
              message.error(jobStoppedMessage(job.status, job.error, "批量生成失败"));
            }
            load();
          }
        } catch {
          // 查询偶发失败不打断轮询
        }
      }, 3000);
    } catch (e: any) {
      setBatchGenerating(false);
      batchJobIdRef.current = "";
      if (!showApiErrorModal(e, "image", "批量生成失败")) {
        message.error(getApiErrorMessage(e) || "批量生成失败");
      }
    }
  };

  const handleSave = async (silent = false) => {
    if (!pid || !episodeData) return;
    const savingRevision = editRevisionRef.current;
    setSaving(true);
    const data = { ...episodeData };
    // 资产设定页只更新资产清单；导演阐述已经拆到独立页面，避免在这里误覆盖。
    data.assets = assets.map((a) => ({
      ...a,
      id: a.id,
      type: a.type,
      name: a.name,
      name_edited: a.name_edited || false,
      status: a.status || "",
      path: a.path || "",
      notes: a.notes || "",
      original_filename: a.original_filename || "",
      state_variant: a.state_variant || false,
      base_asset_id: a.base_asset_id || "",
      state_name: a.state_name || "",
      state_changes: a.state_changes || "",
      state_kind: a.state_kind || "",
      scale_mode: a.scale_mode || "",
      scale_evidence: a.scale_evidence || "",
      scale_confidence: a.scale_confidence || "",
      scale_requires_confirmation: Boolean(a.scale_requires_confirmation),
      series_id: a.series_id || data.project?.series_id || data.episode?.series_id || "",
      library_asset_id: a.library_asset_id || "",
      reuse_status: a.reuse_status || "",
      reused_from_project_id: a.reused_from_project_id || "",
      reused_from_asset_id: a.reused_from_asset_id || "",
      source_project_id: a.source_project_id || "",
      source_episode_id: a.source_episode_id || "",
      storage: a.storage || "local",
      sound_kind: a.sound_kind || "",
      voice_scope: a.voice_scope || "",
      character_asset_id: a.character_asset_id || "",
      voice_profile: a.voice_profile || "",
      sample_text: a.sample_text || "",
      provider: a.provider || "",
      source_app: a.source_app || "",
      import_method: a.import_method || "",
      provider_voice_id: a.provider_voice_id || "",
      voice_design_prompt: a.voice_design_prompt || "",
      gen_prompt: a.gen_prompt || "",
      gen_history: a.gen_history || [],
      generation_status: a.generation_status || "",
      generation_error: a.generation_error || "",
      renderJobId: a.renderJobId || "",
      generation_started_at: a.generation_started_at || "",
      canonical_height_m: a.canonical_height_m ?? null,
      height_measurement_note: a.height_measurement_note || "标准站立高度",
      height_confirmed: Boolean(a.height_confirmed && a.canonical_height_m),
    }));
    setEpisodeData(data);

    try {
      const res = await saveDocument(pid, "episode", data, docVersion);
      setDocVersion(res.version);
      if (editRevisionRef.current === savingRevision) {
        setIsDirty(false);
      }
      if (!silent) {
        operationReceipt.recordSuccess("资产设定已保存", "名称、说明和提示词修改已经写入项目");
        message.success("已保存");
      }
    } catch (e: any) {
      if (e?.response?.status === 409) message.warning("数据已被他人修改，请刷新");
      else {
        operationReceipt.recordError("资产设定保存失败", e?.response?.data?.detail || "未知错误");
        message.error("保存失败");
      }
    }
    setSaving(false);
  };

  // 静默防抖保存：仅把当前编辑数据提交到后端，不刷新或重新加载页面。
  useEffect(() => {
    if (!isDirty || saving || !episodeData) return;
    const timer = window.setTimeout(() => void handleSave(true), 800);
    return () => window.clearTimeout(timer);
  }, [isDirty, saving, episodeData, assets, docVersion, pid]);

  if (loading) return <Spin size="large" style={{ display: "block", margin: "100px auto" }} />;

  const segments = episodeData?.segments || [];
  const readyCount = assets.filter((a) => a.status === "ready").length;
  const noneCount = assets.filter((a) => a.status === "none").length;
  const reusedCount = assets.filter((a) => a.reuse_status === "reused" || a.reused_from_project_id).length;
  const publishedVisual = globalVisual?.published_snapshot;
  // 发布快照控制已确认的视觉圣经和参考图；首次发布前仅继承草稿选中的
  // 基础媒介 Skill，避免真人项目静默回退到旧少儿三维默认值。
  const selectedAssetStyleId = publishedVisual?.visual_skill_id || globalVisual?.visual_skill_id || episodeData?.asset_style_skill_id || "cinematic-stylized-3d";
  const inheritedStyleName = assetStyleSkills.find((skill) => skill.id === selectedAssetStyleId)?.name || selectedAssetStyleId;
  const draftAssetStyleId = globalVisual?.visual_skill_id || selectedAssetStyleId;
  const characterScaleAssets = assets.filter((asset) =>
    asset.type === "character" && (!asset.base_asset_id || isTransformationScaleAsset(asset))
  );
  const draftAssetStyleName = assetStyleSkills.find((skill) => skill.id === draftAssetStyleId)?.name || draftAssetStyleId;
  const hasPendingAssetStyleChange = Boolean(publishedVisual && draftAssetStyleId !== selectedAssetStyleId);
  const displayAssets = sortAssetsForDisplay(assets).filter((asset) => {
    if (assetTypeFilter !== "all" && asset.type !== assetTypeFilter) return false;
    if (assetStateFilter === "ready") return asset.status === "ready";
    if (assetStateFilter === "pending") return asset.status !== "ready" && asset.status !== "none";
    if (assetStateFilter === "variant") return Boolean(asset.state_variant || asset.base_asset_id);
    return true;
  });

  // ── Asset grid tab ──
  const assetGrid = (
    <div className="responsive-grid" style={{
      display: "grid",
      gridTemplateColumns: "repeat(auto-fill, minmax(270px, 1fr))",
      gap: 16,
    }}>
      {displayAssets.map((asset) => {
        const cfg = TYPE_CONFIG[asset.type] || { label: asset.type, color: "var(--text-muted)", bg: "transparent" };
        const isStateAsset = !!(asset.state_variant || asset.base_asset_id);
        const baseAsset = assets.find((a) => a.id === asset.base_asset_id);
        const effectiveHeightM = effectiveCharacterHeight(asset, assets);
        const isReusedAsset = asset.reuse_status === "reused" || !!asset.reused_from_project_id;
	        const isReady = asset.status === "ready" && !!asset.path;
	        const isSoundAsset = asset.type === "sound";
	        const isGenerating = isAssetGenerating(asset) || !!genLoading[asset.id] || !!voiceLoading[asset.id];
	        const linkedVoiceSubject = assets.find((a) => a.id === asset.character_asset_id);
	        const voiceBindingLabel = asset.voice_scope === "global"
	          ? "全局画外音 / 系统音色"
	          : `绑定发声主体 ${asset.character_asset_id || "未绑定"}${linkedVoiceSubject?.name ? ` · ${linkedVoiceSubject.name}` : ""}`;
        const moreItems: MenuProps["items"] = [
          ...(isSoundAsset ? [{
            key: "minimax",
            icon: <DownloadOutlined />,
            label: "去 MiniMax 设计",
            onClick: () => window.open("https://www.minimaxi.com/audio/voice-design", "_blank", "noopener,noreferrer"),
          }] : []),
          ...(!isSoundAsset ? [{
            key: "state",
            icon: <AppstoreOutlined />,
            label: isStateAsset ? "新增累积状态" : "新增状态",
            onClick: () => openStateCreator(asset),
          }] : []),
          ...(!isSoundAsset ? [{
            key: "feedback",
            icon: <CommentOutlined />,
            label: "按客户意见迭代",
            disabled: isGenerating,
            onClick: () => openFeedbackRewrite(asset),
          }] : []),
          {
            key: "none",
            icon: <CloseCircleOutlined />,
            danger: asset.status !== "ready",
            label: asset.status === "none" ? "撤销无资产标记" : "标记无资产",
            onClick: () => asset.status === "none" ? handleRestoreNone(asset.id) : handleMarkNone(asset.id),
          },
        ];
        return (
        <Card
          key={asset.id}
          size="small"
          className={`asset-card card-lift card-accent ${asset.type} ${showAssetDetails ? "asset-details-visible" : "asset-details-hidden"}`}
          title={
            <Space size={6}>
              <span className="status-dot" style={{
                background: cfg.color,
                boxShadow: `0 0 6px ${cfg.color}44`,
                width: 8, height: 8,
              }} />
              <Typography.Text strong style={{ fontSize: 13 }}>{asset.id}</Typography.Text>
              <Tag style={{ fontSize: 10, color: cfg.color, background: cfg.bg, border: "none", margin: 0 }}>
                {cfg.label}
              </Tag>
              {isStateAsset && (
                <Tag color="gold" style={{ fontSize: 10, margin: 0 }}>
                  状态
                </Tag>
              )}
              {isReusedAsset && (
                <Tag color="cyan" style={{ fontSize: 10, margin: 0 }}>
                  已复用
                </Tag>
              )}
            </Space>
          }
          extra={
            <Tooltip title="删除资产卡片">
              <Button danger type="text" size="small" icon={<DeleteOutlined />} disabled={isGenerating} onClick={() => confirmDeleteAsset(asset)} />
            </Tooltip>
          }
          style={{
            border: "1px solid var(--border-default)",
            background: "var(--bg-card)",
            display: "flex",
            flexDirection: "column",
          }}
          styles={{ body: { flex: 1, display: "flex", flexDirection: "column", padding: "12px 14px" } }}
        >
          <Input
            value={asset.name}
            onChange={(e) => handleNameChange(asset.id, e.target.value)}
            placeholder="资产名称"
            size="small"
            style={{ marginBottom: 8 }}
          />
          {asset.type === "character" && (effectiveHeightM != null || isTransformationScaleAsset(asset)) && (
            <Tag color={asset.scale_mode === "unknown" || asset.scale_requires_confirmation ? "gold" : asset.scale_mode === "override" ? "purple" : "blue"} style={{ width: "fit-content", marginBottom: 8 }}>
              {asset.scale_mode === "unknown"
                ? "变身体量待确认"
                : asset.scale_requires_confirmation
                  ? `AI预填高度 ${effectiveHeightM == null ? "待填写" : `${Number(effectiveHeightM).toFixed(3).replace(/0+$/, "").replace(/\.$/, "")}m`} · 待确认`
                : effectiveHeightM == null
                  ? "独立高度待填写"
                  : `${isStateAsset ? (asset.scale_mode === "override" ? "独立高度" : "继承高度") : "标准站立高度"} ${Number(effectiveHeightM).toFixed(3).replace(/0+$/, "").replace(/\.$/, "")}m`}
            </Tag>
          )}
          {showAssetDetails ? (
            <Typography.Paragraph
              style={{ color: "var(--text-muted)", marginBottom: 8, fontSize: 11 }}
              ellipsis={{ rows: 3 }}
            >
              {isStateAsset ? (
                <>
                  <span>基于 {asset.base_asset_id}{baseAsset?.name ? ` · ${baseAsset.name}` : ""}</span>
                  <br />
                  <span>{asset.state_changes || asset.notes || "暂无状态变化说明"}</span>
                </>
              ) : isSoundAsset ? (
                <>
                  <span>{voiceBindingLabel}</span>
                  <br />
                  <span>{asset.voice_profile || asset.notes || "暂无音色描述"}</span>
                  {asset.sample_text && <><br /><span>试音句：{asset.sample_text}</span></>}
                  {(asset.source_app || asset.provider) && <><br /><span>来源：{SOURCE_LABELS[asset.source_app || asset.provider || ""] || asset.source_app || asset.provider}</span></>}
                  {asset.provider_voice_id && <><br /><span>voice_id：{asset.provider_voice_id}</span></>}
                </>
              ) : (
                <>
                  {isReusedAsset && <><span>复用来源 {asset.source_episode_id || "历史集"}{asset.reused_from_project_id ? ` · ${asset.reused_from_project_id}` : ""}</span><br /></>}
                  <span>{asset.notes || "暂无备注"}</span>
                </>
              )}
            </Typography.Paragraph>
          ) : (isStateAsset || isSoundAsset) ? (
            <Typography.Text
              className="asset-card-essential"
              ellipsis={{ tooltip: isStateAsset
                ? `状态资产 · 基于 ${asset.base_asset_id || "未指定"}${baseAsset?.name ? ` · ${baseAsset.name}` : ""}`
                : voiceBindingLabel }}
            >
              {isStateAsset
                ? `状态资产 · 基于 ${asset.base_asset_id || "未指定"}${baseAsset?.name ? ` · ${baseAsset.name}` : ""}`
                : voiceBindingLabel}
            </Typography.Text>
          ) : null}

          {/* Image / upload area */}
          <div style={{
            flex: 1,
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            marginBottom: 8,
	            minHeight: 130,
	            borderRadius: "var(--radius-sm)",
	            overflow: "hidden",
	            position: "relative",
	          }}>
            {(asset.status === "ready" && asset.path && isSoundAsset) ? (
              <div style={{
                width: "100%",
                padding: "14px 12px",
                background: "var(--bg-input)",
                borderRadius: "var(--radius-sm)",
                border: "1px solid var(--border-default)",
                textAlign: "center",
              }}>
                <AudioOutlined style={{ color: cfg.color, fontSize: 26, marginBottom: 8 }} />
                <audio controls src={resolveUrl(asset.path, pid!)} style={{ width: "100%" }} />
                <Tag color="green" style={{ marginTop: 8 }}>音频已上传</Tag>
              </div>
            ) : (asset.status === "ready" && asset.path) ? (
              <div
                style={{ textAlign: "center", width: "100%", position: "relative" }}
                onMouseEnter={() => setHoveredImageId(asset.id)}
                onMouseLeave={() => setHoveredImageId("")}
                onDragOver={(event) => { event.preventDefault(); setDropTargetId(asset.id); }}
                onDragLeave={() => setDropTargetId("")}
                onDrop={(event) => handleImageDrop(asset.id, event)}
              >
                <img
                  src={canvasPreviewUrl(resolveUrl(asset.path, pid!), 512)}
                  alt={asset.name}
                  role="button"
                  tabIndex={0}
                  aria-label={`查看 ${asset.name} 原图`}
                  style={{
                    width: "100%",
                    maxHeight: 150,
                    borderRadius: "var(--radius-sm)",
                    objectFit: "contain",
                    background: "#0b0d10",
                    transition: "transform var(--transition-fast)",
                    cursor: "pointer",
                  }}
                  onClick={(e) => { e.stopPropagation(); openImagePreview(asset); }}
                  onKeyDown={(e) => {
                    if (e.key !== "Enter" && e.key !== " ") return;
                    e.preventDefault();
                    e.stopPropagation();
                    openImagePreview(asset);
                  }}
                  onMouseEnter={(e) => { e.currentTarget.style.transform = "scale(1.03)"; }}
                  onMouseLeave={(e) => { e.currentTarget.style.transform = "scale(1)"; }}
                  onError={(e) => {
                    e.currentTarget.style.display = "none";
                    const ph = e.currentTarget.parentElement?.querySelector(".img-fallback") as HTMLElement;
                    if (ph) ph.style.display = "block";
                  }}
                />
                <div
                  style={{
                    position: "absolute",
                    top: 6,
                    left: 6,
                    zIndex: 3,
                    padding: "3px 7px",
                    borderRadius: 6,
                    background: "rgba(0,0,0,0.62)",
                    color: "#fff",
                    fontSize: 11,
                    fontVariantNumeric: "tabular-nums",
                    opacity: hoveredImageId === asset.id ? 1 : 0,
                    pointerEvents: "none",
                    transition: "opacity 140ms ease",
                    backdropFilter: "blur(4px)",
                  }}
                >
                  缩略图 · 点击查看原图
                </div>
                <Space size={6} style={{ position: "absolute", top: 6, right: 6, zIndex: 2 }}>
                  <Tooltip title="查看版本">
                    <Button
                      size="small"
                      type="text"
                      icon={<HistoryOutlined />}
                      aria-label={`查看 ${asset.name} 的历史版本`}
                      onClick={(e) => { e.stopPropagation(); openVersionManager(asset); }}
                      style={{
                        width: 28, height: 28, borderRadius: 6,
                        background: "rgba(0,0,0,0.55)", color: "#fff",
                        backdropFilter: "blur(4px)",
                      }}
                    />
                  </Tooltip>
                  <Tooltip title="编辑资产提示词">
                    <Button
                      size="small"
                      type="text"
                      icon={<EditOutlined />}
                      aria-label={`编辑 ${asset.name} 的提示词`}
                      onClick={(e) => { e.stopPropagation(); openEditor(asset); }}
                      style={{
                        width: 28, height: 28, borderRadius: 6,
                        background: "rgba(0,0,0,0.55)", color: "#fff",
                        backdropFilter: "blur(4px)",
                      }}
                    />
                  </Tooltip>
                  <Tooltip title="全屏查看图片">
                    <Button
                      size="small"
                      type="text"
                      icon={<FullscreenOutlined />}
                      aria-label={`查看 ${asset.name} 原图`}
                      onClick={(e) => { e.stopPropagation(); openImagePreview(asset); }}
                      style={{
                        width: 28, height: 28, borderRadius: 6,
                        background: "rgba(0,0,0,0.55)", color: "#fff",
                        backdropFilter: "blur(4px)",
                      }}
                    />
                  </Tooltip>
                </Space>
                <div className="img-fallback" style={{ display: "none", padding: "8px 4px" }}>
                  <Tag color="warning" style={{ fontSize: 10 }}>图片加载失败</Tag>
                </div>
                <Tag color="green" style={{ marginTop: 4 }}>已上传</Tag>
                {dropTargetId === asset.id && (
                  <div style={{ position: "absolute", inset: 0, zIndex: 4, display: "flex", alignItems: "center", justifyContent: "center", background: "rgba(5, 11, 20, 0.76)", color: "#fff", fontSize: 13, fontWeight: 600, border: "1px dashed var(--color-primary)", borderRadius: "var(--radius-sm)", pointerEvents: "none" }}>
                    松开以替换为新版本
                  </div>
                )}
              </div>
            ) : asset.status === "none" ? (
              <div style={{
                textAlign: "center",
                padding: "20px 16px",
                background: "var(--bg-input)",
                borderRadius: "var(--radius-sm)",
                width: "100%",
                border: "1px dashed var(--border-default)",
              }}>
                <CloseCircleOutlined style={{ fontSize: 24, color: "var(--text-muted)" }} />
                <div style={{ color: "var(--text-muted)", fontSize: 12, marginTop: 6 }}>已确认无资产</div>
                <Button size="small" style={{ marginTop: 10 }} onClick={() => handleRestoreNone(asset.id)}>撤销标记并导入素材</Button>
              </div>
            ) : (
              <div style={{ width: "100%", textAlign: "center" }}>
                <Dragger
                  accept={isSoundAsset ? "audio/mpeg,audio/wav,audio/mp4,audio/aac,audio/ogg,audio/flac" : "image/png,image/jpeg,image/webp"}
                  showUploadList={false}
                  customRequest={({ file }) => handleUpload(asset.id, file as File)}
                  style={{ width: "100%", background: "transparent" }}
                >
                  <p className="ant-upload-drag-icon" style={{ marginBottom: 4 }}>
                    {isSoundAsset ? (
                      <AudioOutlined style={{ color: "var(--color-primary)", fontSize: 28 }} />
                    ) : (
                      <InboxOutlined style={{ color: "var(--color-primary)", fontSize: 28 }} />
                    )}
                  </p>
                  <p style={{ color: "var(--text-secondary)", fontSize: 11, margin: 0 }}>
                    {isSoundAsset ? "导入 MiniMax 下载的音色样本" : "拖入图片或点击上传"}
                  </p>
	                </Dragger>
	              </div>
	            )}
	            {isGenerating && (
	              <div
	                style={{
	                  position: "absolute",
	                  inset: 0,
	                  zIndex: 8,
	                  display: "flex",
	                  flexDirection: "column",
	                  alignItems: "center",
	                  justifyContent: "center",
	                  gap: 8,
	                  padding: 14,
	                  textAlign: "center",
	                  color: "var(--text-primary)",
	                  background: "rgba(255, 255, 255, 0.16)",
	                  backdropFilter: "blur(12px) saturate(135%)",
	                  WebkitBackdropFilter: "blur(12px) saturate(135%)",
	                  border: "1px solid rgba(255,255,255,0.24)",
	                }}
	              >
	                <Spin size="small" />
	                <Typography.Text strong style={{ fontSize: 12, color: "var(--text-primary)" }}>
	                  {isSoundAsset ? "音色样本生成中" : "资产图片生成中"}
	                </Typography.Text>
	                <Typography.Text style={{ fontSize: 11, color: "var(--text-secondary)" }}>
	                  可离开页面，回来后状态会继续保留
	                </Typography.Text>
	              </div>
	            )}
	          </div>

          {/* 卡片底部只放主操作，低频操作放进“更多”，减少按钮噪音。 */}
          <Space.Compact block className="compact-actions" style={{ marginTop: "auto" }}>
            {isSoundAsset && (
              <Tooltip title="编辑音色提示词和试听文本，再调用 MiniMax API 覆盖当前声音资产">
                <Button
                  size="small"
                  type="primary"
                  icon={<AudioOutlined />}
                  loading={isGenerating}
                  disabled={isGenerating}
                  onClick={() => openVoiceEditor(asset)}
                  className="asset-card-primary-action"
                >
                  {isGenerating ? "生成中…" : "编辑音色"}
                </Button>
              </Tooltip>
            )}
            {!isSoundAsset && (
              <Tooltip title={isReady ? "已有可用资产，会自动跳过普通生成；只有需要更新时才点这里重生成" : isStateAsset ? "AI 会读取主资产图，用图生图派生当前状态" : "AI 根据资产名称和描述自动生成概念设计图"}>
                <Button
                  size="small"
                  type={isReady ? "default" : "primary"}
		                  icon={<RobotOutlined />}
		                  loading={isGenerating}
		                  disabled={isGenerating}
		                  onClick={() => handleGenerateAsset(asset.id)}
                  className="asset-card-primary-action"
		                >
		                  {isGenerating ? "生成中…" : isReady ? "重新生成" : isStateAsset ? "派生生成" : "AI 生成"}
		                </Button>
              </Tooltip>
            )}
            <Dropdown menu={{ items: moreItems }} trigger={["click"]}>
              <Button size="small" icon={<MoreOutlined />} aria-label={`${asset.name} 更多操作`} />
            </Dropdown>
          </Space.Compact>
        </Card>
      );})}
        <Card
          hoverable
          onClick={() => setCreateOpen(true)}
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            minHeight: 260,
            border: "2px dashed var(--border-default)",
            background: "transparent",
            cursor: "pointer",
          }}
        >
          <div style={{ textAlign: "center", width: "100%" }}>
            <div style={{ color: "var(--color-primary)", fontSize: 40, lineHeight: 1 }}>＋</div>
            <div style={{ color: "#93a0b2", marginTop: 12, fontSize: 14 }}>新建资产</div>
          </div>
        </Card>
    </div>
  );

  return (
    <div className="page-enter workspace-page">
      <PageHeader
        icon={<AppstoreOutlined />}
        title={project?.name + " · 资产设定"}
        subtitle={`资产清单 · ${assets.length} 项资产，${readyCount} 已就绪，${reusedCount} 已复用，${noneCount} 已确认无资产`}
        breadcrumb={[{ label: "项目列表", path: "/" }, { label: project?.name }]}
        extra={
          <Space>
            <Tooltip title={publishedVisual ? "当前生成读取已发布版本；这里修改后会成为待发布风格" : "首次发布前只继承基础风格，不会读取尚未确认的定调图和视觉圣经"}>
              <Space size={6} wrap>
                <Tag color="purple">{publishedVisual ? `继承全局定调 v${publishedVisual.revision}` : "基础风格"}</Tag>
                <Typography.Text type="secondary">当前生效风格：</Typography.Text>
                <Typography.Text strong>{inheritedStyleName}</Typography.Text>
                {hasPendingAssetStyleChange && <><Tag color="gold">待发布风格</Tag><Typography.Text>{draftAssetStyleName}</Typography.Text></>}
                <Select
                  aria-label="修改资产基础风格"
                  value={draftAssetStyleId}
                  onChange={(value) => void handleAssetStyleChange(value)}
                  style={{ width: 210 }}
                  options={assetStyleSkills.map((skill) => ({ value: skill.id, label: skill.name }))}
                />
              </Space>
            </Tooltip>
            <Button icon={<DownloadOutlined />} onClick={handleDownloadFinalAssets} loading={downloadingFinalAssets}>
              下载最终版本
            </Button>
            <Button icon={<RobotOutlined />} onClick={handleBatchGenerate} loading={batchRunning} disabled={batchRunning}>
              {batchRunning ? "批量生成中…" : "批量生成"}
            </Button>
            <Button type="primary" icon={<CheckCircleOutlined />} onClick={() => handleSave()} loading={saving}>
              {saving ? "保存中…" : isDirty ? "立即保存 *" : "已保存"}
            </Button>
          </Space>
        }
      />

      {hasPendingAssetStyleChange && <Alert
        type="warning"
        showIcon
        style={{ marginBottom: 16 }}
        message={`待发布风格：${draftAssetStyleName}`}
        description={`当前生效风格仍为“${inheritedStyleName}”。请回到全局视觉定调重新起草并发布后才会应用到资产；现有图片不会被自动覆盖。`}
        action={<Button size="small" onClick={() => navigate(`/projects/${pid}/global-visual-direction`)}>返回全局视觉定调</Button>}
      />}

      <PersistentOperationReceipt receipt={operationReceipt.receipt} onClose={operationReceipt.clear} />

      {characterScaleAssets.length > 0 && (
        <Collapse
          size="small"
          style={{ marginBottom: 16 }}
          items={[{
            key: "character-scale",
            label: <Space><span>角色体量设定</span><Tag color="blue">项目全局</Tag></Space>,
            extra: <Typography.Text type="secondary">单位：米（m）</Typography.Text>,
            children: <>
              <Typography.Paragraph type="secondary" style={{ marginBottom: 12 }}>
                系统只展示主角色和剧本识别出的变身/巨大化/缩小等形态。湿身、受伤、换装等普通状态继续继承主角色；变身体量没有剧本证据时会标记“待确认”，不会擅自猜测。
              </Typography.Paragraph>
              <div style={{ display: "grid", gap: 10 }}>
                {characterScaleAssets.map((asset) => {
                  const isTransformation = isTransformationScaleAsset(asset);
                  const mode = isTransformation ? (asset.scale_mode || "unknown") : "override";
                  const parentAsset = assets.find((item) => item.id === asset.base_asset_id);
                  const inheritedHeight = parentAsset ? effectiveCharacterHeight(parentAsset, assets) : null;
                  const shownHeight = mode === "inherit" ? inheritedHeight : (asset.canonical_height_m ?? null);
                  return (
                  <div key={asset.id} className="character-scale-row">
                    <div style={{ minWidth: 0 }}>
                      <Space size={6} wrap>
                        <Typography.Text strong ellipsis title={asset.name}>{asset.name}</Typography.Text>
                        {isTransformation && <Tag color={mode === "unknown" || asset.scale_requires_confirmation ? "gold" : mode === "override" ? "purple" : "blue"}>
                          {mode === "unknown" ? "体量待确认" : asset.scale_requires_confirmation ? "AI预填·待确认" : mode === "override" ? "独立体量" : "继承体量"}
                        </Tag>}
                        {isTransformation && mode === "override" && shownHeight != null && asset.scale_requires_confirmation && (
                          <Button
                            size="small"
                            type="link"
                            style={{ paddingInline: 2, height: 22 }}
                            onClick={() => handleCharacterScaleChange(asset.id, { height_confirmed: true, scale_requires_confirmation: false })}
                          >确认 {Number(shownHeight).toFixed(3).replace(/0+$/, "").replace(/\.$/, "")}m</Button>
                        )}
                      </Space>
                      <div><Typography.Text type="secondary" style={{ fontSize: 11 }}>{asset.id}</Typography.Text></div>
                      {isTransformation && asset.scale_evidence && (
                        <Typography.Text type="secondary" ellipsis={{ tooltip: asset.scale_evidence }} style={{ display: "block", fontSize: 11 }}>
                          剧本依据：{asset.scale_evidence}
                        </Typography.Text>
                      )}
                    </div>
                    {isTransformation ? (
                      <Select
                        aria-label={`${asset.name} 体量模式`}
                        size="small"
                        value={mode}
                        onChange={(value) => handleCharacterScaleChange(asset.id, {
                          state_kind: "transformation",
                          scale_mode: value,
                          canonical_height_m: value === "inherit" || value === "unknown" ? null : asset.canonical_height_m,
                          height_confirmed: value === "inherit" || (value === "override" && asset.canonical_height_m != null),
                          scale_requires_confirmation: value === "unknown" || (value === "override" && asset.canonical_height_m == null),
                        })}
                        options={[
                          { value: "unknown", label: "待确认" },
                          { value: "inherit", label: "与变身前相同" },
                          { value: "override", label: "独立尺寸" },
                        ]}
                      />
                    ) : <Tag color="blue" style={{ width: "fit-content" }}>基础形态</Tag>}
                    <Select
                      aria-label={`${asset.name} 高度测量口径`}
                      size="small"
                      value={asset.height_measurement_note || "标准站立高度"}
                      onChange={(value) => handleCharacterScaleChange(asset.id, { height_measurement_note: value })}
                      options={[
                        { value: "标准站立高度", label: "标准站立高度" },
                        { value: "足底至头顶（不含耳朵）", label: "不含耳朵/饰件" },
                        { value: "机体标准站立高度", label: "机体站立高度" },
                      ]}
                    />
                    <InputNumber
                      aria-label={`${asset.name} 标准站立高度`}
                      value={shownHeight}
                      disabled={mode === "inherit"}
                      min={0.001}
                      max={10000}
                      precision={3}
                      step={0.01}
                      placeholder={mode === "unknown" ? "待确认" : "未设置"}
                      addonAfter="m"
                      onChange={(value) => handleCharacterScaleChange(asset.id, {
                        canonical_height_m: value == null ? null : Number(value),
                        height_measurement_note: asset.height_measurement_note || (isTransformation ? "机体标准站立高度" : "标准站立高度"),
                        height_confirmed: value != null,
                        state_kind: isTransformation ? "transformation" : asset.state_kind,
                        scale_mode: isTransformation && value != null ? "override" : mode,
                        scale_requires_confirmation: isTransformation && value == null,
                      })}
                      style={{ width: "100%" }}
                    />
                  </div>
                )})}
              </div>
            </>,
          }]}
        />
      )}

      {batchRunning && (
        <div className="status-banner running" style={{ marginBottom: 16 }}>
          <LoadingOutlined />
          <div style={{ flex: 1 }}>
            <strong>资产批量生成正在进行</strong>
            <span> · {batchTaskStatus.runningJob?.progress || "离开此页面后仍会继续，返回时会自动恢复进度"}</span>
            <Progress percent={batchProgressPercent} status="active" strokeColor="var(--color-primary)" style={{ marginTop: 6 }} />
          </div>
        </div>
      )}

      {!batchRunning && batchTaskStatus.latestJob?.status === "unknown" && (
        <div className="status-banner failed" style={{ marginBottom: 16 }}>
          <CloseCircleOutlined />
          <span>最近一次资产批量生成已中断；未完成资产没有生成，也没有自动重新提交。</span>
        </div>
      )}

      {!batchRunning && batchTaskStatus.latestJob?.status === "success" && (
        <div className="status-banner success" style={{ marginBottom: 16 }}>
          <CheckCircleOutlined />
          <span>最近一次资产批量生成已完成；结果已同步到各资产卡片。</span>
        </div>
      )}

      {!batchRunning && batchTaskStatus.latestJob?.status === "failed" && hasUnresolvedAssetFailure && (
        <div className="status-banner failed" style={{ marginBottom: 16 }}>
          <span>最近一次资产批量生成失败：{batchTaskStatus.latestJob.error || "未知错误"}</span>
        </div>
      )}

      {assets.length > 0 && <Space wrap style={{ marginBottom: 16 }}>
        <Typography.Text type="secondary">快速筛选</Typography.Text>
        <Select value={assetTypeFilter} onChange={setAssetTypeFilter} style={{ width: 120 }} options={[
          { value: "all", label: "全部类型" },
          ...Object.entries(TYPE_CONFIG).map(([value, item]) => ({ value, label: item.label })),
        ]} />
        <Select value={assetStateFilter} onChange={setAssetStateFilter} style={{ width: 130 }} options={[
          { value: "all", label: "全部状态" }, { value: "ready", label: "已就绪" },
          { value: "pending", label: "待生成 / 生成中" }, { value: "variant", label: "仅看变体" },
        ]} />
        <Typography.Text type="secondary">显示 {displayAssets.length} 项</Typography.Text>
        <Divider type="vertical" style={{ marginInline: 2 }} />
        <Space size={7}>
          <Switch
            size="small"
            checked={showAssetDetails}
            onChange={(checked) => {
              setShowAssetDetails(checked);
              localStorage.setItem("asset-card-show-details", String(checked));
            }}
          />
          <Typography.Text type="secondary">显示详情</Typography.Text>
        </Space>
      </Space>}

      {assets.length === 0
        ? <Empty description="暂无资产，请先完成剧本分析" style={{ marginTop: 40 }} />
        : displayAssets.length ? assetGrid : <Empty description="没有符合筛选条件的资产" style={{ marginTop: 40 }} />}

      <Modal
        title={feedbackAsset ? `按客户意见迭代 · ${feedbackAsset.id}` : "按客户意见迭代"}
        open={!!feedbackAsset}
        onCancel={() => !feedbackRewriting && setFeedbackAsset(null)}
        onOk={() => void handleRewritePromptByFeedback()}
        okText="AI 改提示词"
        confirmLoading={feedbackRewriting}
        okButtonProps={{ disabled: !feedbackText.trim() }}
        cancelButtonProps={{ disabled: feedbackRewriting }}
        destroyOnClose
      >
        <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
          仅改写当前资产提示词；不会生成图片或覆盖旧版本。改写后请在编辑器确认，再生成新版本。
        </Typography.Paragraph>
        <Input.TextArea
          value={feedbackText}
          onChange={(event) => setFeedbackText(event.target.value)}
          rows={4}
          maxLength={1000}
          showCount
          placeholder="例如：脸更圆一些，衣服改成粗纹棉布；保留当前三视图和配色。"
          autoFocus
        />
      </Modal>

      {/* ── 资产编辑器 Modal ── */}
      <Modal
        className="asset-editor-modal"
        title={viewAsset ? `${viewAsset.id} ${viewAsset.name}` : ""}
        open={!!viewAsset}
        onCancel={() => {
          setViewAsset(null);
        }}
        width="min(1320px, 94vw)"
        footer={null}
        destroyOnClose
        styles={{ body: { padding: "18px 24px" } }}
      >
        {viewAsset && (
          <div className="asset-editor-layout">
            {/* 左侧：大图 */}
            <div style={{ minWidth: 0, position: "relative" }}>
              {viewAsset.path ? (
                <div style={{ position: "relative" }}>
                  <img
                    src={resolveUrl(viewAsset.path, pid!)}
                    alt={viewAsset.name}
                    style={{
                      width: "100%", borderRadius: 8,
                      background: "#0a0d12", objectFit: "contain",
                      maxHeight: "72vh",
                    }}
                  />
                  <Tooltip title="全屏查看图片">
                    <Button
                      size="small"
                      type="text"
                      icon={<FullscreenOutlined />}
                      onClick={() => openImagePreview(viewAsset)}
                      style={{
                        position: "absolute", top: 8, right: 8,
                        width: 32, height: 32, borderRadius: 6,
                        background: "rgba(0,0,0,0.58)", color: "#fff",
                        backdropFilter: "blur(4px)",
                      }}
                    />
                  </Tooltip>
	                </div>
	              ) : (
	                <div style={{
	                  width: "100%", height: 300, borderRadius: 8,
                  background: "var(--bg-input)", display: "flex",
                  alignItems: "center", justifyContent: "center",
                  border: "1px dashed var(--border-default)",
                }}>
		                  <AppstoreOutlined style={{ fontSize: 48, color: "var(--text-muted)" }} />
	                </div>
	              )}
	              {(isAssetGenerating(viewAsset) || !!genLoading[viewAsset.id]) && (
	                <div
	                  style={{
	                    position: "absolute",
	                    inset: 0,
	                    zIndex: 5,
	                    display: "flex",
	                    flexDirection: "column",
	                    alignItems: "center",
	                    justifyContent: "center",
	                    gap: 8,
	                    borderRadius: 8,
	                    background: "rgba(255,255,255,0.18)",
	                    backdropFilter: "blur(14px) saturate(135%)",
	                    WebkitBackdropFilter: "blur(14px) saturate(135%)",
	                  }}
	                >
	                  <Spin />
	                  <Typography.Text strong>资产图片生成中</Typography.Text>
	                  <Typography.Text style={{ color: "var(--text-secondary)", fontSize: 12 }}>
	                    可切换页面，回来后这里会继续显示
	                  </Typography.Text>
	                </div>
	              )}
	            </div>

            {/* 右侧：提示词编辑 + 操作 */}
            <div style={{ flex: 1, display: "flex", flexDirection: "column", gap: 12 }}>
              <Typography.Text strong style={{ color: "var(--text-primary)" }}>
                提示词
              </Typography.Text>
              {!!viewAsset.prompt_stale_reasons?.length && (
                <Alert
                  type="warning"
                  showIcon
                  message="当前提示词的上游依据已变化"
                  description={`${viewAsset.prompt_stale_reasons.join("；")}。建议先按风格改写，再确认生成。`}
                />
              )}
              <ExpandableTextArea
                value={editPrompt}
                onChange={(e) => handleAssetPromptChange(e.target.value)}
                rows={10}
                expandTitle="放大编辑资产提示词"
                placeholder="输入提示词，留空则 AI 自动生成..."
                style={{ fontSize: 12, lineHeight: 1.7 }}
              />
              <Space wrap>
	                <Tooltip title="保留当前资产身份和既有构图，只按已发布的全局视觉定调改写提示词；不会直接生成图片">
	                  <Button
	                    icon={<RobotOutlined />}
	                    loading={rewritingPromptId === viewAsset.id}
	                    disabled={isAssetGenerating(viewAsset) || !!genLoading[viewAsset.id]}
	                    onClick={() => void handleRewritePromptByStyle()}
	                  >
	                    按风格改写提示词
	                  </Button>
	                </Tooltip>
	                <Button
	                  type="primary"
	                  icon={<RobotOutlined />}
	                  loading={isAssetGenerating(viewAsset) || !!genLoading[viewAsset.id]}
	                  disabled={isAssetGenerating(viewAsset) || !!genLoading[viewAsset.id]}
	                  onClick={() => handleGenerateAsset(viewAsset.id, editPrompt || undefined)}
	                >
	                  {isAssetGenerating(viewAsset) || !!genLoading[viewAsset.id] ? "生成中…" : editPrompt ? "用此提示词生成" : "AI 自动生成"}
	                </Button>
                {viewAsset.path && (
                  <Button
                    icon={<HistoryOutlined />}
                    onClick={() => openVersionManager(viewAsset)}
                  >
                    版本
                  </Button>
                )}
              </Space>

              {/* 历史记录 */}
              {((viewAsset as any).gen_history || []).length > 0 && (
                <>
                  <Divider style={{ margin: "8px 0" }} />
                  <Typography.Text type="secondary" style={{ fontSize: 11 }}>
                    历史记录
                  </Typography.Text>
                  <div style={{ maxHeight: 200, overflowY: "auto" }}>
                    {((viewAsset as any).gen_history || []).slice(0, 10).map((h: any, i: number) => (
                      <div
                        key={i}
                        onClick={() => setEditPrompt(h.prompt || "")}
                        style={{
                          padding: "6px 8px", marginBottom: 6,
                          background: "var(--bg-input)", borderRadius: 6,
                          border: "1px solid var(--border-default)",
                          cursor: "pointer", fontSize: 11,
                          color: "var(--text-secondary)",
                          lineHeight: 1.5,
                          maxHeight: 60, overflow: "hidden",
                        }}
                        title="点击加载此提示词"
                      >
                        {h.prompt ? h.prompt.slice(0, 120) + (h.prompt.length > 120 ? "…" : "") : "(空)"}
                      </div>
                    ))}
                  </div>
                </>
              )}
            </div>
          </div>
        )}
      </Modal>

      <Modal
        title={previewAsset ? `${previewAsset.id} ${previewAsset.name} · 全屏查看` : "全屏查看"}
        open={!!previewAsset}
        onCancel={() => setPreviewAsset(null)}
        footer={null}
        width="100vw"
        centered
        styles={{
          content: { background: "#05070a", padding: 0 },
          header: { background: "#05070a", padding: "14px 20px", margin: 0 },
          body: {
            minHeight: "calc(100vh - 58px)",
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            justifyContent: "center",
            gap: 16,
            padding: 18,
          },
        }}
      >
        {previewPath && (
          <img
            src={resolveUrl(previewPath, pid!)}
            alt={previewAsset?.name || ""}
            style={{
              maxWidth: "calc(100vw - 48px)",
              maxHeight: "calc(100vh - 148px)",
              objectFit: "contain",
              borderRadius: 8,
              background: "#05070a",
            }}
          />
        )}
        {previewList.length > 1 && (
          <Space size={16} align="center">
            <Button icon={<ArrowLeftOutlined />} onClick={() => movePreview(-1)}>
              上一张
            </Button>
            <Typography.Text style={{ color: "#cfd6e0", fontSize: 13 }}>
              {(previewList.findIndex((a) => a.id === previewAsset?.id) + 1)} / {previewList.length} · 按 ← → 键切换
            </Typography.Text>
            <Button icon={<ArrowRightOutlined />} onClick={() => movePreview(1)}>
              下一张
            </Button>
          </Space>
        )}
      </Modal>

      <Modal
        title={versionAsset ? `${versionAsset.id} ${versionAsset.name} · 版本管理` : "版本管理"}
        open={!!versionAsset}
        onCancel={() => setVersionAsset(null)}
        footer={null}
        width={820}
        destroyOnClose
      >
        {versionAsset && (
          <div style={{ display: "grid", gap: 10, maxHeight: "72vh", overflow: "auto" }}>
            {[
              ...(versionAsset.path ? [{ path: versionAsset.path, prompt: versionAsset.gen_prompt || "", current: true }] : []),
              ...(versionAsset.gen_history || []).map((item) => ({ ...item, current: false })),
            ].length === 0 ? (
              <Empty description="还没有版本记录" />
            ) : (
              [
                ...(versionAsset.path ? [{ path: versionAsset.path, prompt: versionAsset.gen_prompt || "", current: true }] : []),
                ...(versionAsset.gen_history || []).map((item) => ({ ...item, current: false })),
              ].map((item, index) => (
                <div
                  key={`${item.path || "empty"}-${index}`}
                  className="asset-version-row"
                  style={{
                    border: item.current ? "1px solid var(--color-primary)" : "1px solid var(--border-default)",
                    background: item.current ? "rgba(183,243,74,0.06)" : "var(--bg-card)",
                  }}
                >
                  {item.path ? (
                    <img
                      src={canvasPreviewUrl(resolveUrl(item.path, pid!), 256)}
                      alt={`版本 ${index + 1}`}
                      className="asset-version-thumb"
                    />
                  ) : (
                    <div className="asset-version-thumb" />
                  )}
                  <div style={{ minWidth: 0 }}>
                    <Space size={6} style={{ marginBottom: 4 }}>
                      <Typography.Text strong style={{ color: "var(--text-primary)" }}>
                        {item.current ? "当前版本" : `历史版本 ${index}`}
                      </Typography.Text>
                      {item.current && <Tag color="blue">正在使用</Tag>}
                    </Space>
                    <Typography.Paragraph
                      style={{ color: "var(--text-muted)", fontSize: 12, lineHeight: 1.55, margin: 0 }}
                      ellipsis={{ rows: 3 }}
                    >
                      {item.prompt || "没有记录提示词"}
                    </Typography.Paragraph>
                  </div>
                  <Space direction="vertical" size={6}>
                    <Button
                      size="small"
                      onClick={() => {
                        if (!item.path) return;
                        const list = assets.filter((a) => a.type !== "sound" && a.status === "ready" && !!a.path);
                        setPreviewList(list);
                        setPreviewAsset(versionAsset);
                        setPreviewPath(item.path);
                      }}
                      disabled={!item.path}
                    >
                      查看
                    </Button>
                    <Button
                      size="small"
                      type={item.current ? "primary" : "default"}
                      disabled={item.current || !item.path}
                      onClick={() => useAssetVersion(versionAsset, item)}
                    >
                      {item.current ? "当前" : "使用"}
                    </Button>
                    <Popconfirm
                      title={item.current ? "删除当前版本？" : "删除这个历史版本？"}
                      description={item.current ? "删除后会自动切换到最近的可用版本；没有剩余版本时资产将变为空。" : "删除后该版本将不再出现在版本列表中。"}
                      okText="确认删除"
                      cancelText="取消"
                      okButtonProps={{ danger: true }}
                      onConfirm={() => item.path && handleDeleteAssetVersion(versionAsset, item.path)}
                    >
                      <Button size="small" danger icon={<DeleteOutlined />} disabled={!item.path}>删除</Button>
                    </Popconfirm>
                  </Space>
                </div>
              ))
            )}
          </div>
        )}
      </Modal>

      <Modal
        title={voiceEditAsset ? `${voiceEditAsset.id} ${voiceEditAsset.name} · 音色设计` : "音色设计"}
        open={!!voiceEditAsset}
        onCancel={() => setVoiceEditAsset(null)}
        width={680}
        destroyOnClose
        footer={voiceEditAsset ? (
          <Space>
            <Button onClick={() => setVoiceEditAsset(null)}>取消</Button>
            <Button
              type="primary"
              icon={<AudioOutlined />}
              loading={voiceLoading[voiceEditAsset.id] || isAssetGenerating(voiceEditAsset)}
              disabled={!voicePrompt.trim() || isAssetGenerating(voiceEditAsset)}
              onClick={() => handleGenerateVoiceDesign(voiceEditAsset)}
            >
              重新生成并覆盖
            </Button>
          </Space>
        ) : null}
      >
        {voiceEditAsset && (
          <Space direction="vertical" style={{ width: "100%" }} size={12}>
            {voiceEditAsset.path && (
              <div style={{
                padding: 12,
                background: "var(--bg-input)",
                borderRadius: "var(--radius-sm)",
                border: "1px solid var(--border-default)",
              }}>
                <Typography.Text strong>当前音色样本</Typography.Text>
                <audio
                  controls
                  key={voiceEditAsset.path}
                  src={resolveUrl(voiceEditAsset.path, pid!)}
                  style={{ width: "100%", marginTop: 8 }}
                />
              </div>
            )}
            <div>
              <Typography.Text strong>音色提示词</Typography.Text>
              <ExpandableTextArea
                value={voicePrompt}
                onChange={(e) => setVoicePrompt(e.target.value)}
                rows={5}
                expandTitle="放大编辑音色提示词"
                placeholder="例如：7岁中国男孩，声音清亮自然，有一点好奇和紧张，不要卡通化，普通话。"
                style={{ marginTop: 6, lineHeight: 1.7 }}
              />
            </div>
            <div>
              <Typography.Text strong>试听文本</Typography.Text>
              <ExpandableTextArea
                value={voicePreviewText}
                onChange={(e) => setVoicePreviewText(e.target.value)}
                rows={3}
                maxLength={500}
                showCount
                expandTitle="放大编辑试听文本"
                placeholder="内容不重要，主要用于听音色；系统会自动控制在约 3-5 秒。"
                style={{ marginTop: 6, lineHeight: 1.7 }}
              />
            </div>
            {voiceEditAsset.provider_voice_id && (
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                voice_id：{voiceEditAsset.provider_voice_id}
              </Typography.Text>
            )}
          </Space>
        )}
      </Modal>

      <Modal
        title="新建资产"
        open={createOpen}
        onCancel={() => setCreateOpen(false)}
        onOk={handleCreateAsset}
        okText="创建"
        cancelText="取消"
        okButtonProps={{ disabled: !createName.trim() }}
      >
        <Space direction="vertical" style={{ width: "100%" }} size={12}>
          <div>
            <Typography.Text strong>类型</Typography.Text>
            <Select
              value={createType}
              onChange={setCreateType}
              style={{ width: "100%", marginTop: 6 }}
              options={[
                { value: "character", label: "角色" },
                { value: "location", label: "场景" },
                { value: "prop", label: "道具" },
                { value: "vehicle", label: "载具" },
                { value: "sound", label: "声音" },
              ]}
            />
          </div>
          <div>
            <Typography.Text strong>名称</Typography.Text>
            <Input
              value={createName}
              onChange={(e) => setCreateName(e.target.value)}
              placeholder="例如：新角色名、场景名、道具名"
              style={{ marginTop: 6 }}
            />
          </div>
          <div>
            <Typography.Text strong>备注 / 描述</Typography.Text>
            <ExpandableTextArea
              value={createNotes}
              onChange={(e) => setCreateNotes(e.target.value)}
              rows={3}
              expandTitle="放大编辑备注"
              placeholder="外观、材质、功能、故事角色等描述（可选）"
              style={{ marginTop: 6 }}
            />
          </div>
          {createType === "sound" && (
            <>
              <div>
                <Typography.Text strong>音色描述</Typography.Text>
                <ExpandableTextArea
                  value={createVoiceProfile}
                  onChange={(e) => setCreateVoiceProfile(e.target.value)}
                  rows={3}
                  expandTitle="放大编辑音色描述"
                  placeholder="例如：清亮但克制的少女声线，中速，情绪爆发时略带气声"
                  style={{ marginTop: 6 }}
                />
              </div>
              <div>
                <Typography.Text strong>试听文本</Typography.Text>
                <Input
                  value={createSampleText}
                  onChange={(e) => setCreateSampleText(e.target.value)}
                  placeholder="例如：姐姐，我不想再听见机器响。"
                  style={{ marginTop: 6 }}
                />
              </div>
            </>
          )}
          <div>
            <Typography.Text strong>关联分段（可选）</Typography.Text>
            <Select
              mode="multiple"
              value={createSegmentIds}
              onChange={(v) => setCreateSegmentIds(v as string[])}
              style={{ width: "100%", marginTop: 6 }}
              placeholder="选择要连线的分段，画布会自动建立连线"
              options={segments.map((s: any) => ({
                value: s.segment_id,
                label: `${s.segment_id} ${s.scene || ""}`,
              }))}
              allowClear
            />
          </div>
        </Space>
      </Modal>

      <Modal
        title={stateBaseAsset ? `从 ${stateBaseAsset.id} ${stateBaseAsset.name} 新增状态` : "新增状态资产"}
        open={!!stateBaseAsset}
        onCancel={() => setStateBaseAsset(null)}
        onOk={handleCreateStateAsset}
        okText="创建状态资产"
        cancelText="取消"
        okButtonProps={{ disabled: !stateName.trim() || !stateChanges.trim() }}
      >
        <Space direction="vertical" style={{ width: "100%" }} size={12}>
          <div>
            <Typography.Text strong>状态名称</Typography.Text>
            <Input
              value={stateName}
              onChange={(e) => setStateName(e.target.value)}
              placeholder="例如：湿身、左臂受伤、战损、雨夜"
              style={{ marginTop: 6 }}
            />
          </div>
          <div>
            <Typography.Text strong>只改变哪些地方</Typography.Text>
            <ExpandableTextArea
              value={stateChanges}
              onChange={(e) => setStateChanges(e.target.value)}
              rows={4}
              expandTitle="放大编辑状态变化说明"
              placeholder="例如：头发湿贴、衣服颜色变深并有水痕、脸和手臂有水珠；脸型、身高比例、服装基础款不变。"
              style={{ marginTop: 6 }}
            />
          </div>
        </Space>
      </Modal>
    </div>
  );
}
