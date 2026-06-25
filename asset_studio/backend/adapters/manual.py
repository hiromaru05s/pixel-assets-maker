"""
ManualHandoffAdapter — the subscription / desktop-tool path ("サブスクで叩く").

Automating a GUI subscription app (Codex / ChatGPT desktop / Midjourney etc.)
directly is brittle and non-reproducible. So instead of automating the app, we
make the *hand-off* reproducible: this adapter writes a self-contained
"generation packet" (the exact prompt + a copy of the canonical reference + the
full spec context) to a watch folder. The human runs it in whatever subscribed
tool they like, then drops the result back in (or uploads via the UI). Status
stays `awaiting_upload` until the image returns.

Everything around the human step — specs, identity-lock, naming, layering,
review ledger, export — remains fully deterministic and reproducible.
"""
from __future__ import annotations

import json
import os
import shutil
from typing import Optional

from .base import GenRequest, GenResult, GenerationAdapter
from .openai_api import build_prompt


class ManualHandoffAdapter(GenerationAdapter):
    name = "manual"
    label = "サブスク手渡し（プロンプト書き出し→手元ツールで生成→取り込み）"
    deterministic = False          # the human/tool step isn't deterministic
    needs_credentials = False
    async_human = True

    def generate(self, req: GenRequest) -> GenResult:
        packet_dir = os.path.join(os.path.dirname(req.out_path), "_handoff")
        os.makedirs(packet_dir, exist_ok=True)
        base = os.path.splitext(os.path.basename(req.out_path))[0]
        prompt = build_prompt(req)
        packet = {
            "instructions": (
                "この prompt と reference を手元の生成ツール（サブスク）で実行し、"
                "生成画像を expected_drop_path に同名で保存するか、UI からアップロードしてください。"
            ),
            "prompt": prompt,
            "direction": req.direction,
            "anim": req.anim,
            "frame": req.frame,
            "weapon_category": req.weapon_category.get("name"),
            "equipment": [{"slot": e["slot"], "name": e["name"]} for e in req.equipment],
            "identity": req.identity,
            "cell_size": req.base["cell_size"],
            "expected_drop_path": req.out_path,
        }
        with open(os.path.join(packet_dir, base + ".json"), "w", encoding="utf-8") as f:
            json.dump(packet, f, ensure_ascii=False, indent=2)
        # copy reference next to the packet so the human has it at hand
        if req.canonical_path and os.path.exists(req.canonical_path):
            try:
                shutil.copy(req.canonical_path,
                            os.path.join(packet_dir, base + "_ref.png"))
            except OSError:
                pass
        return GenResult(ok=True, out_path=None, status="awaiting_upload",
                         note="handoff packet を書き出しました。生成後に取り込んでください。",
                         extra={"packet": os.path.join(packet_dir, base + ".json"),
                                "prompt": prompt})
