"""KiCad project discovery, provenance, text variables, and hashing."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

_SHEETFILE_RE = re.compile(r'\(property\s+"Sheet ?file"\s+"([^"]+)"')


@dataclass
class KiCadProject:
    """Resolved file paths and metadata for a KiCad project."""

    name: str
    project_dir: Path
    pro_path: Path | None
    sch_path: Path | None
    pcb_path: Path | None
    text_vars: dict[str, str] = field(default_factory=dict)
    git: dict[str, Any] = field(default_factory=dict)
    pcb_sha256: str = ""
    sch_sha256: str = ""
    sch_hierarchy_sha256: str = ""


def sha256_file(path: Path | None) -> str:
    if path is None or not path.is_file():
        return ""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def discover_schematic_files(root_sch: Path | None) -> list[Path]:
    """Return the root schematic and all sub-sheets referenced via Sheetfile."""
    if root_sch is None or not root_sch.is_file():
        return []
    seen: list[Path] = []
    todo: list[Path] = [root_sch]
    while todo:
        f = todo.pop(0)
        if f in seen or not f.is_file():
            continue
        seen.append(f)
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        for m in _SHEETFILE_RE.findall(text):
            sub = (f.parent / m).resolve()
            if sub.is_file() and sub not in seen:
                todo.append(sub)
    return seen


def schematic_hierarchy_sha256(
    root_sch: Path | None,
    sheet_files: list[str] | None = None,
) -> str:
    """Compute the composite multi-sheet SHA-256 matching kicad-spice."""
    if root_sch is None or not root_sch.is_file():
        return ""
    if sheet_files:
        files = [root_sch.parent / name for name in sheet_files if (root_sch.parent / name).is_file()]
    else:
        files = discover_schematic_files(root_sch)
    if not files:
        return ""
    h = hashlib.sha256()
    for f in sorted(files, key=lambda p: p.name):
        h.update(f.name.encode() + b"\0" + sha256_file(f).encode() + b"\n")
    return h.hexdigest()


def _git_info(directory: Path) -> dict[str, Any]:
    try:
        commit = (
            subprocess.check_output(
                ["git", "-C", str(directory), "rev-parse", "--short=10", "HEAD"],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=3,
            )
            .strip()
        )
        full_commit = (
            subprocess.check_output(
                ["git", "-C", str(directory), "rev-parse", "HEAD"],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=3,
            )
            .strip()
        )
        branch = (
            subprocess.check_output(
                ["git", "-C", str(directory), "rev-parse", "--abbrev-ref", "HEAD"],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=3,
            )
            .strip()
        )
        dirty = bool(
            subprocess.check_output(
                ["git", "-C", str(directory), "status", "--porcelain"],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=3,
            ).strip()
        )
        return {"commit": commit, "full_commit": full_commit, "branch": branch, "dirty": dirty}
    except Exception:
        return {}


def discover_project(target: str | Path) -> KiCadProject:
    """Resolve a .kicad_pro, .kicad_pcb, .kicad_sch, or project folder."""
    p = Path(target).expanduser().resolve()
    if not p.exists():
        raise FileNotFoundError(f"Path not found: {target}")

    if p.is_dir():
        pros = sorted(p.glob("*.kicad_pro"))
        if not pros:
            # Check one level down (common pattern: repo_root/board_name/board_name.kicad_pro)
            pros = sorted(p.glob("*/*.kicad_pro"))
        if pros:
            pro_path = pros[0]
            proj_dir = pro_path.parent
            stem = pro_path.stem
        else:
            pcbs = sorted(p.glob("*.kicad_pcb")) or sorted(p.glob("*/*.kicad_pcb"))
            schs = sorted(p.glob("*.kicad_sch")) or sorted(p.glob("*/*.kicad_sch"))
            if not pcbs and not schs:
                raise FileNotFoundError(f"No KiCad project files found under {p}")
            anchor = pcbs[0] if pcbs else schs[0]
            proj_dir = anchor.parent
            stem = anchor.stem
            pro_path = proj_dir / f"{stem}.kicad_pro"
            if not pro_path.is_file():
                pro_path = None
    else:
        proj_dir = p.parent
        stem = p.stem
        pro_path = proj_dir / f"{stem}.kicad_pro"
        if not pro_path.is_file():
            pros = sorted(proj_dir.glob("*.kicad_pro"))
            pro_path = pros[0] if pros else None
            if pro_path is not None:
                stem = pro_path.stem

    pcb_path = proj_dir / f"{stem}.kicad_pcb"
    if not pcb_path.is_file():
        pcbs = sorted(proj_dir.glob("*.kicad_pcb"))
        pcb_path = pcbs[0] if pcbs else None

    sch_path = proj_dir / f"{stem}.kicad_sch"
    if not sch_path.is_file():
        schs = sorted(proj_dir.glob("*.kicad_sch"))
        sch_path = schs[0] if schs else None

    text_vars: dict[str, str] = {}
    if pro_path and pro_path.is_file():
        try:
            pro_data = json.loads(pro_path.read_text(encoding="utf-8"))
            raw_vars = pro_data.get("text_variables", {})
            if isinstance(raw_vars, dict):
                text_vars = {str(k): str(v) for k, v in raw_vars.items()}
        except Exception:
            pass
    text_vars.setdefault("CURRENT_DATE", date.today().isoformat())

    return KiCadProject(
        name=stem,
        project_dir=proj_dir,
        pro_path=pro_path,
        sch_path=sch_path,
        pcb_path=pcb_path,
        text_vars=text_vars,
        git=_git_info(proj_dir),
        pcb_sha256=sha256_file(pcb_path),
        sch_sha256=sha256_file(sch_path),
        sch_hierarchy_sha256=schematic_hierarchy_sha256(sch_path),
    )
