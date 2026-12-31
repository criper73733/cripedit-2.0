from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field, fields, replace
from enum import Enum
from fractions import Fraction
import json
from pathlib import Path
from uuid import uuid4

from .effects import EffectInstance
from .project_settings import ProjectSettings, as_fraction, validate_color


def new_id() -> str:
    return str(uuid4())


def exact_frame(value: int | Fraction) -> Fraction:
    if isinstance(value, float):
        raise TypeError("Frame positions must be integers or Fractions, not floats.")
    return Fraction(value)


class MediaType(str, Enum):
    VIDEO = "video"
    IMAGE = "image"
    AUDIO = "audio"
    TEXT = "text"
    SHAPE = "shape"


@dataclass
class TransformState:
    position_x: Fraction = Fraction(1, 2)
    position_y: Fraction = Fraction(1, 2)
    scale_x: Fraction = Fraction(1, 1)
    scale_y: Fraction = Fraction(1, 1)
    rotation_degrees: Fraction = Fraction(0, 1)
    opacity: Fraction = Fraction(1, 1)

    def __post_init__(self) -> None:
        self.position_x = as_fraction(self.position_x)
        self.position_y = as_fraction(self.position_y)
        self.scale_x = as_fraction(self.scale_x)
        self.scale_y = as_fraction(self.scale_y)
        self.rotation_degrees = as_fraction(self.rotation_degrees)
        self.opacity = as_fraction(self.opacity)
        if self.scale_x <= 0 or self.scale_y <= 0 or self.scale_x > 10 or self.scale_y > 10:
            raise ValueError("Transform scale must be greater than zero and at most ten.")
        if not 0 <= self.opacity <= 1:
            raise ValueError("Transform opacity must be between zero and one.")


@dataclass
class ChromaKeySettings:
    enabled: bool = False
    key_color: str = "#00ff00"
    tolerance: Fraction = Fraction(1, 5)
    similarity: Fraction = Fraction(1, 4)
    edge_softness: Fraction = Fraction(1, 5)
    feather: Fraction = Fraction(0, 1)
    spill_suppression: Fraction = Fraction(1, 2)
    opacity: Fraction = Fraction(1, 1)
    edge_cleanup: Fraction = Fraction(0, 1)

    def __post_init__(self) -> None:
        self.key_color = validate_color(self.key_color)
        for field_name in (
            "tolerance",
            "similarity",
            "edge_softness",
            "feather",
            "spill_suppression",
            "opacity",
            "edge_cleanup",
        ):
            value = as_fraction(getattr(self, field_name))
            if not 0 <= value <= 1:
                raise ValueError(f"Chroma key {field_name} must be between zero and one.")
            setattr(self, field_name, value)

    def copy(self) -> ChromaKeySettings:
        return replace(self)


@dataclass
class MediaAsset:
    path: str
    media_type: MediaType
    source_fps: Fraction = Fraction(30, 1)
    duration_source_frames: Fraction = Fraction(0, 1)
    has_embedded_audio: bool = False
    audio_sample_rate: int = 48000
    audio_peaks: list[float] = field(default_factory=list)
    text_content: str = ""
    shape_type: str = "rectangle"
    shape_color: str = "#ffffff"
    font_family: str = "DejaVu Sans"
    font_size: int = 64
    text_color: str = "#ffffff"
    background_color: str = "#000000"
    text_opacity: Fraction = Fraction(1, 1)
    text_alignment: str = "center"
    position_x: Fraction = Fraction(1, 2)
    position_y: Fraction = Fraction(4, 5)
    media_id: str = field(default_factory=new_id)

    def __post_init__(self) -> None:
        self.source_fps = exact_frame(self.source_fps)
        self.duration_source_frames = exact_frame(self.duration_source_frames)
        self.text_opacity = exact_frame(self.text_opacity)
        self.position_x = exact_frame(self.position_x)
        self.position_y = exact_frame(self.position_y)
        self.shape_color = validate_color(self.shape_color)
        if self.source_fps <= 0 or self.duration_source_frames < 0:
            raise ValueError("Media frame rate must be positive and duration non-negative.")
        if self.audio_sample_rate <= 0 or self.font_size <= 0:
            raise ValueError("Audio sample rate and text font size must be positive.")
        if not 0 <= self.text_opacity <= 1:
            raise ValueError("Text opacity must be between zero and one.")
        if not 0 <= self.position_x <= 1 or not 0 <= self.position_y <= 1:
            raise ValueError("Text position must be expressed between zero and one.")
        if self.text_alignment not in {"left", "center", "right"}:
            raise ValueError("Text alignment must be left, center, or right.")
        if self.shape_type not in {"rectangle", "ellipse", "line"}:
            raise ValueError("Unsupported shape type.")


@dataclass
class TimelineTrack:
    name: str
    media_type: MediaType
    track_id: str = field(default_factory=new_id)


@dataclass
class TimelineClip:
    media_id: str
    track_id: str
    timeline_start_frame: Fraction
    source_start_frame: Fraction
    source_end_frame: Fraction
    media_type: MediaType
    source_fps: Fraction
    timeline_fps: Fraction = Fraction(30, 1)
    playback_speed: Fraction = Fraction(1, 1)
    audio_enabled: bool = True
    volume: Fraction = Fraction(1, 1)
    fade_in_frames: Fraction = Fraction(0, 1)
    fade_out_frames: Fraction = Fraction(0, 1)
    transform: TransformState = field(default_factory=TransformState)
    chroma_key: ChromaKeySettings = field(default_factory=ChromaKeySettings)
    clip_id: str = field(default_factory=new_id)
    effects: list[EffectInstance] = field(default_factory=list)
    noise_reduction: Fraction = Fraction(0, 1)

    def __post_init__(self) -> None:
        self.timeline_start_frame = exact_frame(self.timeline_start_frame)
        self.source_start_frame = exact_frame(self.source_start_frame)
        self.source_end_frame = exact_frame(self.source_end_frame)
        self.source_fps = exact_frame(self.source_fps)
        self.timeline_fps = exact_frame(self.timeline_fps)
        self.playback_speed = exact_frame(self.playback_speed)
        self.volume = exact_frame(self.volume)
        self.fade_in_frames = exact_frame(self.fade_in_frames)
        self.fade_out_frames = exact_frame(self.fade_out_frames)
        self.noise_reduction = exact_frame(self.noise_reduction)
        if not isinstance(self.effects, list):
            self.effects = []
        self.effects = [
            normalized
            for value in self.effects
            if (normalized := EffectInstance.from_dict(value.to_dict() if isinstance(value, EffectInstance) else value)) is not None
        ]
        if self.timeline_start_frame < 0:
            raise ValueError("Timeline start cannot be negative.")
        if self.source_start_frame < 0 or self.source_end_frame <= self.source_start_frame:
            raise ValueError("Source range must be non-negative and non-empty.")
        if self.source_fps <= 0 or self.timeline_fps <= 0 or self.playback_speed <= 0:
            raise ValueError("Frame rates and playback speed must be positive.")
        if self.volume < 0 or not 0 <= self.noise_reduction <= 1 or self.fade_in_frames < 0 or self.fade_out_frames < 0:
            raise ValueError("Volume, noise reduction, and fade durations cannot be outside their valid ranges.")

    @property
    def duration_frames(self) -> Fraction:
        source_duration = self.source_end_frame - self.source_start_frame
        return source_duration * self.timeline_fps / self.source_fps / self.playback_speed

    @property
    def timeline_end_frame(self) -> Fraction:
        return self.timeline_start_frame + self.duration_frames


@dataclass
class TimelineProject:
    timeline_fps: Fraction = Fraction(30, 1)
    playhead_frame: Fraction = Fraction(0, 1)
    settings: ProjectSettings = field(default_factory=ProjectSettings)
    media: dict[str, MediaAsset] = field(default_factory=dict)
    tracks: dict[str, TimelineTrack] = field(default_factory=dict)
    clips: dict[str, TimelineClip] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.timeline_fps = exact_frame(self.timeline_fps)
        if self.timeline_fps == 30 and self.settings.fps != 30:
            self.timeline_fps = self.settings.fps
        else:
            self.settings.fps = self.timeline_fps
        if self.timeline_fps <= 0:
            raise ValueError("Timeline frame rate must be positive.")
        self.playhead_frame = exact_frame(self.playhead_frame)
        if self.playhead_frame < 0:
            raise ValueError("Playhead cannot be before the timeline start.")

    def to_dict(self) -> dict:
        return {
            "format_version": 1,
            "timeline_fps": str(self.timeline_fps),
            "playhead_frame": str(self.playhead_frame),
            "settings": _serialize_dataclass(self.settings),
            "media": [_serialize_dataclass(asset) for asset in self.media.values()],
            "tracks": [_serialize_dataclass(track) for track in self.tracks.values()],
            "clips": [_serialize_dataclass(clip) for clip in self.clips.values()],
        }

    @classmethod
    def from_dict(cls, payload: dict) -> TimelineProject:
        if not isinstance(payload, dict) or payload.get("format_version") != 1:
            raise ValueError("Unsupported or invalid CripEdit project file.")
        if not all(isinstance(payload.get(key), list) for key in ("media", "tracks", "clips")):
            raise ValueError("Project media, tracks, and clips must be lists.")
        settings_payload = _known_fields(ProjectSettings, payload.get("settings"))
        settings = ProjectSettings(**settings_payload)
        project = cls(
            timeline_fps=Fraction(str(payload.get("timeline_fps", settings.fps))),
            playhead_frame=Fraction(str(payload.get("playhead_frame", 0))),
            settings=settings,
        )
        for item in payload["media"]:
            data = _known_fields(MediaAsset, item)
            data["media_type"] = MediaType(data["media_type"])
            project.add_media(MediaAsset(**data))
        for item in payload["tracks"]:
            data = _known_fields(TimelineTrack, item)
            data["media_type"] = MediaType(data["media_type"])
            project.add_track(TimelineTrack(**data))
        for item in payload["clips"]:
            data = _known_fields(TimelineClip, item)
            data["media_type"] = MediaType(data["media_type"])
            transform = data.get("transform")
            data["transform"] = TransformState(**_known_fields(TransformState, transform)) if transform else TransformState()
            chroma_key = data.get("chroma_key")
            data["chroma_key"] = ChromaKeySettings(**_known_fields(ChromaKeySettings, chroma_key)) if chroma_key else ChromaKeySettings()
            data["effects"] = [
                effect for item in data.get("effects", [])
                if (effect := EffectInstance.from_dict(item)) is not None
            ]
            project.add_clip(TimelineClip(**data))
        return project

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> TimelineProject:
        with Path(path).open("r", encoding="utf-8") as handle:
            return cls.from_dict(json.load(handle))

    def apply_settings(self, settings: ProjectSettings) -> None:
        new_fps = as_fraction(settings.fps)
        if new_fps <= 0:
            raise ValueError("Project frame rate must be positive.")
        frame_scale = new_fps / self.timeline_fps
        self.playhead_frame *= frame_scale
        for clip in self.clips.values():
            clip.timeline_start_frame *= frame_scale
            clip.fade_in_frames *= frame_scale
            clip.fade_out_frames *= frame_scale
            clip.timeline_fps = new_fps
        self.timeline_fps = new_fps
        settings.fps = new_fps
        self.settings = settings

    def set_playhead(self, frame: int | Fraction) -> None:
        playhead = exact_frame(frame)
        if playhead < 0:
            raise ValueError("Playhead cannot be before the timeline start.")
        self.playhead_frame = playhead

    def add_media(self, asset: MediaAsset) -> None:
        if asset.media_id in self.media:
            raise ValueError(f"Duplicate media ID: {asset.media_id}")
        self.media[asset.media_id] = asset

    def add_track(self, track: TimelineTrack) -> None:
        if track.track_id in self.tracks:
            raise ValueError(f"Duplicate track ID: {track.track_id}")
        self.tracks[track.track_id] = track

    def add_clip(self, clip: TimelineClip) -> None:
        if clip.clip_id in self.clips:
            raise ValueError(f"Duplicate clip ID: {clip.clip_id}")
        asset = self.media.get(clip.media_id)
        track = self.tracks.get(clip.track_id)
        if asset is None or track is None:
            raise ValueError("Clip media and track must already exist in the project.")
        valid_track = (
            clip.media_type == track.media_type
            or clip.media_type == MediaType.IMAGE and track.media_type == MediaType.VIDEO
            or clip.media_type == MediaType.SHAPE and track.media_type == MediaType.TEXT
        )
        if clip.media_type != asset.media_type or not valid_track:
            raise ValueError("Clip, media, and track types must match.")
        if clip.source_end_frame > asset.duration_source_frames:
            raise ValueError("Clip source range exceeds the media duration.")
        if clip.source_fps != asset.source_fps or clip.timeline_fps != self.timeline_fps:
            raise ValueError("Clip frame rates must match its media and project.")
        self.clips[clip.clip_id] = clip

    def add_subtitle(
        self,
        track_id: str,
        start_frame: int | Fraction,
        end_frame: int | Fraction,
        text: str,
    ) -> TimelineClip:
        start = exact_frame(start_frame)
        end = exact_frame(end_frame)
        track = self.tracks.get(track_id)
        if track is None or track.media_type != MediaType.TEXT:
            raise ValueError("Subtitles must be added to an existing text track.")
        if start < 0 or end <= start or not text.strip():
            raise ValueError("Subtitle text and a valid non-empty timeline range are required.")
        duration = end - start
        asset = MediaAsset(
            path="",
            media_type=MediaType.TEXT,
            source_fps=self.timeline_fps,
            duration_source_frames=duration,
            text_content=text,
            font_size=30,
            text_opacity=Fraction(9, 10),
            position_y=Fraction(9, 10),
        )
        self.add_media(asset)
        clip = TimelineClip(
            media_id=asset.media_id,
            track_id=track_id,
            timeline_start_frame=start,
            source_start_frame=Fraction(0),
            source_end_frame=duration,
            media_type=MediaType.TEXT,
            source_fps=self.timeline_fps,
            timeline_fps=self.timeline_fps,
        )
        self.add_clip(clip)
        return clip

    def clips_on_track(self, track_id: str) -> list[TimelineClip]:
        return sorted(
            (clip for clip in self.clips.values() if clip.track_id == track_id),
            key=lambda clip: (clip.timeline_start_frame, clip.clip_id),
        )

    def move_clip(
        self,
        clip_id: str,
        timeline_start_frame: int | Fraction,
        track_id: str | None = None,
    ) -> None:
        start = exact_frame(timeline_start_frame)
        if start < 0:
            raise ValueError("Timeline start cannot be negative.")
        clip = self.clips[clip_id]
        if track_id is not None:
            track = self.tracks.get(track_id)
            if track is None or track.media_type != clip.media_type:
                raise ValueError("Clip can only move to an existing track of the same media type.")
            clip.track_id = track_id
        clip.timeline_start_frame = start

    def set_playback_speed(self, clip_id: str, speed: int | Fraction) -> None:
        value = exact_frame(speed)
        if value <= 0:
            raise ValueError("Playback speed must be positive.")
        self.clips[clip_id].playback_speed = value

    def set_transform(
        self,
        clip_id: str,
        *,
        position_x: int | float | str | Fraction | None = None,
        position_y: int | float | str | Fraction | None = None,
        scale_x: int | float | str | Fraction | None = None,
        scale_y: int | float | str | Fraction | None = None,
        rotation_degrees: int | float | str | Fraction | None = None,
        opacity: int | float | str | Fraction | None = None,
    ) -> None:
        transform = self.clips[clip_id].transform
        for name, value in (
            ("position_x", position_x),
            ("position_y", position_y),
            ("scale_x", scale_x),
            ("scale_y", scale_y),
            ("rotation_degrees", rotation_degrees),
            ("opacity", opacity),
        ):
            if value is not None:
                setattr(transform, name, as_fraction(value))
        transform.__post_init__()

    def set_chroma_key(self, clip_id: str, settings: ChromaKeySettings) -> None:
        clip = self.clips[clip_id]
        if clip.media_type != MediaType.VIDEO:
            raise ValueError("Chroma key can only be attached to a video clip.")
        clip.chroma_key = settings.copy()

    def add_effect(self, clip_id: str, effect: EffectInstance) -> None:
        clip = self.clips[clip_id]
        if clip.media_type not in {MediaType.VIDEO, MediaType.IMAGE, MediaType.TEXT}:
            raise ValueError("Effects can only be attached to video, image, or text clips.")
        if not isinstance(effect, EffectInstance) or not effect.name:
            raise ValueError("A valid effect is required.")
        clip.effects.append(EffectInstance.from_dict(effect.to_dict()) or EffectInstance(effect.name))

    def set_effect_intensity(self, clip_id: str, index: int, intensity: float) -> None:
        effect = self.clips[clip_id].effects[index]
        effect.intensity = EffectInstance(effect.name, intensity, effect.enabled, effect.parameters).intensity

    def remove_effect(self, clip_id: str, index: int) -> None:
        del self.clips[clip_id].effects[index]

    def clear_effects(self, clip_id: str) -> None:
        self.clips[clip_id].effects.clear()

    def set_audio_volume(self, clip_id: str, volume: int | Fraction) -> None:
        value = exact_frame(volume)
        if value < 0 or value > 4:
            raise ValueError("Audio volume must be between zero and four.")
        self.clips[clip_id].volume = value

    def set_audio_fades(
        self,
        clip_id: str,
        fade_in_frames: int | Fraction,
        fade_out_frames: int | Fraction,
    ) -> None:
        clip = self.clips[clip_id]
        fade_in = exact_frame(fade_in_frames)
        fade_out = exact_frame(fade_out_frames)
        if fade_in < 0 or fade_out < 0 or fade_in + fade_out > clip.duration_frames:
            raise ValueError("Audio fades must fit within the clip duration.")
        clip.fade_in_frames = fade_in
        clip.fade_out_frames = fade_out

    def detach_audio(self, clip_id: str, audio_track_id: str) -> TimelineClip:
        video_clip = self.clips[clip_id]
        video_asset = self.media[video_clip.media_id]
        if video_clip.media_type != MediaType.VIDEO or not video_asset.has_embedded_audio:
            raise ValueError("The selected video has no embedded audio to detach.")
        track = self.tracks.get(audio_track_id)
        if track is None or track.media_type != MediaType.AUDIO:
            raise ValueError("Detached audio requires an existing audio track.")
        audio_rate = Fraction(video_asset.audio_sample_rate, 1)
        duration_frames = (
            video_asset.duration_source_frames
            * audio_rate
            / video_asset.source_fps
        )
        audio_asset = MediaAsset(
            path=video_asset.path,
            media_type=MediaType.AUDIO,
            source_fps=audio_rate,
            duration_source_frames=duration_frames,
            audio_sample_rate=video_asset.audio_sample_rate,
        )
        self.add_media(audio_asset)
        audio_clip = TimelineClip(
            media_id=audio_asset.media_id,
            track_id=audio_track_id,
            timeline_start_frame=video_clip.timeline_start_frame,
            source_start_frame=(video_clip.source_start_frame * audio_rate / video_clip.source_fps),
            source_end_frame=(video_clip.source_end_frame * audio_rate / video_clip.source_fps),
            media_type=MediaType.AUDIO,
            source_fps=audio_rate,
            timeline_fps=self.timeline_fps,
            playback_speed=video_clip.playback_speed,
            volume=video_clip.volume,
            noise_reduction=video_clip.noise_reduction,
            fade_in_frames=video_clip.fade_in_frames,
            fade_out_frames=video_clip.fade_out_frames,
        )
        self.add_clip(audio_clip)
        video_clip.audio_enabled = False
        return audio_clip

    def edit_text(
        self,
        clip_id: str,
        *,
        content: str | None = None,
        font_family: str | None = None,
        font_size: int | None = None,
        text_color: str | None = None,
        background_color: str | None = None,
        opacity: int | Fraction | None = None,
        alignment: str | None = None,
        position_x: int | Fraction | None = None,
        position_y: int | Fraction | None = None,
    ) -> None:
        clip = self.clips[clip_id]
        if clip.media_type != MediaType.TEXT:
            raise ValueError("Text styling can only be applied to text clips.")
        asset = self.media[clip.media_id]
        if content is not None:
            asset.text_content = content
        if font_family is not None:
            asset.font_family = font_family
        if font_size is not None:
            if font_size <= 0:
                raise ValueError("Text font size must be positive.")
            asset.font_size = font_size
        if text_color is not None:
            asset.text_color = text_color
        if background_color is not None:
            asset.background_color = background_color
        if opacity is not None:
            asset.text_opacity = exact_frame(opacity)
            if not 0 <= asset.text_opacity <= 1:
                raise ValueError("Text opacity must be between zero and one.")
        if alignment is not None:
            if alignment not in {"left", "center", "right"}:
                raise ValueError("Text alignment must be left, center, or right.")
            asset.text_alignment = alignment
        if position_x is not None:
            asset.position_x = exact_frame(position_x)
        if position_y is not None:
            asset.position_y = exact_frame(position_y)
        if not 0 <= asset.position_x <= 1 or not 0 <= asset.position_y <= 1:
            raise ValueError("Text position must be expressed between zero and one.")

    def trim_left(self, clip_id: str, new_timeline_start_frame: int | Fraction) -> None:
        clip = self.clips[clip_id]
        new_start = exact_frame(new_timeline_start_frame)
        if new_start < 0:
            raise ValueError("Left trim cannot move before the timeline start.")
        source_delta = (
            (new_start - clip.timeline_start_frame)
            * clip.playback_speed
            * clip.source_fps
            / clip.timeline_fps
        )
        source_start = clip.source_start_frame + source_delta
        if source_start < 0 or source_start >= clip.source_end_frame:
            raise ValueError("Left trim must remain inside the media source range.")
        clip.source_start_frame = source_start
        clip.timeline_start_frame = new_start

    def trim_right(self, clip_id: str, new_timeline_end_frame: int | Fraction) -> None:
        clip = self.clips[clip_id]
        new_end = exact_frame(new_timeline_end_frame)
        if new_end <= clip.timeline_start_frame:
            raise ValueError("Right trim must end after the clip's timeline start.")
        source_duration = (
            (new_end - clip.timeline_start_frame)
            * clip.playback_speed
            * clip.source_fps
            / clip.timeline_fps
        )
        source_end = clip.source_start_frame + source_duration
        asset = self.media[clip.media_id]
        if source_end > asset.duration_source_frames:
            raise ValueError("Right trim exceeds the media source range.")
        clip.source_end_frame = source_end

    def set_clip_timing(
        self,
        clip_id: str,
        timeline_start_frame: int | Fraction,
        timeline_end_frame: int | Fraction,
    ) -> None:
        clip = self.clips[clip_id]
        start = exact_frame(timeline_start_frame)
        end = exact_frame(timeline_end_frame)
        if start < 0 or end <= start:
            raise ValueError("Clip timing must have a non-negative start and positive duration.")
        source_offset = (
            (start - clip.timeline_start_frame)
            * clip.playback_speed
            * clip.source_fps
            / clip.timeline_fps
        )
        source_start = clip.source_start_frame + source_offset
        source_duration = (
            (end - start) * clip.playback_speed * clip.source_fps / clip.timeline_fps
        )
        source_end = source_start + source_duration
        asset = self.media[clip.media_id]
        if source_start < 0 or source_end > asset.duration_source_frames:
            raise ValueError("Clip timing exceeds the media source range.")
        clip.timeline_start_frame = start
        clip.source_start_frame = source_start
        clip.source_end_frame = source_end

    def split_clip(
        self, clip_id: str, playhead_frame: int | Fraction
    ) -> tuple[TimelineClip, TimelineClip]:
        clip = self.clips[clip_id]
        playhead = exact_frame(playhead_frame)
        if not clip.timeline_start_frame < playhead < clip.timeline_end_frame:
            raise ValueError("Playhead must be inside the clip to split it.")
        source_split = clip.source_start_frame + (
            (playhead - clip.timeline_start_frame)
            * clip.playback_speed
            * clip.source_fps
            / clip.timeline_fps
        )
        left = replace(
            clip,
            source_end_frame=source_split,
            transform=replace(clip.transform),
            chroma_key=clip.chroma_key.copy(),
            effects=deepcopy(clip.effects),
        )
        right = replace(
            clip,
            timeline_start_frame=playhead,
            source_start_frame=source_split,
            transform=replace(clip.transform),
            chroma_key=clip.chroma_key.copy(),
            effects=deepcopy(clip.effects),
            clip_id=new_id(),
        )
        del self.clips[clip_id]
        self.clips[left.clip_id] = left
        self.clips[right.clip_id] = right
        return left, right

    def remove_clip(self, clip_id: str) -> None:
        del self.clips[clip_id]

    def set_audio_noise_reduction(self, clip_id: str, amount: int | Fraction) -> None:
        value = exact_frame(amount)
        if value < 0 or value > 1:
            raise ValueError("Noise reduction must be between zero and one.")
        self.clips[clip_id].noise_reduction = value


def _serialize_dataclass(instance) -> dict:
    def encode(value):
        if isinstance(value, Fraction):
            return str(value)
        if isinstance(value, Enum):
            return value.value
        if hasattr(value, "__dataclass_fields__"):
            return _serialize_dataclass(value)
        if isinstance(value, list):
            return [encode(item) for item in value]
        if isinstance(value, dict):
            return {str(key): encode(item) for key, item in value.items()}
        return value

    return {item.name: encode(getattr(instance, item.name)) for item in fields(instance)}


def _known_fields(dataclass_type, payload) -> dict:
    if not isinstance(payload, dict):
        raise ValueError(f"Expected an object for {dataclass_type.__name__}.")
    accepted = {item.name for item in fields(dataclass_type)}
    return {key: value for key, value in payload.items() if key in accepted}