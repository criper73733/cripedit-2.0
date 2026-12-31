from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from fractions import Fraction
from typing import Optional

from PIL import Image


@dataclass
class MediaFile:
    path: str
    name: str
    duration: float
    width: int
    height: int
    fps: Fraction
    has_audio: bool
    audio_sample_rate: int
    is_still_image: bool = False
    codec_name: str = ""


def probe_media(path: str) -> Optional[MediaFile]:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration:stream=codec_type,codec_name,width,height,r_frame_rate,avg_frame_rate,sample_rate",
        "-of",
        "json",
        path,
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, check=True, text=True)
        payload = json.loads(result.stdout)
    except (subprocess.CalledProcessError, json.JSONDecodeError, ValueError):
        return _probe_still_image(path)

    try:
        duration = float(payload["format"]["duration"])
    except (KeyError, TypeError, ValueError):
        return _probe_still_image(path)

    streams = payload.get("streams", [])
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
    width = int(video_stream.get("width", 0) or 0)
    height = int(video_stream.get("height", 0) or 0)
    fps = Fraction(30, 1)
    rate = video_stream.get("r_frame_rate") or video_stream.get("avg_frame_rate") or "30/1"
    try:
        fps = Fraction(rate)
    except (ValueError, ZeroDivisionError):
        pass

    audio_stream = next((stream for stream in streams if stream.get("codec_type") == "audio"), {})
    has_audio = bool(audio_stream)
    try:
        audio_sample_rate = int(audio_stream.get("sample_rate", 48000))
    except (TypeError, ValueError):
        audio_sample_rate = 48000
    return MediaFile(
        path=path,
        name=os.path.basename(path),
        duration=duration,
        width=width,
        height=height,
        fps=fps,
        has_audio=has_audio,
        audio_sample_rate=audio_sample_rate,
        codec_name=str(video_stream.get("codec_name", "")),
    )


def _probe_still_image(path: str) -> Optional[MediaFile]:
    try:
        with Image.open(path) as image:
            width, height = image.size
            image.verify()
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
    return MediaFile(
        path=path,
        name=os.path.basename(path),
        duration=5.0,
        width=width,
        height=height,
        fps=Fraction(30, 1),
        has_audio=False,
        audio_sample_rate=48000,
        is_still_image=True,
    )


def extract_frame_bytes(path: str, time_seconds: float, width: int = 960, height: int = 540) -> bytes:
    cmd = [
        "ffmpeg",
        "-y",
        "-loglevel",
        "error",
        "-ss",
        str(max(0.0, time_seconds)),
        "-i",
        path,
        "-frames:v",
        "1",
        "-vf",
        f"scale={width}:{height}:force_original_aspect_ratio=decrease",
        "-f",
        "image2pipe",
        "-vcodec",
        "png",
        "pipe:1",
    ]
    result = subprocess.run(cmd, capture_output=True, check=True)
    return result.stdout


def extract_audio_waveform(path: str, bins: int = 320) -> list[float]:
    if bins <= 0:
        raise ValueError("Waveform bin count must be positive.")
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        path,
        "-map",
        "0:a:0",
        "-vn",
        "-ac",
        "1",
        "-ar",
        "8000",
        "-f",
        "f32le",
        "pipe:1",
    ]
    result = subprocess.run(cmd, capture_output=True, check=True)
    sample_count = len(result.stdout) // 4
    if sample_count == 0:
        return []
    import array

    samples = array.array("f")
    samples.frombytes(result.stdout[: sample_count * 4])
    peak_count = min(bins, sample_count)
    peaks: list[float] = []
    for index in range(peak_count):
        start = index * sample_count // peak_count
        end = max(start + 1, (index + 1) * sample_count // peak_count)
        peaks.append(max(abs(sample) for sample in samples[start:end]))
    return peaks
