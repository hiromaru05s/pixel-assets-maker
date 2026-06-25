"""
FastAPI app — local web UI backend for the asset orchestration system.

Run:  uvicorn backend.app:app --reload   (from the asset_studio/ dir)
Then open http://127.0.0.1:8000
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, HTTPException, UploadFile, File, Form
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import pipeline
from .adapters import list_adapters
from .db import DB
from .export import export_character
from .imaging import identity_descriptor, identity_from_name
from .specs import default_project_spec, DIRECTIONS, ANIMATION_TEMPLATES

# --- paths ------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent.parent          # asset_studio/
DATA = Path(os.environ.get("ASSET_STUDIO_DATA", ROOT / "data"))
ASSETS = DATA / "assets"
REFS = DATA / "refs"
EXPORTS = DATA / "exports"
FRONTEND = ROOT / "frontend"
for p in (DATA, ASSETS, REFS, EXPORTS):
    p.mkdir(parents=True, exist_ok=True)

db = DB(DATA / "manifest.sqlite")
app = FastAPI(title="Asset Studio", version="0.1.0")


def file_url(abs_path: Optional[str]) -> Optional[str]:
    if not abs_path:
        return None
    try:
        rel = os.path.relpath(abs_path, DATA)
    except ValueError:
        return None
    return "/files/" + rel.replace(os.sep, "/")


# --- helpers ----------------------------------------------------------------
def _project_or_404(pid: int) -> dict:
    p = db.get_project(pid)
    if not p:
        raise HTTPException(404, "project not found")
    return p


def _char_or_404(cid: int) -> dict:
    c = db.get_character(cid)
    if not c:
        raise HTTPException(404, "character not found")
    return c


def _gen_dict(g: dict) -> dict:
    g = dict(g)
    g["params"] = json.loads(g.pop("params_json")) if "params_json" in g else {}
    g["equip_set"] = json.loads(g.pop("equip_set_json")) if "equip_set_json" in g else []
    g["url"] = file_url(g.get("output_path"))
    return g


# --- meta -------------------------------------------------------------------
@app.get("/api/adapters")
def get_adapters():
    return list_adapters()


@app.get("/api/defaults")
def get_defaults():
    return {
        "spec": default_project_spec("example"),
        "directions": DIRECTIONS,
        "animations": ANIMATION_TEMPLATES,
    }


# --- projects ---------------------------------------------------------------
class ProjectIn(BaseModel):
    name: str


@app.post("/api/projects")
def create_project(body: ProjectIn):
    spec = default_project_spec(body.name)
    pid = db.create_project(body.name, spec)
    return db.get_project(pid)


@app.get("/api/projects")
def list_projects():
    return db.list_projects()


@app.get("/api/projects/{pid}")
def get_project(pid: int):
    return _project_or_404(pid)


class SpecIn(BaseModel):
    spec: dict


@app.put("/api/projects/{pid}/spec")
def update_spec(pid: int, body: SpecIn):
    _project_or_404(pid)
    db.update_project_spec(pid, body.spec)
    return db.get_project(pid)


@app.get("/api/projects/{pid}/manifest")
def get_manifest(pid: int):
    p = _project_or_404(pid)
    chars = db.list_characters(pid)
    return {
        "project": p,
        "characters": chars,
        "equipment": db.list_equipment(pid),
        "generations": [_gen_dict(g) for g in db.list_generations(pid)],
    }


# --- characters -------------------------------------------------------------
class CharIn(BaseModel):
    name: str


@app.post("/api/projects/{pid}/characters")
def create_character(pid: int, body: CharIn):
    _project_or_404(pid)
    identity = identity_from_name(body.name)
    cid = db.create_character(pid, body.name, identity)
    return db.get_character(cid)


@app.get("/api/projects/{pid}/characters")
def list_characters(pid: int):
    _project_or_404(pid)
    out = []
    for c in db.list_characters(pid):
        c["canonical_url"] = file_url(c.get("canonical_path"))
        out.append(c)
    return out


@app.post("/api/characters/{cid}/canonical")
async def set_canonical(cid: int, file: UploadFile = File(...)):
    """Step 2.5 — lock identity from an uploaded canonical (正典) image."""
    from PIL import Image
    c = _char_or_404(cid)
    dest = REFS / f"char_{cid}_canonical.png"
    with open(dest, "wb") as f:
        shutil.copyfileobj(file.file, f)
    img = Image.open(dest).convert("RGBA")
    img.save(dest)  # normalize to PNG/RGBA
    identity = identity_descriptor(img, c["name"])
    db.set_canonical(cid, str(dest), identity)
    out = db.get_character(cid)
    out["canonical_url"] = file_url(out.get("canonical_path"))
    return out


# --- equipment --------------------------------------------------------------
class EquipIn(BaseModel):
    slot: str
    name: str
    category: Optional[str] = None
    color: Optional[str] = None


@app.post("/api/projects/{pid}/equipment")
def create_equipment(pid: int, body: EquipIn):
    _project_or_404(pid)
    eid = db.create_equipment(pid, body.slot, body.name, body.category, body.color)
    return db.get_equipment(eid)


@app.get("/api/projects/{pid}/equipment")
def list_equipment(pid: int):
    _project_or_404(pid)
    return db.list_equipment(pid)


# --- generation -------------------------------------------------------------
class GenerateIn(BaseModel):
    character_id: int
    adapter: str = "mock"
    equipment_ids: List[int] = []
    weapon_category: str = "unarmed"
    anim: str = "STATIC"
    directions: Optional[List[str]] = None
    mirror: bool = True


@app.post("/api/projects/{pid}/generate")
def generate(pid: int, body: GenerateIn):
    p = _project_or_404(pid)
    c = _char_or_404(body.character_id)
    data_root = str(ASSETS / f"project_{pid}")
    gens = pipeline.run_directions(
        db, p, c, body.adapter, body.equipment_ids, body.weapon_category,
        body.anim, data_root, body.directions, body.mirror,
    )
    return [_gen_dict(g) for g in gens]


@app.get("/api/projects/{pid}/contact_sheet")
def contact_sheet(pid: int, character_id: int):
    """Pack all non-rejected frames into one image for an identity eyeball-check
    (hatch-pet: visually inspect the contact sheet before accepting)."""
    from PIL import Image
    from .specs import DIRECTIONS as DIRS
    p = _project_or_404(pid)
    c = _char_or_404(character_id)
    cell = int(p["spec"]["base"]["cell_size"])
    gens = [g for g in db.list_generations(pid, character_id)
            if g["status"] != "rejected" and g.get("output_path")
            and os.path.exists(g["output_path"])]
    if not gens:
        raise HTTPException(400, "表示できるフレームがありません")
    # rows = (anim, equip_set), cols = direction order
    from collections import defaultdict
    rows = defaultdict(dict)
    for g in gens:
        key = (g["anim"], g["equip_set_json"])
        rows[key][g["direction"]] = g
    keys = sorted(rows.keys())
    W = len(DIRS) * cell
    H = len(keys) * cell
    sheet = Image.new("RGBA", (W, H), (28, 28, 40, 255))
    for ri, key in enumerate(keys):
        for ci, d in enumerate(DIRS):
            g = rows[key].get(d)
            if g:
                im = Image.open(g["output_path"]).convert("RGBA")
                if im.size != (cell, cell):
                    im = im.resize((cell, cell), Image.NEAREST)
                sheet.alpha_composite(im, (ci * cell, ri * cell))
    out_dir = EXPORTS / f"project_{pid}" / f"char_{character_id}"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / "contact_sheet.png"
    sheet.save(out)
    return {"url": file_url(str(out)), "rows": len(keys),
            "directions": DIRS, "cell": cell}


@app.get("/api/projects/{pid}/generations")
def list_generations(pid: int, character_id: Optional[int] = None,
                     status: Optional[str] = None):
    _project_or_404(pid)
    return [_gen_dict(g) for g in db.list_generations(pid, character_id, status)]


class ReviewIn(BaseModel):
    decision: str   # approved | rejected
    note: Optional[str] = None


@app.post("/api/generations/{gid}/review")
def review(gid: int, body: ReviewIn):
    g = db.get_generation(gid)
    if not g:
        raise HTTPException(404, "generation not found")
    if body.decision not in ("approved", "rejected"):
        raise HTTPException(400, "decision must be approved|rejected")
    db.update_generation(gid, status=body.decision, note=body.note or g.get("note"))
    return _gen_dict(db.get_generation(gid))


@app.post("/api/generations/{gid}/retry")
def retry(gid: int):
    g = db.get_generation(gid)
    if not g:
        raise HTTPException(404, "generation not found")
    p = _project_or_404(g["project_id"])
    c = _char_or_404(g["character_id"])
    data_root = str(ASSETS / f"project_{g['project_id']}")
    params = json.loads(g["params_json"])
    new = pipeline.run_one(
        db, p, c, g["adapter"], json.loads(g["equip_set_json"]),
        g["direction"], params.get("weapon_category", "unarmed"),
        g["anim"], g["frame"], data_root, retry_of=gid,
    )
    # mark the superseded one rejected so it leaves the review queue
    db.update_generation(gid, status="rejected", note="superseded by retry")
    return _gen_dict(new)


@app.post("/api/generations/{gid}/upload")
async def upload_generation(gid: int, file: UploadFile = File(...)):
    """Manual hand-off: import the human-made image for an awaiting_upload gen."""
    from PIL import Image
    from .imaging import normalize_size
    g = db.get_generation(gid)
    if not g:
        raise HTTPException(404, "generation not found")
    p = _project_or_404(g["project_id"])
    cell = int(p["spec"]["base"]["cell_size"])
    data_root = ASSETS / f"project_{g['project_id']}"
    dest = data_root / f"upload_gen_{gid}.png"
    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(dest, "wb") as f:
        shutil.copyfileobj(file.file, f)
    img = normalize_size(Image.open(dest).convert("RGBA"), cell)
    img.save(dest)
    db.update_generation(gid, output_path=str(dest), status="pending",
                         note="imported via manual handoff")
    return _gen_dict(db.get_generation(gid))


# --- export -----------------------------------------------------------------
class ExportIn(BaseModel):
    character_id: int
    equipment_ids: List[int] = []


@app.post("/api/projects/{pid}/export")
def export(pid: int, body: ExportIn):
    p = _project_or_404(pid)
    c = _char_or_404(body.character_id)
    out_dir = str(EXPORTS / f"project_{pid}" / f"char_{body.character_id}")
    res = export_character(db, p, c, body.equipment_ids, str(ASSETS / f"project_{pid}"), out_dir)
    if not res.get("ok"):
        raise HTTPException(400, res.get("error", "export failed"))
    res["sheet_url"] = file_url(res["sheet"])
    res["atlas_url"] = file_url(res["atlas"])
    res["tres_url"] = file_url(res["tres"])
    return res


# --- static -----------------------------------------------------------------
app.mount("/files", StaticFiles(directory=str(DATA)), name="files")


@app.get("/")
def index():
    return FileResponse(str(FRONTEND / "index.html"))


# mount frontend assets (js/css) last so /api/* and /files/* win
app.mount("/", StaticFiles(directory=str(FRONTEND), html=True), name="frontend")
