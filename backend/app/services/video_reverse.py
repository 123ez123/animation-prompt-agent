"""Reference-video inspection primitives for the Director Blueprint workflow.

FFmpeg only proposes discontinuities.  It never decides a real edit: the
vision pass verifies every candidate against neighbouring frames and records a
transition type plus confidence for later human review.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any


VIDEO_EXTENSIONS = {".mp4", ".mov", ".webm", ".mkv"}
MAX_DURATION_SEC = 30.0
MIN_DURATION_SEC = 5.0


def _timestamp_seconds(value: str) -> float:
    """Accept FFmpeg's decimal seconds and hh:mm:ss.xxx showinfo formats."""
    text = str(value).strip()
    if ":" not in text:
        return float(text)
    hours, minutes, seconds = text.rsplit(":", 2)
    return float(hours) * 3600 + float(minutes) * 60 + float(seconds)


def require_ffmpeg() -> tuple[str, str]:
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    # Winget packages do not consistently refresh an already-running app's
    # PATH. Recognise its standard per-user package directory explicitly while
    # retaining the normal PATH-first deployment contract.
    if not ffmpeg or not ffprobe:
        package_root = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
        if package_root.is_dir():
            for folder in sorted(package_root.glob("*FFmpeg*"), reverse=True):
                candidate = next(folder.glob("**/bin/ffmpeg.exe"), None)
                probe = next(folder.glob("**/bin/ffprobe.exe"), None)
                if candidate and probe:
                    ffmpeg, ffprobe = str(candidate), str(probe)
                    break
    if not ffmpeg or not ffprobe:
        raise RuntimeError("未检测到 FFmpeg/ffprobe。请安装 FFmpeg 并将其加入 PATH，然后重启服务。")
    return ffmpeg, ffprobe


def _run(args: list[str]) -> str:
    completed = subprocess.run(args, capture_output=True, text=True, timeout=120, check=False)
    if completed.returncode:
        raise RuntimeError((completed.stderr or completed.stdout or "FFmpeg 执行失败")[-900:])
    return completed.stdout


def probe_video(path: Path) -> dict[str, Any]:
    _, ffprobe = require_ffmpeg()
    raw = _run([ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)])
    data = json.loads(raw)
    stream = next((item for item in data.get("streams", []) if item.get("codec_type") == "video"), None)
    if not stream:
        raise RuntimeError("文件中没有可分析的视频流")
    rate = str(stream.get("avg_frame_rate") or stream.get("r_frame_rate") or "0/1")
    numerator, denominator = (rate.split("/") + ["1"])[:2]
    fps = round(float(numerator) / max(float(denominator), 1), 6)
    duration = float(stream.get("duration") or data.get("format", {}).get("duration") or 0)
    if duration < MIN_DURATION_SEC or duration > MAX_DURATION_SEC:
        raise RuntimeError(f"参考视频仅支持 {MIN_DURATION_SEC:g}–{MAX_DURATION_SEC:g} 秒；当前为 {duration:.2f} 秒")
    return {
        "duration": round(duration, 3), "fps": fps,
        "width": int(stream.get("width") or 0), "height": int(stream.get("height") or 0),
        "totalFrames": int(round(duration * fps)), "hasAudio": any(s.get("codec_type") == "audio" for s in data.get("streams", [])),
        "format": str(data.get("format", {}).get("format_name") or ""),
    }


def scene_candidates(path: Path, fps: float) -> list[dict[str, Any]]:
    """Return candidate cuts only; downstream verification determines transition."""
    ffmpeg, _ = require_ffmpeg()
    # FFmpeg writes showinfo to stderr on most builds, so collect both streams
    # directly rather than treating that diagnostic output as the result.
    proc = subprocess.run([ffmpeg, "-hide_banner", "-i", str(path), "-vf", "select='gt(scene,0.22)',showinfo", "-an", "-f", "null", "-"], capture_output=True, text=True, timeout=120)
    import re
    candidates: list[dict[str, Any]] = []
    for match in re.finditer(r"n:\s*(\d+).*?pts_time:([0-9:.]+)", proc.stderr):
        timestamp = round(_timestamp_seconds(match.group(2)), 3)
        if not candidates or timestamp - candidates[-1]["timestamp"] >= max(1 / max(fps, 1), 0.08):
            candidates.append({"timestamp": timestamp, "frameIndex": int(match.group(1)), "source": "ffmpeg_scene", "score": "candidate"})
    return candidates


def motion_activity_candidates(path: Path, fps: float) -> list[dict[str, Any]]:
    """Low-threshold frame-difference probes for dense analysis, not cuts."""
    ffmpeg, _ = require_ffmpeg()
    proc = subprocess.run([ffmpeg, "-hide_banner", "-i", str(path), "-vf", "select='gt(scene,0.08)',showinfo", "-an", "-f", "null", "-"], capture_output=True, text=True, timeout=120)
    import re
    values: list[dict[str, Any]] = []
    for match in re.finditer(r"n:\s*(\d+).*?pts_time:([0-9:.]+)", proc.stderr):
        timestamp = round(_timestamp_seconds(match.group(2)), 3)
        if not values or timestamp - values[-1]["timestamp"] >= 0.45:
            values.append({"timestamp": timestamp, "frameIndex": int(match.group(1)), "source": "ffmpeg_motion_activity"})
    return values[:24]


def extract_frames(path: Path, output: Path, timestamps: list[float], *, label: str) -> list[dict[str, Any]]:
    ffmpeg, _ = require_ffmpeg()
    output.mkdir(parents=True, exist_ok=True)
    frames: list[dict[str, Any]] = []
    for index, timestamp in enumerate(sorted({max(0.0, value) for value in timestamps})):
        name = f"{label}_{index:03d}_{timestamp:.3f}.jpg"
        target = output / name
        _run([ffmpeg, "-hide_banner", "-ss", f"{timestamp:.3f}", "-i", str(path), "-frames:v", "1", "-q:v", "3", "-y", str(target)])
        frames.append({"timestamp": round(timestamp, 3), "filename": name})
    return frames


def sampling_plan(metadata: dict[str, Any], candidates: list[dict[str, Any]], motion: list[dict[str, Any]] | None = None) -> dict[str, list[float]]:
    duration, fps = float(metadata["duration"]), float(metadata["fps"])
    # `duration` is an EOF timestamp, not a decodable frame. Keep every probe
    # before it; extracting exactly at EOF produces an opaque MJPEG error.
    last_frame_time = max(0.0, duration - 1 / max(fps, 1))
    def in_range(value: float) -> bool:
        return 0 <= value <= last_frame_time
    low_density = [round(min(i * duration / 7, last_frame_time), 3) for i in range(8)]
    verification: list[float] = []
    for candidate in candidates:
        point = float(candidate["timestamp"])
        verification.extend(point + delta / max(fps, 1) for delta in (-4, -2, -1, 0, 1, 2, 4))
    activity: list[float] = []
    for item in motion or []:
        point = float(item["timestamp"])
        activity.extend((point - 1 / max(fps, 1), point, point + 1 / max(fps, 1)))
    temporal = [round(value, 3) for value in [i * 0.75 for i in range(int(duration / 0.75) + 1)] if value <= duration]
    return {"global": low_density, "motion": [round(value, 3) for value in activity if in_range(value)], "temporal": [value for value in temporal if in_range(value)], "verification": [round(value, 3) for value in verification if in_range(value)]}
