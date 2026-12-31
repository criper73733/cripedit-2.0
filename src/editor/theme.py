from __future__ import annotations

import customtkinter as ctk


COLORS = {
    "app_bg": "#0E1117",
    "surface": "#151B23",
    "surface_alt": "#1B232D",
    "surface_raised": "#222C38",
    "surface_hover": "#2A3542",
    "border": "#303B49",
    "grid": "#293441",
    "text": "#EEF2F6",
    "text_muted": "#AEB8C3",
    "text_subtle": "#8995A2",
    "accent": "#2CC985",
    "accent_hover": "#27B879",
    "accent_text": "#071810",
    "accent_soft": "#1B3A2D",
    "warning": "#E7B45D",
    "error": "#E87778",
    "video_track": "#3B8E6E",
    "audio_track": "#4C8FA6",
    "text_track": "#B88D4E",
    "shape_track": "#8F7048",
    "image_track": "#54834B",
    "clip_video": "#244E3D",
    "clip_image": "#344B31",
    "clip_audio": "#254756",
    "clip_text": "#5D4929",
    "clip_shape": "#59432E",
    "waveform": "#76D9AD",
    "handle_fill": "#F5F6EF",
    "handle_outline": "#40513F",
    "shadow": "#080B0F",
}

FONTS = {
    "ui": "DejaVu Sans",
    "mono": "DejaVu Sans Mono",
}

FONT_SIZES = {
    "detail": 7,
    "timeline": 8,
    "caption": 9,
    "small": 10,
    "timecode": 11,
    "body": 12,
    "subheading": 14,
    "heading": 17,
    "title": 23,
}

SPACING = {
    "xxs": 2,
    "xs": 4,
    "sm": 6,
    "md": 8,
    "lg": 12,
    "xl": 16,
    "2xl": 20,
    "3xl": 24,
}

RADII = {
    "none": 0,
    "xs": 4,
    "sm": 6,
    "md": 8,
    "lg": 12,
}


def ctk_font(size: int, *, weight: str = "normal", mono: bool = False) -> ctk.CTkFont:
    return ctk.CTkFont(
        family=FONTS["mono"] if mono else FONTS["ui"],
        size=size,
        weight=weight,
    )


def tk_font(size: int, *, weight: str = "normal", mono: bool = False) -> tuple[str, int, str]:
    return (FONTS["mono"] if mono else FONTS["ui"], size, weight)


def apply_ctk_theme() -> None:
    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("green")
    theme = ctk.ThemeManager.theme
    theme["CTkFont"]["family"] = FONTS["ui"]
    theme["CTkFont"]["size"] = FONT_SIZES["body"]

    widget_colors = {
        "CTkButton": {
            "fg_color": COLORS["surface_raised"],
            "hover_color": COLORS["surface_hover"],
            "text_color": COLORS["text"],
            "text_color_disabled": COLORS["text_subtle"],
        },
        "CTkOptionMenu": {
            "fg_color": COLORS["surface_raised"],
            "button_color": COLORS["surface_alt"],
            "button_hover_color": COLORS["surface_hover"],
            "text_color": COLORS["text"],
        },
        "CTkSegmentedButton": {
            "fg_color": COLORS["surface_alt"],
            "selected_color": COLORS["accent_soft"],
            "selected_hover_color": COLORS["surface_raised"],
            "unselected_color": COLORS["surface_alt"],
            "unselected_hover_color": COLORS["surface_hover"],
            "text_color": COLORS["text"],
        },
        "CTkSwitch": {
            "progress_color": COLORS["accent"],
            "button_color": COLORS["surface_raised"],
            "button_hover_color": COLORS["surface_hover"],
            "text_color": COLORS["text"],
        },
        "CTkSlider": {
            "progress_color": COLORS["accent"],
            "button_color": COLORS["accent"],
            "button_hover_color": COLORS["accent_hover"],
        },
        "CTkProgressBar": {
            "progress_color": COLORS["accent"],
        },
        "CTkEntry": {
            "fg_color": COLORS["surface_alt"],
            "border_color": COLORS["border"],
            "text_color": COLORS["text"],
            "placeholder_text_color": COLORS["text_subtle"],
        },
        "CTkTextbox": {
            "fg_color": COLORS["surface_alt"],
            "border_color": COLORS["border"],
            "text_color": COLORS["text"],
        },
    }
    for widget_name, properties in widget_colors.items():
        widget_theme = theme.get(widget_name)
        if widget_theme is None:
            continue
        for property_name, color in properties.items():
            current_value = widget_theme.get(property_name)
            widget_theme[property_name] = [color, color] if isinstance(current_value, list) else color
