import { useCallback, useEffect, useMemo, useState } from "react";
import { listJobs, type JobItem } from "../api/client";

// These are durable server states, not just component-local animations.  A
// restart reconciliation must continue to drive loading feedback after remount.
// `unknown` is a stopped reconciliation hold, not an in-progress operation.
// The backend still protects it from accidental duplicate paid submission.
const ACTIVE = new Set(["created", "submitting", "accepted", "polling", "provider_succeeded", "downloading", "persisting", "pending", "running", "reconciling", "cancel_requested", "recovering"]);

/**
 * Durable page-level task feedback.
 *
 * Jobs are stored by the backend, rather than in the component that happened
 * to submit them.  This lets a page remount after navigation and still keep a
 * loading animation until the matching job really reaches a terminal state.
 */
export function useProjectTaskStatus(pid: string | undefined, kinds: string[]) {
  const [jobs, setJobs] = useState<JobItem[]>([]);
  const [loading, setLoading] = useState(false);
  const kindKey = kinds.slice().sort().join(",");

  const refresh = useCallback(async () => {
    if (!pid) {
      setJobs([]);
      return;
    }
    setLoading(true);
    try {
      const all = await listJobs({ project_id: pid, limit: 100 });
      const allowed = new Set(kinds);
      setJobs(all
        .filter((job) => allowed.has(job.kind))
        .sort((a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime()));
    } finally {
      setLoading(false);
    }
  }, [pid, kindKey]); // kindKey makes the callback stable for literal arrays

  useEffect(() => { void refresh(); }, [refresh]);

  const runningJobs = useMemo(() => jobs.filter((job) => ACTIVE.has(job.status)), [jobs]);
  const latestJob = jobs[0] || null;

  useEffect(() => {
    if (!runningJobs.length) return;
    const timer = window.setInterval(() => void refresh(), 2000);
    return () => window.clearInterval(timer);
  }, [refresh, runningJobs.length]);

  return {
    jobs,
    latestJob,
    runningJob: runningJobs[0] || null,
    isRunning: runningJobs.length > 0,
    loading,
    refresh,
  };
}
