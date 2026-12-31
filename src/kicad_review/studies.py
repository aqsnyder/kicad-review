"""Auto-discovery for kicad-spice, kicad-physics, 3D renders, DRC/ERC, and review.toml."""

from __future__ import annotations

import base64
import io
import json
import mimetypes
import shutil
import subprocess
import tempfile
import tomllib
from pathlib import Path
from typing import Any

from .project import KiCadProject, schematic_hierarchy_sha256, sha256_file


def encode_image_data_uri(path: Path, max_dim: int = 1280, quality: int = 82) -> str:
    """Encode an image as a self-contained data URI (WebP via Pillow if available, else raw)."""
    if not path.is_file():
        return ""
    try:
        from PIL import Image  # type: ignore

        with Image.open(path) as im:
            w, h = im.size
            if max(w, h) > max_dim:
                scale = max_dim / max(w, h)
                im = im.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
            buf = io.BytesIO()
            im.save(buf, format="WEBP", quality=quality, method=5)
            b64 = base64.b64encode(buf.getvalue()).decode("ascii")
            return f"data:image/webp;base64,{b64}"
    except Exception:
        mime, _ = mimetypes.guess_type(path.name)
        mime = mime or "image/png"
        b64 = base64.b64encode(path.read_bytes()).decode("ascii")
        return f"data:{mime};base64,{b64}"


def _limit(sign: str, value: Any, unit: str, note: str = "") -> str:
    """Limit as text; a case measured for information only has none."""
    if value is None:
        return "no limit set"
    return f"{sign} {value} {unit}" + (f" ({note})" if note else "")


def _short_net(name: str) -> str:
    if name.startswith("/") and name.count("/") >= 2:
        return name.rsplit("/", 1)[-1]
    return name


def collect_spice_studies(project: KiCadProject, embed_images: bool = True) -> dict[str, Any]:
    """Discover and load <board>.spice/*/ study records written by kicad-spice."""
    spice_dir = project.project_dir / f"{project.name}.spice"
    if not spice_dir.is_dir():
        # Fallback: any *.spice directory in project_dir
        cands = sorted(p for p in project.project_dir.glob("*.spice") if p.is_dir())
        spice_dir = cands[0] if cands else spice_dir

    if not spice_dir.is_dir():
        return {"present": False, "circuits": []}

    circuits: list[dict[str, Any]] = []
    for sub in sorted(p for p in spice_dir.iterdir() if p.is_dir()):
        summ_path = sub / "summary.json"
        if not summ_path.is_file():
            continue
        try:
            summ = json.loads(summ_path.read_text(encoding="utf-8"))
        except Exception:
            continue

        sch_meta = summ.get("schematic", {})
        rec_sha = sch_meta.get("sha256", "")
        valid_shas = {s for s in (project.sch_hierarchy_sha256, project.sch_sha256) if s}
        rec_files = sch_meta.get("files")
        if isinstance(rec_files, list) and rec_files and project.sch_path:
            files_sha = schematic_hierarchy_sha256(project.sch_path, [str(x) for x in rec_files])
            if files_sha:
                valid_shas.add(files_sha)
        sch_fresh = bool(rec_sha and rec_sha in valid_shas)

        sidecar_meta = summ.get("sidecar", {})
        sidecar_fresh = True
        if isinstance(sidecar_meta, dict) and sidecar_meta.get("file") and sidecar_meta.get("sha256"):
            sc_path = project.project_dir / str(sidecar_meta["file"])
            if sc_path.is_file():
                sidecar_fresh = sha256_file(sc_path) == sidecar_meta["sha256"]

        fresh = sch_fresh and sidecar_fresh

        # Collect plots (PNGs) in this study folder
        plots: list[dict[str, Any]] = []
        for img in sorted(sub.glob("*.png")):
            entry: dict[str, Any] = {
                "file": img.name,
                "label": img.stem.replace("-", " ").replace("_", " ").title(),
                "is_schematic": img.name == "schematic.png",
            }
            if embed_images:
                entry["uri"] = encode_image_data_uri(img, max_dim=1100)
            plots.append(entry)

        # Extract measurement/limit rows from summary.json analyses
        analyses: list[dict[str, Any]] = []
        raw_analyses = summ.get("analyses") or summ.get("runs") or []
        if isinstance(raw_analyses, list):
            for an in raw_analyses:
                if not isinstance(an, dict):
                    continue
                limits = []
                for lim in an.get("limits", []) or an.get("checks", []) or []:
                    if isinstance(lim, dict):
                        limits.append(
                            {
                                "name": lim.get("name") or lim.get("metric") or lim.get("measure") or "",
                                "value": lim.get("value"),
                                "unit": lim.get("unit", ""),
                                "min": lim.get("min"),
                                "max": lim.get("max"),
                                "passed": lim.get("passed", lim.get("ok", lim.get("status") == "ok")),
                            }
                        )
                analyses.append(
                    {
                        "name": an.get("name") or an.get("title") or "",
                        "status": an.get("status") or ("ok" if an.get("passed", True) else "fail"),
                        "plot": an.get("plot") or an.get("figure") or "",
                        "limits": limits,
                    }
                )

        # Also read compact report.md excerpt if present
        report_md = ""
        rp = sub / "report.md"
        if rp.is_file():
            report_md = rp.read_text(encoding="utf-8", errors="replace")[:4000]

        circuits.append(
            {
                "id": sub.name,
                "name": summ.get("circuit") or sub.name,
                "status": summ.get("status", "ok" if summ.get("passed", True) else "fail"),
                "passed": bool(summ.get("passed", summ.get("status") == "ok")),
                "generated": summ.get("generated", ""),
                "simulator": summ.get("simulator", ""),
                "fresh": fresh,
                "parts": summ.get("parts", []),
                "analyses": analyses,
                "plots": plots,
                "report_md": report_md,
            }
        )

    return {
        "present": bool(circuits),
        "dir": str(spice_dir.relative_to(project.project_dir)) if spice_dir.is_dir() else "",
        "circuits": circuits,
    }


def collect_physics_studies(project: KiCadProject, embed_images: bool = True) -> dict[str, Any]:
    """Discover and load <board>.physics/*/ study records written by kicad-physics."""
    phys_dir = project.project_dir / f"{project.name}.physics"
    if not phys_dir.is_dir():
        cands = sorted(p for p in project.project_dir.glob("*.physics") if p.is_dir())
        phys_dir = cands[0] if cands else phys_dir

    if not phys_dir.is_dir():
        return {"present": False, "checks": []}

    order = ["thermal", "rails", "clearance", "loops", "returns", "impedance", "keepout", "selftest"]
    sub_dirs = sorted(
        (p for p in phys_dir.iterdir() if p.is_dir()),
        key=lambda p: (order.index(p.name) if p.name in order else 99, p.name),
    )

    checks: list[dict[str, Any]] = []
    for sub in sub_dirs:
        summ_path = sub / "summary.json"
        if not summ_path.is_file():
            continue
        try:
            summ = json.loads(summ_path.read_text(encoding="utf-8"))
        except Exception:
            continue

        board_meta = summ.get("board", {})
        rec_sha = board_meta.get("sha256", "")
        fresh = bool(rec_sha and project.pcb_sha256 and rec_sha == project.pcb_sha256)
        chk_type = summ.get("check") or sub.name

        plots: list[dict[str, Any]] = []
        for img in sorted(sub.glob("*.png")):
            entry: dict[str, Any] = {
                "file": img.name,
                "label": img.stem.replace("__", " — ").replace("_", " "),
            }
            if embed_images:
                entry["uri"] = encode_image_data_uri(img, max_dim=1100)
            plots.append(entry)

        # Normalize structured rows + clickable PCB (x, y) hotspots per check type
        rows: list[dict[str, Any]] = []
        hotspots: list[dict[str, Any]] = []

        if chk_type == "thermal":
            for h in summ.get("heat", []):
                hot = h.get("hottest", {})
                rows.append(
                    {
                        "label": h.get("name", "Thermal case"),
                        "metric": f"{h.get('hottest_C', '?')} °C (rise +{h.get('rise_K', '?')} K, {h.get('heat_W', '?')} W)",
                        "limit": _limit("≤", h.get("max_C"), "°C"),
                        "status": h.get("status", "ok"),
                        "x": hot.get("x"),
                        "y": hot.get("y"),
                        "layer": hot.get("layer", "F.Cu"),
                        "refs": [hot.get("pad", "").split(":")[0]] if hot.get("pad") else [],
                    }
                )
                if hot.get("x") is not None:
                    hotspots.append(
                        {
                            "kind": "thermal",
                            "label": f"Peak {h.get('hottest_C', '?')} °C ({hot.get('pad', '')})",
                            "x": hot["x"],
                            "y": hot["y"],
                            "layer": hot.get("layer", "F.Cu"),
                        }
                    )
        elif chk_type == "rails":
            for r in summ.get("rails", []):
                net = _short_net(r.get("net", ""))
                peak = r.get("peak", {}) or {}
                rows.append(
                    {
                        "label": r.get("name", net),
                        "net": net,
                        "current_A": r.get("current_A"),
                        "drop_mV": r.get("drop_mV"),
                        "R_mOhm": r.get("R_mOhm"),
                        "loss_mW": r.get("loss_mW"),
                        "sources": r.get("sources", []),
                        "loads": r.get("loads", []),
                        "metric": f"{r.get('drop_mV', 0):.2f} mV drop @ {r.get('current_A', 0)} A ({r.get('R_mOhm', 0):.2f} mΩ)",
                        "limit": _limit("≤", r.get("max_drop_mV"), "mV"),
                        "status": r.get("status", "ok"),
                        "x": peak.get("x"),
                        "y": peak.get("y"),
                        "layer": peak.get("layer", "F.Cu"),
                    }
                )
        elif chk_type == "clearance":
            cl = summ.get("clearance", {})
            for item in cl.get("nets", []):
                c = item.get("closest") or {}
                net = _short_net(item.get("net", ""))
                rows.append(
                    {
                        "label": f"{net} ({item.get('volts', '?')} V)",
                        "net": net,
                        "metric": f"{c.get('mm', '?')} mm ({' ↔ '.join(c.get('between', []))})",
                        "limit": _limit("≥", c.get("need_mm"), "mm", c.get("rule", "")),
                        "status": item.get("status", "ok"),
                        "x": c.get("x"),
                        "y": c.get("y"),
                        "layer": c.get("layer", "F.Cu"),
                    }
                )
        elif chk_type == "loops":
            for lp in summ.get("loops", []):
                nets = [_short_net(n) for n in lp.get("nets", [])]
                refs = []
                if lp.get("port"):
                    refs.append(lp["port"].split(":")[0])
                for p in lp.get("path", []):
                    refs.append(p.split(":")[0])
                rows.append(
                    {
                        "label": lp.get("name", "Loop"),
                        "nets": nets,
                        "refs": refs,
                        "metric": f"{lp.get('L_nH', '?')} nH • area {lp.get('area_mm2', '?')} mm²",
                        "limit": _limit("≤", lp.get("max_nH"), "nH"),
                        "status": lp.get("status", "ok"),
                    }
                )
        elif chk_type == "returns":
            ret = summ.get("returns", {})
            for p in ret.get("places", []) or ret.get("issues", []) or []:
                net = _short_net(p.get("net", ""))
                rows.append(
                    {
                        "label": f"{net} ({p.get('layer', '')})",
                        "net": net,
                        "metric": p.get("kind") or p.get("description") or f"off-plane {p.get('mm', '?')} mm",
                        "limit": "",
                        "status": "ok",
                        "x": p.get("x"),
                        "y": p.get("y"),
                        "layer": p.get("layer", "B.Cu"),
                    }
                )

        checks.append(
            {
                "id": sub.name,
                "check": chk_type,
                "status": summ.get("status", "ok"),
                "generated": summ.get("generated", ""),
                "solver": summ.get("solver", ""),
                "fresh": fresh,
                "rows": rows,
                "hotspots": hotspots,
                "plots": plots,
            }
        )

    return {
        "present": bool(checks),
        "dir": str(phys_dir.relative_to(project.project_dir)) if phys_dir.is_dir() else "",
        "checks": checks,
    }


def collect_renders(
    project: KiCadProject,
    rev: str = "",
    run_kicad_render: bool = False,
    embed_images: bool = True,
) -> list[dict[str, Any]]:
    """Find existing front/rear 3D renders or optionally generate them with kicad-cli."""
    renders: list[dict[str, Any]] = []

    if run_kicad_render and project.pcb_path and shutil.which("kicad-cli"):
        with tempfile.TemporaryDirectory() as td:
            for side, label in (("top", "Top Render (kicad-cli)"), ("bottom", "Bottom Render (kicad-cli)")):
                out_png = Path(td) / f"{side}.png"
                cmd = [
                    "kicad-cli", "pcb", "render",
                    "--side", side,
                    "--width", "1200",
                    "--height", "800",
                    "-o", str(out_png),
                    str(project.pcb_path),
                ]
                res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
                if res.returncode == 0 and out_png.is_file():
                    renders.append(
                        {
                            "label": label,
                            "side": side,
                            "source": "kicad-cli",
                            "uri": encode_image_data_uri(out_png, max_dim=1200) if embed_images else "",
                        }
                    )
        if renders:
            return renders

    # Otherwise look for existing renders in Images/ or renders/ matching current rev first
    img_dirs = [project.project_dir / d for d in ("Images", "images", "Renders", "renders") if (project.project_dir / d).is_dir()]
    rev_tag = f"v{rev}" if rev and not rev.lower().startswith("v") else rev
    found: list[tuple[int, str, Path]] = []

    for d in img_dirs:
        for img in sorted(d.glob("*")):
            if img.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
                continue
            low = img.stem.lower()
            is_front = any(k in low for k in ("front", "top"))
            is_rear = any(k in low for k in ("rear", "back", "bottom"))
            if not (is_front or is_rear):
                continue
            prio = 0
            if rev_tag and rev_tag.lower() in low:
                prio = 2
            elif "render" in low:
                prio = 1
            found.append((prio, "top" if is_front else "bottom", img))

    # Pick highest-priority front and rear render
    for side, title in (("top", "Front Render"), ("bottom", "Rear Render")):
        cands = sorted((f for f in found if f[1] == side), key=lambda x: -x[0])
        if cands:
            img_path = cands[0][2]
            renders.append(
                {
                    "label": f"{title} ({img_path.name})",
                    "side": side,
                    "source": str(img_path.relative_to(project.project_dir)),
                    "uri": encode_image_data_uri(img_path, max_dim=1200) if embed_images else "",
                }
            )

    return renders


def load_review_notes(project: KiCadProject, notes_path: Path | None = None) -> list[dict[str, Any]]:
    """Load custom review findings from <board>.review.toml or a user-specified TOML file."""
    path = notes_path
    if path is None:
        cand = project.project_dir / f"{project.name}.review.toml"
        if cand.is_file():
            path = cand
    if path is None or not path.is_file():
        return []

    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    findings: list[dict[str, Any]] = []
    for idx, item in enumerate(raw.get("finding", []), start=1):
        if not isinstance(item, dict):
            continue
        findings.append(
            {
                "id": item.get("id", f"N{idx}"),
                "source": "notes",
                "tag": item.get("tag", "Review Note"),
                "sev": item.get("severity", item.get("sev", "med")),
                "title": item.get("title", "Untitled finding"),
                "summary": item.get("summary", ""),
                "action": item.get("action", ""),
                "refs": list(item.get("refs", [])),
                "nets": list(item.get("nets", [])),
                "x": item.get("x"),
                "y": item.get("y"),
                "side": item.get("side", "xray"),
                "sheet": item.get("sheet"),
            }
        )
    return findings


def load_drc_violations(project: KiCadProject, drc_path: Path | None = None) -> list[dict[str, Any]]:
    """Load KiCad DRC JSON violations (if JSON format) into review findings."""
    path = drc_path
    if path is None:
        for cand in (
            project.project_dir / "drc_report.json",
            project.project_dir.parent / "drc_report.json",
        ):
            if cand.is_file():
                path = cand
                break
    if path is None or not path.is_file():
        return []
    text = path.read_text(encoding="utf-8", errors="replace").strip()
    if not text.startswith("{"):
        return []
    try:
        data = json.loads(text)
    except Exception:
        return []

    out: list[dict[str, Any]] = []
    for idx, v in enumerate(data.get("violations", []) + data.get("unconnected_items", []), start=1):
        items = v.get("items", [])
        pos = items[0].get("pos", {}) if items else {}
        out.append(
            {
                "id": f"DRC-{idx}",
                "source": "drc",
                "tag": f"DRC ({v.get('type', 'rule')})",
                "sev": "high" if v.get("severity") == "error" else "med",
                "title": v.get("description", "DRC violation"),
                "summary": " • ".join(it.get("description", "") for it in items if it.get("description")),
                "action": "Resolve in KiCad PCB editor and re-run DRC.",
                "refs": [],
                "nets": [],
                "x": pos.get("x"),
                "y": pos.get("y"),
                "side": "xray",
            }
        )
    return out
