from __future__ import annotations

from dataclasses import dataclass
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
from typing import Callable, Iterable


LANGUAGE_CODES = {
    "Automatic": None,
    "Uzbek": "uz",
    "English": "en",
    "Russian": "ru",
}
MODEL_SIZES = ("tiny", "base", "small", "medium", "large-v3")
_TIMESTAMP_PATTERN = re.compile(
    r"^\[(?P<start>\d{2,}:\d{2}:\d{2}[,.]\d{3}) --> "
    r"(?P<end>\d{2,}:\d{2}:\d{2}[,.]\d{3})\](?: "
    r"\[(?P<speaker>[^\]]{1,80})\])?\t(?P<text>.*)$"
)


@dataclass(frozen=True)
class TranscriptSegment:
    start: float
    end: float
    text: str
    speaker_id: str | None = None

    def __post_init__(self) -> None:
        if not math.isfinite(self.start) or not math.isfinite(self.end):
            raise ValueError("Transcript timestamps must be finite.")
        if self.start < 0 or self.end <= self.start:
            raise ValueError("Transcript segment end must be after its non-negative start.")
        if not isinstance(self.text, str) or not self.text.strip():
            raise ValueError("Transcript segment text cannot be empty.")


@dataclass(frozen=True)
class TranscriptionResult:
    segments: tuple[TranscriptSegment, ...]
    language: str | None
    language_probability: float | None = None


class TranscriptionError(RuntimeError):
    pass


class TranscriptionCancelled(TranscriptionError):
    pass


ProgressCallback = Callable[[float | None, str], None]


def transcribe_media(
    media_path: str | os.PathLike[str],
    *,
    model_path: str | os.PathLike[str] | None = None,
    model_size: str = "small",
    language: str = "Automatic",
    cancel_event: threading.Event | None = None,
    progress: ProgressCallback | None = None,
) -> TranscriptionResult:
    """Transcribe with a local model directory or a cached/downloadable model size."""
    source = Path(media_path)
    if not source.is_file():
        raise TranscriptionError(f"Media file was not found: {source}")
    if model_path is not None and not Path(model_path).is_dir():
        raise TranscriptionError("The selected local faster-whisper model folder was not found.")
    if model_path is None and model_size not in MODEL_SIZES:
        raise TranscriptionError(f"Unsupported faster-whisper model size: {model_size}")
    if language not in LANGUAGE_CODES:
        raise TranscriptionError(f"Unsupported transcription language: {language}")
    if cancel_event is None:
        cancel_event = threading.Event()

    _check_cancelled(cancel_event)
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise TranscriptionError(
            "Local transcription requires faster-whisper. Install it with "
            "\"python -m pip install -r requirements-transcription.txt\"."
        ) from exc

    if progress:
        progress(None, "Loading local speech model")
    model_identifier = str(Path(model_path)) if model_path is not None else model_size
    try:
        model = WhisperModel(model_identifier, device="cpu", compute_type="int8")
    except Exception as exc:
        raise TranscriptionError(
            f"Could not load the speech model '{model_identifier}'. "
            "Check your internet connection for the first download, or choose a valid local model folder. "
            f"Details: {exc}"
        ) from exc

    if progress:
        progress(None, "Extracting audio with FFmpeg")
    wav_path = _extract_audio(source, cancel_event)
    try:
        _check_cancelled(cancel_event)
        segments_iter, info = model.transcribe(
            wav_path,
            language=LANGUAGE_CODES[language],
            beam_size=5,
            vad_filter=True,
        )
        duration = max(0.0, float(getattr(info, "duration", 0.0) or 0.0))
        results: list[TranscriptSegment] = []
        for item in segments_iter:
            _check_cancelled(cancel_event)
            text = str(getattr(item, "text", "")).strip()
            start = float(getattr(item, "start", 0.0))
            end = float(getattr(item, "end", 0.0))
            if text and math.isfinite(start) and math.isfinite(end) and start >= 0 and end > start:
                results.append(TranscriptSegment(start, end, text))
            if progress:
                fraction = min(1.0, max(0.0, end / duration)) if duration else None
                progress(fraction, "Transcribing audio")
        _check_cancelled(cancel_event)
        return TranscriptionResult(
            tuple(results),
            getattr(info, "language", None),
            getattr(info, "language_probability", None),
        )
    finally:
        try:
            os.unlink(wav_path)
        except FileNotFoundError:
            pass


def _extract_audio(source: Path, cancel_event: threading.Event) -> str:
    handle = tempfile.NamedTemporaryFile(prefix="cripedit-transcription-", suffix=".wav", delete=False)
    wav_path = handle.name
    handle.close()
    stderr_path = f"{wav_path}.stderr"
    command = [
        "ffmpeg",
        "-nostdin",
        "-y",
        "-v",
        "error",
        "-i",
        str(source),
        "-map",
        "0:a:0",
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "pcm_s16le",
        wav_path,
    ]
    try:
        with open(stderr_path, "wb") as error_log:
            try:
                process = subprocess.Popen(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=error_log,
                )
            except OSError as exc:
                raise TranscriptionError(f"Could not start FFmpeg: {exc}") from exc
            while process.poll() is None:
                if cancel_event.wait(0.1):
                    process.terminate()
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                    raise TranscriptionCancelled("Transcription was cancelled.")
            if process.returncode:
                error_log.flush()
                error = Path(stderr_path).read_text(encoding="utf-8", errors="replace").strip()
                detail = error or "No audio stream could be decoded."
                raise TranscriptionError(f"FFmpeg could not extract audio: {detail[-1200:]}")
        return wav_path
    except Exception:
        try:
            os.unlink(wav_path)
        except FileNotFoundError:
            pass
        raise
    finally:
        try:
            os.unlink(stderr_path)
        except FileNotFoundError:
            pass


def _check_cancelled(cancel_event: threading.Event) -> None:
    if cancel_event.is_set():
        raise TranscriptionCancelled("Transcription was cancelled.")


def format_timestamp(seconds: float, *, decimal_separator: str = ",") -> str:
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError("Timestamp must be a non-negative finite value.")
    milliseconds = round(seconds * 1000)
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    whole_seconds, milliseconds = divmod(remainder, 1000)
    return f"{hours:02}:{minutes:02}:{whole_seconds:02}{decimal_separator}{milliseconds:03}"


def format_editor_text(segments: Iterable[TranscriptSegment]) -> str:
    lines = []
    for segment in segments:
        speaker = f" [{segment.speaker_id}]" if segment.speaker_id else ""
        lines.append(
            f"[{format_timestamp(segment.start)} --> {format_timestamp(segment.end)}]"
            f"{speaker}\t{' '.join(segment.text.splitlines())}"
        )
    return "\n".join(lines)


def parse_editor_text(text: str) -> list[TranscriptSegment]:
    segments: list[TranscriptSegment] = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        match = _TIMESTAMP_PATTERN.match(line)
        if not match:
            raise ValueError(f"Invalid timestamp or segment format on line {line_number}.")
        start = _parse_timestamp(match.group("start"))
        end = _parse_timestamp(match.group("end"))
        segments.append(
            TranscriptSegment(
                start,
                end,
                match.group("text"),
                match.group("speaker"),
            )
        )
    return segments


def export_transcript(segments: Iterable[TranscriptSegment], format_name: str) -> str:
    items = list(segments)
    if format_name == "txt":
        return "\n".join(_speaker_text(item) for item in items)
    if format_name not in {"srt", "vtt"}:
        raise ValueError(f"Unsupported transcript export format: {format_name}")

    blocks = []
    for index, segment in enumerate(items, start=1):
        start = format_timestamp(segment.start, decimal_separator="." if format_name == "vtt" else ",")
        end = format_timestamp(segment.end, decimal_separator="." if format_name == "vtt" else ",")
        body = _speaker_text(segment)
        if format_name == "srt":
            blocks.append(f"{index}\n{start} --> {end}\n{body}")
        else:
            blocks.append(f"{start} --> {end}\n{body}")
    content = "\n\n".join(blocks)
    return f"WEBVTT\n\n{content}" if format_name == "vtt" else content


def _speaker_text(segment: TranscriptSegment) -> str:
    if segment.speaker_id:
        return f"{segment.speaker_id}: {segment.text}"
    return segment.text


def _parse_timestamp(value: str) -> float:
    normalized = value.replace(",", ".")
    hours, minutes, seconds = normalized.split(":")
    minute_value = int(minutes)
    second_value = float(seconds)
    if minute_value >= 60 or not 0 <= second_value < 60:
        raise ValueError(f"Invalid timestamp: {value}")
    return int(hours) * 3600 + minute_value * 60 + second_value
