import { create } from "zustand";
import { getJob } from "../api/client";

const JOB_STORAGE_KEY = "animation_prompt_agent_active_job";

export interface JobState {
  jobId: string | null;
  projectId: string | null;
  kind: string | null;
  status: "pending" | "running" | "success" | "failed" | "canceled" | null;
  result: any;
  error: string | null;
}

interface JobStore {
  // 当前活跃的 job（全局唯一，同一时间只有一个 AI 任务在跑）
  active: JobState;
  // 轮询定时器
  _timer: ReturnType<typeof setInterval> | null;

  // 开始追踪一个 job
  startTracking: (jobId: string, kind: string, projectId: string) => void;
  // 停止追踪（job 完成或失败时自动调用）
  stopTracking: () => void;
  // 刷新 job 状态（供页面挂载时调用，检查是否有遗留的 running job）
  refreshStatus: () => Promise<void>;
  // 直接设置状态（页面 mount 时恢复）
  setActive: (state: Partial<JobState>) => void;
}

function loadStoredJob(): JobState {
  try {
    const raw = window.localStorage.getItem(JOB_STORAGE_KEY);
    if (!raw) return { jobId: null, projectId: null, kind: null, status: null, result: null, error: null };
    const parsed = JSON.parse(raw);
    const restored = {
      jobId: parsed.jobId || null,
      projectId: parsed.projectId || null,
      kind: parsed.kind || null,
      status: parsed.status || null,
      result: parsed.result || null,
      error: parsed.error || null,
    };
    // 只恢复真正仍在执行的任务。历史成功/失败任务应留在任务中心，不能在
    // 用户重新进入项目时再次弹窗打断工作。
    if (["success", "failed", "canceled"].includes(restored.status || "")) {
      window.localStorage.removeItem(JOB_STORAGE_KEY);
      return { jobId: null, projectId: null, kind: null, status: null, result: null, error: null };
    }
    return restored;
  } catch {
    return { jobId: null, projectId: null, kind: null, status: null, result: null, error: null };
  }
}

function saveStoredJob(state: JobState) {
  try {
    if (!state.jobId || ["success", "failed", "canceled"].includes(state.status || "")) {
      window.localStorage.removeItem(JOB_STORAGE_KEY);
      return;
    }
    window.localStorage.setItem(JOB_STORAGE_KEY, JSON.stringify(state));
  } catch {
    // 本地存储不可用时不影响任务本身，页面内状态仍然可用。
  }
}

export const useJobStore = create<JobStore>((set, get) => ({
  active: loadStoredJob(),
  _timer: null,

  startTracking: (jobId: string, kind: string, projectId: string) => {
    // 清除旧定时器
    const old = get()._timer;
    if (old) clearInterval(old);

    const active = { jobId, projectId, kind, status: "running" as const, result: null, error: null };
    saveStoredJob(active);
    set({ active });

    // 立即轮询一次
    get().refreshStatus();

    // 每 3 秒轮询
    const timer = setInterval(() => {
      const { active } = get();
      if (!active.jobId || active.status === "success" || active.status === "failed" || active.status === "canceled") {
        clearInterval(timer);
        set({ _timer: null });
        return;
      }
      get().refreshStatus();
    }, 3000);

    set({ _timer: timer });
  },

  stopTracking: () => {
    const timer = get()._timer;
    if (timer) {
      clearInterval(timer);
      set({ _timer: null });
    }
    // 不清除 active，让页面能看到最后的状态
  },

  refreshStatus: async () => {
    const { active } = get();
    if (!active.jobId) return;

    try {
      const job = await getJob(active.jobId);
      const nextActive = {
        ...active,
        status: job.status as JobState["status"],
        result: job.result,
        error: job.error,
      };
      saveStoredJob(nextActive);
      set({ active: nextActive });
      if (job.status === "success" || job.status === "failed" || job.status === "canceled") {
        get().stopTracking();
      } else if (!get()._timer) {
        const timer = setInterval(() => {
          const { active } = get();
          if (!active.jobId || active.status === "success" || active.status === "failed" || active.status === "canceled") {
            clearInterval(timer);
            set({ _timer: null });
            return;
          }
          get().refreshStatus();
        }, 3000);
        set({ _timer: timer });
      }
    } catch {
      // 查询失败不计为错误，等待下次轮询
    }
  },

  setActive: (state: Partial<JobState>) => {
    set((prev) => ({
      active: { ...prev.active, ...state },
    }));
    saveStoredJob({ ...get().active, ...state });
  },
}));
