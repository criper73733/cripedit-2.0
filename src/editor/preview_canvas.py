from __future__ import annotations

import math
import tkinter as tk
from copy import deepcopy
from fractions import Fraction
from typing import Any, Callable

from PIL import Image, ImageTk

from .timeline_model import MediaType, TimelineClip, TimelineProject
from .theme import COLORS


class PreviewCanvas(tk.Canvas):
    HANDLE_RADIUS = 6
    ROTATION_OFFSET = 28

    def __init__(
        self,
        master: tk.Misc,
        project: TimelineProject,
        *,
        on_selection: Callable[[str | None], None] | None = None,
        on_transform: Callable[[str, str], None] | None = None,
        on_color_pick: Callable[[str], None] | None = None,
        on_text_edit: Callable[[str], None] | None = None,
        **kwargs: Any,
    ) -> None:  
        super().__init__(master, highlightthickness=0, **kwargs)
        self.project = project
        self.on_selection = on_selection
        self.on_transform = on_transform
        self.on_color_pick = on_color_pick
        self.on_text_edit = on_text_edit
        self.selected_clip_id: str | None = None
        self.active_clip_ids: list[str] = []
        self.scene_image: Image.Image | None = None
        self.source_image: Image.Image | None = None
        self.display_image: ImageTk.PhotoImage | None = None
        self._display_cache_key: tuple[int, int, int] | None = None
        self._display_cache_image: Image.Image | None = None
        self.image_bounds = (0, 0, 1, 1)
        self.fit_to_window = True
        self.checkerboard = False
        self.color_picker_enabled = False
        self._drag_mode: str | None = None
        self._drag_clip_id: str | None = None
        self._drag_start = (0.0, 0.0)
        self._drag_transform = None
        self._drag_handle: str | None = None

        self.bind("<Configure>", self._redraw)
        self.bind("<Button-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Double-Button-1>", self._on_double_click)
        self.bind("<Escape>", lambda _event: self.select(None))
        self.focus_set()

    def set_scene(
        self,
        image: Image.Image,
        active_clip_ids: list[str],
        *,
        source_image: Image.Image | None = None,
    ) -> None:
        self.scene_image = image
        self.source_image = source_image or image
        self.active_clip_ids = [clip_id for clip_id in active_clip_ids if clip_id in self.project.clips]
        if self.selected_clip_id not in self.active_clip_ids:
            self.select(None)
        self._redraw()

    def set_fit_to_window(self, fit: bool) -> None:
        self.fit_to_window = fit
        self._redraw()

    def clear_scene(self, color: str = COLORS["app_bg"]) -> None:
        self.scene_image = None
        self.source_image = None
        self.display_image = None
        self.active_clip_ids.clear()
        self.delete("all")
        self.configure(background=color, scrollregion=(0, 0, max(1, self.winfo_width()), max(1, self.winfo_height())))

    def select(self, clip_id: str | None) -> None:
        if clip_id is not None and clip_id not in self.active_clip_ids:
            clip_id = None
        self.selected_clip_id = clip_id
        self._redraw()
        if self.on_selection:
            self.on_selection(clip_id)

    def set_color_picker(self, enabled: bool) -> None:
        self.color_picker_enabled = enabled
        self.configure(cursor="crosshair" if enabled else "")

    def _redraw(self, _event: tk.Event | None = None) -> None:
        self.delete("all")
        if self.scene_image is None:
            return
        image_width, image_height = self.scene_image.size
        canvas_width = max(1, self.winfo_width())
        canvas_height = max(1, self.winfo_height())
        if self.fit_to_window:
            scale = min(canvas_width / image_width, canvas_height / image_height)
            display_width = max(1, round(image_width * scale))
            display_height = max(1, round(image_height * scale))
            offset_x = (canvas_width - display_width) // 2
            offset_y = (canvas_height - display_height) // 2
            cache_key = (id(self.scene_image), display_width, display_height)
            if cache_key != self._display_cache_key:
                self._display_cache_image = self.scene_image.resize(
                    (display_width, display_height),
                    Image.Resampling.LANCZOS,
                )
                self._display_cache_key = cache_key
            resized = self._display_cache_image or self.scene_image
        else:
            display_width, display_height = image_width, image_height
            offset_x = max(0, (canvas_width - display_width) // 2)
            offset_y = max(0, (canvas_height - display_height) // 2)
            resized = self.scene_image
        self.configure(scrollregion=(0, 0, max(canvas_width, offset_x + display_width), max(canvas_height, offset_y + display_height)))
        self.display_image = ImageTk.PhotoImage(resized)
        self.create_image(offset_x, offset_y, image=self.display_image, anchor="nw", tags=("scene",))
        self.image_bounds = (offset_x, offset_y, display_width, display_height)
        if self.selected_clip_id in self.active_clip_ids:
            self._draw_selection(self.project.clips[self.selected_clip_id])

    def _draw_selection(self, clip: TimelineClip) -> None:
        width, height = self.image_bounds[2:]
        transform = clip.transform
        center_x = self.image_bounds[0] + float(transform.position_x) * width
        center_y = self.image_bounds[1] + float(transform.position_y) * height
        object_width = max(12, width * float(transform.scale_x))
        object_height = max(12, height * float(transform.scale_y))
        corners = self._rotated_corners(center_x, center_y, object_width, object_height, float(transform.rotation_degrees))
        flat = [coordinate for point in corners for coordinate in point]
        self.create_polygon(*flat, fill="", outline=COLORS["accent"], width=2, tags=("selection",))
        for index, (x, y) in enumerate(corners):
            self._draw_handle(x, y, f"resize:{index}")
        side_points = [
            ((corners[0][0] + corners[1][0]) / 2, (corners[0][1] + corners[1][1]) / 2),
            ((corners[1][0] + corners[2][0]) / 2, (corners[1][1] + corners[2][1]) / 2),
            ((corners[2][0] + corners[3][0]) / 2, (corners[2][1] + corners[3][1]) / 2),
            ((corners[3][0] + corners[0][0]) / 2, (corners[3][1] + corners[0][1]) / 2),
        ]
        for index, (x, y) in enumerate(side_points, start=4):
            self._draw_handle(x, y, f"resize:{index}")
        top_mid = self._rotate_point((center_x, center_y - object_height / 2 - self.ROTATION_OFFSET), center_x, center_y, float(transform.rotation_degrees))
        top_corner = corners[0]
        self.create_line(top_corner[0], top_corner[1], top_mid[0], top_mid[1], fill=COLORS["accent"], width=1)
        self.create_oval(
            top_mid[0] - self.HANDLE_RADIUS,
            top_mid[1] - self.HANDLE_RADIUS,
            top_mid[0] + self.HANDLE_RADIUS,
            top_mid[1] + self.HANDLE_RADIUS,
            fill=COLORS["handle_fill"],
            outline=COLORS["handle_outline"],
            tags=("rotate",),
        )

    def _draw_handle(self, x: float, y: float, tag: str) -> None:
        self.create_rectangle(
            x - self.HANDLE_RADIUS,
            y - self.HANDLE_RADIUS,
            x + self.HANDLE_RADIUS,
            y + self.HANDLE_RADIUS,
            fill=COLORS["handle_fill"],
            outline=COLORS["handle_outline"],
            width=1,
            tags=(tag,),
        )

    @staticmethod
    def _rotate_point(point: tuple[float, float], center_x: float, center_y: float, degrees: float) -> tuple[float, float]:
        angle = math.radians(degrees)
        dx, dy = point[0] - center_x, point[1] - center_y
        return center_x + dx * math.cos(angle) - dy * math.sin(angle), center_y + dx * math.sin(angle) + dy * math.cos(angle)

    def _rotated_corners(self, center_x: float, center_y: float, width: float, height: float, rotation: float) -> list[tuple[float, float]]:
        unrotated = [
            (center_x - width / 2, center_y - height / 2),
            (center_x + width / 2, center_y - height / 2),
            (center_x + width / 2, center_y + height / 2),
            (center_x - width / 2, center_y + height / 2),
        ]
        return [self._rotate_point(point, center_x, center_y, rotation) for point in unrotated]

    def _on_press(self, event: tk.Event) -> None:
        x, y = self.canvasx(event.x), self.canvasy(event.y)
        if self.color_picker_enabled:
            self._pick_color(x, y)
            return
        if self.selected_clip_id and self.selected_clip_id in self.project.clips:
            mode = self._hit_selected_handle(x, y)
            if mode:
                self._begin_edit(mode, self.selected_clip_id, x, y)
                return
        clip_id = self._hit_clip(x, y)
        if clip_id is None:
            self.select(None)
            return
        self.select(clip_id)
        self._begin_edit("move", clip_id, x, y)

    def _hit_selected_handle(self, x: float, y: float) -> str | None:
        items = self.find_overlapping(x - 8, y - 8, x + 8, y + 8)
        for item in reversed(items):
            tags = self.gettags(item)
            if "rotate" in tags:
                return "rotate"
            for tag in tags:
                if tag.startswith("resize:"):
                    return tag
        return None

    def _hit_clip(self, x: float, y: float) -> str | None:
        if not self._inside_image(x, y):
            return None
        width, height = self.image_bounds[2:]
        normalized_x = (x - self.image_bounds[0]) / width
        normalized_y = (y - self.image_bounds[1]) / height
        for clip_id in reversed(self.active_clip_ids):
            clip = self.project.clips[clip_id]
            transform = clip.transform
            dx = (normalized_x - float(transform.position_x)) * width
            dy = (normalized_y - float(transform.position_y)) * height
            angle = math.radians(-float(transform.rotation_degrees))
            local_x = dx * math.cos(angle) - dy * math.sin(angle)
            local_y = dx * math.sin(angle) + dy * math.cos(angle)
            if abs(local_x) <= width * float(transform.scale_x) / 2 and abs(local_y) <= height * float(transform.scale_y) / 2:
                return clip_id
        return None

    def _begin_edit(self, mode: str, clip_id: str, x: float, y: float) -> None:
        self._drag_mode = mode
        self._drag_clip_id = clip_id
        self._drag_start = (x, y)
        self._drag_transform = deepcopy(self.project.clips[clip_id].transform)
        self._drag_handle = mode.split(":", 1)[1] if mode.startswith("resize:") else None
        if self.on_transform:
            self.on_transform(clip_id, "begin")

    def _on_drag(self, event: tk.Event) -> None:
        if not self._drag_clip_id or not self._drag_mode or self._drag_transform is None:
            return
        clip_id = self._drag_clip_id
        origin = self._drag_transform
        width, height = self.image_bounds[2:]
        dx, dy = self.canvasx(event.x) - self._drag_start[0], self.canvasy(event.y) - self._drag_start[1]
        updates: dict[str, Fraction] = {}
        if self._drag_mode == "move":
            updates["position_x"] = origin.position_x + Fraction(dx / width).limit_denominator(10000)
            updates["position_y"] = origin.position_y + Fraction(dy / height).limit_denominator(10000)
        elif self._drag_mode == "rotate":
            center_x = self.image_bounds[0] + float(origin.position_x) * width
            center_y = self.image_bounds[1] + float(origin.position_y) * height
            start_angle = math.degrees(math.atan2(self._drag_start[1] - center_y, self._drag_start[0] - center_x))
            current_angle = math.degrees(math.atan2(self.canvasy(event.y) - center_y, self.canvasx(event.x) - center_x))
            updates["rotation_degrees"] = Fraction(float(origin.rotation_degrees) + current_angle - start_angle).limit_denominator(1000)
        else:
            self._resize(updates, origin, dx, dy, width, height, bool(int(event.state) & 0x0001))
        self.project.set_transform(clip_id, **updates)
        self._redraw()
        if self.on_transform:
            self.on_transform(clip_id, "update")

    def _resize(self, updates: dict[str, Fraction], origin, dx: float, dy: float, width: int, height: int, break_ratio: bool) -> None:
        handle_index = int(self._drag_handle or 0)
        horizontal = handle_index in {0, 3} and -dx or dx
        vertical = handle_index in {0, 1} and -dy or dy
        corner = handle_index in {0, 1, 2, 3}
        if corner:
            sx = max(0.02, float(origin.scale_x) + 2 * horizontal / width)
            sy = max(0.02, float(origin.scale_y) + 2 * vertical / height)
            if not break_ratio:
                ratio = max(sx / float(origin.scale_x), sy / float(origin.scale_y))
                sx = float(origin.scale_x) * ratio
                sy = float(origin.scale_y) * ratio
            updates["scale_x"] = Fraction(sx).limit_denominator(10000)
            updates["scale_y"] = Fraction(sy).limit_denominator(10000)
            return
        if handle_index in {5, 7}:
            updates["scale_x"] = max(Fraction(1, 50), origin.scale_x + Fraction(2 * dx / width).limit_denominator(10000))
        if handle_index in {4, 6}:
            updates["scale_y"] = max(Fraction(1, 50), origin.scale_y + Fraction(2 * dy / height).limit_denominator(10000))

    def _on_release(self, _event: tk.Event) -> None:
        if self._drag_clip_id and self.on_transform:
            self.on_transform(self._drag_clip_id, "end")
        self._drag_mode = None
        self._drag_clip_id = None
        self._drag_transform = None
        self._drag_handle = None

    def _on_double_click(self, event: tk.Event) -> None:
        clip_id = self._hit_clip(self.canvasx(event.x), self.canvasy(event.y))
        if clip_id and self.project.clips[clip_id].media_type == MediaType.TEXT and self.on_text_edit:
            self.on_text_edit(clip_id)

    def _pick_color(self, x: float, y: float) -> None:
        if not self.source_image or not self._inside_image(x, y) or not self.on_color_pick:
            return
        offset_x, offset_y, display_width, display_height = self.image_bounds
        source_x = min(self.source_image.width - 1, max(0, int((x - offset_x) * self.source_image.width / display_width)))
        source_y = min(self.source_image.height - 1, max(0, int((y - offset_y) * self.source_image.height / display_height)))
        pixel = self.source_image.convert("RGB").getpixel((source_x, source_y))
        red, green, blue = pixel if isinstance(pixel, tuple) else (int(pixel), int(pixel), int(pixel)) # type: ignore
        self.on_color_pick(f"#{red:02x}{green:02x}{blue:02x}")
        self.set_color_picker(False)

    def _inside_image(self, x: float, y: float) -> bool:
        offset_x, offset_y, width, height = self.image_bounds
        return offset_x <= x <= offset_x + width and offset_y <= y <= offset_y + height