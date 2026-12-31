"""Multi-sheet KiCad schematic parser with net tracing and cross-probe metadata."""

from __future__ import annotations

import base64
import math
import re
from pathlib import Path
from typing import Any

from .images import data_uri, picture_size
from .sexpr import (
    child,
    children,
    fill_color,
    is_hidden,
    line_style,
    parse_sexpr,
    rd,
    text_style,
    xform_sch,
)

_VAR_RE = re.compile(r"\$\{([^}]+)\}")


def _expand_vars(text: str, vars_map: dict[str, str]) -> str:
    def _rep(m: re.Match[str]) -> str:
        key = m.group(1)
        return vars_map.get(key, m.group(0))

    return _VAR_RE.sub(_rep, text)


_UNIT_RE = re.compile(r"_(\d+)_(\d+)$")


def _field_place(prop: list[Any], at: list[Any], ang: float, mirror: str) -> list[Any]:
    """Where and how a symbol's reference or value shows: [x, y, angle (0 or 90), text style].

    KiCad turns and mirrors a field together with its symbol, then sets the text so that it reads from the left
    or from below: what was left of its point can come to lie right of it.
    """
    style = text_style(prop)
    rad = math.radians(float(at[3]) if len(at) > 3 else 0.0)
    c, s = math.cos(rad), math.sin(rad)
    # Where the text runs to and where its top is, on the sheet (y down)
    run_x, run_y = xform_sch(0.0, 0.0, ang, mirror, c, s)
    top_x, top_y = xform_sch(0.0, 0.0, ang, mirror, -s, c)
    upright = abs(run_y) > abs(run_x)
    if run_y > 0 if upright else run_x < 0:
        style[1] = -style[1]
    if top_x > 0 if upright else top_y > 0:
        style[2] = -style[2]
    return [rd(at[1]), rd(at[2]), 90 if upright else 0, style]


def _page_number(node: list[Any] | None) -> str:
    """The page number that KiCad prints on a sheet, from its `(path ... (page "7"))`."""
    for path in children(node or [], "path"):
        page = child(path, "page")
        if page and len(page) > 1:
            return str(page[1])
    return ""


def _unit_letter(unit: int) -> str:
    """Unit 1 is A, 26 is Z, 27 is AA, as KiCad writes them behind the reference."""
    letters = ""
    while unit > 0:
        unit, rest = divmod(unit - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def _hides(sym: list[Any], key: str) -> bool:
    """True where a symbol hides all its pin numbers or names: `(pin_numbers (hide yes))` or `(pin_numbers hide)`."""
    node = child(sym, key)
    return node is not None and is_hidden(node)


def _lib_key(lib: str, unit: int, style: int, lib_syms: dict[str, Any]) -> str:
    """Drawing of one unit (gate A, bank 3, supply pins) of a symbol, or the symbol where it has one drawing only."""
    key = f"{lib}#{unit}.{style}"
    return key if key in lib_syms else lib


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
        no_names = _hides(sym, "pin_names")
        no_numbers = _hides(sym, "pin_numbers")
        off_node = child(child(sym, "pin_names") or [], "offset")
        name_offset = rd(off_node[1]) if off_node and len(off_node) > 1 else 0.51

        def _walk(node: list[Any]) -> None:
            for ch in node[2:]:
                if not isinstance(ch, list) or not ch:
                    continue
                k = ch[0]
                if k == "polyline":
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
                    nh = no_names or (nm_node is not None and is_hidden(nm_node))
                    nuh = no_numbers or (nu_node is not None and is_hidden(nu_node))
                    ang = rd(at[3], 0) if len(at) > 3 else 0
                    # A hidden pin (a stacked ground ball, say) still connects, but KiCad doesn't draw it
                    hidden = 1 if is_hidden(ch) else 0
                    pins.append(
                        [rd(at[1]), rd(at[2]), ang, rd(ln[1]), "" if nh else nm, "" if nuh else nu, hidden]
                    )
                elif k == "text":
                    at = child(ch, "at")
                    if at and ch[1] and not is_hidden(ch):
                        # A symbol's own text keeps its angle in tenths of a degree
                        ang = rd(float(at[3]) / 10, 0) if len(at) > 3 else 0
                        prims.append(["T", ch[1], rd(at[1]), rd(at[2]), ang, text_style(ch)])

        # A symbol keeps its drawing in parts named NAME_<unit>_<body style>; 0 stands for "in all of them"
        _walk(sym)
        parts: dict[tuple[int, int], tuple[list[Any], list[Any]]] = {(0, 0): (prims, pins)}
        for sub in children(sym, "symbol"):
            m = _UNIT_RE.search(str(sub[1]))
            key = (int(m.group(1)), int(m.group(2))) if m else (0, 0)
            prims, pins = parts.setdefault(key, ([], []))
            _walk(sub)
        units = sorted({u for u, _ in parts if u}) or [1]
        styles = sorted({s for _, s in parts if s}) or [1]
        for unit in units:
            for style in styles:
                own = [parts[k] for k in ((0, 0), (0, style), (unit, 0), (unit, style)) if k in parts]
                lib = {"g": [g for p in own for g in p[0]], "p": [q for p in own for q in p[1]], "o": name_offset}
                if len(units) > 1:
                    lib["u"] = _unit_letter(unit)
                if len(units) == 1 and len(styles) == 1:
                    lib_syms[sname] = lib
                else:
                    lib_syms[f"{sname}#{unit}.{style}"] = lib
                    lib_syms.setdefault(sname, lib)


def _int_of(node: list[Any], keys: tuple[str, ...]) -> int:
    """The number in the first of these children, 1 where there is none (unit, body style)."""
    for key in keys:
        n = child(node, key)
        if n and len(n) > 1 and str(n[1]).isdigit():
            return int(n[1])
    return 1


def _xy(node: list[Any] | None) -> list[int | float]:
    """The first two numbers of `(at x y)`, `(start x y)`, `(size w h)` and their like."""
    return [rd(node[1]), rd(node[2])] if node and len(node) > 2 else []


def _shapes(tree: list[Any]) -> list[list[Any]]:
    """What is drawn on a sheet besides its circuit: [shape, line style, fill color].

    A shape is `["P", [x, y, ...]]`, `["B", [x, y, ...]]` (a Bezier curve's four points), `["C", x, y, radius]`
    or `["A", start x, y, middle x, y, end x, y]`.
    """
    found: list[list[Any]] = []
    for area in (tree, *children(tree, "rule_area")):
        for node in area[1:]:
            if not isinstance(node, list) or not node:
                continue
            shape: list[Any] = []
            if node[0] in ("polyline", "bezier"):
                pts = [v for p in children(child(node, "pts") or [], "xy") for v in _xy(p)]
                if len(pts) >= 4:
                    shape = ["B" if node[0] == "bezier" and len(pts) == 8 else "P", pts]
            elif node[0] == "circle":
                mid, radius = _xy(child(node, "center")), child(node, "radius")
                if mid and radius:
                    shape = ["C", *mid, rd(radius[1])]
            elif node[0] == "arc":
                ends = [_xy(child(node, k)) for k in ("start", "mid", "end")]
                if all(ends):
                    shape = ["A", *ends[0], *ends[1], *ends[2]]
            if shape:
                style = line_style(node)
                if area is not tree:
                    # The outline of an area with rules for what lies in it is red in KiCad
                    style[1] = style[1] or "#dc2626"
                found.append([shape, style, fill_color(node)])
    return found


def _table_parts(table: list[Any], sheet_vars: dict[str, str]) -> tuple[list[list[Any]], list[list[Any]]]:
    """A table as text boxes without a border and as the lines between and around them."""
    cols = _int_of(table, ("column_count",))
    border, inner = child(table, "border") or [], child(table, "separators") or []

    def _on(node: list[Any], key: str) -> bool:
        flag = child(node, key)
        return flag is not None and len(flag) > 1 and flag[1] == "yes"

    def _thin(node: list[Any]) -> list[Any]:
        width, color, kind = line_style(node)
        return [width or 0.15, color, kind]

    outer, between = _thin(border), _thin(inner)
    boxes: list[list[Any]] = []
    lines: list[list[Any]] = []

    def _line(style: list[Any], *pts: int | float) -> None:
        if style[0] > 0:
            lines.append([["P", [rd(p) for p in pts]], style, ""])

    cells = children(child(table, "cells") or [], "table_cell")
    rows = (len(cells) + cols - 1) // cols
    edges: list[float] = []
    for i, cell in enumerate(cells):
        at, size, span = _xy(child(cell, "at")), _xy(child(cell, "size")), _xy(child(cell, "span")) or [1, 1]
        # A cell that another one spans over isn't there
        if not at or not size or 0 in span:
            continue
        row, col = divmod(i, cols)
        x0, y0, x1, y1 = at[0], at[1], at[0] + size[0], at[1] + size[1]
        edges = [min(edges[0], x0), min(edges[1], y0), max(edges[2], x1), max(edges[3], y1)] if edges else [x0, y0, x1, y1]
        boxes.append(_text_box(cell, sheet_vars, border=False))
        # KiCad draws the header's own lines like the border
        head = row == 0 and _on(border, "header")
        if col + span[0] < cols and (head or _on(inner, "cols")):
            _line(outer if head else between, x1, y0, x1, y1)
        if row + span[1] < rows and (head or _on(inner, "rows")):
            _line(outer if head else between, x0, y1, x1, y1)
    if edges and _on(border, "external"):
        x0, y0, x1, y1 = edges
        _line(outer, x0, y0, x1, y0, x1, y1, x0, y1, x0, y0)
    return boxes, lines


def _text_box(node: list[Any], sheet_vars: dict[str, str], border: bool = True) -> list[Any]:
    """[text, x, y, width, height, text style, [border width or -1, its color], margins, fill color]."""
    style = text_style(node)
    gaps = child(node, "margins")
    edge = line_style(node) if border else [-1, ""]
    return [
        _expand_vars(node[1], sheet_vars),
        *_xy(child(node, "at")),
        *_xy(child(node, "size")),
        style,
        edge[:2],
        [rd(v) for v in gaps[1:5]] if gaps and len(gaps) > 4 else [rd(style[0] * 0.75)] * 4,
        fill_color(node),
    ]


def _picture(node: list[Any], embed: bool) -> list[Any] | None:
    """A picture on a sheet: [left, top, width, height, data URI]."""
    at, data, scale = _xy(child(node, "at")), child(node, "data"), child(node, "scale")
    if not at or not data:
        return None
    try:
        raw = base64.b64decode("".join(data[1:]))
    except ValueError:
        return None
    size = picture_size(raw)
    if not size:
        return None
    w, h = (v * (float(scale[1]) if scale and len(scale) > 1 else 1.0) for v in size)
    return [rd(at[0] - w / 2), rd(at[1] - h / 2), rd(w), rd(h), data_uri(raw) if embed else ""]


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
    root_sch: Path, text_vars: dict[str, str] | None = None, embed_images: bool = True
) -> dict[str, Any]:
    """Parse the root schematic and all hierarchical sub-sheets."""
    base_vars = dict(text_vars or {})
    lib_syms: dict[str, Any] = {}
    sheets: list[dict[str, Any]] = []
    bom_parts: dict[str, dict[str, Any]] = {}
    visited: set[Path] = set()

    # First pass: collect ordered sheet list via DFS
    queue: list[tuple[Path, str, str, str]] = [(root_sch.resolve(), "/", "Root", "1")]
    ordered: list[tuple[Path, str, str, list[Any], str]] = []

    while queue:
        path, spath, sname, page = queue.pop(0)
        if path in visited or not path.is_file():
            continue
        visited.add(path)
        tree = parse_sexpr(path.read_text(encoding="utf-8", errors="replace"))
        if not ordered:
            page = _page_number(child(tree, "sheet_instances")) or page
        ordered.append((path, spath, sname, tree, page))
        # Find child sheets
        child_sheets: list[tuple[Path, str, str, str]] = []
        for sh in children(tree, "sheet"):
            props = {p[1]: p[2] for p in children(sh, "property") if len(p) >= 3}
            sf = props.get("Sheetfile") or props.get("Sheet file") or ""
            sn = props.get("Sheetname") or props.get("Sheet name") or Path(sf).stem
            if sf:
                sub_path = (path.parent / sf).resolve()
                sub_hier = f"{spath.rstrip('/')}/{sn}/"
                sub_page = next(
                    (
                        n
                        for n in map(_page_number, children(child(sh, "instances") or [], "project"))
                        if n
                    ),
                    "",
                )
                child_sheets.append((sub_path, sub_hier, sn, sub_page))
        # Keep document order
        queue = child_sheets + queue

    total_pages = len(ordered)

    # Sheets go by the page numbers that KiCad prints on them, and by their order where those aren't plain numbers
    pages = [o[4] for o in ordered]
    if all(p.isdigit() for p in pages) and len({int(p) for p in pages}) == len(pages):
        ordered.sort(key=lambda o: int(o[4]))
    else:
        ordered = [(*o[:4], str(i)) for i, o in enumerate(ordered, start=1)]

    for path, spath, sname, tree, page in ordered:
        page_idx = int(page)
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
            # A title block that says "${REVISION}" means the project's text variable
            if r_node and len(r_node) > 1 and r_node[1]:
                rev = _expand_vars(r_node[1], base_vars)
            if d_node and len(d_node) > 1 and d_node[1]:
                date = _expand_vars(d_node[1], base_vars)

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

        shapes = _shapes(tree)
        pictures = [p for p in (_picture(im, embed_images) for im in children(tree, "image")) if p]

        texts: list[list[Any]] = []
        for tx in children(tree, "text"):
            at = child(tx, "at")
            if at:
                ang = rd(at[3], 0) if len(at) > 3 else 0
                texts.append(
                    [_expand_vars(tx[1], sheet_vars), rd(at[1]), rd(at[2]), ang, text_style(tx)]
                )

        tboxes = [
            _text_box(tb_node, sheet_vars)
            for tb_node in children(tree, "text_box")
            if child(tb_node, "at") and child(tb_node, "size")
        ]
        for table in children(tree, "table"):
            cells, lines = _table_parts(table, sheet_vars)
            tboxes += cells
            shapes += lines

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
            # An edited symbol lies in the sheet under a name of its own
            own_name = child(sy, "lib_name")
            lib_key = _lib_key(
                own_name[1] if own_name and own_name[1] in lib_syms else lib_id,
                _int_of(sy, ("unit",)),
                _int_of(sy, ("body_style", "convert")),
                lib_syms,
            )
            sx, sy_y = float(at[1]), float(at[2])
            ang = float(at[3]) if len(at) > 3 else 0.0
            mir_node = child(sy, "mirror")
            mir = mir_node[1] if mir_node and len(mir_node) > 1 else ""
            dnp_node = child(sy, "dnp")
            in_bom_node = child(sy, "in_bom")
            dnp = dnp_node is not None and len(dnp_node) > 1 and dnp_node[1] == "yes"
            # A test pad or a mounting hole belongs to the board: nobody buys it, but it isn't left out either
            no_bom = in_bom_node is not None and len(in_bom_node) > 1 and in_bom_node[1] == "no"

            props_map: dict[str, str] = {}
            rp = vp = None
            for p in children(sy, "property"):
                if len(p) < 3:
                    continue
                pname, pval = p[1], p[2]
                props_map[pname] = pval
                if pname == "Reference" and not is_hidden(p):
                    pat = child(p, "at")
                    if pat:
                        rp = _field_place(p, pat, ang, mir)
                elif pname == "Value" and not is_hidden(p):
                    pat = child(p, "at")
                    if pat:
                        vp = _field_place(p, pat, ang, mir)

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
                        "dnp": dnp or no_bom,
                        "sheet": page_idx,
                        "sheet_title": title,
                    }

            # Compute pin positions in sheet coordinates for connectivity/flow
            sym_pins: list[list[Any]] = []
            lib_def = lib_syms.get(lib_key)
            if lib_def and not ref.startswith("#"):
                for pin in lib_def["p"]:
                    wx, wy = xform_sch(sx, sy_y, ang, mir, float(pin[0]), float(pin[1]))
                    sym_pins.append([pin[5], pin[4], rd(wx), rd(wy)])

            syms.append(
                {
                    "l": lib_key,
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
                    "u": lib_def.get("u", "") if lib_def else "",
                }
            )

        # A box around parts is the frame of a circuit, any other one belongs to a drawing
        rects: list[list[Any]] = []
        for rc in children(tree, "rectangle"):
            s, e = _xy(child(rc, "start")), _xy(child(rc, "end"))
            if not s or not e:
                continue
            (x0, x1), (y0, y1) = sorted((s[0], e[0])), sorted((s[1], e[1]))
            if any(x0 < sy["x"] < x1 and y0 < sy["y"] < y1 for sy in syms):
                rects.append([x0, y0, x1, y1, line_style(rc)[1], fill_color(rc)])
            else:
                shapes.append([["P", [x0, y0, x1, y0, x1, y1, x0, y1, x0, y0]], line_style(rc), fill_color(rc)])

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
                "shapes": shapes,
                "pics": pictures,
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
