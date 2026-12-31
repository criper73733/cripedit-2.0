from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
import os
import queue
import tkinter.messagebox as messagebox
from typing import Callable

import customtkinter as ctk

from .ai_editing import KeepSegment, analyze_video_segments
from .theme import COLORS


class AiTrimDialog(ctk.CTkToplevel):
    def __init__(
        self,
        parent: ctk.CTk,
        *,
        media_path: str,
        clip_start: float,
        clip_end: float,
        language: str,
        translate: Callable[[str, str], str],
        on_apply: Callable[[list[KeepSegment]], None],
    ) -> None:
        super().__init__(parent)
        self.media_path = media_path
        self.clip_start = clip_start
        self.clip_end = clip_end
        self.language = language
        self.translate = translate
        self.on_apply = on_apply
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cripedit-ai-trim")
        self.future: Future[list[KeepSegment]] | None = None
        self.progress_queue: queue.Queue[str] = queue.Queue()
        self.poll_after_id: str | None = None

        self.title(self._tr("AI Cut"))
        self.geometry("510x310")
        self.resizable(False, False)
        self.transient(parent)
        self.protocol("WM_DELETE_WINDOW", self.close)

        ctk.CTkLabel(
            self,
            text=self._tr("Remove unnecessary parts from the selected video clip."),
            wraplength=460,
            justify="left",
        ).pack(anchor="w", padx=22, pady=(20, 8))
        ctk.CTkLabel(
            self,
            text=self._tr("The selected video will be uploaded to Google Gemini for analysis."),
            wraplength=460,
            justify="left",
            text_color=COLORS["warning"],
        ).pack(anchor="w", padx=22, pady=(0, 12))

        self.api_key_entry = ctk.CTkEntry(
            self,
            placeholder_text=self._tr("Google Gemini API key"),
            show="*",
            width=460,
        )
        self.api_key_entry.pack(fill="x", padx=22, pady=4)
        environment_key = os.environ.get("GEMINI_API_KEY", "")
        if environment_key:
            self.api_key_entry.insert(0, environment_key)

        self.status_label = ctk.CTkLabel(self, text="", anchor="w", wraplength=460)
        self.status_label.pack(fill="x", padx=22, pady=(8, 4))
        self.run_button = ctk.CTkButton(
            self,
            text=self._tr("Analyze and cut"),
            command=self._start_analysis,
            fg_color=COLORS["accent"],
            hover_color=COLORS["accent_hover"],
            text_color=COLORS["accent_text"],
        )
        self.run_button.pack(anchor="e", padx=22, pady=(8, 18))
        self.grab_set()

    def _tr(self, text: str) -> str:
        return self.translate(text, self.language)

    def _start_analysis(self) -> None:
        api_key = self.api_key_entry.get().strip()
        if not api_key:
            messagebox.showerror(
                self._tr("AI Cut"),
                self._tr("Enter a Google Gemini API key or set GEMINI_API_KEY."),
                parent=self,
            )
            return
        self.api_key_entry.delete(0, "end")
        self.run_button.configure(state="disabled")
        self.status_label.configure(text=self._tr("Analyzing video with Google Gemini..."))
        self.future = self.executor.submit(
            analyze_video_segments,
            self.media_path,
            self.clip_start,
            self.clip_end,
            api_key,
            self.progress_queue.put,
        )
        self._poll_future()

    def _poll_future(self) -> None:
        while True:
            try:
                status = self.progress_queue.get_nowait()
            except queue.Empty:
                break
            self.status_label.configure(text=self._tr(status))

        if self.future is None or not self.future.done():
            self.poll_after_id = self.after(200, self._poll_future)
            return

        future = self.future
        self.future = None
        try:
            segments = future.result()
            self.on_apply(segments)
        except Exception as exc:
            messagebox.showerror(
                self._tr("Could not analyze video"),
                f"{self._tr('Could not analyze video')}: {exc}",
                parent=self,
            )
        self.close()

    def close(self) -> None:
        if self.poll_after_id is not None:
            self.after_cancel(self.poll_after_id)
            self.poll_after_id = None
        self.executor.shutdown(wait=False, cancel_futures=True)
        self.destroy()
