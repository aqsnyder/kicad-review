"""Multi-layer KiCad PCB parser (copper, stackup, drills, silkscreen, 3D heights)."""

from __future__ import annotations

import glob
import math
import os
import re
from pathlib import Path
from typing import Any

from .sexpr import (
    child,
    children,
    dp_simplify,
    is_hidden,
    parse_sexpr,
    rd,
    sample_arc,
    text_style,
    xform_pcb,
)

_VAR_RE = re.compile(r"\$\{([^}]+)\}")

_LAYER_COLORS = {
    "F.Cu": "#e53935",
    "B.Cu": "#2196f3",
    "In1.Cu": "#f59e0b",
    "In2.Cu": "#10b981",
    "In3.Cu": "#a855f7",
    "In4.Cu": "#ec4899",
    "In5.Cu": "#06b6d4",
    "In6.Cu": "#84cc16",
}

_MASK_COLORS = {
    "black": "#1a1d21",
    "matte black": "#1a1d21",
    "green": "#14452f",
    "red": "#5c1719",
    "blue": "#163059",
    "white": "#e5e7eb",
    "yellow": "#856914",
    "purple": "#3b1d5a",
}

_SILK_COLORS = {
    "white": "#f4f7fb",
    "yellow": "#f5d042",
    "black": "#111827",
    "blue": "#60a5fa",
    "green": "#4ade80",
    "red": "#f87171",
}


def _expand_vars(text: str, vars_map: dict[str, str]) -> str:
    return _VAR_RE.sub(lambda m: vars_map.get(m.group(1), m.group(0)), text)


def _drill_width(node: list[Any] | None) -> float:
    """Width of a hole. A slot, `(drill oval W H)`, counts by its narrow side; an offset alone is no hole."""
    sizes = [float(v) for v in (node or [])[1:] if isinstance(v, str) and v != "oval"]
    return min(sizes) if sizes else 0.0


def _slot_size(node: list[Any] | None) -> list[int | float] | None:
    """[width, height] of an oval hole, None for a round one."""
    if not node or len(node) < 4 or node[1] != "oval" or not isinstance(node[3], str):
        return None
    return [rd(node[2]), rd(node[3])]


def _strip_net_prefix(name: str) -> str:
    """Shorten single-sheet hierarchical prefixes like /Sheet/NET -> NET when unambiguous."""
    if name.startswith("/") and name.count("/") >= 2:
        return name.rsplit("/", 1)[-1]
    return name


_STEP_CP_RE = re.compile(
    r"#(\d+)\s*=\s*CARTESIAN_POINT\s*\([^,]*,\s*\(\s*([-0-9.eE+]+)\s*,\s*([-0-9.eE+]+)\s*,\s*([-0-9.eE+]+)\s*\)"
)
_STEP_VP_RE = re.compile(r"VERTEX_POINT\s*\([^,]*,\s*#(\d+)\s*\)")


def _model_path(raw: str, proj_dir: Path) -> Path | None:
    """The STEP file behind a footprint's model entry, in the project or in KiCad's own library."""
    raw = raw.replace("${KIPRJMOD}", str(proj_dir)).replace("\\", "/")
    m = re.match(r"\$\{(KICAD\d*_3DMODEL_DIR|KISYS3DMOD)\}/(.*)", raw)
    if m:
        cands = [Path(folder) / m.group(2) for folder in _library_model_dirs(m.group(1))]
    elif "${" in raw:
        return None
    else:
        cands = [Path(raw) if Path(raw).is_absolute() else proj_dir / raw]
    for path in cands:
        # Footprints that name a .wrl have the same model as .step beside it
        for p in (path, path.with_suffix(".step"), path.with_suffix(".stp")):
            if p.suffix.lower() in (".step", ".stp") and p.is_file():
                return p
    return None


def _library_model_dirs(var: str) -> list[str]:
    """Where KiCad's 3D models lie: the variable itself, its siblings, then the usual install folders."""
    found = [os.environ[var]] if os.environ.get(var) else []
    found += [v for k, v in sorted(os.environ.items()) if re.fullmatch(r"KICAD\d+_3DMODEL_DIR", k) and v]
    for pattern in (
        "/usr/share/kicad/3dmodels",
        "/usr/local/share/kicad/3dmodels",
        "/Applications/KiCad*/KiCad.app/Contents/SharedSupport/3dmodels",
        "C:/Program Files/KiCad/*/share/kicad/3dmodels",
    ):
        found += sorted(glob.glob(pattern), reverse=True)
    return list(dict.fromkeys(found))


def _step_model_dims_mm(
    step_path: Path,
    rot: tuple[float, float, float],
    off: tuple[float, float, float],
    cache: dict[Path, list[tuple[float, float, float]] | None],
) -> tuple[float, float, float] | None:
    """Extract real (w, d, h_above_board) in mm from a local ISO-10303-21 STEP file's VERTEX_POINTs."""
    key = step_path.resolve()
    if key not in cache:
        try:
            if not key.is_file() or key.stat().st_size > 12 * 1024 * 1024:
                cache[key] = None
            else:
                txt = key.read_text(encoding="utf-8", errors="replace")
                scale = 25.4 if "CONVERSION_BASED_UNIT('INCH'" in txt.upper() else 1.0
                cps = {
                    int(m.group(1)): (
                        float(m.group(2)) * scale,
                        float(m.group(3)) * scale,
                        float(m.group(4)) * scale,
                    )
                    for m in _STEP_CP_RE.finditer(txt)
                }
                vids = {int(m.group(1)) for m in _STEP_VP_RE.finditer(txt)}
                pts = [cps[i] for i in vids if i in cps]
                cache[key] = pts if len(pts) >= 4 else None
        except OSError:
            cache[key] = None

    pts = cache.get(key)
    if not pts:
        return None

    rx, ry, rz = (math.radians(a) for a in rot)
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    ox, oy, oz = off

    min_x = min_y = min_z = 1e9
    max_x = max_y = max_z = -1e9
    for x, y, z in pts:
        if rx:
            y, z = y * cx - z * sx, y * sx + z * cx
        if ry:
            x, z = x * cy + z * sy, -x * sy + z * cy
        if rz:
            x, y = x * cz - y * sz, x * sz + y * cz
        x += ox
        y += oy
        z += oz
        if x < min_x: min_x = x
        if x > max_x: max_x = x
        if y < min_y: min_y = y
        if y > max_y: max_y = y
        if z < min_z: min_z = z
        if z > max_z: max_z = z

    w = max_x - min_x
    d = max_y - min_y
    # For through-hole parts with solder tails protruding below z=0, take the main body height above board
    h_above = max(max_z, -min_z) if (min_z < -0.5 and max_z > 0.5) else (max_z - min_z)
    return (w, d, h_above)


def _estimate_3d_part(ref: str, lib: str, val: str, pads: list[Any], bw: float, bh: float) -> dict[str, Any]:
    """Estimate realistic 3D package height, shape, and color for procedural 3D view."""
    lu = f"{lib} {val}".lower()
    r = ref.upper()
    if r.startswith(("TP", "FID", "LOGO", "H")) or any(
        k in lu for k in ("tag-connect", "tc2030", "solderwire", "solderjumper", "testpoint", "fiducial", "mountinghole")
    ):
        return {"h": 0.0, "kind": "none", "col": "#d4af37"}
    if r.startswith("U") and all(p[1] == 2 for p in pads):
        # Optical lens or purely mechanical NPTH assembly
        return {"h": 6.4, "kind": "lens", "col": "#bae6fd"}
    if r.startswith("MP") or "smsi" in lu or "standoff" in lu or "nut" in lu:
        return {"h": 1.6, "kind": "cyl", "col": "#cbd5e1"}
    if r.startswith("K") or "relay" in lu:
        return {"h": 5.6, "kind": "relay", "col": "#e5e7eb"}
    if (r.startswith(("SW", "S")) and not r.startswith("SH")) or any(k in lu for k in ("tl3305", "tact", "switch", "pushbutton")):
        return {"h": 1.8, "kind": "sw", "col": "#cbd5e1"}
    if r.startswith("FB") or ("ferrite" in lu and max(bw, bh) <= 3.5):
        return {"h": 0.85, "kind": "res", "col": "#2b303a"}
    if r.startswith("F") and not r.startswith(("FB", "FID")):
        if any(k in lu for k in ("caprr", "radial", "ahef", "ptc", "polyfuse")):
            return {"h": rd(max(6.0, min(12.5, max(bw, bh) * 0.72)), 2), "kind": "fuse", "col": "#d97706"}
        return {"h": 1.1, "kind": "res", "col": "#cbd5e1"}
    if r.startswith("J") or "xh" in lu or "jst" in lu or "conn" in lu or "header" in lu or "usb" in lu or "chigori" in lu:
        return {"h": 6.1 if "xh" in lu else 5.2, "kind": "conn", "col": "#f1f5f9"}
    if r.startswith("D") and ("led" in lu or "sfh" in lu or "oslon" in lu):
        return {"h": 2.4, "kind": "led", "col": "#e2e8f0"}
    if r.startswith("Q") or "powerpak" in lu or "so-8" in lu or "dfn" in lu or "qfn" in lu:
        return {"h": 1.1, "kind": "ic", "col": "#272b33"}
    if r.startswith(("IC", "U")) or "sot-" in lu or "soic" in lu or "tssop" in lu or "nud" in lu:
        return {"h": 1.2, "kind": "ic", "col": "#252932"}
    if r.startswith(("CR", "D")) or "sod-" in lu or "sma" in lu or "smb" in lu or "smc" in lu or "diom" in lu:
        return {"h": 2.2 if max(bw, bh) >= 5.0 else 1.15, "kind": "diode", "col": "#262a33"}
    if r.startswith("C"):
        if any(k in lu for k in ("capae", "electrolytic", "cp_elec", "cp_radial")) or (
            max(bw, bh) >= 5.0 and abs(bw - bh) <= 0.8
        ):
            m_h = re.search(r"capae\d+x(\d{3,4})", lu)
            ecap_h = rd(int(m_h.group(1)) / 100.0, 2) if m_h else rd(max(4.5, min(10.5, min(bw, bh) * 0.92)), 2)
            return {"h": max(3.5, min(14.0, ecap_h)), "kind": "ecap", "col": "#cbd5e1"}
        return {"h": 0.85 if max(bw, bh) < 2.2 else 1.3, "kind": "cap", "col": "#b4834c"}
    if r.startswith(("R", "RT")):
        return {"h": 0.65 if max(bw, bh) < 2.2 else (1.5 if max(bw, bh) >= 5.0 else 0.75), "kind": "res", "col": "#1f242c"}
    if r.startswith("L"):
        if max(bw, bh) <= 2.2:
            return {"h": 0.85, "kind": "res", "col": "#2b303a"}
        return {"h": rd(max(2.0, min(7.0, min(bw, bh) * 0.52)), 2), "kind": "ind", "col": "#383e48"}
    return {"h": 1.0, "kind": "box", "col": "#3b4252"}


def _edge_cuts(
    node: list[Any], prefix: str, at: tuple[float, float, float] = (0.0, 0.0, 0.0)
) -> list[list[Any]]:
    """Edge.Cuts shapes of the board ("gr_") or of a footprint ("fp_") as lines and three-point arcs."""
    edges: list[list[Any]] = []

    def _pt(x: float | str, y: float | str) -> tuple[int | float, int | float]:
        bx, by = xform_pcb(at[0], at[1], at[2], float(x), float(y))
        return rd(bx), rd(by)

    def _closed(pts: list[tuple[float, float]]) -> None:
        for a, b in zip(pts, pts[1:] + pts[:1]):
            edges.append(["L", *_pt(*a), *_pt(*b)])

    for item in node[1:]:
        if not isinstance(item, list) or not item or not str(item[0]).startswith(prefix):
            continue
        lay = child(item, "layer")
        if not lay or lay[1] != "Edge.Cuts":
            continue
        kind = item[0][len(prefix):]
        s, m, e, c = (child(item, k) for k in ("start", "mid", "end", "center"))
        if kind == "line" and s and e:
            edges.append(["L", *_pt(s[1], s[2]), *_pt(e[1], e[2])])
        elif kind == "arc" and s and m and e:
            edges.append(["A", *_pt(s[1], s[2]), *_pt(m[1], m[2]), *_pt(e[1], e[2])])
        elif kind == "rect" and s and e:
            (x1, x2), (y1, y2) = sorted((float(s[1]), float(e[1]))), sorted((float(s[2]), float(e[2])))
            rad = child(item, "radius")
            r = min(float(rad[1]), (x2 - x1) / 2, (y2 - y1) / 2) if rad else 0.0
            if r <= 0:
                _closed([(x1, y1), (x2, y1), (x2, y2), (x1, y2)])
                continue
            c = r * (1 - math.sqrt(0.5))  # how far the middle of a rounded corner lies inside its two sides
            corners = [
                ((x1, y1 + r), (x1 + c, y1 + c), (x1 + r, y1)),
                ((x2 - r, y1), (x2 - c, y1 + c), (x2, y1 + r)),
                ((x2, y2 - r), (x2 - c, y2 - c), (x2 - r, y2)),
                ((x1 + r, y2), (x1 + c, y2 - c), (x1, y2 - r)),
            ]
            for (start, mid, end), (after, _, _) in zip(corners, corners[1:] + corners[:1]):
                edges.append(["A", *_pt(*start), *_pt(*mid), *_pt(*end)])
                edges.append(["L", *_pt(*end), *_pt(*after)])
        elif kind == "circle" and c and e:
            x, y = float(c[1]), float(c[2])
            r = math.hypot(float(e[1]) - x, float(e[2]) - y)
            edges.append(["A", *_pt(x - r, y), *_pt(x, y - r), *_pt(x + r, y)])
            edges.append(["A", *_pt(x + r, y), *_pt(x, y + r), *_pt(x - r, y)])
        elif kind == "poly" and child(item, "pts"):
            _closed([(float(p[1]), float(p[2])) for p in children(child(item, "pts"), "xy")])
    return edges


def _edge_points(edge: list[Any]) -> list[tuple[float, float]]:
    """Points along one Edge.Cuts shape: a line's two ends, or an arc followed in short steps."""
    if edge[0] == "A":
        return sample_arc(edge[1], edge[2], edge[3], edge[4], edge[5], edge[6], segments=24)
    return [(float(edge[1]), float(edge[2])), (float(edge[3]), float(edge[4]))]


def _outline_rings(edges: list[list[Any]]) -> list[list[tuple[float, float]]]:
    """Stitch Edge.Cuts segments/arcs into closed rings: one per board, panel piece or cut-out."""
    segs = [_edge_points(e) for e in edges]

    used = [False] * len(segs)
    rings: list[list[tuple[float, float]]] = []
    for first in range(len(segs)):
        if used[first]:
            continue
        chain: list[tuple[float, float]] = list(segs[first])
        used[first] = True
        while True:
            end = chain[-1]
            # A ring that has come back to its start is complete, however near the next one is
            if len(chain) >= 4 and math.hypot(end[0] - chain[0][0], end[1] - chain[0][1]) <= 0.05:
                break
            best_i = -1
            best_d = 1e9
            best_rev = False
            for i, s in enumerate(segs):
                if used[i]:
                    continue
                d0 = math.hypot(s[0][0] - end[0], s[0][1] - end[1])
                d1 = math.hypot(s[-1][0] - end[0], s[-1][1] - end[1])
                if d0 < best_d:
                    best_d, best_i, best_rev = d0, i, False
                if d1 < best_d:
                    best_d, best_i, best_rev = d1, i, True
            if best_i == -1 or best_d > 1.5:
                break
            used[best_i] = True
            pts = list(reversed(segs[best_i])) if best_rev else segs[best_i]
            chain.extend(pts[1:])
        ring = _clean_ring(chain)
        if len(ring) >= 3 and abs(_ring_area(ring)) > 0.01:
            rings.append(ring)
    return rings


def _clean_ring(chain: list[tuple[float, float]]) -> list[tuple[float, float]]:
    simp = dp_simplify(chain, eps=0.015)
    # Remove duplicate consecutive vertices and redundant closing vertex so triangulation stays clean
    clean: list[tuple[float, float]] = []
    for pt in simp:
        if not clean or math.hypot(pt[0] - clean[-1][0], pt[1] - clean[-1][1]) > 1e-3:
            clean.append(pt)
    if len(clean) >= 2 and math.hypot(clean[-1][0] - clean[0][0], clean[-1][1] - clean[0][1]) <= 1e-3:
        clean.pop()
    return clean


def _ring_area(ring: list[tuple[float, float]]) -> float:
    """Signed area of a closed ring in mm2."""
    return 0.5 * sum(
        a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:] + ring[:1])
    )


def _inside_ring(pt: tuple[float, float], ring: list[tuple[float, float]]) -> bool:
    x, y = pt
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def _board_pieces(edges: list[list[Any]]) -> list[list[list[list[int | float]]]]:
    """Every piece of board as [outline, cut-out, ...], the largest piece first.

    One file may hold several boards (a panel, a set of small ones), and a board may have holes milled in it.
    A ring inside an odd number of others is a cut-out of the smallest one around it.
    """
    rings = sorted(_outline_rings(edges), key=lambda r: -abs(_ring_area(r)))
    pieces: list[list[list[tuple[float, float]]]] = []
    owner: dict[int, int] = {}
    for i, ring in enumerate(rings):
        around = [j for j in range(i) if _inside_ring(ring[0], rings[j])]
        if len(around) % 2 and around[-1] in owner:
            pieces[owner[around[-1]]].append(ring)
        else:
            owner[i] = len(pieces)
            pieces.append([ring])
    return [[[[rd(x, 2), rd(y, 2)] for x, y in ring] for ring in piece] for piece in pieces]


def _printed_reference(node: list[Any], fx: float, fy: float, fang: float) -> list[Any] | None:
    """Where a part's reference is printed: [x, y, angle, 1 if it isn't, size, across, along, bold].

    It isn't where it is hidden, and neither where it stands on another layer: test points often keep theirs on Fab.
    """
    at = child(node, "at")
    if not at:
        return None
    layer = child(node, "layer")
    x, y = xform_pcb(fx, fy, fang, float(at[1]), float(at[2]))
    ang = rd(at[3], 0) if len(at) > 3 else 0
    free = child(node, "unlocked")
    if 90 < ang % 360 <= 270 and not (free and free[1:] == ["yes"]):
        ang = (ang + 180) % 360  # KiCad keeps a part's texts upright
    printed = layer is not None and "SilkS" in layer[1] and not is_hidden(node)
    return [rd(x, 2), rd(y, 2), ang, 0 if printed else 1, *text_style(node)[:4]]


def _footprint_drawing(fp: list[Any]) -> list[Any]:
    """Silkscreen and fabrication lines of one footprint, in its own coordinates and in an order of their own."""
    tpl: list[Any] = []
    for item in fp[2:]:
        if not isinstance(item, list) or not item:
            continue
        k = item[0]
        gl_node = child(item, "layer")
        if not gl_node:
            continue
        gl = gl_node[1]
        if gl not in ("F.SilkS", "B.SilkS", "F.Fab", "B.Fab"):
            continue
        gkind = 0 if "SilkS" in gl else 1
        if k == "fp_line":
            s, e = child(item, "start"), child(item, "end")
            if s and e:
                tpl.append(["L", gkind, rd(s[1]), rd(s[2]), rd(e[1]), rd(e[2])])
        elif k == "fp_rect":
            s, e = child(item, "start"), child(item, "end")
            if s and e:
                tpl.append(["R", gkind, rd(s[1]), rd(s[2]), rd(e[1]), rd(e[2])])
        elif k == "fp_circle":
            c, e = child(item, "center"), child(item, "end")
            if c and e:
                r = math.hypot(float(e[1]) - float(c[1]), float(e[2]) - float(c[2]))
                tpl.append(["C", gkind, rd(c[1]), rd(c[2]), rd(r)])
        elif k == "fp_arc":
            s, m, e = child(item, "start"), child(item, "mid"), child(item, "end")
            if s and m and e:
                tpl.append(["A", gkind, rd(s[1]), rd(s[2]), rd(m[1]), rd(m[2]), rd(e[1]), rd(e[2])])
        elif k == "fp_poly":
            pts_node = child(item, "pts")
            if pts_node and gkind == 0:
                raw = [(float(pt[1]), float(pt[2])) for pt in pts_node[1:] if isinstance(pt, list) and pt[0] == "xy"]
                simp = dp_simplify(raw, eps=0.025)
                if len(simp) >= 3:
                    flat: list[int | float] = []
                    for u, v in simp:
                        flat.extend([rd(u, 2), rd(v, 2)])
                    tpl.append(["F", 0, flat])
    return sorted(tpl, key=repr)


def parse_pcb(
    pcb_path: Path,
    text_vars: dict[str, str] | None = None,
    bom_parts: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Parse a KiCad .kicad_pcb file into a compact multi-layer review model."""
    tree = parse_sexpr(pcb_path.read_text(encoding="utf-8", errors="replace"))
    bom_map = bom_parts or {}

    # Title block + vars
    tb = child(tree, "title_block")
    rev = ""
    date = ""
    title = pcb_path.stem
    if tb:
        if child(tb, "rev") and len(child(tb, "rev")) > 1:
            rev = child(tb, "rev")[1]
        if child(tb, "date") and len(child(tb, "date")) > 1:
            date = child(tb, "date")[1]
        if child(tb, "title") and len(child(tb, "title")) > 1:
            title = child(tb, "title")[1]
    vars_map = dict(text_vars or {})
    if rev and "${" not in rev and "REVISION" not in vars_map:
        vars_map["REVISION"] = rev
    if date and "${" not in date and "RELEASE_DATE" not in vars_map:
        vars_map["RELEASE_DATE"] = date
    rev = _expand_vars(rev, vars_map) if rev else vars_map.get("REVISION", "")
    date = _expand_vars(date, vars_map) if date else vars_map.get("RELEASE_DATE", "")

    # Copper layers from (layers ...)
    copper_layers: list[dict[str, Any]] = []
    layers_node = child(tree, "layers")
    if layers_node:
        for item in layers_node[1:]:
            if isinstance(item, list) and len(item) >= 3 and item[1].endswith(".Cu"):
                lname = item[1]
                copper_layers.append(
                    {
                        "id": len(copper_layers),
                        "name": lname,
                        "type": item[2],
                        "color": _LAYER_COLORS.get(lname, "#94a3b8"),
                    }
                )
    if not copper_layers:
        copper_layers = [
            {"id": 0, "name": "F.Cu", "type": "signal", "color": _LAYER_COLORS["F.Cu"]},
            {"id": 1, "name": "B.Cu", "type": "signal", "color": _LAYER_COLORS["B.Cu"]},
        ]
    layer_idx = {l["name"]: l["id"] for l in copper_layers}

    # Stackup details (thickness, core material, soldermask color, finish)
    thickness_mm = 1.6
    gen = child(tree, "general")
    if gen and child(gen, "thickness"):
        thickness_mm = float(child(gen, "thickness")[1])

    mask_color_name = "Green"
    silk_color_name = "White"
    finish_name = ""
    core_material = "FR4"
    stackup_layers: list[dict[str, Any]] = []

    setup = child(tree, "setup")
    stackup = child(setup, "stackup") if setup else None
    if stackup:
        fin = child(stackup, "copper_finish")
        if fin and len(fin) > 1:
            finish_name = fin[1]
        total_t = 0.0
        for sl in children(stackup, "layer"):
            sl_name = sl[1] if len(sl) > 1 else ""
            sl_type = child(sl, "type")[1] if child(sl, "type") else ""
            sl_thick = float(child(sl, "thickness")[1]) if child(sl, "thickness") else 0.0
            sl_mat = child(sl, "material")[1] if child(sl, "material") else ""
            sl_col = child(sl, "color")[1] if child(sl, "color") else ""
            total_t += sl_thick
            if "Mask" in sl_name and sl_col:
                mask_color_name = sl_col
            if "Silk" in sl_name and sl_col:
                silk_color_name = sl_col
            if sl_type in ("core", "prepreg") and sl_mat:
                if "alumin" in sl_mat.lower() or "metal" in sl_mat.lower() or "ims" in sl_mat.lower():
                    core_material = sl_mat
                elif core_material == "FR4":
                    core_material = sl_mat
            stackup_layers.append(
                {
                    "name": sl_name,
                    "type": sl_type,
                    "thickness": rd(sl_thick, 3),
                    "material": sl_mat,
                    "color": sl_col,
                }
            )
        if total_t > 0.2:
            thickness_mm = rd(total_t, 2)

    mask_hex = _MASK_COLORS.get(mask_color_name.lower(), "#14452f")
    silk_hex = _SILK_COLORS.get(silk_color_name.lower(), "#f4f7fb")
    is_metal_core = any(k in core_material.lower() for k in ("alumin", "metal", "ims", "copper core"))

    # Nets (KiCad 6-9 top-level integer table + KiCad 10+ inline string net names)
    nets_raw: dict[int, str] = {}
    for item in children(tree, "net"):
        if len(item) >= 3:
            try:
                nets_raw[int(item[1])] = str(item[2])
            except (ValueError, TypeError):
                pass

    # Collect all full net names so single-sheet prefix shortening stays collision-free
    all_full_nets: set[str] = set(nets_raw.values())
    if not nets_raw:
        for tag in ("segment", "arc", "via", "zone"):
            for item in children(tree, tag):
                n = child(item, "net")
                if n and len(n) >= 2:
                    all_full_nets.add(str(n[2] if len(n) >= 3 else n[1]))
                nn = child(item, "net_name")
                if nn and len(nn) >= 2:
                    all_full_nets.add(str(nn[1]))
        for fp in children(tree, "footprint"):
            for p in children(fp, "pad"):
                pn = child(p, "net")
                if pn and len(pn) >= 2:
                    all_full_nets.add(str(pn[2] if len(pn) >= 3 else pn[1]))

    short_counts: dict[str, int] = {}
    for full in all_full_nets:
        if not full:
            continue
        sh = _strip_net_prefix(full)
        short_counts[sh] = short_counts.get(sh, 0) + 1

    short_by_full: dict[str, str] = {}
    for full in all_full_nets:
        sh = _strip_net_prefix(full)
        short_by_full[full] = sh if (full and short_counts.get(sh, 0) == 1) else full

    short_names: dict[int, str] = {nid: short_by_full.get(full, full) for nid, full in nets_raw.items()}

    def _resolve_net(net_node: list[Any] | None, net_name_node: list[Any] | None = None) -> str:
        if net_node and len(net_node) >= 2:
            if len(net_node) >= 3:
                try:
                    nid = int(net_node[1])
                    if nid in short_names:
                        return short_names[nid]
                except (ValueError, TypeError):
                    pass
                raw = str(net_node[2])
                return short_by_full.get(raw, _strip_net_prefix(raw))
            if nets_raw:
                try:
                    nid = int(net_node[1])
                    if nid in short_names:
                        return short_names[nid]
                except (ValueError, TypeError):
                    pass
            raw = str(net_node[1])
            return short_by_full.get(raw, _strip_net_prefix(raw))
        if net_name_node and len(net_name_node) >= 2:
            raw = str(net_name_node[1])
            return short_by_full.get(raw, _strip_net_prefix(raw))
        return ""

    # Edge.Cuts
    edges = _edge_cuts(tree, "gr_")
    for fp in children(tree, "footprint"):
        at = child(fp, "at")
        if at:
            edges.extend(_edge_cuts(fp, "fp_", (float(at[1]), float(at[2]), float(at[3]) if len(at) > 3 else 0.0)))
    # An arc bulges beyond its three points, so the size is taken along it
    bxs: list[float] = [x for e in edges for x, _ in _edge_points(e)]
    bys: list[float] = [y for e in edges for _, y in _edge_points(e)]

    pieces = _board_pieces(edges)

    # Tracks (segments + arcs)
    tracks: list[list[Any]] = []
    for seg in children(tree, "segment"):
        s, e = child(seg, "start"), child(seg, "end")
        lay = child(seg, "layer")
        w = child(seg, "width")
        n = child(seg, "net")
        if not (s and e and lay and w and n):
            continue
        li = layer_idx.get(lay[1])
        if li is None:
            continue
        tracks.append(
            [li, _resolve_net(n), rd(w[1]), rd(s[1]), rd(s[2]), rd(e[1]), rd(e[2])]
        )
    for arc in children(tree, "arc"):
        s, m, e = child(arc, "start"), child(arc, "mid"), child(arc, "end")
        lay, w, n = child(arc, "layer"), child(arc, "width"), child(arc, "net")
        if not (s and m and e and lay and w and n):
            continue
        li = layer_idx.get(lay[1])
        if li is None:
            continue
        pts = sample_arc(float(s[1]), float(s[2]), float(m[1]), float(m[2]), float(e[1]), float(e[2]), 16)
        nname = _resolve_net(n)
        wv = rd(w[1])
        for i in range(len(pts) - 1):
            tracks.append([li, nname, wv, rd(pts[i][0]), rd(pts[i][1]), rd(pts[i + 1][0]), rd(pts[i + 1][1])])

    # Vias
    vias: list[list[Any]] = []
    for v in children(tree, "via"):
        at = child(v, "at")
        sz = child(v, "size")
        dr = child(v, "drill")
        n = child(v, "net")
        if at and sz and dr:
            nname = _resolve_net(n) if n else ""
            vias.append([nname, rd(at[1]), rd(at[2]), rd(sz[1]), rd(dr[1])])

    # Copper zones (including unconnected thermal pours, multi-layer zones, and teardrop fillets)
    zones: list[list[Any]] = []
    for z in children(tree, "zone"):
        attr = child(z, "attr")
        is_teardrop = 1 if (attr and any(isinstance(c, list) and c and c[0] == "teardrop" for c in attr[1:])) else 0
        lay_node = child(z, "layer")
        lays_node = child(z, "layers")
        default_li = layer_idx.get(lay_node[1]) if (lay_node and len(lay_node) > 1) else None
        if default_li is None and not lays_node:
            continue
        nname = _resolve_net(child(z, "net"), child(z, "net_name"))
        for fpoly in children(z, "filled_polygon"):
            fp_lay = child(fpoly, "layer")
            li = layer_idx.get(fp_lay[1]) if (fp_lay and len(fp_lay) > 1) else default_li
            if li is None:
                continue
            pts_node = child(fpoly, "pts")
            if not pts_node:
                continue
            raw = [(float(pt[1]), float(pt[2])) for pt in pts_node[1:] if isinstance(pt, list) and pt[0] == "xy"]
            # Fine tolerance preserves smooth curved clearances, thermal reliefs, and teardrops
            eps = 0.015 if len(raw) < 6000 else 0.03
            simp = dp_simplify(raw, eps=eps)
            if len(simp) >= 3:
                flat: list[int | float] = []
                for x, y in simp:
                    flat.extend([rd(x, 2), rd(y, 2)])
                zones.append([li, nname, flat, is_teardrop])

    # Board silkscreen texts
    gr_texts: list[list[Any]] = []
    for gt in children(tree, "gr_text"):
        lay = child(gt, "layer")
        at = child(gt, "at")
        if not lay or not at or lay[1] not in ("F.SilkS", "B.SilkS"):
            continue
        txt = _expand_vars(gt[1], vars_map)
        ang = rd(at[3], 0) if len(at) > 3 else 0
        gr_texts.append(
            [0 if lay[1] == "F.SilkS" else 1, txt, rd(at[1], 2), rd(at[2], 2), ang, *text_style(gt)[:4]]
        )

    # Board-level silkscreen graphics (lines, arcs, circles, rects, polygons)
    gr_silks: list[list[Any]] = []
    for item in tree[1:]:
        if not isinstance(item, list) or not item:
            continue
        tag = item[0]
        if tag not in ("gr_line", "gr_arc", "gr_circle", "gr_rect", "gr_poly"):
            continue
        lay = child(item, "layer")
        if not lay or lay[1] not in ("F.SilkS", "B.SilkS"):
            continue
        s_side = 0 if lay[1] == "F.SilkS" else 1
        if tag == "gr_line":
            s, e = child(item, "start"), child(item, "end")
            if s and e:
                gr_silks.append(["L", s_side, rd(s[1], 2), rd(s[2], 2), rd(e[1], 2), rd(e[2], 2)])
        elif tag == "gr_arc":
            s, m, e = child(item, "start"), child(item, "mid"), child(item, "end")
            if s and m and e:
                gr_silks.append(["A", s_side, rd(s[1], 2), rd(s[2], 2), rd(m[1], 2), rd(m[2], 2), rd(e[1], 2), rd(e[2], 2)])
        elif tag == "gr_circle":
            c, e = child(item, "center"), child(item, "end")
            if c and e:
                r = math.hypot(float(e[1]) - float(c[1]), float(e[2]) - float(c[2]))
                gr_silks.append(["C", s_side, rd(c[1], 2), rd(c[2], 2), rd(r, 2)])
        elif tag == "gr_rect":
            s, e = child(item, "start"), child(item, "end")
            if s and e:
                gr_silks.append(["R", s_side, rd(s[1], 2), rd(s[2], 2), rd(e[1], 2), rd(e[2], 2)])
        elif tag == "gr_poly":
            pts_node = child(item, "pts")
            if pts_node:
                raw = [(float(pt[1]), float(pt[2])) for pt in pts_node[1:] if isinstance(pt, list) and pt[0] == "xy"]
                simp = dp_simplify(raw, eps=0.025)
                if len(simp) >= 3:
                    flat = []
                    for x, y in simp:
                        flat.extend([rd(x, 2), rd(y, 2)])
                    gr_silks.append(["F", s_side, flat])

    # Footprints
    fp_tpls: dict[str, list[Any]] = {}
    footprints: list[dict[str, Any]] = []
    step_cache: dict[Path, list[tuple[float, float, float]] | None] = {}
    proj_dir = pcb_path.parent

    for fp in children(tree, "footprint"):
        lib_full = fp[1]
        lib = lib_full.split(":")[-1]
        lay_node = child(fp, "layer")
        side = 0 if (not lay_node or lay_node[1] == "F.Cu") else 1
        at = child(fp, "at")
        if not at:
            continue
        fx, fy = float(at[1]), float(at[2])
        fang = float(at[3]) if len(at) > 3 else 0.0

        ref = val = ""
        ri = None
        props_fp: dict[str, str] = {}
        for p in children(fp, "property"):
            if len(p) < 3:
                continue
            props_fp[p[1]] = p[2]
            if p[1] == "Reference":
                ref = p[2]
                ri = _printed_reference(p, fx, fy, fang)
            elif p[1] == "Value":
                val = p[2]

        # Older KiCad fp_text Reference/Value fallback
        if not ref:
            for ft in children(fp, "fp_text"):
                if len(ft) >= 3 and ft[1] == "reference":
                    ref = ft[2]
                    ri = _printed_reference(ft, fx, fy, fang)
                elif len(ft) >= 3 and ft[1] == "value" and not val:
                    val = ft[2]

        # Footprint template graphics (SilkS + Fab) + local body bbox for 3D
        lxs: list[float] = []
        lys: list[float] = []
        # Parts of one name can still differ: one on the back is mirrored, one may have been changed on the board
        tpl = [] if ref.startswith("LOGO") or "logo" in lib.lower() else _footprint_drawing(fp)
        tpl_key, n = lib, 2
        while fp_tpls.setdefault(tpl_key, tpl) != tpl:
            tpl_key, n = f"{lib}#{n}", n + 1

        # Gather body bounds from Fab (excluding tiny <0.4 mm Pin-1 polarity dots), with SilkS fallback before pads
        sxs: list[float] = []
        sys_: list[float] = []
        for item in fp[2:]:
            if not isinstance(item, list) or not item:
                continue
            gl_node = child(item, "layer")
            if not gl_node:
                continue
            gl_name = gl_node[1]
            if gl_name in ("F.Fab", "B.Fab"):
                txs, tys = lxs, lys
            elif gl_name in ("F.SilkS", "B.SilkS"):
                txs, tys = sxs, sys_
            else:
                continue
            if item[0] in ("fp_line", "fp_rect"):
                s, e = child(item, "start"), child(item, "end")
                if s and e:
                    txs.extend([float(s[1]), float(e[1])])
                    tys.extend([float(s[2]), float(e[2])])
            elif item[0] == "fp_circle":
                c, e = child(item, "center"), child(item, "end")
                if c and e:
                    r = math.hypot(float(e[1]) - float(c[1]), float(e[2]) - float(c[2]))
                    if r >= 0.4:
                        txs.extend([float(c[1]) - r, float(c[1]) + r])
                        tys.extend([float(c[2]) - r, float(c[2]) + r])
        has_fab_bounds = bool(lxs)

        # Preserve full silkscreen logo artwork at fine tolerance (0.025 mm / 0.01 mm precision)
        logo_polys: list[list[int | float]] | None = None
        if ref.startswith("LOGO") or "logo" in lib.lower():
            raw_polys = [
                it for it in children(fp, "fp_poly")
                if child(it, "layer") and child(it, "layer")[1] in ("F.SilkS", "B.SilkS")
            ]
            if raw_polys:
                logo_polys = []
                eps = 0.02 if len(raw_polys) <= 25 else 0.03
                for it in raw_polys:
                    pts_node = child(it, "pts")
                    if not pts_node:
                        continue
                    raw = [(float(pt[1]), float(pt[2])) for pt in pts_node[1:] if isinstance(pt, list) and pt[0] == "xy"]
                    simp = dp_simplify(raw, eps=eps)
                    if len(simp) >= 3:
                        flat = []
                        for u, v in simp:
                            bx, by = xform_pcb(fx, fy, fang, u, v)
                            flat.extend([rd(bx, 2), rd(by, 2)])
                        logo_polys.append(flat)

        # Pads
        pads: list[list[Any]] = []
        pad_lxs: list[float] = []
        pad_lys: list[float] = []
        for p in children(fp, "pad"):
            pnum, ptype, pshape = p[1], p[2], p[3]
            pat = child(p, "at")
            psize = child(p, "size")
            if not pat or not psize:
                continue
            players = child(p, "layers")
            if players and all(l.endswith(".Paste") for l in players[1:]):
                continue
            pdrill = child(p, "drill")
            pnet = child(p, "net")
            nname = _resolve_net(pnet) if pnet else ""
            lx_p, ly_p = float(pat[1]), float(pat[2])
            px, py = xform_pcb(fx, fy, fang, lx_p, ly_p)
            # KiCad writes a pad's angle on the board, not on its part, and leaves out 0
            pang = float(pat[3]) if len(pat) > 3 else 0.0
            pw, ph = float(psize[1]), float(psize[2])
            pad_lxs.append(lx_p)
            pad_lys.append(ly_p)
            if not has_fab_bounds:
                lxs.extend([lx_p - pw / 2, lx_p + pw / 2])
                lys.extend([ly_p - ph / 2, ly_p + ph / 2])

            tc = 0 if ptype == "smd" else (1 if ptype == "thru_hole" else 2)
            if pshape == "circle":
                sc = 1
            elif pshape == "custom":
                sc = 2
            elif pshape == "oval":
                sc = 3
            elif pshape == "roundrect":
                sc = 4
            else:
                sc = 0
            lm = 0
            if players:
                if "*.Cu" in players[1:]:
                    lm = (1 << len(copper_layers)) - 1
                else:
                    for lname in players[1:]:
                        if lname in layer_idx:
                            lm |= 1 << layer_idx[lname]
            zc_node = child(p, "zone_connect")
            zc = int(zc_node[1]) if zc_node and len(zc_node) > 1 else -1
            rr_node = child(p, "roundrect_rratio")
            rr = rd(rr_node[1], 2) if rr_node and len(rr_node) > 1 else 0.25

            pad_arr: list[Any] = [
                pnum, tc, sc, rd(px), rd(py), rd(pw), rd(ph), rd(pang, 0),
                rd(_drill_width(pdrill)), nname, lm, zc
            ]
            if pshape == "roundrect":
                pad_arr.append(rr)
            if pshape == "custom":
                prims = child(p, "primitives")
                if prims:
                    for pr in children(prims, "gr_poly"):
                        pts_node = child(pr, "pts")
                        if not pts_node:
                            continue
                        rad_p = math.radians(pang)
                        cp, sp = math.cos(rad_p), math.sin(rad_p)
                        flat = []
                        for pt in pts_node[1:]:
                            if isinstance(pt, list) and pt[0] == "xy":
                                u, v = float(pt[1]), float(pt[2])
                                flat.extend([rd(px + u * cp + v * sp), rd(py - u * sp + v * cp)])
                        if len(flat) >= 6:
                            pad_arr.append(flat)
                            break
            slot = _slot_size(pdrill)
            if slot:
                pad_arr.extend([None] * (13 - len(pad_arr)))
                pad_arr.append(slot)
            pads.append(pad_arr)

        if not has_fab_bounds and sxs and sys_:
            pad_w = (max(lxs) - min(lxs)) if lxs else 0.0
            pad_h = (max(lys) - min(lys)) if lys else 0.0
            silk_w = max(sxs) - min(sxs)
            silk_h = max(sys_) - min(sys_)
            if silk_w >= max(1.0, pad_w * 0.8) and silk_h >= max(1.0, pad_h * 0.8):
                lxs, lys = sxs, sys_
                has_fab_bounds = True

        bw = (max(lxs) - min(lxs)) if lxs else 2.0
        bh = (max(lys) - min(lys)) if lys else 2.0
        cx_loc = (max(lxs) + min(lxs)) / 2 if lxs else 0.0
        cy_loc = (max(lys) + min(lys)) / 2 if lys else 0.0
        bcx, bcy = xform_pcb(fx, fy, fang, cx_loc, cy_loc)

        # Merge BOM metadata from schematic + footprint properties
        sch_b = bom_map.get(ref, {})
        mpn = props_fp.get("MPN") or props_fp.get("Manufacturer_Part_Number") or sch_b.get("mpn", "")
        mfr = props_fp.get("Manufacturer") or props_fp.get("Manufacturer_Name") or sch_b.get("mfr", "")
        attr_node = child(fp, "attr")
        fp_dnp = bool(attr_node and ("dnp" in attr_node[1:] or "exclude_from_bom" in attr_node[1:]))
        dnp = fp_dnp or bool(sch_b.get("dnp", False))

        box3d = _estimate_3d_part(ref, lib_full, val, pads, bw, bh)
        if attr_node and "exclude_from_bom" in attr_node[1:] and not children(fp, "model"):
            # Nothing to buy and no model: contact fingers, test pads, net ties. They stay flat copper.
            box3d = {"h": 0.0, "kind": "none", "col": "#d4af37"}
        box3d.update({
            "w": rd(max(0.8, bw)),
            "d": rd(max(0.8, bh)),
            "cx": rd(bcx),
            "cy": rd(bcy),
            "fab": 1 if has_fab_bounds else 0,
        })

        # Auto-detect connector style (pinheader / circular / shrouded) and orientation (ra vs v)
        if box3d["kind"] == "conn":
            lu = f"{lib_full} {val}".lower()
            if "pinheader" in lu or "pin_header" in lu:
                box3d["style"] = "pinheader"
                box3d["h"] = 8.5
                box3d["col"] = "#1f242c"
                box3d["orient"] = "v"
            elif any(k in lu for k in ("chigori", "circular", "bnc", "sma", "m12", "m8")):
                box3d["style"] = "circ"
                box3d["h"] = rd(max(9.0, min(22.0, min(bw, bh) * 0.9)), 2)
                box3d["col"] = "#1e222a"
                box3d["orient"] = "v"
                box3d["gender"] = "m" if ("pinm" in lu or "male" in lu) else "f"
            else:
                is_ra_name = bool(
                    re.search(r"\bs\d+b[-_]?xh\b", lu)
                    or any(k in lu for k in ("rightangle", "right_angle", "horizontal", "side_entry", "usb", "rj45", "s4bxh"))
                )
                is_vert_name = any(k in lu for k in ("vertical", "53047", "b2b-xh", "b3b-xh", "b4b-xh"))
                pcx = sum(pad_lxs) / len(pad_lxs) if pad_lxs else cx_loc
                pcy = sum(pad_lys) / len(pad_lys) if pad_lys else cy_loc
                odx, ody = cx_loc - pcx, cy_loc - pcy
                off_dist = math.hypot(odx, ody)
                if not is_vert_name and (is_ra_name or (min(bw, bh) >= 4.0 and off_dist > 0.24 * min(bw, bh))):
                    box3d["orient"] = "ra"
                    # Snap mating direction to dominant local axis (+X, -X, +Y, -Y in KiCad local coords)
                    if abs(odx) >= abs(ody):
                        box3d["mdir"] = [1 if odx >= 0 else -1, 0]
                    else:
                        box3d["mdir"] = [0, 1 if ody >= 0 else -1]
                    # Store pad centroid in PCB world coords so rear pin bay aligns cleanly
                    wpcx, wpcy = xform_pcb(fx, fy, fang, pcx, pcy)
                    box3d["pcx"] = rd(wpcx)
                    box3d["pcy"] = rd(wpcy)
                    if "xh" in lu:
                        box3d["h"] = 5.75
                else:
                    box3d["orient"] = "v"

        # Refine 3D height using local STEP CAD model VERTEX_POINT bounds when present
        if box3d["kind"] != "none":
            for mnode in children(fp, "model"):
                if len(mnode) < 2:
                    continue
                mp = _model_path(str(mnode[1]), proj_dir)
                if mp is None:
                    continue
                rnode = child(mnode, "rotate")
                onode = child(mnode, "offset")
                rot_t = (
                    (float(rnode[1][1]), float(rnode[1][2]), float(rnode[1][3]))
                    if (rnode and len(rnode) > 1 and isinstance(rnode[1], list) and len(rnode[1]) >= 4)
                    else (0.0, 0.0, 0.0)
                )
                off_t = (
                    (float(onode[1][1]), float(onode[1][2]), float(onode[1][3]))
                    if (onode and len(onode) > 1 and isinstance(onode[1], list) and len(onode[1]) >= 4)
                    else (0.0, 0.0, 0.0)
                )
                dims = _step_model_dims_mm(mp, rot_t, off_t, step_cache)
                if dims:
                    sw, sd, sh = dims
                    if 0.25 <= sh <= 40.0 and max(sw, sd) >= 0.45 * max(bw, bh):
                        box3d["h"] = rd(sh, 2)
                        break

        # Standoff / nut inner bore diameter from NPTH drill or flange ratio
        if box3d["kind"] == "cyl":
            drills = [p[8] for p in pads if p[8] > 0]
            if drills:
                box3d["bore"] = rd(min(max(drills) * 0.65, min(bw, bh) * 0.56), 2)
            else:
                box3d["bore"] = rd(min(bw, bh) * 0.48, 2)

        fp_obj: dict[str, Any] = {
            "r": ref,
            "v": val,
            "l": lib,
            "t": tpl_key,
            "s": side,
            "x": rd(fx),
            "y": rd(fy),
            "a": rd(fang, 0),
            "ri": ri,
            "p": pads,
            "dnp": 1 if dnp else 0,
            "m3d": box3d,
        }
        if mpn or mfr:
            fp_obj["b"] = [val, mpn, mfr]
        if logo_polys:
            fp_obj["lp"] = logo_polys
        footprints.append(fp_obj)

        if not bxs:
            bxs.append(fx)
            bys.append(fy)

    bbox = [
        rd(min(bxs)) if bxs else 0,
        rd(min(bys)) if bys else 0,
        rd(max(bxs)) if bxs else 100,
        rd(max(bys)) if bys else 80,
    ]

    return {
        "title": title,
        "rev": rev,
        "date": date,
        "bbox": bbox,
        "outline": pieces[0][0] if pieces else [],
        "pieces": pieces,
        "layers": copper_layers,
        "stackup": {
            "thickness_mm": thickness_mm,
            "core_material": core_material,
            "is_metal_core": is_metal_core,
            "mask_color": mask_color_name,
            "mask_hex": mask_hex,
            "silk_color": silk_color_name,
            "silk_hex": silk_hex,
            "finish": finish_name,
            "layers": stackup_layers,
        },
        "edges": edges,
        "tracks": tracks,
        "vias": vias,
        "zones": zones,
        "texts": gr_texts,
        "silks": gr_silks,
        "tpls": fp_tpls,
        "fps": footprints,
    }
