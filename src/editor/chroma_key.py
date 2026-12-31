from __future__ import annotations

import numpy as np
from PIL import Image, ImageFilter

from .timeline_model import ChromaKeySettings


def apply_chroma_key(image: Image.Image, settings: ChromaKeySettings) -> Image.Image:
    rgba = image.convert("RGBA")
    if not settings.enabled:
        return rgba

    pixels = np.asarray(rgba, dtype=np.float32)
    rgb = pixels[..., :3] / 255.0
    key = np.array([int(settings.key_color[index:index + 2], 16) for index in (1, 3, 5)], dtype=np.float32) / 255.0

    pixel_y = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
    key_y = 0.299 * key[0] + 0.587 * key[1] + 0.114 * key[2]
    pixel_cb = (rgb[..., 2] - pixel_y) * 0.564
    pixel_cr = (rgb[..., 0] - pixel_y) * 0.713
    key_cb = (key[2] - key_y) * 0.564
    key_cr = (key[0] - key_y) * 0.713
    distance = np.sqrt((pixel_cb - key_cb) ** 2 + (pixel_cr - key_cr) ** 2)

    similarity = float(settings.similarity) * 0.42
    tolerance = float(settings.tolerance) * 0.7
    softness = float(settings.edge_softness) * 0.24 + 0.002
    low = similarity + tolerance
    high = low + softness
    alpha = np.clip((distance - low) / max(high - low, 1e-5), 0.0, 1.0)
    alpha = alpha * alpha * (3.0 - 2.0 * alpha)

    if settings.edge_cleanup > 0:
        radius = max(3, min( nine := 9, 3 + 2 * int(float(settings.edge_cleanup) * 3)))
        alpha_image = Image.fromarray(np.uint8(alpha * 255), mode="L")
        alpha_image = alpha_image.filter(ImageFilter.MinFilter(radius if radius % 2 else radius - 1))
        alpha = np.asarray(alpha_image, dtype=np.float32) / 255.0

    if settings.feather > 0:
        radius = max(0.1, min(rgba.width, rgba.height) * float(settings.feather) * 0.025)
        alpha_image = Image.fromarray(np.uint8(alpha * 255), mode="L")
        alpha_image = alpha_image.filter(ImageFilter.GaussianBlur(radius=radius))
        alpha = np.asarray(alpha_image, dtype=np.float32) / 255.0

    spill = float(settings.spill_suppression)
    if spill > 0:
        key_channel = int(np.argmax(key))
        other_channels = [index for index in range(3) if index != key_channel]
        base = np.maximum(rgb[..., other_channels[0]], rgb[..., other_channels[1]])
        excess = np.maximum(0.0, rgb[..., key_channel] - base)
        suppression = (1.0 - alpha) * spill
        rgb[..., key_channel] = np.maximum(0.0, rgb[..., key_channel] - excess * suppression)

    alpha *= float(settings.opacity)
    pixels[..., :3] = np.clip(rgb * 255.0, 0, 255)
    pixels[..., 3] = np.clip(alpha * 255.0, 0, 255)
    return Image.fromarray(np.uint8(pixels), mode="RGBA")


def make_checkerboard(width: int, height: int, tile: int = 16) -> Image.Image:
    y, x = np.indices((height, width))
    checker = ((x // tile + y // tile) % 2).astype(bool)
    pixels = np.empty((height, width, 3), dtype=np.uint8)
    pixels[checker] = (76, 82, 78)
    pixels[~checker] = (46, 51, 48)
    return Image.fromarray(pixels, mode="RGB")