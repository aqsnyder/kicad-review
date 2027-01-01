"""The sheets, their parts and their nets against KiCad itself: its netlist, and its own drawing of every sheet. On all
its demo projects, on some written by hand with what these do not hold, and on the small ones of test_nets.py."""
import csv
import html
import json
import math
import pickle
import re
import shutil
import time
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest
from conftest import DEMOS, MAJOR, kicad, needs_kicad
from test_board_kicad import left
from test_nets import CASES
from test_sheets import (LIBS, MARKS, PLAIN, area, box, box_pin, bus, cross, door, entry, field, flag, font, ident,
                         image, junction, label, lib, note, pin, png, saved_by_kicad_6, sheet, symbol, wire, write)

from kicad_review import nets, parts, pcb, schematic
from kicad_review.text import readable, unescape

pytestmark = needs_kicad
LARGE = 10e6                                            # bytes: KiCad draws the sheets of the two largest too slowly
NEAR = 0.1 if MAJOR > 9 else 0.2                        # mm: KiCad 9 writes the numbers of pins a little further away


def demo_sheets():
    """KiCad's demo projects, as paths below the demo folder without their ending."""
    found = sorted(p for p in DEMOS.rglob("*.kicad_sch") if p.with_suffix(".kicad_pro").is_file())
    return [p.relative_to(DEMOS).with_suffix("").as_posix() for p in found]


# ---------------------------------------------------------------- what the demo projects do not hold
TURNS = [(angle, mirror) for angle in (0, 90, 180, 270) for mirror in ("", "(mirror x)", "(mirror y)")]
ALIGNED = [" ".join((a, b)).strip() for a in ("left", "", "right") for b in ("top", "", "bottom")]
PINS = ("line", "inverted", "clock", "inverted_clock", "input_low", "clock_low", "output_low", "edge_clock_high",
        "non_logic")
LABELS = ("input", "output", "bidirectional", "tri_state", "passive")


def drawn_by_hand():
    """Symbols, fields, texts, labels, flags, boxes and shapes in all their turns and alignments, on one large sheet."""
    libs, items = [*LIBS], []
    for i, shape in enumerate(PINS):
        four = [pin(n, x, y, angle, name=f"N{n}", length=5, shape=shape) for n, (x, y, angle) in enumerate(
            ((-10, 0, 0), (10, 0, 180), (0, 10, 270), (0, -10, 90)), 1)]
        libs.append(lib(f"P{i}", f"(rectangle (start -5 5) (end 5 -5) {PLAIN})", "".join(four)))
        items += [symbol(f"U{10 * i + k + 10}", 30 + 30 * i, 30 + 30 * k, f"P{i}", 90 * k) for k in (0, 1)]
    if MAJOR > 9:                                       # stacks of pins: longer than their pins, and one that fits
        for i, head in enumerate(("", "(pin_names (offset 0))")):
            libs.append(lib(f"S{i}", "", pin("[1,2,5-7,10]", -10, 0, 0, name="A", length=5) + pin(
                "[3,4]", 10, 0, 180, name="B", length=5) + pin("[A1,B2]", 0, 10, 270, length=3), head=head))
            items += [symbol(f"U{200 + 20 * i + k}", 40 + 40 * k, 540 + 40 * i, f"S{i}", angle, more=mirror)
                      for k, (angle, mirror) in enumerate(TURNS)]
    libs.append(lib("ODD", f'(text private "not shown" (at 0 5 0) {font()})', pin("1 2", 0, -5, 90, name="A B")))
    items += [symbol("U300", 40, 620, "ODD"), note("its last line is empty\\n", 60, 620)]
    for i, how in enumerate(ALIGNED):
        libs.append(lib(f"T{i}", f'(text "Drawn" (at 2.5 1.25 0) {font(how)}) (text "Up" (at 7 1 900) {font(how)}) '
                        f'(text_box "Two words" (at -9 5 0) (size 6 7) (margins 0.5 0.6 0.7 0.8) {PLAIN} {font(how)})',
                        pin(1, 0, 5, 270)))
        for k, (angle, mirror) in enumerate(TURNS):
            x, y = 30 + 30 * i, 100 + 25 * k
            items.append(symbol(f"R{20 * i + k + 10}", x, y, f"T{i}", angle, more=mirror, value="", fields=field(
                "Lies", "lies", x + 6, y - 2, 0, how) + field("Stands", "stands", x + 8, y + 3, 90, how)))
        items += [note(f"free {i}", 30 + 30 * i, 420, how, 90 * n) for n in (0, 1)]
        items += [f'(text_box "Some words in a box" (at {30 + 30 * i} {440 + 20 * n} {90 * n}) (size 15 15) '
                  f"(margins 1 2 1 1) {PLAIN} {font(how)})" for n in (0, 1)]
    for i, shape in enumerate(LABELS):
        for angle in (0, 90, 180, 270):
            x, y, how = 320 + 25 * i, 30 + angle / 3, "right" if angle > 90 else "left"
            items += [label("GLOB", x, y, "global_label", shape, angle, how),
                      door("SHEET", x, y + 120, shape=shape, angle=angle, how=how)]
            items += [label("LOCAL", x, y + 240, angle=angle, how=f"{how} bottom")] if not i else []
        items.append(box(f"Box {i}", "empty", 320 + 40 * i, 400, page=str(i + 2), pins=box_pin(
            "A", 320 + 40 * i, 405, 180, shape) + box_pin("B", 340 + 40 * i, 405, 0, shape) + box_pin(
            "C", 325 + 40 * i, 400, 90, shape) + box_pin("D", 325 + 40 * i, 420, 270, shape)))
    items += [flag("Class", 460 + 20 * i, 30 + angle / 3, shape, angle)
              for i, shape in enumerate(("dot", "round", "diamond", "rectangle")) for angle in (0, 90, 180, 270)]
    wide, thin = ("(stroke (width {}) (type default)) (fill (type {}))".format(*its) for its in ((0.5, "outline"),
                                                                                                 (0, "none")))
    items += [f"(polyline (pts (xy 460 160) (xy 470 165) (xy 465 170)) {thin})",
              f"(rectangle (start 480 160) (end 490 170) {wide})", f"(circle (center 505 165) (radius 5) {thin})",
              f"(arc (start 520 170) (mid 522 162) (end 530 160) {thin})", bus((460, 200), (470, 200), (480, 200)),
              entry(470, 200),
              f"(bezier (pts (xy 540 160) (xy 545 180) (xy 550 150) (xy 555 170)) {thin})", area(460, 220, 20, 10),
              wire((490, 200), (500, 200), (510, 200)), wire((500, 190), (500, 200)), junction(500, 200),
              cross(520, 200), image(png(300, 150), 540, 200), label("D[0..1]", 460, 200),
              symbol("U9", 480, 260, "AMP", marks=MARKS.replace("(dnp no)", "(dnp yes)")), symbol("R9", 520, 260)]
    line = "(stroke (width 0) (type default))"
    items.append(f"(table (column_count 2) (border (external yes) (header yes) {line}) (separators (rows yes) "
                 f"(cols yes) {line}) (column_widths 10 10) (row_heights 5 5) (cells "
                 + " ".join(f'(table_cell "{name}" (exclude_from_sim no) (at {x} {y} 0) (size 10 5) (margins 1 1 1 1) '
                            f'(span 1 1) (fill (type none)) {font("left top")} (uuid "{ident(name)}"))'
                            for name, x, y in (("A1", 540, 230), ("B1", 550, 230), ("A2", 540, 235), ("B2", 550, 235)))
                 + "))")
    return {"items": items, "libs": libs, "paper": '"A0"', "below": {"empty": []}}


def named_by_hand():
    """Fields, titles and values that ask for others, two levels of sheets, one of them used twice."""
    asks = field("Own", "mine") + field("Asks", "${Own}|${BOX}|${UP}|${TITLE}|${PRO}|${NOBODY}|${SHEETNAME}|"
                                                "${SHEETPATH}|${#}/${##}", 100, 50)
    refs = {"A/B": "R3", "C/B": "R4"}
    return {
        "items": [box("A", "mid", fields=field("UP", "up a"), page="2"),
                  box("C", "mid", 150, page="5", fields=field("UP", "up c"),
                      marks=MARKS.replace("(dnp no)", "(dnp yes)")),
                  symbol("R1", 50, 50, fields=asks)],
        "below": {"mid": [box("B", "low", on=["A", "C"], page="3", fields=field("BOX", "box ${UP}"))],
                  "low": sheet(symbol("R3", 50, 50, on=refs, fields=asks), id="low", page="", kicad=MAJOR,
                               title='(title "Below ${PRO}") (comment 2 "two")')},
        "title": '(title "${PRO} ${UP}") (rev "2") (date "2026-12-31") (company "${PROJECTNAME}")',
        "settings": {"text_variables": {name: "project" for name in ("PRO", "BOX", "UP", "TITLE")}}}


def two_at_the_top():
    tops = [{"filename": f"{file}.kicad_sch", "uuid": ident(id), "name": name}
            for file, id, name in (("second", "two", "Power ${V} "), ("top", "root", "Main"))]
    second = sheet(symbol("R2", 50, 50, on={"/two": "R2"}), label("LOC", 50, 45), box("A", "a", on=["/two"], page="3"),
                   id="own", page="1", kicad=MAJOR)
    return {"items": [symbol("R1", 50, 50), label("LOC", 50, 45)],
            "below": {"second": second, "a": [symbol("R3", 50, 50, on={"/two/A": "R3"}), label("LOC", 50, 45)]},
            "settings": {"schematic": {"top_level_sheets": tops}, "text_variables": {"V": "3V3"}}}


def suffixes():
    """The references of a sheet that is used twice, as KiCad 11 can write them."""
    return {"items": [box("A", "a", fields=field("Reference Suffix", "_A")),
                      box("B", "a", 150, page="3", fields=field("Reference Suffix", "_${Own}") + field("Own", "X"))],
            "below": {"a": [symbol("R1", 50, 50, on={"A": "R1", "B": "R1"})]},
            "settings": {"schematic": {"annotation": {"reused_sheet_suffixes": True}}}}


def marked_areas():
    """Rule areas that say which parts are not fitted, a part that is not placed, and design variants."""
    off = "(exclude_from_sim no) (in_bom no) (on_board yes) (dnp yes)"
    lite = '(variant (name "Lite") (dnp yes) (in_bom no) (in_pos_files no) (field (name "Value") (value "1k")))'
    return {"items": [area(40, 40, 11, 5.5, off), symbol("R1", 50, 50),
                      symbol("R2", 50, 70, marks=MARKS.replace("(dnp no)", "(in_pos_files no) (dnp no)")),
                      symbol("U1", 100, 50, "AMP", stored=lite), symbol("U1", 100, 80, "AMP", unit=3, stored=lite)],
            "settings": {"schematic": {"variants": [{"name": "Lite", "description": ""}]}}}


BY_HAND = {make.__name__: make for since, make in (
    (9, drawn_by_hand), (9, named_by_hand), (9, saved_by_kicad_6), (10, two_at_the_top), (10, marked_areas),
    (11, suffixes)) if MAJOR >= since}


# ---------------------------------------------------------------- one project after the other
def exported(root, kind, to, *how):
    """KiCad's netlist or its drawings. root must be a copy: KiCad writes a file beside it."""
    kicad("sch", "export", kind, *how, "-o", to, root)
    return to


def read(root):
    settings = json.loads(root.with_suffix(".kicad_pro").read_text(encoding="utf-8"))
    return schematic.read(root, settings.get("text_variables") or {}, settings, MAJOR)


@pytest.fixture(scope="module", params=[*demo_sheets(), *BY_HAND])
def project(request, demos, tmp_path_factory):
    folder = tmp_path_factory.mktemp("project")
    if request.param in BY_HAND:
        its = BY_HAND[request.param]()
        root = write(folder, *its.pop("items"), **{"kicad": MAJOR, **its})
    else:
        def others(place, names):
            return [n for n in names if not n.endswith((".kicad_sch", ".kicad_pro")) and not Path(place, n).is_dir()]

        file = demos / f"{request.param}.kicad_sch"
        root = Path(shutil.copytree(file.parent, folder / "copy", ignore=others)) / file.name
        for f in root.parent.rglob("*"):
            f.chmod(0o755 if f.is_dir() else 0o644)
    text = exported(root, "netlist", folder / "kicad.xml", "--format", "kicadxml").read_text(encoding="utf-8")
    start = time.process_time()
    plan = read(root)
    seconds = time.process_time() - start
    return SimpleNamespace(root=root, plan=plan, seconds=seconds, copy=pickle.dumps(plan), connected={},
                           netlist=nets.read_netlist(text), xml=ElementTree.fromstring(text),
                           large=sum(f.stat().st_size for f in root.parent.rglob("*.kicad_sch")) > LARGE)


def connected(project, by):
    """(the schematic with its nets, {net: class})"""
    if by not in project.connected:
        plan = pickle.loads(project.copy)               # much quicker than to read it again
        project.connected[by] = plan, nets.connect(plan, project.netlist if by == "the netlist" else None)
    return project.connected[by]


def test_a_project_is_read_in_seconds(project):
    assert project.seconds < 6                          # 2 for the largest one where this was written


def place(sheet):
    """The ids of a sheet's path as the netlist has them: without the one of the sheet at the top."""
    return "/" + "".join(f"{one}/" for one in sheet.ids.split("/")[2:])


def test_the_sheets_are_those_of_kicad_in_its_order(project):
    def said(x):
        block = x.find("title_block")
        return (x.get("name"), x.get("tstamps"), block.findtext("source"), *(block.findtext(key) or "" for key in (
            "title", "rev", "date", "company")), [c.get("value") for c in block.findall("comment")])

    ours = [(unescape(s.path), place(s), s.file.split("/")[-1], s.title, s.rev, s.date, s.company,
             (s.comments + [""] * 9)[:9]) for s in project.plan.sheets]
    theirs = [said(x) for x in project.xml.iterfind("design/sheet")]
    assert ours == theirs
    assert project.plan.notes == [] and project.plan.missing == []


def test_every_part_is_on_the_sheet_that_the_netlist_says(project):
    def said(text):         # KiCad 9 writes "~" for what is empty, 10 and 11 for a value, and they cut blanks at the ends
        return "" if text in (None, "~") else text if MAJOR == 9 else text.strip()

    placed = {(place(s), y.uuid): y for s in project.plan.sheets for y in s.symbols}
    for x in project.xml.iterfind("components/comp"):
        units = [placed[x.find("sheetpath").get("tstamps"), uuid] for uuid in x.findtext("tstamps").split()]
        first = min(units, key=lambda y: y.unit)
        assert {y.ref for y in units} == {x.get("ref")}
        assert [said(text) for text in (first.value, first.footprint, first.datasheet)] == [
            said(x.findtext(key)) for key in ("value", "footprint", "datasheet")]
        old = x.find("libsource").get("description") if MAJOR == 9 else None        # in files of KiCad 7 and older
        assert said(first.description) in (said(x.findtext("description")), old)
        assert {name: said(text) for name, text in first.fields.items()} == {
            f.get("name").replace("DESCRIPTION_1", "DESCRIPTION"): said(f.text) for f in x.iterfind("fields/field")
            if f.get("name") not in ("Footprint", "Datasheet", "Description")}
        marks = {p.get("name") for p in x.iterfind("property")}
        assert (first.dnp, first.nobom, first.offboard, first.nopos) == tuple(
            mark in marks for mark in ("dnp", "exclude_from_bom", "exclude_from_board", "exclude_from_pos_files"))
        for v in x.iterfind("variants/variant"):        # only KiCad 10 writes them, also what is no change
            its = {"dnp": first.dnp, "nobom": first.nobom, "nopos": first.nopos, **first.variants.get(v.get("name"), {})}
            theirs = {p.get("name"): p.get("value") == "1" for p in v.iterfind("property")}
            assert [its["dnp"], its["nobom"], its["nopos"]] == [
                theirs.get(mark, False) for mark in ("dnp", "exclude_from_bom", "exclude_from_pos_files")]
            assert its.get("value") == next((f.text for f in v.iter("field") if f.get("name") == "Value"), None)
    assert {y.ref for y in placed.values() if not y.power and y.ref[:1] != "#"} == {
        x.get("ref") for x in project.xml.iterfind("components/comp")}


@pytest.mark.parametrize("by", ["the netlist", "the rules"])
def test_pins_and_wires_are_on_the_nets_of_the_netlist(project, by):
    (plan, classes), its = connected(project, by), project.netlist
    assert plan.notes == []
    for s in plan.sheets:
        there = defaultdict(set)                        # {place: the nets that the netlist has there}
        for y in s.symbols:
            for p in y.pins if not y.power and y.ref[:1] != "#" else ():
                known = {net for net, _, _ in its.pins.get((y.ref, p.number), ())}
                there[p.x, p.y] |= known
                assert unescape(p.net) in known or not known and y.offboard, (s.path, y.ref, p.number)
        for w in s.wires:
            known = there.get((w.x1, w.y1), set()) | there.get((w.x2, w.y2), set())
            assert w.bus or not known or unescape(w.net) in known, (s.path, w)
    if by == "the netlist" or MAJOR > 9:                # KiCad 9 forgets the classes of some nets
        assert {unescape(net): kind for net, kind in classes.items() if unescape(net) in its.nets} == its.nets


def test_the_nets_in_a_bus_are_those_of_its_names(project):
    """A label with one of the names is on one of the nets, and the netlist knows all of them."""
    plan, _ = connected(project, "the netlist")
    for s in plan.sheets:
        for x in (x for x in [*s.labels, *(p for b in s.boxes for p in b.pins)] if x.nets is not None):
            names = {name for _, name in nets.members(x.text)}
            assert {y.net for y in s.labels if y.text in names and y.net} <= set(x.nets), (s.path, x.text)
            assert {unescape(net) for net in x.nets} <= project.netlist.nets.keys(), (s.path, x.text)


def test_a_part_has_the_pins_that_the_netlist_says(project):
    plan, _ = connected(project, "the netlist")
    have = {p.ref: {(number, unescape(net)) for number, _, net, _ in p.pins} for p in parts.join(None, plan)}
    want = {ref: set() for ref in project.netlist.parts}
    for (ref, number), some in project.netlist.pins.items():
        want[ref] |= {(number, net) for net, _, _ in some}
    assert have.keys() == want.keys()
    assert all(want[ref] <= have[ref] for ref in want)


# ---------------------------------------------------------------- the drawings
def test_our_drawing_of_a_sheet_is_that_of_kicad(project, tmp_path):
    if project.large:
        pytest.skip("KiCad needs too long to draw it")
    exported(project.root, "svg", tmp_path / "svg", "--exclude-drawing-sheet")
    for s in project.plan.sheets:
        svg = (tmp_path / "svg" / f"{drawn_as(project.plan, s)}.svg").read_text(encoding="utf-8")
        prefix = "File: " if MAJOR > 10 else ""         # of the files below the boxes: KiCad 11 does not write it
        ours = [middle(t.text.removeprefix(prefix), t.align, t.x, t.y, t.angle, t.size, t.level) for t in s.texts]
        file = (project.root.parent / s.file).read_text(encoding="utf-8")
        faces = re.findall(r'\(text "([^"]*)"[^"]*\(face "', file)               # in another font than KiCad's own
        assert left(*([row for row in once(some) if row[0] not in faces] for some in (ours, written(svg))), NEAR) == (
            [], []), s.path
        # KiCad draws a bar where we write "~", so our outline of such a label is longer
        if not any("~" in x.text and x.kind != "local" for x in [*s.labels, *(p for b in s.boxes for p in b.pins)]):
            ours, theirs = lines(s), kicads_lines(svg)
            assert (alone(ours, theirs), alone(theirs, ours)) == ([], []), s.path


def drawn_as(plan, sheet):
    """How KiCad names the drawing of a sheet: after the file at the top and the names of the boxes on the way down."""
    if sheet.up < 0:
        return Path(sheet.file).stem
    return f"{drawn_as(plan, plan.sheets[sheet.up])}-{sheet.name}"


def middle(words, align, x, y, angle, size, level="bottom"):
    """(words, the middle of the line that they stand on, angle, size)"""
    letters = schematic._Font([])
    letters.wide = size
    along = {"left": 0.5, "center": 0, "right": -0.5}[align] * schematic._length(words, letters)
    down = {"top": size, "middle": size / 2, "bottom": 0}[level]
    return words, *((x + down, y - along) if angle else (x + along, y + down)), angle, size


def once(rows):
    """Without those that are there twice."""
    return {tuple(v if isinstance(v, str) else round(v, 2) for v in row): row for row in rows}.values()


def written(svg):
    """The texts that KiCad puts into a drawing a second time and invisible, to be found by a search."""
    out, turns = [], [None]
    for tag, more, words in re.findall(r"<(/?g|text)\b([^>]*)>([^<]*)", svg):
        if tag == "/g":
            turns.pop()
        elif tag == "g":
            turns.append(re.search(r"rotate\(-90\S* ([-\d.]+) ([-\d.]+)", more) or turns[-1])
        elif words.strip():
            x, y, size = (float(re.search(rf'\b{key}="([-\d.]+)', more)[1]) for key in ("x", "y", "font-size"))
            align = {"start": "left", "middle": "center", "end": "right"}[re.search(r'text-anchor="(\w+)"', more)[1]]
            if turns[-1]:
                u, v = map(float, turns[-1].groups())
                x, y = u + y - v, v - x + u
            out.append(middle(readable(html.unescape(words)), align, x, y, 90 if turns[-1] else 0, size * 0.75))
    return out


def lines(sheet):
    """[(x1, y1, x2, y2)] of all lines that we draw but the crosses over parts, which KiCad draws larger."""
    out = [(w.x1, w.y1, w.x2, w.y2) for w in sheet.wires]
    for d in sheet.drawings:
        if d.layer != "dnp":
            out += [(*p, *q) for p, q in zip(d.points, d.points[1:] + d.points[:d.closed])]
    return out


def kicads_lines(svg):
    """The same from KiCad's drawing, without the letters, the page and the crosses."""
    out, groups = [], [(False, "")]                     # [(is it a letter, how it is drawn)]
    for tag, more in re.findall(r"<(/?g|path|circle|rect|line)\b([^>]*)>", svg):
        letter, style = groups[-1]
        style = more if "style=" in more else style
        if tag == "/g":
            groups.pop()
        elif tag == "g":
            groups.append((letter or "stroked-text" in more, style))
        elif not letter and "#F5F4EF" not in style and "#DC090D" not in style:
            n = {key: float(value) for key, value in re.findall(r'\b([a-z]+\d?)="([-\d.]+)"', more)}
            if tag == "line":
                points = [(n["x1"], n["y1"]), (n["x2"], n["y2"])]
            elif tag == "circle":
                points = turned(n["cx"], n["cy"], n["r"], 0, 360)
            elif tag == "rect":
                x, y, u, v = n["x"], n["y"], n["x"] + n["width"], n["y"] + n["height"]
                points = [(x, y), (u, y), (u, v), (x, v), (x, y)]
            else:
                points = path(re.search(r'\bd="([^"]*)"', more)[1])
            out += [(*p, *q) for p, q in zip(points, points[1:])]
    return out


def path(text):
    """The points of a path: of lines, of a cubic curve, or of an arc, which KiCad closes with lines if it is filled."""
    n = [float(v) for v in re.findall(r"-?[\d.]+", text.partition("L")[0] if "A" in text else text)]
    points = list(zip(n[::2], n[1::2]))
    if "C" in text:
        return [tuple((1 - t) ** 3 * a + 3 * (1 - t) ** 2 * t * b + 3 * (1 - t) * t * t * c + t ** 3 * d
                      for a, b, c, d in zip(*points)) for t in (i / 30 for i in range(31))]
    if "A" not in text:
        return points + points[:"Z" in text]
    x0, y0, r, _, _, large, sweep, x1, y1 = n
    half = math.dist((x0, y0), (x1, y1)) / 2
    up = math.sqrt(max(r * r - half * half, 0)) / half / 2 * (1 if large == sweep else -1)
    x, y = (x0 + x1) / 2 + (y1 - y0) * up, (y0 + y1) / 2 - (x1 - x0) * up
    a, b = (math.degrees(math.atan2(v - y, u - x)) for u, v in ((x0, y0), (x1, y1)))
    return turned(x, y, r, a, a + (b - a) % 360 if sweep else a - (a - b) % 360)


def turned(x, y, r, a, b):
    """Places on a circle, from one angle to another."""
    n = math.ceil(abs(b - a) / 5)
    return [(x + r * math.cos(t), y + r * math.sin(t))
            for t in (math.radians(a + (b - a) * i / n) for i in range(n + 1))]


def alone(some, others, near=0.12, step=0.4):
    """The places on some lines, one for each step, that have none of the other lines near them."""
    def places(rows, step):
        for x1, y1, x2, y2 in rows:
            n = math.ceil(math.hypot(x2 - x1, y2 - y1) / step) or 1
            yield from ((x1 + (x2 - x1) * i / n, y1 + (y2 - y1) * i / n) for i in range(n + 1))

    grid = {(round(x / near), round(y / near)) for x, y in places(others, near / 2)}
    return [(round(x, 2), round(y, 2)) for x, y in places(some, step) if not any(
        (round(x / near) + i, round(y / near) + k) in grid for i in (0, 1, -1) for k in (0, 1, -1))]


# ---------------------------------------------------------------- the rest
@pytest.mark.parametrize("name", [name for name, its in CASES.items() if MAJOR in its.versions])
def test_the_nets_of_the_small_projects_are_those_of_kicad(tmp_path, name):
    its = CASES[name]
    root = write(tmp_path, *its.items, **its.how, kicad=MAJOR)
    netlist = nets.read_netlist(exported(root, "netlist", tmp_path / "kicad.xml", "--format", "kicadxml").read_text(
        encoding="utf-8"))
    found = {net: {f"{ref}.{number}" for (ref, number), some in netlist.pins.items() if net in {n for n, _, _ in some}}
             for net in netlist.nets}
    assert {net: found.get(unescape(net)) for net in its.nets} == {net: set(p.split()) for net, p in its.nets.items()}
    assert {net: netlist.nets.get(net) for net in its.classes} == its.classes


@pytest.mark.skipif(MAJOR == 9, reason="it knows no design variants")
@pytest.mark.parametrize("name", ["", "Lite"])
def test_a_design_variant_gives_the_parts_list_of_kicad(tmp_path, name):
    lite = '(variant (name "Lite") (field (name "MPN") (value "M2")) (field (name "Gone") (value "x")))'
    more = {"value": "${MPN}", "fields": field("MPN", "M1") + field("Note", "${DNP} ${MPN}")}
    root = write(tmp_path, symbol("R1", 50, 50, stored=lite, **more), symbol("R2", 70, 50, **more),
                 box("A", "a", stored='(variant (name "Lite") (dnp yes))'),
                 below={"a": [symbol("R3", 50, 50, on={"A": "R3"}, stored=lite, **more),
                              symbol("R4", 70, 50, on={"A": "R4"}, **more)]},
                 settings={"schematic": {"variants": [{"name": "Lite", "description": ""}]}}, kicad=MAJOR)
    how = ["--variant", name] if name else []
    rows = exported(root, "bom", tmp_path / "parts.csv", "--fields", "Reference,Value,MPN,Note,${DNP}", *how)
    ours = []
    for y in (y for s in read(root).sheets for y in s.symbols):
        its = {"value": y.value, "dnp": y.dnp, **y.variants.get(name, {})}
        fields = {**y.fields, **its.get("fields", {})}
        ours.append([y.ref, its["value"], fields["MPN"], fields["Note"], "DNP" if its["dnp"] else ""])
    assert list(csv.reader(rows.read_text(encoding="utf-8").splitlines()[1:])) == ours


def test_the_parts_of_the_mixer_are_on_the_sheets_of_their_channels(demos):
    """The board keeps the name of the sheet with every footprint."""
    file = demos / "multichannel" / "multichannel_mixer.kicad_pcb"
    said = dict(re.findall(r'\(path "([^"]*)"\)\s*\(sheetname "([^"]*)"\)', file.read_text(encoding="utf-8")))
    board, plan = pcb.read(file), read(file.with_suffix(".kicad_sch"))
    some = parts.join(board, plan)
    assert len(some) == len(said) == 114
    assert all({plan.sheets[i].path for i, _ in p.symbols} == {said[board.footprints[p.footprint].path]} for p in some)
