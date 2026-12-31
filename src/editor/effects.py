from __future__ import annotations

from dataclasses import dataclass, field
import math
import random
from typing import Any, Iterable

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageOps


VIDEO_EFFECTS = (
    "Black & White", "Grayscale", "Sepia", "Vintage", "Cinematic", "Warm",
    "Cold", "Saturation", "Contrast", "Brightness", "Blur", "Gaussian Blur",
    "Sharpen", "Glow", "Vignette", "Film Grain", "Pixelate", "Mosaic",
    "Negative", "Duotone", "Posterize", "Threshold", "Edge Detection",
    "Emboss", "Mirror", "Chromatic Aberration", "Glitch", "VHS", "Scanlines",
    "Fisheye",
)
TEXT_EFFECTS = (
    "Fade In", "Fade Out", "Slide In", "Slide Out", "Zoom In", "Zoom Out",
    "Bounce", "Pop Up", "Typewriter", "Letter Animation", "Blur Reveal",
    "Mask Reveal", "Scale In", "Scale Out", "Slide Up", "Slide Down",
    "Spin", "Pulse", "Float", "Elastic Pop", "Blur In", "Blur Out",
    "Wipe Left", "Wipe Right", "Split Reveal", "Jitter", "Highlight",
    "Shadow", "Glow", "Neon", "Outline", "Stroke", "Gradient", "3D Text",
    "Emboss", "Bevel", "Reflection", "Blur", "Shake", "Rotate", "Wave",
    "Flicker", "Glitch", "RGB Split", "Tracking",
)
IMAGE_EFFECTS = (
    "Rounded Corners", "Border", "Shadow", "Glow", "Grayscale", "Sepia",
    "Blur", "Sharpen", "Pixelate", "Mirror", "Flip", "Rotate", "Vignette",
    "Duotone", "Opacity",
)
EFFECT_CATEGORIES = {
    "Video": ("Color", "Light", "Blur & Detail", "Texture", "Distortion"),
    "Text": ("Style", "Animation"),
    "Image": ("Frame", "Color", "Blur & Detail", "Transform"),
}
@dataclass
class EffectInstance:
    name: str
    intensity: float = 100.0
    enabled: bool = True
    parameters: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.name = str(self.name)[:80]
        try:
            value = float(self.intensity)
            self.intensity = min(100.0, max(0.0, value)) if math.isfinite(value) else 0.0
        except (TypeError, ValueError):
            self.intensity = 0.0
        self.enabled = bool(self.enabled)
        if not isinstance(self.parameters, dict):
            self.parameters = {}
        self.parameters = {
            str(key)[:64]: _safe_parameter(value)
            for key, value in self.parameters.items()
            if isinstance(key, str)
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "intensity": self.intensity,
            "enabled": self.enabled,
            "parameters": self.parameters.copy(),
        }

    @classmethod
    def from_dict(cls, value: Any) -> EffectInstance | None:
        if not isinstance(value, dict) or not isinstance(value.get("name"), str):
            return None
        return cls(
            name=value["name"],
            intensity=value.get("intensity", 100),
            enabled=value.get("enabled", True),
            parameters=value.get("parameters", {}),
        )


def _safe_parameter(value: Any, depth: int = 0) -> Any:
    if isinstance(value, (str, bool, int)) or value is None:
        return value if not isinstance(value, str) or len(value) <= 256 else value[:256]
    if isinstance(value, float) and math.isfinite(value):
        return value
    if depth < 3 and isinstance(value, (list, tuple)):
        return [_safe_parameter(item, depth + 1) for item in value[:32]]
    if depth < 3 and isinstance(value, dict):
        return {
            str(key)[:64]: _safe_parameter(item, depth + 1)
            for key, item in list(value.items())[:32]
            if isinstance(key, str)
        }
    return None


def category_for_effect(name: str, media_category: str) -> str:
    if media_category == "Video":
        if name in {"Warm", "Cold", "Brightness", "Cinematic"}:
            return "Light"
        if name in {"Blur", "Gaussian Blur", "Sharpen", "Glow", "Edge Detection", "Emboss"}:
            return "Blur & Detail"
        if name in {"Vignette", "Film Grain"}:
            return "Texture"
        if name in {"Pixelate", "Mosaic", "Mirror", "Chromatic Aberration", "Glitch", "VHS", "Scanlines", "Fisheye"}:
            return "Distortion"
        return "Color"
    if media_category == "Text":
        return "Animation" if name in TEXT_EFFECTS and name not in {
            "Shadow", "Glow", "Neon", "Outline", "Stroke", "Gradient", "3D Text",
            "Emboss", "Bevel", "Reflection", "Blur", "RGB Split",
        } else "Style"
    if media_category == "Image":
        if name in {"Rounded Corners", "Border", "Shadow", "Glow"}:
            return "Frame"
        if name in {"Blur", "Sharpen", "Pixelate"}:
            return "Blur & Detail"
        if name in {"Mirror", "Flip", "Rotate"}:
            return "Transform"
        return "Color"
    return "Other"


def effect_export_supported(name: str, media_category: str) -> bool:
    if media_category == "Text":
        return name in {
            "Shadow", "Glow", "Neon", "Outline", "Stroke", "3D Text",
            "Fade In", "Fade Out", "Slide In", "Slide Out", "Slide Up",
            "Slide Down", "Zoom In", "Zoom Out", "Scale In", "Scale Out",
            "Bounce", "Pop Up", "Blur In", "Blur Out", "Wipe Left",
            "Wipe Right", "Pulse", "Spin", "Rotate", "Shake",
        }
    return bool(ffmpeg_filters([EffectInstance(name)], category=media_category))


def apply_effects(
    image: Image.Image,
    effects: Iterable[EffectInstance],
    *,
    category: str,
    elapsed_seconds: float = 0.0,
    duration_seconds: float | None = None,
) -> Image.Image:
    result = image.convert("RGBA")
    for effect in effects:
        if not isinstance(effect, EffectInstance) or not effect.enabled or effect.intensity <= 0:
            continue
        allowed = {
            "Video": VIDEO_EFFECTS,
            "Text": TEXT_EFFECTS,
            "Image": IMAGE_EFFECTS,
        }.get(category, ())
        if effect.name not in allowed:
            continue
        try:
            result = _apply_one(result, effect, elapsed_seconds, duration_seconds)
        except (ArithmeticError, OSError, TypeError, ValueError, OverflowError):
            continue
    return result


def _apply_one(
    image: Image.Image,
    effect: EffectInstance,
    elapsed: float,
    duration_seconds: float | None,
) -> Image.Image:
    name = effect.name
    amount = effect.intensity / 100
    params = effect.parameters
    rgba = image.convert("RGBA")
    alpha = rgba.getchannel("A")
    rgb = rgba.convert("RGB")

    if name in {"Black & White", "Grayscale"}:
        altered = ImageOps.grayscale(rgb).convert("RGB")
    elif name == "Sepia":
        altered = ImageOps.colorize(ImageOps.grayscale(rgb), "#2c1b10", "#f4d9a2").convert("RGB")
    elif name == "Vintage":
        altered = ImageOps.colorize(ImageOps.autocontrast(ImageOps.grayscale(rgb)), "#38251b", "#e7c994").convert("RGB")
    elif name == "Cinematic":
        altered = ImageEnhance.Contrast(ImageEnhance.Color(rgb).enhance(1 - amount * 0.45)).enhance(1 + amount * 0.55)
    elif name in {"Warm", "Cold"}:
        overlay = Image.new("RGB", rgb.size, "#ff9b45" if name == "Warm" else "#438de0")
        altered = Image.blend(rgb, overlay, amount * 0.28)
    elif name == "Saturation":
        altered = ImageEnhance.Color(rgb).enhance(1 + amount)
    elif name == "Contrast":
        altered = ImageEnhance.Contrast(rgb).enhance(1 + amount)
    elif name == "Brightness":
        altered = Image.blend(rgb, Image.new("RGB", rgb.size, "white"), amount * 0.3)
    elif name in {"Blur", "Gaussian Blur"}:
        altered = rgb.filter(ImageFilter.GaussianBlur(max(0.1, amount * 12)))
    elif name == "Sharpen":
        altered = ImageEnhance.Sharpness(rgb).enhance(1 + amount * 4)
    elif name in {"Glow", "Neon"}:
        glow = rgb.filter(ImageFilter.GaussianBlur(max(1, amount * 18)))
        altered = Image.blend(rgb, ImageChops.add(rgb, glow), amount * 0.7)
    elif name == "Vignette":
        altered = _vignette(rgb, amount)
    elif name == "Film Grain":
        noise = Image.effect_noise(rgb.size, 32 + amount * 80).convert("RGB")
        altered = Image.blend(rgb, ImageChops.add(rgb, noise), amount * 0.32)
    elif name in {"Pixelate", "Mosaic"}:
        altered = _pixelate(rgb, amount)
    elif name == "Negative":
        altered = Image.blend(rgb, ImageOps.invert(rgb), amount)
    elif name == "Duotone":
        altered = Image.blend(rgb, ImageOps.colorize(ImageOps.grayscale(rgb), "#18213d", "#f5c46b").convert("RGB"), amount)
    elif name == "Posterize":
        altered = Image.blend(rgb, ImageOps.posterize(rgb, max(2, 8 - round(amount * 6))), amount)
    elif name == "Threshold":
        threshold = ImageOps.grayscale(rgb).point([255 if value > 128 else 0 for value in range(256)]).convert("RGB")
        altered = Image.blend(rgb, threshold, amount)
    elif name == "Edge Detection":
        altered = Image.blend(rgb, rgb.filter(ImageFilter.FIND_EDGES), amount)
    elif name in {"Emboss", "Bevel"}:
        altered = Image.blend(rgb, rgb.filter(ImageFilter.EMBOSS).convert("RGB"), amount)
    elif name == "Mirror":
        altered = Image.blend(rgb, ImageOps.mirror(rgb), amount)
    elif name == "Flip":
        altered = Image.blend(rgb, ImageOps.flip(rgb), amount)
    elif name in {"Chromatic Aberration", "RGB Split"}:
        altered = _rgb_split(rgb, amount)
    elif name in {"Glitch", "VHS"}:
        altered = _glitch(rgb, amount, int(params.get("seed", 7)))
    elif name == "Scanlines":
        altered = _scanlines(rgb, amount)
    elif name == "Fisheye":
        altered = _fisheye(rgb, amount)
    elif name == "Rounded Corners":
        mask = Image.new("L", rgb.size, 0)
        from PIL import ImageDraw
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, rgb.width - 1, rgb.height - 1), radius=max(1, round(min(rgb.size) * amount * 0.18)), fill=255)
        alpha = ImageChops.multiply(alpha, mask)
        altered = rgb
    elif name == "Border":
        from PIL import ImageDraw
        draw = ImageDraw.Draw(rgba)
        color = str(params.get("color", "#ffffff"))
        try:
            width = max(1, round(min(rgb.size) * amount * 0.04))
            draw.rectangle((0, 0, rgb.width - 1, rgb.height - 1), outline=color, width=width)
        except (ValueError, TypeError):
            pass
        altered, alpha = rgba.convert("RGB"), rgba.getchannel("A")
    elif name == "Shadow":
        shadow = Image.new("RGBA", rgba.size, (0, 0, 0, 0))
        shadow.putalpha(alpha.filter(ImageFilter.GaussianBlur(max(1, amount * 16))))
        shadow_rgb = Image.new("RGBA", rgba.size, (0, 0, 0, 0))
        shadow_rgb.alpha_composite(shadow, (max(1, round(amount * 10)), max(1, round(amount * 10))))
        shadow_rgb.alpha_composite(rgba)
        altered, alpha = shadow_rgb.convert("RGB"), shadow_rgb.getchannel("A")
    elif name == "Opacity":
        alpha = alpha.point([round(value * (1 - amount)) for value in range(256)])
        altered = rgb
    elif name == "Reflection":
        altered = Image.blend(rgb, ImageOps.flip(rgb), amount * 0.25)
    elif name == "Gradient":
        gradient = np.zeros((rgb.height, rgb.width, 3), dtype=np.uint8)
        top = np.array([255, 75, 180])
        bottom = np.array([70, 180, 255])
        for row in range(rgb.height):
            ratio = row / max(1, rgb.height - 1)
            gradient[row, :, :] = top * (1 - ratio) + bottom * ratio
        altered = Image.blend(rgb, Image.fromarray(gradient), amount)
    elif name == "3D Text":
        shadow = Image.new("RGBA", rgba.size, (0, 0, 0, 0))
        shadow.putalpha(alpha.filter(ImageFilter.GaussianBlur(max(1, amount * 10))))
        shadow = ImageChops.offset(shadow, max(1, round(amount * 5)), max(1, round(amount * 5)))
        shadow.alpha_composite(rgba)
        altered, alpha = shadow.convert("RGB"), shadow.getchannel("A")
    elif name in {"Outline", "Stroke"}:
        edge = alpha.filter(ImageFilter.MaxFilter(3 + 2 * round(amount * 3)))
        outline = Image.new("RGBA", rgba.size, (0, 0, 0, 0))
        outline.putalpha(edge)
        outline.alpha_composite(rgba)
        altered, alpha = outline.convert("RGB"), outline.getchannel("A")
    elif name == "Typewriter":
        fraction = min(1.0, max(0.0, elapsed / max(0.01, float(params.get("duration", 1.0)))))
        revealed = _reveal(rgba, fraction)
        alpha = revealed.getchannel("A")
        altered = revealed.convert("RGB")
    elif name in {
        "Fade In", "Fade Out", "Mask Reveal", "Blur Reveal", "Pop Up",
        "Zoom In", "Zoom Out", "Scale In", "Scale Out", "Bounce",
        "Elastic Pop", "Flicker", "Pulse", "Float", "Blur In", "Blur Out",
        "Wipe Left", "Wipe Right", "Split Reveal", "Jitter", "Highlight",
    }:
        effect_duration = _effect_duration(effect)
        phase = min(1.0, max(0.0, elapsed / effect_duration))
        if name == "Fade Out":
            phase = min(1.0, max(0.0, ((duration_seconds or effect_duration) - elapsed) / effect_duration))
        alpha = alpha.point([round(value * phase) for value in range(256)])
        if name in {"Mask Reveal", "Pop Up", "Wipe Left", "Wipe Right", "Split Reveal"}:
            rgba = _reveal(rgba, phase)
            alpha = rgba.getchannel("A")
            if name == "Wipe Right":
                rgba = _reveal(rgba, phase, direction="right")
                alpha = rgba.getchannel("A")
            elif name == "Split Reveal":
                rgba = _split_reveal(rgba, phase)
                alpha = rgba.getchannel("A")
        elif name == "Blur Reveal":
            rgba = rgba.filter(ImageFilter.GaussianBlur((1 - phase) * 12))
        elif name in {"Blur In", "Blur Out"}:
            blur_phase = 1 - phase if name == "Blur In" else phase
            rgba = rgba.filter(ImageFilter.GaussianBlur(blur_phase * amount * 12))
        elif name in {"Zoom In", "Scale In"}:
            rgba = _zoom(rgba, 1 + phase * amount * 0.5)
        elif name in {"Zoom Out", "Scale Out"}:
            rgba = _zoom(rgba, 1 + (1 - phase) * amount * 0.5)
        elif name == "Bounce":
            rgba = ImageChops.offset(rgba, 0, round(math.sin(elapsed * 8) * amount * rgba.height * 0.06))
        elif name == "Elastic Pop":
            elastic = 1 + math.sin(min(1.0, elapsed / effect_duration) * math.pi * 2) * amount * 0.12
            rgba = _zoom(rgba, elastic)
        elif name == "Float":
            rgba = ImageChops.offset(rgba, 0, round(math.sin(elapsed * 3) * amount * 10))
        elif name == "Jitter":
            seed_offset = round(math.sin(elapsed * 35) * amount * 6)
            rgba = ImageChops.offset(rgba, seed_offset, 0)
        elif name == "Pulse":
            pulse = 0.92 + 0.08 * (math.sin(elapsed * 7) + 1) * amount
            rgba = _zoom(rgba, pulse)
        elif name == "Highlight":
            highlight = ImageEnhance.Brightness(rgba.convert("RGB")).enhance(1 + amount * 0.45)
            rgba = highlight.convert("RGBA")
        elif name == "Flicker":
            flicker = 0.55 + 0.45 * abs(math.sin(elapsed * 18))
            alpha = alpha.point([round(value * flicker) for value in range(256)])
        altered = rgba.convert("RGB")
    elif name in {
        "Slide In", "Slide Out", "Slide Up", "Slide Down", "Shake",
        "Rotate", "Spin", "Wave", "Glitch", "Letter Animation",
    }:
        phase = min(1.0, max(0.0, elapsed / max(0.01, float(params.get("duration", 1.0)))))
        if name == "Rotate":
            rgba = rgba.rotate((elapsed * 90 * amount) % 360, resample=Image.Resampling.BICUBIC)
        elif name == "Spin":
            rgba = rgba.rotate((elapsed * 180 * amount) % 360, resample=Image.Resampling.BICUBIC)
        elif name == "Shake":
            rgba = ImageChops.offset(rgba, round(math.sin(elapsed * 24) * amount * 12), 0)
        elif name in {"Slide In", "Slide Out"}:
            shift = round((1 - phase if name == "Slide In" else phase) * rgba.width * amount)
            rgba = ImageChops.offset(rgba, shift if name == "Slide In" else -shift, 0)
        elif name in {"Slide Up", "Slide Down"}:
            shift = round((1 - phase if name == "Slide Up" else phase) * rgba.height * amount)
            rgba = ImageChops.offset(rgba, 0, -shift if name == "Slide Up" else shift)
        elif name == "Wave":
            rgba = _wave(rgba, amount, elapsed)
        elif name == "Letter Animation":
            rgba = _reveal(rgba, phase)
            alpha = rgba.getchannel("A")
        altered = rgba.convert("RGB")
    elif name == "Tracking":
        rgba = _zoom(rgba, 1 + amount * 0.25, horizontal_only=True)
        altered = rgba.convert("RGB")
    else:
        return image

    result = altered.convert("RGBA")
    result.putalpha(alpha)
    return result


def _effect_duration(effect: EffectInstance) -> float:
    try:
        duration = float(effect.parameters.get("duration", 1.0))
    except (TypeError, ValueError):
        duration = 1.0
    return min(60.0, max(0.01, duration)) if math.isfinite(duration) else 1.0


def _zoom(image: Image.Image, factor: float, horizontal_only: bool = False) -> Image.Image:
    width, height = image.size
    crop_width = max(1, round(width / factor))
    crop_height = height if horizontal_only else max(1, round(height / factor))
    left = (width - crop_width) // 2
    top = (height - crop_height) // 2
    cropped = image.crop((left, top, left + crop_width, top + crop_height))
    return cropped.resize((width, height), Image.Resampling.BICUBIC)


def _wave(image: Image.Image, amount: float, elapsed: float) -> Image.Image:
    array = np.asarray(image).copy()
    amplitude = max(1, round(array.shape[1] * amount * 0.015))
    for row in range(array.shape[0]):
        offset = round(math.sin(row * 0.12 + elapsed * 8) * amplitude)
        array[row] = np.roll(array[row], offset, axis=0)
    return Image.fromarray(array)


def _vignette(image: Image.Image, amount: float) -> Image.Image:
    width, height = image.size
    yy, xx = np.mgrid[0:height, 0:width]
    distance = np.sqrt(((xx - width / 2) / max(1, width / 2)) ** 2 + ((yy - height / 2) / max(1, height / 2)) ** 2)
    mask = np.clip(1 - np.maximum(0, distance - 0.2) * amount * 0.9, 0.15, 1)
    rgb = np.asarray(image).astype(np.float32) * mask[..., None]
    return Image.fromarray(np.clip(rgb, 0, 255).astype(np.uint8))


def _pixelate(image: Image.Image, amount: float) -> Image.Image:
    width, height = image.size
    scale = max(1, round(1 + amount * min(width, height) / 24))
    small = image.resize((max(1, width // scale), max(1, height // scale)), Image.Resampling.BILINEAR)
    return small.resize(image.size, Image.Resampling.NEAREST)


def _rgb_split(image: Image.Image, amount: float) -> Image.Image:
    shift = max(1, round(amount * 12))
    red, green, blue = image.split()
    return Image.merge("RGB", (ImageChops.offset(red, shift, 0), green, ImageChops.offset(blue, -shift, 0)))


def _glitch(image: Image.Image, amount: float, seed: int) -> Image.Image:
    array = np.asarray(image).copy()
    rng = random.Random(seed)
    rows = max(1, round(array.shape[0] * amount * 0.05))
    for _ in range(rows):
        y = rng.randrange(array.shape[0])
        shift = rng.randint(-max(1, round(array.shape[1] * amount * 0.1)), max(1, round(array.shape[1] * amount * 0.1)))
        array[y] = np.roll(array[y], shift, axis=0)
    return Image.fromarray(array)


def _scanlines(image: Image.Image, amount: float) -> Image.Image:
    array = np.asarray(image).astype(np.float32).copy()
    array[::2] *= 1 - amount * 0.45
    return Image.fromarray(np.clip(array, 0, 255).astype(np.uint8))


def _fisheye(image: Image.Image, amount: float) -> Image.Image:
    width, height = image.size
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    cx, cy = (width - 1) / 2, (height - 1) / 2
    nx, ny = (xx - cx) / max(1, cx), (yy - cy) / max(1, cy)
    radius = np.sqrt(nx * nx + ny * ny)
    factor = 1 + amount * radius * radius * 0.25
    sx = np.clip(cx + nx * factor * cx, 0, width - 1).astype(np.float32)
    sy = np.clip(cy + ny * factor * cy, 0, height - 1).astype(np.float32)
    source = np.asarray(image)
    x0, y0 = sx.astype(int), sy.astype(int)
    return Image.fromarray(source[y0, x0])


def _reveal(image: Image.Image, fraction: float, direction: str = "left") -> Image.Image:
    if fraction >= 1:
        return image
    mask = Image.new("L", image.size, 0)
    from PIL import ImageDraw
    draw = ImageDraw.Draw(mask)
    if direction == "right":
        draw.rectangle((image.width - round(image.width * fraction), 0, image.width, image.height), fill=255)
    else:
        draw.rectangle((0, 0, round(image.width * fraction), image.height), fill=255)
    result = image.copy()
    result.putalpha(ImageChops.multiply(image.getchannel("A"), mask))
    return result


def _split_reveal(image: Image.Image, fraction: float) -> Image.Image:
    if fraction >= 1:
        return image
    mask = Image.new("L", image.size, 0)
    draw = ImageDraw.Draw(mask)
    center = image.width / 2
    spread = round(center * fraction)
    draw.rectangle((center - spread, 0, center + spread, image.height), fill=255)
    result = image.copy()
    result.putalpha(ImageChops.multiply(image.getchannel("A"), mask))
    return result


def ffmpeg_filters(effects: Iterable[EffectInstance], *, category: str = "Video") -> list[str]:
    filters: list[str] = []
    allowed = {
        "Video": VIDEO_EFFECTS,
        "Text": TEXT_EFFECTS,
        "Image": IMAGE_EFFECTS,
    }.get(category, ())
    for effect in effects:
        if not isinstance(effect, EffectInstance) or not effect.enabled or effect.intensity <= 0:
            continue
        if effect.name not in allowed:
            continue
        amount = effect.intensity / 100
        name = effect.name
        if name in {"Black & White", "Grayscale"}:
            filters.append(f"hue=s={1 - amount:.4g}")
        elif name == "Sepia":
            filters.append(
                "colorchannelmixer="
                f"rr={1-amount*0.607:.4g}:rg={amount*0.769:.4g}:rb={amount*0.189:.4g}:"
                f"gr={amount*0.349:.4g}:gg={1-amount*0.314:.4g}:gb={amount*0.168:.4g}:"
                f"br={amount*0.272:.4g}:bg={amount*0.534:.4g}:bb={1-amount*0.869:.4g}"
            )
        elif name == "Saturation":
            filters.append(f"hue=s={1 + amount:.4g}")
        elif name == "Contrast":
            filters.append(f"eq=contrast={1 + amount:.4g}")
        elif name == "Brightness":
            filters.append(f"eq=brightness={amount * 0.3:.4g}")
        elif name in {"Warm", "Cold"}:
            multiplier = amount * 0.28
            red, blue = (1 + multiplier, 1 - multiplier) if name == "Warm" else (1 - multiplier, 1 + multiplier)
            filters.append(f"colorbalance=rs={red-1:.4g}:bs={blue-1:.4g}")
        elif name == "Cinematic":
            filters.append(f"eq=saturation={1-amount*0.45:.4g}:contrast={1+amount*0.55:.4g}")
        elif name in {"Blur", "Gaussian Blur"}:
            filters.append(f"gblur=sigma={max(0.1, amount * 12):.4g}")
        elif name == "Sharpen":
            filters.append(f"unsharp=5:5:{amount * 3:.4g}:5:5:0")
        elif name == "Negative":
            filters.append("negate=negate_alpha=0")
        elif name == "Mirror":
            filters.append("hflip")
        elif name == "Vignette":
            filters.append(f"vignette=angle={amount * 0.8:.4g}")
        elif name == "Film Grain":
            filters.append(f"noise=alls={round(20+amount*60)}:allf=t")
        elif name in {"Pixelate", "Mosaic"}:
            filters.append(f"scale=iw*{max(0.02, 1 - amount * 0.9):.4g}:ih*{max(0.02, 1 - amount * 0.9):.4g}:flags=neighbor,scale=iw*{1 / max(0.02, 1 - amount * 0.9):.4g}:ih*{1 / max(0.02, 1 - amount * 0.9):.4g}:flags=neighbor")
        elif name == "Scanlines":
            filters.append(f"drawgrid=w=iw:h=2:t=1:c=black@{amount * 0.35:.4g}")
        elif name == "Edge Detection":
            filters.append(f"edgedetect=mode=colormix:high={0.1+amount*0.4:.4g}")
        elif name == "Opacity":
            filters.append(f"colorchannelmixer=aa={1-amount:.4g}")
        elif name == "Flip":
            filters.append("vflip")
        elif name == "Posterize":
            levels = max(2, 8 - round(amount * 6))
            filters.append(f"lutrgb=r='floor(val/{256 / levels:.4g})*{256 / levels:.4g}':g='floor(val/{256 / levels:.4g})*{256 / levels:.4g}':b='floor(val/{256 / levels:.4g})*{256 / levels:.4g}'")
    return filters
