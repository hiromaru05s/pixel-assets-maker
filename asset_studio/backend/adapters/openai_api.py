"""
OpenAIAdapter — direct API generation path.

This is the "API叩く前提" branch. It builds a deterministic prompt from the
locked style + identity + pose specs and calls an image model, passing the
canonical reference for identity conditioning when available.

Kept dependency-light: the SDK is imported lazily so the rest of the system
runs without it. Requires OPENAI_API_KEY (or a custom base url) — when absent,
available() is False and the UI greys this backend out.
"""
from __future__ import annotations

import os
from typing import List

from .base import GenRequest, GenResult, GenerationAdapter


def build_prompt(req: GenRequest, has_guide: bool = False,
                 chroma_hex: str = "") -> str:
    """Deterministic prompt assembled from the specs (same input -> same text).

    Structure follows hatch-pet discipline: the single most important rule
    (SAME character) sits at both the head and the tail; an identity feature
    descriptor accompanies the reference; effects/decoration are constrained;
    and the layout guide is declared invisible."""
    from ..imaging import feature_descriptor

    style = req.style
    dirs = {
        "S": "facing the camera (south)", "SE": "facing down-right (south-east)",
        "E": "facing right (east), side view", "NE": "facing up-right (north-east)",
        "N": "facing away (north), back view", "NW": "facing up-left (north-west)",
        "W": "facing left (west), side view", "SW": "facing down-left (south-west)",
    }
    equip = ", ".join(f"{e['slot']}:{e['name']}" for e in req.equipment) or "no equipment"
    wc = req.weapon_category.get("name", "unarmed")
    anim = "" if req.anim in ("STATIC",) else \
        f", mid-{req.anim.lower()} pose, frame {req.frame + 1} of {req.frame_count}"
    bg = (f"Fill the entire background with solid flat {chroma_hex} (chroma key); "
          "no gradient, no other background colour.") if chroma_hex else \
         "Transparent background."

    parts = [
        # HEAD: the one rule that matters
        f"Generate ONE top-down 2D game sprite of the SAME character "
        f"'{req.character_name}' as the attached reference. Preserve identity exactly.",
        feature_descriptor(req.identity, req.character_name),
        f"Art style: {style.get('name','pixel')}, {style.get('shading','cel')} shading, limited palette.",
        f"Pose: character {dirs.get(req.direction, req.direction)}{anim}. "
        f"Holding {wc}; equipment: {equip}.",
        # what to draw / not draw
        "Every pixel must be either the character or the flat background. "
        "Do NOT add decorative effects, extra props, sparkles, particles, text, "
        "frames, drop shadows, or scenery that are not part of the character. "
        "Prioritise pose, expression and silhouette over decoration.",
        bg,
    ]
    if has_guide:
        parts.append(
            "A layout guide is attached as an additional image. Treat it as an "
            "INVISIBLE construction reference for frame size, centering, ground "
            "line and anchor placement only. The output must NOT contain any of "
            "the guide's lines, crosses, frame or colours.")
    # TAIL: repeat the critical rule
    parts.append(
        "CRITICAL: identical character to the reference; single centred character; "
        "no text; no guide marks in the output.")
    return " ".join(parts)


class OpenAIAdapter(GenerationAdapter):
    name = "openai"
    label = "② OpenAI 画像API（gpt-image・要APIキー）"
    deterministic = False
    needs_credentials = True
    async_human = False

    def __init__(self):
        # gpt-image-1 is broadly available; set OPENAI_IMAGE_MODEL=gpt-image-2 to upgrade
        self.model = os.environ.get("OPENAI_IMAGE_MODEL", "gpt-image-1")

    def available(self) -> bool:
        return bool(os.environ.get("OPENAI_API_KEY"))

    def generate(self, req: GenRequest) -> GenResult:
        if not self.available():
            return GenResult(ok=False, status="rejected",
                             note="OPENAI_API_KEY 未設定のため呼び出しを中止")
        has_canonical = bool(req.canonical_path and os.path.exists(req.canonical_path))
        # attach a layout guide (only usable on the edit path, which needs an image)
        guide_path = None
        if has_canonical:
            try:
                from ..guide import render_cell_guide
                guide_path = render_cell_guide(req.rig, int(req.base["cell_size"]))
            except Exception:
                guide_path = None
        prompt = build_prompt(req, has_guide=bool(guide_path))
        try:
            from openai import OpenAI  # lazy import
            import base64
            from io import BytesIO
            from PIL import Image
            from ..imaging import normalize_size

            client = OpenAI()
            size = os.environ.get("OPENAI_IMAGE_SIZE", "1024x1024")
            common = dict(model=self.model, prompt=prompt, size=size, n=1,
                          background="transparent", output_format="png")
            # use the canonical (正典) + guide as references for identity/layout
            if has_canonical:
                imgs = [open(req.canonical_path, "rb")]
                if guide_path:
                    imgs.append(open(guide_path, "rb"))
                try:
                    resp = client.images.edit(image=imgs, **common)
                finally:
                    for fh in imgs:
                        fh.close()
            else:
                resp = client.images.generate(**common)

            b64 = resp.data[0].b64_json
            raw = base64.b64decode(b64)
            img = Image.open(BytesIO(raw)).convert("RGBA")
            img = normalize_size(img, int(req.base["cell_size"]))
            os.makedirs(os.path.dirname(req.out_path), exist_ok=True)
            img.save(req.out_path)
            return GenResult(ok=True, out_path=req.out_path, status="pending",
                             note=f"openai({self.model}) generated",
                             extra={"prompt": prompt, "model": self.model})
        except Exception as e:  # pragma: no cover - needs network/key
            return GenResult(ok=False, status="rejected",
                             note=f"OpenAI 呼び出し失敗: {e}", extra={"prompt": prompt})
        finally:
            if guide_path and os.path.exists(guide_path):
                try:
                    os.remove(guide_path)
                except OSError:
                    pass
