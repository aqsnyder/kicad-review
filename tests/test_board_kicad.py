"""The board reader against KiCad itself: the placement file, the board statistics, the drill files, and KiCad's own
drawing of every layer. On all of its small demo boards, and on two written by hand with what they do not hold."""
import csv
import html
import json
import math
import re
from collections import Counter

import pytest
from conftest import MAJOR, demo_boards, kicad, needs_kicad
from test_board import (area, box, dimension, draw, pad, part, points, ring, short_lines, table, target, text,
                        text_box, track, write, zone)

from kicad_review import curves, pcb
from kicad_review.text import readable

pytestmark = needs_kicad
NEAR = 0.02             # mm: how far our lines and our copper may be from KiCad's
PITCH = 0.2             # mm: between the lines along which both are compared
BY_HAND = {"written by hand": lambda: text(*rare_items(MAJOR), kicad=MAJOR),
           "written by hand as KiCad 7 does": lambda: text(*old_items(), kicad=7)}


@pytest.fixture(scope="module", params=[*demo_boards(), *BY_HAND])
def pair(request, demos, tmp_path_factory):
    """(KiCad's file, the board as we read it) for one board after the other."""
    if request.param in BY_HAND:
        file = tmp_path_factory.mktemp("by_hand") / "by_hand.kicad_pcb"
        file.write_text(BY_HAND[request.param](), encoding="utf-8")
    else:
        file = demos / f"{request.param}.kicad_pcb"
    return file, pcb.read(file)


@pytest.fixture(scope="module")
def pictures(pair, tmp_path_factory):
    """{layer: KiCad's drawing of it}. The files are named after the titles of the layers."""
    file, board = pair
    folder = tmp_path_factory.mktemp("svg")
    layers = {re.sub(r"\W", "_", x.title): x.name for x in board.layers if x.kind not in ("mask", "paste")}
    kicad("pcb", "export", "svg", "--mode-multi", "--page-size-mode", "1", "--exclude-drawing-sheet",
          "--drill-shape-opt", "0", "-l", ",".join(layers.values()), "-o", folder, file)
    out = {layers[re.sub(r"\W", "_", f.stem[len(file.stem) + 1:])]: f.read_text(encoding="utf-8")
           for f in folder.glob("*.svg")}
    assert sorted(out) == sorted(layers.values())
    return out


# ---------------------------------------------------------------- what the demo boards do not hold
CUSTOM = f"""(primitives (gr_poly {points((0, 0), (2, 0.5), (1.5, 1.8), (0.2, 1))} (width 0.2) (fill yes))
    (gr_line (start -2 -1) (end 0 -1.5) (width 0.3)) (gr_circle (center 1.2 -1) (end 1.6 -1) (width 0.1) (fill no))
    (gr_circle (center -1.2 1) (end -0.8 1) (width 0.1) (fill yes))
    (gr_curve {points((0, 0), (1, -1), (2, 1), (2.4, -0.5))} (width 0.12))
    (gr_arc (start -2 0) (mid -1.5 -0.6) (end -1 -0.2) (width 0.15)))"""
PADS = [("smd", "circle", "2 2", ""), ("smd", "oval", "3 1.2", ""),
        ("smd", "roundrect", "3 2", "(roundrect_rratio 0.25)"),
        ("smd", "roundrect", "2 3", "(roundrect_rratio 0.2) (chamfer_ratio 0.25) (chamfer top_right bottom_left)"),
        ("smd", "trapezoid", "3 2", "(rect_delta 1 0)"), ("smd", "trapezoid", "2 3", "(rect_delta 0 -0.6)"),
        ("smd", "rect", "2 1", "(drill (offset 0.5 0.7))"), ("connect", "rect", "2 1", ""),
        ("thru_hole", "oval", "3 2", "(drill oval 1.6 0.8 (offset 0.3 -0.2))"),
        ("np_thru_hole", "circle", "3 3", "(drill 2)"), ("np_thru_hole", "oval", "3 1.5", "(drill oval 3 1.5)"),
        ("smd", "rect", "4 2", ""), ("smd", "custom", "1 1", f"(options (anchor circle)) {CUSTOM}"),
        ("smd", "custom", "1.4 0.6", f"(options (anchor rect)) {CUSTOM}")]
LINES = [("line", "(start 0 0) (end 3 1)", 0.2, ""), ("line", "(start 5 0) (end 8 1)", 0, ""),
         ("arc", "(start 10 1) (mid 11 0.2) (end 12.2 1)", 0.2, ""),
         ("curve", points((15, 0), (17, -3), (18, 3), (19, 0)), 0.2, ""),
         ("circle", "(center 1 6) (end 2 6)", 0.2, "no"), ("circle", "(center 6 6) (end 7 6)", 0.2, "yes"),
         ("circle", "(center 11 6) (end 12 6)", 0, "yes"), ("rect", "(start 0 10) (end 3 12)", 0.2, "no"),
         ("rect", "(start 8 12) (end 5 10)", 0.2, "yes"), ("poly", points((10, 10), (13, 10), (12, 12)), 0.2, "no"),
         ("poly", points((15, 10), (18, 10), (17, 12)), 0, "yes")]
ROUNDED = [("rect", "(start 0 15) (end 3 17) (radius 0.6)", 0.2, "yes")]                   # from KiCad 10 on
ELLIPSES = [("ellipse", "(center 7 16) (major_radius 2) (minor_radius 1) (rotation_angle 30)", 0.2, "no"),
            ("ellipse_arc", "(center 12 16) (major_radius 2) (minor_radius 1) (rotation_angle 0) (start_angle 0) "
             "(end_angle 90)", 0.2, "")]                                                   # from KiCad 11 on


def odd_pads(major):
    """Pads of which the file says less than KiCad itself writes, or something else than KiCad makes of it."""
    both = '"F.Cu" "F.SilkS" "F.Mask"'                 # as in old libraries
    some = [pad("circle", "0 0", "2 2", "(drill 1)", kind="thru_hole", layers='"F&B.Cu" "*.Mask"'),
            pad("circle", "4 0", "2 2", "(drill 1)", kind="thru_hole", layers='"F.Cu"'),
            pad("trapezoid", "8 0 30", "3 2"), pad("roundrect", "12 0 30", "3 2"),
            pad("rect", "16 0 30", "3 2", "(roundrect_rratio 0.25)"),
            pad("custom", "20 0 30", "2 1", "(primitives (gr_line (start 0 0) (end 2 1) (width 0.2)))"),
            pad("oval", "0 5 30", "3 1", layers=both), pad("roundrect", "4 5 30", "3 2", layers=both),
            pad("circle", "8 5", "2 2", layers='"F.SilkS"'), pad("rect", "12 5", "2 2", layers='"F.Paste"')]
    return some + [pad("circle", "16 5", "2 2", "(drill 1)", kind="non_component")] * (major > 10)


def rare_items(major):
    """Every shape of pad and line, turned and on both sides, texts of every kind, and an outline with all that can be
    in one."""
    def pads(side, angle, some=PADS):
        return [pad(shape, f"{i % 5 * 5} {i // 5 * 5} {angle + i % 2 * 30}", size, more, f"{i}", kind,
                    '"*.Cu" "*.Mask"' if "hole" in kind else f'"{side}.Cu" "{side}.Mask"')
                for i, (kind, shape, size, more) in enumerate(some)]

    def lines(where, layer):
        some = LINES + ROUNDED * (major > 9) + ELLIPSES * (major > 10)
        return [draw(f"{where}_{kind}", place, layer, width, fill) for kind, place, width, fill in some]

    def texts(kind, layer, more=""):
        return [write(f"{kind[3:]}{i}", f"{12 * i} 30 {40 * i}", layer, kind, f"(justify {how} {more})")
                for i, how in enumerate(("left", "right", "left top", "right bottom", "top"))]

    parts = [part(*pads("F", 0), *lines("fp", "F.SilkS"), ref="U1", at=(30, 40, 0), kicad=major),
             part(*pads("F", 30), *lines("fp", "F.Fab"), *texts("fp_text user", "F.SilkS"), ref="U2", at=(80, 40, 30),
                  kicad=major),
             part(*pads("B", 0), *lines("fp", "B.Cu"), ref="U3", at=(30, 100, 180), side="B", kicad=major),
             part(*pads("B", 245), *texts("fp_text user", "B.SilkS", "mirror"), text_box("box", kind="fp"), ref="U4",
                  at=(80, 100, 245), side="B", kicad=major)]
    if major > 10:                                     # KiCad 11.0 RC1 scales the lines of custom pads twice
        parts.append(part(*pads("F", 30, PADS[:-2]), *lines("fp", "F.SilkS"), ref="U5", at=(130, 40, 30), kicad=11,
                          scale=1.5))
    odd = write("a{slash}b <1>", "9 9", "F.Fab", 'property "Value"')
    parts.append(part(*odd_pads(major), odd, ref="J${VALUE}", at=(60, -12, 0), kicad=major))
    poured = "".join(f'(filled_polygon (layer "{x}") {points(*box(100, -15, 6, 6))})' for x in ("F.Cu", "User.1"))
    poured = zone(f"(fill yes) {poured}", '"F.Cu" "User.1"', box(100, -15, 9, 9))
    if major == 9:
        poured = poured.replace('(net "GND")', '(net 1) (net_name "GND") (filled_areas_thickness no)')
    header = "yes" if major > 9 else "no"              # KiCad 9 draws the upright lines of the header too thin
    outline = [draw("gr_rect", "(start -20 -20) (end 180 130)", fill="no"),
               draw("gr_circle", "(center 150 100) (end 165 100)", fill="no"), ring(*box(145, 95, 10, 10)),
               ring((230, 50), (200, 50), (200, 20), (230, 20)).rpartition("\n")[0],
               draw("gr_curve", points((230, 20), (240, 20), (240, 50), (230, 50))), short_lines(0.004, x=170, y=0),
               ring(*box(-10, 120, 0.005, 0.005))]
    return [*parts, *outline, *lines("gr", "F.Cu"), *lines("gr", "User.1"), *texts("gr_text", "F.SilkS"),
            *texts("gr_text", "B.SilkS", "mirror"), text_box("one"),
            text_box("two", "yes", "(justify left top)", "B.Cu"), table("yes", header, "yes", "yes"),
            table("yes", header, "no", "yes", "In1.Cu"), dimension("center", layer="In2.Cu"),
            dimension("aligned", "(height -5)"), dimension("orthogonal", "(height -5) (orientation 0)", y=60, dy=3),
            dimension("leader", y=80), dimension("radial", "(leader_length 3)", y=100),
            target("plus", 40, 80), target("x", 50, 80), poured,
            write('${U1:REFERENCE} ~{CS} {slash} <a> \\"b\\" ${NOBODY}', "60 125"), write("one\\ntwo", "90 125")]


def old_items():
    """What KiCad 7 wrote in other words than KiCad 9."""
    def box_of_text(x, width):                         # without the room round its text
        return (f'(gr_text_box "a box" (start {x} 20) (end {x + 15} 26) (layer "Dwgs.User") {how[:-1]} '
                f'(justify left top)) (stroke (width {width}) (type solid)))')

    how = "(effects (font (size 1 1) (thickness 0.15)))"
    pads = [pad(at="-2 0 90", size="1 2", more='(net 1 "GND")'), pad("roundrect", "2 0 90", "1 2"),
            pad("circle", "6 0", "2 2", "(drill 1) (remove_unused_layers) (keep_end_layers)", kind="thru_hole",
                layers='"*.Cu" "*.Mask"')]
    resistor = (f'(footprint "lib:R" (layer "F.Cu") (tstamp "00000000-0000-0000-0000-000000000001") (at 20 20 90) '
                f'(attr smd) (fp_text reference "R1" (at 0 -2 90) (layer "F.SilkS") {how}) (fp_text value "10k" '
                f'(at 0 2 90) (layer "F.Fab") hide {how}) (fp_text user "${{VALUE}}" (at 0 4 90 unlocked) '
                f'(layer "F.Fab") {how}) {" ".join(pads)})')
    poured = zone(f'(filled_areas_thickness no) (fill yes) (filled_polygon (layer "B.Cu") (island) '
                  f'{points(*box(10, 30, 5, 5))})', '"B.Cu"', box(9, 29, 9, 9))
    return [resistor, draw("gr_rect", "(start 0 0) (end 60 40)", fill="none"), track(20, 22, 30, 30, more="(net 1)"),
            '(via blind (at 30 30) (size 0.8) (drill 0.4) (layers "F.Cu" "In1.Cu") (free) (net 1))',
            poured.replace('(net "GND")', '(net 1) (net_name "GND")'), box_of_text(10, 0.1),
            box_of_text(40, -0.000001)]                # a line of less than no width: it has no frame


def left(ours, theirs, near):
    """What is left of both lists when each of theirs takes one of ours with the same words and with numbers that are
    not further than `near` from its own."""
    ours, missing = sorted(ours), []
    for row in sorted(theirs):
        for own in ours:
            if all(a == b if isinstance(a, str) else abs(a - b) <= near for a, b in zip(own, row, strict=True)):
                ours.remove(own)
                break
        else:
            missing.append(row)
    return ours, missing


# ---------------------------------------------------------------- the placement file
def test_the_footprints_are_those_of_the_placement_file(pair, tmp_path):
    file, board = pair
    kicad("pcb", "export", "pos", "--format", "csv", "--units", "mm", "--side", "both", "-o", tmp_path / "pos.csv",
          file)
    with open(tmp_path / "pos.csv", encoding="utf-8", newline="") as f:
        theirs = [(r["Ref"], r["Val"], r["Side"], float(r["PosX"]), -float(r["PosY"]), float(r["Rot"]) % 360)
                  for r in csv.DictReader(f)]
    ours = [(f.ref, f.value, "top" if f.side == "front" else "bottom", f.x, f.y, f.angle % 360)
            for f in board.footprints if not f.nopos]
    assert left(ours, theirs, 0.001) == ([], [])


# ---------------------------------------------------------------- the statistics and the drill files
@pytest.mark.skipif(MAJOR < 10, reason="KiCad 9 has no board statistics")
def test_area_thickness_pads_vias_and_holes_are_those_of_kicads_statistics(pair, tmp_path):
    file, board = pair
    kicad("pcb", "export", "stats", "--format", "json", "--units", "mm", "-o", tmp_path / "stats.json", file)
    stats = json.loads((tmp_path / "stats.json").read_text(encoding="utf-8"))
    assert board.outlines and not board.gaps and stats["board"]["has_outline"]
    assert sum(map(area, board.outlines)) == pytest.approx(_number(stats["board"]["area"]), rel=2e-4)
    assert board.thickness == pytest.approx(_number(stats["board"]["board_thickness"]), abs=1e-4)
    kinds = Counter(p.kind for f in board.footprints for p in f.pads)
    stats["pads"]["smd"] += stats["pads"].get("non_component", 0)      # a new kind of KiCad 11, for a shield and such
    assert [kinds[k] for k in ("through", "smd", "edge", "hole")] == [
        stats["pads"][k] for k in ("through_hole", "smd", "connector", "npth")]
    assert Counter(v.kind for v in board.vias) == Counter(stats["vias"])

    title = {x.name: x.title for x in board.layers}
    ends = title[board.copper[0]], title[board.copper[-1]]
    ours = [(*ends, "plated" if p.kind != "hole" else "bare", *p.hole[2:4])
            for f in board.footprints for p in f.pads if p.hole]
    ours += [(title[v.top], title[v.bottom], "plated", v.drill, v.drill) for v in board.vias]
    theirs = [(h["start_layer"], h["stop_layer"], "plated" if h["plated"] else "bare", _number(h["x_size"]),
               _number(h["y_size"])) for h in stats["drill_holes"] for _ in range(h["count"])]
    assert left(ours, theirs, 1e-4) == ([], [])


def _number(text):
    return float(str(text).split()[0])


@pytest.mark.skipif(MAJOR != 9, reason="newer versions are compared with KiCad's statistics")
def test_the_holes_are_those_of_kicads_drill_files(pair, tmp_path):
    file, board = pair
    kicad("pcb", "export", "drill", "--format", "excellon", "--excellon-units", "mm", "--excellon-separate-th",
          "-o", f"{tmp_path}/", file)
    theirs = []
    for drl in tmp_path.glob("*.drl"):
        theirs += _drilled(drl.read_text(encoding="utf-8"), "bare" if "-NPTH" in drl.name else "plated")
    ours = [_way("plated" if p.kind != "hole" else "bare", *p.hole) for f in board.footprints for p in f.pads if p.hole]
    ours += [_way("plated", v.x, v.y, v.drill, v.drill, 0) for v in board.vias]
    assert left(ours, theirs, 0.002) == ([], [])


def _way(kind, x, y, w, h, angle):
    """A hole as a drill file has it: the width of the tool, and its way from end to end."""
    half, turn = abs(w - h) / 2, math.radians(angle if w > h else angle + 90)
    dx, dy = half * math.cos(turn), -half * math.sin(turn)
    a, b = sorted([(round(x - dx, 3), y - dy), (round(x + dx, 3), y + dy)])
    return kind, min(w, h), *a, *b


def _drilled(text, kind):
    """The holes of an Excellon file."""
    tools = {t: float(d) for t, d in re.findall(r"^(T\d+)C([\d.]+)", text, re.M)}
    out, tool = [], None
    for line in text.splitlines():
        tool = tools.get(line, tool)
        ends = [(float(x), -float(y)) for x, y in re.findall(r"X(-?[\d.]+)Y(-?[\d.]+)", line)]
        if ends:
            a, b = sorted((ends[0], ends[-1]))
            out.append((kind, tool, *a, *b))
    return out


# ---------------------------------------------------------------- the drawings
def test_our_copper_and_our_lines_are_those_kicad_draws(pair, pictures):
    file, board = pair
    for layer, picture in pictures.items():
        ours = copper(board, layer) if layer in board.copper else lines(board, layer)
        theirs, unsure = painted(picture)
        assert not outside(ours, theirs + unsure), f"{layer}: something of ours where KiCad has nothing"
        missing = outside(theirs, ours)
        if layer in board.copper:
            assert not missing, f"{layer}: copper of KiCad's that we do not have"
        elif not texts_as_shapes(file):                # the line to a text ends where the text begins, by estimate
            assert sum(length for *_, length in missing) < 0.1, f"{layer}: something of KiCad's that we do not have"


def test_our_texts_are_those_kicad_writes(pair, pictures):
    file, board = pair
    align, level = {"left": "start", "center": "middle", "right": "end"}, {"top": 1, "middle": 0.5, "bottom": 0}
    for layer in (x for x in board.layers if x.name in pictures):
        if layer.kind == "drawing" and file.stem != "by_hand":
            continue                                   # there are dimensions, whose texts KiCad makes anew
        ours, broken = [], set()
        for t in [t for f in board.footprints for t in f.texts] + board.texts:
            some = [line.strip() for line in t.text.split("\n") if line.strip()]
            if t.layer == layer.name and len(some) == 1:
                ours.append((some[0], align[t.align], str(t.mirror), t.x, t.y + level[t.level] * t.size,
                             round(t.angle, 3) % 360))
            elif t.layer == layer.name:                # KiCad writes each line for itself: only the words are compared
                broken.update(some)
        # KiCad 9 and 10 move the text of a text box by half of the line round it
        more, less = left(ours, written(pictures[layer.name]), 0.07)
        less = {words for words, *_ in less}
        assert less <= broken and (texts_as_shapes(file) or less == broken and not more), layer


def texts_as_shapes(file):
    """Does a board hold texts in a font of the computer, or cut out of a box? KiCad draws those as shapes."""
    return bool(re.search(r'\(face "|" knockout\)', file.read_text(encoding="utf-8")))


def written(svg):
    """[(words, their alignment, are they mirrored, x, y, angle)]: the texts KiCad puts into a drawing a second time and
    invisible, to be found by a search. y is on the line on which they stand, so it depends on their height."""
    out, turns = [], [0.0]
    for tag, more, words in re.findall(r"<(/?g|text)\b([^>]*)>([^<]*)", svg):
        if tag == "/g":
            turns.pop()
        elif tag == "g":
            turn = re.search(r"rotate\(([-\d.]+)", more)
            turns.append(round(-float(turn[1]), 3) % 360 if turn else turns[-1])
        elif words.strip():
            x, y = (float(re.search(rf'\b{k}="([-\d.]+)', more)[1]) for k in "xy")
            out.append((readable(html.unescape(words)).strip(), re.search(r'text-anchor="(\w+)"', more)[1],
                        str("scale(-1" in more), x, y, turns[-1]))
    return out


def lines(board, layer):
    """All lines and shapes we have on a layer that is not copper."""
    out = []
    for d in board.drawings + [d for f in board.footprints for d in f.drawings]:
        if d.layer == layer:
            out += [("poly", d.points)] if d.filled else []
            if d.width:
                ends = d.points[1:] + d.points[:1] if d.closed else d.points[1:]
                out += [("oval", *p, *q, d.width) for p, q in zip(d.points, ends)]
    return out


def copper(board, layer):
    """All shapes we have on a copper layer."""
    out = [s for f in board.footprints for p in f.pads if layer in p.layers for s in p.copper]
    order = board.copper
    out += [("circle", v.x, v.y, v.size / 2) for v in board.vias
            if order.index(v.top) <= order.index(layer) <= order.index(v.bottom)]
    for t in board.tracks:
        if t.layer == layer:
            points = t.points if len(t.points) == 2 else curves.arc(*t.points)
            out += [("oval", *p, *q, t.width) for p, q in zip(points, points[1:])]
    out += [("poly", points) for z in board.zones for on, points in z.fills if on == layer]
    return out + [s for d in board.drawn if d.layer == layer for s in d.shapes]


def painted(svg):
    """(the shapes in one of KiCad's drawings, without those of texts, and those that are drawn wrong): a circle that is
    smaller than its line is wide has another radius there than on the board."""
    out, wrong, styles, text = [], [], [{"fill": "none", "stroke": "none"}], 0
    for tag, more in re.findall(r"<(/?g|path|circle)\b([^>]*)>", svg):
        style = dict(re.findall(r"([\w-]+):\s*([^;\"]+)", (re.search(r'style="([^"]*)"', more) or " ")[0]))
        if tag == "/g":
            styles.pop()
            text = text if len(styles) > text else 0
        elif tag == "g":
            styles.append({**styles[-1], **style})
            if "stroked-text" in more and not text:
                text = len(styles) - 1
        elif not text:
            style = {**styles[-1], **style}
            filled, width = style["fill"] != "none", float(style["stroke-width"]) if style["stroke"] != "none" else 0.0
            if tag == "circle":
                x, y, r = (float(re.search(rf'\b{k}="([-\d.]+)"', more)[1]) for k in ("cx", "cy", "r"))
                if filled or r < width:
                    (out if filled else wrong).append(("circle", x, y, r + width / 2))
                    continue
                points, closed = curves.circle((x, y), r), True
            else:
                points, closed = _points(re.search(r'\bd="([^"]*)"', more)[1])
                if filled:
                    out.append(("poly", points))
            if width:
                ends = points[1:] + points[:1] if closed else points[1:]
                out += [("oval", *p, *q, width) for p, q in zip(points, ends)]
    return out, wrong


def _points(path):
    """(points, closed) of a path. KiCad writes lines, polygons, single arcs of a circle and single cubic curves."""
    n = [float(v) for v in re.findall(r"-?[\d.]+", path)]
    if "C" in path:
        return curves.bezier(list(zip(n[::2], n[1::2]))), False
    if "A" in path:
        x0, y0, r, _, _, large, sweep, x1, y1 = n
        half = math.dist((x0, y0), (x1, y1)) / 2
        up = math.sqrt(max(r * r - half * half, 0)) * (1 if large == sweep else -1) / (2 * half)
        cx, cy = (x0 + x1) / 2 - (y1 - y0) * -up, (y0 + y1) / 2 + (x1 - x0) * -up
        a, b = math.atan2(y0 - cy, x0 - cx), math.atan2(y1 - cy, x1 - cx)
        turn = (b - a) % (2 * math.pi) if sweep else -((a - b) % (2 * math.pi))
        return curves.circle((cx, cy), r, start=a, sweep=turn), False
    return list(zip(n[::2], n[1::2])), "Z" in path


def outside(some, others):
    """[(x, y, length)]: where a shape of `some` goes further than NEAR beyond the shapes of `others`. Both are compared
    along level lines: what a line has of `some` must be on what lines at the same height, or NEAR above or below it,
    have of `others`, made longer by NEAR at both ends."""
    inner = _spans(some, 0.0)
    wide = {}
    for shift in (-NEAR, 0.0, NEAR):
        for row, spans in _spans(others, shift).items():
            wide.setdefault(row, []).extend((a - NEAR, b + NEAR) for a, b in spans)
    out = []
    for row, spans in inner.items():
        there = _union(wide.get(row, []))
        for a, b in _union(spans):
            for c, d in there:
                if d <= a:
                    continue
                if c >= b:
                    break
                if c > a:
                    out.append((a, row * PITCH, c - a))
                a = max(a, d)
            if b > a:
                out.append((a, row * PITCH, b - a))
    return [(round(x, 3), round(y, 3), round(n, 3)) for x, y, n in out if n > 1e-3]


def _union(spans):
    out = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1] = out[-1][0], max(out[-1][1], b)
        else:
            out.append((a, b))
    return out


def _spans(shapes, shift):
    """{number of a level line: [(x0, x1), ...]}: what lines at y = number * PITCH + shift have of the shapes."""
    out = {}

    def rows(y0, y1):
        return range(math.ceil((y0 - shift) / PITCH), math.floor((y1 - shift) / PITCH) + 1)

    for s in shapes:
        if s[0] == "poly":
            hits, points = {}, s[1]
            for (ax, ay), (bx, by) in zip(points, points[1:] + points[:1]):
                if ay != by:
                    if ay > by:
                        ax, ay, bx, by = bx, by, ax, ay
                    for row in rows(ay, by):
                        y = row * PITCH + shift
                        if ay <= y < by:
                            hits.setdefault(row, []).append(ax + (bx - ax) * (y - ay) / (by - ay))
            for row, xs in hits.items():
                xs.sort()
                out.setdefault(row, []).extend(zip(xs[::2], xs[1::2]))
            continue
        ax, ay, bx, by, r = (*s[1:3], *s[1:4]) if s[0] == "circle" else (*s[1:5], s[5] / 2)
        length = math.hypot(bx - ax, by - ay)
        nx, ny = (-(by - ay) / length * r, (bx - ax) / length * r) if length else (0.0, 0.0)
        for row in rows(min(ay, by) - r, max(ay, by) + r):
            y, xs = row * PITCH + shift, []
            for cx, cy in ((ax, ay), (bx, by)):
                if abs(y - cy) <= r:
                    d = math.sqrt(r * r - (y - cy) ** 2)
                    xs += [cx - d, cx + d]
            for sign in (1, -1):
                y0, y1 = ay + sign * ny, by + sign * ny
                if min(y0, y1) <= y <= max(y0, y1) and y0 != y1:
                    xs.append(ax + sign * nx + (bx - ax) * (y - y0) / (y1 - y0))
            if xs:
                out.setdefault(row, []).append((min(xs), max(xs)))
    return out
