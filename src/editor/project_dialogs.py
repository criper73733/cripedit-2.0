from __future__ import annotations

from collections.abc import Callable
from fractions import Fraction
from tkinter import colorchooser, messagebox
from typing import Any

import customtkinter as ctk

from .localization import english_text, translate, translate_widget_tree
from .project_settings import (
    PRESET_CATEGORIES,
    PRESETS_BY_CATEGORY,
    PRESETS_BY_NAME,
    ExportSettings,
    ProjectSettings,
    as_fraction,
    dimensions_for_aspect,
)
from .theme import COLORS, FONT_SIZES, SPACING, ctk_font


class ProjectSettingsDialog(ctk.CTkToplevel):
    ASPECT_CHOICES = ("Auto", "16:9", "9:16", "1:1", "4:5", "Custom")
    SAMPLE_RATES = ("44100", "48000", "88200", "96000", "192000")

    def __init__(
        self,
        master: ctk.CTk,
        settings: ProjectSettings,
        is_new: bool,
        on_apply,
        *,
        language: str = "en",
    ) -> None:
        super().__init__(master)
        self.settings = settings
        self.is_new = is_new
        self.on_apply = on_apply
        self.language = language
        self.background_color = settings.background_color
        self.title(translate("New project" if is_new else "Project settings", self.language))
        self.geometry("510x690")
        self.resizable(False, False)
        self.configure(fg_color=COLORS["surface"])
        self.transient(master)
        self.grab_set()
        self._build_ui()

    def _build_ui(self) -> None:
        settings = self.settings
        panel = ctk.CTkScrollableFrame(self, fg_color="transparent")
        panel.pack(fill="both", expand=True, padx=SPACING["xl"], pady=14)
        self._label(panel, "Project name")
        self.name_entry = self._entry(panel, self.settings.project_name)

        preset = PRESETS_BY_NAME.get(self.settings.preset_name)
        category = preset.category if preset else "Custom"
        self._label(panel, "Preset category")
        self.category_menu = ctk.CTkOptionMenu(panel, values=list(PRESET_CATEGORIES), command=self._select_category)
        self.category_menu.set(category)
        self.category_menu.pack(fill="x", padx=4, pady=(0, 7))
        self._label(panel, "Format preset")
        preset_values = list(PRESETS_BY_CATEGORY.get(category, ("Custom",)))
        self.preset_menu = ctk.CTkOptionMenu(panel, values=preset_values, command=self._select_preset)
        self.preset_menu.set(self.settings.preset_name if self.settings.preset_name in preset_values else preset_values[0])
        self.preset_menu.pack(fill="x", padx=4, pady=(0, 7))

        dimensions = ctk.CTkFrame(panel, fg_color="transparent")
        dimensions.pack(fill="x", padx=4)
        self._label(dimensions, "Resolution")
        self.width_entry = self._entry(dimensions, str(self.settings.width), width=130)
        self.width_entry.pack(side="left", padx=(0, 6), pady=(0, 7))
        ctk.CTkLabel(dimensions, text="×").pack(side="left", padx=2)
        self.height_entry = self._entry(dimensions, str(self.settings.height), width=130)
        self.height_entry.pack(side="left", padx=6, pady=(0, 7))

        self._label(panel, "Aspect ratio")
        self.aspect_menu = ctk.CTkSegmentedButton(
            panel,
            values=list(self.ASPECT_CHOICES),
            command=self._select_aspect,
        )
        self.aspect_menu.pack(fill="x", padx=4, pady=(0, 4))
        initial_ratio = settings.aspect_ratio_label
        if initial_ratio in self.ASPECT_CHOICES:
            self.aspect_menu.set(initial_ratio)
        else:
            self.aspect_menu.set("Custom")
        ratios = ctk.CTkFrame(panel, fg_color="transparent")
        ratios.pack(fill="x", padx=4)
        settings_aspect = settings.aspect_ratio
        if settings_aspect is None:
            settings_aspect = Fraction(settings.width, settings.height)
        self.ratio_width_entry = self._entry(ratios, str(settings_aspect.numerator), width=90)
        self.ratio_width_entry.pack(side="left", pady=(2, 8))
        ctk.CTkLabel(ratios, text=":").pack(side="left", padx=8)
        self.ratio_height_entry = self._entry(ratios, str(settings_aspect.denominator), width=90)
        self.ratio_height_entry.pack(side="left", pady=(2, 8))

        self._label(panel, "Frame rate (FPS)")
        self.fps_entry = self._entry(panel, str(settings.fps))
        self._label(panel, "Background color")
        self.color_button = ctk.CTkButton(panel, text=self.background_color, fg_color=self.background_color, command=self._choose_color)
        self.color_button.pack(fill="x", padx=4, pady=(0, 7))
        self._label(panel, "Audio sample rate")
        self.sample_rate_menu = ctk.CTkOptionMenu(panel, values=list(self.SAMPLE_RATES))
        self.sample_rate_menu.set(str(settings.audio_sample_rate))
        self.sample_rate_menu.pack(fill="x", padx=4, pady=(0, 12))

        actions = ctk.CTkFrame(panel, fg_color="transparent")
        actions.pack(fill="x", padx=4, pady=(8, 0))
        ctk.CTkButton(actions, text="Cancel", command=self.destroy).pack(side="right", padx=(8, 0))
        ctk.CTkButton(actions, text="Create project" if self.is_new else "Apply settings", command=self._apply, fg_color=COLORS["accent"], hover_color=COLORS["accent_hover"], text_color=COLORS["accent_text"]).pack(side="right")
        translate_widget_tree(self, self.language)
        self.title(translate("New project" if self.is_new else "Project settings", self.language))

    def _select_preset(self, name: str) -> None:
        name = english_text(name)
        preset = PRESETS_BY_NAME.get(name)
        if preset is None:
            return
        self._set_entry(self.width_entry, preset.width)
        self._set_entry(self.height_entry, preset.height)
        self._set_entry(self.ratio_width_entry, preset.aspect_ratio.numerator)
        self._set_entry(self.ratio_height_entry, preset.aspect_ratio.denominator)
        self.aspect_menu.set(f"{preset.aspect_ratio.numerator}:{preset.aspect_ratio.denominator}")

    def _select_category(self, category: str) -> None:
        category = english_text(category)
        choices = list(PRESETS_BY_CATEGORY.get(category, ("Custom",)))
        localized_choices = [translate(choice, self.language) for choice in choices]
        self.preset_menu.configure(values=localized_choices)
        self.preset_menu.set(localized_choices[0])
        self._select_preset(choices[0])

    def _select_aspect(self, choice: str) -> None:
        choice = english_text(choice)
        if choice == "Custom":
            self.category_menu.set(translate("Custom", self.language))
            self.preset_menu.configure(values=[translate("Custom", self.language)])
            self.preset_menu.set(translate("Custom", self.language))
            return

        try:
            width, height = int(self.width_entry.get()), int(self.height_entry.get())
            if width <= 0 or height <= 0:
                raise ValueError("Resolution must be positive.")
            if choice == "Auto":
                aspect_ratio = Fraction(width, height)
            else:
                numerator, denominator = choice.split(":", 1)
                aspect_ratio = Fraction(int(numerator), int(denominator))
        except (ValueError, ZeroDivisionError) as exc:
            messagebox.showwarning(translate("Invalid project settings", self.language), str(exc), parent=self)
            return

        if choice != "Auto":
            width, height = dimensions_for_aspect(width, height, aspect_ratio)
            self._set_entry(self.width_entry, width)
            self._set_entry(self.height_entry, height)

        self._set_entry(self.ratio_width_entry, aspect_ratio.numerator)
        self._set_entry(self.ratio_height_entry, aspect_ratio.denominator)
        self.category_menu.set(translate("Custom", self.language))
        self.preset_menu.configure(values=[translate("Custom", self.language)])
        self.preset_menu.set(translate("Custom", self.language))

    def _choose_color(self) -> None:
        _rgb, color = colorchooser.askcolor(color=self.background_color, title="Project background")
        if color:
            self.background_color = color.lower()
            self.color_button.configure(text=self.background_color, fg_color=self.background_color)

    def _apply(self) -> None:
        try:
            width = int(self.width_entry.get())
            height = int(self.height_entry.get())
            fps = as_fraction(self.fps_entry.get().strip())
            ratio_choice = english_text(self.aspect_menu.get())
            if ratio_choice == "Auto":
                aspect_ratio = Fraction(width, height)
            elif ratio_choice == "Custom":
                aspect_ratio = Fraction(int(self.ratio_width_entry.get()), int(self.ratio_height_entry.get()))
            else:
                numerator, denominator = ratio_choice.split(":", 1)
                aspect_ratio = Fraction(int(numerator), int(denominator))
            settings = ProjectSettings(
                project_name=self.name_entry.get(),
                width=width,
                height=height,
                fps=fps,
                background_color=self.background_color,
                audio_sample_rate=int(self.sample_rate_menu.get()),
                aspect_ratio=aspect_ratio,
                preset_name=english_text(self.preset_menu.get()),
            )
        except (ValueError, ZeroDivisionError) as exc:
            messagebox.showwarning(translate("Invalid project settings", self.language), str(exc), parent=self)
            return
        self.on_apply(settings, self.is_new)
        self.destroy()

    @staticmethod
    def _label(parent: Any, text: str) -> None:
        ctk.CTkLabel(parent, text=text, text_color=COLORS["text_muted"], anchor="w").pack(fill="x", padx=SPACING["xs"], pady=(7, 3))

    @staticmethod
    def _entry(parent: Any, value: str, width: int | None = None) -> ctk.CTkEntry:
        entry = ctk.CTkEntry(parent, width=width) if width else ctk.CTkEntry(parent)
        entry.insert(0, value)
        if width is None:
            entry.pack(fill="x", padx=4, pady=(0, 7))
        return entry

    @staticmethod
    def _set_entry(entry: ctk.CTkEntry, value: int) -> None:
        entry.delete(0, "end")
        entry.insert(0, str(value))


class ExportSettingsDialog(ctk.CTkToplevel):
    def __init__(
        self,
        master: ctk.CTk,
        project_settings: ProjectSettings,
        on_export,
        *,
        language: str = "en",
    ) -> None:
        super().__init__(master)
        self.project_settings = project_settings
        self.on_export = on_export
        self.language = language
        self.title(translate("Export", self.language))
        self.geometry("440x560")
        self.resizable(False, False)
        self.configure(fg_color=COLORS["surface"])
        self.transient(master)
        self.grab_set()
        self._build_ui()

    def _build_ui(self) -> None:
        panel = ctk.CTkFrame(self, fg_color="transparent")
        panel.pack(fill="both", expand=True, padx=SPACING["2xl"], pady=18)
        ctk.CTkLabel(panel, text="PROJECT OUTPUT", text_color=COLORS["text_muted"], font=ctk_font(FONT_SIZES["small"], weight="bold")).pack(anchor="w", pady=(0, 5))
        ctk.CTkLabel(panel, text=f"{self.project_settings.width}×{self.project_settings.height}  ·  {self.project_settings.fps} FPS  ·  {self.project_settings.aspect_ratio_label}", font=ctk_font(FONT_SIZES["subheading"], weight="bold")).pack(anchor="w", pady=(0, 14))
        self.container_menu = self._menu(panel, "Container", ["mp4", "mov"], "mp4")
        self.video_codec_menu = self._menu(panel, "Video codec", ["H.264", "H.265"], "H.264")
        self.video_bitrate_entry = self._entry(panel, "Video bitrate", "12M")
        self.audio_codec_menu = self._menu(panel, "Audio codec", ["AAC", "ALAC", "PCM S16LE"], "AAC")
        self.audio_bitrate_entry = self._entry(panel, "Audio bitrate", "192k")
        ctk.CTkLabel(panel, text=f"Audio sample rate: {self.project_settings.audio_sample_rate} Hz", text_color=COLORS["text_subtle"]).pack(anchor="w", pady=(5, 15))
        ctk.CTkButton(panel, text="Choose destination and export", command=self._apply, fg_color=COLORS["accent"], hover_color=COLORS["accent_hover"], text_color=COLORS["accent_text"]).pack(fill="x", pady=(8, 0))
        translate_widget_tree(self, self.language)

    @staticmethod
    def _menu(parent: ctk.CTkFrame, label: str, values: list[str], selected: str) -> ctk.CTkOptionMenu:
        ctk.CTkLabel(parent, text=label, text_color=COLORS["text_muted"], anchor="w").pack(fill="x", pady=(7, 3))
        menu = ctk.CTkOptionMenu(parent, values=values)
        menu.set(selected)
        menu.pack(fill="x", pady=(0, 5))
        return menu

    @staticmethod
    def _entry(parent: ctk.CTkFrame, label: str, initial: str) -> ctk.CTkEntry:
        ctk.CTkLabel(parent, text=label, text_color=COLORS["text_muted"], anchor="w").pack(fill="x", pady=(7, 3))
        entry = ctk.CTkEntry(parent)
        entry.insert(0, initial)
        entry.pack(fill="x", pady=(0, 5))
        return entry

    def _apply(self) -> None:
        try:
            settings = ExportSettings(
                container=self.container_menu.get(),
                video_codec=self.video_codec_menu.get(),
                video_bitrate=self.video_bitrate_entry.get().strip(),
                audio_codec=self.audio_codec_menu.get(),
                audio_bitrate=self.audio_bitrate_entry.get().strip(),
            )
        except ValueError as exc:
            messagebox.showwarning(translate("Invalid export settings", self.language), str(exc), parent=self)
            return
        self.on_export(settings)
        self.destroy()


class ExportProgressDialog(ctk.CTkToplevel):
    def __init__(
        self,
        master: ctk.CTk,
        on_cancel: Callable[[], None],
        *,
        language: str = "en",
    ) -> None:
        super().__init__(master)
        self.language = language
        self.on_cancel = on_cancel
        self.cancel_requested = False
        self.title(translate("Export video", language))
        self.geometry("420x150")
        self.resizable(False, False)
        self.configure(fg_color=COLORS["surface"])
        self.transient(master)
        self.protocol("WM_DELETE_WINDOW", self._request_cancel)

        panel = ctk.CTkFrame(self, fg_color="transparent")
        panel.pack(fill="both", expand=True, padx=SPACING["xl"], pady=SPACING["lg"])
        self.status_label = ctk.CTkLabel(
            panel,
            text=translate("Exporting video...", language),
            anchor="w",
            text_color=COLORS["text"],
        )
        self.status_label.pack(fill="x", pady=(0, SPACING["sm"]))
        self.progress_bar = ctk.CTkProgressBar(
            panel,
            progress_color=COLORS["accent"],
        )
        self.progress_bar.pack(fill="x", pady=(0, SPACING["md"]))
        self.progress_bar.set(0)
        self.cancel_button = ctk.CTkButton(
            panel,
            text=translate("Cancel", language),
            command=self._request_cancel,
            width=100,
            fg_color=COLORS["surface_raised"],
            hover_color=COLORS["surface_hover"],
        )
        self.cancel_button.pack(side="right")

    def set_progress(self, progress: float) -> None:
        if self.cancel_requested:
            return
        value = min(1.0, max(0.0, progress))
        self.progress_bar.set(value)
        self.status_label.configure(
            text=f"{translate('Exporting video...', self.language)} {round(value * 100)}%"
        )

    def _request_cancel(self) -> None:
        if self.cancel_requested:
            return
        self.cancel_requested = True
        self.status_label.configure(text=translate("Cancelling export...", self.language))
        self.cancel_button.configure(state="disabled")
        self.on_cancel()