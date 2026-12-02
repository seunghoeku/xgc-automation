"""Local rendering of a ``torus`` reduction; the implementation is analysis/reduce/torusrender.py,
the same file that renders on the HPC machine."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np

_spec = importlib.util.spec_from_file_location("torusrender", Path(__file__).resolve().parents[1] / "reduce" / "torusrender.py")
torusrender = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(torusrender)


def make(rid: str, label: str, path: str, prefix: str, **options) -> dict:
    return torusrender.render(np.load(path), rid, label, f"{prefix}.png", **options)
