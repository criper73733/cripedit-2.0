from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
import re


@dataclass(frozen=True)
class ProjectPreset:
    name: str
    category: str
    width: int
    height: int

    @property
    def aspect_ratio(self) -> Fraction:
        return Fraction(self.width, self.height)


PROJECT_PRESETS = (
    ProjectPreset("YouTube 4K", "Landscape", 3840, 2160),
    ProjectPreset("YouTube Full HD", "Landscape", 1920, 1080),
    ProjectPreset("YouTube HD", "Landscape", 1280, 720),
    ProjectPreset("YouTube Shorts", "Portrait", 1080, 1920),
    ProjectPreset("TikTok", "Portrait", 1080, 1920),
    ProjectPreset("Instagram Reels", "Portrait", 1080, 1920),
    ProjectPreset("Instagram Story", "Portrait", 1080, 1920),
    ProjectPreset("Instagram Portrait", "Portrait", 1080, 1350),
    ProjectPreset("Instagram Square", "Square", 1080, 1080),
)
PRESETS_BY_NAME = {preset.name: preset for preset in PROJECT_PRESETS}
PRESET_CHOICES = tuple(preset.name for preset in PROJECT_PRESETS) + ("Custom",)
PRESETS_BY_CATEGORY = {
    category: tuple(preset.name for preset in PROJECT_PRESETS if preset.category == category)
    for category in ("Landscape", "Portrait", "Square")
}
PRESET_CATEGORIES = tuple(PRESETS_BY_CATEGORY) + ("Custom",)


def as_fraction(value: int | float | str | Fraction) -> Fraction:
    if isinstance(value, Fraction):
        return value
    return Fraction(str(value))


def dimensions_for_aspect(width: int, height: int, aspect_ratio: Fraction) -> tuple[int, int]:
    short_side = min(width, height)
    if aspect_ratio >= 1:
        return max(1, round(short_side * aspect_ratio)), short_side
    return short_side, max(1, round(short_side / aspect_ratio))


@dataclass
class ProjectSettings:
    project_name: str = "New Project"
    width: int = 1920
    height: int = 1080
    fps: Fraction = Fraction(30, 1)
    background_color: str = "#000000"
    audio_sample_rate: int = 48000
    aspect_ratio: Fraction | None = None
    preset_name: str = "YouTube Full HD"

    def __post_init__(self) -> None:
        self.fps = as_fraction(self.fps)
        if self.aspect_ratio is None:
            self.aspect_ratio = Fraction(self.width, self.height)
        else:
            self.aspect_ratio = as_fraction(self.aspect_ratio)
        if self.width <= 0 or self.height <= 0 or self.fps <= 0:
            raise ValueError("Project resolution and frame rate must be positive.")
        if self.aspect_ratio <= 0:
            raise ValueError("Project aspect ratio must be positive.")
        if self.audio_sample_rate not in {44100, 48000, 88200, 96000, 192000}:
            raise ValueError("Unsupported project audio sample rate.")
        self.background_color = validate_color(self.background_color)
        self.project_name = self.project_name.strip() or "Untitled Project"

    @property
    def resolution(self) -> str:
        return f"{self.width}×{self.height}"

    @property
    def aspect_ratio_label(self) -> str:
        aspect_ratio = self.aspect_ratio
        if aspect_ratio is None:
            aspect_ratio = Fraction(self.width, self.height)
        return f"{aspect_ratio.numerator}:{aspect_ratio.denominator}"

    def preview_size(self, max_width: int, max_height: int) -> tuple[int, int]:
        if max_width <= 0 or max_height <= 0:
            return 1, 1
        aspect_ratio = self.aspect_ratio
        if aspect_ratio is None:
            aspect_ratio = Fraction(self.width, self.height)
        scale = min(max_width / aspect_ratio.numerator, max_height / aspect_ratio.denominator)
        return (
            max(1, round(aspect_ratio.numerator * scale)),
            max(1, round(aspect_ratio.denominator * scale)),
        )


@dataclass
class ExportSettings:
    container: str = "mp4"
    video_codec: str = "H.264"
    video_bitrate: str = "12M"
    audio_codec: str = "AAC"
    audio_bitrate: str = "192k"

    def __post_init__(self) -> None:
        self.container = self.container.lower().lstrip(".")
        if self.container not in {"mp4", "mov"}:
            raise ValueError("Export container must be MP4 or MOV.")
        if self.video_codec not in {"H.264", "H.265"}:
            raise ValueError("Video codec must be H.264 or H.265.")
        if self.audio_codec not in {"AAC", "ALAC", "PCM S16LE"}:
            raise ValueError("Unsupported audio codec.")
        for value in (self.video_bitrate, self.audio_bitrate):
            if not re.fullmatch(r"\d+(?:\.\d+)?[kKmMgG]?", value.strip()):
                raise ValueError(f"Invalid bitrate: {value}")


def validate_color(color: str) -> str:
    value = color.strip()
    if len(value) != 7 or value[0] != "#" or any(character not in "0123456789abcdefABCDEF" for character in value[1:]):
        raise ValueError("Background color must be a #RRGGBB value.")
    return value.lower()


def settings_from_preset(
    preset_name: str,
    *,
    project_name: str = "New Project",
    fps: int | float | str | Fraction = 30,
    background_color: str = "#000000",
    audio_sample_rate: int = 48000,
    custom_width: int = 1920,
    custom_height: int = 1080,
    custom_aspect_width: int | None = None,
    custom_aspect_height: int | None = None,
) -> ProjectSettings:
    preset = PRESETS_BY_NAME.get(preset_name)
    if preset:
        width, height = preset.width, preset.height
        aspect_ratio = preset.aspect_ratio
    else:
        width, height = custom_width, custom_height
        aspect_ratio = Fraction(
            custom_aspect_width or custom_width,
            custom_aspect_height or custom_height,
        )
    return ProjectSettings(
        project_name=project_name,
        width=width,
        height=height,
        fps=as_fraction(fps),
        background_color=background_color,
        audio_sample_rate=audio_sample_rate,
        aspect_ratio=aspect_ratio,
        preset_name=preset_name,
    )