import { useCallback, useEffect, useState } from "react";
import { Alert } from "antd";

export interface OperationReceipt {
  status: "success" | "error";
  title: string;
  detail?: string;
  timestamp: number;
}

const MAX_AGE = 7 * 24 * 60 * 60 * 1000;

export function usePersistentOperationReceipt(pid: string | undefined, scope: string) {
  const storageKey = pid ? `operation-receipt:${pid}:${scope}` : "";
  const [receipt, setReceipt] = useState<OperationReceipt | null>(null);

  useEffect(() => {
    if (!storageKey) {
      setReceipt(null);
      return;
    }
    try {
      const parsed = JSON.parse(window.localStorage.getItem(storageKey) || "null") as OperationReceipt | null;
      if (parsed && Date.now() - parsed.timestamp <= MAX_AGE) setReceipt(parsed);
      else {
        window.localStorage.removeItem(storageKey);
        setReceipt(null);
      }
    } catch {
      setReceipt(null);
    }
  }, [storageKey]);

  const record = useCallback((status: OperationReceipt["status"], title: string, detail?: string) => {
    if (!storageKey) return;
    const next = { status, title, detail, timestamp: Date.now() };
    setReceipt(next);
    try { window.localStorage.setItem(storageKey, JSON.stringify(next)); } catch { /* UI receipt is optional */ }
  }, [storageKey]);

  const clear = useCallback(() => {
    setReceipt(null);
    if (storageKey) {
      try { window.localStorage.removeItem(storageKey); } catch { /* UI receipt is optional */ }
    }
  }, [storageKey]);

  return {
    receipt,
    recordSuccess: useCallback((title: string, detail?: string) => record("success", title, detail), [record]),
    recordError: useCallback((title: string, detail?: string) => record("error", title, detail), [record]),
    clear,
  };
}

export function PersistentOperationReceipt({ receipt, onClose }: { receipt: OperationReceipt | null; onClose: () => void }) {
  if (!receipt) return null;
  const time = new Date(receipt.timestamp).toLocaleString("zh-CN", { hour12: false });
  return (
    <Alert
      type={receipt.status}
      showIcon
      closable
      onClose={onClose}
      message={receipt.title}
      description={`${receipt.detail ? `${receipt.detail} · ` : ""}${time}`}
      style={{ marginBottom: 14 }}
    />
  );
}
