from __future__ import annotations

import tkinter as tk
from fractions import Fraction
from typing import Any, Callable

from .localization import translate
from .timeline_model import MediaAsset, MediaType, TimelineClip, TimelineProject
from .theme import COLORS, FONT_SIZES, tk_font


class TimelineCanvas(tk.Canvas):
    RULER_HEIGHT = 30
    TRACK_HEIGHT = 68
    LABEL_WIDTH = 112
    HANDLE_WIDTH = 8
    SNAP_TOLERANCE_PX = 8

    def __init__(
        self,
        master: tk.Misc,
        project: TimelineProject,
        on_change: Callable[[str, list[str]], None] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(master, highlightthickness=0, background=COLORS["app_bg"], **kwargs)
        self.project = project
        self.on_change = on_change
        self.language = "en"
        self.zoom = 2.0
        self.snap_enabled = True
        self.selected_clip_ids: set[str] = set()
        self._drag_mode: str | None = None
        self._drag_clip_id: str | None = None
        self._drag_start_x = 0.0
        self._drag_original_starts: dict[str, Fraction] = {}
        self._drag_track_id: str | None = None
        self._drag_target_track_id: str | None = None
        self._playhead_items: tuple[int, int] | None = None
        self._content_height = self.RULER_HEIGHT + self.TRACK_HEIGHT
        self.bind("<Configure>", lambda _event: self.redraw())
        self.bind("<Button-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Control-MouseWheel>", self._on_zoom_wheel)
        self.bind("<Control-Button-4>", lambda _event: self.set_zoom(self.zoom * 1.15))
        self.bind("<Control-Button-5>", lambda _event: self.set_zoom(self.zoom / 1.15))
        self.redraw()

    def set_zoom(self, zoom: float) -> None:
        self.zoom = max(0.35, min(12.0, zoom))
        self.redraw()

    def set_snap_enabled(self, enabled: bool) -> None:
        self.snap_enabled = enabled

    def can_accept_media(self, media_type: MediaType) -> bool:
        track_type = self._drop_track_type(media_type)
        return track_type is not None and any(
            track.media_type == track_type for track in self.project.tracks.values()
        )

    def add_media_asset(self, asset: MediaAsset, x: float, y: float) -> TimelineClip | None:
        track = self._compatible_track_for_drop(y, asset.media_type)
        if track is None:
            return None
        start_frame = max(Fraction(0), self._snap_frame(self._x_frame(x)))
        clip = TimelineClip(
            media_id=asset.media_id,
            track_id=track.track_id,
            timeline_start_frame=start_frame,
            source_start_frame=Fraction(0),
            source_end_frame=asset.duration_source_frames,
            media_type=asset.media_type,
            source_fps=asset.source_fps,
            timeline_fps=self.project.timeline_fps,
        )
        self.project.add_clip(clip)
        self.selected_clip_ids = {clip.clip_id}
        self.set_playhead(start_frame, notify=True)
        self.redraw()
        self._notify("edit", [clip.clip_id])
        return clip

    def set_playhead(self, frame: int | Fraction, notify: bool = False) -> None:
        self.project.set_playhead(max(Fraction(0), Fraction(frame)))
        if self._playhead_items is None:
            self.redraw()
        else:
            x = self._frame_x(self.playhead_frame)
            triangle, line = self._playhead_items
            self.coords(triangle, x - 6, 0, x + 6, 0, x, 8)
            self.coords(line, x, 7, x, self._content_height)
        if notify:
            self._notify("playhead", [])

    def select_clip(self, clip_id: str, additive: bool = False) -> None:
        if not additive:
            self.selected_clip_ids.clear()
        if clip_id in self.selected_clip_ids and additive:
            self.selected_clip_ids.remove(clip_id)
        else:
            self.selected_clip_ids.add(clip_id)
        self.redraw()
        self._notify("selection", list(self.selected_clip_ids))

    def redraw(self) -> None:
        self.delete("all")
        tracks = list(self.project.tracks.values())
        max_frame = max(
            (clip.timeline_end_frame for clip in self.project.clips.values()),
            default=Fraction(30),
        )
        seconds = max(10, int(max_frame / self.project.timeline_fps) + 2)
        content_width = self.LABEL_WIDTH + seconds * self.project.timeline_fps * self.zoom
        content_height = self.RULER_HEIGHT + max(1, len(tracks)) * self.TRACK_HEIGHT
        self._content_height = content_height
        visible_width = max(self.winfo_width(), 240)
        self.configure(scrollregion=(0, 0, max(visible_width, content_width), content_height))

        self.create_rectangle(0, 0, content_width, self.RULER_HEIGHT, fill=COLORS["surface_alt"], outline="")
        self.create_text(10, self.RULER_HEIGHT / 2, text=translate("TIME", self.language), anchor="w", fill=COLORS["text_muted"], font=tk_font(FONT_SIZES["caption"], weight="bold"))
        for second in range(seconds + 1):
            x = self._frame_x(Fraction(second * self.project.timeline_fps))
            self.create_line(x, self.RULER_HEIGHT, x, content_height, fill=COLORS["grid"], width=1)
            self.create_line(x, 20, x, self.RULER_HEIGHT, fill=COLORS["text_subtle"], width=1)
            self.create_text(x + 4, 10, text=self._format_time(second), anchor="w", fill=COLORS["text_muted"], font=tk_font(FONT_SIZES["timeline"], mono=True))

        for index, track in enumerate(tracks):
            y = self.RULER_HEIGHT + index * self.TRACK_HEIGHT
            row_fill = COLORS["surface_hover"] if track.track_id == self._drag_target_track_id else (
                COLORS["app_bg"] if index % 2 == 0 else COLORS["surface"]
            )
            self.create_rectangle(0, y, content_width, y + self.TRACK_HEIGHT, fill=row_fill, outline="")
            lane_colors = {
                MediaType.VIDEO: COLORS["video_track"],
                MediaType.AUDIO: COLORS["audio_track"],
                MediaType.TEXT: COLORS["text_track"],
            }
            lane_color = lane_colors.get(track.media_type, COLORS["text_subtle"])
            self.create_rectangle(0, y, self.LABEL_WIDTH, y + self.TRACK_HEIGHT, fill=COLORS["surface_raised"], outline="")
            self.create_rectangle(0, y, 5, y + self.TRACK_HEIGHT, fill=lane_color, outline="")
            self.create_text(16, y + 22, text=translate(track.name, self.language), anchor="w", fill=COLORS["text"], font=tk_font(FONT_SIZES["caption"], weight="bold"))
            self.create_text(10, y + 43, text=translate(track.media_type.value.upper(), self.language), anchor="w", fill=COLORS["text_subtle"], font=tk_font(FONT_SIZES["timeline"]))
            self.create_line(0, y + self.TRACK_HEIGHT, content_width, y + self.TRACK_HEIGHT, fill=COLORS["grid"])
            for clip in self.project.clips_on_track(track.track_id):
                self._draw_clip(clip, y)

        if not self.project.clips:
            self.create_text(
                self.canvasx((visible_width + self.LABEL_WIDTH) / 2),
                self.RULER_HEIGHT + self.TRACK_HEIGHT / 2,
                text=translate("Import media to start editing the timeline.", self.language),
                fill=COLORS["text_subtle"],
                font=tk_font(FONT_SIZES["small"]),
                width=max(180, visible_width - self.LABEL_WIDTH - 24),
                justify="center",
                tags=("empty-state",),
            )

        playhead_x = self._frame_x(self.playhead_frame)
        triangle = self.create_polygon(
            playhead_x - 6, 0,
            playhead_x + 6, 0,
            playhead_x, 8,
            fill=COLORS["accent"],
            outline="",
            tags=("playhead",),
        )
        line = self.create_line(playhead_x, 7, playhead_x, content_height, fill=COLORS["accent"], width=2, tags=("playhead",))
        self._playhead_items = (triangle, line)

    def _draw_clip(self, clip: TimelineClip, row_y: int) -> None:
        x1 = self._frame_x(clip.timeline_start_frame)
        x2 = self._frame_x(clip.timeline_end_frame)
        y1 = row_y + 10
        y2 = row_y + self.TRACK_HEIGHT - 10
        fill = {
            MediaType.VIDEO: COLORS["clip_video"],
            MediaType.IMAGE: COLORS["clip_image"],
            MediaType.AUDIO: COLORS["clip_audio"],
            MediaType.TEXT: COLORS["clip_text"],
            MediaType.SHAPE: COLORS["clip_shape"],
        }[clip.media_type]
        if clip.clip_id in self.selected_clip_ids:
            fill = COLORS["accent_soft"]
        outline = COLORS["accent"] if clip.clip_id in self.selected_clip_ids else COLORS["border"]
        right = max(x1 + 8, x2)
        self.create_rectangle(x1 + 2, y1 + 3, right + 2, y2 + 3, fill=COLORS["shadow"], outline="", tags=(f"clip:{clip.clip_id}",))
        self.create_rectangle(x1, y1, right, y2, fill=fill, outline=outline, width=2 if clip.clip_id in self.selected_clip_ids else 1, tags=(f"clip:{clip.clip_id}",))
        accent = {
            MediaType.VIDEO: COLORS["video_track"],
            MediaType.IMAGE: COLORS["image_track"],
            MediaType.AUDIO: COLORS["audio_track"],
            MediaType.TEXT: COLORS["text_track"],
            MediaType.SHAPE: COLORS["shape_track"],
        }[clip.media_type]
        self.create_rectangle(x1, y1, x1 + 4, y2, fill=accent, outline="", tags=(f"clip:{clip.clip_id}",))
        asset = self.project.media[clip.media_id]
        label = asset.text_content if clip.media_type == MediaType.TEXT else asset.shape_type.title() if clip.media_type == MediaType.SHAPE else asset.path.rsplit("/", 1)[-1]
        self.create_text(x1 + 10, y1 + 13, text=label[:36], anchor="w", fill=COLORS["text"], font=tk_font(FONT_SIZES["timeline"]), tags=(f"clip:{clip.clip_id}",))
        detail = f"{float(clip.duration_frames / self.project.timeline_fps):.2f}s  ·  {clip.playback_speed}"
        self.create_text(x1 + 10, y1 + 31, text=detail, anchor="w", fill=COLORS["text_muted"], font=tk_font(FONT_SIZES["detail"], mono=True), tags=(f"clip:{clip.clip_id}",))
        displays_audio = clip.media_type == MediaType.AUDIO or (
            clip.media_type == MediaType.VIDEO and asset.has_embedded_audio and clip.audio_enabled
        )
        if displays_audio and asset.audio_peaks:
            source_duration = asset.duration_source_frames
            first_peak = int(clip.source_start_frame / source_duration * len(asset.audio_peaks))
            last_peak = max(first_peak + 1, int(clip.source_end_frame / source_duration * len(asset.audio_peaks)))
            visible_peaks = asset.audio_peaks[first_peak:last_peak]
            self._draw_waveform(clip, visible_peaks, x1, x2, y1, y2)
        self.create_rectangle(x1, y1, x1 + self.HANDLE_WIDTH, y2, fill=COLORS["accent"], outline="", tags=(f"handle:left:{clip.clip_id}",))
        self.create_rectangle(max(x1 + 8, x2 - self.HANDLE_WIDTH), y1, max(x1 + 9, x2), y2, fill=COLORS["accent"], outline="", tags=(f"handle:right:{clip.clip_id}",))

    def _draw_waveform(
        self,
        clip: TimelineClip,
        peaks: list[float],
        x1: float,
        x2: float,
        y1: float,
        y2: float,
    ) -> None:
        if not peaks or x2 <= x1:
            return
        center = (y1 + y2) / 2
        amplitude = max(1, (y2 - y1) / 2 - 3)
        pixel_width = max(1, int(x2 - x1))
        point_count = min(400, pixel_width)
        polygon_points: list[float] = []
        for point in range(point_count):
            position = point / max(1, point_count - 1)
            sample_index = min(len(peaks) - 1, int(position * len(peaks)))
            peak = min(1.0, max(0.0, peaks[sample_index]))
            height = max(1, peak * amplitude)
            x = x1 + position * pixel_width
            polygon_points.extend((x, center - height))
        for point in range(point_count - 1, -1, -1):
            position = point / max(1, point_count - 1)
            sample_index = min(len(peaks) - 1, int(position * len(peaks)))
            peak = min(1.0, max(0.0, peaks[sample_index]))
            height = max(1, peak * amplitude)
            x = x1 + position * pixel_width
            polygon_points.extend((x, center + height))
        if polygon_points:
            self.create_polygon(
                *polygon_points,
                fill=COLORS["waveform"],
                outline="",
                smooth=True,
                tags=(f"clip:{clip.clip_id}",),
            )

    def _on_press(self, event: tk.Event) -> None:
        x = self.canvasx(event.x)
        y = self.canvasy(event.y)
        frame = self._x_frame(x)
        if y <= self.RULER_HEIGHT:
            self.set_playhead(self._snap_frame(frame, include_playhead=False), notify=True)
            self._drag_mode = "playhead"
            return

        overlapping_items = self.find_overlapping(x, y, x, y)
        item = overlapping_items[-1] if overlapping_items else ()
        tags = self.gettags(item) if item else ()
        clip_id = next((tag.split(":", 2)[2] for tag in tags if tag.startswith("handle:left:")), None)
        mode = "trim_left" if clip_id else None
        if clip_id is None:
            clip_id = next((tag.split(":", 2)[2] for tag in tags if tag.startswith("handle:right:")), None)
            mode = "trim_right" if clip_id else None
        if clip_id is None:
            clip_id = next((tag.split(":", 1)[1] for tag in tags if tag.startswith("clip:")), None)
            mode = "move" if clip_id else None
        if clip_id is None or clip_id not in self.project.clips:
            self.set_playhead(self._snap_frame(frame, include_playhead=False), notify=True)
            self._drag_mode = "playhead"
            return

        state = int(event.state) if isinstance(event.state, (int, str)) else 0
        additive = bool(state & 0x0004)
        self.select_clip(clip_id, additive=additive)
        self._drag_clip_id = clip_id
        self._drag_mode = mode
        self._drag_start_x = x
        self._drag_original_starts = {
            selected_id: self.project.clips[selected_id].timeline_start_frame
            for selected_id in self.selected_clip_ids
        }
        self._drag_track_id = self.project.clips[clip_id].track_id
        if self._drag_mode in {"move", "trim_left", "trim_right"}:
            self._notify("begin_edit", list(self.selected_clip_ids))

    def _on_drag(self, event: tk.Event) -> None:
        if self._drag_mode == "playhead":
            frame = self._x_frame(self.canvasx(event.x))
            self.set_playhead(self._snap_frame(frame, include_playhead=False), notify=True)
            return
        if not self._drag_clip_id or not self._drag_mode:
            return
        clip = self.project.clips.get(self._drag_clip_id)
        if clip is None:
            return
        frame = self._x_frame(self.canvasx(event.x))
        if self._drag_mode == "move":
            delta = frame - self._x_frame(self._drag_start_x)
            original_start = self._drag_original_starts[self._drag_clip_id]
            snapped_start = self._snap_frame(
                original_start + delta,
                exclude_clip_ids=set(self._drag_original_starts),
            )
            delta = snapped_start - original_start
            target_track = self._track_at_y(self.canvasy(event.y))
            dragged_clip = self.project.clips[self._drag_clip_id]
            self._drag_target_track_id = (
                target_track.track_id
                if target_track and target_track.media_type == dragged_clip.media_type
                else None
            )
            for clip_id, start in self._drag_original_starts.items():
                clip = self.project.clips[clip_id]
                track_id = (
                    target_track.track_id
                    if target_track and target_track.media_type == clip.media_type
                    else clip.track_id
                )
                self.project.move_clip(clip_id, max(Fraction(0), start + delta), track_id)
        elif self._drag_mode == "trim_left":
            try:
                self.project.trim_left(
                    clip.clip_id,
                    self._snap_frame(frame, exclude_clip_ids={clip.clip_id}),
                )
            except ValueError:
                return
        elif self._drag_mode == "trim_right":
            try:
                self.project.trim_right(
                    clip.clip_id,
                    self._snap_frame(frame, exclude_clip_ids={clip.clip_id}),
                )
            except ValueError:
                return
        self.redraw()
        self._notify("edit", list(self.selected_clip_ids))

    def _on_release(self, _event: tk.Event) -> None:
        if self._drag_mode in {"move", "trim_left", "trim_right"}:
            self._notify("end_edit", list(self.selected_clip_ids))
        self._drag_mode = None
        self._drag_clip_id = None
        self._drag_original_starts.clear()
        self._drag_track_id = None
        self._drag_target_track_id = None
        self.redraw()

    def _on_zoom_wheel(self, event: tk.Event) -> str:
        self.set_zoom(self.zoom * (1.1 if event.delta > 0 else 1 / 1.1))
        return "break"

    def _frame_x(self, frame: Fraction) -> float:
        return self.LABEL_WIDTH + float(frame) * self.zoom

    def _x_frame(self, x: float) -> Fraction:
        value = max(0, round((x - self.LABEL_WIDTH) / self.zoom))
        return Fraction(value, 1)

    @property
    def playhead_frame(self) -> Fraction:
        return self.project.playhead_frame

    def _track_at_y(self, y: float):
        row = int((y - self.RULER_HEIGHT) // self.TRACK_HEIGHT)
        tracks = list(self.project.tracks.values())
        return tracks[row] if 0 <= row < len(tracks) else None

    def _compatible_track_for_drop(self, y: float, media_type: MediaType):
        track_type = self._drop_track_type(media_type)
        if track_type is None:
            return None
        target_track = self._track_at_y(y)
        if target_track is not None and target_track.media_type == track_type:
            return target_track
        return next(
            (track for track in self.project.tracks.values() if track.media_type == track_type),
            None,
        )

    @staticmethod
    def _drop_track_type(media_type: MediaType) -> MediaType | None:
        if media_type == MediaType.IMAGE:
            return MediaType.VIDEO
        if media_type in {MediaType.VIDEO, MediaType.AUDIO}:
            return media_type
        return None

    def _snap_frame(
        self,
        frame: Fraction,
        *,
        exclude_clip_ids: set[str] | None = None,
        include_playhead: bool = True,
    ) -> Fraction:
        if not self.snap_enabled:
            return frame
        excluded = exclude_clip_ids or set()
        candidates = [self.playhead_frame] if include_playhead else []
        for clip_id, clip in self.project.clips.items():
            if clip_id not in excluded:
                candidates.extend((clip.timeline_start_frame, clip.timeline_end_frame))
        if not candidates:
            return frame
        nearest = min(candidates, key=lambda candidate: abs(candidate - frame))
        if float(abs(nearest - frame)) * self.zoom <= self.SNAP_TOLERANCE_PX:
            return nearest
        return frame

    @staticmethod
    def _format_time(seconds: int) -> str:
        return f"{seconds // 60:02d}:{seconds % 60:02d}"

    def _notify(self, action: str, clip_ids: list[str]) -> None:
        if self.on_change:
            self.on_change(action, clip_ids)