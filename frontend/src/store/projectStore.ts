import { create } from "zustand";

interface ProjectStore {
  agentOpen: boolean;
  toggleAgent: () => void;
  setAgentOpen: (open: boolean) => void;
}

export const useProjectStore = create<ProjectStore>((set) => ({
  agentOpen: false,
  toggleAgent: () => set((s) => ({ agentOpen: !s.agentOpen })),
  setAgentOpen: (open: boolean) => set({ agentOpen: open }),
}));
