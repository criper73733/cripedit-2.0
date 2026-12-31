from __future__ import annotations

import tkinter as tk
from collections.abc import Callable

import customtkinter as ctk
from PIL import Image, ImageDraw

from .localization import translate
from .theme import COLORS, FONT_SIZES, tk_font


IconDrawer = Callable[[ImageDraw.ImageDraw, str], None]


def _new_project(draw: ImageDraw.ImageDraw, color: str) -> None:
    draw.rectangle((4, 2, 16, 22), outline=color, width=2)
    draw.line((13, 14, 21, 14), fill=color, width=2)
    draw.line((17, 10, 17, 18), fill=color, width=2)


def _open(draw: ImageDraw.ImageDraw, color: str) -> None:
    draw.line((2, 8, 9, 8, 12, 11, 22, 11, 19, 20, 3, 20, 2, 8), fill=color, width=2)
    draw.line((2, 11, 22, 11), fill=color, width=2)


def _save(draw: ImageDraw.ImageDraw, color: str) -> None:
    draw.rectangle((3, 2, 21, 22), outline=color, width=2)
    draw.rectangle((7, 2, 17, 9), outline=color, width=2)
    draw.rectangle((7, 14, 17, 22), outline=color, width=2)


def _settings(draw: ImageDraw.ImageDraw, color: str) -> None:
    for y, x in ((6, 9), (12, 16), (18, 7)):
        draw.line((3, y, 21, y), fill=color, width=2)
        draw.ellipse((x - 2, y - 2, x + 2, y + 2), fill=COLORS["surface_raised"], outline=color, width=2)


def _import(draw: ImageDraw.ImageDraw, color: str) -> None:
    draw.line((4, 14, 4, 21, 20, 21, 20, 14), fill=color, width=2)
    draw.line((12, 2, 12, 16), fill=color, width=2)
    draw.line((7, 11, 12, 16, 17, 11), fill=color, width=2)


def _export(draw: ImageDraw.ImageDraw, color: str) -> None:
    draw.line((4, 10, 4, 21, 20, 21, 20, 10), fill=color, width=2)
    draw.line((12, 16, 12, 2), fill=color, width=2)
    draw.line((7, 7, 12, 2, 17, 7), fill=color, width=2)


def _subtitles(draw: ImageDraw.ImageDraw, color: str) -> None:
    draw.rounded_rectangle((2, 4, 22, 20), radius=3, outline=color, width=2)
    draw.line((6, 10, 18, 10), fill=color, width=2)
    draw.line((6, 15, 15, 15), fill=color, width=2)


def _ai_cut(draw: ImageDraw.ImageDraw, color: str) -> None:
    draw.ellipse((2, 3, 9, 10), outline=color, width=2)
    draw.ellipse((2, 14, 9, 21), outline=color, width=2)
    draw.line((8, 8, 21, 20), fill=color, width=2)
    draw.line((8, 16, 21, 4), fill=color, width=2)
    draw.line((17, 2, 17, 7), fill=color, width=2)
    draw.line((15, 4, 20, 4), fill=color, width=2)


def _play(draw: ImageDraw.ImageDraw, color: str) -> None:
    draw.polygon(((6, 3), (20, 12), (6, 21)), fill=color)


def _pause(draw: ImageDraw.ImageDraw, color: str) -> None:
    draw.rounded_rectangle((5, 3, 10, 21), radius=1, fill=color)
    draw.rounded_rectangle((14, 3, 19, 21), radius=1, fill=color)


def _fit(draw: ImageDraw.ImageDraw, color: str) -> None:
    draw.line((3, 9, 3, 3, 9, 3), fill=color, width=2)
    draw.line((15, 3, 21, 3, 21, 9), fill=color, width=2)
    draw.line((3, 15, 3, 21, 9, 21), fill=color, width=2)
    draw.line((15, 21, 21, 21, 21, 15), fill=color, width=2)


def _checkerboard(draw: ImageDraw.ImageDraw, color: str) -> None:
    draw.rectangle((3, 3, 11, 11), fill=color)
    draw.rectangle((12, 12, 20, 20), fill=color)
    draw.rectangle((12, 3, 20, 11), outline=color, width=2)
    draw.rectangle((3, 12, 11, 20), outline=color, width=2)


def _eyedropper(draw: ImageDraw.ImageDraw, color: str) -> None:
    draw.line((7, 18, 17, 8), fill=color, width=4)
    draw.line((5, 20, 7, 18), fill=color, width=2)
    draw.line((14, 5, 19, 10), fill=color, width=3)
    draw.line((4, 21, 8, 17), fill=color, width=2)


def _undo(draw: ImageDraw.ImageDraw, color: str) -> None:
    draw.arc((4, 4, 20, 20), start=200, end=35, fill=color, width=2)
    draw.line((3, 9, 3, 4, 8, 4), fill=color, width=2)


def _redo(draw: ImageDraw.ImageDraw, color: str) -> None:
    draw.arc((4, 4, 20, 20), start=145, end=340, fill=color, width=2)
    draw.line((21, 9, 21, 4, 16, 4), fill=color, width=2)


def _split(draw: ImageDraw.ImageDraw, color: str) -> None:
    draw.ellipse((3, 3, 9, 9), outline=color, width=2)
    draw.ellipse((3, 15, 9, 21), outline=color, width=2)
    draw.line((8, 8, 20, 19), fill=color, width=2)
    draw.line((8, 16, 20, 5), fill=color, width=2)


def _delete(draw: ImageDraw.ImageDraw, color: str) -> None:
    draw.rectangle((5, 7, 19, 21), outline=color, width=2)
    draw.line((3, 5, 21, 5), fill=color, width=2)
    draw.line((9, 3, 15, 3), fill=color, width=2)
    draw.line((10, 10, 10, 18), fill=color, width=2)
    draw.line((14, 10, 14, 18), fill=color, width=2)


def _video(draw: ImageDraw.ImageDraw, color: str) -> None:
    draw.rectangle((2, 5, 16, 19), outline=color, width=2)
    draw.polygon(((11, 8), (16, 12), (11, 16)), fill=color)
    draw.line((17, 9, 22, 6, 22, 18, 17, 15), fill=color, width=2)


def _audio(draw: ImageDraw.ImageDraw, color: str) -> None:
    for x, top, bottom in ((3, 10, 14), (7, 6, 18), (11, 2, 22), (15, 7, 17), (19, 9, 15)):
        draw.line((x, top, x, bottom), fill=color, width=2)


def _text(draw: ImageDraw.ImageDraw, color: str) -> None:
    draw.line((4, 5, 20, 5), fill=color, width=2)
    draw.line((12, 5, 12, 20), fill=color, width=2)
    draw.line((8, 20, 16, 20), fill=color, width=2)


def _shape(draw: ImageDraw.ImageDraw, color: str) -> None:
    points = ((12, 2), (22, 12), (12, 22), (2, 12), (12, 2))
    draw.line(points, fill=color, width=2)


def _original_size(draw: ImageDraw.ImageDraw, color: str) -> None:
    draw.rectangle((2, 2, 21, 21), outline=color, width=2)
    draw.text((5, 7), "1:1", fill=color)


def _zoom_in(draw: ImageDraw.ImageDraw, color: str) -> None:
    draw.ellipse((2, 2, 16, 16), outline=color, width=2)
    draw.line((13, 13, 22, 22), fill=color, width=2)
    draw.line((9, 5, 9, 13), fill=color, width=2)
    draw.line((5, 9, 13, 9), fill=color, width=2)


def _zoom_out(draw: ImageDraw.ImageDraw, color: str) -> None:
    draw.ellipse((2, 2, 16, 16), outline=color, width=2)
    draw.line((13, 13, 22, 22), fill=color, width=2)
    draw.line((5, 9, 13, 9), fill=color, width=2)


def _snap(draw: ImageDraw.ImageDraw, color: str) -> None:
    draw.line((5, 3, 5, 13, 8, 17, 16, 17, 19, 13, 19, 3), fill=color, width=2)
    draw.line((5, 8, 19, 8), fill=color, width=2)
    draw.line((12, 17, 12, 22), fill=color, width=2)


_ICON_DRAWERS: dict[str, IconDrawer] = {
    "new_project": _new_project,
    "open": _open,
    "save": _save,
    "settings": _settings,
    "import": _import,
    "export": _export,
    "subtitles": _subtitles,
    "ai_cut": _ai_cut,
    "play": _play,
    "pause": _pause,
    "fit": _fit,
    "checkerboard": _checkerboard,
    "eyedropper": _eyedropper,
    "undo": _undo,
    "redo": _redo,
    "split": _split,
    "delete": _delete,
    "video": _video,
    "audio": _audio,
    "text": _text,
    "shape": _shape,
    "original_size": _original_size,
    "zoom_in": _zoom_in,
    "zoom_out": _zoom_out,
    "snap": _snap,
}


def create_icon(name: str, *, size: int = 16, color: str | None = None) -> ctk.CTkImage:
    drawer = _ICON_DRAWERS.get(name)
    if drawer is None:
        raise ValueError(f"Unknown UI icon: {name}")
    image = Image.new("RGBA", (24, 24), (0, 0, 0, 0))
    drawer(ImageDraw.Draw(image), color or COLORS["text_muted"])
    return ctk.CTkImage(light_image=image, dark_image=image, size=(size, size))


class Tooltip:
    def __init__(self, widget: tk.Misc, text: str, language: str) -> None:
        self.widget = widget
        self.text = text
        self.language = language
        self._after_id: str | None = None
        self._window: tk.Toplevel | None = None
        self._label: tk.Label | None = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress-1>", self._dismiss, add="+")
        widget.bind("<Destroy>", self._on_destroy, add="+")

    def set_language(self, language: str) -> None:
        self.language = language
        if self._label is not None and self._label.winfo_exists():
            self._label.configure(text=translate(self.text, language))

    def _schedule(self, _event: tk.Event) -> None:
        self._cancel_scheduled()
        self._after_id = self.widget.after(450, self._show)

    def _show(self) -> None:
        self._after_id = None
        if not self.widget.winfo_exists() or self._window is not None:
            return
        screen_width = self.widget.winfo_screenwidth()
        screen_height = self.widget.winfo_screenheight()
        x = min(self.widget.winfo_rootx() + 8, screen_width - 270)
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 5
        if y + 48 > screen_height:
            y = max(4, self.widget.winfo_rooty() - 42)

        window = tk.Toplevel(self.widget.winfo_toplevel())
        window.wm_overrideredirect(True)
        window.geometry(f"+{max(4, x)}+{y}")
        window.configure(background=COLORS["border"])
        label = tk.Label(
            window,
            text=translate(self.text, self.language),
            background=COLORS["surface_raised"],
            foreground=COLORS["text"],
            font=tk_font(FONT_SIZES["small"]),
            justify="left",
            padx=8,
            pady=5,
            wraplength=260,
        )
        label.pack(padx=1, pady=1)
        self._window = window
        self._label = label

    def _hide(self, event: tk.Event | None = None) -> None:
        if event is not None and self.widget.winfo_exists():
            left = self.widget.winfo_rootx()
            top = self.widget.winfo_rooty()
            if (
                left <= event.x_root < left + self.widget.winfo_width()
                and top <= event.y_root < top + self.widget.winfo_height()
            ):
                return
        self._dismiss()

    def _dismiss(self, _event: tk.Event | None = None) -> None:
        self._cancel_scheduled()
        if self._window is not None:
            try:
                self._window.destroy()
            except tk.TclError:
                pass
            self._window = None
            self._label = None

    def _cancel_scheduled(self) -> None:
        if self._after_id is None:
            return
        try:
            self.widget.after_cancel(self._after_id)
        except tk.TclError:
            pass
        self._after_id = None

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self.widget:
            self._dismiss()
