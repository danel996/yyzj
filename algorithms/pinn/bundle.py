"""PINN 版本包读写：member_*.pt / scaler.joblib / meta.json。"""
from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path

import joblib
import torch

from yyzj.core.bundle import replace_dir


@dataclass
class PinnBundle:
    members: list[dict]
    sx: object
    sy: object
    q: float
    n_supports: int
    history: int
    half_w: int
    train_rows: int
    grid_distance: float
    grid_length: float
    source: str = "pretrained"
    extra: dict = field(default_factory=dict)


def save(bundle: PinnBundle, models_dir: Path, version: str, info: dict,
         files: dict | None = None) -> Path:
    models_dir.mkdir(parents=True, exist_ok=True)
    final = models_dir / version
    tmp = models_dir / f".{version}.tmp"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir()
    for i, member in enumerate(bundle.members):
        torch.save(member, tmp / f"member_{i}.pt")
    joblib.dump({"sx": bundle.sx, "sy": bundle.sy}, tmp / "scaler.joblib", compress=3)
    meta = {
        "version": version,
        "algorithm": "PINN",
        "q": float(bundle.q),
        "n_supports": int(bundle.n_supports),
        "history": int(bundle.history),
        "half_w": int(bundle.half_w),
        "train_rows": int(bundle.train_rows),
        "grid_distance": float(bundle.grid_distance),
        "grid_length": float(bundle.grid_length),
        "source": bundle.source,
        "members": len(bundle.members),
        **bundle.extra,
        **(info or {}),
    }
    for name, src in (files or {}).items():
        shutil.move(str(src), tmp / name)
    (tmp / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    if final.exists():
        shutil.rmtree(final)
    return replace_dir(tmp, final)


def load(models_dir: Path, version: str) -> tuple[PinnBundle, dict]:
    d = models_dir / version
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    members = []
    for i in range(int(meta.get("members") or 3)):
        p = d / f"member_{i}.pt"
        if not p.exists():
            raise FileNotFoundError(f"PINN 版本 {version} 缺少 {p.name}")
        members.append(torch.load(p, map_location="cpu", weights_only=False))
    scaler = joblib.load(d / "scaler.joblib")
    bundle = PinnBundle(
        members=members,
        sx=scaler["sx"],
        sy=scaler["sy"],
        q=float(meta.get("q") or 0.0),
        n_supports=int(meta.get("n_supports") or 172),
        history=int(meta.get("history") or 8),
        half_w=int(meta.get("half_w") or 2),
        train_rows=int(meta.get("train_rows") or 0),
        grid_distance=float(meta.get("grid_distance") or 0.865),
        grid_length=float(meta.get("grid_length") or 1.75),
        source=str(meta.get("source") or "pretrained"),
    )
    return bundle, meta
