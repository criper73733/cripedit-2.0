from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
import os
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import filedialog
from typing import Callable

import customtkinter as ctk

from .localization import translate
from .transcription import (
    LANGUAGE_CODES,
    MODEL_SIZES,
    TranscriptSegment,
    TranscriptionCancelled,
    TranscriptionResult,
    export_transcript,
    format_editor_text,
    parse_editor_text,
    transcribe_media,
)


class TranscriptionDialog(ctk.CTkToplevel):
    def __init__(
        self,
        master: tk.Misc,
        *,
        language: str,
        on_add_subtitles: Callable[[list[TranscriptSegment]], None],
    ) -> None:
        super().__init__(master)
        self.language = language
        self.on_add_subtitles = on_add_subtitles
        self.title(self.tr("AI Transcription"))
        self.geometry("900x700")
        self.minsize(720, 540)
        self.media_path = ""
        self.model_path = ""
        self.model_size = "small"
        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.cancel_event = threading.Event()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cripedit-transcription")
        self.future: Future[TranscriptionResult] | None = None
        self.poll_after_id: str | None = None
        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.poll_after_id = self.after(100, self._poll_worker)

    def tr(self, text: str) -> str:
        return translate(text, self.language)

    def _language_label(self, language: str) -> str:
        return (
            language
            if self.language == "en"
            else self.tr(f"Transcription language: {language}")
        )

    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)

        source_row = ctk.CTkFrame(self)
        source_row.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 4))
        source_row.grid_columnconfigure(1, weight=1)
        ctk.CTkButton(source_row, text=self.tr("Choose media"), command=self._choose_media, width=130).grid(
            row=0, column=0, padx=6, pady=6
        )
        self.source_label = ctk.CTkLabel(source_row, text=self.tr("No media selected"), anchor="w")
        self.source_label.grid(row=0, column=1, sticky="ew", padx=6)

        model_row = ctk.CTkFrame(self)
        model_row.grid(row=1, column=0, sticky="ew", padx=12, pady=4)
        model_row.grid_columnconfigure(1, weight=1)
        ctk.CTkButton(
            model_row,
            text=self.tr("Local model folder"),
            command=self._choose_model,
            width=150,
        ).grid(row=0, column=0, padx=6, pady=6)
        self.model_label = ctk.CTkLabel(
            model_row,
            text=self.tr("First run downloads the selected model; internet is required."),
            anchor="w",
        )
        self.model_label.grid(row=0, column=1, sticky="ew", padx=6)
        self.model_menu = ctk.CTkOptionMenu(
            model_row,
            values=list(MODEL_SIZES),
            command=self._select_model_size,
            width=105,
        )
        self.model_menu.set(self.model_size)
        self.model_menu.grid(row=0, column=2, padx=6, pady=6)
        self.language_menu = ctk.CTkOptionMenu(
            model_row,
            values=[self._language_label(option) for option in LANGUAGE_CODES],
            width=130,
        )
        self.language_menu.set(self._language_label("Automatic"))
        self.language_menu.grid(row=0, column=3, padx=6, pady=6)

        controls = ctk.CTkFrame(self)
        controls.grid(row=2, column=0, sticky="ew", padx=12, pady=4)
        self.transcribe_button = ctk.CTkButton(
            controls,
            text=self.tr("Transcribe"),
            command=self._start_transcription,
        )
        self.transcribe_button.pack(side="left", padx=5, pady=6)
        self.cancel_button = ctk.CTkButton(
            controls,
            text=self.tr("Cancel"),
            command=self._cancel_transcription,
            state="disabled",
        )
        self.cancel_button.pack(side="left", padx=5, pady=6)
        self.progress_bar = ctk.CTkProgressBar(controls, width=160)
        self.progress_bar.set(0)
        self.progress_bar.pack(side="left", padx=10)
        self.status_label = ctk.CTkLabel(
            controls,
            text=self.tr("Transcript lines contain editable timestamps and text."),
            anchor="w",
        )
        self.status_label.pack(side="left", padx=5, fill="x", expand=True)

        self.transcript_box = ctk.CTkTextbox(self, wrap="word")
        self.transcript_box.grid(row=3, column=0, sticky="nsew", padx=12, pady=6)

        actions = ctk.CTkFrame(self)
        actions.grid(row=4, column=0, sticky="ew", padx=12, pady=(4, 12))
        for label, command in (
            ("Copy All", self._copy_all),
            ("Copy Selected", self._copy_selected),
            ("Export TXT", lambda: self._export("txt")),
            ("Export SRT", lambda: self._export("srt")),
            ("Export VTT", lambda: self._export("vtt")),
            ("Send subtitles to timeline", self._send_to_timeline),
        ):
            ctk.CTkButton(actions, text=self.tr(label), command=command).pack(
                side="left", padx=3, pady=5
            )

    def _choose_media(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title=self.tr("Choose media"),
            filetypes=[
                (self.tr("Audio and video"), "*.mp3 *.mp4 *.wav *.m4a *.mov *.mkv *.avi *.webm *.flac *.ogg *.aac"),
                (self.tr("All files"), "*.*"),
            ],
        )
        if path:
            self.media_path = path
            self.source_label.configure(text=path)

    def _choose_model(self) -> None:
        path = filedialog.askdirectory(parent=self, title=self.tr("Choose local model folder"))
        if path:
            self.model_path = path
            self.model_label.configure(text=path)
            self.status_label.configure(text=self.tr("Using the selected local model folder."))

    def _select_model_size(self, model_size: str) -> None:
        self.model_size = model_size
        self.model_path = ""
        self.model_label.configure(
            text=self.tr("First run downloads the selected model; internet is required.")
        )

    def _start_transcription(self) -> None:
        media_path = getattr(self, "media_path", "")
        model_path = getattr(self, "model_path", "")
        if not media_path:
            self.status_label.configure(text=self.tr("Choose a media file first."))
            return
        selected_language = self.language_menu.get()
        language = next((option for option in LANGUAGE_CODES if self._language_label(option) == selected_language), "")
        if language not in LANGUAGE_CODES:
            self.status_label.configure(text=self.tr("Unsupported transcription language."))
            return

        self.cancel_event.clear()
        self.transcribe_button.configure(state="disabled")
        self.cancel_button.configure(state="normal")
        self.progress_bar.set(0)
        self.status_label.configure(text=self.tr("Starting transcription..."))
        self.future = self.executor.submit(
            self._run_transcription,
            media_path,
            model_path,
            self.model_size,
            language,
        )

    def _run_transcription(
        self, media_path: str, model_path: str, model_size: str, language: str
    ) -> TranscriptionResult:
        try:
            result = transcribe_media(
                media_path,
                model_path=model_path or None,
                model_size=model_size,
                language=language,
                cancel_event=self.cancel_event,
                progress=lambda fraction, message: self.events.put(("progress", (fraction, message))),
            )
        except TranscriptionCancelled as exc:
            self.events.put(("cancelled", str(exc)))
            raise
        except Exception as exc:
            self.events.put(("error", str(exc)))
            raise
        self.events.put(("complete", result))
        return result

    def _poll_worker(self) -> None:
        while True:
            try:
                event, payload = self.events.get_nowait()
            except queue.Empty:
                break
            if event == "progress":
                if isinstance(payload, tuple) and len(payload) == 2:
                    fraction, message = payload
                    self.status_label.configure(text=self.tr(str(message)))
                    if fraction is not None:
                        self.progress_bar.set(float(fraction))
            elif event == "complete":
                if isinstance(payload, TranscriptionResult):
                    self._show_result(payload)
                self._finish_worker()
            elif event == "cancelled":
                self.status_label.configure(text=self.tr("Transcription cancelled."))
                self._finish_worker()
            elif event == "error":
                self.status_label.configure(text=f"{self.tr('Transcription failed')}: {payload}")
                self._finish_worker()
        if self.winfo_exists():
            self.poll_after_id = self.after(100, self._poll_worker)

    def _show_result(self, result: TranscriptionResult) -> None:
        self.transcript_box.delete("1.0", "end")
        self.transcript_box.insert("1.0", format_editor_text(result.segments))
        if result.language:
            language_name = {
                "uz": self.tr("Transcription language: Uzbek"),
                "en": self.tr("Transcription language: English"),
                "ru": self.tr("Transcription language: Russian"),
            }.get(result.language, result.language)
            probability = (
                f" ({result.language_probability:.0%})"
                if result.language_probability is not None
                else ""
            )
            language = f"{self.tr('Detected language')}: {language_name}{probability}"
            if result.language not in {"uz", "en", "ru"}:
                language += f" · {self.tr('Detected language is outside Uzbek, English, and Russian.')}"
        else:
            language = self.tr("Language detection unavailable")
        suffix = (
            f" · {self.tr('Speaker separation is not provided by this model.')}"
        )
        self.status_label.configure(
            text=f"{language} · {len(result.segments)} {self.tr('segments')}{suffix}"
        )
        self.progress_bar.set(1)

    def _current_segments(self) -> list[TranscriptSegment] | None:
        try:
            return parse_editor_text(self.transcript_box.get("1.0", "end-1c"))
        except ValueError as exc:
            self.status_label.configure(text=f"{self.tr('Transcript format error')}: {exc}")
            return None

    def _copy_all(self) -> None:
        segments = self._current_segments()
        if segments is None:
            return
        self.clipboard_clear()
        self.clipboard_append(export_transcript(segments, "txt"))
        self.status_label.configure(text=self.tr("Transcript copied."))

    def _copy_selected(self) -> None:
        try:
            selected = self.transcript_box.get("sel.first", "sel.last")
        except tk.TclError:
            self.status_label.configure(text=self.tr("Select transcript text to copy."))
            return
        self.clipboard_clear()
        self.clipboard_append(selected)

    def _export(self, format_name: str) -> None:
        segments = self._current_segments()
        if segments is None:
            return
        path = filedialog.asksaveasfilename(
            parent=self,
            title=self.tr("Export transcript"),
            defaultextension=f".{format_name}",
            initialfile=f"{Path(getattr(self, 'media_path', 'transcript')).stem}.{format_name}",
            filetypes=[(f"{format_name.upper()} file", f"*.{format_name}")],
        )
        if not path:
            return
        try:
            Path(path).write_text(export_transcript(segments, format_name), encoding="utf-8")
        except OSError as exc:
            self.status_label.configure(text=f"{self.tr('Transcript export failed')}: {exc}")
            return
        self.status_label.configure(text=f"{self.tr('Transcript exported')}: {os.path.basename(path)}")

    def _send_to_timeline(self) -> None:
        segments = self._current_segments()
        if segments is None:
            return
        if not segments:
            self.status_label.configure(text=self.tr("There are no subtitle segments to add."))
            return
        self.on_add_subtitles(segments)
        self.status_label.configure(text=self.tr("Subtitles added to timeline."))

    def _cancel_transcription(self) -> None:
        self.cancel_event.set()
        self.cancel_button.configure(state="disabled")
        self.status_label.configure(text=self.tr("Cancelling transcription..."))

    def _finish_worker(self) -> None:
        self.future = None
        self.transcribe_button.configure(state="normal")
        self.cancel_button.configure(state="disabled")

    def close(self) -> None:
        self.cancel_event.set()
        if self.poll_after_id:
            self.after_cancel(self.poll_after_id)
            self.poll_after_id = None
        self.executor.shutdown(wait=False, cancel_futures=True)
        self.destroy()
