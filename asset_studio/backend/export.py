"""
Step 8 — engine export (the design doc's 出口).

Packs the *approved* frames into a spritesheet and emits:
  - sheet.png            : the packed atlas image
  - atlas.json           : frame rects + per-frame anchors (engine-agnostic)
  - sprite_frames.tres   : Godot 4 SpriteFrames resource (ready to drop in)

Only approved generations are used — this enforces the human-review gate at the
one place where it matters for shipping ("綺麗な画像はできたがエンジンに入らない"を防ぐ).
"""
from __future__ import annotations

import json
import os
from collections import defaultdict
from typing import Dict, List

from PIL import Image

from .db import DB
from .specs import ANIMATION_TEMPLATES, DIRECTIONS


def _gd_id(s: str) -> str:
    return "".join(c if c.isalnum() else "_" for c in s)


def export_character(db: DB, project: dict, character: dict,
                     equip_set_ids: List[int], data_root: str,
                     out_dir: str) -> dict:
    spec = project["spec"]
    cell = int(spec["base"]["cell_size"])
    os.makedirs(out_dir, exist_ok=True)

    equip_key = sorted(equip_set_ids)
    gens = [g for g in db.list_generations(project["id"], character["id"], "approved")
            if json.loads(g["equip_set_json"]) == equip_key]
    if not gens:
        return {"ok": False, "error": "承認済みフレームがありません（レビューで承認してください）"}

    # group: anim -> direction -> [frames sorted]
    grouped: Dict[str, Dict[str, List[dict]]] = defaultdict(lambda: defaultdict(list))
    for g in gens:
        grouped[g["anim"]][g["direction"]].append(g)
    for anim in grouped:
        for d in grouped[anim]:
            grouped[anim][d].sort(key=lambda x: x["frame"])

    # layout: one row per (anim, direction) pair
    rows: List[tuple] = []
    for anim in sorted(grouped):
        for d in DIRECTIONS:
            if d in grouped[anim]:
                rows.append((anim, d, grouped[anim][d]))
    max_cols = max(len(frames) for _, _, frames in rows)
    sheet_w = max_cols * cell
    sheet_h = len(rows) * cell
    sheet = Image.new("RGBA", (sheet_w, sheet_h), (0, 0, 0, 0))

    atlas_frames = []
    # anim_name -> list of {region, anchors} for tres
    tres_anims: Dict[str, dict] = {}

    rig = spec["rig"]
    for ri, (anim, d, frames) in enumerate(rows):
        anim_key = f"{anim}_{d}"
        regions = []
        for ci, g in enumerate(frames):
            x, y = ci * cell, ri * cell
            if g.get("output_path") and os.path.exists(g["output_path"]):
                fr_img = Image.open(g["output_path"]).convert("RGBA")
                if fr_img.size != (cell, cell):
                    fr_img = fr_img.resize((cell, cell), Image.NEAREST)
                sheet.alpha_composite(fr_img, (x, y))
            anchors = {k: [round(v[0] * cell, 1), round(v[1] * cell, 1)]
                       for k, v in rig[d].items()}
            atlas_frames.append({
                "anim": anim, "direction": d, "frame": g["frame"],
                "x": x, "y": y, "w": cell, "h": cell, "anchors": anchors,
            })
            regions.append((x, y))
        tres_anims[anim_key] = {
            "anim": anim, "direction": d, "regions": regions,
            "fps": ANIMATION_TEMPLATES.get(anim, {"fps": 6})["fps"],
            "loop": ANIMATION_TEMPLATES.get(anim, {"loop": True})["loop"],
        }

    sheet_path = os.path.join(out_dir, "sheet.png")
    sheet.save(sheet_path)

    atlas = {
        "project": project["name"],
        "character": character["name"],
        "cell_size": cell,
        "directions": DIRECTIONS,
        "sheet": "sheet.png",
        "frames": atlas_frames,
    }
    atlas_path = os.path.join(out_dir, "atlas.json")
    with open(atlas_path, "w", encoding="utf-8") as f:
        json.dump(atlas, f, ensure_ascii=False, indent=2)

    tres_path = os.path.join(out_dir, "sprite_frames.tres")
    _write_godot_tres(tres_path, "sheet.png", cell, tres_anims)

    return {"ok": True, "sheet": sheet_path, "atlas": atlas_path,
            "tres": tres_path, "rows": len(rows), "frames": len(atlas_frames)}


def _write_godot_tres(path: str, sheet_rel: str, cell: int,
                      tres_anims: Dict[str, dict]) -> None:
    """Emit a valid Godot 4 SpriteFrames resource."""
    sub_lines: List[str] = []
    sub_ids: Dict[tuple, str] = {}
    counter = 0
    # one AtlasTexture sub-resource per region
    for anim_key, info in tres_anims.items():
        for (x, y) in info["regions"]:
            key = (x, y)
            if key not in sub_ids:
                sid = f"AtlasTexture_{counter}"
                counter += 1
                sub_ids[key] = sid
                sub_lines.append(
                    f'[sub_resource type="AtlasTexture" id="{sid}"]\n'
                    f'atlas = ExtResource("1_sheet")\n'
                    f'region = Rect2({x}, {y}, {cell}, {cell})\n'
                )
    load_steps = len(sub_ids) + 2

    anim_entries = []
    for anim_key, info in tres_anims.items():
        frames_txt = ", ".join(
            '{\n"duration": 1.0,\n"texture": SubResource("%s")\n}' % sub_ids[(x, y)]
            for (x, y) in info["regions"]
        )
        loop = "true" if info["loop"] else "false"
        anim_entries.append(
            '{\n"frames": [%s],\n"loop": %s,\n"name": &"%s",\n"speed": %.1f\n}'
            % (frames_txt, loop, anim_key, float(info["fps"]))
        )

    out = []
    out.append(f'[gd_resource type="SpriteFrames" load_steps={load_steps} format=3]\n')
    out.append(f'[ext_resource type="Texture2D" path="res://{sheet_rel}" id="1_sheet"]\n')
    out.extend(sub_lines)
    out.append('[resource]\nanimations = [' + ", ".join(anim_entries) + ']\n')
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out))
