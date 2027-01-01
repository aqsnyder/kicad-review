"""What boards and schematics hold beyond the simple case: slots, cut-outs, panels, units, page numbers, set text.

Ten boards of one project showed these cases with version 0.1. The tests came with its repair; here they ask the readers
that took the place of the old ones."""
import base64
import struct
import zlib
from math import pi

import pytest

from kicad_review import checks, model, pcb, schematic, simple
from kicad_review.parts import join

GREY = "(stroke (width 0.2) (type dash) (color 132 132 132 1)) (fill (type none))"


@pytest.fixture
def board(tmp_path):
    def read(body, variables={}):
        path = tmp_path / "b.kicad_pcb"
        path.write_text(f"""(kicad_pcb (version 20241229) (generator "pcbnew") (general (thickness 1.6))
  (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (5 "F.SilkS" user) (7 "B.SilkS" user) (25 "Edge.Cuts" user)
    (35 "F.Fab" user))
  {body}
)""", encoding="utf-8")
        return pcb.read(path, variables)
    return read


@pytest.fixture
def sheets(tmp_path):
    """sheets(body, below={name: body}) gives the schematic. A sheet's title is its name."""
    def text(title, body):
        return f"""(kicad_sch (version 20260306) (uuid "1") (title_block (title "{title}") (rev "${{REV}}"))
{body}
(sheet_instances (path "/" (page "1"))))"""

    def read(body, below={}, title="Cover", variables={}):
        for name, inside in below.items():
            (tmp_path / f"{name}.kicad_sch").write_text(text(name, inside), encoding="utf-8")
        (tmp_path / "p.kicad_sch").write_text(text(title, body), encoding="utf-8")
        return schematic.read(tmp_path / "p.kicad_sch", variables)
    return read


def area(ring):
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:] + ring[:1]))) / 2


def written(sheet):
    return [t for t in sheet.texts if t.layer != "title"]


# ---------------------------------------------------------------- boards
def test_slots_and_drill_offsets(board):
    b = board("""(gr_rect (start 0 0) (end 20 10) (layer "Edge.Cuts"))
  (footprint "USB_C" (layer "F.Cu") (at 5 5) (property "Reference" "J1" (at 0 0))
    (pad "S1" thru_hole oval (at 0 0) (size 1 2.1) (drill oval 0.6 1.7) (layers "*.Cu"))
    (pad "S2" thru_hole oval (at 3 0) (size 2.1 1) (drill oval 1.7 0.6 (offset 0.1 0)) (layers "*.Cu"))
    (pad "1" smd rect (at 6 0) (size 1 1) (drill (offset 0.2 0)) (layers "F.Cu"))
    (pad "2" thru_hole circle (at 9 0) (size 1.6 1.6) (drill 0.9) (layers "*.Cu"))
  )""")
    pads = {p.number: p for p in b.footprints[0].pads}
    assert {n: p.hole[:4] for n, p in pads.items()} == {
        "S1": (5, 5, .6, 1.7), "S2": (8, 5, 1.7, .6), "1": (), "2": (14, 5, .9, .9)}
    # the offset moves the copper, not the hole
    assert [pads[n].x for n in ("S1", "S2", "1", "2")] == pytest.approx([5, 8.1, 11.2, 14])


def test_boards_in_one_file_cut_outs_and_arcs(board):
    b = board("""(gr_rect (start 0 0) (end 20 10) (layer "Edge.Cuts"))
  (gr_circle (center 5 5) (end 7 5) (layer "Edge.Cuts"))
  (gr_arc (start 30 0) (mid 35 5) (end 30 10) (layer "Edge.Cuts"))
  (gr_line (start 30 10) (end 30 0) (layer "Edge.Cuts"))
  (footprint "Slot" (layer "F.Cu") (at 15 5 90) (property "Reference" "H1" (at 0 0))
    (fp_rect (start -2 -1) (end 2 1) (layer "Edge.Cuts"))
  )""")
    # two boards, the round hole of the first and the slot that a footprint brings along
    assert sorted(map(area, b.outlines)) == pytest.approx([39.27, 200], abs=.1)
    assert sorted(map(area, b.cutouts)) == pytest.approx([8, 12.57], abs=.1)
    assert not b.gaps
    # the half circle reaches further than its ends do
    assert max(x for ring in b.outlines for x, _ in ring) == pytest.approx(35, abs=.01)


def test_rounded_outline_and_angles_as_kicad_writes_them(board):
    b = board("""(gr_rect (start 30 20) (end 0 0) (radius 3) (layer "Edge.Cuts"))
  (footprint "D" (layer "F.Cu") (at 10 10 90) (property "Reference" "D1" (at 0 0))
    (fp_line (start -1 0) (end -1 1) (layer "F.SilkS"))
    (pad "1" smd rect (at 2 0) (size 1 0.4) (layers "F.Cu"))
    (pad "2" smd rect (at 4 0 90) (size 1 0.4) (layers "F.Cu"))
  )
  (footprint "D" (layer "B.Cu") (at 20 10) (property "Reference" "D2" (at 0 0))
    (fp_line (start -1 0) (end -1 -1) (layer "B.SilkS"))
  )""")
    assert area(b.outlines[0]) == pytest.approx(600 - (4 - pi) * 9, abs=.1)
    d1, d2 = b.footprints

    def size(pad):
        (_, corners), = pad.copper
        return tuple(round(max(c) - min(c), 3) for c in zip(*corners))
    # a pad's angle is the one on the board, and KiCad leaves out 0
    assert [size(p) for p in d1.pads] == [(1, .4), (.4, 1)]
    # the part on the back has its drawing mirrored, so it has one of its own
    assert [d.points for d in d1.drawings] == [[(10, 11), (11, 11)]]
    assert [d.points for d in d2.drawings] == [[(19, 10), (19, 9)]]


def test_only_what_is_printed_counts_as_silkscreen(board):
    def part(ref, place):
        return f"""(footprint "R" (layer "F.Cu") (at 10 10 90) (property "Reference" "{ref}" {place})
  (pad "1" smd rect (at 0 0 90) (size 1 1) (layers "F.Cu")))"""

    b = board("""(gr_rect (start 0 0) (end 20 20) (layer "Edge.Cuts"))
  (gr_text "GND" (at 1.25 2.5 90) (layer "B.SilkS") (effects (font (size 0.8 0.8) (bold yes)) (justify left mirror)))"""
              + part("R1", '(at 2 0 270) (layer "F.SilkS") (effects (font (size 0.8 0.8)) (justify left bottom))')
              + part("R2", '(at 2 0 180) (unlocked yes) (layer "F.SilkS")')
              + part("R3", '(at 2 0 0) (layer "F.Fab")')
              + part("R4", '(at 2 0 0) (layer "F.SilkS") (hide yes)'))

    def way(t):
        return t.layer, t.x, t.y, t.angle, t.size, t.align, t.level
    assert [(t.text, *way(t), t.bold, t.mirror) for t in b.texts] == [
        ("GND", "B.SilkS", 1.25, 2.5, 90, .8, "left", "middle", True, True)]
    # KiCad keeps a part's texts upright unless they are unlocked
    assert {fp.ref: [way(t) for t in fp.texts] for fp in b.footprints} == {
        "R1": [("F.SilkS", 10, 8, 90, .8, "left", "bottom")], "R2": [("F.SilkS", 10, 8, 180, 1.27, "center", "middle")],
        "R3": [("F.Fab", 10, 8, 0, 1.27, "center", "middle")], "R4": []}
    parts = join(b, None)
    found, = (f for f in checks.run(b, None, parts) if f.rule == "print")
    assert (found.severity, [parts[n].ref for n in found.parts]) == ("low", ["R3", "R4"])


# ---------------------------------------------------------------- sheets
def child(name, page=None, y=10):
    instance = "" if page is None else f'(instances (project "p" (path "/1" (page "{page}"))))'
    return f"""(sheet (at 10 {y}) (size 30 20) (uuid "{name}")
  (property "Sheetname" "{name}" (at 0 0)) (property "Sheetfile" "{name}.kicad_sch" (at 0 0)) {instance})"""


@pytest.mark.parametrize("late, early, order", [
    ("3", "2", ["1 p", "2 early", "3 late"]), ("B", "A", ["1 p", "A early", "B late"]),
    # Of two equal numbers KiCad 10 and 11 give the second a new one. Sheets without one get the next that is free.
    ("2", "2", ["1 p", "2 late", "3 early"]), (None, None, ["1 p", "2 late", "3 early"]),
    (None, "5", ["1 p", "2 late", "5 early"]), (None, "2", ["1 p", "2 early", "3 late"])])
def test_sheets_go_by_their_page_numbers(sheets, late, early, order):
    note = ('(text "[${#}/${##}] ${TITLE}, ${REVISION}" (at 5 6 90) (effects (font (face "Arial") (size 2 2) (bold yes)) '
            '(justify left bottom)))')
    s = sheets(child("early", early, 40) + child("late", late), {"late": note, "early": note}, variables={"REV": "2.1"})
    assert [f"{x.page} {x.name}" for x in s.sheets] == order
    for sheet in s.sheets[1:]:
        text, = written(sheet)
        assert text.text == f"[{sheet.page}/3] {sheet.name}, 2.1"
        assert (text.x, text.angle, text.size, text.align, text.bold) == (5, 90, 2, "left", True)
        assert sheet.rev == "2.1"


def test_text_boxes_keep_their_border_and_margins(sheets):
    sheet, = sheets("""(text_box "Keep this" (at 1 2 0) (size 30 10) (margins 1 2 3 4)
  (stroke (width 0.5) (type solid) (color 0 0 255 1)) (effects (font (size 2 2)) (justify left top)))
(text_box "Title" (at 1 2 0) (size 30 10) (stroke (width -0.0001) (type default)) (effects (font (size 6 6) bold)))
""").sheets
    assert [(t.text, t.x, t.y, t.size, t.align, t.level, t.bold) for t in written(sheet)] == [
        ("Keep this", 2, 4, 2, "left", "top", False), ("Title", 16, 7, 6, "center", "middle", True)]
    assert [(d.points, d.width) for d in sheet.drawings] == [([(1, 2), (31, 2), (31, 12), (1, 12)], .5)]


def test_all_that_is_drawn_on_a_sheet_is_there(sheets):
    s = sheets(f"""(polyline (pts (xy 1 2) (xy 3 4)) (stroke (width 0.5) (type dash)) (fill (type none)))
(circle (center 10 10) (radius 5) (stroke (width 0) (type solid)) (fill (type color) (color 0 0 255 0.5)))
(arc (start 0 0) (mid 1 1) (end 2 0) (stroke (width 0) (type solid)) (fill (type outline)))
(bezier (pts (xy 0 0) (xy 1 5) (xy 2 -5) (xy 3 0)) (stroke (width 0) (type dot)) (fill (type background)))
(rule_area (dnp no) (polyline (pts (xy 0 0) (xy 9 0) (xy 9 9)) (stroke (width 0) (type dash)) (fill (type none))))
(rectangle (start 80 80) (end 20 20) {GREY})""")
    line, circle, arc, curve, rules, frame = s.sheets[0].drawings
    assert (line.points, line.width) == ([(1, 2), (3, 4)], .5)
    assert area(circle.points) == pytest.approx(25 * pi, rel=.01)
    assert max(y for _, y in arc.points) == pytest.approx(1, abs=.01)
    assert curve.points[0] == (0, 0) and curve.points[-1] == (3, 0) and len(curve.points) > 8
    assert rules.points[:3] == [(0, 0), (9, 0), (9, 9)]
    assert sorted(set(frame.points)) == [(20, 20), (20, 80), (80, 20), (80, 80)]
    assert simple.sheet(s, 0)["runs"] and not s.notes


def table(flags, cells):
    """Cells as x, y, width, height and how many columns and rows each spans."""
    external, header, rows, cols = flags.split()
    body = " ".join(f"""(table_cell "c{i}" (at {x} {y} 0) (size {w} {h}) (margins 1 1 1 1) (span {across} {down})
  (fill (type none)) (effects (font (size 1.27 1.27)) (justify left top)))"""
                    for i, (x, y, w, h, across, down) in enumerate(cells))
    return f"""(table (column_count 2)
  (border (external {external}) (header {header}) (stroke (width 0.4) (type solid)))
  (separators (rows {rows}) (cols {cols}) (stroke (width 0) (type dash))) (cells {body}))"""


GRID = [(x, y, 10, 5, 1, 1) for y in (0, 5, 10) for x in (0, 10)]


@pytest.mark.parametrize("flags, cells, texts, lines", [
    # a header is parted from the rest, and its cells from each other, by lines like the border
    ("yes yes no no", GRID, "c0 c1 c2 c3 c4 c5", [
        [(10, 0), (10, 5)], [(0, 5), (10, 5)], [(10, 5), (20, 5)], [(0, 0), (20, 0), (20, 15), (0, 15)]]),
    # the first cell spans both columns, so there is no line in it and the cell under it is not there
    ("no no yes yes", [(0, 0, 20, 5, 2, 1), (10, 0, 10, 5, 0, 0), *GRID[2:]], "c0 c2 c3 c4 c5", [
        [(0, 5), (20, 5)], [(10, 5), (10, 10)], [(0, 10), (10, 10)], [(10, 10), (20, 10)], [(10, 10), (10, 15)]])])
def test_tables_have_their_cells_and_lines(sheets, flags, cells, texts, lines):
    sheet, = sheets(table(flags, cells), title="Revisions").sheets
    assert " ".join(t.text for t in written(sheet)) == texts
    assert [d.points for d in sheet.drawings] == lines


def png(w, h, per_metre=0):
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    return b"".join([
        b"\x89PNG\r\n\x1a\n",
        chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)),
        chunk(b"pHYs", struct.pack(">IIB", per_metre, per_metre, 1)) if per_metre else b"",
        chunk(b"IDAT", zlib.compress((b"\0" + b"\xc0" * w) * h)),
        chunk(b"IEND", b"")])


def jpeg_head(w, h, unit, density):
    jfif = b"JFIF\0\1\1" + struct.pack(">BHHBB", unit, density, density, 0, 0)
    frame = struct.pack(">BHHB", 8, h, w, 3) + bytes(9)
    return (b"\xff\xd8\xff\xe0" + struct.pack(">H", len(jfif) + 2) + jfif +
            b"\xff\xc0" + struct.pack(">H", len(frame) + 2) + frame)


@pytest.mark.parametrize("raw, width", [        # widths that KiCad 10.0.9 gives pictures of 300 pixels
    (png(300, 150), 25.4), (png(300, 150, 5906), 50.8), (png(300, 150, 2835), 107.32),
    (jpeg_head(300, 150, 1, 200), 38.1), (jpeg_head(300, 150, 0, 1), 25.4)])
def test_pictures_are_as_large_as_in_kicad(sheets, raw, width):
    data = base64.b64encode(raw).decode()
    (x, y, w, h, uri), = sheets(f'(image (at 100 50) (scale 2) (data "{data[:76]}" "{data[76:]}"))').sheets[0].images
    assert (w, h) == pytest.approx((2 * width, width), abs=.02)
    assert (x + w / 2, y + h / 2) == pytest.approx((100, 50))       # it lies around its middle
    assert uri.startswith("data:image/")


def test_what_is_no_picture_is_said(sheets):
    s = sheets('(image (at 1 1) (data "bm9uZQ=="))')
    assert not s.sheets[0].images and "image" in s.notes[0]


def test_only_parts_that_are_not_fitted_are_crossed_out(sheets):
    kinds = {"TP1": "(in_bom no) (dnp no)", "R1": "(in_bom yes) (dnp yes)", "R2": "(in_bom yes) (dnp no)", "R3": ""}
    s = sheets("".join(f"""(symbol (lib_id "Device:R") (at 10 10 0) (unit 1) {how} (property "Reference" "{ref}" (at 0 0 0))
  (property "Value" "1k" (at 0 0 0)) (property "Populate" "{0 if ref == 'R3' else 1}" (at 0 0 0)))"""
                       for ref, how in kinds.items()))
    parts = join(None, s)
    assert {p.ref: (p.dnp, p.nobom) for p in parts} == {
        "TP1": (False, True), "R1": (True, False), "R2": (False, False), "R3": (False, False)}
    # KiCad does not know the field and would fit the part, so it is no part that is left out, but it is said
    found, = (f for f in checks.run(None, s, parts) if f.rule == "fitted")
    assert [parts[n].ref for n in found.parts] == ["R3"]


def test_a_block_diagram_that_is_still_missing_is_a_finding(sheets):
    s = sheets('(text "ARCHITECTURE DIAGRAM: NOT DRAWN YET" (at 9 9 0) (effects (font (size 3 3))))', variables={"REV": "A"})
    found, = checks.run(None, s, [])
    assert (found.severity, found.title) == ("low", "The block diagram on the sheet p is not drawn yet")


DUAL = """(lib_symbols (symbol "Amp:Dual" (pin_names (offset 1.016)) (pin_numbers (hide yes))
  (symbol "Dual_0_1" (rectangle (start -5 5) (end 5 -5)))
  (symbol "Dual_1_1" (text "FIRST" (at 0 3 900) (effects (font (size 1.27 1.27))))
    (pin input line (at -7.62 0 0) (length 2.54) (name "A_IN") (number "3")))
  (symbol "Dual_2_1"
    (pin input line (at -7.62 0 0) (length 2.54) (name "B_IN") (number "5"))
    (pin power_in line (at -7.62 0 0) (length 2.54) (hide yes) (name "GND") (number "8")))))"""


def placed(unit, x, at, value_at, mirror=""):
    return f"""(symbol (lib_id "Amp:Dual") (at {x} {at}) {mirror} (unit {unit}) (property "Reference" "U1" (at {x} 40 0))
  (property "Value" "Dual" (at {value_at}) (effects (font (size 1.27 1.27)) (justify left))))"""


def test_units_hidden_pins_and_the_side_of_a_name(sheets):
    sheet, = sheets(DUAL + placed(1, 50, "50 0", "56 50 0") + placed(2, 90, "50 90", "96 50 90")
                    + placed(2, 130, "50 0", "136 50 0", "(mirror y)") + placed(1, 170, "50 90", "176 50 0"),
                    title="Amps").sheets
    # each unit has its own pins only, and a hidden pin still connects
    first, second = ("3", "A_IN", False), [("5", "B_IN", False), ("8", "GND", True)]
    assert [[(p.number, p.name, p.hidden) for p in s.pins] for s in sheet.symbols] == [[first], second, second, [first]]
    texts = {what: [t for t in sheet.texts if t.layer == what] for what in ("ref", "value", "pin", "symbol")}
    # KiCad writes a letter behind the reference
    assert [t.text for t in texts["ref"]] == ["U1A", "U1B", "U1B", "U1A"]
    # hidden pins and hidden numbers are not drawn, a text in a symbol turns with it
    assert [t.text for t in texts["pin"]] == ["A_IN", "B_IN", "B_IN", "A_IN"]
    assert [(t.text, t.x, t.y, t.angle) for t in texts["symbol"]] == [("FIRST", 50, 47, 90), ("FIRST", 167, 50, 0)]
    # KiCad turns a field with its symbol, then sets it so that it can be read
    assert [(t.angle, t.align) for t in texts["value"]] == [(0, "left"), (0, "right"), (0, "right"), (90, "left")]


@pytest.mark.parametrize("net, ground", [
    ("GND", 1), ("AGND", 1), ("VSSA", 1), ("/Power/PGND", 1), ("+3V3", 0), ("VBUS", 0), ("/Power/VIN", 0), ("+5V_USB", 0),
    ("SW1", 0), ("PWR_EN", 0), ("VBAT_SENSE", 0), ("FB_3V3", 0), ("SWCLK", 0), ("DDR_A0", 0), ("ADDR3", 0)])
def test_grounds_are_known_by_their_names(net, ground):
    pad = model.Pad("1", net, copper=[("circle", 0, 0, 1)])
    assert bool(checks._grounds(model.Board(None, footprints=[model.Footprint("U1", pads=[pad])]))) == bool(ground)


@pytest.mark.parametrize("of_part, of_pad, zone, said", [
    ("", "(zone_connect 0)", "B.Cu F.Cu", True), ("(zone_connect 0)", "", "B.Cu F.Cu", True),
    ("(zone_connect 0)", "(zone_connect 2)", "F.Cu", False), ("", "", "F.Cu", False),
    ("", "(zone_connect 0)", "B.Cu", False)])
def test_a_capacitor_that_is_kept_apart_from_the_ground_zone(board, of_part, of_pad, zone, said):
    layers = " ".join(f'"{layer}"' for layer in zone.split())
    b = board(f"""(net 0 "") (net 1 "GND") (net 2 "+3V3") (gr_rect (start 0 0) (end 20 20) (layer "Edge.Cuts"))
  (footprint "C" (layer "F.Cu") (at 10 10) (property "Reference" "C1" (at 0 0) (layer "F.SilkS")) {of_part}
    (pad "1" smd rect (at -1 0) (size 1 1) (layers "F.Cu") (net 2 "+3V3"))
    (pad "2" smd rect (at 1 0) (size 1 1) (layers "F.Cu") (net 1 "GND") {of_pad}))
  (zone (net 1) (net_name "GND") (layers {layers}) (fill yes)
    (polygon (pts (xy 0 0) (xy 20 0) (xy 20 20) (xy 0 20))))""")
    found = [f for f in checks.run(b, None, join(b, None)) if f.rule == "apart"]
    assert [f.title for f in found] == ["C1 is kept apart from the ground zone"] * said


@pytest.mark.parametrize("value, fields, marks, said", [
    ("10k DNP", "", "", 'Its value is "10k DNP".'), ("do not fit", "", "", 'Its value is "do not fit".'),
    ("10k", '(property "Do Not Populate" "yes" (at 0 0 0))', "", 'Its field Do Not Populate says "yes".'),
    ("10k", '(property "DNP" "0" (at 0 0 0))', "", ""), ("100nF", '(property "Fitted" "1" (at 0 0 0))', "", ""),
    ("DNP", "", "(dnp yes)", "")])
def test_words_that_kicad_does_not_know(sheets, value, fields, marks, said):
    s = sheets(f"""(symbol (lib_id "Device:R") (at 10 10 0) (unit 1) {marks} (property "Reference" "R1" (at 0 0 0))
  (property "Value" "{value}" (at 0 0 0)) {fields})""")
    found = [f for f in checks.run(None, s, join(None, s)) if f.rule == "fitted"]
    assert [f.text.split(" KiCad does not")[0] for f in found] == [said] * bool(said)
