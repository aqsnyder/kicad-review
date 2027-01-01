"""The board reader on small boards written by hand, in the formats of KiCad 9, 10 and 11. What it should give was found
out with KiCad itself, and tests/test_board_kicad.py compares the two."""
import hashlib
import math
import time

import pytest

from kicad_review import pcb
from kicad_review.errors import ReviewError

FORMATS = {7: 20221018, 9: 20241229, 10: 20260206, 11: 20261031}
LAYERS = '''(layers (0 "F.Cu" signal) (4 "In1.Cu" power "GND plane") (6 "In2.Cu" signal) (2 "B.Cu" signal)
    (13 "F.Paste" user) (15 "B.Paste" user) (5 "F.SilkS" user "F.Silkscreen") (7 "B.SilkS" user) (1 "F.Mask" user)
    (3 "B.Mask" user) (17 "Dwgs.User" user "User.Drawings") (25 "Edge.Cuts" user) (31 "F.CrtYd" user)
    (29 "B.CrtYd" user) (35 "F.Fab" user) (33 "B.Fab" user) (39 "User.1" user "Glue"))'''


def text(*items, kicad=10, head="", setup=""):
    """A board with these items, as a version of KiCad saves it."""
    nets = '(net 0 "") (net 1 "GND") (net 2 "/MCU/A")' if kicad <= 9 else ""
    version = f'(generator_version "{kicad}.0")' if kicad > 7 else ""
    return (f'(kicad_pcb (version {FORMATS.get(kicad, kicad)}) (generator "pcbnew") {version}\n'
            f'(general (thickness 1.6)) (paper "A4") {head} {LAYERS} (setup {setup}) {nets}\n'
            + "\n".join(items) + "\n)\n")


@pytest.fixture
def read(tmp_path):
    """read("(via ...)", ...) gives the board with these items as the reader sees it."""
    def make(*items, variables={}, **more):
        file = tmp_path / "power.kicad_pcb"
        file.write_text(text(*items, **more), encoding="utf-8")
        return pcb.read(file, variables)
    return make


def part(*items, ref="U1", at=(0, 0, 0), side="F", kicad=10, scale=1, uuid="u1"):
    """A footprint with these pads, lines and texts."""
    x, y, angle = at
    place = f"(at {x} {y} {angle})" if kicad < 11 else (
        f"(transform (translate {x} {y}) (rotate {angle}) (scale {scale} {scale}))")
    return (f'(footprint "lib:part" (layer "{side}.Cu") (uuid "{uuid}") {place} '
            f'(property "Reference" "{ref}" (at 0 0 0) (layer "{side}.Fab") (hide yes)) {" ".join(items)})')


def pad(shape="rect", at="0 0", size="2 1", more="", number="1", kind="smd", layers='"F.Cu" "F.Mask" "F.Paste"'):
    return f'(pad "{number}" {kind} {shape} (at {at}) (size {size}) {more} (layers {layers}))'


def through(more="(drill 0.5)", shape="circle", size="1 1", at="0 0", kind="thru_hole"):
    return pad(shape, at, size, more, kind=kind, layers='"*.Cu" "*.Mask"')


def track(x, y, to_x, to_y, layer="F.Cu", more="", width=0.2):
    return f'(segment (start {x} {y}) (end {to_x} {to_y}) (width {width}) (layer "{layer}") {more})'


def via(more="", kind="", layers='"F.Cu" "B.Cu"', at="5 6"):
    return f'(via {kind} (at {at}) (size 0.6) (drill 0.3) (layers {layers}) {more} (net "GND") (uuid "v1"))'


def points(*some):
    return f'(pts {" ".join(f"(xy {x} {y})" for x, y in some)})'


def zone(more="", layers='"F.Cu" "B.Cu"', outline=((0, 0), (9, 0), (9, 9), (0, 9))):
    return f'(zone (net "GND") (name "plane") (layers {layers}) (uuid "z1") (polygon {points(*outline)}) {more})'


def draw(kind, where, layer="Edge.Cuts", width=0.1, fill="", more=""):
    """A line or a shape: draw("gr_line", "(start 0 0) (end 1 0)")."""
    fill = f"(fill {fill})" if fill else ""
    return f'({kind} {where} (stroke (width {width}) (type solid)) {fill} (layer "{layer}") {more})'


def write(words, at="1 2", layer="F.SilkS", kind="gr_text", how="", more=""):
    """A text. how: its alignment and the like."""
    return f'({kind} "{words}" (at {at}) (layer "{layer}") {more} (effects (font (size 1.2 1) (thickness 0.1)) {how}))'


def box(x, y, w, h):
    return (x, y), (x + w, y), (x + w, y + h), (x, y + h)


def ring(*some, kind="gr_line", layer="Edge.Cuts"):
    """A closed outline, line by line."""
    return "\n".join(draw(kind, f"(start {a[0]} {a[1]}) (end {b[0]} {b[1]})", layer)
                     for a, b in zip(some, some[1:] + some[:1]))


def rounded(thing):
    """The same with all its numbers rounded, to compare it."""
    if isinstance(thing, (list, tuple)):
        return type(thing)(map(rounded, thing))
    return round(thing, 3) + 0.0 if isinstance(thing, float) else thing


def area(loop):
    return abs(sum(ax * by - bx * ay for (ax, ay), (bx, by) in zip(loop, loop[1:] + loop[:1]))) / 2


# ---------------------------------------------------------------- the file
@pytest.mark.parametrize("data, why", [
    (None, "cannot be read"), (b"", "is empty"), (b" \n", "is empty"),
    (b"\x89PNG\r\n\x1a\n\xff", "is damaged, or no KiCad board: it is not a text"),
    (b"(kicad_sch (version 20250114))", "is not a KiCad board"), (b"%PDF-1.4", "is not a KiCad board"),
    (b"(kicad_pcb (version " + b"9" * 5000 + b"))", "is not a KiCad board"),
    (b'(kicad_pcb (version 20171130) (host pcbnew "(5.1.5)-3"))', "KiCad 5 or older"),
    (b"(kicad_pcb (version 20260206))", "is damaged"),
    (b"(kicad_pcb (version 20260206) (layers))", "fewer than two copper layers"),
    (b'(kicad_pcb (version 20260206) (layers (0 "F.Cu" signal) (5 "F.SilkS" user)))', "fewer than two copper layers"),
    (text().encode() + b")", "parentheses do not match"),
    (text(part(pad(at="0 zero"))).encode(), "is damaged"), (text(part(pad(at="0 nan"))).encode(), "is damaged"),
    (text(part(pad(at="0 nan", layers='"F.Mask"'))).encode(), "is damaged"),
    (text(track(0, 0, "1e400", 0)).encode(), "is damaged"), (text(via(at="1 -inf")).encode(), "is damaged"),
    (text("\n<<<<<<< HEAD\n(net)\n=======\n(net)\n>>>>>>> other\n").encode(), "git merge")])
def test_a_file_that_is_no_board_is_refused_in_one_line(tmp_path, data, why):
    file = tmp_path / "power.kicad_pcb"
    if data is not None:
        file.write_bytes(data)
    with pytest.raises(ReviewError) as e:
        pcb.read(file)
    said = str(e.value)
    assert said.startswith("power.kicad_pcb ") and why in said and "\n" not in said and str(tmp_path) not in said


def test_a_board_that_is_cut_off_is_refused_wherever_it_ends(tmp_path):
    file = tmp_path / "power.kicad_pcb"
    whole = text(part(pad(), through()), write("R1 (10k)"), kicad=9)
    for end in range(whole.index("(generator"), len(whole.rstrip()), 3):
        file.write_text(whole[:end], encoding="utf-8")
        with pytest.raises(ReviewError, match="power.kicad_pcb is cut off or damaged"):
            pcb.read(file)


def test_a_file_is_read_however_its_words_are_spaced(tmp_path):
    file = tmp_path / "power.kicad_pcb"
    file.write_bytes(text(part(pad())).replace("(kicad_pcb (version", "\n( kicad_pcb(version").encode())
    assert len(pcb.read(file).footprints) == 1


def test_a_board_says_which_file_it_is_and_which_kicad_saved_it(read, tmp_path):
    b = read(kicad=9)
    assert b.sha256 == hashlib.sha256((tmp_path / "power.kicad_pcb").read_bytes()).hexdigest()
    assert (b.path.name, b.format, b.notes) == ("power.kicad_pcb", "20241229 (KiCad 9.0)", [])


def test_a_newer_format_is_read_and_said(read):
    b = read(part(pad()), kicad=20991231)
    assert len(b.footprints) == 1 and ["newer KiCad" in n for n in b.notes] == [True]


def test_a_board_of_kicad_7_is_read_too(read):
    """It has the reference and the value of a part as texts, and other words for some things."""
    b = read('(footprint "lib:R" (layer "F.Cu") (tstamp "t1") (at 1 2) (property "Sheetfile" "a.kicad_sch") '
             '(attr smd exclude_from_bom) (fp_text reference "R1" (at 0 0) (layer "F.SilkS") (tstamp "t2")) '
             '(fp_text value "10k" (at 0 1) (layer "F.Fab") hide (tstamp "t3")) '
             '(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net 1 "GND") (tstamp "t4")))', kicad=7)
    fp, = b.footprints
    assert (b.format, fp.ref, fp.value, fp.uuid, fp.nobom) == ("20221018 (KiCad 6 or 7)", "R1", "10k", "t1", True)
    assert fp.fields == {}
    assert ([t.text for t in fp.texts], fp.pads[0].uuid, fp.pads[0].net) == (["R1"], "t4", "GND")


def test_the_missing_parenthesis_of_early_kicad_9_does_not_hide_the_rest(read):
    b = read(part(pad(more="(teardrops (curved_edges no)filter_ratio 0.9) (enabled yes))"), pad()), part(pad()),
             track(0, 0, 1, 0), kicad=9)
    assert ([len(f.pads) for f in b.footprints], len(b.tracks)) == ([2, 1], 1)


def test_the_file_is_parsed_once_for_both_readers(read, monkeypatch):
    texts, parse = [], pcb.parse
    monkeypatch.setattr(pcb, "parse", lambda text: texts.append(text) or parse(text))
    read(part(pad()))
    assert len(texts) == 1


def test_what_is_not_read_is_counted_in_the_notes(read):
    picture = '(image (at 1 1) (layer "F.SilkS") (data "iVBORw0KGgo="))'
    assert read(picture, picture, "(hologram (at 1 1))", write("@{2 * 3} mm")).notes == [
        "Reference pictures are left out (2)", "Texts that KiCad calculates, @{...}, are shown as they are written (1)",
        'Unknown items "hologram" are left out (1)']


@pytest.mark.parametrize("item, said", [
    ("(drill_map (at 1 1))", "Drill maps are left out"), ("(drill_chart (at 1 1))", "Drill charts are left out"),
    ("(stackup_table (at 1 1))", "Tables of the stack-up are left out"),
    (draw("gr_line", "(start 0 0) (end 9 0)", "F.SilkS", more="(start_shape none) (end_shape arrow)"),
     "Arrows and other shapes at the ends of lines are left out"),
    (draw("gr_line", "(start 0 0) (end 9 0)", "F.Cu").replace("solid", "dash"),
     "Hatched and dashed copper is shown as solid copper"),
    (draw("gr_rect", "(start 0 0) (end 9 9)", "F.Cu", fill="reverse_hatch"),
     "Hatched and dashed copper is shown as solid copper")])
def test_what_is_left_out_or_shown_simpler_is_said(read, item, said):
    assert read(item).notes == [said + " (1)"]


def test_what_only_kicad_11_writes_is_no_surprise(read):
    """A part that makes its own body, one that is no part of the circuit, and two things that are not on the board."""
    body = '(model (type extruded) (overall_height 1.5) (body_pcb_gap 0.1) (layer "F.CrtYd") (material plastic))'
    b = read(part(pad("circle", more="(drill 0.5)", kind="non_component"), body, '(custom_property "a" "b")', kicad=11),
             '(grid_item xy (at 30 30) (extent 10 10) (spacing 1 1) (uuid "g1"))', kicad=11)
    fp, = b.footprints
    assert (fp.pads[0].kind, fp.pads[0].hole, fp.models, b.notes) == ("smd", (), [], [])


def test_the_title_block_has_the_variables_of_the_project_filled_in(read):
    """Only these: "${REVISION}" is the project's own, and one text of the title block does not know the others."""
    b = read(write("${TITLE} ${REVISION}"), write("${COMPANY}"), write("${COMMENT1}"),
             head='(title_block (title "Motor ${KIND}") (date "2026-01-02") (rev "${REVISION}") (company "A{slash}B") '
                  '(comment 1 "${TITLE}: ${FILENAME}") (comment 3 "${NOT_KNOWN}") (comment 5 ""))',
             variables={"KIND": "Board", "REVISION": "C"})
    assert (b.title, b.rev, b.date, b.company) == ("Motor Board", "C", "2026-01-02", "A/B")
    assert b.comments == ["${TITLE}: power.kicad_pcb", "", "${NOT_KNOWN}"]
    assert [x.text for x in b.texts] == ["Motor Board C", "A/B", "Motor Board: power.kicad_pcb"]


def test_a_layer_has_kicads_name_the_boards_title_a_kind_and_a_side(read):
    layers = {x.name: (x.title, x.kind, x.side) for x in read().layers}
    assert list(layers)[:5] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu", "F.Paste"]
    some = "F.Cu", "In1.Cu", "B.SilkS", "F.CrtYd", "B.Mask", "Dwgs.User", "Edge.Cuts", "User.1"
    assert [layers[x] for x in some] == [
        ("F.Cu", "copper", "front"), ("GND plane", "copper", "inner"), ("B.Silkscreen", "silk", "back"),
        ("F.Courtyard", "courtyard", "front"), ("B.Mask", "mask", "back"), ("User.Drawings", "drawing", ""),
        ("Edge.Cuts", "edge", ""), ("Glue", "drawing", "")]


# ---------------------------------------------------------------- the outline
SQUARE = ring(*box(20, 20, 30, 30))
CIRCLE = draw("gr_circle", "(center 80 80) (end 98 80)", fill="no")
ROUND = math.pi * 18 ** 2


@pytest.mark.parametrize("items, outer, cutouts", [
    (SQUARE, [900], []),
    (CIRCLE, [ROUND], []),
    (draw("gr_poly", points((20, 20), (50, 20), (60, 40), (20, 50))), [900], []),
    (draw("gr_rect", "(start 50 50) (end 20 20)", more="(radius 4)"), [900 - (4 - math.pi) * 16], []),
    (draw("gr_ellipse", "(center 50 50) (major_radius 20) (minor_radius 10) (rotation_angle 30)"),
     [200 * math.pi], []),
    (ring((50, 50), (20, 50), (20, 20), (50, 20)).rpartition("\n")[0]        # three lines and a curve
     + draw("gr_curve", points((50, 20), (60, 20), (60, 50), (50, 50))), [1080], []),
    (draw("gr_arc", "(start 20 20) (mid 50 -10) (end 80 20)") + draw("gr_arc", "(start 20 20) (mid 50 50) (end 80 20)"),
     [math.pi * 900], []),
    (draw("gr_arc", "(start 20 20) (mid 60 60) (end 20.0035 19.9965)"), [math.pi * 800], []),
    (part(ring(*box(-15, -20, 30, 40), kind="fp_line"), at=(60, 60, 30)), [1200], []),
    (SQUARE + ring(*box(60, 20, 30, 30)), [900, 900], []),
    (CIRCLE + ring(*box(75, 75, 10, 10)), [ROUND], [100]),
    (ring(*box(75, 75, 10, 10)) + CIRCLE, [ROUND], [100]),
    (ring(*box(0, 0, 90, 90)) + ring(*box(10, 10, 60, 60)) + SQUARE, [8100, 900], [3600]),
    (SQUARE + ring(*box(50, 50, 10, 10)), [900, 100], []),
    (SQUARE + ring(*box(30, 45, 5, 5)), [900], [25]),
    (CIRCLE + ring((98, 80), (80, 98), (62, 80), (80, 62)), [ROUND], [648]),
    (SQUARE + ring(*box(30, 30, 0.005, 0.005)), [900], [2.5e-5])],
    ids=["lines", "a circle", "a polygon", "a rounded rectangle", "an ellipse", "a curved side", "two arcs",
         "an arc all round", "a part", "two boards", "a cutout", "the cutout first", "a board in a cutout",
         "two that touch at a corner", "a cutout along a side", "one that touches the edge", "a tiny cutout"])
def test_the_outline_is_found_however_it_is_drawn(read, items, outer, cutouts):
    b = read(items)
    assert sorted(map(area, b.outlines), reverse=True) == pytest.approx(outer, rel=5e-4)
    assert [area(x) for x in b.cutouts] == pytest.approx(cutouts, rel=5e-4) and not b.gaps


def open_square(gap):
    return SQUARE.replace("(start 20 20)", f"(start {20 + gap} 20)")


def test_ends_closer_than_a_hundredth_of_a_millimetre_are_one_point(read):
    b = read(open_square(0.0099))
    assert (len(b.outlines), b.gaps) == (1, [])


def test_an_open_outline_shows_where_it_is_open(read):
    b = read(open_square(0.0101))
    assert (b.outlines, rounded(sorted(b.gaps))) == ([], [(20, 20), (20.01, 20)])


def short_lines(step, off=0, x=40, y=40):
    """A circle of 1 mm as a program without curves draws it: with lines of `step` mm that miss each other by `off`."""
    n = round(math.pi / step)
    ends = [(round(x - 0.5 * math.cos(math.tau * i / n), 6), round(y + 0.5 * math.sin(math.tau * i / n), 6))
            for i in range(n)]
    lines = [draw("gr_line", f"(start {a[0] + (-1) ** i * off} {a[1]}) (end {b[0]} {b[1]})")
             for i, (a, b) in enumerate(zip(ends, ends[1:] + ends[:1]))]
    return "\n".join(lines[::2] + lines[1::2])


@pytest.mark.parametrize("step, off", [(0.004, 0), (0.001, 0), (0.005, 0.0007), (0.02, 0.003)])
def test_lines_shorter_than_the_gaps_that_are_bridged_are_an_outline_too(read, step, off):
    b = read(short_lines(step, off))
    assert [area(x) for x in b.outlines] == pytest.approx([math.pi / 4], rel=0.01) and not b.gaps


@pytest.mark.parametrize("loose", ["(start 50 20) (end 60 20)", "(start 30 30) (end 40 30)",
                                   "(start 20 20) (end 50 20)"])
def test_a_line_too_much_does_not_take_the_board_away(read, loose):
    b = read(SQUARE, draw("gr_line", loose))
    assert [area(x) for x in b.outlines] == [900] and len(b.gaps) == 2


@pytest.mark.parametrize("dot", [("gr_line", "(start 30 30) (end 30 30)"), ("gr_circle", "(center 30 30) (end 30 30)"),
                                 ("gr_rect", "(start 30 30) (end 30 30)")])
def test_a_dot_is_no_cutout_and_said_to_be_loose(read, dot):
    """KiCad's own rule check finds a fault in each of them."""
    b = read(SQUARE, draw(*dot))
    assert ([area(x) for x in b.outlines], b.cutouts, b.gaps) == ([900], [], [(30, 30)])


def test_an_outline_with_very_many_holes_is_read_quickly(read):
    places = [(i % 40 * 3 + 2, i // 40 * 3 + 2) for i in range(800)]
    holes = [draw("gr_circle", f"(center {x} {y}) (end {x + 1} {y})") for x, y in places]
    start = time.perf_counter()
    b = read(ring(*box(0, 0, 200, 100)), *holes)
    assert (len(b.outlines), len(b.cutouts)) == (1, 800) and time.perf_counter() - start < 2


@pytest.mark.parametrize("one, again", [
    (CIRCLE, CIRCLE), (SQUARE, draw("gr_rect", "(start 50 50) (end 20 20)", fill="no")),
    (CIRCLE, CIRCLE.replace("98 80", "98.004 80")), (ring(*box(20.006, 20.006, 29.988, 29.988)), SQUARE)])
def test_a_loop_drawn_twice_is_one_board_and_said(read, one, again):
    b = read(one, again)
    assert (len(b.outlines), b.cutouts) == (1, [])
    assert b.notes == ["Loops of the outline that are drawn twice are read once (1)"]


def test_loops_that_cross_are_said(read):
    """KiCad 9 finds nothing wrong with a cutout that goes over the edge. Newer ones call it a malformed outline."""
    b = read(SQUARE, ring(*box(45, 30, 10, 10)))
    assert b.crossed == [(45, 30)] and not b.gaps and not b.notes


# ---------------------------------------------------------------- the parts
@pytest.mark.parametrize("kicad", [9, 10, 11])
def test_a_part_has_its_place_its_angle_and_its_side(read, kicad):
    front, back = read(part(at=(10, 20, 90), kicad=kicad), part(at=(30.5, 40, -45), side="B", kicad=kicad),
                       kicad=kicad).footprints
    assert (front.x, front.y, front.angle, front.side) == (10, 20, 90, "front")
    assert (back.x, back.y, back.angle, back.side) == (30.5, 40, -45, "back")


def test_parts_with_the_same_reference_or_with_none_stay_apart(read):
    hole = through("(drill 0.5) (remove_unused_layers yes) (keep_end_layers yes)")
    b = read(*(part(hole, ref=ref, at=(5 * i, 0, 0)) for i, ref in enumerate(("S1", "S1", "", "", "S1"))),
             track(5, 0, 5, 9, "In1.Cu"), track(15, 0, 15, 9, "In2.Cu"))
    assert [(f.ref, f.x, f.pads[0].x) for f in b.footprints] == [
        ("S1", 0, 0), ("S1", 5, 5), ("", 10, 10), ("", 15, 15), ("S1", 20, 20)]
    assert [f.pads[0].layers[1:-1] for f in b.footprints] == [(), ("In1.Cu",), (), ("In2.Cu",), ()]


def test_a_reference_can_be_any_text(read):
    refs = "A{slash}1", "${VALUE}1", "R<1>", "${NOBODY}", "R 1"
    b = read(*(part(pad(), '(property "Value" "10k")', ref=ref) for ref in refs))
    assert [(f.ref, len(f.pads)) for f in b.footprints] == [
        ("A/1", 1), ("10k1", 1), ("R<1>", 1), ("${NOBODY}", 1), ("R 1", 1)]


@pytest.mark.parametrize("word, flags", [("", []), ("dnp", ["dnp"]), ("exclude_from_bom", ["nobom"]),
                                         ("exclude_from_pos_files", ["nopos"]), ("board_only", ["boardonly"])])
def test_not_fitted_and_not_in_the_parts_list_are_different_things(read, word, flags):
    fp, = read(part(f"(attr through_hole {word})")).footprints
    assert [k for k in ("dnp", "nobom", "nopos", "boardonly") if getattr(fp, k)] == flags and fp.kind == "through"


def test_a_part_has_its_fields_with_their_variables_filled_in(read):
    fields = {"Value": "10k", "Datasheet": "https://example.com/${MPN}.pdf", "Description": "a{slash}b",
              "MPN": "RC0402", "Rated": "${VALUE} ${LIMIT}", "ki_fp_filters": "R_*", "Sheetfile": "power.kicad_sch",
              "KiLib_Generator": "r.py"}
    fields = (f'(property "{name}" "{value}")' for name, value in fields.items())
    models = '(model "r.step")', '(model "off.step" (hide yes))', '(model "off in KiCad 7.step" hide)'
    fp, = read(part('(path "/a/b")', *fields, *models, ref="R1"), variables={"LIMIT": "1%"}).footprints
    assert (fp.ref, fp.value, fp.lib, fp.path, fp.uuid) == ("R1", "10k", "lib:part", "/a/b", "u1")
    assert (fp.datasheet, fp.description) == ("https://example.com/RC0402.pdf", "a/b")
    assert (fp.fields, fp.models) == ({"MPN": "RC0402", "Rated": "10k 1%"}, ["r.step"])


def test_the_body_of_a_part_is_its_courtyard_else_its_drawing_else_its_pads(read):
    yard = ring((-3, -2), (3, -2), (3, 2), (0, 2), kind="fp_line", layer="F.CrtYd")
    hole = draw("fp_circle", "(center 0 0) (end 1 0)", "F.CrtYd", fill="no")
    other_side = draw("fp_line", "(start -9 -9) (end 9 9)", "B.CrtYd")
    fab = draw("fp_line", "(start -2.5 1.5) (end 2.5 -1.5)", "F.Fab")
    pads = pad(at="-2 0 30", size="1 1") + pad("oval", at="2 0 30", size="1 1")
    parts = (yard, hole, other_side, fab, pads), (other_side, fab, pads), (pads,), ()
    bodies = [f.body for f in read(*(part(*items, at=(50, 50, 30)) for items in parts)).footprints]
    assert [area(b) for b in bodies] == pytest.approx([18, 15, 5, 0])
    assert sorted(math.dist(p, (50, 50)) for p in bodies[0]) == pytest.approx([2] + [math.hypot(3, 2)] * 3)


def test_a_tiny_mark_of_another_program_is_not_the_body_of_a_part(read):
    """Programs that turn the parts of a shop into KiCad's put a dot of 0.06 mm on the fabrication layer."""
    dot = draw("fp_circle", "(center 0 0) (end 0.03 0)", "F.Fab", 0.06)
    pads = pad(at="-2 0", size="1 1"), pad(at="2 0", size="1 1")
    with_a_dot, without = read(part(dot, *pads), part(*pads)).footprints
    assert area(with_a_dot.body) == pytest.approx(5) == area(without.body)


# ---------------------------------------------------------------- the pads
@pytest.mark.parametrize("shape, size, more, copper", [
    ("circle", "2 2", "", [("circle", 10, 20, 1)]),
    ("oval", "3 1", "", [("oval", 9, 20, 11, 20, 1)]),
    ("oval", "1 3", "", [("oval", 10, 19, 10, 21, 1)]),
    ("oval", "2 2", "", [("circle", 10, 20, 1)]),
    ("rect", "4 2", "", [("poly", [(8, 19), (12, 19), (12, 21), (8, 21)])]),
    ("rect", "4 2", "(drill (offset 1 0.5))", [("poly", [(9, 19.5), (13, 19.5), (13, 21.5), (9, 21.5)])]),
    ("trapezoid", "3 2", "(rect_delta 1 0)", [("poly", [(8.5, 21.5), (11.5, 20.5), (11.5, 19.5), (8.5, 18.5)])]),
    ("trapezoid", "3 2", "", [("poly", [(8.5, 21), (11.5, 21), (11.5, 19), (8.5, 19)])]),      # KiCad's library has one
    ("rect", "4 2", "(roundrect_rratio 0.25)", [("poly", [(8, 19), (12, 19), (12, 21), (8, 21)])]),
    ("roundrect", "4 2", "(roundrect_rratio 0) (chamfer_ratio 0.25) (chamfer top_left)",
     [("poly", [(8, 19.5), (8.5, 19), (12, 19), (12, 21), (8, 21)])]),
    ("roundrect", "4 2", "(roundrect_rratio 0) (chamfer_ratio 0.25) (chamfer top_right bottom_left bottom_right)",
     [("poly", [(8, 19), (11.5, 19), (12, 19.5), (12, 20.5), (11.5, 21), (8.5, 21), (8, 20.5)])]),
    ("custom", "1 1", "(primitives)", [("circle", 10, 20, 0.5)]),
    ("custom", "1 1", f'''(options (anchor circle)) (primitives (gr_line (start 0 0) (end 2 1) (width 0.2))
        (gr_poly {points((0, 0), (2, 0), (0, 2))} (width 0) (fill yes))
        (gr_circle (center 1 1) (end 1 2) (width 0.2) (fill yes)))''',
     [("circle", 10, 20, 0.5), ("oval", 10, 20, 12, 21, 0.2), ("poly", [(10, 20), (12, 20), (10, 22)]),
      ("circle", 11, 21, 1.1)])])
def test_a_pad_has_the_exact_shape_of_its_copper(read, shape, size, more, copper):
    p = read(part(pad(shape, "0 0", size, more), at=(10, 20, 0))).footprints[0].pads[0]
    assert rounded(p.copper) == copper


@pytest.mark.parametrize("more", ["(roundrect_rratio 0.25)", ""])                          # it is KiCad's own default
def test_the_round_corners_of_a_pad_are_round(read, more):
    p = read(part(pad("roundrect", "0 0", "3 2", more))).footprints[0].pads[0]
    assert area(p.copper[0][1]) == pytest.approx(6 - (4 - math.pi) * 0.25, abs=0.01)
    assert max(x for x, _ in p.copper[0][1]) == pytest.approx(1.5)


def test_a_pads_place_turns_with_its_part_but_its_angle_is_the_boards(read):
    turned, not_turned = read(part(pad(at="3 0 90"), pad(at="3 0"), at=(10, 20, 90))).footprints[0].pads
    assert (turned.x, turned.y) == pytest.approx((10, 17)) == (not_turned.x, not_turned.y)
    assert sorted(rounded(turned.copper[0][1])) == [(9.5, 16), (9.5, 18), (10.5, 16), (10.5, 18)]
    assert sorted(rounded(not_turned.copper[0][1])) == [(9, 16.5), (9, 17.5), (11, 16.5), (11, 17.5)]


def test_a_scaled_part_has_larger_pads_further_apart_and_wider_lines(read):
    line = draw("fp_line", "(start 0 0) (end 2 0)", "F.SilkS", 0.2)
    fp, = read(part(pad(at="3 0"), line, at=(10, 20, 0), kicad=11, scale=1.5), kicad=11).footprints
    assert sorted(rounded(fp.pads[0].copper[0][1])) == [(13, 19.25), (13, 20.75), (16, 19.25), (16, 20.75)]
    assert (fp.drawings[0].points, fp.drawings[0].width) == ([(10, 20), (13, 20)], pytest.approx(0.3))


def test_a_pad_is_on_the_layers_it_names_not_on_the_side_of_its_part(read):
    pads = read(part(pad(), pad(layers='"B.Cu" "B.Mask"'), pad(kind="connect", layers='"F.Cu" "F.Mask"'), through(),
                     pad(layers='"F&B.Cu"'), pad(layers='"F.Paste"'))).footprints[0].pads
    assert [(p.kind, p.layers, p.openings) for p in pads] == [
        ("smd", ("F.Cu",), ("F.Paste", "F.Mask")), ("smd", ("B.Cu",), ("B.Mask",)), ("edge", ("F.Cu",), ("F.Mask",)),
        ("through", ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu"), ("F.Mask", "B.Mask")), ("smd", ("F.Cu", "B.Cu"), ()),
        ("smd", (), ("F.Paste",))]
    assert all(p.copper for p in pads)                 # one that only opens the paste has its shape there


def test_a_plated_hole_is_on_all_copper_layers_even_if_its_file_names_only_some(read):
    some = '"F&B.Cu" "*.Mask"', '"F.Cu"', '"*.Mask"'
    pads = read(part(*(pad("circle", more="(drill 1)", kind="thru_hole", layers=x) for x in some))).footprints[0].pads
    assert [p.layers for p in pads] == [("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")] * 3


def test_a_bare_hole_and_a_pad_without_copper_have_no_number(read):
    """KiCad drops it, so that no net can be joined to them."""
    pads = read(part(through(kind="np_thru_hole"), pad(layers='"F.Paste"'), pad())).footprints[0].pads
    assert [p.number for p in pads] == ["", "", "1"]


def test_a_pad_that_names_the_silkscreen_is_drawn_there_too(read):
    """It is so in many old libraries."""
    layers = '"F.Cu" "F.SilkS" "F.Mask"'
    fp, = read(part(pad("oval", size="3 1", layers=layers), pad(layers=layers), at=(10, 20, 0))).footprints
    assert [(d.layer, d.points, d.width, d.filled) for d in fp.drawings] == [
        ("F.SilkS", [(9, 20), (11, 20)], 1, False), ("F.SilkS", [*box(9, 19.5, 2, 1)], 0, True)]
    assert [p.layers for p in fp.pads] == [("F.Cu",)] * 2


def test_a_hole_has_its_width_its_height_and_its_angle(read):
    pads = read(part(through(), through("(drill oval 2.6 0.8)", "oval", "3 1.5", "5 0 30"),
                     through("(drill 0.6 (offset 0.5 0))", "rect", "2 1", "9 0"), at=(10, 20, 0))).footprints[0].pads
    assert [p.hole for p in pads] == [(10, 20, 0.5, 0.5, 0), (15, 20, 2.6, 0.8, 30), (19, 20, 0.6, 0.6, 0)]
    assert (pads[2].x, pads[2].y) == (19.5, 20)        # its copper stands beside the hole


def test_a_bare_hole_has_copper_only_where_its_pad_is_larger(read):
    pads = read(part(*(through(f"(drill {drill})", shape, size, kind="np_thru_hole") for shape, size, drill in (
        ("circle", "2 2", "2"), ("oval", "3 1", "oval 3 1"), ("circle", "3 3", "2"))))).footprints[0].pads
    assert [(p.kind, len(p.layers), len(p.copper), p.hole[2:4]) for p in pads] == [
        ("hole", 0, 0, (2, 2)), ("hole", 0, 0, (3, 1)), ("hole", 4, 1, (2, 2))]


def test_nets_are_numbers_up_to_kicad_9_and_names_from_10(read):
    old = read(part(pad(more='(net 2 "/MCU/A")'), pad()), track(0, 0, 1, 0, more="(net 1)"), kicad=9)
    new = read(part(pad(more='(net "/MCU/A")'), pad()), track(0, 0, 1, 0, more='(net "GND")'))
    for b in (old, new):
        assert ([p.net for p in b.footprints[0].pads], b.tracks[0].net) == (["/MCU/A", ""], "GND")
    some = (track(0, 0, 1, 0, more=f"(net {name})") for name in ("GND", '"5"', '""'))      # KiCad needs no quotes
    assert [t.net for t in read(*some).tracks] == ["GND", "5", ""]


def test_a_pin_has_its_plain_name_and_its_type(read):
    def pins(names, kicad=10):
        some = (pad(number=str(i), more=f'(pinfunction "{name}") (pintype "power_in")')
                for i, name in enumerate(names, 1))
        return [(p.name, p.type) for p in read(part(*some), kicad=kicad).footprints[0].pads]
    with_numbers = "VDD_1", "IO{slash}2_2", "Pin_3_3"
    assert pins(with_numbers) == [("VDD", "power_in"), ("IO/2", "power_in"), ("Pin_3", "power_in")]
    assert [name for name, _ in pins(("VDD", "IO_2", "Pin_3", "GND"))] == ["VDD", "IO_2", "Pin_3", "GND"]
    assert [name for name, _ in pins(with_numbers, kicad=9)] == ["VDD_1", "IO/2_2", "Pin_3_3"]
    shield = pad(number="", more='(pinfunction "SH_")')
    assert [p.name for p in read(part(pad(more='(pinfunction "VDD_1")'), shield)).footprints[0].pads] == ["VDD", "SH_"]


def test_copper_that_is_shown_simpler_than_it_is_is_said(read):
    b = read(part(pad(more="(padstack (mode front_inner_back))"), through("(drill 0.5) (backdrill (size 0.8))")),
             via("(padstack (mode custom))"), via("(remove_unused_layers yes) (keep_end_layers yes)", at="9 9"))
    assert b.notes == [
        "Pads and vias that are drilled back, counterbored or countersunk are shown with all of their copper (1)",
        "Pads with another shape on some layers are shown with the one of the top layer (1)",
        "Vias have no ring of copper on layers where nothing joins them, but are shown with one (1)",
        "Vias with another size on some layers are shown with the one of the top layer (1)"]


# ---------------------------------------------------------------- tracks, vias and zones
def test_a_track_keeps_its_exact_width_and_an_arc_its_three_points(read):
    line, arc = read(track(1, 2, 3, 4, "B.Cu", '(net "A") (uuid "t1")', 0.2032), '(arc (start 0 0) (mid 1 1) (end 2 0) '
                     '(width 0.15) (layers "F.Cu" "F.Mask") (net ""))').tracks
    assert (line.net, line.layer, line.width, line.points) == ("A", "B.Cu", 0.2032, [(1, 2), (3, 4)])
    assert (arc.net, arc.layer, arc.points, line.uuid) == ("", "F.Cu", [(0, 0), (1, 1), (2, 0)], "t1")


def test_a_via_has_its_kind_and_its_two_layers(read):
    vias = read(via(), via(kind="blind", layers='"F.Cu" "In1.Cu"'), via(kind="buried", layers='"In1.Cu" "In2.Cu"'),
                via(kind="micro", layers='"B.Cu" "In2.Cu"')).vias
    assert [(v.kind, v.top, v.bottom) for v in vias] == [("through", "F.Cu", "B.Cu"), ("blind", "F.Cu", "In1.Cu"),
                                                         ("buried", "In1.Cu", "In2.Cu"), ("micro", "In2.Cu", "B.Cu")]
    assert (vias[0].net, vias[0].x, vias[0].y, vias[0].size, vias[0].drill) == ("GND", 5, 6, 0.6, 0.3)


@pytest.mark.parametrize("kicad, setup, says, covered", [
    (9, "", "", "front back"), (9, "(tenting front)", "", "front"), (9, "(tenting none)", "", ""),
    (9, "(tenting none)", "(tenting front back)", "front back"), (9, "(tenting front back)", "(tenting back)", "back"),
    (10, "", "", "front back"), (10, "(tenting (front yes) (back no))", "", "front"),
    (10, "(tenting (front no) (back no))", "(tenting (front yes) (back none))", "front"),
    (11, "(tenting (front yes) (back yes))", "(tenting (front none) (back no))", "front"),
    (9, "(tenting front back) (pcbplotparams (viasonmask yes))", "", ""),
    (10, "(tenting (front no) (back no)) (pcbplotparams (viasonmask no))", "", "front back")])
def test_a_via_is_covered_where_it_says_so_else_as_the_board_says(read, kicad, setup, says, covered):
    whole, blind = read(via(says), via(says, "blind", '"F.Cu" "In1.Cu"'), kicad=kicad, setup=setup).vias
    assert whole.tented == tuple(covered.split())
    assert blind.tented == tuple(side for side in whole.tented if side == "front")         # it does not reach the back


def test_copper_on_layers_the_board_does_not_have_is_left_out_and_said(read):
    b = read(track(0, 0, 1, 0, "In7.Cu"), via(layers='"F.Cu" "In7.Cu"'), zone(layers='"In7.Cu"'))
    assert (b.tracks, b.vias, b.zones) == ([], [], [])
    assert b.notes == ["Tracks, vias and zones on copper layers that the board does not have are left out (3)"]


def test_a_zone_has_its_outline_and_the_copper_that_was_poured(read):
    copper = f'(filled_polygon (layer "B.Cu") {points(*box(1, 1, 5, 5))})'
    poured, nothing_left, never = read(zone(f"(priority 3) (fill yes (thermal_gap 0.5)) {copper}"), zone("(fill yes)"),
                                       zone("(fill (thermal_gap 0.5))")).zones
    assert (poured.net, poured.name, poured.layers, poured.priority) == ("GND", "plane", ("F.Cu", "B.Cu"), 3)
    assert (poured.outline, poured.fills) == ([*box(0, 0, 9, 9)], [("B.Cu", [*box(1, 1, 5, 5)])])
    assert [z.filled for z in (poured, nothing_left, never)] == [True, True, False]
    assert not (poured.rule or poured.keepout or poured.teardrop)


@pytest.mark.parametrize("kicad, more, said", [(9, "", 1), (9, "(filled_areas_thickness no)", 0), (10, "", 0)])
def test_copper_that_kicad_5_poured_is_said_to_be_shown_too_small(read, kicad, more, said):
    """Its fills had a line round them, which is copper too. Every later version says that its own have none."""
    b = read(zone(f'{more} (fill yes) (filled_polygon (layer "B.Cu") {points(*box(1, 1, 5, 5))})'), kicad=kicad)
    assert b.notes == ["Zones that KiCad 5 filled are shown without the line round their copper (1)"] * said


def test_a_zone_without_corners_is_none(read):
    nothing = '(zone (net "GND") (layers "F.Cu") (uuid "z2") (fill yes))'
    assert [z.uuid for z in read(zone(outline=()), nothing, zone().replace('"z1"', '"z3"')).zones] == ["z3"]


def test_a_hole_in_the_outline_of_a_zone_stays_a_hole(read):
    outline = read(zone(f"(polygon {points(*box(2, 2, 3, 3))})")).zones[0].outline
    assert [pcb.in_polygon(outline, x, y) for x, y in ((1, 5), (3, 4), (7, 6))] == [True, False, True]


def test_a_filled_zone_that_is_no_copper_is_a_drawing(read):
    b = read(zone(f'(fill yes) (filled_polygon (layer "F.SilkS") {points(*box(1, 1, 5, 5))})', '"F.SilkS"'))
    assert [(d.layer, d.points, d.filled) for d in b.drawings] == [("F.SilkS", [*box(1, 1, 5, 5)], True)]


def test_a_keep_out_says_what_it_forbids_and_a_teardrop_what_it_is(read):
    keepout, named, teardrop = read(
        zone("(keepout (tracks not_allowed) (vias not_allowed) (pads allowed) (copperpour not_allowed))"),
        zone("(keepout (tracks allowed) (vias allowed))"), zone("(attr (teardrop (type padvia))) (fill yes)")).zones
    assert (keepout.rule, keepout.keepout) == (True, ("tracks", "vias", "copperpour"))
    assert (named.rule, named.keepout) == (True, ())   # an area that a rule of the project speaks of
    assert (teardrop.rule, teardrop.teardrop) == (False, True)


@pytest.mark.parametrize("kicad", [9, 10, 11])
def test_a_zone_in_a_part_stands_where_it_is_on_the_board(read, kicad):
    """KiCad 11 writes its corners as the part sees them, older ones as the board does. None of them pours it."""
    seen_by_part, seen_by_board = [(0, 0), (2, 0), (2, 1)], [(10, 20), (10, 18), (11, 18)]
    corners = seen_by_part if kicad == 11 else seen_by_board
    poured = f'(fill yes) (filled_polygon (layer "F.Cu") {points(*corners)})'
    b = read(zone(), part(zone(poured, outline=corners), at=(10, 20, 90), kicad=kicad), kicad=kicad)
    assert b.footprints[0].zones == [1]
    assert (rounded(b.zones[1].outline), b.zones[1].fills) == (seen_by_board, [])


# ---------------------------------------------------------------- what is drawn and written
def test_copper_that_is_drawn_is_as_wide_as_its_line(read):
    own = part(draw("fp_line", "(start 0 0) (end 2 0)", "F.Cu", 0.3), ref="NT1", at=(10, 20, 90))
    b = read(draw("gr_line", "(start 0 0) (end 9 0)", "F.Cu", 0.5, more='(net "ANT") (uuid "d1")'), own,
             draw("gr_circle", "(center 5 5) (end 7 5)", "F.Cu", 0.2, "yes"),
             draw("gr_poly", points((0, 0), (4, 0), (0, 4)), "B.Cu", 0.2, "yes"))
    of_part, line, disc, poly = b.drawn
    assert (line.net, line.layer, line.shapes, line.uuid) == ("ANT", "F.Cu", [("oval", 0, 0, 9, 0, 0.5)], "d1")
    assert disc.shapes == [("circle", 5, 5, 2.1)]
    assert (poly.layer, poly.shapes[0], len(poly.shapes)) == ("B.Cu", ("poly", [(0, 0), (4, 0), (0, 4)]), 4)
    assert (of_part.ref, rounded(of_part.shapes)) == ("NT1", [("oval", 10, 20, 10, 18, 0.3)])
    assert not b.drawings and not b.footprints[0].drawings                  # it is kept in one place


def test_a_drawing_keeps_its_width_and_says_if_it_is_closed_and_filled(read):
    b = read(draw("gr_line", "(start 0 0) (end 9 0)", "F.SilkS", 0.12),
             draw("gr_line", "(start 0 0) (end 9 0)", "User.1", 0),
             draw("gr_rect", "(start 0 0) (end 2 1)", "Dwgs.User", 0, "yes"),
             draw("gr_circle", "(center 0 0) (end 1 0)", "B.SilkS", 0.2, "no"))
    assert [(d.layer, d.width, d.closed, d.filled) for d in b.drawings] == [
        ("F.SilkS", 0.12, False, False), ("User.1", 0.1, False, False),     # KiCad draws a line of no width so wide
        ("Dwgs.User", 0, True, True), ("B.SilkS", 0.2, True, False)]
    rect, circle = (d.points for d in b.drawings[2:])
    assert rect == [*box(0, 0, 2, 1)] and len(circle) > 20
    assert [math.hypot(*p) for p in circle] == pytest.approx([1] * len(circle))


def test_a_polygon_that_does_not_say_if_it_is_filled_is_filled_unless_it_is_the_outline(read):
    some = (draw("gr_poly", points(*box(0, 0, 9, 9)), layer) for layer in ("F.SilkS", "Edge.Cuts"))
    assert [(d.layer, d.filled) for d in read(*some).drawings] == [("F.SilkS", True), ("Edge.Cuts", False)]


def test_a_text_says_where_and_how_it_is_written(read):
    a, b = read(write("REV A", "1 2 30", how="(justify left bottom)"),
                '(gr_text "back" (at 3 4) (layer "B.SilkS") (uuid "x1") '
                '(effects (font (size 2 1.5) (bold yes) (italic yes)) (justify right mirror)))').texts
    assert (a.text, a.layer, a.x, a.y, a.angle, a.size) == ("REV A", "F.SilkS", 1, 2, 30, 1.2)
    assert (a.align, a.level, a.bold, a.italic, a.mirror) == ("left", "bottom", False, False, False)
    assert (b.align, b.level, b.bold, b.italic, b.mirror) == ("right", "middle", True, True, True)
    assert (b.size, b.uuid) == (2, "x1")


def test_a_text_reads_as_kicad_writes_it_on_the_board(read):
    words = "${TITLE} ${title} ${LAYER} ${LINE}", "~{CS} A{slash}B", "one\\ntwo", "${ab:VALUE}", "${NOBODY}", "${EMPTY}"
    b = read(part(write("${REFERENCE} ${Value} ${mpn}", kind="fp_text user"), '(property "Value" "10k")',
                  '(property "MPN" "X1")', uuid="ab"), *map(write, words),
             head='(title_block (title "Motor"))', variables={"LINE": "3", "EMPTY": ""})
    assert b.footprints[0].texts[0].text == "U1 10k X1"
    assert [t.text for t in b.texts] == ["Motor ${title} F.Silkscreen 3", "~CS A/B", "one\ntwo", "10k", "${NOBODY}"]


@pytest.mark.parametrize("kicad, shown", [(9, "${R1:VALUE}"), (10, "10k"), (11, "10k")])
def test_a_text_can_name_a_part_by_its_reference_from_kicad_10_on(read, kicad, shown):
    """It is the first one if several parts have the same."""
    some = (part(f'(property "Value" "{value}")', ref="R1", uuid=value, kicad=kicad) for value in ("10k", "22k"))
    assert [x.text for x in read(write("${R1:VALUE}"), *some, kicad=kicad).texts] == [shown]


def test_hidden_texts_of_a_part_are_left_out(read):
    def field(name, value, more="", how=""):
        return write(value, kind=f'property "{name}"', layer="F.Fab", more=more, how=how)
    b = read(part(field("Value", "10k"), field("MPN", "X1", more="(hide yes)"), field("Maker", "M", how="(hide yes)"),
                  write("K", kind="fp_text user"), write("gone", kind="fp_text user", more="(hide yes)"),
                  write("for the library", kind="fp_text user", layer="Dwgs.User"), '(private_layers "Dwgs.User")'),
             write("KiCad does not hide this one", how="(hide yes)"))
    fp, = b.footprints
    assert [t.text for t in fp.texts] == ["10k", "K"] and fp.fields == {"MPN": "X1", "Maker": "M"}
    assert [t.text for t in b.texts] == ["KiCad does not hide this one"]


def test_a_text_of_a_part_is_kept_upright_unless_it_is_unlocked(read):
    locked, up, free = read(part(write("a", "1 0 180", kind="fp_text user"), write("b", "1 0 270", kind="fp_text user"),
                                 write("c", "1 0 180", kind="fp_text user", more="(unlocked yes)"),
                                 at=(10, 20, 180))).footprints[0].texts
    assert rounded([(t.x, t.y, t.angle) for t in (locked, up, free)]) == [(9, 20, 0), (9, 20, 90), (9, 20, 180)]


def test_a_text_on_copper_is_copper_too(read):
    b = read(part(write("K", kind="fp_text user", layer="F.Cu"), ref="D1"),
             write("+5V", layer="B.Cu").replace('"B.Cu"', '"B.Cu" knockout'))
    assert [(t.text, t.layer) for t in b.footprints[0].texts + b.texts] == [("K", "F.Cu"), ("+5V", "B.Cu")]
    assert [(d.text, d.layer, d.x, d.y, d.shapes, d.ref) for d in b.drawn] == [
        ("K", "F.Cu", 1, 2, [], "D1"), ("+5V", "B.Cu", 1, 2, [], "")]
    assert b.notes == ["Copper with a text cut out of it is shown as the text alone (1)"]


def text_box(words, border="yes", how="", layer="Dwgs.User", kind="gr"):
    return (f'({kind}_text_box "{words}" (start 10 20) (end 30 26) (margins 1 0.8 1 0.8) (layer "{layer}") '
            f'(effects (font (size 1 1) (thickness 0.1)) {how}) (border {border}) (stroke (width 0.1) (type solid)))')


def test_a_text_box_has_a_frame_and_its_text_inside(read):
    words = "a first line that is too long for its box"
    b = read(text_box(words, how="(justify left top)"), text_box("plain", border="no"))
    assert [(d.layer, d.points, d.width) for d in b.drawings] == [("Dwgs.User", [*box(10, 20, 20, 6), (10, 20)], 0.1)]
    broken, plain = b.texts
    assert (broken.x, broken.y, broken.align, broken.level) == (11, 20.8, "left", "top")
    assert broken.text.split() == words.split() and max(map(len, broken.text.split("\n"))) in range(15, 21)
    assert (plain.text, plain.x, plain.y, plain.align, plain.level) == ("plain", 20, 23, "center", "middle")


def test_a_text_box_of_kicad_7_says_less(read):
    """The room round its text is not written, and a line of less than no width is none."""
    old = text_box("a", how="(justify left top)").replace("(margins 1 0.8 1 0.8)", "").replace("(border yes)", "")
    b = read(old.replace("(width 0.1)", "(width -0.000001)"), old, kicad=7)
    assert [(x.x, x.y) for x in b.texts] == [(10.75, 20.75)] * 2 and [d.width for d in b.drawings] == [0.1]


def test_a_text_that_is_cut_out_of_copper_is_said(read):
    box = text_box("+5V", layer="B.Cu").replace("(border yes)", "(border yes) (knockout yes)")
    assert read(box, box.replace("B.Cu", "F.SilkS")).notes == [
        "Copper with a text cut out of it is shown as the text alone (1)"]


def table(external, header, rows, cols, layer="Dwgs.User"):
    """A table with two rows and two columns, and the lines it asks for."""
    cells = " ".join(f'(table_cell "c{i}" (start {i % 2 * 10} {i // 2 * 5}) (end {i % 2 * 10 + 10} {i // 2 * 5 + 5}) '
                     f'(margins 1 1 1 1) (span 1 1) (layer "{layer}") (effects (font (size 1 1) (thickness 0.1))))'
                     for i in range(4))
    return (f'(table (column_count 2) (layer "{layer}") (border (external {external}) (header {header}) '
            f'(stroke (width 0.3) (type solid))) (separators (rows {rows}) (cols {cols}) '
            f'(stroke (width 0.1) (type solid))) (column_widths 10 10) (row_heights 5 5) (cells {cells}))')


def test_a_table_has_its_texts_and_only_the_lines_it_asks_for(read):
    whole, plain, header = (read(table(*says.split())) for says in ("yes yes yes yes", "no no no no", "no yes no no"))
    assert [t.text for t in whole.texts] == ["c0", "c1", "c2", "c3"] == [t.text for t in plain.texts]
    assert {d.width for d in whole.drawings} == {0.1, 0.3} and not plain.drawings
    level = {tuple(sorted(d.points)) for d in header.drawings if d.points[0][1] == d.points[1][1]}
    assert level == {((0, 5), (10, 5)), ((10, 5), (20, 5))}


def dimension(kind, more="", x=0, y=0, dy=0, layer="Dwgs.User", how="", frame=0):
    """A dimension of 20 mm, a line with an arrow that leads to a text ("leader"), or the cross on a middle ("center"),
    which has no text."""
    own = '(units_format 0) (override_value "20 mm")' if kind == "leader" else "(units_format 1)"
    words = "" if kind == "center" else (f'(format (prefix "") (suffix "") (units 2) {own} (precision 0)) '
                                         f'{write("20 mm", f"{x + 10} {y - 6} 0", layer, how=how)}')
    own = f"(text_frame {frame})" if kind == "leader" else "(extension_height 0.6)" if "height" in more else ""
    return (f'(dimension (type {kind}) (layer "{layer}") {points((x, y), (x + 20, y + dy))} {more} {words} (style '
            f'(thickness 0.1) (arrow_length 1) (text_position_mode 2) {own} (extension_offset 0.5)))')


def test_a_dimension_has_its_lines_and_its_text(read):
    b = read(dimension("aligned", "(height -5)"))
    assert [(t.text, t.x, t.y) for t in b.texts] == [("20 mm", 10, -6)]
    assert rounded([d.points for d in b.drawings[:3]]) == [
        [(0, -5), (20, -5)], [(0, -0.5), (0, -5.6)], [(20, -0.5), (20, -5.6)]]
    assert {d.width for d in b.drawings} == {0.1} and len(b.drawings) == 7                 # and the two arrow heads
    cross, = read(dimension("center", layer="F.Cu")).drawn
    assert cross.shapes == [("oval", -20, 0, 20, 0, 0.1), ("oval", 0, 20, 0, -20, 0.1)]


def test_a_dimension_can_measure_along_one_axis_only(read):
    level, upright = (rounded([d.points for d in read(dimension("orthogonal", f"(height -5) (orientation {way})", dy=4)
                                                      ).drawings[:3]]) for way in (0, 1))
    assert level == [[(0, -5), (20, -5)], [(0, -0.5), (0, -5.6)], [(20, 3.5), (20, -5.6)]]
    assert upright == [[(-5, 0), (-5, 4)], [(-0.5, 0), (-5.6, 0)], [(19.5, 4), (-5.6, 4)]]


@pytest.mark.parametrize("kind, more, start, end", [
    ("leader", "", (20, 0), (11.796, -4.9225)), ("radial", "(leader_length 3)", (23, 0), (12.118, -5.0225))])
def test_a_line_that_leads_to_a_text_ends_where_the_text_begins(read, kind, more, start, end):
    line = read(dimension(kind, more)).drawings[-1].points
    assert line[0] == start and line[1] == pytest.approx(end, abs=0.001)


def test_the_frame_round_a_text_stands_where_the_text_does(read):
    def frame(kind, how=""):
        xs, ys = zip(*read(dimension("leader", frame=kind, how=how)).drawings[-1].points)
        return min(xs), max(xs), min(ys), max(ys)

    left, right, top, bottom = frame(1)
    assert 5 < right - left < 8 and left + right == pytest.approx(20)
    assert (top, bottom) == pytest.approx((-7.0775, -4.9225))
    assert frame(1, "(justify left)")[0] == pytest.approx(9.5) == frame(1, "(justify right mirror)")[0]
    assert frame(1, "(justify right)")[1] == pytest.approx(10.5) == frame(1, "(justify left mirror)")[1]
    left, right, top, bottom = frame(2)
    assert right - left == pytest.approx(bottom - top, abs=0.02) and top + bottom == pytest.approx(-12)


def target(kind, x, y, layer="Dwgs.User"):
    """A mark to lay films on each other: a ring with a cross ("plus") or with two slanted lines ("x")."""
    return f'(target {kind} (at {x} {y}) (size 3) (width 0.15) (layer "{layer}"))'


def test_marks_for_films_are_drawn(read):
    small, across, down, large, falling, rising = (d.points for d in read(target("plus", 40, 40),
                                                                          target("x", 10, 40)).drawings)
    assert [math.dist(p, (40, 40)) for p in small] == pytest.approx([1] * len(small))
    assert [math.dist(p, (10, 40)) for p in large] == pytest.approx([1.5] * len(large))
    assert (across, down) == ([(41.5, 40), (38.5, 40)], [(40, 41.5), (40, 38.5)])
    assert (falling, rising) == ([(11.5, 41.5), (8.5, 38.5)], [(11.5, 38.5), (8.5, 41.5)])


def test_a_barcode_has_at_least_its_place(read):
    b = read('(barcode (at 10 10 0) (layer "F.SilkS") (size 6 4) (text "123"))')
    assert [d.points[:-1] for d in b.drawings] == [[*box(7, 8, 6, 4)]]
    assert b.notes == ["Barcodes are shown as an empty box (1)"]


@pytest.mark.parametrize("item", [
    track(1, 1, 1, 1), '(arc (start 1 1) (mid 1 1) (end 1 1) (width 0.2) (layer "F.Cu"))', zone(outline=()),
    draw("gr_arc", "(start 1 1) (mid 1 1) (end 1 1)"), draw("gr_curve", points(*[(1, 1)] * 4)),
    draw("gr_poly", points((1, 1), (1, 1))), draw("gr_ellipse", "(center 1 1) (major_radius 0) (minor_radius 0)"),
    *(part(pad(shape, size="0 0", more="(roundrect_rratio 0.2) (rect_delta 0 0)")) for shape in (
        "circle", "oval", "rect", "roundrect", "trapezoid", "custom")),
    *(dimension(kind, "(height 0)").replace("(xy 20 0)", "(xy 0 0)").replace(
        "(size 1.2 1) (thickness 0.1)", "(size 0 0) (thickness 0)")
      for kind in ("aligned", "orthogonal", "leader", "radial", "center")),
    text_box("a", how="(justify left)").replace("(end 30 26)", "(end 10 20)").replace("(size 1 1)", "(size 0 0)")])
def test_a_thing_without_any_size_is_no_damage(read, item):
    assert not read(item).outlines


# ---------------------------------------------------------------- the stack-up
STACK = '''(stackup (layer "F.SilkS" (type "Top Silk Screen") (color "White")) (layer "F.Mask" (type "Top Solder Mask")
    (color "Black") (thickness 0.01)) (layer "F.Cu" (type "copper") (thickness 0.035)) (layer "dielectric 1"
    (type "prepreg") (thickness 0.068) (material "2116") (epsilon_r 4.2) addsublayer (thickness 0.1) (material "%s")
    (epsilon_r 4.4)) (layer "B.Cu" (type "copper") (thickness 0.035)) (copper_finish "%s"))'''


def test_the_thickness_of_a_board_is_that_of_all_its_sheets(read):
    b = read(setup=STACK % ("FR4", "ENIG"))
    assert b.thickness == pytest.approx(0.248)
    assert [(x["thickness"], x["material"], x["epsilon_r"]) for x in b.stack[3:5]] == [
        (0.068, "2116", 4.2), (0.1, "FR4", 4.4)]
    assert (b.mask_color, b.silk_color, b.finish, b.metal_core) == ("Black", "White", "ENIG", False)


def test_a_board_without_a_stack_up_has_the_thickness_of_its_setup(read):
    b = read()
    assert (b.thickness, b.stack, b.mask_color, b.silk_color, b.finish) == (1.6, [], "", "", "")


@pytest.mark.parametrize("material, metal", [
    ("Aluminum", True), ("Al", True), ("Metal core 2 W/mK", True), ("copper base", True), ("FR4", False),
    ("Aluminum nitride", False), ("Al2O3", False), ("Polyimide", False)])
def test_a_core_of_metal_is_told_by_its_material(read, material, metal):
    b = read(setup=STACK % (material, "None"))
    assert (b.metal_core, b.finish) == (metal, "")
