from __future__ import annotations

import logging
import shutil
import subprocess
import threading
from fractions import Fraction

from .timeline_model import MediaType, TimelineClip, TimelineProject


logger = logging.getLogger(__name__)


def _atempo_chain(speed: Fraction) -> list[str]:
    value = float(speed)
    factors: list[float] = []
    while value > 2.0:
        factors.append(2.0)
        value /= 2.0
    while value < 0.5:
        factors.append(0.5)
        value /= 0.5
    factors.append(value)
    return [f"{factor:.12g}" for factor in factors]


def build_audio_preview_command(
    project: TimelineProject,
    start_frame: Fraction,
    *,
    ffmpeg: str = "ffmpeg",
) -> list[str] | None:
    track_order = {track_id: index for index, track_id in enumerate(project.tracks)}
    audio_clips = [
        clip
        for clip in project.clips.values()
        if clip.media_type == MediaType.AUDIO
        or (
            clip.media_type == MediaType.VIDEO
            and clip.audio_enabled
            and project.media[clip.media_id].has_embedded_audio
        )
    ]
    audio_clips.sort(
        key=lambda clip: (
            track_order.get(clip.track_id, len(track_order)),
            clip.timeline_start_frame,
            clip.clip_id,
        )
    )

    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-filter_complex_threads", "1"]
    filters: list[str] = []
    audio_labels: list[str] = []
    input_index = 0

    for clip in audio_clips:
        if clip.volume <= 0 or clip.timeline_end_frame <= start_frame:
            continue
        asset = project.media[clip.media_id]
        clip_position = max(start_frame, clip.timeline_start_frame)
        elapsed_frames = clip_position - clip.timeline_start_frame
        source_frame = (
            clip.source_start_frame
            + elapsed_frames * clip.playback_speed * clip.source_fps / project.timeline_fps
        )
        source_seconds = float(source_frame / clip.source_fps)
        source_duration = float(
            (clip.timeline_end_frame - clip_position)
            * clip.playback_speed
            / project.timeline_fps
        )
        timeline_offset = max(Fraction(0), clip.timeline_start_frame - start_frame)
        delay_ms = round(float(timeline_offset / project.timeline_fps) * 1000)

        command.extend(["-ss", f"{source_seconds:.9f}", "-i", asset.path])

        filters_for_clip = [
            f"atrim=duration={source_duration:.9f}",
            "asetpts=PTS-STARTPTS",
            *[f"atempo={tempo}" for tempo in _atempo_chain(clip.playback_speed)],
        ]
        fade_in_seconds = float(clip.fade_in_frames / project.timeline_fps)
        elapsed_seconds = float(elapsed_frames / project.timeline_fps)
        if fade_in_seconds and elapsed_seconds == 0:
            filters_for_clip.append(f"afade=t=in:st=0:d={fade_in_seconds:.9f}")
        elif fade_in_seconds and elapsed_seconds < fade_in_seconds:
            initial_gain = max(0.0, min(1.0, elapsed_seconds / fade_in_seconds))
            filters_for_clip.append(f"volume={float(clip.volume) * initial_gain:.9f}")
        else:
            filters_for_clip.append(f"volume={float(clip.volume):.9f}")

        fade_out_seconds = float(clip.fade_out_frames / project.timeline_fps)
        remaining_seconds = float((clip.timeline_end_frame - clip_position) / project.timeline_fps)
        if fade_out_seconds:
            fade_duration = min(fade_out_seconds, remaining_seconds)
            fade_start = max(0.0, remaining_seconds - fade_duration)
            filters_for_clip.append(f"afade=t=out:st={fade_start:.9f}:d={fade_duration:.9f}")

        noise_amount = float(clip.noise_reduction)
        if noise_amount > 0:
            noise_reduction_db = 1.5 + noise_amount * 35.0
            noise_floor = -20.0 - noise_amount * 20.0
            filters_for_clip.append(
                f"afftdn=nf={noise_floor:.2f}:nr={noise_reduction_db:.2f}:tn=1:ad=1"
            )
            filters_for_clip.append("highpass=f=70:p=2")
            filters_for_clip.append("lowpass=f=16000:p=2")
            gate_threshold = 0.004 + noise_amount * 0.020
            filters_for_clip.append(
                f"agate=threshold={gate_threshold:.5f}:ratio=3:attack=5:release=120"
            )

        filters_for_clip.extend(
            [
                "aresample=48000",
                "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo",
                f"adelay={delay_ms}:all=1",
            ]
        )
        label = f"audio{input_index}"
        filters.append(f"[{input_index}:a:0]{','.join(filters_for_clip)}[{label}]")
        audio_labels.append(f"[{label}]")
        input_index += 1

    if not audio_labels:
        return None
    if len(audio_labels) == 1:
        filters.append(f"{audio_labels[0]}anull[aout]")
    else:
        filters.append(
            f"{''.join(audio_labels)}amix=inputs={len(audio_labels)}:duration=longest:dropout_transition=0[aout]"
        )
    command.extend(
        [
            "-filter_complex",
            ";".join(filters),
            "-map",
            "[aout]",
            "-vn",
            "-sn",
            "-dn",
            "-f",
            "s16le",
            "-acodec",
            "pcm_s16le",
            "-ar",
            "48000",
            "-ac",
            "2",
            "pipe:1",
        ]
    )
    return command


class AudioPreviewPlayer:
    def __init__(self, ffmpeg_command: list[str], *, ffplay: str = "ffplay") -> None:
        self._command = ffmpeg_command
        self._ffplay = ffplay
        self._stop = threading.Event()
        self._process_lock = threading.Lock()
        self._error: str | None = None
        self._decoder: subprocess.Popen | None = None
        self._player: subprocess.Popen | None = None
        self._thread = threading.Thread(target=self._run, name="cripedit-audio-preview", daemon=True)
        self._thread.start()

    @staticmethod
    def available() -> bool:
        return shutil.which("ffplay") is not None

    def close(self) -> None:
        self._stop.set()
        with self._process_lock:
            processes = (self._decoder, self._player)
        for process in processes:
            if process and process.poll() is None:
                try:
                    process.terminate()
                except OSError:
                    pass
        if self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=0.5)

    def take_error(self) -> str | None:
        with self._process_lock:
            error = self._error
            self._error = None
            return error

    def _set_error(self, message: str) -> None:
        with self._process_lock:
            self._error = message

    def _run(self) -> None:
        decoder: subprocess.Popen | None = None
        player: subprocess.Popen | None = None
        try:
            player = subprocess.Popen(
                [
                    self._ffplay,
                    "-nodisp",
                    "-autoexit",
                    "-loglevel",
                    "error",
                    "-f",
                    "s16le",
                    "-ar",
                    "48000",
                    "-ch_layout",
                    "stereo",
                    "-i",
                    "pipe:0",
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                bufsize=0,
            )
            with self._process_lock:
                self._player = player
            if self._stop.is_set():
                return
            decoder = subprocess.Popen(
                self._command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
            )
            with self._process_lock:
                self._decoder = decoder
            if decoder.stdout is None or player.stdin is None:
                return
            while not self._stop.is_set():
                chunk = decoder.stdout.read(16_384)
                if not chunk:
                    break
                player.stdin.write(chunk)
            if player.stdin:
                player.stdin.close()
            if decoder.poll() is not None and decoder.returncode:
                detail = decoder.stderr.read(4096).decode(errors="replace").strip() if decoder.stderr else ""
                self._set_error(f"Audio decoding failed: {detail or decoder.returncode}")
            if not self._stop.is_set():
                player.wait()
                if player.returncode:
                    detail = player.stderr.read(4096).decode(errors="replace").strip() if player.stderr else ""
                    self._set_error(f"Audio output failed: {detail or player.returncode}")
        except BrokenPipeError:
            if not self._stop.is_set():
                detail = ""
                if player and player.stderr and player.poll() is not None:
                    detail = player.stderr.read(4096).decode(errors="replace").strip()
                message = f"Audio output stopped unexpectedly: {detail or 'ffplay closed its input'}"
                self._set_error(message)
                logger.error("%s", message)
        except (OSError, ValueError) as exc:
            if not self._stop.is_set():
                message = f"Audio preview could not start: {exc}"
                self._set_error(message)
                logger.error("%s", message)
        finally:
            for process in (decoder, player):
                if process and process.poll() is None and self._stop.is_set():
                    try:
                        process.terminate()
                    except OSError:
                        pass
            with self._process_lock:
                self._decoder = None
                self._player = None
