"""
Layout-guide rendering (hatch-pet idea: attach an invisible construction guide
so the model honours frame size, centering, anchor placement and safe padding).

We already hold the rig anchors deterministically, so the guide is free to make:
a single cell with faint anchor crosses + a ground line. It is passed to the
generator as a *layout-only* reference; the prompt tells the model never to draw
these marks into the output.
"""
from __future__ import annotations

import os
import tempfile
from typing import Dict, List

from PIL import Image, ImageDraw


def render_cell_guide(rig_dir: Dict[str, list], cell: int, scale: int = 8) -> str:
    """Render a guide image for one direction; return the temp file path."""
    S = cell * scale
    img = Image.new("RGBA", (S, S), (245, 245, 245, 255))
    d = ImageDraw.Draw(img)

    def P(nx, ny):
        return (nx * S, ny * S)

    guide = (120, 120, 200, 255)
    # safe-area frame (padding) — light, thin
    pad = 0.08
    d.rectangle([P(pad, pad), P(1 - pad, 1 - pad)], outline=(210, 210, 210, 255), width=max(1, scale // 4))
    # ground line at foot anchor y
    foot = rig_dir.get("foot", [0.5, 0.92])
    d.line([P(0.1, foot[1]), P(0.9, foot[1])], fill=guide, width=max(1, scale // 3))
    # vertical centre
    d.line([P(0.5, pad), P(0.5, 1 - pad)], fill=(220, 220, 235, 255), width=max(1, scale // 4))
    # anchor crosses
    for key in ("head_top", "hand", "waist", "foot"):
        if key in rig_dir:
            x, y = rig_dir[key]
            r = 0.02
            d.line([P(x - r, y), P(x + r, y)], fill=guide, width=max(1, scale // 3))
            d.line([P(x, y - r), P(x, y + r)], fill=guide, width=max(1, scale // 3))

    out = img.resize((cell * 4, cell * 4), Image.LANCZOS)  # readable but light
    fd, path = tempfile.mkstemp(prefix="guide_", suffix=".png")
    os.close(fd)
    out.save(path)
    return path
