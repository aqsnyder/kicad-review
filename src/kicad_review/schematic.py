"""Multi-sheet KiCad schematic parser with net tracing and cross-probe metadata."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .sexpr import child, children, parse_sexpr, rd, xform_sch

_VAR_RE = re.compile(r"\$\{([^}]+)\}")


def _expand_vars(text: str, vars_map: dict[str, str]) -> str:
    def _rep(m: re.Match[str]) -> str:
        key = m.group(1)
        return vars_map.get(key, m.group(0))

    return _VAR_RE.sub(_rep, text)


def _is_hidden(prop_node: list[Any]) -> bool:
    eff = child(prop_node, "effects")
    if eff is not None:
        h = child(eff, "hide")
        if h is not None and (len(h) == 1 or h[1] == "yes"):
            return True
    h2 = child(prop_node, "hide")
    return h2 is not None and (len(h2) == 1 or h2[1] == "yes")


def _extract_lib_symbols(sch_tree: list[Any], lib_syms: dict[str, Any]) -> None:
    ls_node = child(sch_tree, "lib_symbols")
    if not ls_node:
        return
    for sym in children(ls_node, "symbol"):
        sname = sym[1]
        if sname in lib_syms:
            continue
        prims: list[Any] = []
        pins: list[Any] = []

        def _walk(node: list[Any]) -> None:
            for ch in node[2:]:
                if not isinstance(ch, list) or not ch:
                    continue
                k = ch[0]
                if k == "symbol":
                    _walk(ch)
                elif k == "polyline":
                    pts_node = child(ch, "pts")
                    if not pts_node:
                        continue
                    flat: list[int | float] = []
                    for pt in pts_node[1:]:
                        if isinstance(pt, list) and pt[0] == "xy":
                            flat.extend([rd(pt[1]), rd(pt[2])])
                    fill = child(ch, "fill")
                    ft = (
                        1
                        if (fill and child(fill, "type") and child(fill, "type")[1] != "none")
                        else 0
                    )
                    if len(flat) >= 4:
                        prims.append(["P", flat, ft])
                elif k == "rectangle":
                    s, e = child(ch, "start"), child(ch, "end")
                    if not s or not e:
                        continue
                    fill = child(ch, "fill")
                    ft = (
                        1
                        if (fill and child(fill, "type") and child(fill, "type")[1] != "none")
                        else 0
                    )
                    prims.append(["R", rd(s[1]), rd(s[2]), rd(e[1]), rd(e[2]), ft])
                elif k == "circle":
                    c, r = child(ch, "center"), child(ch, "radius")
                    if not c or not r:
                        continue
                    fill = child(ch, "fill")
                    ft = (
                        1
                        if (fill and child(fill, "type") and child(fill, "type")[1] != "none")
                        else 0
                    )
                    prims.append(["C", rd(c[1]), rd(c[2]), rd(r[1]), ft])
                elif k == "arc":
                    s, m, e = child(ch, "start"), child(ch, "mid"), child(ch, "end")
                    if s and m and e:
                        prims.append(
                            ["A", rd(s[1]), rd(s[2]), rd(m[1]), rd(m[2]), rd(e[1]), rd(e[2])]
                        )
                elif k == "pin":
                    at = child(ch, "at")
                    ln = child(ch, "length")
                    if not at or not ln:
                        continue
                    nm_node = child(ch, "name")
                    nu_node = child(ch, "number")
                    nm = nm_node[1] if nm_node else ""
                    nu = nu_node[1] if nu_node else ""
                    nh = nm_node is not None and _is_hidden(nm_node)
                    nuh = nu_node is not None and _is_hidden(nu_node)
                    ang = rd(at[3], 0) if len(at) > 3 else 0
                    pins.append(
                        [rd(at[1]), rd(at[2]), ang, rd(ln[1]), "" if nh else nm, "" if nuh else nu]
                    )

        _walk(sym)
        lib_syms[sname] = {"g": prims, "p": pins}


def _trace_sheet_nets(
    wires: list[list[int | float]],
    juncs: list[list[int | float]],
    labels: list[list[Any]],
    power_pts: list[tuple[float, float, str]],
) -> list[list[Any]]:
    """Assign net names to schematic wires using union-find on endpoints and junctions."""

    def _key(x: float, y: float) -> tuple[float, float]:
        return (round(float(x), 1), round(float(y), 1))

    parent: dict[tuple[float, float], tuple[float, float]] = {}

    def _find(k: tuple[float, float]) -> tuple[float, float]:
        while parent.get(k, k) != k:
            parent[k] = parent.get(parent[k], parent[k])
            k = parent[k]
        return k

    def _union(a: tuple[float, float], b: tuple[float, float]) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            parent[ra] = rb

    def _on_seg(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> bool:
        if abs(x1 - x2) < 0.08 and abs(px - x1) < 0.08:
            return min(y1, y2) - 0.08 <= py <= max(y1, y2) + 0.08
        if abs(y1 - y2) < 0.08 and abs(py - y1) < 0.08:
            return min(x1, x2) - 0.08 <= px <= max(x1, x2) + 0.08
        return False

    nodes: set[tuple[float, float]] = set()
    for x1, y1, x2, y2 in wires:
        _union(_key(x1, y1), _key(x2, y2))
        nodes.add((float(x1), float(y1)))
        nodes.add((float(x2), float(y2)))
    for jx, jy in juncs:
        nodes.add((float(jx), float(jy)))
    for lb in labels:
        nodes.add((float(lb[1]), float(lb[2])))
    for px, py, _ in power_pts:
        nodes.add((px, py))

    for nx, ny in nodes:
        nk = _key(nx, ny)
        for x1, y1, x2, y2 in wires:
            if _on_seg(nx, ny, float(x1), float(y1), float(x2), float(y2)):
                _union(nk, _key(x1, y1))

    root_net: dict[tuple[float, float], str] = {}
    for lb in labels:
        root_net[_find(_key(lb[1], lb[2]))] = str(lb[0])
    for px, py, nm in power_pts:
        root_net[_find(_key(px, py))] = nm

    return [[x1, y1, x2, y2, root_net.get(_find(_key(x1, y1)), "")] for x1, y1, x2, y2 in wires]


def parse_schematic_hierarchy(
    root_sch: Path, text_vars: dict[str, str] | None = None
) -> dict[str, Any]:
    """Parse the root schematic and all hierarchical sub-sheets."""
    base_vars = dict(text_vars or {})
    lib_syms: dict[str, Any] = {}
    sheets: list[dict[str, Any]] = []
    bom_parts: dict[str, dict[str, Any]] = {}
    visited: set[Path] = set()

    # First pass: collect ordered sheet list via DFS
    queue: list[tuple[Path, str, str]] = [(root_sch.resolve(), "/", "Root")]
    ordered: list[tuple[Path, str, str, list[Any]]] = []

    while queue:
        path, spath, sname = queue.pop(0)
        if path in visited or not path.is_file():
            continue
        visited.add(path)
        tree = parse_sexpr(path.read_text(encoding="utf-8", errors="replace"))
        ordered.append((path, spath, sname, tree))
        # Find child sheets
        child_sheets: list[tuple[Path, str, str]] = []
        for sh in children(tree, "sheet"):
            props = {p[1]: p[2] for p in children(sh, "property") if len(p) >= 3}
            sf = props.get("Sheetfile") or props.get("Sheet file") or ""
            sn = props.get("Sheetname") or props.get("Sheet name") or Path(sf).stem
            if sf:
                sub_path = (path.parent / sf).resolve()
                sub_hier = f"{spath.rstrip('/')}/{sn}/"
                child_sheets.append((sub_path, sub_hier, sn))
        # Keep document order
        queue = child_sheets + queue

    total_pages = len(ordered)

    for page_idx, (path, spath, sname, tree) in enumerate(ordered, start=1):
        _extract_lib_symbols(tree, lib_syms)
        tb = child(tree, "title_block")
        title = sname
        rev = ""
        date = ""
        if tb:
            t_node = child(tb, "title")
            r_node = child(tb, "rev")
            d_node = child(tb, "date")
            if t_node and len(t_node) > 1 and t_node[1]:
                title = t_node[1]
            if r_node and len(r_node) > 1 and r_node[1]:
                rev = r_node[1]
            if d_node and len(d_node) > 1 and d_node[1]:
                date = d_node[1]

        sheet_vars = {
            **base_vars,
            "#": str(page_idx),
            "##": str(total_pages),
            "TITLE": title,
            "REVISION": rev or base_vars.get("REVISION", ""),
            "ISSUE_DATE": date or base_vars.get("RELEASE_DATE", ""),
        }
        title = _expand_vars(title, sheet_vars)

        wires_raw: list[list[int | float]] = []
        for w in children(tree, "wire"):
            pts = child(w, "pts")
            if pts and len(pts) >= 3:
                wires_raw.append([rd(pts[1][1]), rd(pts[1][2]), rd(pts[2][1]), rd(pts[2][2])])

        buses: list[list[int | float]] = []
        for b in children(tree, "bus"):
            pts = child(b, "pts")
            if pts and len(pts) >= 3:
                buses.append([rd(pts[1][1]), rd(pts[1][2]), rd(pts[2][1]), rd(pts[2][2])])

        juncs = [
            [rd(child(j, "at")[1]), rd(child(j, "at")[2])]
            for j in children(tree, "junction")
            if child(j, "at")
        ]

        no_connects = [
            [rd(child(nc, "at")[1]), rd(child(nc, "at")[2])]
            for nc in children(tree, "no_connect")
            if child(nc, "at")
        ]

        labels: list[list[Any]] = []
        for tag, ltype in (("label", "L"), ("global_label", "G"), ("hierarchical_label", "H")):
            for lb in children(tree, tag):
                at = child(lb, "at")
                if at:
                    ang = rd(at[3], 0) if len(at) > 3 else 0
                    labels.append([lb[1], rd(at[1]), rd(at[2]), ang, ltype])

        rects: list[list[int | float]] = []
        for rc in children(tree, "rectangle"):
            s, e = child(rc, "start"), child(rc, "end")
            if s and e:
                rects.append([rd(s[1]), rd(s[2]), rd(e[1]), rd(e[2])])

        polys: list[list[int | float]] = []
        for pl in children(tree, "polyline"):
            pts = child(pl, "pts")
            if pts and len(pts) >= 3:
                flat: list[int | float] = []
                for pt in pts[1:]:
                    if isinstance(pt, list) and pt[0] == "xy":
                        flat.extend([rd(pt[1]), rd(pt[2])])
                if len(flat) >= 4:
                    polys.append(flat)

        texts: list[list[Any]] = []
        for tx in children(tree, "text"):
            at = child(tx, "at")
            if at:
                texts.append([_expand_vars(tx[1], sheet_vars), rd(at[1]), rd(at[2])])

        tboxes: list[list[Any]] = []
        for tb_node in children(tree, "text_box"):
            at = child(tb_node, "at")
            sz = child(tb_node, "size")
            if at and sz:
                tboxes.append(
                    [
                        _expand_vars(tb_node[1], sheet_vars),
                        rd(at[1]),
                        rd(at[2]),
                        rd(sz[1]),
                        rd(sz[2]),
                    ]
                )

        # Child sheet boxes on this page (clickable links!)
        sheet_boxes: list[dict[str, Any]] = []
        for sh in children(tree, "sheet"):
            at = child(sh, "at")
            sz = child(sh, "size")
            props = {p[1]: p[2] for p in children(sh, "property") if len(p) >= 3}
            if at and sz:
                sheet_boxes.append(
                    {
                        "name": props.get("Sheetname") or props.get("Sheet name") or "",
                        "file": props.get("Sheetfile") or props.get("Sheet file") or "",
                        "x": rd(at[1]),
                        "y": rd(at[2]),
                        "w": rd(sz[1]),
                        "h": rd(sz[2]),
                    }
                )

        syms: list[dict[str, Any]] = []
        power_pts: list[tuple[float, float, str]] = []

        for sy in children(tree, "symbol"):
            lib_node = child(sy, "lib_id")
            at = child(sy, "at")
            if not lib_node or not at:
                continue
            lib_id = lib_node[1]
            sx, sy_y = float(at[1]), float(at[2])
            ang = float(at[3]) if len(at) > 3 else 0.0
            mir_node = child(sy, "mirror")
            mir = mir_node[1] if mir_node and len(mir_node) > 1 else ""
            dnp_node = child(sy, "dnp")
            in_bom_node = child(sy, "in_bom")
            dnp = (dnp_node is not None and len(dnp_node) > 1 and dnp_node[1] == "yes") or (
                in_bom_node is not None and len(in_bom_node) > 1 and in_bom_node[1] == "no"
            )

            props_map: dict[str, str] = {}
            rp = vp = None
            for p in children(sy, "property"):
                if len(p) < 3:
                    continue
                pname, pval = p[1], p[2]
                props_map[pname] = pval
                if pname == "Reference" and not _is_hidden(p):
                    pat = child(p, "at")
                    if pat:
                        rp = [rd(pat[1]), rd(pat[2]), rd(pat[3], 0) if len(pat) > 3 else 0]
                elif pname == "Value" and not _is_hidden(p):
                    pat = child(p, "at")
                    if pat:
                        vp = [rd(pat[1]), rd(pat[2]), rd(pat[3], 0) if len(pat) > 3 else 0]

            ref = props_map.get("Reference", "")
            val = props_map.get("Value", "")
            if lib_id.startswith("power:") and val != "PWR_FLAG":
                power_pts.append((round(sx, 2), round(sy_y, 2), val))

            # Collect BOM metadata for real (non-power) components
            if ref and not ref.startswith("#"):
                mpn = props_map.get("MPN") or props_map.get("Manufacturer_Part_Number") or ""
                mfr = props_map.get("Manufacturer") or props_map.get("Manufacturer_Name") or ""
                fp = props_map.get("Footprint", "")
                pop_raw = props_map.get("Populate", "")
                if pop_raw == "0":
                    dnp = True
                if ref not in bom_parts:
                    bom_parts[ref] = {
                        "ref": ref,
                        "val": val,
                        "fp": fp.split(":")[-1] if fp else "",
                        "mpn": mpn,
                        "mfr": mfr,
                        "dnp": dnp,
                        "sheet": page_idx,
                        "sheet_title": title,
                    }

            # Compute pin positions in sheet coordinates for connectivity/flow
            sym_pins: list[list[Any]] = []
            lib_def = lib_syms.get(lib_id)
            if lib_def and not ref.startswith("#"):
                for pin in lib_def["p"]:
                    wx, wy = xform_sch(sx, sy_y, ang, mir, float(pin[0]), float(pin[1]))
                    sym_pins.append([pin[5], pin[4], rd(wx), rd(wy)])

            syms.append(
                {
                    "l": lib_id,
                    "r": ref,
                    "v": val,
                    "x": rd(sx),
                    "y": rd(sy_y),
                    "a": rd(ang, 0),
                    "m": mir,
                    "rp": rp,
                    "vp": vp,
                    "dnp": 1 if dnp else 0,
                    "pins": sym_pins,
                }
            )

        wires_net = _trace_sheet_nets(wires_raw, juncs, labels, power_pts)

        # Count real non-power electrical symbols so viewer can auto-select main circuit sheet
        elec_count = sum(1 for s in syms if s["r"] and not s["r"].startswith("#"))
        sheets.append(
            {
                "id": page_idx,
                "name": title,
                "file": path.name,
                "path": spath,
                "rev": rev,
                "date": date,
                "elec_count": elec_count,
                "wire_count": len(wires_net),
                "wires": wires_net,
                "buses": buses,
                "juncs": juncs,
                "nc": no_connects,
                "labels": labels,
                "rects": rects,
                "polys": polys,
                "texts": texts,
                "tboxes": tboxes,
                "sboxes": sheet_boxes,
                "syms": syms,
            }
        )

    # Pick the best default sheet: sheet with most wires + electrical components
    default_sheet = 1
    if sheets:
        best = max(sheets, key=lambda s: (s["wire_count"] * 2 + s["elec_count"], -s["id"]))
        default_sheet = best["id"]

    return {
        "default_sheet": default_sheet,
        "libs": lib_syms,
        "sheets": sheets,
        "bom_parts": bom_parts,
    }
