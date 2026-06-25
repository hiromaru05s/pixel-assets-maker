"""
Generation adapter contract — the seam that lets the *same* orchestration drive
either a paid API, a subscription desktop tool (manual hand-off), or the
built-in deterministic mock. This is the design doc's core thesis: don't build
the generator, build the layer that binds generators into a game pipeline.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Type


@dataclass
class GenRequest:
    """Everything a generator needs to produce ONE frame, fully specified so the
    same request always yields the same result (for deterministic adapters)."""
    project_id: int
    character_id: int
    character_name: str
    identity: dict                 # Step 2.5 identity descriptor (seed, colors)
    canonical_path: Optional[str]  # 正典 reference image, if any
    style: dict                    # Step 1 style spec
    base: dict                     # Step 0 base spec (cell_size, palette...)
    rig: dict                      # Step 2 anchors for this direction
    layers: dict                   # Step 2 layer order + behind_body
    direction: str                 # one of specs.DIRECTIONS
    weapon_category: dict          # Step 3 pose template for the held weapon
    equipment: List[dict]          # resolved equipment rows on slots
    anim: str                      # IDLE/WALK/... or STATIC
    frame: int                     # frame index within the anim
    frame_count: int               # total frames (for phase)
    seed: int                      # deterministic seed for this exact frame
    out_path: str                  # where the adapter must write the PNG


@dataclass
class GenResult:
    ok: bool
    out_path: Optional[str] = None
    status: str = "pending"        # pending|approved|rejected|awaiting_upload
    note: str = ""
    extra: dict = field(default_factory=dict)


class GenerationAdapter:
    """Base class. Subclasses implement generate()."""
    name: str = "base"
    #: human-readable, shown in the UI backend selector
    label: str = "Base"
    #: deterministic adapters always produce identical output for identical input
    deterministic: bool = False
    #: whether this adapter needs an external key/credential
    needs_credentials: bool = False
    #: whether output is produced asynchronously by a human (manual hand-off)
    async_human: bool = False

    def available(self) -> bool:
        return True

    def generate(self, req: GenRequest) -> GenResult:  # pragma: no cover
        raise NotImplementedError


_REGISTRY: Dict[str, "GenerationAdapter"] = {}


def register(adapter: "GenerationAdapter") -> None:
    _REGISTRY[adapter.name] = adapter


def get_adapter(name: str) -> "GenerationAdapter":
    if name not in _REGISTRY:
        raise KeyError(f"unknown adapter: {name}")
    return _REGISTRY[name]


def list_adapters() -> List[dict]:
    return [
        {
            "name": a.name,
            "label": a.label,
            "deterministic": a.deterministic,
            "needs_credentials": a.needs_credentials,
            "async_human": a.async_human,
            "available": a.available(),
        }
        for a in _REGISTRY.values()
    ]


# Register built-in adapters on import. Order = UI priority (production first).
def _bootstrap() -> None:
    from .codex_cli import CodexCLIAdapter
    from .openai_api import OpenAIAdapter
    from .manual import ManualHandoffAdapter
    from .mock import MockAdapter
    register(CodexCLIAdapter())   # ① subscription (gpt-image via Codex)
    register(OpenAIAdapter())     # ② OpenAI image API
    register(ManualHandoffAdapter())  # generic hand-off fallback
    register(MockAdapter())       # test-only deterministic placeholder


_bootstrap()
