// Keep this state machine aligned with backend.services.job_submission.
// `unknown` is deliberately a stopped, operator-review state: continuing to
// animate or poll it makes the UI claim paid work is still running.
export const ACTIVE_JOB_STATUSES = new Set([
  "created", "submitting", "accepted", "polling", "provider_succeeded",
  "downloading", "persisting", "pending", "running", "reconciling",
  "cancel_requested", "recovering",
]);

export const TERMINAL_JOB_STATUSES = new Set([
  "success", "failed", "canceled", "unknown", "resubmit_allowed",
]);

export function isJobActive(status: string | null | undefined): boolean {
  return ACTIVE_JOB_STATUSES.has(status || "");
}

export function isJobTerminal(status: string | null | undefined): boolean {
  return TERMINAL_JOB_STATUSES.has(status || "");
}

export function jobStoppedMessage(status: string | null | undefined, error?: string | null, fallback = "任务失败"): string {
  if (error) return error;
  if (status === "unknown") return "供应商状态待人工确认；系统已停止自动处理，也没有重新提交任务";
  if (status === "resubmit_allowed") return "该任务已停止，现已允许人工重新提交";
  if (status === "canceled") return "任务已取消";
  return fallback;
}
