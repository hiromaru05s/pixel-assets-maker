"""
Pipeline — turns spec + manifest state into concrete generation requests and
records the results in the ledger. This is the orchestration layer: the actual
value of the system (binding generators to the game-specific format).
"""
from __future__ import annotations

import hashlib
import json
import os
from typing import Dict, List, Optional

from .adapters import GenRequest, get_adapter
from .db import DB
from .specs import DIRECTIONS, ANIMATION_TEMPLATES, MIRROR_MAP


def _equip_set_key(equipment_ids: List[int]) -> str:
    if not equipment_ids:
        return "none"
    return "-".join(f"e{i}" for i in sorted(equipment_ids))


def frame_seed(identity_seed: int, direction: str, anim: str, frame: int) -> int:
    h = hashlib.sha256(f"{identity_seed}|{direction}|{anim}|{frame}".encode()).hexdigest()
    return int(h[:8], 16)


def output_path(data_root: str, naming_pattern: str, char_id: int,
                equip_set: str, direction: str, anim: str, frame: int) -> str:
    rel = naming_pattern.format(char_id=char_id, equip_set=equip_set,
                                dir=direction, anim=anim, frame=frame)
    return os.path.join(data_root, rel)


def build_request(db: DB, project: dict, character: dict,
                  equipment_ids: List[int], direction: str,
                  weapon_category_id: str, anim: str, frame: int,
                  data_root: str) -> GenRequest:
    spec = project["spec"]
    base = spec["base"]
    rig_all = spec["rig"]
    wc = next((w for w in spec["weapon_categories"] if w["id"] == weapon_category_id),
              spec["weapon_categories"][0])
    equipment = [db.get_equipment(e) for e in equipment_ids]
    equipment = [e for e in equipment if e]
    anim_def = ANIMATION_TEMPLATES.get(anim, {"frames": 1})
    frame_count = anim_def["frames"] if anim != "STATIC" else 1
    equip_set = _equip_set_key(equipment_ids)
    out = output_path(data_root, base["naming_pattern"], character["id"],
                      equip_set, direction, anim, frame)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    identity = character["identity"]
    return GenRequest(
        project_id=project["id"],
        character_id=character["id"],
        character_name=character["name"],
        identity=identity,
        canonical_path=character.get("canonical_path"),
        style=spec["style"],
        base=base,
        rig=rig_all[direction],
        layers=spec["layers"],
        direction=direction,
        weapon_category=wc,
        equipment=equipment,
        anim=anim,
        frame=frame,
        frame_count=frame_count,
        seed=frame_seed(identity["seed"], direction, anim, frame),
        out_path=out,
    )


def run_one(db: DB, project: dict, character: dict, adapter_name: str,
            equipment_ids: List[int], direction: str, weapon_category_id: str,
            anim: str, frame: int, data_root: str,
            retry_of: Optional[int] = None) -> dict:
    req = build_request(db, project, character, equipment_ids, direction,
                        weapon_category_id, anim, frame, data_root)
    adapter = get_adapter(adapter_name)
    result = adapter.generate(req)
    step = "anim" if anim != "STATIC" else ("equipped" if equipment_ids else "base")
    gid = db.create_generation(
        project_id=project["id"],
        character_id=character["id"],
        step=step,
        direction=direction,
        anim=anim,
        frame=frame,
        equip_set_json=json.dumps(sorted(equipment_ids)),
        adapter=adapter_name,
        params_json=json.dumps({"seed": req.seed, "weapon_category": weapon_category_id,
                                "note": result.note, **result.extra}),
        output_path=result.out_path,
        status=result.status,
        retry_of=retry_of,
        note=result.note,
    )
    # return the raw row; callers (API) wrap it with _gen_dict for JSON shaping
    return db.get_generation(gid)


def run_mirror(db: DB, project: dict, character: dict, source_gen: dict,
               mirror_dir: str, data_root: str) -> dict:
    """Derive a left-facing frame by horizontally flipping its right-facing source.
    Recorded as a normal generation (adapter='mirror') so it still passes through
    the human review gate — mirroring can be wrong for asymmetric equipment."""
    from PIL import Image, ImageOps
    spec = project["spec"]
    base = spec["base"]
    equip_ids = json.loads(source_gen["equip_set_json"])
    equip_set = _equip_set_key(equip_ids)
    out = output_path(data_root, base["naming_pattern"], character["id"],
                      equip_set, mirror_dir, source_gen["anim"], source_gen["frame"])
    os.makedirs(os.path.dirname(out), exist_ok=True)

    src_path = source_gen.get("output_path")
    if not src_path or not os.path.exists(src_path):
        gid = db.create_generation(
            project_id=project["id"], character_id=character["id"],
            step=source_gen["step"], direction=mirror_dir, anim=source_gen["anim"],
            frame=source_gen["frame"], equip_set_json=source_gen["equip_set_json"],
            adapter="mirror",
            params_json=json.dumps({"mirrored_from": source_gen["id"],
                                    "source_dir": source_gen["direction"]}),
            output_path=None, status="rejected", retry_of=None,
            note="反転元が未生成のためスキップ")
        return db.get_generation(gid)

    ImageOps.mirror(Image.open(src_path).convert("RGBA")).save(out)
    gid = db.create_generation(
        project_id=project["id"], character_id=character["id"],
        step=source_gen["step"], direction=mirror_dir, anim=source_gen["anim"],
        frame=source_gen["frame"], equip_set_json=source_gen["equip_set_json"],
        adapter="mirror",
        params_json=json.dumps({"mirrored_from": source_gen["id"],
                                "source_dir": source_gen["direction"]}),
        output_path=out, status="pending", retry_of=None,
        note=f"{source_gen['direction']} を左右反転して生成")
    return db.get_generation(gid)


def run_directions(db: DB, project: dict, character: dict, adapter_name: str,
                   equipment_ids: List[int], weapon_category_id: str,
                   anim: str, data_root: str,
                   directions: Optional[List[str]] = None,
                   mirror: bool = True) -> List[dict]:
    """Generate every frame for every requested direction of one anim/equip set.
    With mirror=True, left-facing directions are flipped from their right-facing
    source instead of being generated (5 generations instead of 8)."""
    dirs = directions or DIRECTIONS
    anim_def = ANIMATION_TEMPLATES.get(anim, {"frames": 1})
    frames = anim_def["frames"] if anim != "STATIC" else 1

    # which directions must actually be generated by the model
    if mirror:
        sources: List[str] = []
        for d in dirs:
            src = MIRROR_MAP.get(d, d)
            if src not in sources:
                sources.append(src)
    else:
        sources = list(dirs)

    out: List[dict] = []
    index = {}  # (dir, frame) -> generation row
    for d in sources:
        for fr in range(frames):
            g = run_one(db, project, character, adapter_name, equipment_ids, d,
                        weapon_category_id, anim, fr, data_root)
            out.append(g)
            index[(d, fr)] = g

    if mirror:
        for d in dirs:
            if d in MIRROR_MAP:
                src = MIRROR_MAP[d]
                for fr in range(frames):
                    out.append(run_mirror(db, project, character,
                                          index[(src, fr)], d, data_root))
    return out
