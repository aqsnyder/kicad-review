"""The checks of our own, on small made-up boards. test_rules_kicad.py runs them on KiCad's demo boards."""
from dataclasses import replace
from pathlib import Path

import pytest

from kicad_review import checks
from kicad_review import model as m
from kicad_review.parts import join

SQUARE = [(0, 0), (100, 0), (100, 80), (0, 80)]


def pad(number, x, y, net="", kind="smd", size=.5, **more):
    copper = [("poly", [(x - size, y - size), (x + size, y - size), (x + size, y + size), (x - size, y + size)])]
    return m.Pad(number, net, x=x, y=y, kind=kind, layers=("F.Cu", "B.Cu") if kind == "through" else ("F.Cu",),
                 copper=copper, **more)


def part(ref, *pads, lib="", **more):
    """A part at its first pad, with its reference printed there."""
    x, y = (pads[0].x, pads[0].y) if pads else (0, 0)
    return m.Footprint(ref, lib=lib, x=x, y=y, pads=list(pads), texts=[m.Text("F.SilkS", ref, x, y)],
                       uuid=f"00000000-0000-0000-0000-{ref:0>12}", **more)


def ic(ref="U5", net="/power/VCC", **more):
    return part(ref, pad("1", 10, 10, net, type="power_in"), pad("2", 12, 10, "GND", type="power_in", name="VSS"),
                pad("3", 14, 10, net, type="power_in"), pad("4", 16, 10, "OUT", type="output"), **more)


def cap(ref, x, net="/power/VCC", other="GND", **more):
    return part(ref, pad("1", x, 10, net), pad("2", x + 2, 10, other), **more)


def make(*footprints, **more):
    """A finished board of 100 x 80 mm with these parts."""
    layers = [m.Layer("F.Cu", "F.Cu", "copper", "front"), m.Layer("B.Cu", "GND plane", "copper", "back")]
    return m.Board(Path("motor.kicad_pcb"), layers=layers, footprints=list(footprints),
                   **{"outlines": [SQUARE], "thickness": 1.6, **more})


def found(board=None, sheets=None, settings=None, known=()):
    return checks.run(board, sheets, parts_of(board), settings, known)


def parts_of(board):
    return [m.Part(fp.ref, dnp=fp.dnp, footprint=n) for n, fp in enumerate(board.footprints)] if board else []


def one(*args, **more):
    f, = found(*args, **more)
    assert f.source == "check" and f.id.startswith(f"check-{f.rule}") and f.group == checks.GROUPS[f.rule]
    return f


def test_a_finished_board_has_no_findings():
    assert found(make(ic(), cap("C1", 12))) == []
    assert found() == []


# ---------------------------------------------------------------- is it finished?
def test_a_board_without_an_outline_blocks():
    f = one(make(outlines=[]))
    assert f.blocks and f.id == "check-outline" and f.title == "The board has no outline"


def test_an_open_outline_blocks_and_its_loose_ends_are_shown():
    slot = [(5, 5), (6, 5), (6, 6), (5, 6)]
    f = one(make(part("U1", pad("1", 50, 50, "A")), outlines=[slot], gaps=[(0, 0), (0, 1)]))
    assert f.blocks and f.title == "The outline of the board is not closed: 2 loose ends"
    assert f.places == [m.Place(0, 0, "Edge.Cuts"), m.Place(0, 1, "Edge.Cuts")], "and U1 is not said to be outside"
    line, = (c for c in checks.checked(make(gaps=[(0, 0), (0, 1)]), None, []) if c.what == "Parts beside the board")
    assert line.state == "skipped"


def test_a_cutout_that_goes_over_the_edge_blocks():
    f = one(make(crossed=[(99, 10)]))
    assert f.blocks and f.title == "Lines of the outline cross each other in 1 place"
    assert f.places == [m.Place(99, 10, "Edge.Cuts")]


def test_who_accepts_an_outline_accepts_these_places_and_no_others():
    def its(**more):
        return one(make(**more)).id
    gap = its(gaps=[(0, 0), (0, 1)])
    assert gap == its(gaps=[(0, 1), (0, .01)]) and gap.startswith("check-outline-")
    others = {its(gaps=[(0, 0), (0, 5)]), its(crossed=[(0, 0), (0, 1)]), its(crossed=[(99, 10)]), its(outlines=[])}
    assert len({gap, *others}) == 5


def test_a_zone_that_was_never_filled_blocks():
    def zone(**more):
        return m.Zone("/power/GND", layers=("B.Cu",), outline=[(0, 0), (50, 0), (50, 40)], uuid="0000-12345678", **more)

    f = one(make(zones=[zone(), zone(filled=True), zone(rule=True), zone(teardrop=True)]))
    assert f.blocks and f.id == "check-zone-12345678" and f.title == "The zone of GND on GND plane was never filled"
    assert f.places == [m.Place(25, 20, "B.Cu")] and f.nets == ["/power/GND"]
    assert "zone SHIELD on" in one(make(zones=[zone(name="SHIELD")])).title
    f = one(make(part("ANT1", pad("1", 20, 10, "/power/GND"), zones=[0]), zones=[zone()]))
    assert not f.blocks and f.title == "The zone of GND in ANT1 on GND plane stays empty", "KiCad fills none of these"


def test_a_project_file_that_is_missing_blocks():
    f = one(make(), settings={"no_project": "motor.kicad_pro"})
    assert f.blocks and f.id == "check-project" and "motor.kicad_pro is missing" in f.title


def test_a_sheet_file_that_is_missing_blocks_and_every_box_of_it_is_shown():
    boxes = [m.SheetBox(name, "ch 1.kicad_sch", (x, 10, x + 20, 20)) for name, x in (("A", 10), ("B", 50))]
    root = m.Sheet("motor", boxes=boxes)
    f = one(sheets=m.Schematic(Path("motor.kicad_sch"), [root], missing=["ch 1.kicad_sch"]))
    assert f.blocks and f.id == "check-sheet-ch_1_kicad_sch" and "ch 1.kicad_sch is missing" in f.title
    assert f.places == [m.Place(20, 15, sheet=0), m.Place(60, 15, sheet=0)]


def test_a_part_that_is_only_in_the_schematic_blocks_if_it_is_meant_for_the_board():
    """KiCad says so as well, but not if it was not asked to compare, or if it cannot read the sheet."""
    symbols = [m.Symbol("R1", x=40, y=50), m.Symbol("LOGO1", offboard=True), m.Symbol("C1")]
    schematic = m.Schematic(Path("motor.kicad_sch"), [m.Sheet("motor", symbols=symbols)])
    parts = [m.Part("C1", footprint=0, symbols=[(0, 2)]), m.Part("LOGO1", symbols=[(0, 1)]), m.Part("X1"),
             m.Part("R1", "10k", symbols=[(0, 0)])]
    board = make(cap("C1", 12))
    f, = checks.run(board, schematic, parts)
    assert f.title == "R1 (10k) is in the schematic, but not on the board" and f.blocks
    assert (f.parts, f.places) == ([3], [m.Place(40, 50, sheet=0)]) and f.id.startswith("check-missing-R1-")
    assert checks.run(None, schematic, parts) == []
    for value, uuid in (("red", ""), ("10k", "another part that is called R1 now")):
        symbols[0].uuid, parts[2:] = uuid, [m.Part("R1", value, symbols=[(0, 0)])]
        assert checks.run(board, schematic, parts)[0].id != f.id


def test_of_two_parts_with_one_reference_only_one_is_missing():
    """KiCad goes by the reference alone and finds nothing wrong."""
    symbols = [m.Symbol("R1", uuid=name) for name in ("first", "second", "third")]
    schematic = m.Schematic(Path("motor.kicad_sch"), [m.Sheet("motor", symbols=symbols)])
    board = make(part("R1", pad("1", 10, 10), path="/first"))
    first, second = checks.run(board, schematic, join(board, schematic))
    assert first.title == second.title == "3 parts of the schematic are called R1, and only 1 of them is on the board"
    assert first.blocks and first.id != second.id and "Annotate" in first.advice


def test_a_part_with_another_reference_on_the_board_blocks():
    """The placement file calls it so, and the parts list does not. KiCad says it only if it was asked to compare."""
    symbols = [m.Symbol(ref, x=40, y=50, uuid=name) for ref, name in (("R1", "r"), ("LOGO1", "logo"))]
    symbols[1].offboard = True
    schematic = m.Schematic(Path("motor.kicad_sch"), [m.Sheet("motor", symbols=symbols)])
    board = make(part("R2", pad("1", 10, 10), path="/r"), part("LOGO2", path="/logo"))
    f, = checks.run(board, schematic, join(board, schematic))
    assert f.blocks and f.title == "R1 of the schematic is called R2 on the board"
    assert f.places == [m.Place(10, 10, "F.Cu"), m.Place(40, 50, sheet=0)] and "Update PCB" in f.advice
    board.footprints[0].ref = ""
    other, = checks.run(board, schematic, join(board, schematic))
    assert other.title == "R1 of the schematic has no reference on the board" and other.id != f.id
    known = m.Finding("PARITY-1", "parity", "missing_footprint", "", "high", "", "In KiCad's words", parts=other.parts)
    both, = checks.run(board, schematic, join(board, schematic), known=[known])
    assert (both.id, both.title, both.source) == (other.id, other.title, "parity")


def test_a_part_that_joins_nets_but_is_not_in_the_schematic_blocks():
    schematic = m.Schematic(Path("motor.kicad_sch"), [m.Sheet("motor")])
    board = make(cap("C1", 12, value="100n"), part("H1", pad("", 20, 10)),
                 part("STITCH1", pad("1", 30, 10, "GND"), boardonly=True), part("TP1", pad("1", 25, 10, "GND")))
    parts = join(board, schematic)
    f, test_point = checks.run(board, schematic, parts)
    assert test_point.title == "TP1 is on the board, but not in the schematic" and test_point.severity == "medium"
    del board.footprints[3], parts[3]
    assert f.title == "C1 (100n) is on the board, but not in the schematic, and joins VCC and GND" and f.blocks
    assert (f.parts, f.places, f.nets) == ([0], [m.Place(12, 10, "F.Cu")], ["/power/VCC", "GND"])
    assert f.id.startswith("check-extra-C1-") and "Not in schematic" in f.advice
    for change in ({"value": "1u"}, {"uuid": "another part that is called C1 now"}, {"pads": cap("C1", 12, "A").pads}):
        other = make(replace(board.footprints[0], **change))
        assert checks.run(other, schematic, join(other, schematic))[0].id != f.id
    schematic.missing = ["ch 1.kicad_sch"]
    assert [f.rule for f in checks.run(board, schematic, parts)] == ["sheet"], "it may be on that sheet"


def test_a_copy_of_a_part_on_the_board_blocks():
    """KiCad only warns that two parts have one reference. The circuit on the board is another one than in the schematic."""
    pins = [m.Pin("1", net="/power/VCC"), m.Pin("2", net="GND")]
    schematic = m.Schematic(Path("motor.kicad_sch"), [m.Sheet("motor", symbols=[m.Symbol("C1", uuid="c1", pins=pins)])])
    board = make(cap("C1", 12, path="/c1"), cap("C1", 22))
    found = {f.title: f.severity for f in checks.run(board, schematic, join(board, schematic))}
    assert found == {"C1 is on the board more than once, but only once in the schematic, and joins VCC and GND": "high",
                     "2 parts on the board are called C1": "medium"}


def test_a_pin_that_is_not_joined_as_in_the_schematic_blocks():
    """KiCad says so as well, but not if it was not asked to compare. Number 3 is there twice on the board, 4 is not,
    and 2 and 6 are joined to nothing."""
    pins = {"1": "/CH1/OUT", "2": "", "3": "GND", "4": "/power/VCC", "6": "unconnected-(U1-Pad6)", "": "GND"}
    symbol = m.Symbol("U1", pins=[m.Pin(number, x=int(number or 7), y=50, net=net) for number, net in pins.items()])
    schematic = m.Schematic(Path("motor.kicad_sch"), [m.Sheet("motor", "/", "/r", symbols=[symbol])])
    board = make(part("U1", pad("1", 10, 10, "/CH2/OUT"), pad("2", 12, 10, "unconnected-(U1-Pad2)"),
                      pad("3", 14, 10, "GND"), pad("3", 16, 10), pad("5", 18, 10, "GND")))
    parts = join(board, schematic)
    bare, one, three, four = checks.run(board, schematic, parts)
    assert one.title == "Pin 1 of U1 is on /CH1/OUT in the schematic, but on /CH2/OUT on the board"
    assert three.title == "Pin 3 of U1 is on GND in the schematic, but joined to nothing on the board"
    assert four.title == "Pin 4 of U1 has no pad on the board. In the schematic it is on VCC"
    assert bare.title == "A pin of U1 without a number has no pad on the board. In the schematic it is on GND"
    assert bare.id.startswith("check-net-U1-unnumbered-") and one.id.startswith("check-net-U1-1-")
    assert all(f.blocks for f in (bare, one, three, four))
    assert (one.pins, one.nets) == ([(0, "1")], ["/CH2/OUT", "/CH1/OUT"])
    assert one.places == [m.Place(10, 10, "F.Cu"), m.Place(1, 50, sheet=0)]
    assert three.places[0] == m.Place(16, 10, "F.Cu"), "the pad that differs"
    assert four.places[1] == m.Place(4, 50, sheet=0), "after the part on the board"
    board.footprints[0].pads[0].net = "GND"
    assert one.id not in [f.id for f in checks.run(board, schematic, parts)], "nobody has seen that yet"
    symbol.uuid = "another part that is called U1 now"
    assert not {bare.id, three.id, four.id} & {f.id for f in checks.run(board, schematic, parts)}
    symbol.offboard = True
    assert checks.run(board, schematic, parts) == []


def test_a_pin_with_several_pads_on_a_wrong_net_is_one_finding():
    """KiCad has one for each pad. Another wrong net is another finding."""
    symbol = m.Symbol("U1", pins=[m.Pin("9", x=7, y=50, net="GND")])
    schematic = m.Schematic(Path("motor.kicad_sch"), [m.Sheet("motor", "/", "/r", symbols=[symbol])])
    board = make(part("U1", *[pad("9", x, 10, net) for x, net in ((10, "VCC"), (12, "VCC"), (14, "OUT"), (16, "GND"))]))
    parts = join(board, schematic)
    vcc, out = ours = checks.run(board, schematic, parts)
    assert vcc.title == "Pin 9 of U1 is on GND in the schematic, but on VCC on the board"
    assert [p.x for p in vcc.places] == [10, 12, 7] and [p.x for p in out.places] == [14, 7]

    def kicads(name, net):
        return m.Finding(name, "parity", "net_conflict", "", "high", "", name, parts=[0], pins=[(0, "9")], nets=[net, "GND"])
    both = checks.run(board, schematic, parts, known=[kicads("P-2", "VCC"), kicads("P-3", "OUT"), kicads("P-1", "VCC")])
    assert [(f.id, f.title, f.text) for f in both] == [(f.id, f.title, text) for f, text in zip(ours, ("P-1", "P-3"))]


def test_who_accepts_a_difference_for_a_part_that_is_not_fitted_has_not_accepted_it_for_one_that_is():
    symbols = [m.Symbol(ref, uuid=ref, value="10k", pins=[m.Pin("1", net="GND")]) for ref in ("R1", "R2", "R3")]
    schematic = m.Schematic(Path("motor.kicad_sch"), [m.Sheet("motor", symbols=symbols)])
    board = make(part("R22", pad("1", 20, 10, "GND"), path="/R2"), part("R3", pad("1", 30, 10, "VCC"), path="/R3"),
                 cap("C1", 40))
    parts = join(board, schematic)
    fitted = checks.run(board, schematic, parts)
    for p in parts:
        p.dnp = True
    others = checks.run(board, schematic, parts)
    assert [f.rule for f in others] == [f.rule for f in fitted] == ["extra", "missing", "renamed", "net"]
    assert not {f.id for f in others} & {f.id for f in fitted} and all("not fitted)" in f.title for f in others)
    assert others[1].title == "R1 (10k, not fitted) is in the schematic, but not on the board"


def test_a_part_with_no_pad_on_the_board_lies_beside_it():
    plug = part("J1", pad("1", -.3, 10, "A"), pad("2", -3, 10, "B"), body=[(-20, 5), (1, 5), (1, 15), (-20, 15)])
    board = make(part("R1", pad("1", 120, 10, "A"), pad("2", 122, 10, "B")), plug, part("LOGO1"))
    f = one(board)
    assert (f.id, f.title, f.parts) == ("check-outside-R1", "R1 lies beside the board", [0]) and not f.blocks


def test_a_part_of_the_schematic_that_lies_beside_the_board_blocks():
    """A mounting hole that is joined to nothing, for one: KiCad does not miss it on the board."""
    symbol = m.Symbol("H1", uuid="h1")
    schematic = m.Schematic(Path("motor.kicad_sch"), [m.Sheet("motor", symbols=[symbol])])
    board = make(part("H1", pad("", 150, 10, kind="hole"), path="/h1"))
    f, = checks.run(board, schematic, join(board, schematic))
    assert f.blocks and f.title == "H1 lies beside the board" and f.id != one(board).id, "what is accepted there is not here"
    for mark in ("offboard", "dnp"):
        setattr(symbol, mark, True)
        assert not checks.run(board, schematic, join(board, schematic))[0].blocks, mark
        setattr(symbol, mark, False)


def test_a_part_in_a_cutout_is_not_on_the_board_but_one_on_an_island_in_it_is():
    """Nor is a part beside the board that only touches its edge: KiCad says that itself."""
    def rect(x0, y0, x1, y1):
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]

    places = ("U1", 25), ("U2", 40), ("U3", 20), ("U4", 100.3), ("U5", 101.2)
    board = make(*[part(ref, pad("1", x, 40, "A")) for ref, x in places],
                 outlines=[SQUARE, rect(35, 35, 45, 45)], cutouts=[rect(20, 20, 60, 60)])
    assert [f.title for f in found(board)] == ["U1 lies beside the board", "U5 lies beside the board"]


def test_two_parts_with_one_reference_are_found():
    twice = [part("R1", pad("1", x, 10, "A"), pad("2", x + 2, 10, "B")) for x in (10, 20)]
    f = one(make(*twice, part("R2", pad("1", 40, 10, "A"))))
    assert (f.id, f.title, f.parts) == ("check-reference-R1", "2 parts on the board are called R1", [0, 1])
    assert [p.x for p in f.places] == [10, 20] and not f.blocks


def test_marks_and_stitching_vias_may_share_a_reference():
    marks = [part("REF**", pad("", x, 10)) for x in (10, 20)] + [part("", pad("1", x, 20, "A")) for x in (10, 20)]
    vias = [part("STITCH1", pad("1", x, 30, "GND", "through"), boardonly=True) for x in (10, 20)]
    assert found(make(*marks, *vias)) == []


@pytest.mark.parametrize("ref", ["H1", "REF**", ""])
def test_no_part_gets_the_id_of_another_one_with_its_reference_when_that_is_gone(ref):
    """A decision about the first hole must not be taken for one about the second."""
    holes = [part(ref, pad("1", x, 10, "GND", "through")) for x in (10, 20, 30)]
    for n, hole in enumerate(holes):
        hole.uuid = f"0000-{n:08}"
    every, two, last = ([f.id for f in found(make(*some, metal_core=True)) if f.rule == "core"]
                        for some in (holes, holes[1:], holes[2:]))
    assert len({*every}) == 3 and every[0] not in two + last and every[1] not in last


def test_a_part_that_is_called_not_fitted_is_found_until_kicad_has_it_in_no_list():
    def said(value="10k", nopos=False, on_board=(), **more):
        board = make(part("R1", pad("1", 10, 10), nopos=nopos, fields=dict(on_board)))
        return [f.title for f in checks.run(board, None, [m.Part("R1", value, footprint=0, **more)])]
    its = ["R1 is called not fitted, but KiCad counts it as fitted"]
    assert said("DNP") == said("10k (not fitted)") == its
    assert said(fields={"Populate": "No"}) == said(fields={"Do not fit": "x"}) == its
    assert said("DNP", nobom=True) == its, "the placement file still has it"
    assert said(on_board={"DNP": "yes"}) == its and said(on_board={"DNP": "yes"}, fields={"DNP": "no"}) == []
    assert said() == said("DNP", dnp=True) == said("DNP", nobom=True, nopos=True) == said(fields={"DNP": "no"}) == []


def test_a_reference_that_cannot_be_read_on_the_board_is_named():
    hidden = [m.Text("F.Fab", "R1", 10, 10), m.Text("F.SilkS", "R1", 10, 10, size=.01)]
    board = make(part("R1", pad("1", 10, 10)), part("R2", pad("1", 20, 10)), part("TP1", pad("1", 30, 10)))
    for fp in board.footprints:
        fp.texts = hidden
    f = one(board)
    assert (f.title, f.severity, f.parts) == ("2 parts have no printed reference", "low", [0, 1])
    board.texts.append(m.Text("B.SilkS", "R2 10k", 20, 10))
    assert one(board).title == "R1 has no printed reference"


def test_an_example_text_of_the_template_is_found_once_with_all_its_places():
    sheets = [m.Sheet("a", title="Cover", company="Company name", texts=[m.Text("note", "Starter board", 25, 40)]),
              m.Sheet("b", company="Company name", texts=[
                  m.Text("note", "One line about this board: what it is and what state it is in. Replace it", 20, 60),
                  m.Text("note", "The company name is not an example", 20, 80)])]
    board = make(title="Starter board", texts=[m.Text("F.SilkS", "Starter board rev 0.1", 9, 9)])
    variables = {"PROJECT_NAME": "Project name", "REV": "0.1"}
    some = found(board, m.Schematic(Path("a.kicad_sch"), sheets), {"variables": variables})
    assert {f.severity for f in some} == {"low"} and len({f.id for f in some}) == len(some)
    assert {f.title: f.places for f in some} == {
        '"Company name" is an example text': [m.Place(232, 185, sheet=0), m.Place(232, 185, sheet=1)],
        '"Starter board" is an example text': [m.Place(25, 40, sheet=0)],
        '"Starter board rev 0.1" is an example text': [m.Place(9, 9, "F.SilkS")],
        '"One line about this board: what it is and what state it i..." is an example text': [m.Place(20, 60, sheet=1)],
        '"Project name" is an example text': []}


def test_a_text_variable_without_a_value_is_named_once_with_all_its_places():
    """${LAYER} and ${#} are filled in by KiCad, and ${ERC_ERROR ...} is a check that somebody has drawn."""
    sheets = [m.Sheet("a", rev="${REV}", comments=["${SHEETNAME} on ${LAYER}, page ${#} of ${##}"]),
              m.Sheet("b", rev="Rev ${REV}", title="${REV} of ${PRODUCT}",
                      labels=[m.Label("local", "${RAIL}_EN", 30, 40), m.Label("local", "${ERC_ERROR Ask first}", 9, 9)],
                      texts=[m.Text("note", "${NOTE} is an error of KiCad's own", 20, 60)])]
    some = found(make(rev="${REV}", title="${BOARD}"), m.Schematic(Path("a.kicad_sch"), sheets))
    assert {(f.rule, f.severity) for f in some} == {("variable", "low")}
    assert {f.title: f.places for f in some} == {
        "The text variable REV has no value": [m.Place(232, 185, sheet=0), m.Place(232, 185, sheet=1)],
        "The text variable PRODUCT has no value": [m.Place(232, 185, sheet=1)],
        "The text variable RAIL has no value": [m.Place(30, 40, sheet=1)],
        "The text variable BOARD has no value": []}
    assert some[0].id == "check-variable-REV" and "${REV} is written in a title block" in some[0].text


def test_what_kicad_says_too_is_said_once_and_has_one_id_with_kicad_and_without():
    """A decision about it holds in both cases. What KiCad has more to say about stays as it is."""
    board = make(*[part("R1", pad("1", x, 10, "A")) for x in (10, 20, 30)],
                 *[part(ref, pad("1", 120, 10, "A")) for ref in ("R7", "R8")])

    def kicads(name, rule, *parts, **more):
        return m.Finding(name, "drc", rule, "", "high", "", "In KiCad's words", parts=list(parts), **more)
    known = [kicads("D-1", "duplicate_footprints", 1, 0), kicads("D-2", "duplicate_footprints", 2, 0),
             kicads("D-3", "copper_outside_board", 3), kicads("D-4", "copper_outside_board", 0),
             kicads("D-5", "clearance", 4)]
    ours, both = found(board), found(board, known=known)
    assert [(f.id, f.title, f.places, f.parts) for f in both if f.id[:2] != "D-"] == \
        [(f.id, f.title, f.places, f.parts) for f in ours]
    assert {f.id: f.source for f in both} == {"check-reference-R1": "drc", "check-outside-R7": "drc",
                                              "check-outside-R8": "check", "D-4": "drc", "D-5": "drc"}


@pytest.mark.parametrize("severity, status, blocks", [
    ("high", "open", True), ("medium", "open", True), ("medium", "accepted", False)])
def test_an_open_outline_blocks_even_if_the_project_makes_a_warning_of_it(severity, status, blocks):
    said = m.Finding("DRC-1", "drc", "invalid_outline", "", severity, "Board has malformed outline (no edges found)", "",
                     status=status)
    f, = found(make(outlines=[]), known=[said])
    assert (f.id, f.source, f.blocks) == ("check-outline", "drc", blocks)


@pytest.mark.parametrize("more, words, left", [
    ({"outlines": []}, "(no edges found on Edge.Cuts layer)", [1, 2, 4]),
    ({"crossed": [(9, 9)]}, "(self-intersecting)", [1, 2, 4]),
    ({"gaps": [(0, 0), (0, 1), (0, 5), (1, 5)]}, "(not a closed shape) (gap 1.0000 mm)", [1])])
def test_of_what_kicad_says_about_the_outline_only_the_same_is_ours(more, words, left):
    """It names each gap and each crossing. Lines can also cross where we do not see it, and a line can have no length.
    DRC-2 is excluded in KiCad, which says nothing about the others."""
    words = "(segment has null or very small size)", words, words, words
    known = [m.Finding(f"DRC-{n}", "drc", "invalid_outline", "", "high", f"Board has malformed outline {x}", "",
                       status="accepted" if n == 2 else "open") for n, x in enumerate(words, 1)]
    *others, ours = found(make(**more), known=known)
    assert others == [known[n - 1] for n in left] and ours.blocks
    assert ours.rule == "invalid_outline" and ours.id.startswith("check-outline")


# ---------------------------------------------------------------- can it be made?
def test_plated_holes_with_a_net_must_not_go_through_a_metal_core():
    board = make(part("J1", pad("1", 10, 10, "VCC", "through"), pad("2", 12, 10, "GND", "through")),
                 part("R1", pad("1", 20, 10, "VCC")),
                 part("TP1", pad("1", 30, 10, "unconnected-(TP1-Pad1)", "through")),
                 vias=[m.Via("GND", 40, 10, .6, .3, "F.Cu", "B.Cu"), m.Via("", 50, 10, .6, .3, "F.Cu", "B.Cu"),
                       m.Via("VCC", 60, 10, .3, .1, "F.Cu", "In1.Cu", "micro")])
    assert found(board) == []
    board.metal_core = True
    a, b = found(board)
    assert a.blocks and (a.id, a.nets) == ("check-core-J1-000000J1", ["VCC", "GND"])
    assert a.title == "J1 has plated holes of 2 nets through the metal core"
    assert b.blocks and (b.id, b.title, b.nets) == ("check-core-vias", "1 via of GND through the metal core", ["GND"])


CONNECTORS = {
    "J1": part("J1", *[pad(str(i), 10 + i, 10, "A", "through") for i in range(4)], lib="Connector_JST:JST_XH"),
    # a USB socket, held by the pins of its shell
    "J2": part("J2", *[pad(str(i), 10 + i, 20, "A") for i in range(9)], pad("S", 9, 20, "GND", "through")),
    "JP1": part("JP1", pad("1", 10, 30, "A", "through"), lib="Connector_PinHeader_2.54mm:PinHeader_1x02"),
    "P5": part("P5", pad("1", 10, 40, "GND", "through"), lib="MountingHole:MountingHole_3.2mm_M3_Pad"),
    "BDM1": part("BDM1", pad("1", 10, 50, "A", "through"), lib="Connector_PinHeader_2.54mm:PinHeader_2x13"),
    "X1": part("X1", pad("1", 10, 70, "A", "through"), lib="TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-1,5-2"),
    "PS1": part("PS1", pad("1", 10, 60, "A", "through"), pad("2", 12, 60, "GND", "through"))}


def test_only_real_through_hole_connectors_are_named_on_a_thick_board():
    assert found(make(*CONNECTORS.values(), thickness=2.1)) == []
    some = found(make(*CONNECTORS.values(), thickness=3.2))
    assert [f.id for f in some] == ["check-thick-J1", "check-thick-BDM1", "check-thick-X1"]
    assert not any(f.blocks for f in some)
    assert some[0].title == "J1 is a through-hole connector on a board of 3.2 mm"


@pytest.mark.parametrize("ref, lib, net, kind, is_one", [
    ("H1", "", "", "through", True), ("MH12", "", "", "through", True),
    ("P5", "MountingHole:MountingHole_3.2mm_M3_DIN965_Pad", "unconnected-(P5-Pad1)", "through", True),
    ("", "MountingHole:MountingHole_3mm_Pad", "", "through", True),
    ("H1", "", "GND", "through", False), ("H1", "", "", "hole", False),
    ("HS1", "Heatsink:Fischer", "", "through", False),
    ("J4", "Connector_Dsub:DSUB-9_Socket_MountingHolesOffset9.90mm", "", "through", False)])
def test_plated_mounting_holes_without_a_net_are_found_and_connectors_are_not(ref, lib, net, kind, is_one):
    board = make(part(ref, pad("1", 50, 50, net, kind), lib=lib))
    assert [(f.rule, f.severity) for f in found(board)] == [("hole", "low")] * is_one
    board.metal_core = True
    assert [f.severity for f in found(board) if f.rule == "hole"] == ["medium"] * is_one


# ---------------------------------------------------------------- capacitors at supply pins
def test_a_capacitor_is_measured_from_the_edge_of_its_pad():
    """Its pad is 1 mm wide, as that of the pin, so 23 - 14 mm from middle to middle leaves 8 mm between them."""
    f = one(make(ic(), cap("C1", 23)))
    assert f.id == "check-capacitor-U5" and f.title == "U5 has no capacitor within 8 mm of supply pin 1 (VCC)"
    assert f.text == "1 (VCC): the nearest one is C1, 12.0 mm away" and not f.blocks
    assert (f.parts, f.pins, f.nets, f.places) == ([0], [(0, "1")], ["/power/VCC"], [m.Place(10, 10, "F.Cu")])
    assert found(make(ic(), cap("C1", 23)), settings={"capacitor_distance": 12}) == []
    assert "any of its 2 supply pins" in one(make(ic(), cap("C1", 23)), settings={"capacitor_distance": 5}).title


def test_a_supply_pin_with_several_pads_counts_once_and_is_measured_from_the_nearest():
    """As the tab of a regulator, which is a pin of its number too."""
    chip = part("U1", pad("1", 10, 10, "GND"), pad("2", 12, 10, "VCC", type="power_in"), pad("3", 14, 10, "OUT"),
                pad("2", 40, 10, "VCC", type="power_in"))
    board = make(chip, cap("C1", 45, "VCC"))
    assert found(board) == [] and "of 1 supply pin of 1 part" in checks.checked(board, None, parts_of(board))[1].text
    far = one(make(chip, cap("C1", 60, "VCC")))
    assert far.text == "2 (VCC): the nearest one is C1, 19.0 mm away" and far.pins == [(0, "2")]


@pytest.mark.parametrize("right", [
    cap("C12_1", 14), part("C1", pad("1", 14, 10, "/power/VCC"), pad("2", 16, 10, "GND"), pad("3", 18, 10, "OUT"))])
def test_a_capacitor_may_have_another_reference_or_more_than_two_pins(right):
    assert found(make(ic(), right)) == []


@pytest.mark.parametrize("wrong", [
    cap("C1", 14, other="OUT"), cap("C1", 14, net="/other/VCC"), cap("C1", 14, dnp=True), cap("R1", 14),
    cap("CR1", 14)])
def test_what_is_no_capacitor_from_this_net_to_ground_does_not_count(wrong):
    f = one(make(ic(), wrong))
    assert f.text == "\n".join(f"{n} (VCC): there is none between this net and a ground" for n in (1, 3))


def test_a_ground_is_known_by_its_name_or_by_the_name_of_a_pin():
    for ground in ("GND", "/analog/AGND", "0V", "VSSA", "Earth"):
        chip = ic()
        chip.pads[1].net, chip.pads[1].name = ground, "2"
        assert found(make(chip, cap("C1", 14, other=ground))) == []
    chip = ic()
    chip.pads[1].net = "MASSE"                               # its pin is called VSS
    assert found(make(chip, cap("C1", 14, other="MASSE"))) == []
    assert found(make(ic(net="0V9"), cap("C1", 14, net="0V9"))) == [], "a supply of 0.9 V is no ground"


def test_connectors_and_parts_that_are_not_fitted_need_no_capacitor():
    fingers = part("BUS1", *[pad(str(i), 10 + i, 10, "+5V", "edge", type="power_in") for i in range(4)])
    assert found(make(ic("J1"), ic("USB1"), ic("U1", lib="Connector_USB:USB_C"), ic("U2", dnp=True), fingers)) == []


@pytest.mark.parametrize("name, needs", [
    ("SW", False), ("sw2", False), ("LXA", False), ("PH", False), ("PHASE1", False), ("VSW_IN", True), ("SWVDD", True)])
def test_the_pin_of_a_converter_for_its_coil_is_no_supply_pin(name, needs):
    """Its current comes in there, so many symbols call it a power input. A capacitor to ground would be wrong."""
    chip = ic()
    chip.pads[0].name = chip.pads[2].name = name
    assert len(found(make(chip))) == needs


def test_whether_a_part_is_fitted_is_asked_of_the_part_and_not_of_the_board():
    """The part has the answer of the schematic, or of the variant that is reviewed. The board may have an older one."""
    board = make(ic(), cap("C1", 14, dnp=True))
    chip, capacitor = m.Part("U5", footprint=0), m.Part("C1", footprint=1)
    assert checks.run(board, None, [chip, capacitor]) == []
    capacitor.dnp = True
    assert [f.id for f in checks.run(board, None, [chip, capacitor])] == ["check-capacitor-U5"]
    chip.dnp = True
    assert checks.run(board, None, [chip, capacitor]) == []


def test_it_is_said_how_many_supply_pins_were_looked_at():
    def said(board, **more):
        return [(c.state, c.text, c.needed) for c in checks.checked(board, None, parts_of(board), **more)]

    assert said(make(ic()))[1] == ("done", "looked for one within 8 mm of 2 supply pins of 1 part", False)
    assert "within 3 mm" in said(make(ic()), settings={"capacitor_distance": 3.0})[1][1]
    without = "skipped", "no IC on the board has a supply pin (a power input that is no ground)", False
    assert said(make(part("R1", pad("1", 9, 9, "VCC"))))[1] == said(make(ic("J1")))[1] == without


def test_only_what_was_there_is_said_to_be_checked():
    sheets = m.Schematic(Path("motor.kicad_sch"), [m.Sheet("motor")])
    assert [checks.checked(board, schematic, [])[0].text
            for board, schematic in ((make(), sheets), (make(), None), (None, sheets))] == [
        "project file, sheet files, outline, zones, parts and nets against the schematic, references, holes, texts",
        "project file, outline, zones, references, holes, texts", "project file, sheet files, texts"]
