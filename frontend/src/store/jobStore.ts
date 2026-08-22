import { create } from "zustand";
import { getJob } from "../api/client";

const JOB_STORAGE_KEY = "animation_prompt_agent_active_jobs";
const LEGACY_JOB_STORAGE_KEY = "animation_prompt_agent_active_job";
const TERMINAL_STATUSES = new Set(["success", "failed", "canceled"]);

export interface JobState {
  jobId: string;
  projectId: string;
  kind: string;
  status: "pending" | "running" | "success" | "failed" | "canceled" | null;
  result: any;
  error: string | null;
  trackedAt: number;
}

interface JobStore {
  // 任务必须按 ID 独立保存：不同项目或不同类型的 AI 任务可以同时运行。
  activeById: Record<string, JobState>;
  // 每个任务各自轮询，不能让后启动的任务取消先启动的任务。
  _timers: Record<string, ReturnType<typeof setInterval>>;

  startTracking: (jobId: string, kind: string, projectId: string) => void;
  stopTracking: (jobId?: string) => void;
  refreshStatus: (jobId?: string) => Promise<void>;
  updateJob: (jobId: string, state: Partial<JobState>) => void;
  getJob: (projectId: string | undefined, kind: string) => JobState | null;
}

function isTrackable(job: JobState): boolean {
  return Boolean(job.jobId) && !TERMINAL_STATUSES.has(job.status || "");
}

function normalizeJob(value: any): JobState | null {
  if (!value?.jobId || !value?.projectId || !value?.kind) return null;
  const job: JobState = {
    jobId: value.jobId,
    projectId: value.projectId,
    kind: value.kind,
    status: value.status || "running",
    result: value.result ?? null,
    error: value.error ?? null,
    trackedAt: typeof value.trackedAt === "number" ? value.trackedAt : Date.now(),
  };
  return isTrackable(job) ? job : null;
}

function loadStoredJobs(): Record<string, JobState> {
  try {
    const stored = window.localStorage.getItem(JOB_STORAGE_KEY);
    const legacy = window.localStorage.getItem(LEGACY_JOB_STORAGE_KEY);
    const parsed = stored ? JSON.parse(stored) : legacy ? [JSON.parse(legacy)] : [];
    const values = Array.isArray(parsed) ? parsed : Object.values(parsed || {});
    const jobs = values.reduce<Record<string, JobState>>((all, value) => {
      const job = normalizeJob(value);
      if (job) all[job.jobId] = job;
      return all;
    }, {});

    // 旧版本只保存一个任务；读取后立刻升级为多任务格式，避免之后覆盖它。
    if (legacy) window.localStorage.removeItem(LEGACY_JOB_STORAGE_KEY);
    if (Object.keys(jobs).length) {
      window.localStorage.setItem(JOB_STORAGE_KEY, JSON.stringify(jobs));
    } else {
      window.localStorage.removeItem(JOB_STORAGE_KEY);
    }
    return jobs;
  } catch {
    return {};
  }
}

function saveStoredJobs(jobs: Record<string, JobState>) {
  try {
    const running = Object.fromEntries(
      Object.entries(jobs).filter(([, job]) => isTrackable(job)),
    );
    if (Object.keys(running).length) {
      window.localStorage.setItem(JOB_STORAGE_KEY, JSON.stringify(running));
    } else {
      window.localStorage.removeItem(JOB_STORAGE_KEY);
    }
    window.localStorage.removeItem(LEGACY_JOB_STORAGE_KEY);
  } catch {
    // 本地存储不可用时不影响任务本身，页面内状态仍然可用。
  }
}

export const useJobStore = create<JobStore>((set, get) => {
  const stopTimer = (jobId: string) => {
    const timer = get()._timers[jobId];
    if (!timer) return;
    clearInterval(timer);
    set((state) => {
      const { [jobId]: _removed, ...timers } = state._timers;
      return { _timers: timers };
    });
  };

  const ensurePolling = (jobId: string) => {
    if (get()._timers[jobId]) return;
    const timer = setInterval(() => {
      const job = get().activeById[jobId];
      if (!job || !isTrackable(job)) {
        stopTimer(jobId);
        return;
      }
      void get().refreshStatus(jobId);
    }, 3000);
    set((state) => ({ _timers: { ...state._timers, [jobId]: timer } }));
  };

  return {
    activeById: loadStoredJobs(),
    _timers: {},

    startTracking: (jobId, kind, projectId) => {
      const active: JobState = {
        jobId,
        projectId,
        kind,
        status: "running",
        result: null,
        error: null,
        trackedAt: Date.now(),
      };
      set((state) => {
        const activeById = { ...state.activeById, [jobId]: active };
        saveStoredJobs(activeById);
        return { activeById };
      });
      void get().refreshStatus(jobId);
      ensurePolling(jobId);
    },

    stopTracking: (jobId) => {
      if (jobId) {
        stopTimer(jobId);
        return;
      }
      Object.keys(get()._timers).forEach(stopTimer);
    },

    refreshStatus: async (jobId) => {
      const ids = jobId ? [jobId] : Object.keys(get().activeById);
      await Promise.all(ids.map(async (id) => {
        const tracked = get().activeById[id];
        if (!tracked || !isTrackable(tracked)) return;
        try {
          const job = await getJob(id);
          const current = get().activeById[id];
          // 取消等终态是用户刚做出的操作，不能被一个较早发出的轮询响应回写。
          if (!current || TERMINAL_STATUSES.has(current.status || "")) return;
          const next: JobState = {
            ...current,
            status: job.status as JobState["status"],
            result: job.result,
            error: job.error,
          };
          set((state) => {
            const activeById = { ...state.activeById, [id]: next };
            saveStoredJobs(activeById);
            return { activeById };
          });
          if (!isTrackable(next)) stopTimer(id);
          else ensurePolling(id);
        } catch {
          // 查询失败不计为错误，等待该任务自己的下一次轮询。
        }
      }));
    },

    updateJob: (jobId, state) => {
      const current = get().activeById[jobId];
      if (!current) return;
      const next = { ...current, ...state };
      set((store) => {
        const activeById = { ...store.activeById, [jobId]: next };
        saveStoredJobs(activeById);
        return { activeById };
      });
      if (!isTrackable(next)) stopTimer(jobId);
    },

    getJob: (projectId, kind) => {
      if (!projectId) return null;
      return Object.values(get().activeById)
        .filter((job) => job.projectId === projectId && job.kind === kind)
        .sort((a, b) => b.trackedAt - a.trackedAt)[0] || null;
    },
  };
});
