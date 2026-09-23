import { create } from "zustand";

interface ProjectStore {
  agentOpen: boolean;
  directingAssistantRequest: number;
  toggleAgent: () => void;
  setAgentOpen: (open: boolean) => void;
  openDirectingAssistant: () => void;
}

export const useProjectStore = create<ProjectStore>((set) => ({
  agentOpen: false,
  directingAssistantRequest: 0,
  toggleAgent: () => set((s) => ({ agentOpen: !s.agentOpen })),
  setAgentOpen: (open: boolean) => set({ agentOpen: open }),
  // 递增请求号而不是单纯布尔值，确保抽屉已经打开时，用户再次点击也能回到导演讨论。
  openDirectingAssistant: () => set((s) => ({ agentOpen: true, directingAssistantRequest: s.directingAssistantRequest + 1 })),
}));
