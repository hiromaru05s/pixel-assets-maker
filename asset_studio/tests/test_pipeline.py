"""
End-to-end + unit tests for the orchestration layer.

Run:  pytest -q   (from asset_studio/ with the venv active)
These prove the design's core claims: reproducibility of the deterministic
backbone, identity persistence across directions, the review gate, and a valid
engine export — all without any external credentials (mock adapter).
"""
import json
import os
import tempfile

import numpy as np
from PIL import Image

# isolate data dir BEFORE importing the app
_TMP = tempfile.mkdtemp(prefix="asset_studio_test_")
os.environ["ASSET_STUDIO_DATA"] = _TMP

from fastapi.testclient import TestClient  # noqa: E402
from backend.app import app  # noqa: E402
from backend.adapters import get_adapter  # noqa: E402
from backend import pipeline  # noqa: E402
from backend.specs import DIRECTIONS  # noqa: E402
from backend.imaging import (  # noqa: E402
    make_color_transparent, normalize_size, quantize_to_palette,
    identity_from_name, identity_descriptor,
)

client = TestClient(app)


# --- unit: deterministic imaging -------------------------------------------
def test_identity_from_name_is_deterministic():
    a = identity_from_name("アリア")
    b = identity_from_name("アリア")
    assert a == b
    assert a["seed"] != identity_from_name("ボブ")["seed"]


def test_make_transparent_and_normalize():
    img = Image.new("RGBA", (40, 60), (0, 255, 0, 255))
    img.putpixel((5, 5), (10, 10, 10, 255))
    out = make_color_transparent(img, "#00ff00")
    assert out.getpixel((0, 0))[3] == 0
    assert out.getpixel((5, 5))[3] == 255
    norm = normalize_size(out, 64)
    assert norm.size == (64, 64)


def test_quantize_snaps_to_palette():
    img = Image.new("RGBA", (4, 4), (200, 10, 10, 255))
    out = quantize_to_palette(img, ["#ff0000", "#00ff00"])
    assert out.getpixel((0, 0))[:3] == (255, 0, 0)


# --- unit: mock adapter determinism + identity persistence -----------------
def _mk_project_and_char():
    p = client.post("/api/projects", json={"name": "T"}).json()
    c = client.post(f"/api/projects/{p['id']}/characters", json={"name": "アリア"}).json()
    return p, c


def test_mock_is_pixel_for_pixel_reproducible():
    p, c = _mk_project_and_char()
    body = {"character_id": c["id"], "adapter": "mock", "anim": "STATIC",
            "weapon_category": "sword_1h", "directions": ["S"]}
    g1 = client.post(f"/api/projects/{p['id']}/generate", json=body).json()[0]
    path1 = g1["output_path"]
    a = np.array(Image.open(path1))
    # regenerate the same frame via the pipeline directly
    proj = client.get(f"/api/projects/{p['id']}").json()
    char = client.get(f"/api/projects/{p['id']}/characters").json()
    char = [x for x in char if x["id"] == c["id"]][0]
    char["identity"] = char["identity"]
    res = get_adapter("mock")
    req = pipeline.build_request(
        __import__("backend.app", fromlist=["db"]).db, proj, char, [], "S",
        "sword_1h", "STATIC", 0, os.path.join(_TMP, "regen"))
    res.generate(req)
    b = np.array(Image.open(req.out_path))
    assert a.shape == b.shape
    assert np.array_equal(a, b), "mock output must be deterministic"


def test_identity_persists_across_directions():
    """Same character -> same dominant colour set in every direction."""
    p, c = _mk_project_and_char()
    body = {"character_id": c["id"], "adapter": "mock", "anim": "STATIC",
            "weapon_category": "staff", "directions": DIRECTIONS}
    gens = client.post(f"/api/projects/{p['id']}/generate", json=body).json()
    assert len(gens) == 8
    sigs = []
    for g in gens:
        arr = np.array(Image.open(g["output_path"]))
        opaque = arr[arr[:, :, 3] > 32][:, :3]
        # dominant colour signature (coarse) must be stable across directions
        q = (opaque // 64 * 64).astype(int)
        uniq, counts = np.unique(q.reshape(-1, 3), axis=0, return_counts=True)
        top = tuple(uniq[counts.argmax()].tolist())
        sigs.append(top)
    # the single most-common body colour should be identical in most directions
    from collections import Counter
    assert Counter(sigs).most_common(1)[0][1] >= 6


# --- e2e: full vertical slice (design doc 最小縦串) -------------------------
def test_full_vertical_slice_to_export():
    p, c = _mk_project_and_char()
    pid = p["id"]
    # add an equipment piece (weapon) and generate equipped 8-dir
    eq = client.post(f"/api/projects/{pid}/equipment",
                     json={"slot": "weapon", "name": "鋼の剣",
                           "category": "sword_1h", "color": "#cfd4e0"}).json()
    body = {"character_id": c["id"], "adapter": "mock", "anim": "STATIC",
            "weapon_category": "sword_1h", "equipment_ids": [eq["id"]],
            "directions": DIRECTIONS}
    gens = client.post(f"/api/projects/{pid}/generate", json=body).json()
    assert len(gens) == 8
    # review gate: export must fail before approval
    exp_fail = client.post(f"/api/projects/{pid}/export",
                           json={"character_id": c["id"], "equipment_ids": [eq["id"]]})
    assert exp_fail.status_code == 400
    # approve all
    for g in gens:
        r = client.post(f"/api/generations/{g['id']}/review",
                        json={"decision": "approved"})
        assert r.status_code == 200
    # export now succeeds
    exp = client.post(f"/api/projects/{pid}/export",
                      json={"character_id": c["id"], "equipment_ids": [eq["id"]]}).json()
    assert exp["ok"] and exp["frames"] == 8
    assert os.path.exists(exp["sheet"]) and os.path.exists(exp["tres"])
    # atlas json is valid + has anchors
    atlas = json.load(open(exp["atlas"]))
    assert atlas["cell_size"] == 64
    assert all("anchors" in f and "hand" in f["anchors"] for f in atlas["frames"])
    # tres is a parseable Godot resource header
    tres = open(exp["tres"]).read()
    assert tres.startswith("[gd_resource type=\"SpriteFrames\"")
    assert "SubResource(" in tres and "AtlasTexture" in tres


def test_retry_supersedes_and_review_filters():
    p, c = _mk_project_and_char()
    pid = p["id"]
    body = {"character_id": c["id"], "adapter": "mock", "anim": "STATIC",
            "weapon_category": "bow", "directions": ["S"]}
    g = client.post(f"/api/projects/{pid}/generate", json=body).json()[0]
    new = client.post(f"/api/generations/{g['id']}/retry").json()
    assert new["retry_of"] == g["id"]
    old = [x for x in client.get(f"/api/projects/{pid}/generations").json()
           if x["id"] == g["id"]][0]
    assert old["status"] == "rejected"


def test_codex_adapter_graceful_when_cli_missing(monkeypatch):
    from backend.adapters import codex_cli
    monkeypatch.setattr(codex_cli.shutil, "which", lambda *_a, **_k: None)
    p, c = _mk_project_and_char()
    body = {"character_id": c["id"], "adapter": "codex", "anim": "STATIC",
            "weapon_category": "sword_1h", "directions": ["S"]}
    g = client.post(f"/api/projects/{p['id']}/generate", json=body).json()[0]
    assert g["status"] == "rejected"          # not a crash; clean rejection
    assert "codex" in g["note"].lower()


def test_codex_adapter_collects_generated_png(monkeypatch):
    """Pattern ① wiring: simulate `codex exec` writing a PNG into its --cd dir
    and assert the adapter collects + normalizes it to the cell size."""
    import subprocess
    from backend.adapters import codex_cli

    monkeypatch.setattr(codex_cli.shutil, "which", lambda *_a, **_k: "/usr/bin/codex")

    def fake_run(cmd, capture_output=True, text=True, timeout=None):
        work = cmd[cmd.index("--cd") + 1]            # the temp workspace dir
        Image.new("RGBA", (1024, 1024), (200, 120, 80, 255)).save(
            os.path.join(work, "sprite_out.png"))
        class R: returncode = 0; stdout = "saved sprite_out.png"; stderr = ""
        return R()

    monkeypatch.setattr(subprocess, "run", fake_run)
    p, c = _mk_project_and_char()
    body = {"character_id": c["id"], "adapter": "codex", "anim": "STATIC",
            "weapon_category": "staff", "directions": ["S"]}
    g = client.post(f"/api/projects/{p['id']}/generate", json=body).json()[0]
    assert g["status"] == "pending" and g["output_path"]
    img = Image.open(g["output_path"])
    assert img.size == (64, 64)                       # normalized to cell


def test_openai_adapter_graceful_without_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    p, c = _mk_project_and_char()
    body = {"character_id": c["id"], "adapter": "openai", "anim": "STATIC",
            "weapon_category": "bow", "directions": ["S"]}
    g = client.post(f"/api/projects/{p['id']}/generate", json=body).json()[0]
    assert g["status"] == "rejected" and "OPENAI_API_KEY" in g["note"]


def test_mirror_generates_five_sources_and_three_flips():
    from PIL import Image, ImageOps
    from backend.specs import MIRROR_MAP, SOURCE_DIRECTIONS
    p, c = _mk_project_and_char()
    body = {"character_id": c["id"], "adapter": "mock", "anim": "STATIC",
            "weapon_category": "sword_1h", "directions": DIRECTIONS, "mirror": True}
    gens = client.post(f"/api/projects/{p['id']}/generate", json=body).json()
    assert len(gens) == 8
    real = [g for g in gens if g["adapter"] == "mock"]
    flips = [g for g in gens if g["adapter"] == "mirror"]
    assert len(real) == len(SOURCE_DIRECTIONS) == 5
    assert {g["direction"] for g in flips} == set(MIRROR_MAP.keys())  # W,SW,NW
    # a flipped frame must equal the horizontal mirror of its source frame
    by_dir = {g["direction"]: g for g in gens}
    w = by_dir["W"]; e = by_dir["E"]
    assert w["params"]["source_dir"] == "E"
    aw = np.array(Image.open(w["output_path"]))
    ae = np.array(ImageOps.mirror(Image.open(e["output_path"]).convert("RGBA")))
    assert np.array_equal(aw, ae)


def test_mirror_off_generates_all_eight_for_real():
    p, c = _mk_project_and_char()
    body = {"character_id": c["id"], "adapter": "mock", "anim": "STATIC",
            "weapon_category": "staff", "directions": DIRECTIONS, "mirror": False}
    gens = client.post(f"/api/projects/{p['id']}/generate", json=body).json()
    assert len(gens) == 8
    assert all(g["adapter"] == "mock" for g in gens)


def test_auto_chroma_key_is_body_safe_and_deterministic():
    from backend.imaging import auto_chroma_key
    ident = {"dominant_colors": ["#ff00ff", "#cc22cc"]}  # magenta-ish body
    k1 = auto_chroma_key(ident)
    k2 = auto_chroma_key(ident)
    assert k1 == k2                      # deterministic
    assert k1 != "#ff00ff"               # never picks a colour the body uses


def test_build_prompt_has_head_tail_and_guide_clauses():
    from backend.adapters.openai_api import build_prompt
    p, c = _mk_project_and_char()
    proj = client.get(f"/api/projects/{p['id']}").json()
    char = [x for x in client.get(f"/api/projects/{p['id']}/characters").json()
            if x["id"] == c["id"]][0]
    req = pipeline.build_request(
        __import__("backend.app", fromlist=["db"]).db, proj, char, [], "S",
        "sword_1h", "STATIC", 0, os.path.join(_TMP, "pp"))
    txt = build_prompt(req, has_guide=True, chroma_hex="#00ffff")
    assert txt.count("SAME character") >= 1 and "CRITICAL" in txt   # head + tail
    assert "INVISIBLE construction reference" in txt                 # guide clause
    assert "#00ffff" in txt                                          # chroma clause
    assert "Do NOT add decorative effects" in txt                   # effect guard


def test_layout_guide_renders_to_file():
    from backend.guide import render_cell_guide
    rig = {"head_top": [0.5, 0.18], "hand": [0.7, 0.55],
           "waist": [0.5, 0.62], "foot": [0.5, 0.92]}
    path = render_cell_guide(rig, 64)
    assert os.path.exists(path)
    assert Image.open(path).size[0] > 0


def test_contact_sheet_endpoint():
    p, c = _mk_project_and_char()
    body = {"character_id": c["id"], "adapter": "mock", "anim": "STATIC",
            "weapon_category": "bow", "directions": ["S", "E"], "mirror": False}
    client.post(f"/api/projects/{p['id']}/generate", json=body)
    r = client.get(f"/api/projects/{p['id']}/contact_sheet?character_id={c['id']}").json()
    assert r["rows"] >= 1 and r["url"].startswith("/files/")


def test_manual_adapter_writes_handoff_packet():
    p, c = _mk_project_and_char()
    pid = p["id"]
    body = {"character_id": c["id"], "adapter": "manual", "anim": "STATIC",
            "weapon_category": "spear", "directions": ["S"]}
    g = client.post(f"/api/projects/{pid}/generate", json=body).json()[0]
    assert g["status"] == "awaiting_upload"
    assert "packet" in g["params"]
    assert os.path.exists(g["params"]["packet"])
    packet = json.load(open(g["params"]["packet"]))
    assert "prompt" in packet and packet["direction"] == "S"
