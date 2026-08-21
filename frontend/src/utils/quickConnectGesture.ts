import type { MouseEvent as ReactMouseEvent } from "react";

export type QuickConnectSide = "left" | "right";

export interface QuickConnectGestureDetail {
  phase: "start" | "move" | "end";
  nodeId: string;
  side: QuickConnectSide;
  startX: number;
  startY: number;
  clientX: number;
  clientY: number;
}

export function startQuickConnectGesture(
  event: ReactMouseEvent<HTMLElement>,
  nodeId: string,
  side: QuickConnectSide,
) {
  if (event.button !== 0) return;
  event.preventDefault();
  event.stopPropagation();

  const startX = event.clientX;
  const startY = event.clientY;
  const emit = (phase: QuickConnectGestureDetail["phase"], clientX: number, clientY: number) => {
    window.dispatchEvent(new CustomEvent<QuickConnectGestureDetail>("canvas-quick-connect-gesture", {
      detail: { phase, nodeId, side, startX, startY, clientX, clientY },
    }));
  };

  emit("start", startX, startY);
  const onMove = (mouseEvent: MouseEvent) => emit("move", mouseEvent.clientX, mouseEvent.clientY);
  const cleanup = () => {
    window.removeEventListener("mousemove", onMove);
    window.removeEventListener("mouseup", onUp);
    window.removeEventListener("blur", onCancel);
  };
  const onUp = (mouseEvent: MouseEvent) => {
    cleanup();
    emit("end", mouseEvent.clientX, mouseEvent.clientY);
  };
  const onCancel = () => {
    cleanup();
    window.dispatchEvent(new CustomEvent("canvas-quick-connect-cancel"));
  };

  window.addEventListener("mousemove", onMove);
  window.addEventListener("mouseup", onUp);
  window.addEventListener("blur", onCancel);
}
