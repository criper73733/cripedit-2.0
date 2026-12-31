from __future__ import annotations

import math
import os
import queue
import subprocess
import tempfile
import threading
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path

from .effects import EffectInstance, ffmpeg_filters
from .project_settings import ExportSettings
from .timeline_model import MediaType, TimelineClip, TimelineProject


class ExportCancelledError(Exception):
    pass


def build_export_command(
    project: TimelineProject,
    output_path: str,
    width: int | None = None,
    height: int | None = None,
    text_files: dict[str, str] | None = None,
    export_settings: ExportSettings | None = None,
) -> list[str]:
    width = width or project.settings.width
    height = height or project.settings.height
    export_settings = export_settings or ExportSettings()
    if not project.clips:
        raise ValueError("No clips in the timeline to export.")
    if width <= 0 or height <= 0:
        raise ValueError("Output dimensions must be positive.")

    project_aspect = project.settings.aspect_ratio
    if project_aspect is None:
        project_aspect = Fraction(width, height)

    duration_frames = max(clip.timeline_end_frame for clip in project.clips.values())
    duration = _seconds(duration_frames, project.timeline_fps)
    command = [
        "ffmpeg",
        "-y",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"color=c={project.settings.background_color}:s={width}x{height}:r={_rate(project.timeline_fps)}:d={duration}",
    ]
    video_clips = [
        clip
        for clip in project.clips.values()
        if clip.media_type in {MediaType.VIDEO, MediaType.IMAGE}
    ]
    audio_clips = [clip for clip in project.clips.values() if clip.media_type == MediaType.AUDIO]
    track_order = {track_id: index for index, track_id in enumerate(project.tracks)}
    video_clips.sort(key=lambda clip: (track_order[clip.track_id], clip.timeline_start_frame, clip.clip_id))
    audio_clips.sort(key=lambda clip: (track_order[clip.track_id], clip.timeline_start_frame, clip.clip_id))

    clip_inputs: dict[str, int] = {}
    for clip in video_clips + audio_clips:
        asset = project.media[clip.media_id]
        if clip.media_type == MediaType.IMAGE:
            image_duration = _seconds(asset.duration_source_frames, asset.source_fps)
            command.extend(
                [
                    "-loop",
                    "1",
                    "-framerate",
                    _rate(project.timeline_fps),
                    "-t",
                    image_duration,
                ]
            )
        command.extend(["-i", asset.path])
        clip_inputs[clip.clip_id] = len(clip_inputs) + 1

    filters: list[str] = ["[0:v]format=rgba[base0]"]
    base_label = "base0"
    for index, clip in enumerate(video_clips):
        input_index = clip_inputs[clip.clip_id]
        source_start, source_end = _source_seconds(clip)
        start = _seconds(clip.timeline_start_frame, project.timeline_fps)
        end = _seconds(clip.timeline_end_frame, project.timeline_fps)
        speed = _decimal(clip.playback_speed)
        video_label = f"video{index}"
        next_base = f"base{index + 1}"
        sample_aspect = project_aspect / Fraction(width, height)
        filters.extend(
            _video_input_filter_graph(
                clip,
                input_index,
                index,
                source_start,
                source_end,
                speed,
                start,
                width,
                height,
                sample_aspect,
            )
        )
        filters.append(
            f"[video_input{index}]"
            f"{_video_effect_filter_chain(clip)}"
            f"{_video_transform_filter_chain(clip, width, height)}[{video_label}]"
        )
        filters.append(
            f"[{base_label}][{video_label}]overlay="
            f"x='round(main_w*{_decimal(clip.transform.position_x)})-floor(overlay_w/2)':"
            f"y='round(main_h*{_decimal(clip.transform.position_y)})-floor(overlay_h/2)':"
            "eof_action=pass:shortest=0:"
            f"enable='between(t,{start},{end})'[{next_base}]"
        )
        base_label = next_base

    text_clips = [clip for clip in project.clips.values() if clip.media_type == MediaType.TEXT]
    text_clips.sort(key=lambda clip: (track_order[clip.track_id], clip.timeline_start_frame, clip.clip_id))
    for index, clip in enumerate(text_clips):
        asset = project.media[clip.media_id]
        start = _seconds(clip.timeline_start_frame, project.timeline_fps)
        end = _seconds(clip.timeline_end_frame, project.timeline_fps)
        alignment_offset = {"left": "0", "center": "text_w/2", "right": "text_w"}[asset.text_alignment]
        x = f"w*{_decimal(asset.position_x)}-{alignment_offset}"
        y = f"h*{_decimal(asset.position_y)}-text_h/2"
        opacity = _decimal(asset.text_opacity)
        text_scale = height / 540
        text_label = f"text{index}"
        text_option = (
            f"textfile='{_escape_filter_value(text_files[clip.clip_id])}'"
            if text_files and clip.clip_id in text_files
            else f"text='{_escape_drawtext(asset.text_content)}'"
        )
        draw_options = ":".join(
            [
                f"font='{_escape_filter_value(asset.font_family)}'",
                text_option,
                f"fontcolor={_ffmpeg_color(asset.text_color)}@{opacity}",
                f"fontsize={max(1, round(asset.font_size * text_scale))}",
                "box=1",
                f"boxcolor={_ffmpeg_color(asset.background_color)}@{opacity}",
                f"boxborderw={max(1, round(10 * text_scale))}",
                f"line_spacing={max(1, round(4 * text_scale))}",
                f"x={x}",
                f"y={y}",
                *_text_effect_options(clip.effects, start, end),
                f"enable='between(t,{start},{end})'",
            ]
        )
        filters.append(f"[{base_label}]drawtext={draw_options}[{text_label}]")
        base_label = text_label

    output_sample_aspect = project_aspect / Fraction(width, height)
    filters.append(
        f"[{base_label}]setsar={output_sample_aspect.numerator}/{output_sample_aspect.denominator},"
        "format=yuv420p[vout]"
    )
    audio_sources = [(clip, clip_inputs[clip.clip_id]) for clip in audio_clips]
    for clip in video_clips:
        asset = project.media[clip.media_id]
        if clip.audio_enabled and asset.has_embedded_audio:
            audio_sources.append((clip, clip_inputs[clip.clip_id]))
    for index, (clip, input_index) in enumerate(audio_sources):
        source_start, source_end = _source_seconds(clip)
        delay_ms = round(clip.timeline_start_frame / project.timeline_fps * 1000)
        atempo = ",".join(f"atempo={speed}" for speed in _atempo_chain(clip.playback_speed))
        audio_filters = [atempo, f"volume={_decimal(clip.volume)}"]
        fade_in = _seconds(clip.fade_in_frames, project.timeline_fps)
        fade_out = _seconds(clip.fade_out_frames, project.timeline_fps)
        if clip.fade_in_frames:
            audio_filters.append(f"afade=t=in:st=0:d={fade_in}")
        if clip.fade_out_frames:
            fade_start = _decimal(clip.duration_frames / project.timeline_fps - clip.fade_out_frames / project.timeline_fps)
            audio_filters.append(f"afade=t=out:st={fade_start}:d={fade_out}")
        if clip.noise_reduction > 0:
            noise_amount = float(clip.noise_reduction)
            noise_reduction_db = 1.5 + noise_amount * 35.0
            noise_floor = -20.0 - noise_amount * 20.0
            gate_threshold = 0.004 + noise_amount * 0.020
            audio_filters.append(
                f"afftdn=nf={noise_floor:.2f}:nr={noise_reduction_db:.2f}:tn=1:ad=1"
            )
            audio_filters.append("highpass=f=70:p=2")
            audio_filters.append("lowpass=f=16000:p=2")
            audio_filters.append(
                f"agate=threshold={gate_threshold:.5f}:ratio=3:attack=5:release=120"
            )
        audio_label = f"audio{index}"
        filters.append(
            f"[{input_index}:a:0]atrim=start={source_start}:end={source_end},"
            f"asetpts=PTS-STARTPTS,{','.join(audio_filters)},"
            f"adelay={delay_ms}:all=1[{audio_label}]"
        )
    if audio_sources:
        audio_labels = "".join(f"[audio{index}]" for index in range(len(audio_sources)))
        filters.append(
            f"{audio_labels}amix=inputs={len(audio_sources)}:duration=longest:"
            f"dropout_transition=0:normalize=0,atrim=duration={duration}[aout]"
        )

    command.extend(["-filter_complex", ";".join(filters), "-map", "[vout]"])
    if audio_sources:
        command.extend(["-map", "[aout]"])
    command.extend(
        [
            "-t", duration,
            "-c:v", "libx264" if export_settings.video_codec == "H.264" else "libx265",
            "-b:v", export_settings.video_bitrate,
            "-pix_fmt", "yuv420p",
        ]
    )
    if audio_sources:
        audio_codec = {"AAC": "aac", "ALAC": "alac", "PCM S16LE": "pcm_s16le"}[export_settings.audio_codec]
        command.extend(["-c:a", audio_codec, "-ar", str(project.settings.audio_sample_rate)])
        if export_settings.audio_codec == "AAC":
            command.extend(["-b:a", export_settings.audio_bitrate])
    if export_settings.container == "mp4":
        command.extend(["-movflags", "+faststart"])
    command.append(output_path)
    return command


def export_timeline(
    project: TimelineProject,
    output_path: str,
    width: int | None = None,
    height: int | None = None,
    export_settings: ExportSettings | None = None,
    progress_callback: Callable[[float], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise ExportCancelledError("Export cancelled.")

    with tempfile.TemporaryDirectory(prefix="cripedit-text-") as temp_dir:
        text_files: dict[str, str] = {}
        for index, clip in enumerate(project.clips.values()):
            if clip.media_type != MediaType.TEXT:
                continue
            text_path = os.path.join(temp_dir, f"text_{index}.txt")
            Path(text_path).write_text(project.media[clip.media_id].text_content, encoding="utf-8")
            text_files[clip.clip_id] = text_path
        output = Path(output_path)
        suffix = output.suffix or f".{(export_settings or ExportSettings()).container}"
        output_directory = os.path.dirname(os.path.abspath(output_path))
        descriptor, temporary_output = tempfile.mkstemp(
            prefix=".cripedit-export-",
            suffix=suffix,
            dir=output_directory,
        )
        os.close(descriptor)
        os.unlink(temporary_output)
        command = build_export_command(
            project,
            temporary_output,
            width,
            height,
            text_files,
            export_settings,
        )
        command[-1:-1] = ["-progress", "pipe:1", "-nostats"]
        duration = float(
            max(clip.timeline_end_frame for clip in project.clips.values())
            / project.timeline_fps
        )
        try:
            _run_ffmpeg_with_progress(command, duration, progress_callback, cancel_event)
            os.replace(temporary_output, output_path)
        finally:
            if os.path.exists(temporary_output):
                os.unlink(temporary_output)


def _run_ffmpeg_with_progress(
    command: list[str],
    duration: float,
    progress_callback: Callable[[float], None] | None,
    cancel_event: threading.Event | None,
) -> None:
    with tempfile.TemporaryFile(mode="w+t", encoding="utf-8") as error_output:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=error_output,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        if process.stdout is None:
            raise RuntimeError("FFmpeg progress output is unavailable.")

        output_lines: queue.Queue[str | None] = queue.Queue()

        def read_output() -> None:
            try:
                for line in process.stdout:
                    output_lines.put(line)
            finally:
                output_lines.put(None)

        reader = threading.Thread(
            target=read_output,
            name="cripedit-export-progress",
            daemon=True,
        )
        reader.start()
        try:
            if progress_callback is not None:
                progress_callback(0.0)
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    _stop_export_process(process)
                    raise ExportCancelledError("Export cancelled.")
                try:
                    line = output_lines.get(timeout=0.1)
                except queue.Empty:
                    continue
                if line is None:
                    break

                key, separator, value = line.strip().partition("=")
                if not separator or progress_callback is None:
                    continue
                if key == "out_time_ms":
                    try:
                        output_seconds = int(value) / 1_000_000
                    except ValueError:
                        continue
                    progress_callback(min(1.0, max(0.0, output_seconds / duration)))
                elif key == "progress" and value == "end":
                    progress_callback(1.0)

            return_code = process.wait()
        finally:
            if process.poll() is None:
                _stop_export_process(process)
            process.stdout.close()
            reader.join()

        error_output.seek(0)
        error_message = error_output.read()
        if return_code != 0:
            raise subprocess.CalledProcessError(return_code, command, stderr=error_message)


def _stop_export_process(process: subprocess.Popen[str]) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def _source_seconds(clip: TimelineClip) -> tuple[str, str]:
    return (
        _seconds(clip.source_start_frame, clip.source_fps),
        _seconds(clip.source_end_frame, clip.source_fps),
    )


def _video_effect_filter_chain(clip: TimelineClip) -> str:
    category = "Video" if clip.media_type == MediaType.VIDEO else "Image"
    filters = ffmpeg_filters(clip.effects, category=category)
    return f",{','.join(filters)}" if filters else ""


def _video_input_filter_graph(
    clip: TimelineClip,
    input_index: int,
    clip_index: int,
    source_start: str,
    source_end: str,
    speed: str,
    start: str,
    width: int,
    height: int,
    sample_aspect: Fraction,
) -> list[str]:
    prepared_label = f"video_prepared{clip_index}"
    graph = [
        f"[{input_index}:v:0]trim=start={source_start}:end={source_end},"
        f"setpts=(PTS-STARTPTS)/{speed}+{start}/TB,"
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,"
        f"setsar={sample_aspect.numerator}/{sample_aspect.denominator},"
        f"format=rgba[{prepared_label}]"
    ]
    settings = clip.chroma_key
    if clip.media_type != MediaType.VIDEO or not settings.enabled:
        graph.append(f"[{prepared_label}]null[video_input{clip_index}]")
        return graph

    key = [int(settings.key_color[index:index + 2], 16) for index in (1, 3, 5)]
    key_y = 0.299 * key[0] + 0.587 * key[1] + 0.114 * key[2]
    key_cb = (key[2] - key_y) * 0.564
    key_cr = (key[0] - key_y) * 0.713
    pixel_y = "0.299*r(X,Y)+0.587*g(X,Y)+0.114*b(X,Y)"
    pixel_cb = f"(0.564*(b(X,Y)-({pixel_y}))-{key_cb:.10g})/255"
    pixel_cr = f"(0.713*(r(X,Y)-({pixel_y}))-{key_cr:.10g})/255"
    distance = f"sqrt(pow({pixel_cb},2)+pow({pixel_cr},2))"
    low = float(settings.similarity) * 0.42 + float(settings.tolerance) * 0.7
    high = low + float(settings.edge_softness) * 0.24 + 0.002
    transition = f"clip(({distance}-{low:.10g})/{high - low:.10g},0,1)"
    smooth_alpha = f"({transition})*({transition})*(3-2*({transition}))"
    keyed_label = f"chroma_keyed{clip_index}"
    graph.append(
        f"[{prepared_label}]geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':"
        f"a='alpha(X,Y)*({smooth_alpha})'[{keyed_label}]"
    )

    alpha_label = keyed_label
    cleanup = float(settings.edge_cleanup)
    feather = float(settings.feather)
    if cleanup > 0 or feather > 0:
        rgb_label = f"chroma_rgb{clip_index}"
        alpha_input_label = f"chroma_alpha_input{clip_index}"
        alpha_output_label = f"chroma_alpha_output{clip_index}"
        graph.append(
            f"[{alpha_label}]split=2[{rgb_label}][{alpha_input_label}]"
        )
        alpha_filters = ["alphaextract"]
        if cleanup > 0:
            radius = max(3, min(9, 3 + 2 * int(cleanup * 3)))
            alpha_filters.extend(["erosion=threshold0=65535"] * ((radius - 1) // 2))
        if feather > 0:
            sigma = max(0.1, min(width, height) * feather * 0.025)
            alpha_filters.append(f"gblur=sigma={sigma:.10g}:steps=1:planes=1")
        graph.append(
            f"[{alpha_input_label}]{','.join(alpha_filters)}[{alpha_output_label}]"
        )
        merged_label = f"chroma_merged{clip_index}"
        graph.append(
            f"[{rgb_label}][{alpha_output_label}]alphamerge[{merged_label}]"
        )
        alpha_label = merged_label

    spill = float(settings.spill_suppression)
    if spill > 0:
        key_channel = max(range(3), key=key.__getitem__)
        channels = ["r(X,Y)", "g(X,Y)", "b(X,Y)"]
        other_channels = [index for index in range(3) if index != key_channel]
        key_pixel = channels[key_channel]
        other_pixels = f"max({channels[other_channels[0]]},{channels[other_channels[1]]})"
        excess = f"max(0,{key_pixel}-{other_pixels})"
        channels[key_channel] = f"max(0,{key_pixel}-{excess}*(1-alpha(X,Y)/255)*{spill:.10g})"
        spill_label = f"chroma_spill{clip_index}"
        graph.append(
            f"[{alpha_label}]geq=r='{channels[0]}':g='{channels[1]}':"
            f"b='{channels[2]}':a='alpha(X,Y)'[{spill_label}]"
        )
        alpha_label = spill_label

    opacity = float(settings.opacity)
    opacity_filters = [f"colorchannelmixer=aa={opacity:.10g}"] if opacity < 1 else []
    opacity_filters.append("null")
    graph.append(
        f"[{alpha_label}]{','.join(opacity_filters)}[video_input{clip_index}]"
    )
    return graph


def _video_transform_filter_chain(clip: TimelineClip, width: int, height: int) -> str:
    target_width = max(1, round(width * float(clip.transform.scale_x)))
    target_height = max(1, round(height * float(clip.transform.scale_y)))
    rotation = float(clip.transform.rotation_degrees)
    rotation_filter = (
        f",rotate=angle={-rotation:.10g}*PI/180:ow=rotw(iw):oh=roth(ih):c=none"
        if rotation
        else ""
    )
    opacity = float(clip.transform.opacity)
    opacity_filter = f",colorchannelmixer=aa={opacity:.10g}" if opacity < 1 else ""
    return (
        f"format=rgba,scale={target_width}:{target_height}:flags=lanczos"
        f"{rotation_filter}{opacity_filter}"
    )


def _text_effect_options(effects: list[EffectInstance], start: str, end: str) -> list[str]:
    options: list[str] = []
    for effect in effects:
        if not effect.enabled or effect.intensity <= 0:
            continue
        amount = effect.intensity / 100
        if effect.name in {"Shadow", "Glow", "Neon", "3D Text"}:
            color = effect.parameters.get("color", "#00ffff" if effect.name in {"Glow", "Neon"} else "#000000")
            try:
                shadow_color = _ffmpeg_color(str(color))
            except ValueError:
                shadow_color = "0x000000"
            distance = max(1, round(amount * 8))
            options.extend(
                [
                    f"shadowcolor={shadow_color}@{amount:.4g}",
                    f"shadowx={distance}",
                    f"shadowy={distance}",
                ]
            )
        elif effect.name in {"Outline", "Stroke"}:
            color = effect.parameters.get("color", "#000000")
            try:
                stroke_color = _ffmpeg_color(str(color))
            except ValueError:
                stroke_color = "0x000000"
            options.extend(
                [
                    f"borderw={max(1, round(amount * 5))}",
                    f"bordercolor={stroke_color}",
                ]
            )
        elif effect.name in {"Fade In", "Fade Out"}:
            try:
                duration = float(effect.parameters.get("duration", 1.0))
            except (TypeError, ValueError):
                duration = 1.0
            duration = min(60.0, max(0.01, duration)) if math.isfinite(duration) else 1.0
            if effect.name == "Fade In":
                expression = f"if(lt(t,{start}+{duration:.4g}),1-{amount:.4g}+{amount:.4g}*(t-{start})/{duration:.4g},1)"
            else:
                fade_start = max(float(start), float(end) - duration)
                expression = f"if(gt(t,{fade_start:.4g}),max(0,1-{amount:.4g}*(t-{fade_start:.4g})/{duration:.4g}),1)"
            options.append(f"alpha='{expression}'")
        elif effect.name in {"Slide In", "Slide Out", "Slide Up", "Slide Down"}:
            try:
                duration = float(effect.parameters.get("duration", 1.0))
            except (TypeError, ValueError):
                duration = 1.0
            duration = min(60.0, max(0.01, duration)) if math.isfinite(duration) else 1.0
            progress = f"if(lt(t-{start},{duration:.4g}),(t-{start})/{duration:.4g},1)"
            if effect.name == "Slide In":
                options.append(f"x='x+w*{amount:.4g}*(1-{progress})'")
            elif effect.name == "Slide Out":
                options.append(f"x='x-w*{amount:.4g}*(1-{progress})'")
            elif effect.name == "Slide Up":
                options.append(f"y='y+h*{amount:.4g}*(1-{progress})'")
            else:
                options.append(f"y='y-h*{amount:.4g}*(1-{progress})'")
        elif effect.name in {"Zoom In", "Zoom Out", "Scale In", "Scale Out", "Pop Up", "Elastic Pop"}:
            try:
                duration = float(effect.parameters.get("duration", 1.0))
            except (TypeError, ValueError):
                duration = 1.0
            duration = min(60.0, max(0.01, duration)) if math.isfinite(duration) else 1.0
            progress = f"if(lt(t-{start},{duration:.4g}),(t-{start})/{duration:.4g},1)"
            scale = f"max(0.1,1-{amount:.4g}+{amount:.4g}*{progress})"
            options.append(f"fontsize='max(1,fontsize*({scale}))'")
        elif effect.name in {"Wipe Left", "Wipe Right", "Blur In", "Blur Out"}:
            try:
                duration = float(effect.parameters.get("duration", 1.0))
            except (TypeError, ValueError):
                duration = 1.0
            duration = min(60.0, max(0.01, duration)) if math.isfinite(duration) else 1.0
            progress = f"if(lt(t-{start},{duration:.4g}),(t-{start})/{duration:.4g},1)"
            options.append(f"alpha='clamp({progress},0,1)'")
        elif effect.name in {"Pulse", "Bounce", "Float", "Spin", "Rotate", "Shake"}:
            try:
                duration = float(effect.parameters.get("duration", 1.0))
            except (TypeError, ValueError):
                duration = 1.0
            duration = min(60.0, max(0.01, duration)) if math.isfinite(duration) else 1.0
            if effect.name in {"Pulse", "Bounce"}:
                options.append(f"alpha='0.65+0.35*abs(sin(PI*(t-{start})/{max(duration, 0.01):.4g}))'")
            elif effect.name == "Float":
                options.append(f"y='y+12*{amount:.4g}*sin(3*(t-{start}))'")
            elif effect.name == "Shake":
                options.append(f"x='x+12*{amount:.4g}*sin(24*(t-{start}))'")
            else:
                options.append(f"alpha='1'")
    return options


def _seconds(frames: Fraction, fps: int | Fraction) -> str:
    return _decimal(frames / fps)


def _rate(value: int | Fraction) -> str:
    rate = Fraction(value)
    return f"{rate.numerator}/{rate.denominator}"


def _decimal(value: Fraction | int | float) -> str:
    return f"{float(value):.12g}"


def _atempo_chain(speed: Fraction) -> list[str]:
    value = float(speed)
    if not math.isfinite(value) or value <= 0:
        raise ValueError("Playback speed must be a positive finite value.")
    factors: list[float] = []
    while value > 2.0:
        factors.append(2.0)
        value /= 2.0
    while value < 0.5:
        factors.append(0.5)
        value /= 0.5
    factors.append(value)
    return [f"{factor:.12g}" for factor in factors]


def _ffmpeg_color(color: str) -> str:
    value = color.lstrip("#")
    if len(value) != 6 or any(character not in "0123456789abcdefABCDEF" for character in value):
        raise ValueError(f"Invalid RGB color: {color}")
    return f"0x{value}"


def _escape_filter_value(value: str) -> str:
    return value.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def _escape_drawtext(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace("'", "\\'")
        .replace(":", "\\:")
        .replace(",", "\\,")
        .replace(";", "\\;")
        .replace("%", "\\%")
        .replace("\n", "\\n")
    )