"""Image <-> ComfyUI tensor helpers. numpy / PIL / torch are imported lazily so the package
imports (and most tests run) on machines without them. ComfyUI always ships all three.

ComfyUI IMAGE  = float32 [B, H, W, C] in 0..1, C=3 (RGB)
ComfyUI MASK   = float32 [B, H, W] (or [H, W]) in 0..1, 1.0 = region to repaint
"""
from __future__ import annotations

import base64
import io
from typing import Any, List, Optional, Sequence

MAX_SOURCE_SIDE = 3072  # Horde's MAX_SOURCE_IMAGE_PIXELS is 3072**2 (service_limits doc)


def _np():
    import numpy as np
    return np


def _pil():
    from PIL import Image
    return Image


def to_numpy(x: Any):
    """torch tensor | numpy array -> numpy array (no torch import needed for numpy input)."""
    np = _np()
    if hasattr(x, "detach"):  # torch tensor
        return x.detach().cpu().numpy()
    return np.asarray(x)


def image_batch_to_pil(image: Any) -> List[Any]:
    """[B,H,W,C] float 0..1 -> list of RGB PIL images."""
    np, Image = _np(), _pil()
    arr = to_numpy(image)
    if arr.ndim == 3:
        arr = arr[None]
    if arr.ndim != 4:
        raise ValueError(f"expected IMAGE tensor [B,H,W,C], got shape {arr.shape}")
    arr = np.clip(arr[..., :3] * 255.0 + 0.5, 0, 255).astype(np.uint8)
    return [Image.fromarray(a, "RGB") for a in arr]


def encode_source_image(image: Any, mask: Optional[Any] = None, *, index: int = 0,
                        mask_means_repaint: bool = True, mask_as_alpha: bool = True,
                        invert_alpha: bool = False):
    """Return (source_image_b64, source_mask_b64_or_None) as base64 WebP strings.

    Inpaint masks follow ComfyUI semantics (1 = repaint). AI Horde accepts the mask either embedded in the
    image alpha channel or as a separate webp (swagger text for source_mask). The alpha polarity Horde expects
    (transparent = repaint) is NOT documented in the swagger; it is exposed as 'invert_alpha' so it can be
    flipped after one live test.
    """
    np, Image = _np(), _pil()
    pils = image_batch_to_pil(image)
    pil = pils[min(index, len(pils) - 1)]
    if max(pil.size) > MAX_SOURCE_SIDE:
        pil.thumbnail((MAX_SOURCE_SIDE, MAX_SOURCE_SIDE), Image.LANCZOS)
    mask_b64 = None
    if mask is not None:
        m = to_numpy(mask).astype("float32")
        if m.ndim == 3:
            m = m[min(index, m.shape[0] - 1)]
        mimg = Image.fromarray(np.clip(m * 255.0 + 0.5, 0, 255).astype(np.uint8), "L")
        if mimg.size != pil.size:
            mimg = mimg.resize(pil.size, Image.BILINEAR)
        repaint = np.asarray(mimg).astype("float32") / 255.0 if mask_means_repaint else 1.0 - np.asarray(mimg) / 255.0
        if mask_as_alpha:
            alpha = (1.0 - repaint) if not invert_alpha else repaint  # transparent where repainting
            pil = pil.convert("RGBA")
            pil.putalpha(Image.fromarray(np.clip(alpha * 255.0 + 0.5, 0, 255).astype(np.uint8), "L"))
        else:
            mask_b64 = _webp_b64(Image.fromarray(np.clip(repaint * 255.0 + 0.5, 0, 255).astype(np.uint8), "L"))
    return _webp_b64(pil), mask_b64


def _webp_b64(pil) -> str:
    buf = io.BytesIO()
    lossless = pil.size[0] * pil.size[1] <= 1024 * 1024
    if lossless:
        pil.save(buf, format="WEBP", lossless=True)
    else:
        pil.save(buf, format="WEBP", quality=95)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def decode_images_to_array(blobs: Sequence[bytes]):
    """Raw image bytes (webp/png/...) -> numpy float32 [B,H,W,3]. Mismatched sizes are resized to the first."""
    np, Image = _np(), _pil()
    if not blobs:
        raise ValueError("no images to decode")
    pils = []
    for b in blobs:
        im = Image.open(io.BytesIO(b))
        im.load()
        if im.mode in ("RGBA", "LA") or "transparency" in im.info:
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im.convert("RGBA"), mask=im.convert("RGBA").split()[-1])
            im = bg
        pils.append(im.convert("RGB"))
    size = pils[0].size
    arrs = [np.asarray(p if p.size == size else p.resize(size, Image.LANCZOS), dtype=np.float32) / 255.0 for p in pils]
    return np.stack(arrs, axis=0).astype(np.float32)


def to_comfy_image(arr):
    """numpy [B,H,W,C] -> torch.float32 tensor when torch is installed (always true inside ComfyUI), else numpy."""
    try:
        import torch
    except ImportError:
        return arr
    return torch.from_numpy(arr)


def blank_image(width: int = 64, height: int = 64):
    return to_comfy_image(_np().zeros((1, height, width, 3), dtype=_np().float32))
