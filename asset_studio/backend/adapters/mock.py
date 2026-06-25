"""
MockAdapter — a fully deterministic, procedural sprite generator.

Why it exists: it lets the ENTIRE orchestration (specs -> identity-lock ->
8-direction -> equipment -> animation -> export) run and be unit-tested with
zero external credentials, and with 100% reproducibility. It also doubles as a
reference implementation of what a real adapter receives and must produce.

It is NOT a quality generator — per the design doc, quality is the human's job.
It demonstrates identity persistence (same character keeps identical palette &
proportions across every direction and frame, all derived from the locked
identity seed) and correct rig/layer/pose handling.
"""
from __future__ import annotations

import math
from typing import Dict, List, Tuple

import numpy as np
from PIL import Image, ImageDraw

from .base import GenRequest, GenResult, GenerationAdapter
from ..specs import hex_to_rgb, BACK_FACING, SIDE_FACING


def _shade(rgb: Tuple[int, int, int], f: float) -> Tuple[int, int, int]:
    return tuple(max(0, min(255, int(c * f))) for c in rgb)  # type: ignore


def _palette_for(identity: dict) -> Dict[str, Tuple[int, int, int]]:
    """Deterministic per-character colours derived from the locked identity seed.
    This is the visible proof of identity-lock: every call returns the same
    colours for the same character."""
    rng = np.random.default_rng(identity["seed"])
    dom = identity.get("dominant_colors") or []
    def pick(default):
        if dom:
            return hex_to_rgb(dom[int(rng.integers(0, len(dom)))])
        return default
    skin = (int(rng.integers(210, 245)), int(rng.integers(170, 205)), int(rng.integers(140, 175)))
    tunic = pick((int(rng.integers(60, 200)), int(rng.integers(60, 200)), int(rng.integers(60, 200))))
    hair = pick((int(rng.integers(30, 120)), int(rng.integers(20, 90)), int(rng.integers(20, 80))))
    return {"skin": skin, "tunic": tunic, "hair": hair}


class MockAdapter(GenerationAdapter):
    name = "mock"
    label = "Mock（テスト用・決定論的プレースホルダ／本番絵ではない）"
    deterministic = True
    needs_credentials = False
    async_human = False

    def generate(self, req: GenRequest) -> GenResult:
        cell = int(req.base["cell_size"])
        # supersample for smoother shapes, then downscale -> crisp, deterministic
        ss = 4
        S = cell * ss
        img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)

        pal = _palette_for(req.identity)
        outline = hex_to_rgb(req.base.get("outline", "#1b1b29"))
        rig = req.rig  # anchors for this direction (normalized)

        def P(nx, ny):  # normalized -> supersampled px
            return (nx * S, ny * S)

        # animation phase (deterministic from frame index)
        phase = 0.0 if req.frame_count <= 1 else req.frame / req.frame_count
        anim = req.anim
        bob = 0
        leg_swing = 0.0
        atk = 0.0
        tilt = 0.0
        alpha_mul = 1.0
        if anim == "IDLE":
            bob = -1 if req.frame % 2 else 0
        elif anim in ("WALK", "RUN"):
            leg_swing = math.sin(phase * 2 * math.pi) * (0.05 if anim == "WALK" else 0.09)
        elif anim == "ATTACK":
            atk = math.sin(phase * math.pi) * 0.10
        elif anim == "HIT":
            tilt = -0.06 if req.frame == 0 else 0.03
        elif anim == "DEATH":
            tilt = -0.5 * phase
            alpha_mul = 1.0 - 0.5 * phase

        back = req.direction in BACK_FACING
        side = req.direction in SIDE_FACING
        # horizontal facing sign for side poses
        face = 1 if req.direction in ("E", "SE", "NE") else (-1 if req.direction in ("W", "SW", "NW") else 0)

        head = rig["head_top"]
        waist = rig["waist"]
        foot = rig["foot"]
        hand = rig["hand"]
        cx = 0.5 + tilt * 0.3

        # ---- helper draws (each respects layer ordering via call order) ----
        def draw_cape():
            wx, wy = waist
            col = _shade(pal["tunic"], 0.6)
            pts = [P(cx - 0.14, wy), P(cx + 0.14, wy),
                   P(cx + 0.18, foot[1] - 0.02), P(cx - 0.18, foot[1] - 0.02)]
            d.polygon(pts, fill=col + (int(255 * alpha_mul),), outline=outline)

        def draw_body():
            wy = waist[1] + bob / S
            # legs with swing
            hipx = cx
            ll = leg_swing
            d.line([P(hipx - 0.06, wy), P(hipx - 0.06 + ll, foot[1])],
                   fill=outline, width=max(2, ss * 2))
            d.line([P(hipx + 0.06, wy), P(hipx + 0.06 - ll, foot[1])],
                   fill=outline, width=max(2, ss * 2))
            # torso
            d.rounded_rectangle([P(cx - 0.12, head[1] + 0.06), P(cx + 0.12, wy + 0.04)],
                                radius=ss * 3, fill=pal["tunic"] + (int(255 * alpha_mul),),
                                outline=outline)

        def draw_head():
            hx, hy = cx, head[1] + bob / S
            r = 0.11
            d.ellipse([P(hx - r, hy - r + 0.04), P(hx + r, hy + r + 0.04)],
                      fill=pal["skin"] + (int(255 * alpha_mul),), outline=outline)
            if not back:  # face only when not facing away
                ey = hy + 0.03
                if side:
                    d.ellipse([P(hx + face * 0.04 - 0.012, ey), P(hx + face * 0.04 + 0.012, ey + 0.024)],
                              fill=outline)
                else:
                    for sx in (-0.04, 0.04):
                        d.ellipse([P(hx + sx - 0.012, ey), P(hx + sx + 0.012, ey + 0.024)],
                                  fill=outline)

        def draw_hair():
            hx, hy = cx, head[1] + bob / S
            r = 0.125
            d.pieslice([P(hx - r, hy - r + 0.02), P(hx + r, hy + r + 0.02)],
                       start=180, end=360, fill=pal["hair"] + (int(255 * alpha_mul),),
                       outline=outline)

        def draw_helmet(color):
            hx, hy = cx, head[1] + bob / S
            r = 0.13
            d.pieslice([P(hx - r, hy - r), P(hx + r, hy + r)],
                       start=180, end=360, fill=color + (int(255 * alpha_mul),),
                       outline=outline)

        def draw_armor(color):
            wy = waist[1] + bob / S
            d.rounded_rectangle([P(cx - 0.13, head[1] + 0.08), P(cx + 0.13, wy)],
                                radius=ss * 2, fill=color + (int(220 * alpha_mul),),
                                outline=outline)

        def draw_weapon(cat, color):
            shape = cat.get("shape", "none")
            if shape == "none":
                return
            length = float(cat.get("len", 0.3)) + atk
            hx = hand[0] + float(cat.get("hand_dx", 0))
            hy = hand[1] + float(cat.get("hand_dy", 0)) + bob / S
            # direction of the weapon: up-forward in facing direction
            dirx = face if face != 0 else (0.0 if not back else 0.0)
            ang = -0.35 + atk * 1.5
            tipx = hx + (dirx if dirx != 0 else 0.2) * length * 0.6
            tipy = hy - length
            if shape == "blade":
                d.line([P(hx, hy), P(tipx, tipy)], fill=color, width=max(2, ss * 2))
                d.line([P(hx - 0.03, hy), P(hx + 0.03, hy)], fill=_shade(color, 0.6), width=max(2, ss))
            elif shape == "pole":
                d.line([P(hx, hy + 0.05), P(tipx, tipy - 0.04)], fill=_shade(color, 0.7), width=max(2, ss))
                d.polygon([P(tipx, tipy - 0.08), P(tipx - 0.03, tipy), P(tipx + 0.03, tipy)],
                          fill=color, outline=outline)
            elif shape == "bow":
                d.arc([P(hx - 0.04, hy - length), P(hx + 0.12, hy + 0.06)],
                      start=300, end=60, fill=color, width=max(2, ss))
            elif shape == "staff":
                d.line([P(hx, hy + 0.05), P(tipx, tipy)], fill=_shade(color, 0.7), width=max(2, ss))
                d.ellipse([P(tipx - 0.035, tipy - 0.035), P(tipx + 0.035, tipy + 0.035)],
                          fill=color, outline=outline)
            elif shape == "shield":
                d.ellipse([P(hx - 0.06, hy - 0.06), P(hx + 0.06, hy + 0.08)],
                          fill=color, outline=outline)

        # ---- resolve which slots are equipped + their colours ----
        equip_by_slot: Dict[str, dict] = {}
        for e in req.equipment:
            equip_by_slot[e["slot"]] = e

        def col_of(e, default):
            c = e.get("color")
            return hex_to_rgb(c) if c else default

        # ---- layer ordering (Step 2) ----
        order: List[str] = list(req.layers.get("base_order", ["body"]))
        behind = set(req.layers.get("behind_body", {}).get(req.direction, []))
        # ensure slots behind body are drawn before body
        ordered = [s for s in order if s in behind] + \
                  [s for s in order if s not in behind]

        for slot in ordered:
            if slot == "body":
                draw_body()
                draw_head()          # head/face ride on top of the torso
            elif slot == "weapon":
                if "weapon" in equip_by_slot or req.weapon_category.get("shape", "none") != "none":
                    e = equip_by_slot.get("weapon", {})
                    draw_weapon(req.weapon_category, col_of(e, (200, 200, 210)))
            elif slot == "cape":
                if "cape" in equip_by_slot:
                    draw_cape()
            elif slot == "armor":
                if "armor" in equip_by_slot:
                    draw_armor(col_of(equip_by_slot["armor"], (150, 150, 160)))
            elif slot == "hair":
                # hair is part of the base character; a helmet covers it instead
                if "helmet" not in equip_by_slot:
                    draw_hair()
            elif slot == "helmet":
                if "helmet" in equip_by_slot:
                    draw_helmet(col_of(equip_by_slot["helmet"], (120, 120, 140)))

        # downscale to cell (LANCZOS smooths the supersampled shapes, deterministic)
        out = img.resize((cell, cell), Image.LANCZOS)
        out.save(req.out_path)
        return GenResult(ok=True, out_path=req.out_path, status="pending",
                         note="mock deterministic frame")
