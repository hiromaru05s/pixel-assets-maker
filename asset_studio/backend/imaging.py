"""
Deterministic image post-processing — the part the design doc assigns to the
machine ("機械が担うのは判定ではなく整形まで"). No quality judgement here, only
operations whose correctness is exactly defined: transparency, size normalize,
palette quantization, identity-descriptor extraction.
"""
from __future__ import annotations

import hashlib
from typing import List, Tuple

import numpy as np
from PIL import Image

from .specs import hex_to_rgb


def ensure_rgba(img: Image.Image) -> Image.Image:
    return img.convert("RGBA") if img.mode != "RGBA" else img


def make_color_transparent(img: Image.Image, bg_hex: str = "#00ff00",
                           tol: int = 24) -> Image.Image:
    """Knock out a flat background colour to alpha=0. Deterministic."""
    img = ensure_rgba(img)
    arr = np.array(img)
    r, g, b = hex_to_rgb(bg_hex)
    mask = (
        (np.abs(arr[:, :, 0].astype(int) - r) <= tol)
        & (np.abs(arr[:, :, 1].astype(int) - g) <= tol)
        & (np.abs(arr[:, :, 2].astype(int) - b) <= tol)
    )
    arr[mask, 3] = 0
    return Image.fromarray(arr, "RGBA")


def normalize_size(img: Image.Image, cell: int) -> Image.Image:
    """Centre the sprite onto a transparent cell x cell canvas (pad or scale)."""
    img = ensure_rgba(img)
    if img.size != (cell, cell):
        # scale to fit while preserving aspect, then centre-pad
        scale = min(cell / img.width, cell / img.height)
        new = (max(1, int(img.width * scale)), max(1, int(img.height * scale)))
        img = img.resize(new, Image.NEAREST)
    canvas = Image.new("RGBA", (cell, cell), (0, 0, 0, 0))
    off = ((cell - img.width) // 2, (cell - img.height) // 2)
    canvas.alpha_composite(img, off)
    return canvas


def quantize_to_palette(img: Image.Image, palette_hex: List[str]) -> Image.Image:
    """Snap every opaque pixel to the nearest palette colour (style lock)."""
    img = ensure_rgba(img)
    arr = np.array(img)
    rgb = arr[:, :, :3].astype(int)
    alpha = arr[:, :, 3]
    pal = np.array([hex_to_rgb(h) for h in palette_hex], dtype=int)  # (P,3)
    flat = rgb.reshape(-1, 3)
    # nearest palette index by squared distance
    d = ((flat[:, None, :] - pal[None, :, :]) ** 2).sum(axis=2)
    idx = d.argmin(axis=1)
    snapped = pal[idx].reshape(rgb.shape).astype(np.uint8)
    out = np.dstack([snapped, alpha]).astype(np.uint8)
    return Image.fromarray(out, "RGBA")


def identity_descriptor(img: Image.Image, name: str) -> dict:
    """
    Step 2.5 — derive a *stable* identity descriptor from the canonical image.
    This is the deterministic part of identity-lock: a fixed seed + palette
    summary that every downstream generation is conditioned on, guaranteeing
    the same character is reproduced. (The perceptual half is left to the human
    reviewer + the chosen generation adapter, per the design doc's QC stance.)
    """
    img = ensure_rgba(img)
    arr = np.array(img)
    opaque = arr[arr[:, :, 3] > 16][:, :3]
    if len(opaque) == 0:
        dominant = [[128, 128, 128]]
    else:
        # crude k=4 dominant colours via histogram on a 16-level grid
        q = (opaque // 64) * 64 + 32
        uniq, counts = np.unique(q.reshape(-1, 3), axis=0, return_counts=True)
        order = counts.argsort()[::-1][:4]
        dominant = uniq[order].tolist()
    # stable seed: hash of name + dominant palette → reproducible across runs
    h = hashlib.sha256(
        (name + "|" + str(dominant)).encode("utf-8")
    ).hexdigest()
    seed = int(h[:8], 16)
    return {
        "seed": seed,
        "dominant_colors": [["#%02x%02x%02x" % tuple(c) for c in dominant][i]
                            for i in range(len(dominant))],
        "source_hash": h[:16],
    }


# candidate chroma-key colours (avoid green which clashes with grass/skin tints)
_CHROMA_CANDIDATES = {
    "magenta": (255, 0, 255), "cyan": (0, 255, 255),
    "green": (0, 255, 0), "blue": (0, 0, 255),
}


def auto_chroma_key(identity: dict) -> str:
    """Pick the chroma colour farthest from the character's own palette, so the
    background knock-out never eats part of the character (hatch-pet idea:
    'cheek colour made the face transparent')."""
    body = []
    for h in identity.get("dominant_colors", []):
        try:
            body.append(hex_to_rgb(h))
        except Exception:
            pass
    if not body:
        return "#ff00ff"
    body_arr = np.array(body, dtype=int)
    best, best_d = "#ff00ff", -1.0
    for _name, c in _CHROMA_CANDIDATES.items():
        d = float(((body_arr - np.array(c)) ** 2).sum(axis=1).min())
        if d > best_d:
            best_d, best = d, "#%02x%02x%02x" % c
    return best


def feature_descriptor(identity: dict, name: str) -> str:
    """A short textual identity description sent alongside the reference image so
    the model doesn't drift (hatch-pet: reference-only → face drifts)."""
    cols = ", ".join(identity.get("dominant_colors", [])[:4]) or "its established palette"
    return (
        f"Character identity '{name}': keep the exact same head shape, face, "
        f"markings, body proportions, silhouette and outline weight as the "
        f"reference. Dominant palette: {cols}."
    )


def identity_from_name(name: str) -> dict:
    """Fallback identity when there is no canonical image yet (seed from name)."""
    h = hashlib.sha256(name.encode("utf-8")).hexdigest()
    seed = int(h[:8], 16)
    rng = np.random.default_rng(seed)
    cols = []
    for _ in range(4):
        cols.append("#%02x%02x%02x" % tuple(int(x) for x in rng.integers(40, 220, 3)))
    return {"seed": seed, "dominant_colors": cols, "source_hash": h[:16]}
