import { useCallback, useEffect, useRef, useState } from "react";
import { CloseOutlined, LeftOutlined, RightOutlined } from "@ant-design/icons";

interface ImageItem {
  src: string;
  label: string;
}

interface ImageViewerProps {
  images: ImageItem[];
  initialIndex: number;
  onClose: () => void;
}

export default function ImageViewer({ images, initialIndex, onClose }: ImageViewerProps) {
  const [index, setIndex] = useState(initialIndex);
  const [scale, setScale] = useState(1);
  const [position, setPosition] = useState({ x: 0, y: 0 });
  const [dragging, setDragging] = useState(false);
  const [dragStart, setDragStart] = useState({ x: 0, y: 0 });
  const overlayRef = useRef<HTMLDivElement>(null);
  const imageRef = useRef<HTMLImageElement>(null);

  const current = images[index];
  const hasPrev = images.length > 1 && index > 0;
  const hasNext = images.length > 1 && index < images.length - 1;

  // Reset zoom/pan on image change
  useEffect(() => {
    setScale(1);
    setPosition({ x: 0, y: 0 });
  }, [index]);

  // Keyboard
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      switch (e.key) {
        case "Escape":
          // If zoomed in, reset first; otherwise close
          if (scale > 1.05) {
            setScale(1);
            setPosition({ x: 0, y: 0 });
          } else {
            onClose();
          }
          break;
        case "ArrowLeft":
          if (hasPrev && scale <= 1.05) setIndex((i) => i - 1);
          break;
        case "ArrowRight":
          if (hasNext && scale <= 1.05) setIndex((i) => i + 1);
          break;
        case "0":
          if (e.metaKey || e.ctrlKey) {
            e.preventDefault();
            setScale(1);
            setPosition({ x: 0, y: 0 });
          }
          break;
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose, scale, hasPrev, hasNext]);

  // Wheel zoom
  const onWheel = useCallback((e: React.WheelEvent) => {
    e.preventDefault();
    setScale((s) => {
      const delta = e.deltaY > 0 ? -0.15 : 0.15;
      return Math.max(0.2, Math.min(5, s + delta));
    });
  }, []);

  // Pan with drag
  const onMouseDown = useCallback(
    (e: React.MouseEvent) => {
      if (scale > 1.05) {
        setDragging(true);
        setDragStart({ x: e.clientX - position.x, y: e.clientY - position.y });
      }
    },
    [scale, position],
  );

  const onMouseMove = useCallback(
    (e: React.MouseEvent) => {
      if (dragging) {
        setPosition({ x: e.clientX - dragStart.x, y: e.clientY - dragStart.y });
      }
    },
    [dragging, dragStart],
  );

  const onMouseUp = useCallback(() => setDragging(false), []);

  // Click outside image to close (only if not zoomed)
  const onOverlayClick = useCallback(
    (e: React.MouseEvent) => {
      if (e.target === overlayRef.current && scale <= 1.05) {
        onClose();
      }
    },
    [onClose, scale],
  );

  if (!current) return null;

  return (
    <div
      ref={overlayRef}
      role="dialog"
      aria-modal="true"
      aria-label={`${current.label} 图片预览`}
      onClick={onOverlayClick}
      style={{
        position: "fixed",
        inset: 0,
        zIndex: 10000,
        background: "rgba(0,0,0,0.92)",
        backdropFilter: "blur(12px)",
        WebkitBackdropFilter: "blur(12px)",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        cursor: scale > 1.05 ? (dragging ? "grabbing" : "grab") : "default",
      }}
      onWheel={onWheel}
      onMouseDown={onMouseDown}
      onMouseMove={onMouseMove}
      onMouseUp={onMouseUp}
      onMouseLeave={onMouseUp}
    >
      {/* Close button */}
      <button
        onClick={onClose}
        aria-label="关闭图片预览"
        title="关闭图片预览"
        style={{
          position: "absolute",
          top: 16,
          right: 16,
          zIndex: 1,
          width: 40,
          height: 40,
          borderRadius: "50%",
          border: "none",
          background: "rgba(30,41,59,0.9)",
          color: "#cbd3de",
          fontSize: 18,
          cursor: "pointer",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          transition: "background 0.15s",
        }}
      >
        <CloseOutlined />
      </button>

      {/* Counter */}
      {images.length > 1 && (
        <div
          style={{
            position: "absolute",
            top: 20,
            left: "50%",
            transform: "translateX(-50%)",
            zIndex: 1,
            color: "#cbd3de",
            fontSize: 13,
            background: "rgba(30,41,59,0.8)",
            padding: "4px 12px",
            borderRadius: 20,
          }}
        >
          {index + 1} / {images.length}
        </div>
      )}

      {/* Prev */}
      {hasPrev && (
        <button
          onClick={(e) => {
            e.stopPropagation();
            setIndex((i) => i - 1);
          }}
          aria-label="上一张图片"
          title="上一张图片"
          style={{
            position: "absolute",
            left: 16,
            top: "50%",
            transform: "translateY(-50%)",
            zIndex: 1,
            width: 44,
            height: 44,
            borderRadius: "50%",
            border: "none",
            background: "rgba(30,41,59,0.9)",
            color: "#cbd3de",
            fontSize: 18,
            cursor: "pointer",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
          }}
        >
          <LeftOutlined />
        </button>
      )}

      {/* Next */}
      {hasNext && (
        <button
          onClick={(e) => {
            e.stopPropagation();
            setIndex((i) => i + 1);
          }}
          aria-label="下一张图片"
          title="下一张图片"
          style={{
            position: "absolute",
            right: 16,
            top: "50%",
            transform: "translateY(-50%)",
            zIndex: 1,
            width: 44,
            height: 44,
            borderRadius: "50%",
            border: "none",
            background: "rgba(30,41,59,0.9)",
            color: "#cbd3de",
            fontSize: 18,
            cursor: "pointer",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
          }}
        >
          <RightOutlined />
        </button>
      )}

      {/* Image */}
      <img
        ref={imageRef}
        src={current.src}
        alt={current.label}
        draggable={false}
        style={{
          maxWidth: "92vw",
          maxHeight: "90vh",
          objectFit: "contain",
          borderRadius: 8,
          boxShadow: "0 0 60px rgba(0,0,0,0.5)",
          transform: `scale(${scale}) translate(${position.x / scale}px, ${position.y / scale}px)`,
          transition: dragging ? "none" : "transform 0.2s ease-out",
          userSelect: "none",
        }}
      />

      {/* Label */}
      <div
        style={{
          position: "absolute",
          bottom: 24,
          left: "50%",
          transform: "translateX(-50%)",
          zIndex: 1,
          color: "#93a0b2",
          fontSize: 12,
          background: "rgba(15,19,25,0.9)",
          padding: "6px 16px",
          borderRadius: 8,
        }}
      >
        {current.label}
      </div>

      {/* Zoom hint */}
      {scale <= 1.05 && (
        <div
          style={{
            position: "absolute",
            bottom: 60,
            left: "50%",
            transform: "translateX(-50%)",
            zIndex: 1,
            color: "#546072",
            fontSize: 11,
          }}
        >
          滚轮缩放 · 拖拽平移 · Esc 关闭 · ← → 切换
        </div>
      )}
    </div>
  );
}
