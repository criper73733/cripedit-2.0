from __future__ import annotations

import math
import os
import subprocess
from fractions import Fraction
from io import BytesIO
from typing import Mapping

from PIL import Image, ImageColor, ImageDraw, ImageFont

from .chroma_key import apply_chroma_key, make_checkerboard
from .effects import apply_effects
from .timeline_model import MediaType, TimelineClip, TimelineProject
from .media_probe import extract_frame_bytes


def render_project_preview(
    project: TimelineProject,
    playhead_frame: Fraction,
    output_size: tuple[int, int],
    *,
    checkerboard: bool = False,
    processed: bool = True,
    video_frames: Mapping[str, Image.Image] | None = None,
    decode_missing_video: bool = False,
) -> tuple[Image.Image, Image.Image]:
    width, height = output_size
    width, height = max(1, width), max(1, height)
    base = make_checkerboard(width, height) if checkerboard else Image.new("RGB", (width, height), project.settings.background_color)
    scene = base.convert("RGBA")
    raw_source = base.copy()
    active = [
        clip
        for clip in project.clips.values()
        if clip.media_type in {MediaType.VIDEO, MediaType.IMAGE, MediaType.TEXT, MediaType.SHAPE}
        and clip.timeline_start_frame <= playhead_frame < clip.timeline_end_frame
    ]
    track_order = {track_id: index for index, track_id in enumerate(project.tracks)}
    active.sort(key=lambda clip: (track_order[clip.track_id], clip.timeline_start_frame, clip.clip_id))

    for clip in active:
        asset = project.media[clip.media_id]
        if clip.media_type == MediaType.VIDEO:
            source = (video_frames or {}).get(clip.clip_id)
            if source is None and decode_missing_video:
                layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
            else:
                if source is None:
                    source_frame = _source_position(clip, playhead_frame, project.timeline_fps)
                    frame_bytes = extract_frame_bytes(
                        asset.path,
                        float(source_frame / clip.source_fps),
                        max(160, min(width, 960)),
                        max(90, min(height, 960)),
                    )
                    with Image.open(BytesIO(frame_bytes)) as decoded:
                        source = decoded.copy()
                layer = source.convert("RGBA")
                raw_source = layer.convert("RGB")
                if processed:
                    layer = apply_chroma_key(layer, clip.chroma_key)
        elif clip.media_type == MediaType.IMAGE:
            with Image.open(asset.path) as source:
                layer = source.convert("RGBA")
            raw_source = layer.convert("RGB")
        elif clip.media_type == MediaType.TEXT:
            layer = _render_text_layer(asset, clip, width, height)
        else:
            layer = _render_shape_layer(asset, width, height)
        if processed and clip.media_type in {MediaType.VIDEO, MediaType.IMAGE, MediaType.TEXT}:
            category = {
                MediaType.VIDEO: "Video",
                MediaType.IMAGE: "Image",
                MediaType.TEXT: "Text",
            }[clip.media_type]
            elapsed = float(playhead_frame - clip.timeline_start_frame) / float(project.timeline_fps)
            layer = apply_effects(
                layer,
                clip.effects,
                category=category,
                elapsed_seconds=elapsed,
                duration_seconds=float(clip.duration_frames / project.timeline_fps),
            )
        transformed = _transform_layer(layer, clip, width, height)
        center_x = round(float(clip.transform.position_x) * width)
        center_y = round(float(clip.transform.position_y) * height)
        origin = (center_x - transformed.width // 2, center_y - transformed.height // 2)
        scene.alpha_composite(transformed, origin)

    return scene.convert("RGB"), raw_source


def _source_position(clip: TimelineClip, playhead: Fraction, timeline_fps: Fraction) -> Fraction:
    offset = playhead - clip.timeline_start_frame
    return clip.source_start_frame + offset * clip.playback_speed * clip.source_fps / timeline_fps


def _transform_layer(layer: Image.Image, clip: TimelineClip, project_width: int, project_height: int) -> Image.Image:
    transform = clip.transform
    target_width = max(1, round(project_width * float(transform.scale_x)))
    target_height = max(1, round(project_height * float(transform.scale_y)))
    fitted = layer.convert("RGBA").resize((target_width, target_height), Image.Resampling.LANCZOS)
    if transform.rotation_degrees:
        fitted = fitted.rotate(float(transform.rotation_degrees), resample=Image.Resampling.BICUBIC, expand=True)
    if transform.opacity < 1:
        alpha = fitted.getchannel("A").point(
    lambda value: round(value * float(transform.opacity)) # type: ignore
)
        fitted.putalpha(alpha)
    return fitted



def _render_text_layer(asset, clip: TimelineClip, width: int, height: int) -> Image.Image:
    layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    if not asset.text_content:
        return layer
    scale = height / 540
    font = _load_font(asset.font_family, max(1, round(asset.font_size * scale)))
    draw = ImageDraw.Draw(layer, "RGBA")
    anchor = {"left": "lm", "center": "mm", "right": "rm"}[asset.text_alignment]
    x = round(float(asset.position_x) * width)
    y = round(float(asset.position_y) * height)
    opacity = round(float(asset.text_opacity) * 255)
    text_rgb = ImageColor.getrgb(asset.text_color)
    background_rgb = ImageColor.getrgb(asset.background_color)
    bounds = draw.multiline_textbbox(
        (x, y),
        asset.text_content,
        font=font,
        spacing=4,
        align=asset.text_alignment,
        anchor=anchor,
    )
    padding = max(1, round(10 * scale))
    draw.rounded_rectangle(
        (bounds[0] - padding, bounds[1] - padding, bounds[2] + padding, bounds[3] + padding),
        radius=5,
        fill=(*background_rgb, opacity),
    )
    draw.multiline_text(
        (x, y),
        asset.text_content,
        font=font,
        fill=(*text_rgb, opacity),
        spacing=4,
        align=asset.text_alignment,
        anchor=anchor,
    )
    return layer


def _render_shape_layer(asset, width: int, height: int) -> Image.Image:
    layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    inset_x, inset_y = width * 0.1, height * 0.1
    bounds = (inset_x, inset_y, width - inset_x, height - inset_y)
    draw = ImageDraw.Draw(layer)
    if asset.shape_type == "ellipse":
        draw.ellipse(bounds, fill=asset.shape_color)
    elif asset.shape_type == "line":
        draw.line((inset_x, height / 2, width - inset_x, height / 2), fill=asset.shape_color, width=max(2, height // 40))
    else:
        draw.rectangle(bounds, fill=asset.shape_color)
    return layer


def _load_font(family: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [family]
    if not os.path.isfile(family):
        try:
            match = subprocess.run(["fc-match", "-f", "%{file}", family], check=True, capture_output=True, text=True).stdout
            if match:
                candidates.insert(0, match)
        except (OSError, subprocess.CalledProcessError):
            pass
    for candidate in candidates:
        try:
            return ImageFont.truetype(candidate, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)