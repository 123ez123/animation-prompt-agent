import { create } from "zustand";
import { getJob } from "../api/client";

export interface JobState {
  jobId: string | null;
  kind: string | null;
  status: "pending" | "running" | "success" | "failed" | null;
  result: any;
  error: string | null;
}

interface JobStore {
  // 当前活跃的 job（全局唯一，同一时间只有一个 AI 任务在跑）
  active: JobState;
  // 轮询定时器
  _timer: ReturnType<typeof setInterval> | null;

  // 开始追踪一个 job
  startTracking: (jobId: string, kind: string) => void;
  // 停止追踪（job 完成或失败时自动调用）
  stopTracking: () => void;
  // 刷新 job 状态（供页面挂载时调用，检查是否有遗留的 running job）
  refreshStatus: () => Promise<void>;
  // 直接设置状态（页面 mount 时恢复）
  setActive: (state: Partial<JobState>) => void;
}

export const useJobStore = create<JobStore>((set, get) => ({
  active: { jobId: null, kind: null, status: null, result: null, error: null },
  _timer: null,

  startTracking: (jobId: string, kind: string) => {
    // 清除旧定时器
    const old = get()._timer;
    if (old) clearInterval(old);

    set({
      active: { jobId, kind, status: "running", result: null, error: null },
    });

    // 立即轮询一次
    get().refreshStatus();

    // 每 3 秒轮询
    const timer = setInterval(() => {
      const { active } = get();
      if (!active.jobId || active.status === "success" || active.status === "failed") {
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
      set({
        active: {
          ...active,
          status: job.status,
          result: job.result,
          error: job.error,
        },
      });
      if (job.status === "success" || job.status === "failed") {
        get().stopTracking();
      }
    } catch {
      // 查询失败不计为错误，等待下次轮询
    }
  },

  setActive: (state: Partial<JobState>) => {
    set((prev) => ({
      active: { ...prev.active, ...state },
    }));
  },
}));
