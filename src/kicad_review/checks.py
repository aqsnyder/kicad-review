"""Built-in pre-fab sanity checks requiring no external KiCad installation."""

from __future__ import annotations

import math
import re
from typing import Any

_SILK_REV_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:(?:rev\.?\s*|v)(\d+(?:\.\d+)+)|rev\.?\s+([A-Z]|\d+))(?![A-Za-z0-9])",
    re.IGNORECASE,
)


def _norm_rev(s: str) -> str:
    v = re.sub(r"^(?:rev\.?|v)\s*", "", s.strip(), flags=re.IGNORECASE).upper()
    if re.fullmatch(r"\d+(?:\.\d+)+", v):
        parts = v.split(".")
        while len(parts) > 2 and parts[-1] == "0":
            parts.pop()
        return ".".join(parts)
    return v


def _point_in_poly(x: float, y: float, flat: list[float]) -> bool:
    n = len(flat) // 2
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = flat[2 * i], flat[2 * i + 1]
        xj, yj = flat[2 * j], flat[2 * j + 1]
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-9) + xi):
            inside = not inside
        j = i
    return inside


def run_prefab_checks(
    pcb: dict[str, Any] | None,
    sch: dict[str, Any] | None,
    spice: dict[str, Any] | None = None,
    physics: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Run fast, high-signal pre-fab review checks on any KiCad project."""
    findings: list[dict[str, Any]] = []
    fid = 1

    def _add(
        tag: str,
        sev: str,
        title: str,
        summary: str,
        action: str,
        refs: list[str] | None = None,
        nets: list[str] | None = None,
        x: float | None = None,
        y: float | None = None,
        side: str = "xray",
        sheet: int | None = None,
    ) -> None:
        nonlocal fid
        findings.append(
            {
                "id": f"CHK-{fid}",
                "source": "auto",
                "tag": tag,
                "sev": sev,
                "title": title,
                "summary": summary,
                "action": action,
                "refs": refs or [],
                "nets": nets or [],
                "x": x,
                "y": y,
                "side": side,
                "sheet": sheet,
            }
        )
        fid += 1

    if pcb:
        fps = pcb.get("fps", [])
        stackup = pcb.get("stackup", {})
        is_metal = bool(stackup.get("is_metal_core"))
        thickness = float(stackup.get("thickness_mm", 1.6))

        # 1. Unconnected plated mounting holes (especially costly/thermal-hurting on metal-core IMS!)
        unconn_pth_mh = []
        for fp in fps:
            r = fp["r"]
            if r.upper().startswith(("H", "MH")) or "mountinghole" in fp["l"].lower():
                pth_unconn = [p for p in fp["p"] if p[1] == 1 and not p[9]]
                if pth_unconn:
                    unconn_pth_mh.append(fp)
        if unconn_pth_mh:
            unconn_pth_mh.sort(key=lambda f: (f["r"][0], int("".join(c for c in f["r"] if c.isdigit()) or 0)))
            refs = [f["r"] for f in unconn_pth_mh]
            first = unconn_pth_mh[0]
            if is_metal:
                _add(
                    "Fab / Thermal",
                    "high",
                    f"{', '.join(refs)} plated through metal core (unconnected)",
                    f"{len(refs)} mounting holes ({', '.join(refs)}) are unconnected plated through-holes on a {thickness} mm {stackup.get('core_material', 'metal')}-core board. Insulated plated barrels add fabrication cost/risk and remove metal core material right under the mounting boss area.",
                    "Consider switching unconnected mounting holes to non-plated (NPTH) footprints.",
                    refs=refs,
                    x=first["x"],
                    y=first["y"],
                    side="top",
                )
            else:
                _add(
                    "Fab / Mechanical",
                    "low",
                    f"{', '.join(refs)} unconnected plated mounting holes",
                    f"{len(refs)} mounting holes ({', '.join(refs)}) are plated through-holes with no electrical net assigned.",
                    "Confirm whether plated barrels are intentional or switch to NPTH.",
                    refs=refs,
                    x=first["x"],
                    y=first["y"],
                    side="top",
                )

        # 2. Hidden reference designators on placed active/passive parts
        hidden_refs = []
        for fp in fps:
            r = fp["r"]
            if not r or r.startswith(("TP", "FID", "LOGO", "H", "MH")) or fp.get("dnp"):
                continue
            ri = fp.get("ri")
            if ri and ri[3] == 1:
                hidden_refs.append(fp)
        if hidden_refs:
            refs = [f["r"] for f in hidden_refs]
            first = hidden_refs[0]
            _add(
                "Silkscreen",
                "med",
                f"Hidden silkscreen refdes: {', '.join(refs[:6])}{'…' if len(refs) > 6 else ''}",
                f"{len(refs)} populated component(s) have Reference silkscreen hidden ({', '.join(refs)}), making bench inspection and rework harder.",
                "Unhide Reference silkscreen on populated components unless intentionally omitted for density.",
                refs=refs,
                x=first["x"],
                y=first["y"],
                side="top" if first["s"] == 0 else "bottom",
            )

        # 3. Logo / silkscreen graphics overlapping exposed solder pads
        logos = [fp for fp in fps if fp.get("lp")]
        for lg in logos:
            lg_side = lg["s"]
            overlaps: list[tuple[str, str, float, float]] = []
            for fp in fps:
                if fp["r"] == lg["r"]:
                    continue
                for p in fp["p"]:
                    if p[1] == 2:  # NPTH
                        continue
                    # PTH pads appear on both sides; SMD only on footprint side
                    if p[1] == 0 and fp["s"] != lg_side:
                        continue
                    px, py = float(p[3]), float(p[4])
                    for poly in lg["lp"]:
                        if _point_in_poly(px, py, poly):
                            overlaps.append((fp["r"], str(p[0]), px, py))
                            break
            if overlaps:
                target_ref, target_pad, ox, oy = overlaps[0]
                _add(
                    "Silkscreen",
                    "med",
                    f"{lg['r']} overlaps {target_ref} pad {target_pad}",
                    f"Silkscreen graphic {lg['r']} crosses directly over exposed solder pad {target_ref}.{target_pad} at ({ox:.1f}, {oy:.1f}) mm. Fab solder-mask clipping will cut through the artwork.",
                    f"Shift {lg['r']} clear of {target_ref}'s pads.",
                    refs=[lg["r"], target_ref],
                    x=ox,
                    y=oy,
                    side="top" if lg_side == 0 else "bottom",
                )

        # 4. Through-hole connectors on thick boards (> 2.2 mm)
        if thickness >= 2.2:
            th_conns = [
                fp for fp in fps
                if fp["r"].upper().startswith(("J", "P"))
                and any(p[1] == 1 for p in fp["p"])
            ]
            if th_conns:
                refs = [f["r"] for f in th_conns]
                first = th_conns[0]
                _add(
                    "Assembly / DFM",
                    "high",
                    f"Through-hole connector {', '.join(refs)} on {thickness} mm board",
                    f"{', '.join(refs)} uses plated through-hole pins on a {thickness} mm thick board. Standard 1.6 mm-rated headers (e.g. 3.4 mm tails) leave very small pin protrusion for fillet formation and barrel fill.",
                    "Verify connector tail length against PCB thickness + tolerance, or consider an SMT header.",
                    refs=refs,
                    x=first["x"],
                    y=first["y"],
                    side="top" if first["s"] == 0 else "bottom",
                )

        # 5. Missing MPN on populated electrical components
        missing_mpn = []
        for fp in fps:
            r = fp["r"]
            if not r or r.startswith(("TP", "FID", "LOGO", "H", "MH")) or fp.get("dnp"):
                continue
            if all(p[1] == 2 for p in fp["p"]):  # purely mechanical NPTH
                continue
            b = fp.get("b")
            if not b or not b[1]:
                missing_mpn.append(fp)
        if missing_mpn:
            refs = [f["r"] for f in missing_mpn]
            first = missing_mpn[0]
            _add(
                "BOM",
                "med",
                f"{len(refs)} populated part(s) missing MPN",
                f"No MPN / Manufacturer_Part_Number field found on: {', '.join(refs[:12])}{'…' if len(refs) > 12 else ''}.",
                "Populate MPN and Manufacturer fields before generating turnkey assembly packages.",
                refs=refs[:10],
                x=first["x"],
                y=first["y"],
                side="xray",
            )

        # 6. Decoupling cap pad disconnected from copper pour (zone_connect == 0)
        zc0_caps = []
        for fp in fps:
            if fp["r"].upper().startswith("C") and not fp.get("dnp"):
                if any(p[11] == 0 and "GND" in p[9].upper() for p in fp["p"] if len(p) > 11):
                    zc0_caps.append(fp)
        if zc0_caps:
            refs = [f["r"] for f in zc0_caps]
            first = zc0_caps[0]
            _add(
                "Layout",
                "low",
                f"{', '.join(refs)} GND pad has zone_connect=0",
                f"Capacitor(s) {', '.join(refs)} have zone_connect=0 (no direct pour connection) on a GND pad, which can enlarge the decoupling return loop.",
                "Verify whether isolated return routing is intentional; otherwise allow thermal/solid pour connection.",
                refs=refs,
                nets=["GND"],
                x=first["x"],
                y=first["y"],
                side="top" if first["s"] == 0 else "bottom",
            )

        # 7. Silkscreen revision text disagrees with PCB title-block revision
        pcb_rev = str(pcb.get("rev") or "").strip()
        pcb_rev_norm = _norm_rev(pcb_rev) if pcb_rev else ""
        for gt in pcb.get("texts", []):
            side, txt, gx, gy = gt[0], str(gt[1]), float(gt[2]), float(gt[3])
            m = _SILK_REV_RE.search(txt)
            if not m:
                continue
            silk_rev = (m.group(1) or m.group(2) or "").strip()
            silk_rev_norm = _norm_rev(silk_rev)
            if not silk_rev_norm:
                continue
            if not pcb_rev_norm:
                _add(
                    "Documentation",
                    "low",
                    f"PCB title-block revision blank (silkscreen says {m.group(0).strip()})",
                    f"Board silkscreen text '{txt.strip()}' shows revision '{m.group(0).strip()}', but the KiCad PCB title block revision is empty.",
                    "Set the board title-block revision (or ${REVISION} project text variable) to match the silkscreen.",
                    x=gx,
                    y=gy,
                    side="top" if side == 0 else "bottom",
                )
                break
            if silk_rev_norm != pcb_rev_norm:
                _add(
                    "Documentation",
                    "med",
                    f"Revision mismatch: title block Rev {pcb_rev} vs silkscreen {m.group(0).strip()}",
                    f"KiCad PCB title block specifies revision '{pcb_rev}', but board silkscreen text '{txt.strip()}' says '{m.group(0).strip()}'. Fab drawings, BOM exports, and physical silkscreen will disagree.",
                    "Update the PCB title block (or ${REVISION} text variable) and silkscreen so both report the same revision.",
                    x=gx,
                    y=gy,
                    side="top" if side == 0 else "bottom",
                )
                break

    # 7. Template placeholder text boxes on schematic sheets
    if sch:
        for sheet in sch.get("sheets", []):
            placeholders = [
                tb[0] for tb in sheet.get("tboxes", [])
                if "example text for" in tb[0].lower()
            ]
            if placeholders:
                _add(
                    "Schematic",
                    "low",
                    f"Template placeholder notes on sheet [{sheet['id']}] {sheet['name']}",
                    f"Found {len(placeholders)} leftover template box(es) ('Example text for ...') on {sheet['file']}.",
                    "Remove unused template boxes before production release.",
                    sheet=sheet["id"],
                )
            # kicad-project-template keeps a page for the block diagram and says so until there is one
            if any("diagram: not drawn yet" in str(t[0]).lower() for t in sheet.get("texts", [])):
                _add(
                    "Schematic",
                    "low",
                    f"Block diagram not drawn yet on sheet [{sheet['id']}] {sheet['name']}",
                    f"{sheet['file']} still holds the template's note instead of the diagram.",
                    "Describe the diagram and draw it with hw/tools/archdiagram.py, or remove the page.",
                    sheet=sheet["id"],
                )

    # 8. Stale SPICE or Physics study records
    if spice and spice.get("present"):
        stale = [c["name"] for c in spice.get("circuits", []) if not c.get("fresh")]
        if stale:
            _add(
                "Provenance",
                "low",
                f"Stale SPICE study record(s): {', '.join(stale)}",
                "One or more kicad-spice study records were generated from an older schematic SHA-256.",
                "Re-run `kicad-spice run` if schematic connectivity or part values changed.",
            )
    if physics and physics.get("present"):
        stale = [c["check"] for c in physics.get("checks", []) if not c.get("fresh")]
        if stale:
            _add(
                "Provenance",
                "low",
                f"Stale physics study record(s): {', '.join(stale)}",
                "One or more kicad-physics records were generated from an older .kicad_pcb SHA-256.",
                "Re-run `kicad-physics all` after final copper edits.",
            )

    return findings
