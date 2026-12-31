"""Bundle KiCad project data and render the self-contained HTML review workbench."""

from __future__ import annotations

import html
import json
from importlib import resources
from pathlib import Path
from typing import Any

from .checks import run_prefab_checks
from .flow import build_flow_model
from .pcb import parse_pcb
from .project import KiCadProject, discover_project
from .schematic import parse_schematic_hierarchy
from .studies import (
    collect_physics_studies,
    collect_renders,
    collect_spice_studies,
    load_drc_violations,
    load_review_notes,
)


def build_review_bundle(
    target: str | Path,
    *,
    notes_path: Path | None = None,
    drc_path: Path | None = None,
    include_spice: bool = True,
    include_physics: bool = True,
    include_renders: bool = True,
    run_kicad_render: bool = False,
    embed_images: bool = True,
) -> tuple[KiCadProject, dict[str, Any]]:
    """Parse a KiCad project and assemble the full review data payload."""
    project = discover_project(target)

    sch = (
        parse_schematic_hierarchy(project.sch_path, project.text_vars, embed_images=embed_images)
        if project.sch_path
        else None
    )
    bom_parts = sch["bom_parts"] if sch else {}
    pcb = (
        parse_pcb(project.pcb_path, project.text_vars, bom_parts=bom_parts)
        if project.pcb_path
        else None
    )

    spice = (
        collect_spice_studies(project, embed_images=embed_images)
        if include_spice
        else {"present": False, "circuits": []}
    )
    physics = (
        collect_physics_studies(project, embed_images=embed_images)
        if include_physics
        else {"present": False, "checks": []}
    )
    rev = (pcb.get("rev") if pcb else "") or project.text_vars.get("REVISION", "")
    renders = (
        collect_renders(
            project,
            rev=rev,
            run_kicad_render=run_kicad_render,
            embed_images=embed_images,
        )
        if include_renders
        else []
    )

    flow = build_flow_model(pcb, sch, physics=physics) if pcb else {"channels": []}

    # Merge findings: custom review.toml notes first, then DRC violations, then built-in auto checks
    findings: list[dict[str, Any]] = []
    findings.extend(load_review_notes(project, notes_path=notes_path))
    findings.extend(load_drc_violations(project, drc_path=drc_path))
    findings.extend(run_prefab_checks(pcb, sch, spice=spice, physics=physics))

    payload: dict[str, Any] = {
        "meta": {
            "name": project.name,
            "rev": rev,
            "date": (pcb.get("date") if pcb else "") or project.text_vars.get("RELEASE_DATE", ""),
            "project_dir": str(project.project_dir),
            "git": project.git,
            "pcb_sha256": project.pcb_sha256,
            "sch_sha256": project.sch_sha256,
        },
        "sch": sch,
        "pcb": pcb,
        "flow": flow,
        "spice": spice,
        "physics": physics,
        "renders": renders,
        "findings": findings,
    }
    return project, payload


def render_html(payload: dict[str, Any]) -> str:
    """Render the self-contained HTML workbench string from a review payload."""
    template = (
        resources.files("kicad_review")
        .joinpath("assets/viewer.html")
        .read_text(encoding="utf-8")
    )
    meta = payload.get("meta", {})
    title = f"{meta.get('name', 'KiCad Board')}{' Rev ' + meta['rev'] if meta.get('rev') else ''} — KiCad Review"
    # Escape </script> safely inside inline JSON
    data_json = json.dumps(payload, separators=(",", ":")).replace("</", "<\\/")
    return (
        template.replace("__PAGE_TITLE__", html.escape(title), 1)
        .replace("__REVIEW_DATA__", data_json, 1)
    )
