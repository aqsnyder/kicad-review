"""Multi-layer KiCad PCB parser (copper, stackup, drills, silkscreen, 3D heights)."""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

from .sexpr import child, children, dp_simplify, parse_sexpr, rd, sample_arc, xform_pcb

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


def _expand_vars(text: str, vars_map: dict[str, str]) -> str:
    return _VAR_RE.sub(lambda m: vars_map.get(m.group(1), m.group(0)), text)


def _strip_net_prefix(name: str) -> str:
    """Shorten single-sheet hierarchical prefixes like /Sheet/NET -> NET when unambiguous."""
    if name.startswith("/") and name.count("/") >= 2:
        return name.rsplit("/", 1)[-1]
    return name


def _estimate_3d_part(ref: str, lib: str, val: str, pads: list[Any], bw: float, bh: float) -> dict[str, Any]:
    """Estimate realistic 3D package height, shape, and color for procedural 3D view."""
    lu = f"{lib} {val}".lower()
    r = ref.upper()
    if r.startswith(("TP", "FID", "LOGO", "H")):
        return {"h": 0.0, "kind": "none", "col": "#d4af37"}
    if r.startswith("U") and all(p[1] == 2 for p in pads):
        # Optical lens or purely mechanical NPTH assembly
        return {"h": 6.4, "kind": "lens", "col": "#bae6fd"}
    if r.startswith("MP") or "smsi" in lu or "standoff" in lu or "nut" in lu:
        return {"h": 1.6, "kind": "cyl", "col": "#cbd5e1"}
    if r.startswith("J") or "xh" in lu or "jst" in lu or "conn" in lu or "header" in lu or "usb" in lu:
        return {"h": 6.1 if "xh" in lu else 5.2, "kind": "conn", "col": "#f1f5f9"}
    if r.startswith("D") and ("led" in lu or "sfh" in lu or "oslon" in lu):
        return {"h": 2.4, "kind": "led", "col": "#e2e8f0"}
    if r.startswith("Q") or "powerpak" in lu or "so-8" in lu or "dfn" in lu or "qfn" in lu:
        return {"h": 1.1, "kind": "ic", "col": "#272b33"}
    if r.startswith(("IC", "U")) or "sot-" in lu or "soic" in lu or "tssop" in lu or "nud" in lu:
        return {"h": 1.2, "kind": "ic", "col": "#252932"}
    if r.startswith(("CR", "D")) or "sod-" in lu or "sma" in lu:
        return {"h": 1.15, "kind": "diode", "col": "#262a33"}
    if r.startswith("C"):
        return {"h": 0.85 if max(bw, bh) < 2.2 else 1.3, "kind": "cap", "col": "#b4834c"}
    if r.startswith(("R", "RT")):
        return {"h": 0.65 if max(bw, bh) < 2.2 else 0.75, "kind": "res", "col": "#1f242c"}
    if r.startswith("L"):
        return {"h": 2.0, "kind": "ic", "col": "#333942"}
    return {"h": 1.0, "kind": "box", "col": "#3b4252"}


def _build_outline_polygon(edges: list[list[Any]]) -> list[list[int | float]]:
    """Stitch Edge.Cuts segments/arcs into an ordered closed 2D polygon for substrate/3D."""
    segs: list[list[tuple[float, float]]] = []
    for e in edges:
        if e[0] == "L":
            segs.append([(float(e[1]), float(e[2])), (float(e[3]), float(e[4]))])
        elif e[0] == "A":
            segs.append(sample_arc(e[1], e[2], e[3], e[4], e[5], e[6], segments=24))
    if not segs:
        return []

    used = [False] * len(segs)
    chain: list[tuple[float, float]] = list(segs[0])
    used[0] = True

    for _ in range(len(segs) - 1):
        end = chain[-1]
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

    simp = dp_simplify(chain, eps=0.015)
    return [[rd(x, 2), rd(y, 2)] for x, y in simp]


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
    is_metal_core = any(k in core_material.lower() for k in ("alumin", "metal", "ims", "copper core"))

    # Nets
    nets_raw: dict[int, str] = {}
    for item in children(tree, "net"):
        nets_raw[int(item[1])] = item[2]
    # Decide whether short names collide; if not, shorten single-sheet prefixes
    short_names: dict[int, str] = {}
    used_short: dict[str, int] = {}
    for nid, full in nets_raw.items():
        sh = _strip_net_prefix(full)
        if sh in used_short and used_short[sh] != nid:
            short_names[nid] = full
        else:
            used_short[sh] = nid
            short_names[nid] = sh

    # Edge.Cuts
    edges: list[list[Any]] = []
    bxs: list[float] = []
    bys: list[float] = []
    for item in tree[1:]:
        if not isinstance(item, list) or not item:
            continue
        tag = item[0]
        if tag not in ("gr_line", "gr_arc", "gr_rect", "gr_circle"):
            continue
        lay = child(item, "layer")
        if not lay or lay[1] != "Edge.Cuts":
            continue
        if tag == "gr_line":
            s, e = child(item, "start"), child(item, "end")
            if s and e:
                x1, y1, x2, y2 = rd(s[1]), rd(s[2]), rd(e[1]), rd(e[2])
                edges.append(["L", x1, y1, x2, y2])
                bxs.extend([x1, x2])
                bys.extend([y1, y2])
        elif tag == "gr_arc":
            s, m, e = child(item, "start"), child(item, "mid"), child(item, "end")
            if s and m and e:
                edges.append(["A", rd(s[1]), rd(s[2]), rd(m[1]), rd(m[2]), rd(e[1]), rd(e[2])])
                bxs.extend([rd(s[1]), rd(m[1]), rd(e[1])])
                bys.extend([rd(s[2]), rd(m[2]), rd(e[2])])
        elif tag == "gr_rect":
            s, e = child(item, "start"), child(item, "end")
            if s and e:
                x1, y1, x2, y2 = rd(s[1]), rd(s[2]), rd(e[1]), rd(e[2])
                edges.extend(
                    [
                        ["L", x1, y1, x2, y1],
                        ["L", x2, y1, x2, y2],
                        ["L", x2, y2, x1, y2],
                        ["L", x1, y2, x1, y1],
                    ]
                )
                bxs.extend([x1, x2])
                bys.extend([y1, y2])

    outline_poly = _build_outline_polygon(edges)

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
            [li, short_names.get(int(n[1]), ""), rd(w[1]), rd(s[1]), rd(s[2]), rd(e[1]), rd(e[2])]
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
        nname = short_names.get(int(n[1]), "")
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
            nname = short_names.get(int(n[1]), "") if n else ""
            vias.append([nname, rd(at[1]), rd(at[2]), rd(sz[1]), rd(dr[1])])

    # Copper zones (including unconnected thermal pours and KiCad 9 teardrop fillets)
    zones: list[list[Any]] = []
    for z in children(tree, "zone"):
        attr = child(z, "attr")
        is_teardrop = 1 if (attr and any(isinstance(c, list) and c and c[0] == "teardrop" for c in attr[1:])) else 0
        lay_node = child(z, "layer")
        if not lay_node:
            continue
        li = layer_idx.get(lay_node[1])
        if li is None:
            continue
        net_id_node = child(z, "net")
        net_name_node = child(z, "net_name")
        if net_id_node:
            nname = short_names.get(int(net_id_node[1]), "")
        elif net_name_node:
            nname = _strip_net_prefix(net_name_node[1])
        else:
            nname = ""
        for fpoly in children(z, "filled_polygon"):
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
        eff = child(gt, "effects")
        fnt = child(eff, "font") if eff else None
        sz = rd(child(fnt, "size")[1], 1) if (fnt and child(fnt, "size")) else 1.0
        gr_texts.append([0 if lay[1] == "F.SilkS" else 1, txt, rd(at[1], 1), rd(at[2], 1), ang, sz])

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
                h = child(p, "hide")
                is_hide = 1 if (h is not None and (len(h) == 1 or h[1] == "yes")) else 0
                rat = child(p, "at")
                if rat:
                    rx, ry = xform_pcb(fx, fy, fang, float(rat[1]), float(rat[2]))
                    rang = float(rat[3]) if len(rat) > 3 else 0.0
                    ri = [rd(rx, 1), rd(ry, 1), rd(rang, 0), is_hide]
            elif p[1] == "Value":
                val = p[2]

        # Older KiCad fp_text Reference/Value fallback
        if not ref:
            for ft in children(fp, "fp_text"):
                if len(ft) >= 3 and ft[1] == "reference":
                    ref = ft[2]
                    h = child(ft, "hide")
                    is_hide = 1 if (h is not None and (len(h) == 1 or h[1] == "yes")) else 0
                    rat = child(ft, "at")
                    if rat:
                        rx, ry = xform_pcb(fx, fy, fang, float(rat[1]), float(rat[2]))
                        rang = float(rat[3]) if len(rat) > 3 else 0.0
                        ri = [rd(rx, 1), rd(ry, 1), rd(rang, 0), is_hide]
                elif len(ft) >= 3 and ft[1] == "value" and not val:
                    val = ft[2]

        # Footprint template graphics (SilkS + Fab) + local body bbox for 3D
        lxs: list[float] = []
        lys: list[float] = []
        if lib not in fp_tpls:
            tpl: list[Any] = []
            if not ref.startswith("LOGO") and "logo" not in lib.lower():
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
            fp_tpls[lib] = tpl

        # Gather body bounds from Fab (excluding tiny <0.4 mm Pin-1 polarity dots) or pads for 3D extrusion
        for item in fp[2:]:
            if not isinstance(item, list) or not item:
                continue
            gl_node = child(item, "layer")
            if gl_node and gl_node[1] in ("F.Fab", "B.Fab"):
                if item[0] in ("fp_line", "fp_rect"):
                    s, e = child(item, "start"), child(item, "end")
                    if s and e:
                        lxs.extend([float(s[1]), float(e[1])])
                        lys.extend([float(s[2]), float(e[2])])
                elif item[0] == "fp_circle":
                    c, e = child(item, "center"), child(item, "end")
                    if c and e:
                        r = math.hypot(float(e[1]) - float(c[1]), float(e[2]) - float(c[2]))
                        if r >= 0.4:
                            lxs.extend([float(c[1]) - r, float(c[1]) + r])
                            lys.extend([float(c[2]) - r, float(c[2]) + r])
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
            nname = short_names.get(int(pnet[1]), "") if pnet else ""
            lx_p, ly_p = float(pat[1]), float(pat[2])
            px, py = xform_pcb(fx, fy, fang, lx_p, ly_p)
            pang = float(pat[3]) if len(pat) > 3 else fang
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
                rd(pdrill[1]) if pdrill else 0, nname, lm, zc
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
            pads.append(pad_arr)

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

        box3d = _estimate_3d_part(ref, lib, val, pads, bw, bh)
        box3d.update({
            "w": rd(max(0.8, bw)),
            "d": rd(max(0.8, bh)),
            "cx": rd(bcx),
            "cy": rd(bcy),
            "fab": 1 if has_fab_bounds else 0,
        })

        # Auto-detect Right-Angle (side-entry) vs Vertical connectors from pad offset or naming
        if box3d["kind"] == "conn":
            lu = f"{lib} {val}".lower()
            is_ra_name = bool(
                re.search(r"\bs\d+b[-_]?xh\b", lu)
                or any(k in lu for k in ("rightangle", "right_angle", "horizontal", "side_entry", "usb", "rj45", "s4bxh"))
            )
            pcx = sum(pad_lxs) / len(pad_lxs) if pad_lxs else cx_loc
            pcy = sum(pad_lys) / len(pad_lys) if pad_lys else cy_loc
            odx, ody = cx_loc - pcx, cy_loc - pcy
            off_dist = math.hypot(odx, ody)
            if off_dist > 0.18 * min(bw, bh) or is_ra_name:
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
        "outline": outline_poly,
        "layers": copper_layers,
        "stackup": {
            "thickness_mm": thickness_mm,
            "core_material": core_material,
            "is_metal_core": is_metal_core,
            "mask_color": mask_color_name,
            "mask_hex": mask_hex,
            "silk_color": silk_color_name,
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
