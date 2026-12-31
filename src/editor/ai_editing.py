from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from fractions import Fraction
import json
import logging
from pathlib import Path
import time
from typing import Callable

from .timeline_model import MediaType, TimelineClip, TimelineProject, new_id


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class KeepSegment:
    start: float
    end: float


def build_trimmed_project(
    project: TimelineProject,
    clip_id: str,
    segments: list[KeepSegment],
) -> tuple[TimelineProject, list[str], Fraction]:
    clip = project.clips.get(clip_id)
    if clip is None or clip.media_type != MediaType.VIDEO:
        raise ValueError("AI Cut requires an existing video clip.")
    asset = project.media[clip.media_id]
    source_ranges: list[tuple[Fraction, Fraction]] = []
    for segment in segments:
        start = max(
            clip.source_start_frame,
            Fraction(round(Fraction(str(segment.start)) * asset.source_fps)),
        )
        end = min(
            clip.source_end_frame,
            Fraction(round(Fraction(str(segment.end)) * asset.source_fps)),
        )
        if end > start:
            source_ranges.append((start, end))
    if not source_ranges:
        raise ValueError("The AI found no usable footage to keep.")

    original_end = clip.timeline_end_frame
    cursor = clip.timeline_start_frame
    new_clips: list[TimelineClip] = []
    for index, (start, end) in enumerate(source_ranges):
        new_clip = TimelineClip(
            media_id=clip.media_id,
            track_id=clip.track_id,
            timeline_start_frame=cursor,
            source_start_frame=start,
            source_end_frame=end,
            media_type=clip.media_type,
            source_fps=clip.source_fps,
            timeline_fps=clip.timeline_fps,
            playback_speed=clip.playback_speed,
            audio_enabled=clip.audio_enabled,
            volume=clip.volume,
            fade_in_frames=clip.fade_in_frames if index == 0 else Fraction(0),
            fade_out_frames=(
                clip.fade_out_frames if index == len(source_ranges) - 1 else Fraction(0)
            ),
            transform=deepcopy(clip.transform),
            chroma_key=deepcopy(clip.chroma_key),
            effects=deepcopy(clip.effects),
            noise_reduction=clip.noise_reduction,
        )
        new_clips.append(new_clip)
        cursor += new_clip.duration_frames

    removed_duration = clip.duration_frames - sum(
        (new_clip.duration_frames for new_clip in new_clips),
        Fraction(0),
    )
    candidate = deepcopy(project)
    del candidate.clips[clip_id]
    for new_clip in new_clips:
        candidate.add_clip(new_clip)
    if removed_duration > 0:
        for other_clip in candidate.clips.values():
            if other_clip.timeline_start_frame >= original_end:
                other_clip.timeline_start_frame -= removed_duration
        if candidate.playhead_frame >= original_end:
            candidate.set_playhead(candidate.playhead_frame - removed_duration)
        elif candidate.playhead_frame >= clip.timeline_start_frame:
            candidate.set_playhead(clip.timeline_start_frame)
    return candidate, [new_clip.clip_id for new_clip in new_clips], removed_duration


def parse_keep_segments(
    response_text: str,
    *,
    clip_start: float,
    clip_end: float,
) -> list[KeepSegment]:
    try:
        payload = json.loads(response_text)
    except json.JSONDecodeError as exc:
        raise ValueError("Gemini returned invalid JSON.") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("segments"), list):
        raise ValueError("Gemini response must contain a segments list.")
    if not payload["segments"] or len(payload["segments"]) > 500:
        raise ValueError("Gemini returned no segments or too many segments.")

    segments: list[KeepSegment] = []
    previous_end = clip_start
    for item in payload["segments"]:
        if not isinstance(item, dict):
            raise ValueError("Gemini returned an invalid segment.")
        start = item.get("start")
        end = item.get("end")
        if (
            isinstance(start, bool)
            or isinstance(end, bool)
            or not isinstance(start, (int, float))
            or not isinstance(end, (int, float))
        ):
            raise ValueError("Segment timestamps must be numbers.")
        start = float(start)
        end = float(end)
        if not clip_start <= start < end <= clip_end:
            raise ValueError("Gemini returned a segment outside the selected clip.")
        if start < previous_end:
            raise ValueError("Gemini returned overlapping or unordered segments.")
        segments.append(KeepSegment(start, end))
        previous_end = end
    return segments


def analyze_video_segments(
    media_path: str,
    clip_start: float,
    clip_end: float,
    api_key: str,
    progress: Callable[[str], None] | None = None,
) -> list[KeepSegment]:
    if not Path(media_path).is_file():
        raise FileNotFoundError(f"Video file not found: {media_path}")
    if clip_start < 0 or clip_end <= clip_start:
        raise ValueError("The selected video range is invalid.")
    if not api_key.strip():
        raise ValueError("A Google Gemini API key is required.")

    try:
        from google import genai
    except ImportError as exc:
        raise RuntimeError(
            "Google Gemini support is not installed. Install requirements.txt and try again."
        ) from exc

    client = genai.Client(api_key=api_key.strip())
    uploaded_file = None
    try:
        if progress:
            progress("Uploading video to Google Gemini...")
        uploaded_file = client.files.upload(file=media_path)
        if not uploaded_file.name:
            raise RuntimeError("Google Gemini did not return an uploaded file name.")

        deadline = time.monotonic() + 600
        while True:
            state = getattr(uploaded_file, "state", None)
            state_name = str(getattr(state, "name", state) or "").lower()
            if "active" in state_name:
                break
            if "failed" in state_name:
                raise RuntimeError("Google Gemini could not process the uploaded video.")
            if time.monotonic() >= deadline:
                raise TimeoutError("Google Gemini video processing timed out.")
            if progress:
                progress("Waiting for Google Gemini to process the video...")
            time.sleep(2)
            uploaded_file = client.files.get(name=uploaded_file.name)

        if progress:
            progress("Finding unnecessary parts with Google Gemini...")
        prompt = (
            "Analyze the video and keep only useful, meaningful footage. Remove dead air, "
            "mistakes, repeated shots, and irrelevant or empty sections. Preserve meaningful "
            "speech, action, context, and intentional pauses. Return chronological, "
            "non-overlapping keep segments using timestamps in seconds from the beginning of "
            "the original file. Analyze only this selected source range: "
            f"{clip_start:.3f} to {clip_end:.3f} seconds. "
            'Return JSON in exactly this shape: {"segments":[{"start":0.0,"end":1.0}]}. '
            "The segment times must be absolute timestamps from the beginning of the file, "
            "not relative to the selected range. Include every section worth keeping."
        )
        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=[uploaded_file, prompt],
            config={
                "response_mime_type": "application/json",
                "response_schema": {
                    "type": "OBJECT",
                    "properties": {
                        "segments": {
                            "type": "ARRAY",
                            "items": {
                                "type": "OBJECT",
                                "properties": {
                                    "start": {"type": "NUMBER"},
                                    "end": {"type": "NUMBER"},
                                },
                                "required": ["start", "end"],
                            },
                        }
                    },
                    "required": ["segments"],
                },
            },
        )
        response_text = getattr(response, "text", None)
        if not response_text:
            raise RuntimeError("Google Gemini returned an empty response.")
        return parse_keep_segments(response_text, clip_start=clip_start, clip_end=clip_end)
    finally:
        if uploaded_file is not None and uploaded_file.name:
            try:
                client.files.delete(name=uploaded_file.name)
            except Exception:
                logger.warning("Could not delete the temporary Gemini upload.", exc_info=True)
