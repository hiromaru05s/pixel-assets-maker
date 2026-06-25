"""
CodexCLIAdapter — pattern ① : generate sprites with the GPT image model through
a **ChatGPT/Codex subscription** (no per-image API billing).

Codex CLI (ChatGPT Plus/Pro/Business/Edu/Enterprise) can generate and edit
images directly, using the built-in image model (gpt-image-2), billed against
your included Codex usage limits — and it accepts reference images to iterate on
an existing asset (ideal for keeping character identity). We drive it
non-interactively with `codex exec`, attach the canonical (正典) image with
`--image`, and collect the PNG it writes.

Requirements on the user's machine:
  - `codex` CLI installed and logged in with ChatGPT  (`codex login`)
  - image generation available on the plan (not Free)

Config via env (all optional):
  CODEX_BIN          path to the codex binary           (default: "codex")
  CODEX_MODEL        override reasoning model            (default: account default)
  CODEX_TIMEOUT      seconds per frame                   (default: 240)
  CODEX_EXTRA_ARGS   extra args appended to `codex exec` (space-separated)

Refs: developers.openai.com/codex/cli/reference , /codex/pricing
"""
from __future__ import annotations

import glob
import os
import shlex
import shutil
import subprocess
import tempfile
import time
from typing import List

from .base import GenRequest, GenResult, GenerationAdapter
from .openai_api import build_prompt


def _codex_bin() -> str:
    return os.environ.get("CODEX_BIN", "codex")


class CodexCLIAdapter(GenerationAdapter):
    name = "codex"
    label = "① Codex サブスク（ChatGPT課金枠で gpt-image 生成）"
    deterministic = False
    needs_credentials = False   # uses the user's logged-in Codex session
    async_human = False

    def available(self) -> bool:
        return shutil.which(_codex_bin()) is not None

    def generate(self, req: GenRequest) -> GenResult:
        if not self.available():
            return GenResult(ok=False, status="rejected",
                             note=f"codex CLI が見つかりません（{_codex_bin()}）。"
                                  "インストールして `codex login` 後に再試行してください。")
        cell = int(req.base["cell_size"])
        from ..imaging import auto_chroma_key
        from ..guide import render_cell_guide
        chroma = auto_chroma_key(req.identity)   # body-safe background colour
        guide_path = None
        try:
            guide_path = render_cell_guide(req.rig, cell)
        except Exception:
            guide_path = None
        prompt = self._wrap_prompt(
            build_prompt(req, has_guide=bool(guide_path), chroma_hex=chroma),
            out_name="sprite_out.png")

        work = tempfile.mkdtemp(prefix="codex_gen_")
        started = time.time()
        cmd: List[str] = [_codex_bin(), "exec",
                          "--cd", work,
                          "--sandbox", "workspace-write",
                          "--ask-for-approval", "never",
                          "--skip-git-repo-check"]
        if os.environ.get("CODEX_MODEL"):
            cmd += ["-m", os.environ["CODEX_MODEL"]]
        # reference image(s): canonical for identity, guide for layout
        images: List[str] = []
        if req.canonical_path and os.path.exists(req.canonical_path):
            images.append(req.canonical_path)
        if guide_path:
            images.append(guide_path)
        if images:
            cmd += ["--image", ",".join(images)]
        if os.environ.get("CODEX_EXTRA_ARGS"):
            cmd += shlex.split(os.environ["CODEX_EXTRA_ARGS"])
        cmd += [prompt]

        timeout = int(os.environ.get("CODEX_TIMEOUT", "240"))

        def _cleanup():
            shutil.rmtree(work, ignore_errors=True)
            if guide_path and os.path.exists(guide_path):
                try:
                    os.remove(guide_path)
                except OSError:
                    pass

        try:
            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  timeout=timeout)
        except subprocess.TimeoutExpired:
            _cleanup()
            return GenResult(ok=False, status="rejected",
                             note=f"codex がタイムアウト（{timeout}s）。CODEX_TIMEOUT で延長可。")
        except Exception as e:
            _cleanup()
            return GenResult(ok=False, status="rejected", note=f"codex 実行失敗: {e}")

        # pick the newest PNG Codex wrote into the work dir (exclude the guide)
        guide_real = os.path.realpath(guide_path) if guide_path else None
        pngs = [p for p in glob.glob(os.path.join(work, "**", "*.png"), recursive=True)
                if os.path.getmtime(p) >= started - 1
                and os.path.realpath(p) != guide_real]
        if not pngs:
            tail = (proc.stderr or proc.stdout or "")[-400:]
            _cleanup()
            return GenResult(ok=False, status="rejected",
                             note="codex が画像ファイルを出力しませんでした。"
                                  f" 末尾ログ: {tail}")
        newest = max(pngs, key=os.path.getmtime)
        try:
            from PIL import Image
            from ..imaging import make_color_transparent, normalize_size
            img = Image.open(newest).convert("RGBA")
            # knock out the chroma-key background we asked for, then normalize
            img = make_color_transparent(img, chroma, tol=40)
            img = normalize_size(img, cell)
            os.makedirs(os.path.dirname(req.out_path), exist_ok=True)
            img.save(req.out_path)
        finally:
            _cleanup()
        return GenResult(ok=True, out_path=req.out_path, status="pending",
                         note="codex(サブスク)で生成", extra={"prompt": prompt,
                                                          "chroma": chroma})

    @staticmethod
    def _wrap_prompt(core: str, out_name: str) -> str:
        return (
            core + "\n\n"
            "INSTRUCTIONS: Use your built-in image generation to render exactly ONE "
            f"sprite image and save it as a PNG file named '{out_name}' in the current "
            "working directory. Transparent background. Do not write any other files, "
            "do not create code, do not explain — just generate and save the single PNG."
        )
