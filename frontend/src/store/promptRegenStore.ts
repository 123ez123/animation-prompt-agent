import { create } from "zustand";

interface PromptRegenStore {
  // 正在重新生成的 segment IDs
  regenerating: Record<string, boolean>;

  setRegenerating: (segId: string, val: boolean) => void;
  clearAll: () => void;
}

export const usePromptRegenStore = create<PromptRegenStore>((set) => ({
  regenerating: {},

  setRegenerating: (segId: string, val: boolean) =>
    set((prev) => ({
      regenerating: { ...prev.regenerating, [segId]: val },
    })),

  clearAll: () => set({ regenerating: {} }),
}));
