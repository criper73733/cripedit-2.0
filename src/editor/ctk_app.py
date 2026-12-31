from __future__ import annotations

import os
import logging
import queue
import threading
import time
from collections import deque
from copy import deepcopy
from concurrent.futures import Future, ThreadPoolExecutor
from decimal import Decimal, InvalidOperation
from fractions import Fraction
import subprocess
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox

import customtkinter as ctk
from PIL import Image

from .audio_preview import AudioPreviewPlayer, build_audio_preview_command
from .ai_editing import KeepSegment, build_trimmed_project
from .ai_trim_dialog import AiTrimDialog
from .chroma_key import ChromaKeySettings
from .effects import (
    EFFECT_CATEGORIES,
    IMAGE_EFFECTS,
    TEXT_EFFECTS,
    VIDEO_EFFECTS,
    EffectInstance,
    category_for_effect,
    effect_export_supported,
)
from .exporter import ExportCancelledError, export_timeline
from .localization import LANGUAGES, english_text, translate, translate_widget_tree
from .media_probe import extract_audio_waveform, probe_media
from .project_dialogs import ExportProgressDialog, ExportSettingsDialog, ProjectSettingsDialog
from .project_settings import ExportSettings, ProjectSettings
from .preview_canvas import PreviewCanvas
from .preview_renderer import render_project_preview
from .timeline_canvas import TimelineCanvas
from .timeline_model import MediaAsset, MediaType, TimelineClip, TimelineProject, TimelineTrack, TransformState, new_id
from .transcription import TranscriptSegment
from .transcription_dialog import TranscriptionDialog
from .theme import COLORS, FONT_SIZES, FONTS, RADII, SPACING, apply_ctk_theme, ctk_font
from .ui_decoration import Tooltip, create_icon
from .video_decoder import DecodeEnd, DecodeFailure, DecodedFrame, VideoFrameDecoder


logger = logging.getLogger(__name__)


class CripeditWindow(ctk.CTk):
    def __init__(self) -> None:
        apply_ctk_theme()
        super().__init__()
        self.language = "en"
        self.tooltips: list[Tooltip] = []
        self.current_project_path: str | None = None
        self.transcription_dialog: TranscriptionDialog | None = None
        self.ai_trim_dialog: AiTrimDialog | None = None
        self.title("Cripedit Studio")
        self.geometry("1440x900")
        self.minsize(1120, 720)
        self.configure(fg_color=COLORS["app_bg"])

        self.project = TimelineProject(timeline_fps=Fraction(30))
        self.video_track = TimelineTrack("VIDEO 1", MediaType.VIDEO)
        self.video_overlay_track = TimelineTrack("VIDEO 2", MediaType.VIDEO)
        self.audio_track = TimelineTrack("AUDIO 1", MediaType.AUDIO)
        self.text_track = TimelineTrack("TEXT 1", MediaType.TEXT)
        self.project.add_track(self.video_track)
        self.project.add_track(self.video_overlay_track)
        self.project.add_track(self.audio_track)
        self.project.add_track(self.text_track)
        self.selected_clip_ids: list[str] = []
        self.media_buttons: list[ctk.CTkButton] = []
        self.media_panel_width = 225
        self.inspector_panel_width = 240
        self._panel_resize_state: tuple[str, int, int] | None = None
        self._media_drag_path: str | None = None
        self._media_drag_origin = (0, 0)
        self._media_drag_active = False
        self.preview_mode = "fit"
        self.chroma_preview_mode = "processed"
        self.checkerboard_enabled = False
        self.video_decoder: VideoFrameDecoder | None = None
        self.audio_preview_player: AudioPreviewPlayer | None = None
        self.decoder_clip_id: str | None = None
        self.decoder_timeline_frame: Fraction | None = None
        self.preview_render_times: deque[float] = deque(maxlen=120)
        self.clipboard_clip_id: str | None = None
        self.playing = False
        self.play_after_id: str | None = None
        self.playback_next_frame: Fraction | None = None
        self.playback_started_at: float | None = None
        self.playback_start_frame = Fraction(0)
        self.preview_resize_after_id: str | None = None
        self.preview_poll_after_id: str | None = None
        self.export_future: Future[None] | None = None
        self.export_cancel_event: threading.Event | None = None
        self.export_progress_queue: queue.Queue[float] = queue.Queue()
        self.export_progress_dialog: ExportProgressDialog | None = None
        self.preview_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cripedit-preview")
        self.preview_render_future: Future[tuple[Image.Image, Image.Image]] | None = None
        self.pending_preview_render: tuple[int, list[str], tuple, dict] | None = None
        self.preview_render_generation = 0
        self.preview_render_request: tuple[int, list[str], int] | None = None
        self.undo_stack: list[tuple[TimelineProject, list[str]]] = []
        self.redo_stack: list[tuple[TimelineProject, list[str]]] = []
        self.current_video_frame: Image.Image | None = None
        self.current_video_frame_clip_id: str | None = None
        self.current_video_frame_at: Fraction | None = None
        self._drag_history_started = False
        self._volume_drag_history_started = False
        self._chroma_drag_history_started = False

        self._build_ui()
        self.after_idle(self._show_preview_at_playhead)
        self.bind("<Control-o>", lambda _event: self.import_media())
        self.bind("<Control-e>", lambda _event: self.export_project())
        self.bind("<space>", lambda _event: self.toggle_playback())
        self.bind("<Delete>", lambda _event: self.remove_selected())
        self.bind("<Control-z>", lambda _event: self.undo())
        self.bind("<Control-y>", lambda _event: self.redo())
        self.bind("<Control-Shift-z>", lambda _event: self.redo())
        self.bind("<s>", self._split_shortcut)
        self.bind("<S>", self._split_shortcut)
        self.bind("<Control-s>", self._save_shortcut)
        self.bind("<Control-S>", self._save_shortcut)
        self.bind("<Control-c>", lambda _event: self.copy_selected())
        self.bind("<Control-v>", lambda _event: self.paste_clip())
        self.bind("<Escape>", lambda _event: self.preview_canvas.select(None))
        self.bind_all("<B1-Motion>", self._update_media_drag, add="+")
        self.bind_all("<ButtonRelease-1>", self._finish_media_drag, add="+")
        self.bind_all("<Left>", lambda event: self._nudge_selected(-1, 0, event))
        self.bind_all("<Right>", lambda event: self._nudge_selected(1, 0, event))
        self.bind_all("<Up>", lambda event: self._nudge_selected(0, -1, event))
        self.bind_all("<Down>", lambda event: self._nudge_selected(0, 1, event))
        self.preview_poll_after_id = self.after(16, self._poll_preview_jobs)

    def _split_shortcut(self, _event: tk.Event) -> str | None:
        if isinstance(self.focus_get(), (ctk.CTkEntry, ctk.CTkTextbox)):
            return None
        self.split_selected()
        return "break"

    def _save_shortcut(self, _event: tk.Event) -> str:
        self.save_project()
        return "break"

    def _poll_preview_jobs(self) -> None:
        if self.preview_render_future and self.preview_render_future.done():
            future = self.preview_render_future
            request = self.preview_render_request
            self.preview_render_future = None
            self.preview_render_request = None
            try:
                scene, source = future.result()
            except Exception as exc:
                logger.exception("Could not render the Preview frame")
                self.status_label.configure(text=f"Preview failed: {exc}")
            else:
                if request is not None and (
                    request[0] == self.preview_render_generation
                    or (self.playing and request[2] == id(self.project))
                ):
                    self.preview_canvas.configure(background=self.project.settings.background_color)
                    self.preview_canvas.set_scene(scene, request[1], source_image=source)
            self._start_pending_preview_render()
        if self.video_decoder and not self.playing:
            result = self.video_decoder.get_nowait()
            if isinstance(result, DecodedFrame):
                self._render_preview_frame(result, self.decoder_clip_id)
                self._close_video_decoder()
            elif isinstance(result, DecodeFailure):
                logger.error("%s", result.message)
                self.status_label.configure(text=f"{self.tr('Preview decode failed')}: {result.message}")
                self._close_video_decoder()
            elif isinstance(result, DecodeEnd):
                self._close_video_decoder()
        if self.audio_preview_player:
            audio_error = self.audio_preview_player.take_error()
            if audio_error:
                self.status_label.configure(text=audio_error)
        self.preview_poll_after_id = self.after(16, self._poll_preview_jobs)

    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self.grid_rowconfigure(2, minsize=300)

        header = ctk.CTkFrame(self, fg_color=COLORS["surface"], corner_radius=RADII["none"], height=62)
        header.grid(row=0, column=0, sticky="ew")
        header.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(header, text="Cripedit", font=ctk_font(FONT_SIZES["title"], weight="bold"), text_color=COLORS["text"]).grid(row=0, column=0, padx=(20, 10), pady=(10, 4))
        self.project_summary_label = ctk.CTkLabel(header, text=self._project_summary(), font=ctk_font(FONT_SIZES["small"], weight="bold"), text_color=COLORS["accent"])
        self.project_summary_label.grid(row=0, column=1, sticky="w", pady=(10, 4))
        self.language_label = ctk.CTkLabel(header, text="Language", text_color=COLORS["text_muted"])
        self.language_label.grid(row=0, column=2, padx=(5, 2), pady=(10, 4))
        self.language_menu = ctk.CTkOptionMenu(
            header,
            values=list(LANGUAGES),
            width=100,
            command=self._set_language,
        )
        self.language_menu.set("English")
        self.language_menu.grid(row=0, column=3, padx=(2, 20), pady=(10, 4))

        header_actions = ctk.CTkFrame(header, fg_color="transparent")
        header_actions.grid(row=1, column=0, columnspan=4, sticky="ew", padx=16, pady=(0, 9))
        new_project_button = ctk.CTkButton(
            header_actions,
            text="New project",
            image=create_icon("new_project"),
            compound="left",
            width=112,
            command=self.new_project,
        )
        new_project_button.pack(side="left", padx=3)
        self._add_tooltip(new_project_button, "Create a new project")
        open_button = ctk.CTkButton(
            header_actions,
            text="Open",
            image=create_icon("open"),
            compound="left",
            width=74,
            command=self.open_project,
        )
        open_button.pack(side="left", padx=3)
        self._add_tooltip(open_button, "Open an existing project")
        save_button = ctk.CTkButton(
            header_actions,
            text="Save",
            image=create_icon("save"),
            compound="left",
            width=76,
            command=self.save_project,
        )
        save_button.pack(side="left", padx=3)
        self._add_tooltip(save_button, "Save the current project")
        settings_button = ctk.CTkButton(
            header_actions,
            text="Project settings",
            image=create_icon("settings"),
            compound="left",
            width=134,
            command=self.open_project_settings,
        )
        settings_button.pack(side="left", padx=3)
        self._add_tooltip(settings_button, "Adjust project resolution, frame rate, and background")
        import_button = ctk.CTkButton(
            header_actions,
            text="Import media",
            image=create_icon("import"),
            compound="left",
            width=112,
            command=self.import_media,
        )
        import_button.pack(side="left", padx=3)
        self._add_tooltip(import_button, "Import video, audio, or image files")
        export_button = ctk.CTkButton(
            header_actions,
            text="Export",
            image=create_icon("export", color=COLORS["accent_text"]),
            compound="left",
            width=86,
            command=self.export_project,
            fg_color=COLORS["accent"],
            hover_color=COLORS["accent_hover"],
            text_color=COLORS["accent_text"],
        )
        export_button.pack(side="left", padx=(12, 3))
        self._add_tooltip(export_button, "Export the timeline to a video file")
        subtitles_button = ctk.CTkButton(
            header_actions,
            text="STT",
            image=create_icon("subtitles"),
            compound="left",
            width=76,
            command=self.open_transcription,
        )
        subtitles_button.pack(side="left", padx=3)
        self._add_tooltip(subtitles_button, "Create editable subtitles from audio")
        ai_cut_button = ctk.CTkButton(
            header_actions,
            text="AI Cut",
            image=create_icon("ai_cut", color=COLORS["accent_text"]),
            compound="left",
            width=88,
            command=self.open_ai_trim,
            fg_color=COLORS["accent"],
            hover_color=COLORS["accent_hover"],
            text_color=COLORS["accent_text"],
        )
        ai_cut_button.pack(side="left", padx=3)
        self._add_tooltip(ai_cut_button, "Let AI remove unwanted sections from the selected clip")

        workspace = ctk.CTkFrame(self, fg_color="transparent")
        self.workspace = workspace
        workspace.grid(row=1, column=0, sticky="nsew", padx=SPACING["lg"], pady=(SPACING["lg"], SPACING["md"]))
        workspace.grid_columnconfigure(0, minsize=self.media_panel_width, weight=0)
        workspace.grid_columnconfigure(1, minsize=8, weight=0)
        workspace.grid_columnconfigure(2, minsize=360, weight=1)
        workspace.grid_columnconfigure(3, minsize=8, weight=0)
        workspace.grid_columnconfigure(4, minsize=self.inspector_panel_width, weight=0)
        workspace.grid_rowconfigure(0, weight=1)

        library = ctk.CTkFrame(workspace, fg_color=COLORS["surface"], corner_radius=RADII["md"])
        library.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        library.grid_rowconfigure(2, weight=1)
        ctk.CTkLabel(library, text="MEDIA", text_color=COLORS["text_muted"], font=ctk_font(FONT_SIZES["small"], weight="bold")).grid(row=0, column=0, sticky="w", padx=14, pady=(14, 2))
        ctk.CTkLabel(library, text="Project files", font=ctk_font(FONT_SIZES["heading"], weight="bold")).grid(row=1, column=0, sticky="w", padx=14, pady=(0, 10))
        self.media_list = ctk.CTkScrollableFrame(library, fg_color=COLORS["surface_alt"], corner_radius=RADII["sm"])
        self.media_list.grid(row=2, column=0, sticky="nsew", padx=10, pady=(0, 10))
        self.media_empty_label = ctk.CTkLabel(
            self.media_list,
            text="Import media to populate your library.",
            text_color=COLORS["text_subtle"],
            justify="center",
            wraplength=180,
        )
        self.media_empty_label.pack(fill="both", expand=True, padx=10, pady=16)
        add_media_button = ctk.CTkButton(
            library,
            text="Add media",
            image=create_icon("import"),
            compound="left",
            command=self.import_media,
        )
        add_media_button.grid(row=3, column=0, sticky="ew", padx=10, pady=(0, 10))
        self._add_tooltip(add_media_button, "Add media to the project library")

        self.media_splitter = self._create_panel_splitter(workspace, "media")
        self.media_splitter.grid(row=0, column=1, sticky="ns")
        center = ctk.CTkFrame(workspace, fg_color=COLORS["app_bg"], corner_radius=RADII["md"])
        center.grid(row=0, column=2, sticky="nsew")
        center.bind("<Configure>", self._schedule_preview_resize)
        center.grid_rowconfigure(0, weight=1)
        center.grid_columnconfigure(0, weight=1)
        preview_host = ctk.CTkFrame(center, fg_color=self.project.settings.background_color, corner_radius=RADII["xs"])
        self.new_method2(preview_host)
        preview_host.grid_rowconfigure(0, weight=1)
        preview_host.grid_columnconfigure(0, weight=1)
        self.new_method(preview_host)
        self.preview_canvas.grid(row=0, column=0, sticky="nsew")
        self.preview_empty_label = ctk.CTkLabel(
            preview_host,
            text="Import media, then add a clip to preview.",
            text_color=COLORS["text_subtle"],
            justify="center",
            wraplength=320,
            fg_color="transparent",
        )
        self.preview_empty_label.place(relx=0.5, rely=0.5, anchor="center")
        preview_xscroll = ctk.CTkScrollbar(preview_host, orientation="horizontal", command=self.preview_canvas.xview)
        preview_xscroll.grid(row=1, column=0, sticky="ew")
        preview_yscroll = ctk.CTkScrollbar(preview_host, orientation="vertical", command=self.preview_canvas.yview)
        preview_yscroll.grid(row=0, column=1, sticky="ns")
        self.preview_canvas.configure(xscrollcommand=preview_xscroll.set, yscrollcommand=preview_yscroll.set)
        controls = ctk.CTkFrame(center, fg_color="transparent")
        controls.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 12))
        playback_controls = ctk.CTkFrame(controls, fg_color="transparent")
        playback_controls.pack(fill="x")
        preview_options = ctk.CTkFrame(controls, fg_color=COLORS["surface"], corner_radius=RADII["sm"])
        preview_options.pack(fill="x", pady=(5, 0))
        self.play_icon = create_icon("play")
        self.pause_icon = create_icon("pause")
        self.play_button = ctk.CTkButton(
            playback_controls,
            text="Play",
            image=self.play_icon,
            compound="left",
            width=82,
            command=self.toggle_playback,
        )
        self.play_button.pack(side="left")
        self._add_tooltip(self.play_button, "Play or pause the preview (Space)")
        fit_button = ctk.CTkButton(
            playback_controls,
            text="Fit to Window",
            image=create_icon("fit"),
            compound="left",
            width=120,
            command=lambda: self.set_preview_mode("fit"),
        )
        fit_button.pack(side="left", padx=(8, 3))
        self._add_tooltip(fit_button, "Fit the preview to the panel")
        original_size_button = ctk.CTkButton(
            playback_controls,
            text="Original Size",
            image=create_icon("original_size"),
            compound="left",
            width=114,
            command=lambda: self.set_preview_mode("original"),
        )
        original_size_button.pack(side="left", padx=3)
        self._add_tooltip(original_size_button, "Show the preview at original size")
        self.time_label = ctk.CTkLabel(playback_controls, text="00:00.00 / 00:00.00", font=ctk_font(FONT_SIZES["timecode"], mono=True))
        self.time_label.pack(side="right", padx=8)
        self.checkerboard_button = ctk.CTkButton(
            preview_options,
            text="Checkerboard",
            image=create_icon("checkerboard"),
            compound="left",
            width=110,
            command=self.toggle_checkerboard,
        )
        self.checkerboard_button.pack(side="left", padx=(4, 1), pady=4)
        self._add_tooltip(self.checkerboard_button, "Toggle the checkerboard transparency background")
        self.chroma_preview_segment = ctk.CTkSegmentedButton(preview_options, values=["Processed", "Original"], command=self.set_chroma_preview_mode, width=135)
        self.chroma_preview_segment.set("Processed")
        self.chroma_preview_segment.pack(side="left", padx=1, pady=4)
        self.key_color_pick_button = ctk.CTkButton(
            preview_options,
            text="Pick key color",
            image=create_icon("eyedropper"),
            compound="left",
            width=112,
            command=self.begin_key_color_pick,
        )
        self.key_color_pick_button.pack(side="left", padx=1, pady=4)
        self._add_tooltip(self.key_color_pick_button, "Pick a chroma key color from the preview")
        self.source_fps_label = ctk.CTkLabel(
            preview_options,
            text="Source FPS: —",
            text_color=COLORS["text_subtle"],
            font=ctk_font(FONT_SIZES["caption"]),
        )
        self.source_fps_label.pack(side="right", padx=(1, 4))
        self.preview_fps_label = ctk.CTkLabel(
            preview_options,
            text="Preview FPS: 0.0",
            text_color=COLORS["text_subtle"],
            font=ctk_font(FONT_SIZES["caption"]),
        )
        self.preview_fps_label.pack(side="right", padx=1)

        self.inspector_splitter = self._create_panel_splitter(workspace, "inspector")
        self.inspector_splitter.grid(row=0, column=3, sticky="ns")
        inspector = ctk.CTkFrame(workspace, fg_color=COLORS["surface"], corner_radius=RADII["md"])
        inspector.grid(row=0, column=4, sticky="nsew", padx=(10, 0))
        inspector.grid_columnconfigure(0, weight=1)
        inspector.grid_rowconfigure(1, weight=1)
        tabs = ctk.CTkFrame(inspector, fg_color="transparent")
        tabs.grid(row=0, column=0, sticky="ew", padx=6, pady=(7, 3))
        for column in range(3):
            tabs.grid_columnconfigure(column, weight=1)
        inspector_sections = ("Clip", "Transform", "Audio", "Chroma", "Text", "Effects")
        self.inspector_pages: dict[str, ctk.CTkScrollableFrame] = {}
        self.inspector_tab_buttons: dict[str, ctk.CTkButton] = {}
        for index, section in enumerate(inspector_sections):
            button = ctk.CTkButton(
                tabs,
                text=section,
                width=68,
                height=28,
                font=ctk_font(FONT_SIZES["small"], weight="bold"),
                command=lambda selected=section: self._show_inspector_page(selected),
            )
            button.grid(row=index // 3, column=index % 3, sticky="ew", padx=2, pady=2)
            self.inspector_tab_buttons[section] = button
            page = ctk.CTkScrollableFrame(inspector, fg_color=COLORS["surface"], corner_radius=RADII["none"])
            page.grid(row=1, column=0, sticky="nsew")
            self.inspector_pages[section] = page

        clip_page = self.inspector_pages["Clip"]
        ctk.CTkLabel(clip_page, text="CLIP", text_color=COLORS["text_muted"], font=ctk_font(FONT_SIZES["small"], weight="bold")).pack(anchor="w", padx=14, pady=(10, 2))
        ctk.CTkLabel(clip_page, text="Selection", font=ctk_font(FONT_SIZES["heading"], weight="bold")).pack(anchor="w", padx=14, pady=(0, 10))
        self.clip_name_label = ctk.CTkLabel(clip_page, text="No clip selected", text_color=COLORS["text_muted"], wraplength=200, justify="left")
        self.clip_name_label.pack(anchor="w", padx=14, pady=(0, 12))
        self.trim_start_entry = self._labeled_entry(clip_page, "Timeline start (seconds)", "0.00")
        self.trim_end_entry = self._labeled_entry(clip_page, "Timeline end (seconds)", "0.00")
        self.duration_entry = self._labeled_entry(clip_page, "Duration (seconds)", "0.00")
        ctk.CTkButton(clip_page, text="Apply trim", command=self.apply_trim).pack(fill="x", padx=12, pady=(8, 8))
        self.speed_entry = self._labeled_entry(clip_page, "Playback speed (×)", "1.00")
        ctk.CTkButton(clip_page, text="Apply speed", command=self.apply_speed).pack(fill="x", padx=12, pady=(8, 8))
        ctk.CTkButton(clip_page, text="Split at playhead", command=self.split_selected).pack(fill="x", padx=12, pady=4)
        ctk.CTkButton(clip_page, text="Remove selected", command=self.remove_selected).pack(fill="x", padx=12, pady=4)
        self.inspector_status = ctk.CTkLabel(clip_page, text="Frame-accurate timeline", text_color=COLORS["text_subtle"], wraplength=200, justify="left")
        self.inspector_status.pack(anchor="w", padx=14, pady=(12, 10))

        transform_page = self.inspector_pages["Transform"]
        ctk.CTkLabel(transform_page, text="TRANSFORM", text_color=COLORS["text_muted"], font=ctk_font(FONT_SIZES["small"], weight="bold")).pack(anchor="w", padx=14, pady=(10, 4))
        self.transform_x_entry = self._labeled_entry(transform_page, "X position (px)", "960")
        self.transform_y_entry = self._labeled_entry(transform_page, "Y position (px)", "540")
        self.transform_width_entry = self._labeled_entry(transform_page, "Width (px)", "1920")
        self.transform_height_entry = self._labeled_entry(transform_page, "Height (px)", "1080")
        self.transform_rotation_entry = self._labeled_entry(transform_page, "Rotation (degrees)", "0")
        self.transform_opacity_entry = self._labeled_entry(transform_page, "Opacity (0–1)", "1")
        self.transform_scale_x_entry = self._labeled_entry(transform_page, "Scale X", "1")
        self.transform_scale_y_entry = self._labeled_entry(transform_page, "Scale Y", "1")
        ctk.CTkButton(transform_page, text="Apply transform", command=self.apply_transform).pack(fill="x", padx=12, pady=(8, 8))

        audio_page = self.inspector_pages["Audio"]
        self.detach_audio_button = ctk.CTkButton(audio_page, text="Detach embedded audio", command=self.detach_selected_audio)
        self.detach_audio_button.pack(fill="x", padx=12, pady=(8, 8))
        ctk.CTkLabel(audio_page, text="Audio volume", text_color=COLORS["text_subtle"], font=ctk_font(FONT_SIZES["small"])).pack(anchor="w", padx=14, pady=(10, 2))
        self.volume_slider = ctk.CTkSlider(audio_page, from_=0, to=2, number_of_steps=40, command=self._on_volume_change)
        self.volume_slider.set(1)
        self.volume_slider.pack(fill="x", padx=12, pady=(2, 6))
        self.volume_slider.bind("<ButtonPress-1>", self._begin_volume_drag, add="+")
        self.volume_slider.bind("<ButtonRelease-1>", self._end_volume_drag, add="+")
        ctk.CTkLabel(audio_page, text="Noise reduction", text_color=COLORS["text_subtle"], font=ctk_font(FONT_SIZES["small"])).pack(anchor="w", padx=14, pady=(8, 2))
        self.noise_reduction_slider = ctk.CTkSlider(audio_page, from_=0, to=100, number_of_steps=100, command=self._on_noise_reduction_change)
        self.noise_reduction_slider.set(0)
        self.noise_reduction_slider.pack(fill="x", padx=12, pady=(2, 6))
        self.noise_reduction_slider.bind("<ButtonPress-1>", self._begin_volume_drag, add="+")
        self.noise_reduction_slider.bind("<ButtonRelease-1>", self._end_volume_drag, add="+")
        self.fade_in_entry = self._labeled_entry(audio_page, "Fade in (seconds)", "0.00")
        self.fade_out_entry = self._labeled_entry(audio_page, "Fade out (seconds)", "0.00")
        ctk.CTkButton(audio_page, text="Apply audio fades", command=self.apply_audio_fades).pack(fill="x", padx=12, pady=(8, 8))

        chroma_page = self.inspector_pages["Chroma"]
        ctk.CTkLabel(chroma_page, text="CHROMA KEY", text_color=COLORS["text_muted"], font=ctk_font(FONT_SIZES["small"], weight="bold")).pack(anchor="w", padx=14, pady=(10, 4))
        self.chroma_enabled_var = ctk.BooleanVar(value=False)
        self.chroma_enabled_switch = ctk.CTkSwitch(chroma_page, text="Enable chroma key", variable=self.chroma_enabled_var, command=self.apply_chroma_key_controls)
        self.chroma_enabled_switch.pack(anchor="w", padx=12, pady=5)
        self.key_color_preset = ctk.CTkOptionMenu(chroma_page, values=["Green Screen", "Blue Screen", "Custom"], command=self._select_chroma_preset)
        self.key_color_preset.set("Green Screen")
        self.key_color_preset.pack(fill="x", padx=12, pady=4)
        self.key_color_value = "#00ff00"
        self.key_color_button = ctk.CTkButton(
            chroma_page,
            text=f"Key {self.key_color_value}",
            fg_color=self.key_color_value,
            command=self.choose_key_color,
        )
        self.key_color_button.pack(fill="x", padx=12, pady=4)
        self.chroma_sliders: dict[str, ctk.CTkSlider] = {}
        self.chroma_sliders["tolerance"] = self._labeled_slider(chroma_page, "Tolerance", 0.2, "tolerance")
        self.chroma_sliders["similarity"] = self._labeled_slider(chroma_page, "Similarity", 0.25, "similarity")
        self.chroma_sliders["edge_softness"] = self._labeled_slider(chroma_page, "Edge softness", 0.2, "edge_softness")
        self.chroma_sliders["feather"] = self._labeled_slider(chroma_page, "Feather", 0.0, "feather")
        self.chroma_sliders["spill_suppression"] = self._labeled_slider(chroma_page, "Spill suppression", 0.5, "spill_suppression")
        self.chroma_sliders["opacity"] = self._labeled_slider(chroma_page, "Keyed clip opacity", 1.0, "opacity")
        self.chroma_sliders["edge_cleanup"] = self._labeled_slider(chroma_page, "Edge cleanup", 0.0, "edge_cleanup")
        for slider in self.chroma_sliders.values():
            slider.bind("<ButtonPress-1>", self._begin_chroma_drag, add="+")
            slider.bind("<ButtonRelease-1>", self._end_chroma_drag, add="+")
        text_page = self.inspector_pages["Text"]
        ctk.CTkLabel(text_page, text="TEXT STYLE", text_color=COLORS["text_muted"], font=ctk_font(FONT_SIZES["small"], weight="bold")).pack(anchor="w", padx=14, pady=(10, 4))
        self.text_content_box = ctk.CTkTextbox(text_page, height=64)
        self.text_content_box.pack(fill="x", padx=12, pady=4)
        self.font_family_entry = self._labeled_entry(text_page, "Font family", FONTS["ui"])
        self.font_size_entry = self._labeled_entry(text_page, "Font size", "64")
        color_controls = ctk.CTkFrame(text_page, fg_color="transparent")
        color_controls.pack(fill="x", padx=8, pady=5)
        self.text_color = "#ffffff"
        self.background_color = "#000000"
        self.text_color_button = ctk.CTkButton(color_controls, text="Text color", command=self.choose_text_color, width=100)
        self.text_color_button.pack(side="left", expand=True, fill="x", padx=3)
        self.background_color_button = ctk.CTkButton(color_controls, text="Background", command=self.choose_background_color, width=100)
        self.background_color_button.pack(side="left", expand=True, fill="x", padx=3)
        ctk.CTkLabel(text_page, text="Text opacity", text_color=COLORS["text_subtle"], font=ctk_font(FONT_SIZES["small"])).pack(anchor="w", padx=14, pady=(7, 2))
        self.text_opacity_slider = ctk.CTkSlider(text_page, from_=0, to=1, number_of_steps=100)
        self.text_opacity_slider.set(1)
        self.text_opacity_slider.pack(fill="x", padx=12, pady=(2, 6))
        ctk.CTkLabel(text_page, text="Alignment", text_color=COLORS["text_subtle"], font=ctk_font(FONT_SIZES["small"])).pack(anchor="w", padx=14, pady=(5, 2))
        self.text_alignment_menu = ctk.CTkOptionMenu(text_page, values=["left", "center", "right"])
        self.text_alignment_menu.set("center")
        self.text_alignment_menu.pack(fill="x", padx=12, pady=(2, 6))
        self.text_x_slider = self._position_slider(text_page, "Horizontal position")
        self.text_y_slider = self._position_slider(text_page, "Vertical position")
        ctk.CTkButton(text_page, text="Apply text style", command=self.apply_text_style).pack(fill="x", padx=12, pady=(8, 8))

        effects_page = self.inspector_pages["Effects"]
        ctk.CTkLabel(effects_page, text="EFFECTS", text_color=COLORS["text_muted"], font=ctk_font(FONT_SIZES["small"], weight="bold")).pack(anchor="w", padx=12, pady=(10, 4))
        self.effect_media_menu = ctk.CTkOptionMenu(
            effects_page,
            values=["Video", "Text", "Image"],
            command=self._set_effect_media_category,
        )
        self.effect_media_menu.set("Video")
        self.effect_media_menu.pack(fill="x", padx=10, pady=4)
        self.effect_search_entry = ctk.CTkEntry(effects_page, placeholder_text="Search effects")
        self.effect_search_entry.pack(fill="x", padx=10, pady=4)
        self.effect_search_entry.bind("<KeyRelease>", lambda _event: self._refresh_effect_panel())
        self.effect_category_menu = ctk.CTkOptionMenu(
            effects_page,
            values=["All"],
            command=lambda _value: self._refresh_effect_panel(),
        )
        self.effect_category_menu.set("All")
        self.effect_category_menu.pack(fill="x", padx=10, pady=4)
        self.effect_browser = ctk.CTkScrollableFrame(effects_page, height=180, fg_color=COLORS["surface_alt"])
        self.effect_browser.pack(fill="x", padx=8, pady=5)
        ctk.CTkLabel(effects_page, text="Applied to selected clip", text_color=COLORS["text_muted"], font=ctk_font(FONT_SIZES["small"], weight="bold")).pack(anchor="w", padx=12, pady=(8, 2))
        self.applied_effects_frame = ctk.CTkScrollableFrame(effects_page, height=210, fg_color=COLORS["surface_alt"])
        self.applied_effects_frame.pack(fill="both", expand=True, padx=8, pady=4)
        effects_actions = ctk.CTkFrame(effects_page, fg_color="transparent")
        effects_actions.pack(fill="x", padx=8, pady=(2, 8))
        ctk.CTkButton(effects_actions, text="Reset all", command=self._reset_effects).pack(side="left", expand=True, fill="x", padx=2)
        ctk.CTkButton(effects_actions, text="Remove all", command=self._remove_all_effects).pack(side="left", expand=True, fill="x", padx=2)
        self._set_effect_media_category("Video")
        self._show_inspector_page("Clip")

        timeline_panel = ctk.CTkFrame(self, fg_color=COLORS["surface"], corner_radius=RADII["md"])
        timeline_panel.grid(row=2, column=0, sticky="nsew", padx=14, pady=(0, 8))
        timeline_panel.grid_columnconfigure(0, weight=1)
        timeline_panel.grid_rowconfigure(1, weight=1)
        toolbar = ctk.CTkFrame(timeline_panel, fg_color="transparent")
        toolbar.grid(row=0, column=0, sticky="ew", padx=10, pady=(8, 4))
        edit_toolbar = ctk.CTkFrame(toolbar, fg_color="transparent")
        edit_toolbar.pack(fill="x")
        track_toolbar = ctk.CTkFrame(toolbar, fg_color="transparent")
        track_toolbar.pack(fill="x", pady=(3, 0))
        ctk.CTkLabel(edit_toolbar, text="TIMELINE", font=ctk_font(FONT_SIZES["small"], weight="bold"), text_color=COLORS["text_muted"]).pack(side="left", padx=(4, 12))
        add_text_clip_button = ctk.CTkButton(
            edit_toolbar,
            text="+ Text clip",
            image=create_icon("text"),
            compound="left",
            width=112,
            command=self.add_text_clip,
        )
        add_text_clip_button.pack(side="left", padx=3)
        self._add_tooltip(add_text_clip_button, "Add a text clip to the timeline")
        add_shape_clip_button = ctk.CTkButton(
            edit_toolbar,
            text="+ Shape",
            image=create_icon("shape"),
            compound="left",
            width=92,
            command=self.add_shape_clip,
        )
        add_shape_clip_button.pack(side="left", padx=3)
        self._add_tooltip(add_shape_clip_button, "Add a shape clip to the timeline")
        undo_button = ctk.CTkButton(
            edit_toolbar,
            text="Undo",
            image=create_icon("undo"),
            compound="left",
            width=76,
            command=self.undo,
        )
        undo_button.pack(side="left", padx=(10, 3))
        self._add_tooltip(undo_button, "Undo the last edit (Ctrl+Z)")
        redo_button = ctk.CTkButton(
            edit_toolbar,
            text="Redo",
            image=create_icon("redo"),
            compound="left",
            width=76,
            command=self.redo,
        )
        redo_button.pack(side="left", padx=3)
        self._add_tooltip(redo_button, "Redo the last undone edit (Ctrl+Y)")
        split_button = ctk.CTkButton(
            edit_toolbar,
            text="Split",
            image=create_icon("split"),
            compound="left",
            width=78,
            command=self.split_selected,
        )
        split_button.pack(side="left", padx=(12, 3))
        self._add_tooltip(split_button, "Split selected clips at the playhead (S)")
        delete_button = ctk.CTkButton(
            edit_toolbar,
            text="Delete",
            image=create_icon("delete"),
            compound="left",
            width=82,
            command=self.remove_selected,
        )
        delete_button.pack(side="left", padx=3)
        self._add_tooltip(delete_button, "Delete selected clips")
        self.snap_toggle_button = ctk.CTkButton(
            edit_toolbar,
            text="Snap: on",
            image=create_icon("snap"),
            compound="left",
            width=78,
            fg_color=COLORS["accent_soft"],
            hover_color=COLORS["surface_hover"],
            command=self._toggle_timeline_snap,
        )
        self.snap_toggle_button.pack(side="left", padx=3)
        self._add_tooltip(self.snap_toggle_button, "Toggle snapping to the playhead and clip edges")
        add_video_track_button = ctk.CTkButton(
            track_toolbar,
            text="+ VIDEO",
            image=create_icon("video"),
            compound="left",
            width=88,
            command=self.add_video_track,
        )
        add_video_track_button.pack(side="left", padx=(4, 3))
        self._add_tooltip(add_video_track_button, "Add a video track")
        add_audio_track_button = ctk.CTkButton(
            track_toolbar,
            text="+ AUDIO",
            image=create_icon("audio"),
            compound="left",
            width=88,
            command=self.add_audio_track,
        )
        add_audio_track_button.pack(side="left", padx=3)
        self._add_tooltip(add_audio_track_button, "Add an audio track")
        add_text_track_button = ctk.CTkButton(
            track_toolbar,
            text="+ TEXT",
            image=create_icon("text"),
            compound="left",
            width=82,
            command=self.add_text_track,
        )
        add_text_track_button.pack(side="left", padx=3)
        self._add_tooltip(add_text_track_button, "Add a text track")
        ctk.CTkLabel(track_toolbar, text="VIDEO LANE", text_color=COLORS["text_subtle"], font=ctk_font(FONT_SIZES["caption"], weight="bold")).pack(side="left", padx=(10, 3))
        self.video_track_menu = ctk.CTkOptionMenu(
            track_toolbar,
            values=["VIDEO 1", "VIDEO 2"],
            width=100,
        )
        self.video_track_menu.set("VIDEO 2")
        self.video_track_menu.pack(side="left", padx=3, pady=2)
        ctk.CTkLabel(track_toolbar, text="AUDIO", text_color=COLORS["text_subtle"], font=ctk_font(FONT_SIZES["caption"], weight="bold")).pack(side="left", padx=(8, 3))
        self.audio_track_menu = ctk.CTkOptionMenu(track_toolbar, values=["AUDIO 1"], width=92)
        self.audio_track_menu.set("AUDIO 1")
        self.audio_track_menu.pack(side="left", padx=3, pady=2)
        ctk.CTkLabel(track_toolbar, text="TEXT", text_color=COLORS["text_subtle"], font=ctk_font(FONT_SIZES["caption"], weight="bold")).pack(side="left", padx=(8, 3))
        self.text_track_menu = ctk.CTkOptionMenu(track_toolbar, values=["TEXT 1"], width=82)
        self.text_track_menu.set("TEXT 1")
        self.text_track_menu.pack(side="left", padx=3, pady=2)
        snap_after_head_button = ctk.CTkButton(
            track_toolbar,
            text="Snap after head",
            image=create_icon("snap"),
            compound="left",
            width=112,
            command=self.snap_selected_after_head_video,
        )
        snap_after_head_button.pack(side="left", padx=3, pady=2)
        self._add_tooltip(snap_after_head_button, "Move the selected clip after the playhead")
        zoom_out_button = ctk.CTkButton(
            track_toolbar,
            text="",
            image=create_icon("zoom_out"),
            width=34,
            command=lambda: self.timeline_canvas.set_zoom(self.timeline_canvas.zoom / 1.2),
        )
        zoom_out_button.pack(side="right", padx=(3, 5), pady=2)
        self._add_tooltip(zoom_out_button, "Zoom out on the timeline")
        zoom_in_button = ctk.CTkButton(
            track_toolbar,
            text="",
            image=create_icon("zoom_in"),
            width=34,
            command=lambda: self.timeline_canvas.set_zoom(self.timeline_canvas.zoom * 1.2),
        )
        zoom_in_button.pack(side="right", padx=3, pady=2)
        self._add_tooltip(zoom_in_button, "Zoom in on the timeline")
        ctk.CTkLabel(track_toolbar, text="ZOOM", text_color=COLORS["text_subtle"], font=ctk_font(FONT_SIZES["caption"], weight="bold")).pack(side="right", padx=5)

        canvas_frame = ctk.CTkFrame(timeline_panel, fg_color=COLORS["app_bg"], corner_radius=RADII["xs"])
        canvas_frame.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 8))
        canvas_frame.grid_columnconfigure(0, weight=1)
        canvas_frame.grid_rowconfigure(0, weight=1)
        self.timeline_canvas = TimelineCanvas(
            canvas_frame,
            self.project,
            on_change=self._on_timeline_change,
            height=205,
            xscrollincrement=18,
            yscrollincrement=18,
        )
        self.timeline_canvas.grid(row=0, column=0, sticky="nsew")
        horizontal_scrollbar = ctk.CTkScrollbar(
            canvas_frame,
            orientation="horizontal",
            command=self.timeline_canvas.xview,
        )
        horizontal_scrollbar.grid(row=1, column=0, sticky="ew")
        vertical_scrollbar = ctk.CTkScrollbar(
            canvas_frame,
            orientation="vertical",
            command=self.timeline_canvas.yview,
        )
        vertical_scrollbar.grid(row=0, column=1, sticky="ns")
        self.timeline_canvas.configure(
            xscrollcommand=horizontal_scrollbar.set,
            yscrollcommand=vertical_scrollbar.set,
        )

        self.status_label = ctk.CTkLabel(self, text="Ready  ·  Editing stays on this computer", anchor="w", text_color=COLORS["text_subtle"])
        self.status_label.grid(row=3, column=0, sticky="ew", padx=18, pady=(0, 5))
        self._set_language("English")

    def _create_panel_splitter(self, parent: ctk.CTkFrame, panel: str) -> tk.Frame:
        splitter = tk.Frame(
            parent,
            width=8,
            background=COLORS["border"],
            cursor="sb_h_double_arrow",
            borderwidth=0,
            highlightthickness=0,
        )
        splitter.grid_propagate(False)
        splitter.bind("<ButtonPress-1>", lambda event: self._start_panel_resize(event, panel))
        splitter.bind("<B1-Motion>", lambda event: self._resize_panel(event, panel))
        splitter.bind("<ButtonRelease-1>", self._finish_panel_resize)
        splitter.bind("<Enter>", lambda _event: splitter.configure(background=COLORS["accent"]))
        splitter.bind("<Leave>", lambda _event: splitter.configure(background=COLORS["border"]))
        return splitter

    def _toggle_timeline_snap(self) -> None:
        enabled = not self.timeline_canvas.snap_enabled
        self.timeline_canvas.set_snap_enabled(enabled)
        label = "Snap: on" if enabled else "Snap: off"
        self.snap_toggle_button.configure(
            text=self.tr(label),
            fg_color=COLORS["accent_soft"] if enabled else COLORS["surface_raised"],
        )

    def _start_panel_resize(self, event: tk.Event, panel: str) -> str:
        width = self.media_panel_width if panel == "media" else self.inspector_panel_width
        self._panel_resize_state = (panel, event.x_root, width)
        return "break"

    def _resize_panel(self, event: tk.Event, panel: str) -> str | None:
        if self._panel_resize_state is None:
            return None
        active_panel, start_x, start_width = self._panel_resize_state
        if active_panel != panel:
            return None
        delta = event.x_root - start_x
        if panel == "media":
            self.media_panel_width = min(420, max(180, start_width + delta))
            self.workspace.grid_columnconfigure(0, minsize=self.media_panel_width)
        else:
            self.inspector_panel_width = min(400, max(210, start_width - delta))
            self.workspace.grid_columnconfigure(4, minsize=self.inspector_panel_width)
        return "break"

    def _finish_panel_resize(self, _event: tk.Event) -> str:
        self._panel_resize_state = None
        return "break"

    def new_method2(self, preview_host):
        preview_host.grid(row=0, column=0, sticky="nsew", padx=12, pady=12)

    def new_method(self, preview_host):
        self.preview_canvas = PreviewCanvas(
            preview_host,
            self.project,
            on_selection=self._on_preview_selection,
            on_transform=self._on_preview_transform,
            on_color_pick=self._on_key_color_picked,
            on_text_edit=self._edit_text_from_preview,
            background=self.project.settings.background_color,
        )

    @staticmethod
    def _labeled_entry(parent: ctk.CTkFrame | ctk.CTkScrollableFrame, label: str, initial_value: str) -> ctk.CTkEntry:
        ctk.CTkLabel(parent, text=label, text_color=COLORS["text_subtle"], font=ctk_font(FONT_SIZES["small"])).pack(anchor="w", padx=14, pady=(6, 3))
        entry = ctk.CTkEntry(parent)
        entry.insert(0, initial_value)
        entry.pack(fill="x", padx=12)
        return entry

    @staticmethod
    def _position_slider(parent: ctk.CTkFrame | ctk.CTkScrollableFrame, label: str) -> ctk.CTkSlider:
        ctk.CTkLabel(parent, text=label, text_color=COLORS["text_subtle"], font=ctk_font(FONT_SIZES["small"])).pack(anchor="w", padx=14, pady=(5, 2))
        slider = ctk.CTkSlider(parent, from_=0, to=1, number_of_steps=100)
        slider.set(0.5)
        slider.pack(fill="x", padx=12, pady=(2, 5))
        return slider

    def _labeled_slider(self, parent: ctk.CTkFrame | ctk.CTkScrollableFrame, label: str, initial_value: float, key: str) -> ctk.CTkSlider:
        ctk.CTkLabel(parent, text=label, text_color=COLORS["text_subtle"], font=ctk_font(FONT_SIZES["small"])).pack(anchor="w", padx=14, pady=(5, 2))
        slider = ctk.CTkSlider(parent, from_=0, to=1, number_of_steps=100)
        slider.set(initial_value)
        slider.pack(fill="x", padx=12, pady=(2, 5))
        slider.configure(command=lambda value, slider_key=key: self._on_chroma_slider(slider_key, value))
        return slider

    def import_media(self) -> None:
        paths = filedialog.askopenfilenames(
            title="Import media",
            filetypes=[
                ("Video, audio, and images", "*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.mp3 *.wav *.ogg *.flac *.aac *.png *.jpg *.jpeg *.bmp *.tif *.tiff"),
                ("All files", "*.*"),
            ],
        )
        for path in paths:
            try:
                info = probe_media(path)
            except (OSError, FileNotFoundError) as exc:
                messagebox.showerror("Media import failed", str(exc))
                continue
            if info is None:
                messagebox.showwarning("Unsupported media", f"Could not read: {path}")
                continue
            self._record_undo()
            if info.is_still_image:
                image_asset = self._add_asset(
                    path,
                    MediaType.IMAGE,
                    info.fps,
                    Fraction(str(info.duration)) * info.fps,
                )
                self._append_clip(image_asset, self._video_import_track())
            elif info.width > 0 and info.height > 0:
                try:
                    waveform = extract_audio_waveform(path) if info.has_audio else []
                except (OSError, subprocess.CalledProcessError):
                    waveform = []
                video_asset = self._add_asset(
                    path,
                    MediaType.VIDEO,
                    info.fps,
                    Fraction(str(info.duration)) * info.fps,
                    has_embedded_audio=info.has_audio,
                    audio_sample_rate=info.audio_sample_rate,
                    audio_peaks=waveform,
                )
                self._append_clip(video_asset, self._video_import_track())
            elif info.has_audio:
                rate = Fraction(info.audio_sample_rate, 1)
                try:
                    peaks = extract_audio_waveform(path)
                except (OSError, subprocess.CalledProcessError) as exc:
                    messagebox.showwarning("Waveform unavailable", str(exc))
                    peaks = []
                audio_asset = self._add_asset(
                    path,
                    MediaType.AUDIO,
                    rate,
                    Fraction(str(info.duration)) * rate,
                    audio_sample_rate=info.audio_sample_rate,
                    audio_peaks=peaks,
                )
                self._append_clip(audio_asset, self._named_track(MediaType.AUDIO, self.audio_track_menu))
            else:
                messagebox.showwarning("Unsupported media", f"No editable video or audio stream found: {path}")
                continue
            self._add_media_row(path, info.duration)
        self.timeline_canvas.redraw()
        self._update_timeline_duration()
        self.status_label.configure(text=self.tr("Media added to timeline"))

    def _add_asset(
        self,
        path: str,
        media_type: MediaType,
        fps: Fraction,
        duration_frames: Fraction,
        *,
        has_embedded_audio: bool = False,
        audio_sample_rate: int = 48000,
        audio_peaks: list[float] | None = None,
        text_content: str = "",
    ) -> MediaAsset:
        asset = MediaAsset(
            path=path,
            media_type=media_type,
            source_fps=fps,
            duration_source_frames=duration_frames,
            has_embedded_audio=has_embedded_audio,
            audio_sample_rate=audio_sample_rate,
            audio_peaks=audio_peaks or [],
            text_content=text_content,
        )
        self.project.add_media(asset)
        return asset

    def _append_clip(self, asset: MediaAsset, track: TimelineTrack) -> TimelineClip:
        clip = TimelineClip(
            media_id=asset.media_id,
            track_id=track.track_id,
            timeline_start_frame=Fraction(0),
            source_start_frame=Fraction(0),
            source_end_frame=asset.duration_source_frames,
            media_type=asset.media_type,
            source_fps=asset.source_fps,
            timeline_fps=self.project.timeline_fps,
        )
        if self.project.clips_on_track(track.track_id):
            previous_end = max(item.timeline_end_frame for item in self.project.clips_on_track(track.track_id))
            clip.timeline_start_frame = previous_end
        self.project.add_clip(clip)
        self.timeline_canvas.select_clip(clip.clip_id)
        if asset.media_type in {MediaType.VIDEO, MediaType.IMAGE}:
            self.timeline_canvas.set_playhead(clip.timeline_start_frame, notify=True)
        return clip

    def _add_media_row(self, path: str, duration: float) -> None:
        name = os.path.basename(path)
        button = ctk.CTkButton(
            self.media_list,
            text=f"{name}\n{self._format_seconds(duration)}",
            anchor="w",
            height=48,
            fg_color=COLORS["accent_soft"],
            hover_color=COLORS["surface_hover"],
            command=lambda media_path=path: self._select_media_path(media_path),
        )
        button.bind(
            "<ButtonPress-1>",
            lambda event, media_path=path: self._start_media_drag(event, media_path),
            add="+",
        )
        button.pack(fill="x", padx=4, pady=3)
        self.media_buttons.append(button)
        self._refresh_media_empty_state()

    def _start_media_drag(self, event: tk.Event, path: str) -> None:
        self._media_drag_path = path
        self._media_drag_origin = (event.x_root, event.y_root)
        self._media_drag_active = False

    def _update_media_drag(self, event: tk.Event) -> None:
        if self._media_drag_path is None or self._media_drag_active:
            return
        origin_x, origin_y = self._media_drag_origin
        if abs(event.x_root - origin_x) >= 5 or abs(event.y_root - origin_y) >= 5:
            self._media_drag_active = True

    def _finish_media_drag(self, event: tk.Event) -> str | None:
        path = self._media_drag_path
        is_dragging = self._media_drag_active
        self._media_drag_path = None
        self._media_drag_active = False
        if path is None or not is_dragging:
            return None

        canvas = self.timeline_canvas
        canvas_x = event.x_root - canvas.winfo_rootx()
        canvas_y = event.y_root - canvas.winfo_rooty()
        if not (0 <= canvas_x < canvas.winfo_width() and 0 <= canvas_y < canvas.winfo_height()):
            return "break"

        asset = next(
            (
                item
                for item in self.project.media.values()
                if item.path == path and item.media_type in {MediaType.VIDEO, MediaType.IMAGE, MediaType.AUDIO}
            ),
            None,
        )
        if asset is None:
            self.status_label.configure(text=self.tr("No compatible timeline track is available for this media."))
            return "break"
        if not canvas.can_accept_media(asset.media_type):
            self.status_label.configure(text=self.tr("No compatible timeline track is available for this media."))
            return "break"

        self._record_undo()
        clip = canvas.add_media_asset(asset, canvas.canvasx(canvas_x), canvas.canvasy(canvas_y))
        if clip is None:
            self.status_label.configure(text=self.tr("No compatible timeline track is available for this media."))
        else:
            self.status_label.configure(text=self.tr("Media added to timeline"))
        return "break"

    def _refresh_media_empty_state(self) -> None:
        if self.media_buttons:
            self.media_empty_label.pack_forget()
        elif not self.media_empty_label.winfo_manager():
            self.media_empty_label.pack(fill="both", expand=True, padx=10, pady=16)

    def _update_preview_empty_state(self) -> None:
        if self.project.clips:
            self.preview_empty_label.place_forget()
        else:
            self.preview_empty_label.place(relx=0.5, rely=0.5, anchor="center")

    def _select_media_path(self, path: str) -> None:
        clip = next((clip for clip in self.project.clips.values() if self.project.media[clip.media_id].path == path and clip.media_type == MediaType.VIDEO), None)
        if clip is None:
            clip = next((clip for clip in self.project.clips.values() if self.project.media[clip.media_id].path == path), None)
        if clip:
            self.timeline_canvas.select_clip(clip.clip_id)
            self.timeline_canvas.set_playhead(clip.timeline_start_frame, notify=True)

    def _first_track(self, media_type: MediaType) -> TimelineTrack:
        return next(track for track in self.project.tracks.values() if track.media_type == media_type)

    def _video_import_track(self) -> TimelineTrack:
        selected_name = self.video_track_menu.get()
        return next(
            (
                track
                for track in self.project.tracks.values()
                if track.media_type == MediaType.VIDEO and track.name == selected_name
            ),
            self.video_overlay_track,
        )

    def _named_track(self, media_type: MediaType, menu: ctk.CTkOptionMenu) -> TimelineTrack:
        selected_name = menu.get()
        return next(
            (
                track
                for track in self.project.tracks.values()
                if track.media_type == media_type and track.name == selected_name
            ),
            self._first_track(media_type),
        )

    def _refresh_lane_menus(self) -> None:
        video_tracks = [track for track in self.project.tracks.values() if track.media_type == MediaType.VIDEO]
        audio_tracks = [track for track in self.project.tracks.values() if track.media_type == MediaType.AUDIO]
        text_tracks = [track for track in self.project.tracks.values() if track.media_type == MediaType.TEXT]
        for menu, tracks, current, fallback in (
            (self.video_track_menu, video_tracks, getattr(self, "video_track_menu", None), "VIDEO 1"),
            (self.audio_track_menu, audio_tracks, getattr(self, "audio_track_menu", None), "AUDIO 1"),
            (self.text_track_menu, text_tracks, getattr(self, "text_track_menu", None), "TEXT 1"),
        ):
            names = [track.name for track in tracks]
            selected = menu.get() if menu is not None else fallback
            if selected not in names:
                selected = names[-1] if names else fallback
            menu.configure(values=names or [fallback])
            menu.set(selected)

    def add_video_track(self) -> None:
        self._record_undo()
        number = sum(track.media_type == MediaType.VIDEO for track in self.project.tracks.values()) + 1
        track = TimelineTrack(f"VIDEO {number}", MediaType.VIDEO)
        self.project.add_track(track)
        self._refresh_lane_menus()
        self.video_track_menu.set(track.name)
        self.timeline_canvas.redraw()
        self.status_label.configure(text=f"Lane added: {track.name}")

    def add_audio_track(self) -> None:
        self._record_undo()
        number = sum(track.media_type == MediaType.AUDIO for track in self.project.tracks.values()) + 1
        track = TimelineTrack(f"AUDIO {number}", MediaType.AUDIO)
        self.project.add_track(track)
        self._refresh_lane_menus()
        self.audio_track_menu.set(track.name)
        self.timeline_canvas.redraw()
        self.status_label.configure(text=f"Lane added: {track.name}")

    def add_text_track(self) -> None:
        self._record_undo()
        number = sum(track.media_type == MediaType.TEXT for track in self.project.tracks.values()) + 1
        track = TimelineTrack(f"TEXT {number}", MediaType.TEXT)
        self.project.add_track(track)
        self._refresh_lane_menus()
        self.text_track_menu.set(track.name)
        self.timeline_canvas.redraw()
        self.status_label.configure(text=f"Lane added: {track.name}")

    @staticmethod
    def _video_snap_target(project: TimelineProject, clip: TimelineClip) -> Fraction:
        track_order = {track_id: index for index, track_id in enumerate(project.tracks)}
        head_clips = [
            other
            for other in project.clips.values()
            if other.clip_id != clip.clip_id
            and other.media_type == MediaType.VIDEO
            and other.timeline_start_frame == 0
        ]
        if not head_clips:
            return Fraction(0)
        head_clip = min(
            head_clips,
            key=lambda other: (
                track_order.get(other.track_id, len(track_order)),
                other.timeline_end_frame,
            ),
        )
        return head_clip.timeline_end_frame

    def snap_selected_after_head_video(self) -> None:
        clip = self._selected_clip()
        if clip is None or clip.media_type != MediaType.VIDEO:
            self.status_label.configure(text="Select a video clip to snap")
            return
        target_frame = self._video_snap_target(self.project, clip)
        if clip.timeline_start_frame == target_frame:
            return
        self._record_undo()
        self.project.move_clip(clip.clip_id, target_frame, clip.track_id)
        self.timeline_canvas.redraw()
        self.timeline_canvas.set_playhead(target_frame)
        self._update_timeline_duration()
        self._show_preview_at_playhead(force_decoder=True)
        self.status_label.configure(text="Video snapped after the opening clip")

    @staticmethod
    def _ensure_video_overlay_track(project: TimelineProject) -> None:
        if sum(track.media_type == MediaType.VIDEO for track in project.tracks.values()) >= 2:
            return
        track = TimelineTrack("VIDEO 2", MediaType.VIDEO)
        project.add_track(track)
        tracks = list(project.tracks.items())
        tracks.pop()
        insert_at = max(
            index
            for index, (_, existing_track) in enumerate(tracks)
            if existing_track.media_type == MediaType.VIDEO
        ) + 1
        tracks.insert(insert_at, (track.track_id, track))
        project.tracks = dict(tracks)

    def _on_preview_selection(self, clip_id: str | None) -> None:
        self.selected_clip_ids = [clip_id] if clip_id else []
        if clip_id:
            self.timeline_canvas.select_clip(clip_id)
        else:
            self.timeline_canvas.selected_clip_ids.clear()
            self.timeline_canvas.redraw()
            self._refresh_inspector()

    def _on_preview_transform(self, clip_id: str, phase: str) -> None:
        if phase == "begin":
            self._record_undo()
            self._drag_history_started = True
        elif phase == "end":
            self._drag_history_started = False
        elif phase == "update":
            self.selected_clip_ids = [clip_id]
            self._refresh_inspector()
            self._show_preview_at_playhead()

    def _edit_text_from_preview(self, clip_id: str) -> None:
        self.preview_canvas.select(clip_id)
        self.text_content_box.focus_set()
        self.text_content_box.mark_set("insert", "end-1c")

    def apply_transform(self) -> None:
        clip = self._selected_clip()
        if clip is None:
            return
        try:
            position_x = Fraction(Decimal(self.transform_x_entry.get())) / self.project.settings.width
            position_y = Fraction(Decimal(self.transform_y_entry.get())) / self.project.settings.height
            width_scale = Fraction(Decimal(self.transform_width_entry.get())) / self.project.settings.width
            height_scale = Fraction(Decimal(self.transform_height_entry.get())) / self.project.settings.height
            entered_scale_x = Fraction(Decimal(self.transform_scale_x_entry.get()))
            entered_scale_y = Fraction(Decimal(self.transform_scale_y_entry.get()))
            current_width = float(clip.transform.scale_x * self.project.settings.width)
            current_height = float(clip.transform.scale_y * self.project.settings.height)
            scale_x = (
                width_scale
                if round(float(width_scale * self.project.settings.width), 3) != round(current_width, 3)
                else entered_scale_x
            )
            scale_y = (
                height_scale
                if round(float(height_scale * self.project.settings.height), 3) != round(current_height, 3)
                else entered_scale_y
            )
            rotation = Fraction(Decimal(self.transform_rotation_entry.get()))
            opacity = Fraction(Decimal(self.transform_opacity_entry.get()))
        except (InvalidOperation, ValueError, ZeroDivisionError) as exc:
            messagebox.showwarning("Invalid transform", str(exc))
            self._refresh_inspector()
            return
        self._record_undo()
        try:
            self.project.set_transform(
                clip.clip_id,
                position_x=position_x,
                position_y=position_y,
                scale_x=scale_x,
                scale_y=scale_y,
                rotation_degrees=rotation,
                opacity=opacity,
            )
        except ValueError as exc:
            messagebox.showwarning("Invalid transform", str(exc))
            self._refresh_inspector()
            return
        self._refresh_inspector()
        self._show_preview_at_playhead()

    def _on_chroma_slider(self, key: str, value: float) -> None:
        clip = self._selected_clip()
        if clip is None or clip.media_type != MediaType.VIDEO:
            return
        settings = clip.chroma_key.copy()
        setattr(settings, key, Fraction(Decimal(f"{value:.2f}")))
        if not self._chroma_drag_history_started:
            self._record_undo()
        self.project.set_chroma_key(clip.clip_id, settings)
        self._show_preview_at_playhead()

    def _begin_chroma_drag(self, _event: object) -> None:
        clip = self._selected_clip()
        if clip and clip.media_type == MediaType.VIDEO:
            self._record_undo()
            self._chroma_drag_history_started = True

    def _end_chroma_drag(self, _event: object) -> None:
        self._chroma_drag_history_started = False

    def apply_chroma_key_controls(self) -> None:
        clip = self._selected_clip()
        if clip is None or clip.media_type != MediaType.VIDEO:
            return
        settings = clip.chroma_key.copy()
        settings.enabled = bool(self.chroma_enabled_var.get())
        settings.key_color = self.key_color_value
        self._record_undo()
        self.project.set_chroma_key(clip.clip_id, settings)
        self._show_preview_at_playhead()

    def _select_chroma_preset(self, preset: str) -> None:
        preset = english_text(preset)
        if preset == "Green Screen":
            self.key_color_value = "#00ff00"
        elif preset == "Blue Screen":
            self.key_color_value = "#0000ff"
        else:
            return
        self.key_color_button.configure(text=f"Key {self.key_color_value}", fg_color=self.key_color_value)
        self.apply_chroma_key_controls()

    def choose_key_color(self) -> None:
        _rgb, color = colorchooser.askcolor(color=self.key_color_value, title="Chroma key color")
        if color:
            self._on_key_color_picked(color)

    def begin_key_color_pick(self) -> None:
        self.preview_canvas.set_color_picker(True)
        self.status_label.configure(text=self.tr("Click a color in Preview to set the chroma key"))

    def _on_key_color_picked(self, color: str) -> None:
        self.key_color_value = color.lower()
        self.key_color_preset.set(self.tr("Custom"))
        self.key_color_button.configure(text=f"Key {self.key_color_value}", fg_color=self.key_color_value)
        self.apply_chroma_key_controls()

    def toggle_checkerboard(self) -> None:
        self.checkerboard_enabled = not self.checkerboard_enabled
        self.checkerboard_button.configure(
            text=self.tr("Checker: on") if self.checkerboard_enabled else self.tr("Checkerboard")
        )
        self._show_preview_at_playhead()

    def set_chroma_preview_mode(self, mode: str) -> None:
        mode = english_text(mode)
        self.chroma_preview_mode = "original" if mode == "Original" else "processed"
        self._show_preview_at_playhead()

    def add_shape_clip(self) -> None:
        self._record_undo()
        duration_frames = self.project.timeline_fps * 5
        asset = self._add_asset("", MediaType.SHAPE, Fraction(self.project.timeline_fps), Fraction(duration_frames))
        clip = TimelineClip(
            media_id=asset.media_id,
            track_id=self._named_track(MediaType.TEXT, self.text_track_menu).track_id,
            timeline_start_frame=self.project.playhead_frame,
            source_start_frame=Fraction(0),
            source_end_frame=duration_frames,
            media_type=MediaType.SHAPE,
            source_fps=Fraction(self.project.timeline_fps),
            timeline_fps=self.project.timeline_fps,
            transform=TransformState(scale_x=Fraction(2, 5), scale_y=Fraction(1, 4)),
        )
        self.project.add_clip(clip)
        self.preview_canvas.select(clip.clip_id)
        self.timeline_canvas.redraw()
        self._show_preview_at_playhead()

    def copy_selected(self) -> None:
        clip = self._selected_clip()
        if clip is not None:
            self.clipboard_clip_id = clip.clip_id

    def paste_clip(self) -> None:
        source_clip = self.project.clips.get(self.clipboard_clip_id or "")
        if source_clip is None:
            return
        self._record_undo()
        asset = deepcopy(self.project.media[source_clip.media_id])
        asset.media_id = new_id()
        self.project.add_media(asset)
        clip = deepcopy(source_clip)
        clip.clip_id = new_id()
        clip.media_id = asset.media_id
        clip.timeline_start_frame = self.project.playhead_frame
        self.project.add_clip(clip)
        self.selected_clip_ids = [clip.clip_id]
        self.preview_canvas.select(clip.clip_id)
        self.timeline_canvas.redraw()
        self._show_preview_at_playhead()

    def _nudge_selected(self, dx: int, dy: int, event: tk.Event) -> str | None:
        focus = self.focus_get()
        if isinstance(focus, (ctk.CTkEntry, ctk.CTkTextbox)) or not self.selected_clip_ids:
            return None
        clip = self._selected_clip()
        if clip is None:
            return None
        step = 10 if int(event.state) & 0x0001 else 1
        self._record_undo()
        self.project.set_transform(
            clip.clip_id,
            position_x=clip.transform.position_x + Fraction(dx * step, self.project.settings.width),
            position_y=clip.transform.position_y + Fraction(dy * step, self.project.settings.height),
        )
        self._refresh_inspector()
        self._show_preview_at_playhead()
        return "break"

    def save_project(self) -> None:
        path = self.current_project_path or filedialog.asksaveasfilename(
            title="Save project",
            defaultextension=".cripedit",
            filetypes=[("CripEdit project", "*.cripedit"), ("JSON", "*.json")],
        )
        if not path:
            return
        try:
            self.project.save(path)
        except (OSError, TypeError, ValueError) as exc:
            messagebox.showerror("Could not save project", str(exc))
            return
        self.current_project_path = path
        self.status_label.configure(text=f"Project saved · {os.path.basename(path)}")

    def open_project(self) -> None:
        path = filedialog.askopenfilename(
            title="Open project",
            filetypes=[("CripEdit project", "*.cripedit *.json"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            project = TimelineProject.load(path)
            for media_type, name in (
                (MediaType.VIDEO, "VIDEO 1"),
                (MediaType.AUDIO, "AUDIO 1"),
                (MediaType.TEXT, "TEXT 1"),
            ):
                if not any(track.media_type == media_type for track in project.tracks.values()):
                    project.add_track(TimelineTrack(name, media_type))
            self._ensure_video_overlay_track(project)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            messagebox.showerror("Could not open project", str(exc))
            return
        self._stop_playback()
        self._restore_project(project, [])
        for button in self.media_buttons:
            button.destroy()
        self.media_buttons.clear()
        self._refresh_media_empty_state()
        for asset in project.media.values():
            duration = float(asset.duration_source_frames / asset.source_fps)
            self._add_media_row(asset.path, duration)
        self.current_project_path = path
        self.title(f"{self.tr('Cripedit Studio')} · {project.settings.project_name}")
        self.status_label.configure(text=f"Project opened · {os.path.basename(path)}")

    def new_project(self) -> None:
        ProjectSettingsDialog(
            self,
            self.project.settings,
            True,
            self._apply_project_settings,
            language=self.language,
        )

    def open_project_settings(self) -> None:
        ProjectSettingsDialog(
            self,
            self.project.settings,
            False,
            self._apply_project_settings,
            language=self.language,
        )

    def _apply_project_settings(self, settings: ProjectSettings, is_new: bool) -> None:
        if is_new:
            self.current_project_path = None
            self._stop_playback()
            self.project = TimelineProject(timeline_fps=settings.fps, settings=settings)
            self.video_track = TimelineTrack("VIDEO 1", MediaType.VIDEO)
            self.video_overlay_track = TimelineTrack("VIDEO 2", MediaType.VIDEO)
            self.audio_track = TimelineTrack("AUDIO 1", MediaType.AUDIO)
            self.text_track = TimelineTrack("TEXT 1", MediaType.TEXT)
            for track in (self.video_track, self.video_overlay_track, self.audio_track, self.text_track):
                self.project.add_track(track)
            self.video_track_menu.configure(values=["VIDEO 1", "VIDEO 2"])
            self.video_track_menu.set("VIDEO 2")
            self._refresh_lane_menus()
            for button in self.media_buttons:
                button.destroy()
            self.media_buttons.clear()
            self._refresh_media_empty_state()
            self.selected_clip_ids.clear()
            self.undo_stack.clear()
            self.redo_stack.clear()
            self.timeline_canvas.project = self.project
            self.timeline_canvas.selected_clip_ids.clear()
            self.preview_canvas.project = self.project
            self.preview_canvas.clear_scene(settings.background_color)
            self.current_video_frame = None
            self.current_video_frame_clip_id = None
            self.current_video_frame_at = None
            self.preview_render_times.clear()
            self.preview_fps_label.configure(text=f"{self.tr('Preview FPS')}: 0.0")
        else:
            self._record_undo()
            self.project.apply_settings(settings)
        self.title(f"{self.tr('Cripedit Studio')} · {settings.project_name}")
        self.project_summary_label.configure(text=self._project_summary())
        self.preview_canvas.configure(background=settings.background_color)
        self.timeline_canvas.redraw()
        self._refresh_inspector()
        self._update_timeline_duration()
        self._show_preview_at_playhead(force_decoder=True)
        self.status_label.configure(text=f"{self.tr('Project format')}: {settings.resolution} · {settings.fps} FPS")

    def _project_summary(self) -> str:
        settings = self.project.settings
        return f"{settings.resolution}  ·  {settings.aspect_ratio_label}  ·  {settings.fps} FPS"

    def _set_language(self, language_name: str) -> None:
        self.language = LANGUAGES[language_name]
        if self.transcription_dialog is not None and self.transcription_dialog.winfo_exists():
            self.transcription_dialog.language = self.language
        translate_widget_tree(self, self.language)
        for tooltip in self.tooltips:
            tooltip.set_language(self.language)
        self.language_label.configure(text=translate("Language", self.language))
        self.language_menu.set(language_name)
        snap_label = "Snap: on" if self.timeline_canvas.snap_enabled else "Snap: off"
        self.snap_toggle_button.configure(text=self.tr(snap_label))
        self.title(f"{self.tr('Cripedit Studio')} · {self.project.settings.project_name}")
        self.timeline_canvas.language = self.language
        self.timeline_canvas.redraw()
        self.project_summary_label.configure(text=self._project_summary())
        source_fps = self.source_fps_label.cget("text").split(":", 1)[-1].strip()
        preview_fps = self.preview_fps_label.cget("text").split(":", 1)[-1].strip()
        self.source_fps_label.configure(text=f"{self.tr('Source FPS')}: {source_fps}")
        self.preview_fps_label.configure(text=f"{self.tr('Preview FPS')}: {preview_fps}")
        if self.playing:
            self.play_button.configure(text=translate("Pause", self.language), image=self.pause_icon)
        else:
            self.play_button.configure(text=translate("Play", self.language), image=self.play_icon)

    def tr(self, text: str) -> str:
        return translate(text, self.language)

    def _add_tooltip(self, widget: tk.Misc, text: str) -> None:
        self.tooltips.append(Tooltip(widget, text, self.language))

    def _show_inspector_page(self, section: str) -> None:
        section = english_text(section)
        for name, page in self.inspector_pages.items():
            if name == section:
                page.grid()
            else:
                page.grid_remove()
            self.inspector_tab_buttons[name].configure(
                fg_color=COLORS["accent"] if name == section else COLORS["surface_alt"],
                hover_color=COLORS["accent_hover"] if name == section else COLORS["surface_hover"],
                text_color=COLORS["accent_text"] if name == section else COLORS["text"],
            )
        localized = translate(section, self.language)
        self.inspector_tab_buttons[section].configure(text=localized)

    def _on_timeline_change(self, action: str, clip_ids: list[str]) -> None:
        if action == "begin_edit":
            if not self._drag_history_started:
                self._record_undo()
                self._drag_history_started = True
        elif action == "end_edit":
            self._drag_history_started = False
        elif action == "selection":
            self.selected_clip_ids = clip_ids
            self._refresh_inspector()
        elif action == "playhead":
            if self.playing:
                self.playback_next_frame = None
            self._update_time_label()
            self._show_preview_at_playhead(force_decoder=True)
        elif action == "edit":
            self.selected_clip_ids = clip_ids
            self._refresh_inspector()
            self._update_timeline_duration()
            self._show_preview_at_playhead(force_decoder=True)

    def _selected_clip(self) -> TimelineClip | None:
        return next((self.project.clips[clip_id] for clip_id in self.selected_clip_ids if clip_id in self.project.clips), None)

    @staticmethod
    def _effect_media_type(clip: TimelineClip) -> str | None:
        return {
            MediaType.VIDEO: "Video",
            MediaType.TEXT: "Text",
            MediaType.IMAGE: "Image",
        }.get(clip.media_type)

    def _set_effect_media_category(self, category: str) -> None:
        self.effect_media_menu.set(category)
        self.effect_category_menu.configure(values=["All", *EFFECT_CATEGORIES.get(category, ())])
        self.effect_category_menu.set("All")
        self._refresh_effect_panel()

    def _refresh_effect_panel(self) -> None:
        category = self.effect_media_menu.get()
        names = {
            "Video": VIDEO_EFFECTS,
            "Text": TEXT_EFFECTS,
            "Image": IMAGE_EFFECTS,
        }.get(category, ())
        search = self.effect_search_entry.get().strip().casefold()
        selected_category = self.effect_category_menu.get()
        selected_clip = self._selected_clip()
        compatible = self._effect_media_type(selected_clip) if selected_clip is not None else None
        for child in self.effect_browser.winfo_children():
            child.destroy()
        for name in names:
            if search and search not in name.casefold():
                continue
            effect_category = category_for_effect(name, category)
            if selected_category != "All" and effect_category != selected_category:
                continue
            row = ctk.CTkFrame(self.effect_browser, fg_color=COLORS["surface_alt"], corner_radius=RADII["sm"])
            row.pack(fill="x", padx=2, pady=3)
            ctk.CTkLabel(row, text=name, anchor="w", font=ctk_font(FONT_SIZES["body"], weight="bold")).pack(
                fill="x",
                padx=8,
                pady=(5, 0),
            )
            effect_actions = ctk.CTkFrame(row, fg_color="transparent")
            effect_actions.pack(fill="x", padx=5, pady=(0, 5))
            ctk.CTkLabel(
                effect_actions,
                text="Preview + Export" if effect_export_supported(name, category) else "Preview only",
                text_color=COLORS["text_muted"] if effect_export_supported(name, category) else COLORS["warning"],
                font=ctk_font(FONT_SIZES["caption"]),
            ).pack(side="left", padx=3)
            ctk.CTkButton(
                effect_actions,
                text="Add",
                width=80,
                height=34,
                font=ctk_font(FONT_SIZES["body"], weight="bold"),
                state="normal" if compatible == category else "disabled",
                command=lambda selected=name: self._add_effect(selected, category),
            ).pack(side="right", padx=3, pady=2)

        for child in self.applied_effects_frame.winfo_children():
            child.destroy()
        clip = self._selected_clip()
        if clip is None or compatible is None:
            ctk.CTkLabel(self.applied_effects_frame, text="Select a video, text, or image clip.").pack(padx=8, pady=8)
            return
        if not clip.effects:
            ctk.CTkLabel(self.applied_effects_frame, text="No effects applied.").pack(padx=8, pady=8)
            return
        for index, effect in enumerate(clip.effects):
            row = ctk.CTkFrame(self.applied_effects_frame, fg_color=COLORS["surface_alt"], corner_radius=RADII["sm"])
            row.pack(fill="x", padx=3, pady=3)
            heading = ctk.CTkFrame(row, fg_color="transparent")
            heading.pack(fill="x", padx=5, pady=(4, 0))
            ctk.CTkLabel(heading, text=effect.name, anchor="w").pack(side="left", fill="x", expand=True)
            ctk.CTkButton(
                heading,
                text="Remove",
                width=58,
                height=23,
                command=lambda selected_index=index: self._remove_effect(selected_index),
            ).pack(side="right")
            intensity_label = ctk.CTkLabel(row, text=f"Intensity {effect.intensity:.0f}%")
            intensity_label.pack(anchor="w", padx=7, pady=(2, 0))
            slider = ctk.CTkSlider(
                row,
                from_=0,
                to=100,
                number_of_steps=100,
                command=lambda value, selected_index=index, label=intensity_label: self._change_effect_intensity(selected_index, value, label),
            )
            slider.set(effect.intensity)
            slider.pack(fill="x", padx=7, pady=(0, 5))
            slider.bind("<ButtonPress-1>", lambda _event: self._record_undo(), add="+")
            slider.bind("<ButtonRelease-1>", lambda _event: self._show_preview_at_playhead(), add="+")

    def _add_effect(self, name: str, category: str) -> None:
        clip = self._selected_clip()
        if clip is None or self._effect_media_type(clip) != category:
            return
        self._record_undo()
        self.project.add_effect(clip.clip_id, EffectInstance(name))
        self._refresh_effect_panel()
        self._show_preview_at_playhead()

    def _change_effect_intensity(self, index: int, value: float, label: ctk.CTkLabel) -> None:
        clip = self._selected_clip()
        if clip is None or index >= len(clip.effects):
            return
        self.project.set_effect_intensity(clip.clip_id, index, value)
        label.configure(text=f"Intensity {clip.effects[index].intensity:.0f}%")

    def _remove_effect(self, index: int) -> None:
        clip = self._selected_clip()
        if clip is None or index >= len(clip.effects):
            return
        self._record_undo()
        self.project.remove_effect(clip.clip_id, index)
        self._refresh_effect_panel()
        self._show_preview_at_playhead()

    def _reset_effects(self) -> None:
        clip = self._selected_clip()
        if clip is None or not clip.effects:
            return
        self._record_undo()
        for effect in clip.effects:
            effect.intensity = 100
            effect.enabled = True
            effect.parameters.clear()
        self._refresh_effect_panel()
        self._show_preview_at_playhead()

    def _remove_all_effects(self) -> None:
        clip = self._selected_clip()
        if clip is None or not clip.effects:
            return
        self._record_undo()
        self.project.clear_effects(clip.clip_id)
        self._refresh_effect_panel()
        self._show_preview_at_playhead()

    def _refresh_inspector(self) -> None:
        clip = self._selected_clip()
        if clip is None:
            self.clip_name_label.configure(text=self.tr("No clip selected"))
            self.inspector_status.configure(text=self.tr("Select a clip on the timeline"))
            self.detach_audio_button.configure(state="disabled")
            self.chroma_enabled_switch.configure(state="disabled")
            for slider in self.chroma_sliders.values():
                slider.configure(state="disabled")
            self._refresh_effect_panel()
            return
        asset = self.project.media[clip.media_id]
        self.clip_name_label.configure(
            text=f"{os.path.basename(asset.path)}\n{self.tr(clip.media_type.value.title())} {self.tr('track')}"
        )
        start = clip.timeline_start_frame / self.project.timeline_fps
        end = clip.timeline_end_frame / self.project.timeline_fps
        self._set_entry(self.trim_start_entry, float(start))
        self._set_entry(self.trim_end_entry, float(end))
        self._set_entry(self.duration_entry, float(clip.duration_frames / self.project.timeline_fps))
        self._set_entry(self.speed_entry, float(clip.playback_speed))
        is_video = clip.media_type == MediaType.VIDEO
        has_editable_audio = clip.media_type == MediaType.AUDIO or (is_video and asset.has_embedded_audio and clip.audio_enabled)
        self.detach_audio_button.configure(state="normal" if is_video and asset.has_embedded_audio and clip.audio_enabled else "disabled")
        self.volume_slider.configure(state="normal" if has_editable_audio else "disabled")
        self.noise_reduction_slider.configure(state="normal" if has_editable_audio else "disabled")
        self.fade_in_entry.configure(state="normal" if has_editable_audio else "disabled")
        self.fade_out_entry.configure(state="normal" if has_editable_audio else "disabled")
        self.volume_slider.set(float(clip.volume))
        self.noise_reduction_slider.set(float(clip.noise_reduction) * 100)
        self._set_entry(self.fade_in_entry, float(clip.fade_in_frames / self.project.timeline_fps))
        self._set_entry(self.fade_out_entry, float(clip.fade_out_frames / self.project.timeline_fps))
        transform = clip.transform
        self._set_entry(self.transform_x_entry, float(transform.position_x * self.project.settings.width))
        self._set_entry(self.transform_y_entry, float(transform.position_y * self.project.settings.height))
        self._set_entry(self.transform_width_entry, float(transform.scale_x * self.project.settings.width))
        self._set_entry(self.transform_height_entry, float(transform.scale_y * self.project.settings.height))
        self._set_entry(self.transform_rotation_entry, float(transform.rotation_degrees))
        self._set_entry(self.transform_opacity_entry, float(transform.opacity))
        self._set_entry(self.transform_scale_x_entry, float(transform.scale_x))
        self._set_entry(self.transform_scale_y_entry, float(transform.scale_y))
        video_state = "normal" if clip.media_type == MediaType.VIDEO else "disabled"
        self.chroma_enabled_switch.configure(state=video_state)
        key_settings = clip.chroma_key
        self.chroma_enabled_var.set(key_settings.enabled)
        self.key_color_value = key_settings.key_color
        preset = "Green Screen" if key_settings.key_color == "#00ff00" else "Blue Screen" if key_settings.key_color == "#0000ff" else "Custom"
        self.key_color_preset.set(self.tr(preset))
        self.key_color_button.configure(text=f"Key {self.key_color_value}", fg_color=self.key_color_value)
        for key_name, slider in self.chroma_sliders.items():
            slider.set(float(getattr(key_settings, key_name)))
            slider.configure(state=video_state)
        is_text = clip.media_type == MediaType.TEXT
        self.text_content_box.configure(state="normal")
        self.text_content_box.delete("1.0", "end")
        self.text_content_box.insert("1.0", asset.text_content)
        self._set_entry(self.font_family_entry, asset.font_family)
        self._set_entry(self.font_size_entry, asset.font_size)
        self.text_color = asset.text_color
        self.background_color = asset.background_color
        self.text_color_button.configure(fg_color=self.text_color, text=f"Text {self.text_color}")
        self.background_color_button.configure(fg_color=self.background_color, text=f"BG {self.background_color}")
        self.text_opacity_slider.set(float(asset.text_opacity))
        self.text_alignment_menu.set(self.tr(asset.text_alignment))
        self.text_x_slider.set(float(asset.position_x))
        self.text_y_slider.set(float(asset.position_y))
        text_state = "normal" if is_text else "disabled"
        for control in (
            self.text_content_box,
            self.font_family_entry,
            self.font_size_entry,
            self.text_color_button,
            self.background_color_button,
            self.text_opacity_slider,
            self.text_alignment_menu,
            self.text_x_slider,
            self.text_y_slider,
        ):
            control.configure(state=text_state)
        self.inspector_status.configure(
            text=f"{self.tr('Speed')} {clip.playback_speed}×  ·  {float(clip.duration_frames / self.project.timeline_fps):.2f}s"
        )
        effect_category = self._effect_media_type(clip)
        if effect_category:
            self._set_effect_media_category(effect_category)
        else:
            self._refresh_effect_panel()

    @staticmethod
    def _set_entry(entry: ctk.CTkEntry, value: float | int | str) -> None:
        entry.delete(0, "end")
        entry.insert(0, f"{value:.3f}" if isinstance(value, float) else str(value))

    def apply_trim(self) -> None:
        clip = self._selected_clip()
        if clip is None:
            return
        try:
            start = self._seconds_to_frame(self.trim_start_entry.get())
            end = self._seconds_to_frame(self.trim_end_entry.get())
            duration = self._seconds_to_frame(self.duration_entry.get())
            end_changed = end != clip.timeline_end_frame
            duration_changed = duration != clip.duration_frames
            if duration_changed and not end_changed:
                end = start + duration
            if start == clip.timeline_start_frame and end == clip.timeline_end_frame:
                return
            self._record_undo()
            self.project.set_clip_timing(clip.clip_id, start, end)
        except (InvalidOperation, ValueError, ZeroDivisionError) as exc:
            messagebox.showwarning("Invalid trim", str(exc))
            self._refresh_inspector()
            return
        self.timeline_canvas.redraw()
        self._refresh_inspector()
        self._update_timeline_duration()
        self._show_preview_at_playhead(force_decoder=True)

    def apply_speed(self) -> None:
        clip = self._selected_clip()
        if clip is None:
            return
        try:
            speed = Fraction(Decimal(self.speed_entry.get().strip()))
            if speed == clip.playback_speed:
                return
            self._record_undo()
            self.project.set_playback_speed(clip.clip_id, speed)
        except (InvalidOperation, ValueError, ZeroDivisionError) as exc:
            messagebox.showwarning("Invalid speed", str(exc) or "Enter a positive playback speed.")
            self._refresh_inspector()
            return
        self.timeline_canvas.redraw()
        self._update_timeline_duration()
        self._show_preview_at_playhead(force_decoder=True)

    def _on_volume_change(self, value: float) -> None:
        clip = self._selected_clip()
        if clip is None:
            return
        try:
            volume = Fraction(Decimal(f"{max(0.0, min(2.0, value)):.2f}"))
            if volume == clip.volume:
                return
            if not self._volume_drag_history_started:
                self._record_undo()
            self.project.set_audio_volume(clip.clip_id, volume)
        except (InvalidOperation, ValueError, ZeroDivisionError) as exc:
            messagebox.showwarning("Invalid volume", str(exc))
            self._refresh_inspector()
            return
        self.timeline_canvas.redraw()
        self._refresh_inspector()
        self._show_preview_at_playhead()

    def _begin_volume_drag(self, _event: object) -> None:
        if self._selected_clip() is not None:
            self._record_undo()
            self._volume_drag_history_started = True

    def _end_volume_drag(self, _event: object) -> None:
        self._volume_drag_history_started = False

    def _on_noise_reduction_change(self, value: float) -> None:
        clip = self._selected_clip()
        if clip and clip.media_type in {MediaType.AUDIO, MediaType.VIDEO}:
            amount = Fraction(Decimal(f"{max(0.0, min(100.0, value)) / 100:.2f}"))
            if amount != clip.noise_reduction:
                if not self._volume_drag_history_started:
                    self._record_undo()
                self.project.set_audio_noise_reduction(clip.clip_id, amount)
                if self.playing:
                    if self.audio_preview_player:
                        self.audio_preview_player.close()
                        self.audio_preview_player = None
                    self._start_audio_preview(self.timeline_canvas.playhead_frame)

    def apply_audio_fades(self) -> None:
        clip = self._selected_clip()
        if clip is None or clip.media_type not in {MediaType.AUDIO, MediaType.VIDEO}:
            return
        try:
            fade_in = self._seconds_to_frame(self.fade_in_entry.get())
            fade_out = self._seconds_to_frame(self.fade_out_entry.get())
            if fade_in == clip.fade_in_frames and fade_out == clip.fade_out_frames:
                return
            self._record_undo()
            self.project.set_audio_fades(clip.clip_id, fade_in, fade_out)
        except (InvalidOperation, ValueError, ZeroDivisionError) as exc:
            messagebox.showwarning("Invalid audio fade", str(exc) or "Fade durations must fit inside the clip.")
            self._refresh_inspector()
            return
        self._refresh_inspector()

    def detach_selected_audio(self) -> None:
        clip = self._selected_clip()
        if clip is None or clip.media_type != MediaType.VIDEO:
            return
        asset = self.project.media[clip.media_id]
        if not asset.has_embedded_audio or not clip.audio_enabled:
            return
        try:
            peaks = extract_audio_waveform(asset.path)
            self._record_undo()
            detached = self.project.detach_audio(clip.clip_id, self.audio_track.track_id)
        except (OSError, ValueError, subprocess.CalledProcessError) as exc:
            messagebox.showerror("Detach audio failed", str(exc))
            return
        self.project.media[detached.media_id].audio_peaks = peaks
        self.timeline_canvas.select_clip(detached.clip_id)
        self.timeline_canvas.redraw()
        self._update_timeline_duration()
        self.status_label.configure(text=self.tr("Embedded audio detached to AUDIO 1"))

    def add_text_clip(self) -> None:
        self._record_undo()
        duration_frames = self.project.timeline_fps * 5
        asset = self._add_asset(
            "",
            MediaType.TEXT,
            Fraction(self.project.timeline_fps),
            Fraction(duration_frames),
            text_content="New text",
        )
        clip = TimelineClip(
            media_id=asset.media_id,
            track_id=self._named_track(MediaType.TEXT, self.text_track_menu).track_id,
            timeline_start_frame=self.project.playhead_frame,
            source_start_frame=Fraction(0),
            source_end_frame=duration_frames,
            media_type=MediaType.TEXT,
            source_fps=Fraction(self.project.timeline_fps),
            timeline_fps=self.project.timeline_fps,
        )
        self.project.add_clip(clip)
        self.timeline_canvas.select_clip(clip.clip_id)
        self.timeline_canvas.redraw()
        self._update_timeline_duration()
        self._show_preview_at_playhead()

    def open_transcription(self) -> None:
        if self.transcription_dialog is not None and self.transcription_dialog.winfo_exists():
            self.transcription_dialog.focus()
            return
        self.transcription_dialog = TranscriptionDialog(
            self,
            language=self.language,
            on_add_subtitles=self._add_transcript_subtitles,
        )

    def open_ai_trim(self) -> None:
        if self.ai_trim_dialog is not None and self.ai_trim_dialog.winfo_exists():
            self.ai_trim_dialog.focus()
            return
        clip = self._selected_clip()
        if clip is None or clip.media_type != MediaType.VIDEO:
            messagebox.showinfo(
                self.tr("AI Cut"),
                self.tr("Select one video clip on the timeline first."),
            )
            return
        analyzed_project = self.project
        asset = self.project.media[clip.media_id]
        clip_id = clip.clip_id
        media_id = clip.media_id
        source_start = clip.source_start_frame
        source_end = clip.source_end_frame
        self.ai_trim_dialog = AiTrimDialog(
            self,
            media_path=asset.path,
            clip_start=float(source_start / asset.source_fps),
            clip_end=float(source_end / asset.source_fps),
            language=self.language,
            translate=translate,
            on_apply=lambda segments: self._apply_ai_trim(
                analyzed_project,
                clip_id,
                media_id,
                source_start,
                source_end,
                segments,
            ),
        )

    def _apply_ai_trim(
        self,
        analyzed_project: TimelineProject,
        clip_id: str,
        media_id: str,
        source_start: Fraction,
        source_end: Fraction,
        segments: list[KeepSegment],
    ) -> None:
        clip = self.project.clips.get(clip_id)
        if (
            self.project is not analyzed_project
            or clip is None
            or clip.media_type != MediaType.VIDEO
            or clip.media_id != media_id
            or clip.source_start_frame != source_start
            or clip.source_end_frame != source_end
        ):
            messagebox.showerror(
                self.tr("Could not analyze video"),
                self.tr("The selected clip changed while Gemini was analyzing it. Run AI Cut again."),
            )
            return

        candidate, new_clip_ids, removed_duration = build_trimmed_project(
            self.project,
            clip_id,
            segments,
        )
        if removed_duration <= 0:
            messagebox.showinfo(
                self.tr("AI Cut"),
                self.tr("Gemini did not find any unnecessary parts to remove."),
            )
            return

        self._record_undo()
        self._restore_project(candidate, new_clip_ids)
        self.status_label.configure(text=self.tr("AI cut complete."))

    def _add_transcript_subtitles(self, segments: list[TranscriptSegment]) -> None:
        if not segments:
            return
        self._record_undo()
        text_tracks = [track for track in self.project.tracks.values() if track.media_type == MediaType.TEXT]
        if text_tracks:
            text_track = self._named_track(MediaType.TEXT, self.text_track_menu)
        else:
            text_track = TimelineTrack("TEXT 1", MediaType.TEXT)
            self.project.add_track(text_track)
            self.text_track = text_track

        added_clip_ids: list[str] = []
        fps = self.project.timeline_fps
        for segment in segments:
            start_frame = max(0, round(Fraction(str(segment.start)) * fps))
            end_frame = max(start_frame + 1, round(Fraction(str(segment.end)) * fps))
            text = f"{segment.speaker_id}: {segment.text}" if segment.speaker_id else segment.text
            clip = self.project.add_subtitle(
                text_track.track_id,
                start_frame,
                end_frame,
                text,
            )
            added_clip_ids.append(clip.clip_id)

        self.selected_clip_ids = added_clip_ids
        self.timeline_canvas.selected_clip_ids = set(added_clip_ids)
        self.timeline_canvas.redraw()
        self._refresh_inspector()
        self._update_timeline_duration()
        self._show_preview_at_playhead()
        self.status_label.configure(text=self.tr("Subtitles added to timeline"))

    def choose_text_color(self) -> None:
        _rgb, color = colorchooser.askcolor(color=self.text_color, title="Choose text color")
        if color:
            self.text_color = color
            self.text_color_button.configure(fg_color=color, text=f"Text {color}")

    def choose_background_color(self) -> None:
        _rgb, color = colorchooser.askcolor(color=self.background_color, title="Choose text background")
        if color:
            self.background_color = color
            self.background_color_button.configure(fg_color=color, text=f"BG {color}")

    def apply_text_style(self) -> None:
        clip = self._selected_clip()
        if clip is None or clip.media_type != MediaType.TEXT:
            return
        try:
            font_size = int(self.font_size_entry.get())
            opacity = Fraction(Decimal(f"{self.text_opacity_slider.get():.2f}"))
            position_x = Fraction(Decimal(f"{self.text_x_slider.get():.2f}"))
            position_y = Fraction(Decimal(f"{self.text_y_slider.get():.2f}"))
            text_asset = self.project.media[clip.media_id]
            alignment = english_text(self.text_alignment_menu.get())
            text_values = (
                self.text_content_box.get("1.0", "end-1c"),
                self.font_family_entry.get().strip() or FONTS["ui"],
                font_size,
                self.text_color,
                self.background_color,
                opacity,
                alignment,
                position_x,
                position_y,
            )
            current_values = (
                text_asset.text_content,
                text_asset.font_family,
                text_asset.font_size,
                text_asset.text_color,
                text_asset.background_color,
                text_asset.text_opacity,
                text_asset.text_alignment,
                text_asset.position_x,
                text_asset.position_y,
            )
            if text_values == current_values:
                return
            self._record_undo()
            self.project.edit_text(
                clip.clip_id,
                content=text_values[0],
                font_family=text_values[1],
                font_size=font_size,
                text_color=self.text_color,
                background_color=self.background_color,
                opacity=opacity,
                alignment=alignment,
                position_x=position_x,
                position_y=position_y,
            )
        except (ValueError, InvalidOperation) as exc:
            messagebox.showwarning("Invalid text style", str(exc))
            self._refresh_inspector()
            return
        self.timeline_canvas.redraw()
        self._show_preview_at_playhead()

    def split_selected(self) -> None:
        if not self.selected_clip_ids:
            return
        new_selection: list[str] = []
        will_split = any(
            (clip := self.project.clips.get(clip_id))
            and clip.timeline_start_frame < self.timeline_canvas.playhead_frame < clip.timeline_end_frame
            for clip_id in self.selected_clip_ids
        )
        if not will_split:
            self.status_label.configure(text=self.tr("Move the playhead inside a selected clip to split it"))
            return
        self._record_undo()
        for clip_id in self.selected_clip_ids:
            clip = self.project.clips.get(clip_id)
            if clip is None:
                continue
            if clip.timeline_start_frame < self.timeline_canvas.playhead_frame < clip.timeline_end_frame:
                left, right = self.project.split_clip(clip_id, self.timeline_canvas.playhead_frame)
                new_selection.extend([left.clip_id, right.clip_id])
        if not new_selection:
            self.status_label.configure(text=self.tr("Move the playhead inside a selected clip to split it"))
            return
        self.selected_clip_ids = new_selection
        self.timeline_canvas.selected_clip_ids = set(new_selection)
        self.timeline_canvas.redraw()
        self._refresh_inspector()
        self._update_timeline_duration()
        self._show_preview_at_playhead()
        self.status_label.configure(text=self.tr("Split selected clip at the playhead"))

    def remove_selected(self) -> None:
        if not any(clip_id in self.project.clips for clip_id in self.selected_clip_ids):
            return
        self._record_undo()
        for clip_id in self.selected_clip_ids:
            if clip_id in self.project.clips:
                self.project.remove_clip(clip_id)
        self.selected_clip_ids.clear()
        self.timeline_canvas.selected_clip_ids.clear()
        self.timeline_canvas.redraw()
        self._refresh_inspector()
        self._update_timeline_duration()
        self._show_preview_at_playhead()

    def _record_undo(self) -> None:
        self.undo_stack.append(deepcopy((self.project, self.selected_clip_ids)))
        if len(self.undo_stack) > 40:
            del self.undo_stack[0]
        self.redo_stack.clear()

    def undo(self) -> None:
        if not self.undo_stack:
            return
        self.redo_stack.append(deepcopy((self.project, self.selected_clip_ids)))
        project, selected = self.undo_stack.pop()
        self._restore_project(project, selected)

    def redo(self) -> None:
        if not self.redo_stack:
            return
        self.undo_stack.append(deepcopy((self.project, self.selected_clip_ids)))
        project, selected = self.redo_stack.pop()
        self._restore_project(project, selected)

    def _restore_project(self, project: TimelineProject, selected: list[str]) -> None:
        self._close_video_decoder()
        self.project = project
        self.selected_clip_ids = [clip_id for clip_id in selected if clip_id in project.clips]
        settings = project.settings
        self.title(f"{self.tr('Cripedit Studio')} · {settings.project_name}")
        self.project_summary_label.configure(text=self._project_summary())
        self.preview_canvas.project = project
        self.preview_canvas.configure(background=settings.background_color)
        self.current_video_frame = None
        self.current_video_frame_clip_id = None
        self.current_video_frame_at = None
        self.timeline_canvas.project = project
        self.timeline_canvas.selected_clip_ids = set(self.selected_clip_ids)
        video_tracks = [track for track in project.tracks.values() if track.media_type == MediaType.VIDEO]
        self.video_track = video_tracks[0]
        self.video_overlay_track = video_tracks[1] if len(video_tracks) > 1 else video_tracks[0]
        video_track_names = [track.name for track in video_tracks]
        selected_video_track = self.video_track_menu.get()
        if selected_video_track not in video_track_names:
            selected_video_track = self.video_overlay_track.name
        self.video_track_menu.configure(values=video_track_names)
        self.video_track_menu.set(selected_video_track)
        self.audio_track = next(track for track in project.tracks.values() if track.media_type == MediaType.AUDIO)
        self.text_track = next(track for track in project.tracks.values() if track.media_type == MediaType.TEXT)
        self._refresh_lane_menus()
        self.timeline_canvas.redraw()
        self._refresh_inspector()
        self._update_timeline_duration()
        self._show_preview_at_playhead()

    def toggle_playback(self) -> None:
        if self.playing:
            self._stop_playback()
            return
        if not self.project.clips:
            return
        end_frame = max(clip.timeline_end_frame for clip in self.project.clips.values())
        if self.timeline_canvas.playhead_frame >= end_frame:
            self.timeline_canvas.set_playhead(Fraction(0))
        self._show_preview_at_playhead()
        self.playing = True
        self.playback_start_frame = self.timeline_canvas.playhead_frame
        self.playback_started_at = time.monotonic()
        self.play_button.configure(text=self.tr("Pause"), image=self.pause_icon)
        self._start_audio_preview(self.playback_start_frame)
        self._play_tick()

    def _play_tick(self) -> None:
        if not self.playing:
            return
        end_frame = max(clip.timeline_end_frame for clip in self.project.clips.values())
        started_at = self.playback_started_at
        if started_at is None:
            self.playback_started_at = time.monotonic()
            self.playback_start_frame = self.timeline_canvas.playhead_frame
            started_at = self.playback_started_at
        elapsed_frames = int((time.monotonic() - started_at) * float(self.project.timeline_fps))
        frame = self.playback_start_frame + elapsed_frames
        if frame != self.timeline_canvas.playhead_frame:
            self.timeline_canvas.set_playhead(frame)
            self._update_time_label()
        if frame >= end_frame:
            self._finish_playback(end_frame)
            return
        clip = self._active_video_clip(frame)
        if clip is None:
            self._close_video_decoder()
            self._show_preview_at_playhead()
            self.playback_next_frame = frame + 1
            self._schedule_play_tick()
            return
        if self.video_decoder is None or self.decoder_clip_id != clip.clip_id:
            self._show_preview_at_playhead()
            self._schedule_play_tick()
            return

        result = self.video_decoder.get_nowait()
        latest_frame: DecodedFrame | None = None
        while isinstance(result, DecodedFrame):
            latest_frame = result
            result = self.video_decoder.get_nowait()
        if latest_frame is not None:
            self._render_preview_frame(latest_frame, clip.clip_id)
            self._schedule_play_tick()
            return
        if result is None:
            self.play_after_id = self.after(16, self._play_tick)
            return
        if isinstance(result, DecodeFailure):
            logger.error("%s", result.message)
            self.status_label.configure(text=f"{self.tr('Preview decode failed')}: {result.message}")
            self._stop_playback()
            return
        if isinstance(result, DecodeEnd):
            self._close_video_decoder()
            self.status_label.configure(text=self.tr("Preview decoder reached the end of the video stream"))
            self._stop_playback()
            return

        self._render_preview_frame(result, clip.clip_id)
        self._schedule_play_tick()

    def _schedule_play_tick(self) -> None:
        interval = max(1, round(1000 / float(self.project.timeline_fps)))
        self.play_after_id = self.after(interval, self._play_tick)

    def _start_audio_preview(self, start_frame: Fraction) -> None:
        command = build_audio_preview_command(self.project, start_frame)
        if command is None:
            self.status_label.configure(text="No enabled audio clips in the timeline")
            return
        if not AudioPreviewPlayer.available():
            self.status_label.configure(text="Audio preview requires ffplay (install FFmpeg with ffplay)")
            return
        try:
            self.audio_preview_player = AudioPreviewPlayer(command)
        except OSError as exc:
            logger.exception("Could not start audio preview")
            self.status_label.configure(text=f"Audio preview failed: {exc}")

    def _finish_playback(self, end_frame: Fraction) -> None:
        self.timeline_canvas.set_playhead(end_frame)
        self._stop_playback()
        self._update_time_label()
        self._show_preview_at_playhead()

    def _stop_playback(self) -> None:
        self.playing = False
        self.playback_next_frame = None
        self.playback_started_at = None
        self.play_button.configure(text=self.tr("Play"), image=self.play_icon)
        if self.play_after_id:
            self.after_cancel(self.play_after_id)
            self.play_after_id = None
        self._close_video_decoder()
        if self.audio_preview_player:
            self.audio_preview_player.close()
            self.audio_preview_player = None

    def _show_preview_at_playhead(self, *, force_decoder: bool = False) -> None:
        self._update_preview_empty_state()
        frame = self.timeline_canvas.playhead_frame
        video_clip = self._active_video_clip(frame)
        try:
            output_size = self._preview_dimensions()
            current_frame = None
            if (
                video_clip
                and self.current_video_frame_clip_id == video_clip.clip_id
                and self.current_video_frame is not None
                and self.current_video_frame.size == output_size
                and (self.playing or self.current_video_frame_at == frame)
            ):
                current_frame = self.current_video_frame
            self._render_preview_scene(
                video_clip_id=(
                    video_clip.clip_id
                    if video_clip is not None and current_frame is not None
                    else None
                ),
                video_frame=current_frame,
                decode_missing_video=video_clip is not None and current_frame is None,
            )
            if video_clip is None:
                self._close_video_decoder()
                self.source_fps_label.configure(text=f"{self.tr('Source FPS')}: —")
            else:
                offset = frame - video_clip.timeline_start_frame
                source_frame = (
                    video_clip.source_start_frame
                    + offset * video_clip.playback_speed * video_clip.source_fps / self.project.timeline_fps
                )
                source_seconds = float(source_frame / video_clip.source_fps)
                needs_decoder = (
                    force_decoder
                    or self.video_decoder is None
                    or self.decoder_clip_id != video_clip.clip_id
                    or self.video_decoder.output_size != output_size
                    or self.video_decoder.fps != self.project.timeline_fps
                    or self.video_decoder.playback_speed != video_clip.playback_speed
                    or (not self.playing and self.decoder_timeline_frame != frame)
                )
                if needs_decoder and (force_decoder or current_frame is None or self.playing):
                    self._start_video_decoder(video_clip, source_seconds)
        except Exception as exc:
            logger.exception("Could not render the Preview frame")
            self.status_label.configure(text=f"Preview failed: {exc}")

    def _active_video_clip(self, frame: Fraction) -> TimelineClip | None:
        clips = [
            clip
            for clip in self.project.clips.values()
            if clip.media_type == MediaType.VIDEO
            and clip.timeline_start_frame <= frame < clip.timeline_end_frame
        ]
        track_order = {track_id: index for index, track_id in enumerate(self.project.tracks)}
        clips.sort(key=lambda clip: (track_order[clip.track_id], clip.timeline_start_frame))
        return clips[-1] if clips else None

    def _preview_dimensions(self) -> tuple[int, int]:
        settings = self.project.settings
        if self.preview_mode == "original":
            width = min(settings.width, 1920)
            height = min(settings.height, 1080)
            scale = min(width / settings.width, height / settings.height)
            return (
                max(1, round(settings.width * scale)),
                max(1, round(settings.height * scale)),
            )
        width = min(640, max(320, self.preview_canvas.winfo_width() - 24))
        height = min(360, max(180, self.preview_canvas.winfo_height() - 24))
        return settings.preview_size(width, height)

    def _render_preview_scene(
        self,
        *,
        video_clip_id: str | None = None,
        video_frame: Image.Image | None,
        decode_missing_video: bool = False,
    ) -> None:
        frame = self.timeline_canvas.playhead_frame
        active_ids = [
            clip.clip_id
            for clip in self.project.clips.values()
            if clip.media_type in {MediaType.VIDEO, MediaType.IMAGE, MediaType.TEXT, MediaType.SHAPE}
            and clip.timeline_start_frame <= frame < clip.timeline_end_frame
        ]
        frame_map = {video_clip_id: video_frame} if video_clip_id and video_frame else None
        self.preview_render_generation += 1
        generation = self.preview_render_generation
        args = (deepcopy(self.project), frame, self._preview_dimensions())
        kwargs = {
            "checkerboard": self.checkerboard_enabled,
            "processed": self.chroma_preview_mode != "original",
            "video_frames": frame_map,
            "decode_missing_video": decode_missing_video,
        }
        self.pending_preview_render = (generation, active_ids, args, kwargs)
        self._start_pending_preview_render()

    def _start_pending_preview_render(self) -> None:
        if self.preview_render_future or self.pending_preview_render is None:
            return
        generation, active_ids, args, kwargs = self.pending_preview_render
        self.pending_preview_render = None
        self.preview_render_request = (generation, active_ids, id(self.project))
        self.preview_render_future = self.preview_executor.submit(
            render_project_preview,
            *args,
            **kwargs,
        )

    def _start_video_decoder(self, clip: TimelineClip, source_seconds: float) -> None:
        self._close_video_decoder()
        width, height = self._preview_dimensions()
        self.video_decoder = VideoFrameDecoder(
            self.project.media[clip.media_id].path,
            source_seconds,
            (width, height),
            self.project.timeline_fps,
            clip.playback_speed,
            queue_size=2,
        )
        self.decoder_clip_id = clip.clip_id
        self.decoder_timeline_frame = self.timeline_canvas.playhead_frame
        self.preview_render_times.clear()
        self.preview_fps_label.configure(text=f"{self.tr('Preview FPS')}: 0.0")
        self.source_fps_label.configure(text=f"{self.tr('Source FPS')}: {float(clip.source_fps):g}")

    def _close_video_decoder(self, *, wait: bool = True) -> None:
        decoder = self.video_decoder
        self.video_decoder = None
        self.decoder_clip_id = None
        self.decoder_timeline_frame = None
        if decoder:
            decoder.close(wait=wait)

    def _render_preview_frame(self, result: DecodedFrame, clip_id: str | None) -> None:
        if clip_id is None or clip_id not in self.project.clips:
            return
        try:
            decoder = self.video_decoder
            if decoder is None:
                return
            frame = Image.frombytes("RGB", decoder.output_size, result.data)
            self.current_video_frame = frame
            self.current_video_frame_clip_id = clip_id
            self.current_video_frame_at = self.timeline_canvas.playhead_frame
            self._render_preview_scene(video_clip_id=clip_id, video_frame=frame)
        except (OSError, ValueError, RuntimeError) as exc:
            logger.exception("Could not display a decoded Preview frame")
            self.status_label.configure(text=f"Preview failed: {exc}")
            if self.playing:
                self._stop_playback()
            else:
                self._close_video_decoder()
            return
        now = time.monotonic()
        self.preview_render_times.append(now)
        while self.preview_render_times and now - self.preview_render_times[0] > 2:
            self.preview_render_times.popleft()
        displayed_fps = 0.0
        if len(self.preview_render_times) > 1:
            elapsed = self.preview_render_times[-1] - self.preview_render_times[0]
            if elapsed > 0:
                displayed_fps = (len(self.preview_render_times) - 1) / elapsed
        self.preview_fps_label.configure(text=f"{self.tr('Preview FPS')}: {displayed_fps:.1f}")

    def set_preview_mode(self, mode: str) -> None:
        if mode not in {"fit", "original"}:
            raise ValueError("Preview mode must be fit or original.")
        self.preview_mode = mode
        self._show_preview_at_playhead()

    def _schedule_preview_resize(self, _event: object) -> None:
        if self.preview_mode != "fit" or self.preview_canvas.scene_image is None:
            return
        if self.preview_resize_after_id:
            self.after_cancel(self.preview_resize_after_id)
        self.preview_resize_after_id = self.after(120, self._render_after_resize)

    def _render_after_resize(self) -> None:
        self.preview_resize_after_id = None
        self._show_preview_at_playhead()

    def _update_time_label(self) -> None:
        current = self.timeline_canvas.playhead_frame / self.project.timeline_fps
        end_frame = max((clip.timeline_end_frame for clip in self.project.clips.values()), default=Fraction(0))
        total = end_frame / self.project.timeline_fps
        self.time_label.configure(text=f"{self._format_seconds(float(current))} / {self._format_seconds(float(total))}")

    def _update_timeline_duration(self) -> None:
        self._update_time_label()
        self.timeline_canvas.redraw()

    def export_project(self) -> None:
        if self.export_future is not None:
            self._show_export_busy()
            return
        if not self.project.clips:
            messagebox.showinfo(self.tr("Nothing to export"), self.tr("Add clips to the timeline first."))
            return
        ExportSettingsDialog(
            self,
            self.project.settings,
            self._choose_export_destination,
            language=self.language,
        )

    def _choose_export_destination(self, export_settings: ExportSettings) -> None:
        extension = export_settings.container
        output_path = filedialog.asksaveasfilename(
            title=self.tr("Export video"),
            defaultextension=f".{extension}",
            initialfile=f"{self.project.settings.project_name}.{extension}",
            filetypes=[(f"{extension.upper()} video", f"*.{extension}")],
        )
        if not output_path:
            return
        self._stop_playback()
        self.status_label.configure(text=self.tr("Rendering timeline with FFmpeg..."))
        self.export_cancel_event = threading.Event()
        self.export_progress_queue = queue.Queue()
        self.export_progress_dialog = ExportProgressDialog(
            self,
            self._cancel_export,
            language=self.language,
        )
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cripedit-export")
        self.export_future = executor.submit(
            export_timeline,
            deepcopy(self.project),
            output_path,
            export_settings=export_settings,
            progress_callback=self.export_progress_queue.put,
            cancel_event=self.export_cancel_event,
        )
        executor.shutdown(wait=False)
        self.after(100, self._poll_export, output_path)

    def _poll_export(self, output_path: str) -> None:
        while True:
            try:
                progress = self.export_progress_queue.get_nowait()
            except queue.Empty:
                break
            if self.export_progress_dialog is not None:
                self.export_progress_dialog.set_progress(progress)

        future = self.export_future
        if future is None:
            return
        if not future.done():
            self.after(100, self._poll_export, output_path)
            return
        self.export_future = None
        self.export_cancel_event = None
        if self.export_progress_dialog is not None:
            self.export_progress_dialog.destroy()
            self.export_progress_dialog = None
        exc = future.exception()
        if isinstance(exc, ExportCancelledError):
            self.status_label.configure(text=self.tr("Export cancelled"))
            return
        if exc is not None:
            message = getattr(exc, "stderr", None) or str(exc)
            self.status_label.configure(text=self.tr("Export failed"))
            messagebox.showerror(self.tr("Export failed"), message[-1800:])
            return
        self.status_label.configure(text=f"{self.tr('Export complete')}  ·  {os.path.basename(output_path)}")
        messagebox.showinfo(self.tr("Export complete"), f"{self.tr('Saved locally to:')}\n{output_path}")

    def _cancel_export(self) -> None:
        if self.export_cancel_event is not None:
            self.export_cancel_event.set()

    def _show_export_busy(self) -> None:
        messagebox.showinfo(
            self.tr("Export video"),
            self.tr("Export is still running. Please wait until it finishes."),
        )

    def _seconds_to_frame(self, text: str) -> Fraction:
        seconds = Fraction(Decimal(text.strip()))
        return Fraction(round(seconds * self.project.timeline_fps), 1)

    @staticmethod
    def _format_seconds(value: float) -> str:
        minutes = int(value // 60)
        seconds = value - minutes * 60
        return f"{minutes:02d}:{seconds:05.2f}"

    def close(self) -> None:
        if self.export_future is not None:
            self._show_export_busy()
            return
        self.playing = False
        self.playback_next_frame = None
        if self.play_after_id:
            self.after_cancel(self.play_after_id)
            self.play_after_id = None
        self._close_video_decoder(wait=False)
        if self.audio_preview_player:
            self.audio_preview_player.close()
            self.audio_preview_player = None
        if self.preview_poll_after_id:
            self.after_cancel(self.preview_poll_after_id)
            self.preview_poll_after_id = None
        if self.preview_resize_after_id:
            self.after_cancel(self.preview_resize_after_id)
            self.preview_resize_after_id = None
        if self.transcription_dialog is not None and self.transcription_dialog.winfo_exists():
            self.transcription_dialog.close()
        self.preview_executor.shutdown(wait=False, cancel_futures=True)
        super().destroy()

def main() -> None:
    window = new_func()
    window.protocol("WM_DELETE_WINDOW", window.close)
    try:
        window.mainloop()
    except KeyboardInterrupt:
        window.close()

def new_func():
    window = CripeditWindow()
    return window