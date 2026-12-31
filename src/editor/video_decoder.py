from __future__ import annotations

import queue
import subprocess
import threading
import time
from dataclasses import dataclass
from fractions import Fraction


@dataclass(frozen=True)
class DecodedFrame:
    data: bytes
    frame_index: int = 0


@dataclass(frozen=True)
class DecodeFailure:
    message: str


@dataclass(frozen=True)
class DecodeEnd:
    pass


DecoderResult = DecodedFrame | DecodeFailure | DecodeEnd | None


class VideoFrameDecoder:
    """Decode a sequential stream on a worker thread with bounded frame buffering."""

    def __init__(
        self,
        path: str,
        start_seconds: float,
        output_size: tuple[int, int],
        fps: Fraction,
        playback_speed: Fraction = Fraction(1, 1),
        *,
        ffmpeg: str = "ffmpeg",
        queue_size: int = 3,
    ) -> None:
        width, height = output_size
        if width <= 0 or height <= 0 or fps <= 0 or playback_speed <= 0:
            raise ValueError("Decoder dimensions, frame rate, and playback speed must be positive.")
        if queue_size <= 0:
            raise ValueError("Decoder queue size must be positive.")
        self.output_size = output_size
        self.fps = fps
        self.playback_speed = playback_speed
        self.frame_size = width * height * 3
        self._command = self._build_command(
            path, start_seconds, width, height, fps, playback_speed, ffmpeg
        )
        self._frames: queue.Queue[DecoderResult] = queue.Queue(maxsize=queue_size)
        self._stop = threading.Event()
        self._process_lock = threading.Lock()
        self._process: subprocess.Popen | None = None
        self._thread = threading.Thread(target=self._decode, name="cripedit-video-decoder", daemon=True)
        self._frame_index = 0
        self._thread.start()

    @staticmethod
    def _build_command(
        path: str,
        start_seconds: float,
        width: int,
        height: int,
        fps: Fraction,
        playback_speed: Fraction,
        ffmpeg: str,
    ) -> list[str]:
        rate = f"{fps.numerator}/{fps.denominator}"
        inverse_speed = f"{playback_speed.denominator}/{playback_speed.numerator}"
        video_filter = (
            f"setpts=PTS*{inverse_speed},fps={rate},"
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=rgb24"
        )
        return [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            str(max(0.0, start_seconds)),
            "-i",
            path,
            "-an",
            "-sn",
            "-dn",
            "-vf",
            video_filter,
            "-fps_mode",
            "passthrough",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "pipe:1",
        ]

    def get_nowait(self) -> DecoderResult:
        try:
            return self._frames.get_nowait()
        except queue.Empty:
            return None

    def close(self, *, wait: bool = True) -> None:
        self._stop.set()
        with self._process_lock:
            process = self._process
        if process and process.poll() is None:
            process.terminate()
            if wait:
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
        if wait and self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=1)

    def _decode(self) -> None:
        stderr_data = bytearray()
        stderr_thread: threading.Thread | None = None
        process: subprocess.Popen | None = None
        try:
            process = subprocess.Popen(
                self._command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            with self._process_lock:
                self._process = process
            if process.stdout is None or process.stderr is None:
                raise RuntimeError("FFmpeg decoder did not provide its output streams.")
            stderr_thread = threading.Thread(
                target=self._drain_stderr,
                args=(process.stderr, stderr_data),
                name="cripedit-video-decoder-stderr",
                daemon=True,
            )
            stderr_thread.start()
            decode_started_at: float | None = None
            while not self._stop.is_set():
                frame = self._read_frame(process.stdout)
                if frame is None:
                    break
                if decode_started_at is None:
                    decode_started_at = time.monotonic()
                else:
                    frame_time = decode_started_at + self._frame_index / float(self.fps)
                    delay = frame_time - time.monotonic()
                    if delay > 0 and self._stop.wait(delay):
                        break
                self._offer_frame(DecodedFrame(frame, self._frame_index))
                self._frame_index += 1
            if not self._stop.is_set():
                return_code = process.wait()
                if stderr_thread.is_alive():
                    stderr_thread.join(timeout=1)
                if return_code:
                    detail = bytes(stderr_data).decode("utf-8", errors="replace").strip()
                    message = f"FFmpeg decoder exited with code {return_code}"
                    if detail:
                        message = f"{message}: {detail}"
                    self._offer_terminal(DecodeFailure(message))
                else:
                    self._offer_terminal(DecodeEnd())
        except OSError as exc:
            self._offer_terminal(DecodeFailure(f"Could not start FFmpeg decoder: {exc}"))
        except Exception as exc:
            self._offer_terminal(DecodeFailure(f"Video decoding failed: {exc}"))
        finally:
            if process and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            if process:
                if process.stdout:
                    process.stdout.close()
                if process.stderr:
                    process.stderr.close()
            with self._process_lock:
                self._process = None
            if stderr_thread and stderr_thread.is_alive():
                stderr_thread.join(timeout=0.2)

    @staticmethod
    def _drain_stderr(stream, output: bytearray) -> None:
        while True:
            chunk = stream.read(4096)
            if not chunk:
                return
            if len(output) < 16_384:
                output.extend(chunk[: 16_384 - len(output)])

    def _read_frame(self, stream) -> bytes | None:
        data = bytearray()
        while len(data) < self.frame_size and not self._stop.is_set():
            chunk = stream.read(self.frame_size - len(data))
            if not chunk:
                if data:
                    raise RuntimeError(
                        f"FFmpeg returned a truncated frame ({len(data)} of {self.frame_size} bytes)."
                    )
                return None
            data.extend(chunk)
        return bytes(data) if len(data) == self.frame_size else None

    def _offer_terminal(self, result: DecoderResult) -> None:
        while not self._stop.is_set():
            try:
                self._frames.put(result, timeout=0.05)
                return
            except queue.Full:
                continue

    def _offer_frame(self, frame: DecodedFrame) -> None:
        while not self._stop.is_set():
            try:
                self._frames.put_nowait(frame)
                return
            except queue.Full:
                try:
                    self._frames.get_nowait()
                except queue.Empty:
                    pass