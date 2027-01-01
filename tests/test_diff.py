"""What has changed between two versions: the small project of data/tiny against itself with single changes in its
files. And how the other version is found, in a folder or in git."""
import json
import math
import re
import shutil
import subprocess

import pytest
from conftest import link

from kicad_review import diff, project, review
from kicad_review.diff import BOARD, CONNECTIONS, COPPER, FILES, PARTS, PLACEMENT, RULES, SCHEMATIC, Change
from kicad_review.errors import ReviewError
from kicad_review.model import Place

PCB, ROOT, LIGHT, PRO, DRU = "tiny.kicad_pcb", "tiny.kicad_sch", "light.kicad_sch", "tiny.kicad_pro", "tiny.kicad_dru"


def read(folder, variant=""):
    return review.make(project.find(folder), check=False, variant=variant)


def edit(folder, *edits):
    """Change the files of a project. An edit is (file, old text, new text) or (file, a text that stands before it, old
    text, new text): the first one is changed. A function changes the whole text of a file: (file, function)."""
    for file, *how in edits:
        text = (folder / file).read_text(encoding="utf-8") if (folder / file).is_file() else ""
        if len(how) == 1:
            text = how[0](text)
        else:
            *before, old, new = how
            at = text.index(old, text.index(before[0]) if before else 0)
            text = text[:at] + new + text[at + len(old):]
        (folder / file).write_text(text, encoding="utf-8")


@pytest.fixture
def compare(tiny, tmp_path):
    """compare(edits, before=edits) gives the changes since a copy of the small project; each side has its own edits.
    variant: the design variant that is reviewed, in both"""
    def run(*edits, before=(), variant=""):
        old = tmp_path / "old"
        if not old.exists():
            shutil.copytree(tiny, old)
        edit(old, *before)
        edit(tiny, *edits)
        then, now = read(old, variant), read(tiny, variant)
        there, back = diff.compare(then, now), diff.compare(now, then)
        assert {c.group for c in there} == {c.group for c in back if c.kind != "note"}      # it is seen from both sides
        return there
    return run


def rows(changes):
    return [(c.group, c.title, c.lines) for c in changes]


def shifted(text, dx, dy):
    """The board, moved on its page: all but what KiCad writes in the frame of a footprint."""
    def move(m):
        return f"({m[1]} {round(float(m[2]) + dx, 6)} {round(float(m[3]) + dy, 6)}"
    return "\n".join(line if line.startswith(("\t\t(pad", "\t\t(fp_", "\t\t\t(at")) else
                     re.sub(r"\((at|start|end|xy) (-?[\d.]+) (-?[\d.]+)", move, line) for line in text.split("\n"))


# ---------------------------------------------------------------- one change is one row
def test_nothing_has_changed(compare):
    assert compare() == []


R1, J1, LED = "R1 1k", "J1 Supply", '(symbol "LED_1_1"'
ON_BOARD, ON_SHEETS = "R1 1k, on the board", "R1 1k, in the schematic"
FITTED = '(lib_id "Tiny:R")\n'
STACKUP = "(pad_to_mask_clearance 0)", (
    '(pad_to_mask_clearance 0) (stackup (layer "F.Cu" (type "copper") (thickness 0.035)) '
    '(layer "dielectric 1" (type "core") (thickness 1.565) (epsilon_r 4.5)))')


@pytest.mark.parametrize("how, group, title, line", [
    # the board says something else about a part than before, and the sheets do not
    ((PCB, '"Value" "1k"', '"Value" "2k2"'), PARTS, ON_BOARD, "value: 1k to 2k2"),
    ((PCB, '"Reference" "R1"', '"Reference" "R7"'), PARTS, ON_BOARD, "reference: R1 to R7"),
    ((PCB, '"Tiny:R_0603"', '"Other:R_0603"'), PARTS, ON_BOARD, "footprint: Tiny:R_0603 to Other:R_0603"),
    ((PCB, "(attr smd", "(attr smd dnp"), PARTS, ON_BOARD, "fitted: yes to no"),
    ((PCB, "(attr smd", "(attr smd exclude_from_bom"), PARTS, ON_BOARD, "in the parts list: yes to no"),
    ((PCB, "(attr smd", "(attr smd exclude_from_pos_files"), PARTS, ON_BOARD, "in the placement file: yes to no"),
    ((PCB, '"RC0603FR-071KL"', '"RC0603"'), PARTS, ON_BOARD, "MPN: RC0603FR-071KL to RC0603"),
    ((PCB, '"R1"', '(net 2 "/VIN")', '(net 1 "GND")'), CONNECTIONS, ON_BOARD, "pad 1: VIN to GND"),
    ((PCB, '"R1"', '(net 2 "/VIN")', ""), CONNECTIONS, ON_BOARD, "pad 1: VIN to no net"),
    ((PCB, '"R1"', '(net 2 "/VIN")', '(net 9 "unconnected-(R1-Pad1)")'), CONNECTIONS, ON_BOARD, "pad 1: VIN to no net"),
    ((PCB, '"R1"', '(net 2 "/VIN")', '(net 9 "/Light/VIN")'), CONNECTIONS, ON_BOARD, "pad 1: /VIN to /Light/VIN"),
    ((PCB, '"Tiny:R_0603"', "(attr smd)", '(attr smd) (variant (name "Cheap") (dnp yes))'),
     PARTS, ON_BOARD, "in the variant Cheap: fitted: yes to no"),
    # and the other way round
    ((LIGHT, '"Value" "1k"', '"Value" "2k2"'), PARTS, "R1 2k2, in the schematic", "value: 1k to 2k2"),
    ((LIGHT, '"Tiny:R_0603"', '"Tiny:R_0402"'), PARTS, ON_SHEETS, "footprint: Tiny:R_0603 to Tiny:R_0402"),
    ((LIGHT, FITTED, "(dnp no)", "(dnp yes)"), PARTS, ON_SHEETS, "fitted: yes to no"),
    ((LIGHT, FITTED, "(in_bom yes)", "(in_bom no)"), PARTS, ON_SHEETS, "in the parts list: yes to no"),
    ((LIGHT, FITTED, "(on_board yes)", "(on_board no)"), PARTS, ON_SHEETS, "meant for the board: yes to no"),
    ((LIGHT, FITTED, "(on_board yes)", "(on_board yes) (in_pos_files no)"),
     PARTS, ON_SHEETS, "in the placement file: yes to no"),
    ((LIGHT, FITTED, '"Datasheet" ""', '"Datasheet" "r.pdf"'), PARTS, ON_SHEETS, "datasheet: none to r.pdf"),
    ((LIGHT, lambda text: text.replace('"Tiny:R"', '"Tiny:R_US"')), PARTS, ON_SHEETS, "symbol: Tiny:R to Tiny:R_US"),
    ((LIGHT, LED, '(name "K"', '(name "C"'), CONNECTIONS, "D1 green, in the schematic", "pin 1: name: K to C"),
    # the look of a footprint
    ((PCB, "(drill 1)", "(drill 0.9)"), PLACEMENT, J1, "pad 1: other hole"),
    ((PCB, "(size 1.7 1.7)", "(size 1.8 1.7)"), PLACEMENT, J1, "pad 1: other shape"),
    ((PCB, '"*.Cu" "*.Mask"', '"*.Cu"'), PLACEMENT, J1, "pad 1: other layers"),
    ((PCB, '(pad "1" thru', '(pad "" np_thru_hole circle (at 0 6) (size 1 1) (drill 1)) (pad "1" thru'),
     PLACEMENT, J1, "pad without a number: 1 added"),
    ((PCB, "(drill 1)", "(drill 1) (front_post_machining counterbore (size 2) (depth 0.5))"),
     PLACEMENT, J1, "pad 1: widened at the front: no to counterbore, size 2, depth 0.5"),
    ((PCB, "(drill 1)", "(drill 1) (zone_connect 2)"),
     PLACEMENT, J1, "pad 1: joined to zones: as the zone says to solidly"),
    ((PCB, "(drill 1)", "(drill 1) (thermal_bridge_angle 30)"),
     PLACEMENT, J1, "pad 1: angle of the spokes: as usual to 30"),
    ((PCB, "(drill 1)", "(drill 1) (thermal_bridge_width 0.3)"),
     PLACEMENT, J1, "pad 1: width of the spokes: none to 0.3"),
    ((PCB, "(attr smd)", "(attr smd) (clearance 0.4)"), PLACEMENT, R1, "clearance: none to 0.4"),
    ((PCB, "(attr smd)", "(attr through_hole)"), PLACEMENT, R1, "kind of mounting: smd to through"),
    ((PCB, "(start -1.8 -3.1)", "(start -1.8 -3.3)"), PLACEMENT, J1, "other drawing on F.Courtyard"),
    ((PCB, "(at 0 -4.1 0)", "(at 1 -4.1 0)"), PLACEMENT, J1, "other drawing on F.Silkscreen"),
    ((PCB, "(at 0 -4.1 0)", "(at 0 -4.1 90)"), PLACEMENT, J1, "other drawing on F.Silkscreen"),
    ((PCB, '"Reference" "J1"', "(thickness 0.15)", "(thickness 0.1)"), PLACEMENT, J1, "other drawing on F.Silkscreen"),
    # the copper
    ((PCB, "(width 0.25)", "(width 0.3)"), COPPER, "LED_A", "1 track: width: 0.25 to 0.3"),
    ((PCB, "(end 116.175 104)", '(layer "F.Cu")', '(layer "B.Cu")'), COPPER, "LED_A", "1 track: layer: F.Cu to B.Cu"),
    ((PCB, '(width 0.25) (layer "F.Cu")', '(width 0.25) (layers "F.Cu" "F.Mask")'),
     COPPER, "LED_A", "1 track: open in the solder mask: no to yes"),
    ((PCB, "(end 117.825 106.27)", "(end 117.825 106)"), COPPER, "GND", "1 track moved"),
    ((PCB, "(drill 0.4)", "(drill 0.3)"), COPPER, "GND", "1 via: hole: 0.4 to 0.3"),
    ((PCB, '(layers "F.Cu" "B.Cu") (net 1)', '(layers "F.Cu" "B.Cu") (tenting (front yes) (back no)) (net 1)'),
     COPPER, "Vias", "1 via: covered by solder mask: front and back to front"),
    ((PCB, "(drill 0.4)", "(drill 0.4) (filling yes)"), COPPER, "Vias", "1 via: filled: no to yes"),
    ((PCB, "(drill 0.4)", "(drill 0.4) (remove_unused_layers yes) (keep_end_layers yes)"),
     COPPER, "Vias", "1 via: unused rings: kept to left out"),
    ((PCB, "(drill 0.4)", '(drill 0.4) (backdrill (size 0.6) (layers "B.Cu" "In1.Cu"))'),
     COPPER, "Vias", "1 via: drilled back: no to size 0.6, layers B.Cu In1.Cu"),
    ((PCB, "(drill 0.4)", '(drill 0.4) (padstack (mode front_inner_back) (layer "Inner" (size 0.6)))'),
     COPPER, "Vias", "1 via: padstack: none to mode front_inner_back, layer Inner size 0.6"),
    ((PCB, "(clearance 0.5)", "(clearance 0.3)"), COPPER, "GND", "1 zone: clearance: 0.5 to 0.3"),
    ((PCB, "(min_thickness 0.25)", "(min_thickness 0.3)"), COPPER, "GND", "1 zone: smallest width: 0.25 to 0.3"),
    ((PCB, "(connect_pads yes", "(connect_pads"), COPPER, "GND", "1 zone: pads are joined: solidly to by spokes"),
    ((PCB, "(connect_pads yes", "(connect_pads no"), COPPER, "GND", "1 zone: pads are joined: solidly to not at all"),
    ((PCB, "(thermal_gap 0.5)", "(thermal_gap 0.4)"), COPPER, "GND", "1 zone: gap round pads with spokes: 0.5 to 0.4"),
    ((PCB, "(thermal_bridge_width 0.5)", "(thermal_bridge_width 0.4)"),
     COPPER, "GND", "1 zone: width of the spokes: 0.5 to 0.4"),
    ((PCB, "(fill yes", "(fill yes (mode hatch)"), COPPER, "GND", "1 zone: fill: solid to hatched"),
    ((PCB, "(fill yes", "(fill yes (island_removal_mode 1)"), COPPER, "GND", "1 zone: islands: removed to kept"),
    ((PCB, "(fill yes", "(fill yes (island_removal_mode 2) (island_area_min 10)"), COPPER, "GND",
     "1 zone: islands: removed to removed if they are small; smallest island: none to 10"),
    ((PCB, "(hatch edge 0.5)", "(hatch edge 0.5) (priority 3)"), COPPER, "GND", "1 zone: priority: 0 to 3"),
    ((PCB, "(xy 121.5 98.5)", "(xy 120 98.5)"), COPPER, "GND", "1 zone: outline changed"),
    # the board
    ((PCB, "(end 122 111)", "(end 122 110)"), BOARD, "Outline of the board", "size: 22 × 13 mm to 22 × 12 mm"),
    ((PCB, "(gr_rect", "(gr_line"), BOARD, "Outline of the board", "it is not closed any more"),
    ((PCB, "(thickness 1.6)", "(thickness 0.8)"), BOARD, "Build-up of the board", "thickness: 1.6 to 0.8"),
    ((PCB, '(0 "F.Cu" signal)', '(0 "F.Cu" signal) (4 "In1.Cu" signal)'),
     BOARD, "Build-up of the board", "copper layers: 2 to 3"),
    ((PCB, "(pad_to_mask_clearance 0)", "(stackup (dielectric_constraints yes)) (pad_to_mask_clearance 0)"),
     BOARD, "Build-up of the board", "impedance control: no to yes"),
    ((PCB, *STACKUP), BOARD, "Build-up of the board", "what its layers are made of is written down now"),
    ((PCB, "(pad_to_mask_clearance 0)", "(pad_to_mask_clearance 0.1)"),
     BOARD, "Solder mask and paste of the board", "solder mask expansion: none to 0.1"),
    ((PCB, '(0 "F.Cu" signal)', '(0 "F.Cu" signal "Top")'), BOARD, "Names of the layers", "F.Cu: F.Cu to Top"),
    ((PCB, '(rev "A")', '(rev "B")'), BOARD, "Title block of the board", "revision: A to B"),
    ((PCB, "(gr_text", '(gr_line (start 101 99) (end 103 99) (layer "F.SilkS")) (gr_text'),
     BOARD, "Drawing on F.Silkscreen", "1 line added"),
    ((PCB, "(gr_text", '(gr_poly (pts) (layer "F.SilkS")) (gr_text'),                       # one that has no corners
     BOARD, "Drawing on F.Silkscreen", "1 line added"),
    # the sheets
    ((LIGHT, '(rev "A")', '(rev "B")'), SCHEMATIC, "Sheet Light, title block", "revision: A to B"),
    ((LIGHT, '(paper "A5")', '(paper "A4")'),
     SCHEMATIC, "Sheet Light", "size of the page: 210 × 148 mm to 297 × 210 mm"),
    ((ROOT, "(size 25.4 17.78)", "(size 25.4 20.32)"), SCHEMATIC, "Sheet tiny", "1 sheet box moved"),
    ((ROOT, "(at 40.64 78.74 0)", "(at 40.64 81.28 0)"), SCHEMATIC, "Text “Fit J1 last”", "moved"),
    # the rules
    ((PRO, '"min_clearance": 0.2', '"min_clearance": 0.15'),
     RULES, "Smallest sizes and distances", "min clearance: 0.2 to 0.15"),
    ((PRO, '"silk_overlap": "warning"', '"silk_overlap": "error"'),
     RULES, "Which design rules are errors", "silk overlap: warning to error"),
    ((PRO, '"power_pin_not_driven": "ignore"', '"power_pin_not_driven": "error"'),
     RULES, "Which electrical rules are errors", "power pin not driven: ignore to error"),
    ((PRO, '"track_width": 0.25', '"track_width": 0.3'), RULES, "Net class Default", "track width: 0.25 to 0.3"),
    ((PRO, '"rules": {', '"drc_exclusions": ["x"], "rules": {'),
     RULES, "Violations that are excluded in KiCad", "design rules: 0 to 1"),
    ((PRO, '"erc": {', '"erc": {"erc_exclusions": ["x"],'),
     RULES, "Violations that are excluded in KiCad", "electrical rules: 0 to 1"),
    ((PRO, '"text_variables": {}', '"text_variables": {"V": "2"}'), RULES, "Text variables", "V: 2"),
])
def test_one_change_in_a_file_is_one_row(compare, how, group, title, line):
    assert rows(compare(how)) == [(group, title, [line])]


def test_what_changed_in_the_schematic_and_on_the_board_is_told_once(compare):
    some = compare((PCB, '"Value" "1k"', '"Value" "2k2"'), (LIGHT, '"Value" "1k"', '"Value" "2k2"'))
    assert rows(some) == [(PARTS, "R1 2k2", ["value: 1k to 2k2"])]
    assert some[0].parts == [2] and [(p.x, p.y) for p in some[0].places] == [(112, 104)]


def test_a_part_that_leaves_the_placement_file_is_told_once(compare):
    some = compare((PCB, "(attr smd", "(attr smd exclude_from_pos_files"),      # KiCad 10 has this mark in both files
                   (LIGHT, FITTED, "(on_board yes)", "(on_board yes) (in_pos_files no)"))
    assert rows(some) == [(PARTS, R1, ["in the placement file: yes to no"])]


def field(value, name="MFR"):
    """Edits that give R1 a field: the one on its sheet, the other on the board, as KiCad copies it there."""
    new = f'(property "{name}" "{value}" (at 0 0 0)) (property "MPN"'
    return [(file, '(property "MPN"', new) for file in (LIGHT, PCB)]


@pytest.mark.parametrize("edits, before, title, line", [
    (field("Yageo"), [], R1, "MFR: none to Yageo"),
    (field("Yageo"), field("Vishay")[:1], R1, "MFR: Vishay to Yageo"),                  # the board had none yet
    (field("Yageo", "Field4"), [], R1, "Field4: none to Yageo"),                        # as KiCad calls a new one
    (field("Yageo")[:1], [], ON_SHEETS, "MFR: none to Yageo"),
    (field("Yageo")[1:], [], ON_BOARD, "MFR: none to Yageo")])
def test_a_field_that_the_board_got_from_the_sheets_is_told_once(compare, edits, before, title, line):
    assert rows(compare(*edits, before=before)) == [(PARTS, title, [line])]


@pytest.mark.parametrize("value", ["Yageo", ""])
def test_a_field_that_the_sheets_had_before_is_no_change_when_the_board_gets_it(tiny, tmp_path, value):
    """Not even if it says nothing there."""
    sheet, _ = field("Yageo")
    _, board = field(value)
    edit(tiny, sheet)
    old = read(shutil.copytree(tiny, tmp_path / "old"))
    edit(tiny, board)
    assert [c.group for c in diff.compare(old, read(tiny))] == [FILES]


def test_the_fields_that_a_footprint_got_from_its_new_symbol_are_not_told(tiny, tmp_path):
    old = shutil.copytree(tiny, tmp_path / "old")
    edit(old, SYMBOL, (PCB, '(property "MPN"', '(property "ki_note"'))
    some = diff.compare(read(old), read(tiny))
    assert rows(some)[0] == (PARTS, R1, ["in the schematic now"]) and [c.group for c in some] == [PARTS, FILES]


def test_the_same_change_of_several_parts_is_one_row(compare):
    some = compare((PCB, lambda text: text.replace("(attr smd)", "(attr smd dnp)")),
                   (LIGHT, lambda text: text.replace("(dnp no)", "(dnp yes)")))
    assert rows(some) == [(PARTS, "D1, R1", ["fitted: yes to no"])]
    assert some[0].parts == [0, 2] and len(some[0].places) == 2


def test_rows_that_say_the_same_become_one_with_all_that_they_show():
    some = [Change(CONNECTIONS, "changed", ref, ["pin 1: A to B"], [Place(n, n)], [n], ["/B"], [ref])
            for n, ref in enumerate(("R1", "R2"))]
    assert diff._joined(some) == [Change(CONNECTIONS, "changed", "R1, R2", ["pin 1: A to B"],
                                         [Place(0, 0), Place(1, 1)], [0, 1], ["/B"], ["R1", "R2"])]


def test_of_many_things_with_the_same_change_the_first_are_named(compare):
    texts = " ".join(f'(gr_text "{n},5 A" (at 10{n} 99) (layer "F.SilkS"))' for n in range(8))
    assert rows(compare((PCB, "(gr_text", f"{texts} (gr_text"))) == [
        (BOARD, "Texts “0,5 A”, “1,5 A”, “2,5 A”, “3,5 A”, “4,5 A”, “5,5 A” and 2 more", ["on F.Silkscreen"])]


def test_things_are_matched_by_their_surest_names_and_each_only_once():
    """Two parts of a board that has no references yet, and a third one that is new."""
    a, b, new = ([[uuid], ["REF**"]] for uuid in "abc")
    assert diff._paired([a, b], [a]) == {0: 0}
    assert diff._paired([a, b], [new, b, new]) == {1: 1, 0: 0}


def swapped(file, before, a, b):
    """Edits that put two texts in each other's place, both after a third one."""
    return (file, before, a, "(?)"), (file, before, b, a), (file, before, "(?)", b)


def test_pads_that_changed_places_are_told(compare):
    assert rows(compare(*swapped(PCB, '"J1"', "(at 0 -1.27)", "(at 0 1.27)"))) == [
        (PLACEMENT, J1, ["pads 1, 2: other place"])]


@pytest.mark.parametrize("then, now, line", [((0.3, 0.3), (0.5, 0.3), "clearance: 0.3 to 0.3 and 0.5"),
                                             ((0.3, 0.3), (0.3,), "1 removed"), ((0.3,), (), "1 removed")])
def test_several_pads_with_the_same_number(compare, then, now, line):
    """The holes for the pegs of a connector, by the distance that they keep."""
    def pegs(gaps):
        peg = '(pad "" np_thru_hole circle (at 0 {}) (size 1 1) (drill 1) (clearance {}) (uuid "p{}")) '
        return PCB, '(pad "1" thru', "".join(peg.format(6 + n, gap, n) for n, gap in enumerate(gaps)) + '(pad "1" thru'
    assert rows(compare(pegs(now), before=[pegs(then)])) == [(PLACEMENT, J1, [f"pad without a number: {line}"])]


def test_a_slot_that_lies_across_now_is_told(compare):
    some = compare((PCB, "(drill 1)", "(drill oval 1.4 1)"), before=[(PCB, "(drill 1)", "(drill oval 1 1.4)")])
    assert rows(some) == [(PLACEMENT, J1, ["pad 1: other hole"])]


def test_pins_that_changed_their_nets_are_told_with_both(compare):
    """An LED that was drawn the wrong way round, and the board follows."""
    some = compare(*swapped(LIGHT, LED, '(number "1"', '(number "2"'),
                   *swapped(PCB, '"D1"', '(net 1 "GND")', '(net 3 "/Light/LED_A")'))
    assert rows(some) == [(CONNECTIONS, "D1 green", ["pin 1 (A): GND to LED_A", "pin 2 (K): LED_A to GND"])]
    assert some[0].parts == [0] and some[0].nets == ["/Light/LED_A", "GND"]


def test_a_net_without_a_label_is_not_told_if_only_a_part_on_it_was_turned_round(compare):
    """KiCad calls it after the pin of the LED that is on it. R1 is still on the same net."""
    def named(pad):
        return PCB, lambda text: text.replace("/Light/LED_A", f"Net-(D1-Pad{pad})")
    assert rows(compare(named(1), *swapped(PCB, '"D1"', '(net 1 "GND")', '(net 3 "Net-(D1-Pad1)")'),
                        before=[named(2)])) == [(CONNECTIONS, "D1 green, on the board", [
                            "pad 1 (K): GND to Net-(D1-Pad1)", "pad 2 (A): Net-(D1-Pad1) to GND"])]


def test_a_symbol_with_other_pin_numbers_tells_them_with_their_nets(compare):
    assert rows(compare((LIGHT, LED, '(number "1"', '(number "K"'), (LIGHT, LED, '(number "2"', '(number "A"'))) == [
        (CONNECTIONS, "D1 green, in the schematic",
         ["pins that are gone: 1 on GND, 2 on LED_A", "pins that are new: A on LED_A, K on GND"])]


def test_pins_that_are_new_on_the_sheets_and_on_the_board_are_told_once(compare):
    """A connector got a pin. Its footprint got the pad, and two more for the screws. The symbol has not moved."""
    pin = '(pin passive line (at 5.08 -3.81 180) (name "EN") (number "3")) '
    pad = '(pad "{}" thru_hole circle (at 0 {}) (size 2 2) (drill 1) (layers "*.Cu"){}) '
    pads = pad.format(3, 4, ' (net 2 "/VIN")') + pad.format("S1", 6, "") + pad.format("S2", 8, "")
    some = compare((ROOT, "(pin passive", f"{pin}(pin passive"), (PCB, '(pad "1" thru', f'{pads}(pad "1" thru'),
                   (ROOT, "(label", '(label "VIN" (at 45.72 54.61 0)) (label'))
    assert rows(some) == [(CONNECTIONS, J1, ["pins that are new: 3 on VIN"]),
                          (CONNECTIONS, f"{J1}, on the board", ["pads that are new: S1 on no net, S2 on no net"]),
                          (SCHEMATIC, "Sheet tiny", ["1 label added"])]


# ---------------------------------------------------------------- parts that come and go
def without(start):
    """An edit that takes the item out whose text begins so."""
    return lambda text: re.sub(r"\n\t" + re.escape(start) + r".*?\n\t\)", "", text, count=1, flags=re.S)


SYMBOL, FOOTPRINT = (LIGHT, without('(symbol\n\t\t(lib_id "Tiny:R")')), (PCB, without('(footprint "Tiny:R_0603"'))


@pytest.mark.parametrize("edits, before, line", [
    ([SYMBOL], [], "not in the schematic any more"), ([], [SYMBOL], "in the schematic now"),
    ([FOOTPRINT], [], "not on the board any more"), ([], [FOOTPRINT], "on the board now")])
def test_a_part_that_is_on_one_side_only(compare, edits, before, line):
    some = compare(*edits, before=before)
    assert rows(some) == [(PARTS, R1, [line])] and some[0].places


@pytest.mark.parametrize("edits, before, kind, parts", [([SYMBOL, FOOTPRINT], [], "removed", []),
                                                        ([], [SYMBOL, FOOTPRINT], "added", [2])])
def test_a_part_that_is_gone_or_new(compare, edits, before, kind, parts):
    one, = compare(*edits, before=before)
    assert (one.group, one.kind, one.title, one.lines) == (PARTS, kind, R1, ["between VIN and LED_A"])
    assert one.parts == parts and [(p.x, p.y) for p in one.places] == [(112, 104)]


def test_another_footprint_says_nothing_about_its_pads(compare):
    some = compare((PCB, '"Tiny:R_0603"', '"Tiny:R_0402"'), (PCB, "(size 0.8 0.95)", "(size 0.6 0.6)"))
    assert rows(some) == [(PARTS, ON_BOARD, ["footprint: Tiny:R_0603 to Tiny:R_0402"])]


@pytest.mark.parametrize("edits, title", [([SYMBOL], ON_BOARD), ([FOOTPRINT], ON_SHEETS)])
def test_a_part_that_is_new_on_one_side_only(compare, edits, title):
    one, = (c for c in compare(*edits, before=[SYMBOL, FOOTPRINT]) if c.group == PARTS)
    assert (one.kind, one.title) == ("added", title)


def test_a_part_with_two_pins_says_what_it_lies_between_and_others_do_not(compare):
    point = ('(footprint "Tiny:TP" (layer "F.Cu") (at 101 99) (property "Reference" "TP1") '
             '(pad "1" smd circle (at 0 0) (size 1 1) (layers "F.Cu"))) (footprint')
    assert rows(compare((PCB, "(footprint", point))) == [(PARTS, "TP1, on the board", [])]


def test_parts_without_a_reference_are_called_by_their_values(compare):
    bare = [(file, lambda text: re.sub(r'("Reference"|\(reference) "[RD]1"', r'\1 ""', text)) for file in (PCB, LIGHT)]
    some = compare(*bare, (PCB, lambda text: text.replace("(attr smd)", "(attr smd dnp)")), before=bare)
    assert rows(some) == [(PARTS, "1k, green, on the board", ["fitted: yes to no"])]


def test_a_part_with_another_number_is_the_same_part(compare):
    some = compare((LIGHT, '(reference "R1")', '(reference "R20")'), (PCB, '"Reference" "R1"', '"Reference" "R20"'))
    assert rows(some) == [(PARTS, "R20 1k", ["reference: R1 to R20"])]


def test_a_part_that_was_drawn_anew_is_matched_by_its_reference(compare):
    ids = [(LIGHT, "6588eb7a", "7588eb7a"), (PCB, "6588eb7a", "7588eb7a"), (PCB, "0f538e1e", "1f538e1e")]
    assert [c.group for c in compare(*ids)] == [FILES]


# ---------------------------------------------------------------- nets
def test_a_net_with_another_name_is_one_row(compare):
    some = compare((LIGHT, '(label "LED_A"', '(label "LAMP"'), (PCB, lambda text: text.replace("LED_A", "LAMP")))
    assert rows(some) == [(CONNECTIONS, "Net LAMP", ["it was called LED_A"]),
                          (SCHEMATIC, "Sheet Light", ["1 label changed"])]
    assert some[0].nets == ["/Light/LAMP"]


def twice(first, second):
    """An edit that puts a second box with the same file on the root sheet, and gives both a name."""
    def write(text):
        sheet = re.search(r"\n\t\(sheet\n.*?\n\t\)", text, re.S)[0]
        return text.replace(sheet, sheet.replace('"Light"', f'"{first}"')
                            + sheet.replace("df7e4963", "ef7e4963").replace('"Light"', f'"{second}"'))
    return ROOT, write


def test_nets_that_got_the_same_new_name_on_two_sheets_are_one_row(compare):
    some = compare((LIGHT, '(label "LED_A"', '(label "LAMP"'), twice("Light", "Light 2"),
                   before=[twice("Light", "Light 2")])
    assert rows(some) == [(CONNECTIONS, "Net LAMP, in the schematic", ["it was called LED_A"]),
                          (SCHEMATIC, "Sheets Light, Light 2", ["1 label changed"])]
    assert some[0].nets == ["/Light 2/LAMP", "/Light/LAMP"]


def test_a_net_that_has_its_new_name_only_on_the_sheets_yet(compare):
    assert rows(compare((LIGHT, '(label "LED_A"', '(label "LAMP"')))[0] == (
        CONNECTIONS, "Net LAMP, in the schematic", ["it was called LED_A"])


def test_a_net_that_lost_its_label_has_the_name_that_kicad_gives_it(compare):
    assert rows(compare((LIGHT, '(label "LED_A"', '(text "LED_A"')))[0] == (
        CONNECTIONS, "Net Net-(D1-A), in the schematic", ["it was called LED_A"])


def test_a_net_that_got_another_name_together_with_its_sheet(compare):
    some = compare((ROOT, '"Sheetname" "Light"', '"Sheetname" "Lamp"'), (LIGHT, '(label "LED_A"', '(label "LAMP"'),
                   (PCB, lambda text: text.replace("/Light/LED_A", "/Lamp/LAMP")))
    assert rows(some) == [(CONNECTIONS, "Net LAMP", ["it was called LED_A"]),
                          (SCHEMATIC, "Sheet Lamp", ["it was called Light", "1 label changed"])]


def test_a_name_that_only_follows_the_name_of_a_part_is_not_told(compare):
    """KiCad calls a net without a label "Net-(D1-A)"."""
    bare = LIGHT, '(label "LED_A"', '(text "LED_A"'
    assert rows(compare(bare, (LIGHT, '(reference "D1")', '(reference "D9")'), before=[bare])) == [
        (PARTS, "D9 green, in the schematic", ["reference: D1 to D9"])]


@pytest.mark.parametrize("vin, gnd", [("X2-Pad1", "X1-Pad1"), ("R1-Pad1", "X2-Pad1")])
def test_parts_that_swapped_their_numbers_take_the_names_of_their_nets_with_them(compare, vin, gnd):
    """As after a new annotation: a name that was there before is that of another net now. KiCad can also have chosen
    another pin for the name."""
    def write(j1, d1, vin, gnd):
        new = {'"/VIN"': f'"Net-({vin})"', '"GND"': f'"Net-({gnd})"',
               '"Reference" "J1"': f'"Reference" "{j1}"', '"Reference" "D1"': f'"Reference" "{d1}"'}
        return PCB, lambda text: re.sub("|".join(new), lambda m: new[m[0]], text)
    assert rows(compare(write("X2", "X1", vin, gnd), before=[write("X1", "X2", "X1-Pad1", "X2-Pad1")])) == [
        (PARTS, "D1 green, on the board", ["reference: X2 to X1"]),
        (PARTS, f"{J1}, on the board", ["reference: X1 to X2"])]


def test_a_net_that_follows_the_number_of_a_part_lost_a_pin(compare):
    """Its other pin is on a new net now, whose name could be the new one of this net as well."""
    def write(r1, d1):
        new = {'"Reference" "R1"': f'"Reference" "{r1}"', '"/Light/LED_A"': f'"Net-({r1}-Pad2)"'}
        return [(PCB, lambda text: re.sub("|".join(new), lambda m: new[m[0]], text)),
                (PCB, '"D1"', f'(net 3 "Net-({r1}-Pad2)")', d1)]
    some = compare(*write("R5", '(net 4 "LAMP")'), before=write("R1", '(net 3 "Net-(R1-Pad2)")'))
    assert rows(some)[:2] == [(CONNECTIONS, "D1 green, on the board", ["pad 2 (A): Net-(R5-Pad2) to LAMP"]),
                              (PARTS, ON_BOARD, ["reference: R1 to R5"])]


def test_copper_on_a_pad_without_a_net_has_none_either_whatever_kicad_calls_it(compare):
    def loose(ref):
        return PCB, lambda text: text.replace("/Light/LED_A", f"unconnected-({ref}-Pad2)")
    assert rows(compare(loose("R9"), (PCB, '"Reference" "R1"', '"Reference" "R9"'), before=[loose("R1")])) == [
        (PARTS, ON_BOARD, ["reference: R1 to R9"])]


def test_sheets_that_swapped_their_names_take_the_names_of_their_nets_with_them(compare):
    """The board does not know of it yet, and says the same as before."""
    board = PCB, lambda text: text.replace('"/VIN"', '"/Light 2/LED_A"')
    assert rows(compare(twice("Light 2", "Light"), board, before=[twice("Light", "Light 2"), board])) == [
        (SCHEMATIC, "Sheet Light 2", ["it was called Light"]), (SCHEMATIC, "Sheet Light", ["it was called Light 2"])]


def test_of_two_nets_that_became_a_new_one_the_pins_of_one_are_told(compare):
    some = compare((PCB, lambda text: re.sub(r'\(net (2 "/VIN"|3 "/Light/LED_A")\)', '(net 5 "/SUPPLY")', text)))
    assert rows(some)[:3] == [(CONNECTIONS, "Net SUPPLY, on the board", ["it was called LED_A"]),
                              (CONNECTIONS, f"{J1}, on the board", ["pad 1 (VIN): VIN to SUPPLY"]),
                              (CONNECTIONS, ON_BOARD, ["pad 1: VIN to SUPPLY"])]


def test_a_net_that_was_split_has_the_name_that_most_of_its_pins_have_now(compare):
    one = PCB, lambda text: text.replace('(net 3 "/Light/LED_A")', '(net 2 "/VIN")')
    some = compare(one, (PCB, lambda text: text.replace('"/VIN"', '"/Z"')),
                   (PCB, '"J1"', '(net 2 "/Z")', '(net 4 "/B")'), before=[one])
    assert rows(some)[:2] == [(CONNECTIONS, "Net Z, on the board", ["it was called VIN"]),
                              (CONNECTIONS, f"{J1}, on the board", ["pad 1 (VIN): Z to B"])]


def test_the_pins_of_a_net_that_became_a_part_of_another_are_told(compare):
    """LED_A is gone, but no net was only renamed: its pins are on GND now, which was there before."""
    some = compare((PCB, lambda text: text.replace('(net 3 "/Light/LED_A")', '(net 1 "GND")')))
    assert rows(some)[:2] == [(CONNECTIONS, "D1 green, on the board", ["pad 2 (A): LED_A to GND"]),
                              (CONNECTIONS, "R1 1k, on the board", ["pad 2: LED_A to GND"])]


# ---------------------------------------------------------------- where parts are
@pytest.mark.parametrize("dx, dy", [(10, 0), (0, 5), (1.3333, -0.0415), (12.7, 0.635)])
def test_a_board_that_was_moved_on_its_page_is_one_row(compare, dx, dy):
    """Whichever step: whoever rounds places before comparing them finds other numbers after 0.0415 mm."""
    assert rows(compare((PCB, lambda text: shifted(text, dx, dy)))) == [
        (PLACEMENT, "The whole board", [f"moved by {diff._mm(math.hypot(dx, dy))} mm on its page"])]


@pytest.mark.parametrize("start", ["(gr_rect", '(footprint "'])
def test_a_board_without_an_outline_or_without_parts_can_be_moved_too(compare, start):
    def bare(text):
        return re.sub(rf"\n\t{re.escape(start)}.*?(?=\n\t\()", "", text, flags=re.S)
    assert rows(compare((PCB, lambda text: shifted(bare(text), 10, 5)), before=[(PCB, bare)])) == [
        (PLACEMENT, "The whole board", ["moved by 11.18 mm on its page"])]


def test_a_board_that_was_moved_and_got_its_outline_only_then(compare):
    line = PCB, "(gr_rect", "(gr_line"
    assert rows(compare((PCB, lambda text: shifted(text, 10, 5)), before=[line])) == [
        (PLACEMENT, "The whole board", ["moved by 11.18 mm on its page"]),
        (BOARD, "Outline of the board", ["it is closed now"])]


def test_the_first_outline_of_an_empty_board(compare):
    bare = PCB, lambda text: re.sub(r'\n\t(\(footprint "|\(gr_rect).*?(?=\n\t\()', "", text, flags=re.S)
    outline = PCB, "(gr_text", '(gr_rect (start 100 98) (end 122 111) (layer "Edge.Cuts")) (gr_text'
    assert rows(compare(bare, outline, before=[bare])) == [(BOARD, "Outline of the board", ["it is closed now"])]


def moved(parts):
    """An edit that moves the first parts of the board by 1 mm."""
    return PCB, lambda text: re.sub(r"\n\t\t\(at (\S+) ", lambda m: f"\n\t\t(at {float(m[1]) + 1} ", text, count=parts)


def test_parts_that_were_moved_on_a_board_that_stayed(compare):
    assert rows(compare(moved(3))) == [(PLACEMENT, "D1, J1, R1", ["moved by 1 mm"])]


def test_an_outline_that_was_moved_under_its_parts(compare):
    some = compare((PCB, "(start 100 98) (end 122 111)", "(start 101 98) (end 123 111)"))
    assert [(c.group, c.title) for c in some] == [(BOARD, "Outline of the board")]


@pytest.mark.parametrize("parts, points, ways", [
    (2, 0, {"J1, R1": "1 mm"}), (3, 3, {"A part without a reference or a value": "2 mm", "D1, J1, R1": "1 mm"})])
def test_without_an_outline_the_board_was_only_moved_if_most_of_its_parts_were(compare, parts, points, ways):
    """Two of the test points have stayed where they were, and the third one went another way."""
    bare = [(PCB, "(gr_rect", '(gr_rect (layer "F.Fab")'), (PCB, "(footprint", " ".join(
        f'(footprint "Tiny:TP" (layer "F.Cu") (uuid "tp{n}") (at 10{n} 99))' for n in range(points)) + "(footprint")]
    some = compare(*bare, moved(parts), (PCB, lambda text: text.replace("(at 102 99)", "(at 102 97)")), before=bare)
    assert rows(some) == [(PLACEMENT, who, [f"moved by {way}"]) for who, way in ways.items()]


def test_places_on_a_board_that_was_moved(compare):
    """What is gone is shown where it would be now."""
    some = compare((PCB, lambda text: shifted(text, 10, 5)), SYMBOL, FOOTPRINT, (PCB, '"Supply"', '"Input"'))
    assert [(c.kind, c.places[0].x, c.places[0].y) for c in some if c.group == PARTS] == [
        ("removed", 122, 109), ("changed", 115, 110)]


def test_a_part_that_was_only_turned_or_put_on_the_other_side_looks_the_same(compare):
    """KiCad writes the angles of pads and texts as on the board, and mirrors a flipped part with its texts. Here the
    references stand askew. That of D1 would be upside down now, so KiCad turns it round and swaps its ends."""
    def write(text):
        before, r1, d1, after = re.split(r'(?=\(footprint "Tiny:R_|\(footprint "Tiny:LED_|\(gr_rect)', text)
        r1 = re.sub(r"(\(at \S+ \S+?)(?: 0)?\)", r"\1 90)", r1)
        d1 = d1.replace('"F.', '"B.').replace("(thickness 0.15))", "(thickness 0.15)) (justify mirror)")
        d1 = re.sub(r"\(at 0 (-?)1\.73 0\)", lambda m: f"(at 0 {'' if m[1] else '-'}1.73 0)", d1)
        return before + r1 + d1 + after

    its, others = '"Reference" "D1"', '"Reference" "R1"'
    some = compare((PCB, write), (PCB, its, " 0)", " 150)"), (PCB, its, "(justify", "(justify right"),
                   (PCB, others, " 90)", " 120)"),
                   before=[(PCB, its, "0.15))", "0.15)) (justify left)"), (PCB, its, " 0)", " 30)"),
                           (PCB, others, " 0)", " 30)")])
    assert rows(some) == [(PLACEMENT, "D1 green", ["on the back side now"]),
                          (PLACEMENT, R1, ["turned from 0° to 90°"])]


def test_a_part_on_the_other_side_has_not_been_turned_too(compare):
    """KiCad changes the angle with the side."""
    one, = compare((PCB, "(footprint", '(layer "F.Cu")', '(layer "B.Cu")'), (PCB, "(at 105 105)", "(at 105 105 90)"))
    assert one.lines[0] == "on the back side now" and not any("turned" in line for line in one.lines)


def test_a_rectangle_and_its_four_lines_are_the_same_drawing(compare):
    line = '(fp_line (start {} {}) (end {} {}) (stroke (width 0.05) (type solid)) (layer "F.CrtYd") (uuid "c-{}"))'
    corners = [(-1.8, -3.1), (1.8, -3.1), (1.8, 3.1), (-1.8, 3.1)]
    lines = " ".join(line.format(*a, *b, n) for n, (a, b) in enumerate(zip(corners, corners[1:] + corners[:1])))
    assert [c.group for c in compare((PCB, lambda text: re.sub(r"\(fp_rect \(start -1\.8.*", lines, text)))] == [FILES]


# ---------------------------------------------------------------- the copper and the board
def test_the_copper_of_a_net_is_one_row(compare):
    some = compare((PCB, "(end 105.27 104) (width 0.4)", "(end 105.27 104) (width 0.5)"),
                   (PCB, lambda text: re.sub(r"\n\t\(segment \(start 105\.27 .*", "", text)),
                   (PCB, "(drill 0.4)", "(drill 0.3)"), (PCB, "(clearance 0.5)", "(clearance 0.3)"),
                   (PCB, "(via", 2 * '(via (at 101 100) (size 0.8) (drill 0.4) (layers "F.Cu" "B.Cu"))\n\t' + "(via"))
    assert rows(some) == [(COPPER, "GND", ["1 via: hole: 0.4 to 0.3", "1 zone: clearance: 0.5 to 0.3"]),
                          (COPPER, "VIN", ["1 track removed", "1 track: width: 0.4 to 0.5"]),
                          (COPPER, "Copper without a net", ["2 vias added"])]
    assert [c.nets for c in some] == [["GND"], ["/VIN"], []]
    assert (some[1].places[0].x, some[1].places[0].y, some[1].places[0].layer) == (108.2225, 104, "F.Cu")


def test_copper_that_is_drawn(compare):
    """A line and a text on the board, and a line in the footprint of one of two parts that have the same reference."""
    line = '{}_line (start 0 0) (end 1 0) (stroke (width 0.2) (type solid)) (layer "F.Cu"))'
    twin = PCB, '"Reference" "D1"', '"Reference" "J1"'
    some = compare(twin, (PCB, '(pad "1" thru', line.format("(fp") + ' (pad "1" thru'),
                   (PCB, "(gr_text", line.format("(gr") + ' (gr_text "X1" (at 104 99) (layer "F.Cu")) (gr_text'),
                   before=[twin])
    assert rows(some) == [(PLACEMENT, J1, ["other drawing on F.Cu"]),
                          (COPPER, "Copper without a net", ["1 drawing added"]), (BOARD, "Text “X1”", ["on F.Cu"])]
    assert [(p.x, p.y) for p in some[1].places] == [(0.5, 0)]


@pytest.mark.parametrize("end, width", [("1 1", 0.2), ("1 0", 0.3)])
def test_copper_that_was_drawn_differently(compare, end, width):
    def line(end, width):
        return PCB, "(gr_text", (f'(gr_line (start 0 0) (end {end}) (stroke (width {width}) (type solid)) '
                                 '(layer "F.Cu") (uuid "line")) (gr_text')
    assert rows(compare(line(end, width), before=[line("1 0", 0.2)])) == [
        (COPPER, "Copper without a net", ["1 drawing: other shape or place"])]


def test_copper_that_is_drawn_in_a_part_without_a_reference_belongs_to_the_part(compare):
    def logos(x):
        return PCB, "(gr_text", " ".join(
            f'(footprint "Tiny:Logo" (layer "F.Cu") (uuid "logo{n}") (at {at} 99) (fp_poly (pts (xy 0 0) (xy 1 0) '
            f'(xy 1 1)) (fill solid) (layer "F.Cu") (uuid "poly{n}")))' for n, at in enumerate((102, x))) + " (gr_text"
    assert rows(compare(logos(107), before=[logos(106)])) == [
        (PLACEMENT, "A part without a reference or a value", ["moved by 1 mm"])]


def test_a_curved_track_is_shown_on_its_curve(compare):
    one, = compare((PCB, "(via", '(arc (start 101 99) (mid 102 100) (end 103 99) (width 0.2) (layer "F.Cu"))\n\t(via'))
    assert one.lines == ["1 track added"] and [(p.x, p.y) for p in one.places] == [(102, 100)]


def test_a_via_that_ends_at_another_layer(compare):
    inner = PCB, '(0 "F.Cu" signal)', '(0 "F.Cu" signal) (4 "In1.Cu" signal "Ground")'
    some = compare(inner, (PCB, '(layers "F.Cu" "B.Cu") (net 1)', '(layers "F.Cu" "In1.Cu") (net 1)'), before=[inner])
    assert (COPPER, "GND", ["1 via: layers: F.Cu and B.Cu to F.Cu and Ground"]) in rows(some)


def test_nets_with_the_same_short_name_are_told_in_full(compare):
    """Two channels of an amplifier."""
    def tracks(width):
        return PCB, "(segment", " ".join(f'(segment (start 101 9{n}) (end 103 9{n}) (width {width}) (layer "F.Cu") '
                                         f'(net {n} "/Channel {n}/OUT"))' for n in (8, 9)) + " (segment"
    assert rows(compare(tracks(0.3), before=[tracks(0.2)])) == [
        (COPPER, f"/Channel {n}/OUT", ["1 track: width: 0.2 to 0.3"]) for n in (8, 9)]


def test_a_board_with_more_layers_has_the_same_pads(compare):
    """They go through all of them, and here the file says something in another way."""
    some = compare((PCB, '(0 "F.Cu" signal)', '(0 "F.Cu" signal) (4 "In1.Cu" signal)'),
                   (PCB, "(drill 1)", "(drill 1) (solder_mask_margin 0)"))
    assert rows(some) == [(BOARD, "Build-up of the board", ["copper layers: 2 to 3"])]


def test_a_layer_of_the_build_up(compare):
    old, new = STACKUP
    thin = new.replace("1.565", "1.165").replace("4.5", "4.2")
    assert rows(compare((PCB, old, thin), before=[(PCB, old, new)])) == [(BOARD, "Build-up of the board", [
        "thickness: 1.6 to 1.2", "dielectric 1: thickness: 1.565 to 1.165; dielectric constant: 4.5 to 4.2"])]


def test_a_build_up_that_is_not_written_down_any_more(compare):
    assert rows(compare(before=[(PCB, *STACKUP)])) == [
        (BOARD, "Build-up of the board", ["what its layers are made of is not written down any more"])]


def test_a_board_on_which_nothing_is_set(compare):
    """KiCad writes its settings into every board, but other programs do not."""
    assert [c.group for c in compare((PCB, without("(setup")))] == [FILES]


def test_an_outline_that_was_closed_is_shown_where_it_changed(compare):
    """Before that it was only a line, which is no outline, and is told as a drawing."""
    line = PCB, "(gr_rect", "(gr_line"
    hole = PCB, "(gr_text", '(gr_circle (center 110 100) (end 111 100) (layer "Edge.Cuts")) (gr_text'
    assert rows(compare(line, (PCB, "(end 122 111)", "(end 122 110)"), before=[line])) == [
        (BOARD, "Drawing on Edge.Cuts", ["1 line moved"])]
    assert rows(compare((PCB, "(gr_line", "(gr_rect"), (PCB, "(end 122 110)", "(end 122 111)"))) == [
        (BOARD, "Outline of the board", ["it is closed now"])]
    one, = compare(hole, before=[(PCB, "(gr_line", "(gr_rect")])
    assert one.lines == ["another shape of the same size"] and [(p.x, p.y) for p in one.places] == [(110, 100)]


def zone(what):
    return f'(zone (layer "B.Cu") {what} (polygon (pts (xy 101 99) (xy 105 99) (xy 105 101))))'


def test_rule_areas_and_teardrops(compare):
    def area(name, vias):
        keep = f'(keepout (tracks not_allowed) (vias {vias}) (copperpour not_allowed))'
        return PCB, "(zone", zone(f'(uuid "k") (name "{name}") {keep}') + "\n\t(zone"
    some = compare(area("Aerial", "allowed"), (PCB, "(zone", zone("(attr (teardrop (type padvia)))") + "\n\t(zone"),
                   before=[area("Antenna", "not_allowed")])
    assert [(c.group, c.kind, c.title, c.lines) for c in some] == [
        (COPPER, "added", "Teardrops", []), (BOARD, "changed", "Rule area Aerial", [
            "name: Antenna to Aerial", "forbids: tracks, vias, zone fills to tracks, zone fills"])]


@pytest.mark.parametrize("kind, tracks, line", [("added", "not_allowed", "forbids: tracks"),
                                                ("removed", "allowed", "forbids: none")])
def test_a_rule_area_that_is_new_or_gone(compare, kind, tracks, line):
    area = PCB, "(zone", zone(f'(name "Aerial") (keepout (tracks {tracks}))') + "\n\t(zone"
    one, = compare(area) if kind == "added" else compare(before=[area])
    assert (one.kind, one.title, one.lines) == (kind, "Rule area Aerial", [line])


def test_a_rule_area_in_a_footprint_belongs_to_its_drawing(compare):
    area = zone('(name "Aerial") (keepout (tracks not_allowed))')
    assert rows(compare((PCB, '(pad "1" thru', f'{area} (pad "1" thru'))) == [
        (PLACEMENT, J1, ["other drawing on B.Cu"])]


def test_how_a_text_on_the_board_is_written(compare):
    some = compare((PCB, "(gr_text", "(thickness 0.15))", '(thickness 0.1) (face "Arial")) (justify left mirror)'))
    assert rows(some) == [(BOARD, "Text “Tiny A”", [
        "font: KiCad's own to Arial", "width of the lines: 0.15 to 0.1", "mirrored: no to yes",
        "justified: center, middle to left, middle", "on F.Silkscreen"])]


def test_a_long_text_is_cut(compare):
    one, = compare((PCB, '"Tiny A"', f'"{"a" * 100}"'))
    assert one.title == f"Text “{'a' * 79}…”"


def test_a_text_and_a_barcode_on_the_board(compare):
    code = '(barcode (at 10{0} 108 0) (layer "F.SilkS") (size 4 4) (text "{0}") (type qr) (uuid "b"))\n\t(gr_text'
    some = compare((PCB, '"Tiny A"', '"Tiny B"'), (PCB, "(gr_text", code.format(4)),
                   before=[(PCB, "(gr_text", code.format(3))])
    assert rows(some) == [(BOARD, "Text “Tiny B”", ["it was “Tiny A”", "on F.Silkscreen"]),
                          (BOARD, "Drawing on F.Silkscreen", ["1 barcode changed"])]
    assert [(p.x, p.y) for c in some for p in c.places] == [(113, 108), (104, 108)]


# ---------------------------------------------------------------- what is no change
def test_a_design_that_was_only_saved_by_another_kicad_is_one_row(compare):
    newer = [(file, lambda text: text.replace('(generator_version "9.0")', '(generator_version "10.0")'))
             for file in (PCB, ROOT, LIGHT)]
    assert rows(compare(*newer)) == [(FILES, f"Files {PCB}, {ROOT}, {LIGHT}", [
        "saved by KiCad 10.0 now and by 9.0 then, but nothing that is compared here has changed"])]


def test_a_file_in_which_no_change_was_found_is_named(compare):
    assert rows(compare((PCB, "(hatch edge 0.5)", "(hatch edge 0.6)"), (LIGHT, '"Value" "1k"', '"Value" "2k2"'))) == [
        (PARTS, "R1 2k2, in the schematic", ["value: 1k to 2k2"]),
        (FILES, f"File {PCB}", ["not the same as then, but nothing that is compared here has changed"])]


def test_a_change_is_shown_on_the_sheet_if_it_is_only_there(compare):
    one, = compare((LIGHT, '"Value" "1k"', '"Value" "2k2"'))
    assert [(p.x, p.y, p.sheet) for p in one.places] == [(60.96, 50.8, 1)]


def test_a_part_that_was_never_on_the_board_is_shown_where_it_was_on_the_sheet(compare):
    one, = compare(SYMBOL, FOOTPRINT, before=[FOOTPRINT])
    assert one.kind == "removed" and [(p.x, p.y, p.sheet) for p in one.places] == [(60.96, 50.8, 1)]


@pytest.mark.parametrize("edits, before, line", [
    ([(PCB, "(at 112 104)", "(at 112 105)")], [], "moved by 1 mm"),
    ([FOOTPRINT], [], "not on the board any more"), ([], [FOOTPRINT], "on the board now")])
def test_a_change_on_the_board_says_nothing_about_the_sheet_of_the_part(compare, edits, before, line):
    some = compare(*edits, (LIGHT, FITTED, "(exclude_from_sim no)", "(exclude_from_sim yes)"), before=before)
    assert [(c.title, c.lines) for c in some if c.group in (PARTS, PLACEMENT, FILES)] == [
        (R1, [line]), (f"File {LIGHT}", ["not the same as then, but nothing that is compared here has changed"])]


def test_other_ends_of_the_lines_are_no_change(compare, tmp_path):
    for file in (PCB, ROOT, LIGHT, PRO):
        f = tmp_path / "tiny" / file
        f.write_bytes(f.read_bytes().replace(b"\n", b"\r\n"))
    assert compare() == []


@pytest.mark.parametrize("sizes", ["[1, 3]", "[1, 2, 3]", "null"])
def test_a_project_file_in_which_no_change_was_found_is_named(compare, sizes):
    def drawing(sizes):
        return PRO, '"erc": {', f'"schematic": {{"drawing": {{"sizes": {sizes}}}}}, "erc": {{'
    row = FILES, f"File {PRO}", ["not the same as then, but nothing that is compared here has changed"]
    assert rows(compare(drawing(sizes), before=[drawing("[1, 2]")])) == [row]
    assert row in rows(compare((ROOT, without("(sheet\n"))))           # it does not name a sheet that lies in another


@pytest.mark.parametrize("old, new", [
    ('"classes": [', '"classes": 7, "was": ['), ('"erc": {', '"erc": {"erc_exclusions": 7,'),
    ('"min_track_width": 0.2', f'"min_track_width": {10 ** 400}')])
def test_a_project_file_with_a_value_of_another_kind_is_compared(compare, old, new):
    assert all(c.group in (RULES, FILES) for c in compare((PRO, old, new)))         # no traceback


def test_what_a_newer_kicad_adds_to_the_project_file_is_no_change(compare):
    """Nor is the state of its windows, which it writes there too."""
    assert compare((PRO, '"rules": {', '"defaults": {"zones": {"min_thickness": 0.25}}, "rules": {"min_groove": 0.1,'),
                   (PRO, '"name": "Default"', '"name": "Default", "tuning_profile": "", "min_skew": 0.1'),
                   (PRO, '"classes": [', '"net_colors": null, "classes": ['),
                   (PRO, '"design_settings": {', '"layer_presets": ["mine"], "design_settings": {'),
                   (PRO, lambda text: text.replace('"version": 4', '"version": 5')),
                   before=[(PRO, '"classes": [', '"net_colors": {}, "classes": ['),
                           (PRO, '"design_settings": {', '"layer_presets": [], "design_settings": {')]) == []


def test_what_a_newer_kicad_writes_in_another_way_is_no_change(compare):
    """A hidden text of a footprint has become a field, there are notes about the libraries, settings of zones that mean
    nothing are left out, what is not set is written down, the lines of a bold text have another width, the length in a
    dimension has a point now, because this computer writes numbers so, and an area without a line says 0."""
    def drawn(length, width):
        return PCB, "(gr_text", (
            f'(gr_text "{length}" (at 101 99) (layer "F.Fab")) (gr_poly (pts (xy 101 99) (xy 102 99) (xy 102 98)) '
            f'(stroke (width {width})) (fill yes) (layer "F.Fab")) (gr_text')
    assert [c.group for c in compare(
        (PCB, "(path ", '(property "Field4" "R1" (at 0 0 0) (layer "F.Fab") (hide yes))\n\t\t'
                        '(property "ki_keywords" "res") (property "KiLib_Generator" "r.py") (path '),
        (PCB, "(attr smd)", "(attr smd) (solder_mask_margin 0) (zone_connect none)"),
        (PCB, "(drill 0.4)", "(drill 0.4) (remove_unused_layers yes) (keep_end_layers yes)"),
        (PCB, "(gr_text", "(thickness 0.15)", "(thickness 0.188) (bold yes)"), drawn("10.5 mm", 0),
        before=[(PCB, "(fill yes", "(fill yes (island_area_min 10)"),
                (PCB, "(drill 0.4)", "(drill 0.4) (remove_unused_layers) (keep_end_layers)"),
                (PCB, "(gr_text", "(thickness 0.15)", "(thickness 0.3) (bold yes)"),
                drawn("10,5 mm", -0.000001)])] == [FILES]


def test_copper_that_was_drawn_again_in_the_same_place_is_no_change(compare):
    drawn = [(PCB, "(start 112.825 104) (end 116.175 104)", "(start 116.175 104) (end 112.825 104)"),
             (PCB, "401d45be", "501d45be"), (PCB, "(xy 121.442539 98.520185)", "(xy 121.4 98.6)"),      # poured again
             (PCB, "(end 105.27 104) (width", "(end 105.271 103.999) (width")]                          # and rounded
    assert [c.group for c in compare(*drawn)] == [FILES]


def test_what_was_drawn_again_in_the_same_place_is_told_by_what_is_different(compare):
    some = compare((PCB, "401d45be", "501d45be"), (PCB, "(width 0.25)", "(width 0.3)"),
                   (PCB, "d4f407ef", "e4f407ef"), (PCB, "(drill 0.4)", "(drill 0.4) (filling yes)"),
                   (PCB, "50da6233", "60da6233"), (PCB, '"Tiny A"', '"Tiny B"'))
    assert rows(some) == [(COPPER, "Vias", ["1 via: filled: no to yes"]),
                          (COPPER, "LED_A", ["1 track: width: 0.25 to 0.3"]),
                          (BOARD, "Text “Tiny B”", ["it was “Tiny A”", "on F.Silkscreen"])]
    assert [(p.x, p.y) for p in some[0].places] == [(117.825, 106.27)]


# ---------------------------------------------------------------- sheets
def test_a_sheet_with_another_name_is_one_row(compare):
    names = [(ROOT, '"Sheetname" "Light"', '"Sheetname" "Lamp"'), (PCB, lambda text: text.replace("/Light/", "/Lamp/"))]
    some = compare(*names)
    assert rows(some) == [(SCHEMATIC, "Sheet Lamp", ["it was called Light"])] and some[0].places[0].sheet == 1


def test_a_sheet_whose_file_has_another_name(compare, tiny, tmp_path):
    """The board names it too, if there is one."""
    compare()
    (tiny / LIGHT).rename(tiny / "lamp.kicad_sch")
    row = SCHEMATIC, "Sheet Light", ["file: light.kicad_sch to lamp.kicad_sch"]
    assert rows(compare(*((file, lambda text: text.replace(LIGHT, "lamp.kicad_sch")) for file in (ROOT, PCB)))) == [row]
    for folder in tiny, tmp_path / "old":
        (folder / PCB).unlink()
    assert rows(compare()) == [row]


@pytest.mark.parametrize("file, old, new", [(ROOT, "df7e4963", "ef7e4963"), (ROOT, "3ca7bb88", "4ca7bb88")])
def test_a_sheet_that_was_drawn_again_is_the_same_sheet(compare, file, old, new):
    """Its box, or the root sheet, has another id. So have the paths of all that is on it."""
    ids = [(f, lambda text: text.replace(old, new)) for f in (ROOT, LIGHT, PCB)]
    assert [c.group for c in compare(*ids)] == [FILES]


@pytest.mark.parametrize("kind, parts", [("added", "in the schematic now"),
                                         ("removed", "not in the schematic any more")])
def test_a_sheet_that_is_new_or_gone_is_told_with_its_parts(compare, kind, parts):
    bare = ROOT, without("(sheet\n")
    some = compare(bare) if kind == "removed" else compare(before=[bare])
    assert sorted((c.kind, c.group, c.title, c.lines) for c in some) == sorted([
        ("changed", PARTS, "D1, R1", [parts]), (kind, SCHEMATIC, "Sheet Light", []),
        ("changed", SCHEMATIC, "Sheet tiny", [f"1 label {kind}", f"1 sheet box {kind}"])])


def test_a_sheet_that_took_the_place_of_another(compare, tiny):
    """Its box is as big as the other one and in the same place, so nothing is drawn differently on the sheet above."""
    shutil.copy(tiny / LIGHT, tiny / "lamp.kicad_sch")
    some = compare((ROOT, lambda text: text.replace("df7e4963", "ef7e4963").replace('"Light"', '"Lamp"')
                                           .replace(LIGHT, "lamp.kicad_sch")))
    assert [(c.group, c.kind, c.title) for c in some] == [
        (CONNECTIONS, "changed", "Net /Lamp/LED_A, in the schematic"),
        (SCHEMATIC, "removed", "Sheet Light"), (SCHEMATIC, "added", "Sheet Lamp")]


def test_a_schematic_with_another_name(tiny, tmp_path):
    """Here it has no project file that would name it."""
    old = read(shutil.copytree(tiny, tmp_path / "old"))
    (tiny / PRO).unlink()
    new = review.make(project.find((tiny / ROOT).rename(tiny / "tony.kicad_sch")), check=False)
    assert [(c.title, c.lines) for c in diff.compare(old, new) if c.group == SCHEMATIC] == [
        ("Sheet tony", ["it was called tiny", "file: tiny.kicad_sch to tony.kicad_sch"])]


MAIN, LAMP, FOUND = (ROOT, "tiny"), ("lamp.kicad_sch", "Lamp"), "but nothing that is compared here has changed"


@pytest.mark.parametrize("then, now, row", [
    ([MAIN], [MAIN, LAMP], ("added", "Sheet Lamp", [])), ([MAIN, LAMP], [MAIN], ("removed", "Sheet Lamp", [])),
    ([MAIN, LAMP], [MAIN, (LAMP[0], "Power")], ("changed", "Sheet Power", ["it was called Lamp"])),
    ([MAIN, LAMP], [(ROOT, "Main"), LAMP], ("changed", "Sheet Main", ["it was called tiny"])),
    ([MAIN, LAMP], [LAMP, MAIN], ("changed", f"File {PRO}", [f"not the same as then, {FOUND}"]))])
def test_sheets_at_the_top(compare, then, now, row):
    """KiCad 10 can have several. The project file names them, and then the nets have these names too."""
    def version(tops):
        some = json.dumps([{"filename": file, "name": name} for file, name in tops])
        path = f"/{dict(tops)[ROOT]}/" if len(tops) > 1 else "/"
        return [(PRO, '"erc": {', f'"schematic": {{"top_level_sheets": {some}}}, "erc": {{'),
                (LAMP[0], lambda _: '(kicad_sch (version 20260101) (uuid "lamp") (paper "A4"))'),
                (PCB, lambda text: re.sub(r'(\(net \d+ ")/', rf"\g<1>{path}", text))]
    assert [(c.kind, c.title, c.lines) for c in compare(*version(now), before=version(then))] == [row]


def test_places_on_a_sheet_that_has_another_number_now(compare, tiny):
    """The first of two sheets was taken out, so the second one is number 1 now. What was on the first has no place."""
    (tiny / PCB).unlink()
    some = compare((ROOT, lambda text: text.replace("df7e4963", "ef7e4963").replace('"Light"', '"B"')), SYMBOL,
                   (LIGHT, '"green"', '"red"'), before=[twice("A", "B")])
    assert [(c.title, c.kind, [(p.x, p.sheet) for p in c.places]) for c in some if c.group == PARTS] == [
        ("D1 green", "removed", []), ("R1 1k", "removed", []), ("R1 1k", "removed", [(60.96, 1)]),
        ("D1 red", "changed", [(86.36, 1)])]


def test_parts_without_ids_are_matched_by_their_references(compare):
    bare = LIGHT, lambda text: re.sub(r'\n\t\t\(uuid "[^"]+"\)', "", text)
    gone = LIGHT, without('(symbol\n\t\t(lib_id "Tiny:LED")')
    assert rows(compare(gone, bare, before=[bare]))[0] == (PARTS, "D1 green", ["not in the schematic any more"])


def test_what_could_not_be_read_then_is_a_note(tmp_path, tiny):
    old = shutil.copytree(tiny, tmp_path / "old")
    edit(old, (PCB, "(gr_text", "(strange) (gr_text"))
    assert [(c.group, c.kind, c.title) for c in diff.compare(read(old), read(tiny))] == [
        ("", "note", 'In the old version: Unknown items "strange" are left out (1).'),
        (FILES, "changed", f"File {PCB}")]


@pytest.mark.parametrize("board", [True, False])
def test_a_sheet_whose_file_was_missing_then_is_not_told_as_new_nor_as_gone_if_it_is_missing_now(tmp_path, tiny, board):
    if not board:
        (tiny / PCB).unlink()
    other = shutil.copytree(tiny, tmp_path / "other")
    (other / LIGHT).unlink()
    there, back = diff.compare(read(other), read(tiny)), diff.compare(read(tiny), read(other))
    assert {c.kind for c in there + back} == {"note"}
    assert there[0].title.startswith("In the old version: ") and LIGHT in there[0].title
    assert there[1:] == back and "is not compared" in back[0].title


def test_what_was_drawn_differently_on_a_sheet(compare):
    some = compare((LIGHT, "(wire ", '(no_connect (at 20 20) (uuid "nc"))\n\t(wire '),
                   (LIGHT, lambda text: text.replace("(xy 99.06 60.96)", "(xy 99.06 59.69)")),
                   (LIGHT, "(at 86.36 50.8 0)", "(at 86.36 50.8 90)"),
                   (LIGHT, "(at 60.96 50.8 0)", "(at 60.96 50.8 90)"),
                   (LIGHT, "(at 99.06 60.96 0)", "(at 99.06 59.69 0)"))
    assert some[-1].title == "Sheet Light" and {p.sheet for p in some[-1].places} == {1}
    assert some[-1].lines == ["1 wire moved", "1 no-connect mark added", "2 symbols moved", "1 power symbol moved"]
    assert (20, 20) in [(p.x, p.y) for p in some[-1].places]


@pytest.mark.parametrize("changed, other, title, line", [
    ((LIGHT, "(wire ", "(no_connect (at 20 20)) (wire "), ROOT, "Sheet Light", "1 no-connect mark added"),
    ((ROOT, '(page "1")', '(page "3")'), LIGHT, "Sheet tiny", "page: 1 to 3")])
def test_a_change_on_one_sheet_says_nothing_about_the_file_of_another(compare, changed, other, title, line):
    some = compare(changed, (other, "(exclude_from_sim no)", "(exclude_from_sim yes)"))
    assert [(c.group, c.title) for c in some] == [(SCHEMATIC, title), (FILES, f"File {other}")]
    assert some[0].lines == [line]


# ---------------------------------------------------------------- rules
def test_a_net_that_went_to_another_net_class(compare):
    """A pin without a net went there too, but that says nothing."""
    loose = LIGHT, "(xy 91.44 50.8)", "(xy 95 50.8)"
    some = compare(loose, (PRO, '"classes": [', '"netclass_patterns": [{"netclass": "Power", "pattern": "/VIN"}, '
                                '{"netclass": "Power", "pattern": "unconnected*"}], "classes": ['
                                '{"name": "Power", "clearance": 0.3, "priority": 1}, {"name": "Signal"},'),
                   before=[loose])
    assert [(c.group, c.kind, c.title, c.lines) for c in some] == [
        (RULES, "added", "Net class Power", ["clearance: 0.3"]), (RULES, "added", "Net class Signal", []),
        (RULES, "changed", "Net VIN", ["net class: Default to Power,Default"])]             # as KiCad says it


def test_custom_rules_are_told_one_by_one(compare, tiny):
    gap = '(version 1)\n# (rule old)\n(rule "Gap, wide" (constraint clearance (min {})) (condition "A.X == \'Via\'"))\n'
    gap += "(rule same (severity error))\n"
    first = gap.format("0.2mm") + "(rule b)"
    second = gap.format("0.3mm") + "(rule c (layer outer) (constraint hole_size (min 0.4mm)))"
    title = f"Custom rules ({DRU})"
    assert rows(compare((DRU, lambda text: second), before=[(DRU, lambda text: first)])) == [(RULES, title, [
        "“Gap, wide”: constraint clearance: min 0.2mm to min 0.3mm",
        "“c” is new: layer: outer; constraint hole_size: min 0.4mm"])]
    (tiny / DRU).unlink()
    assert [(c.kind, c.title, c.lines) for c in compare()] == [
        ("removed", title, ["“Gap, wide” is gone", "“same” is gone"])]


def test_custom_rules_that_cannot_be_read_are_not_taken_for_none(compare):
    good, damaged, title = "(rule a (severity error))", "(rule b (severity", f"Custom rules ({DRU})"
    assert rows(compare((DRU, lambda _: "(rule) (rule a b)"))) == [(RULES, title, [])]
    for then, now, when in (good, damaged, "now"), (damaged, good, "as they were then"):
        assert rows(compare((DRU, lambda _: now), before=[(DRU, lambda _: then)])) == [
            (RULES, title, [f"cannot be read {when}, so they are not compared"])]
    assert not compare((DRU, lambda _: damaged), before=[(DRU, lambda _: damaged)])


@pytest.mark.parametrize("odd", ['{"board": [], "net_settings": {"classes": ["x", null]}, "erc": 3}', "{}"])
def test_settings_of_another_form_are_no_reason_to_stop(compare, odd):
    assert compare((PRO, lambda text: odd))[0].title == "Net class Default"


def test_a_project_file_that_was_missing_then(compare, tiny, tmp_path):
    old = shutil.copytree(tiny, tmp_path / "old")
    (old / PRO).unlink()
    assert [(c.group, c.kind, c.title) for c in compare()] == [
        (RULES, "added", "The project file, which holds the rules"), (RULES, "added", "Net class Default")]


# ---------------------------------------------------------------- design variants
CHEAP = '(variant (name "Cheap") (field (name "Value") (value "22k")))'             # R1 has another value in it
SHEET = LIGHT, '(reference "R1")', "(unit 1)", f"(unit 1) {CHEAP}"
BOTH = [SHEET, (PCB, '"Tiny:R_0603"', "(attr smd)", f"(attr smd) {CHEAP}")]         # as KiCad 10 and newer write it


def test_the_same_variant_is_compared_in_both_versions(compare):
    assert compare(SHEET, before=[SHEET], variant="Cheap") == []
    assert rows(compare((LIGHT, '"22k"', '"33k"'), variant="Cheap")) == [
        (PARTS, "R1 33k, in the schematic", ["value: 22k to 33k"])]
    assert rows(compare()) == [(PARTS, "R1 1k, in the schematic", ["in the variant Cheap: value: 22k to 33k"])]


def test_a_variant_that_changed_in_the_schematic_and_on_the_board_is_told_once(compare):
    assert rows(compare(*BOTH, (LIGHT, '"22k"', '"33k"'), (PCB, '"22k"', '"33k"'), before=BOTH, variant="Cheap")) == [
        (PARTS, "R1 33k", ["value: 22k to 33k"])]
    assert rows(compare()) == [(PARTS, "R1 1k", ["in the variant Cheap: value: 22k to 33k"])]


def test_what_changed_beside_the_variant_that_is_reviewed_is_told_once(compare):
    assert rows(compare(*BOTH, (LIGHT, '"1k"', '"2k"'), (PCB, '"1k"', '"2k"'), before=BOTH, variant="Cheap")) == [
        (PARTS, "R1 22k", ["without a variant: value: 1k to 2k"])]


@pytest.mark.parametrize("what, line", [
    ("(dnp yes)", "fitted: yes to no"), ("(exclude_from_bom yes)", "in the parts list: yes to no"),
    ("(exclude_from_pos_files yes)", "in the placement file: yes to no"),
    ('(field (name "MPN") (value "X"))', "MPN: RC0603FR-071KL to X")])
def test_a_variant_that_changed_only_on_the_board(compare, what, line):
    some = compare(*BOTH, (PCB, CHEAP, CHEAP.replace("(field", f"{what} (field", 1)), before=BOTH)
    assert rows(some) == [(PARTS, "R1 1k, on the board", [f"in the variant Cheap: {line}"])]


def test_a_variant_that_is_new_is_compared_with_the_default_of_then(tiny, tmp_path):
    shutil.copytree(tiny, tmp_path / "old")
    edit(tiny, (*SHEET[:3], '(unit 1) (variant (name "Cheap") (dnp yes))'))
    old = diff.version(project.find(tiny), str(tmp_path / "old"), tmp_path, variant="Cheap")
    some = diff.compare(old.review, read(tiny, "Cheap"))
    assert [c.kind for c in some] == ["note", "changed"]
    assert some[0].title.startswith("There was no variant Cheap then.")
    assert rows(some)[1] == (PARTS, "R1 1k, in the schematic", ["fitted: yes to no"])


# ---------------------------------------------------------------- a board or a schematic that is not there
IN_LIGHT = "pin", [*swapped(LIGHT, '(symbol "R_1_1"', '(number "1"', '(number "2"'), (LIGHT, '"1k"', '"2k2"')]
ON_PCB = "pad", [*swapped(PCB, '"R1"', '(net 2 "/VIN")', '(net 3 "/Light/LED_A")'), (PCB, '"1k"', '"2k2"')]


@pytest.mark.parametrize("edits, before, how, lines", [
    ([FOOTPRINT], [FOOTPRINT], IN_LIGHT, []), ([], [FOOTPRINT], IN_LIGHT, ["on the board now"]),
    ([FOOTPRINT], [], IN_LIGHT, ["not on the board any more"]),
    ([SYMBOL], [SYMBOL], ON_PCB, []), ([], [SYMBOL], ON_PCB, ["in the schematic now"]),
    ([SYMBOL], [], ON_PCB, ["not in the schematic any more"])])
def test_what_changed_at_a_part_needs_no_word_about_where_if_it_is_or_was_on_one_side_only(
        compare, edits, before, how, lines):
    word, changes = how
    some = [c for c in compare(*changes, *edits, before=before) if c.group in (CONNECTIONS, PARTS)]
    assert [sorted(c.lines) for c in some] == [[f"{word} 1: VIN to LED_A", f"{word} 2: LED_A to VIN"],
                                               sorted(["value: 1k to 2k2", *lines])]
    assert not any(c.where for c in some)
    if [FOOTPRINT] == edits == before:
        assert {(p.x, p.y, p.sheet) for c in some for p in c.places} == {(60.96, 50.8, 1)}


def test_a_design_that_is_only_a_board_or_only_a_schematic_needs_no_word_about_where(tiny, tmp_path):
    board, sheets = tiny, shutil.copytree(tiny, tmp_path / "sheets")
    (board / ROOT).unlink()
    (sheets / PCB).unlink()
    edit(board, (PCB, '"D1"', '(net 1 "GND")', '(net 9 "unconnected-(D1-K-Pad1)")'))
    old = [read(shutil.copytree(some, tmp_path / f"old {some.name}")) for some in (board, sheets)]
    edit(board, (PCB, '"Reference" "R1"', '"Reference" "R20"'), (PCB, without('(footprint "Tiny:LED')))
    edit(sheets, (LIGHT, '"Value" "1k"', '"Value" "2k2"'))
    assert rows(diff.compare(old[0], read(board))) == [(PARTS, "D1 green", ["between no net and LED_A"]),
                                                       (PARTS, "R20 1k", ["reference: R1 to R20"])]
    assert rows(diff.compare(old[1], read(sheets))) == [(PARTS, "R1 2k2", ["value: 1k to 2k2"])]


@pytest.mark.parametrize("gone, title", [(PCB, "The board"), (ROOT, "The schematic")])
def test_a_version_without_a_board_or_without_a_schematic(tiny, tmp_path, gone, title):
    old = shutil.copytree(tiny, tmp_path / "old")
    (old / gone).unlink()
    there, back = diff.compare(read(old), read(tiny)), diff.compare(read(tiny), read(old))
    assert [(c.kind, c.title) for c in there] == [("added", title)]
    assert [(c.kind, c.title) for c in back] == [("removed", title)]
    assert diff.compare(read(old), read(old)) == []


def test_a_part_that_went_together_with_the_board_is_shown_on_its_sheet(tiny, tmp_path):
    old = read(shutil.copytree(tiny, tmp_path / "old"))
    (tiny / PCB).unlink()
    edit(tiny, SYMBOL)
    assert [(c.title, c.places[0].sheet, c.files) for c in diff.compare(old, read(tiny)) if c.group == PARTS] == [
        (R1, 1, {LIGHT})]


# ---------------------------------------------------------------- the other version
def git(folder, *args):
    run = subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t", "-c",
                          "commit.gpgsign=false", *args], capture_output=True, text=True, encoding="utf-8")
    assert run.returncode == 0, run.stderr
    return run.stdout.strip()


def commit(folder, name):
    git(folder, "add", ".")
    git(folder, "commit", "-qm", name)
    git(folder, "tag", name)


@pytest.fixture
def repository(tiny, tmp_path):
    """The small project in the folder hw/tag of a repository, with a sheet in another folder. In the version "one" R1
    has 1k, in "two" 2k2, and "empty" is older than the project."""
    top = tmp_path / "repo"
    folder = top / "hw" / "tag"
    (top / "shared").mkdir(parents=True)
    (top / "shared" / "readme.md").write_text("nothing yet", encoding="utf-8")
    git(tmp_path, "init", "-q", str(top))
    commit(top, "empty")
    edit(tiny, (ROOT, '"light.kicad_sch"', '"../../shared/Größe [1].kicad_sch"'))
    shutil.copytree(tiny, folder)
    (folder / LIGHT).rename(top / "shared" / "Größe [1].kicad_sch")
    (folder / "other.kicad_pcb").write_text("another board", encoding="utf-8")
    commit(top, "one")
    edit(folder, ("../../shared/Größe [1].kicad_sch", '"Value" "1k"', '"Value" "2k2"'))
    commit(top, "two")
    return folder


def since(folder, name, to):
    to.mkdir(exist_ok=True)
    return diff.version(project.find(folder / PRO), name, to)


def test_a_revision_brings_its_files_from_every_folder(repository, tmp_path):
    old = since(repository, "one", tmp_path / "old")
    day, number = git(repository, "show", "-s", "--format=%cs", "one"), git(repository, "rev-parse", "one")
    assert (old.name, old.day, old.commit) == ("one", day, number)
    assert old.title == f"one (commit {number[:7]} of {day})"
    assert since(repository, number[:9], tmp_path / "again").title == f"commit {number[:7]} of {day}"
    assert rows(diff.compare(old.review, read(repository / PRO))) == [
        (PARTS, "R1 2k2, in the schematic", ["value: 1k to 2k2"])]
    got = [f.name for f in (tmp_path / "old").rglob("*") if f.is_file()]
    assert sorted(got) == sorted([PCB, PRO, ROOT, "Größe [1].kicad_sch"])


def test_the_same_revision_has_no_changes_whatever_git_does_with_the_files(repository, tmp_path):
    """Lines end with CR LF in a checkout here, and `git archive` would leave the sheets out. What somebody has staged
    stays staged."""
    top = tmp_path / "repo"
    (top / ".gitattributes").write_text("*.kicad_sch export-ignore", encoding="utf-8")
    commit(top, "three")
    for file in top.rglob("*.kicad_*"):
        file.write_bytes(file.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    (top / "shared" / "readme.md").write_text("staged", encoding="utf-8")
    git(top, "add", "shared/readme.md")
    now = read(repository / PRO)
    assert diff.compare(since(repository, "three", tmp_path / "old").review, now) == [] and now.git["dirty"] is False
    assert b"\r\n" in (repository / PCB).read_bytes() and b"\r\n" not in (tmp_path / "old" / "hw" / "tag" / PCB).read_bytes()
    assert git(top, "diff", "--cached", "--name-only") == "shared/readme.md"


def test_a_sheet_of_a_revision_can_be_a_link(repository, tmp_path):
    link(repository / "link.kicad_sch", "../../shared/Größe [1].kicad_sch")
    link(repository / "out.kicad_sch", tmp_path / "outside")
    edit(repository, (ROOT, '"../../shared/Größe [1].kicad_sch"', '"link.kicad_sch"'))
    commit(repository, "linked")
    assert diff.compare(since(repository, "linked", tmp_path / "old").review, read(repository / PRO)) == []
    assert not [f for f in (tmp_path / "old").rglob("*") if f.is_symlink() or f.name == "out.kicad_sch"]


def test_a_name_in_a_revision_leads_to_no_other_folder(tmp_path, monkeypatch):
    """Git refuses such a name itself, but not one with the "\\" of Windows."""
    monkeypatch.setattr(diff, "_git", lambda *_: "../x.kicad_sch\0sub/x.kicad_sch")
    monkeypatch.setattr(project, "committed", lambda folder, commit, names: [(name, b"x") for name in names])
    diff._fetch(None, "", "", tmp_path / "old")
    assert [f.relative_to(tmp_path).as_posix() for f in tmp_path.rglob("*.kicad_sch")] == ["old/sub/x.kicad_sch"]


def test_a_revision_is_found_inside_a_hook_too(repository, tmp_path, monkeypatch):
    """In a submodule or a second working tree git tells its hooks where the repository is."""
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "repo" / ".git"))
    assert since(repository, "one", tmp_path / "old").commit


def test_a_repository_that_lies_elsewhere(repository, tmp_path, monkeypatch):
    """Who works so tells git both places."""
    top = tmp_path / "repo"
    monkeypatch.setenv("GIT_DIR", str((top / ".git").rename(tmp_path / "elsewhere")))
    monkeypatch.setenv("GIT_WORK_TREE", str(top))
    assert since(repository, "one", tmp_path / "old").commit


def test_another_folder_is_a_version_too(repository, tiny, tmp_path):
    old = since(repository, str(tiny / PCB), tmp_path / "old")
    assert old.title == "tiny" and old.review.project.folder == tiny and not list((tmp_path / "old").iterdir())
    (tiny / "tiny.review.toml").write_text("format = [", encoding="utf-8")            # what was noted then is not looked at
    assert since(repository, str(tiny / PCB), tmp_path / "old").review.notes is None


def test_a_revision_can_have_the_name_of_a_folder(repository, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "one").mkdir()
    (tmp_path / "three").mkdir()
    assert since(repository, "one", tmp_path / "old").commit
    with pytest.raises(ReviewError, match="^--since three: there is no KiCad project in three$"):
        since(repository, "three", tmp_path / "old")


@pytest.mark.parametrize("name, words", [
    ("three", "there is no folder and no git revision of this name$"), ("--output=x", "no git revision"),
    ("one:hw", "no git revision"), ("~nobody-here", "no git revision"), ("x" * 300, "no git revision"),
    ("", "this names no version"), (" ", "this names no version"),
    ("empty", "there was no board and no schematic called tiny in this folder then")])
def test_a_version_that_is_not_there(repository, tmp_path, name, words):
    with pytest.raises(ReviewError, match="^--since " + re.escape(name or "''") + ": .*" + words):
        since(repository, name, tmp_path / "old")


def test_a_mistake_in_the_old_version_is_said_of_the_old_version(repository, tmp_path):
    edit(repository, (PCB, lambda text: "<<<<<<< ours"))
    commit(repository, "conflict")
    with pytest.raises(ReviewError, match=f"^--since conflict: {PCB}"):
        since(repository, "conflict", tmp_path / "old")


def test_what_git_says_is_passed_on(tiny, repository, tmp_path):
    with pytest.raises(ReviewError, match="no git revision of this name. Git says: not a git repository"):
        since(tiny, "HEAD", tmp_path / "old")
    git(tmp_path, "clone", "-q", "--depth", "1", (tmp_path / "repo").as_uri(), str(tmp_path / "shallow"))
    with pytest.raises(ReviewError, match="holds only the newest commits.*--unshallow.*fetch-depth: 0"):
        since(tmp_path / "shallow" / "hw" / "tag", "one", tmp_path / "old")


def test_a_clone_without_the_files_of_older_versions(repository, tmp_path):
    git(repository, "config", "uploadpack.allowFilter", "true")
    git(tmp_path, "clone", "-q", "--filter=blob:none", (tmp_path / "repo").as_uri(), str(tmp_path / "partial"))
    with pytest.raises(ReviewError, match="^--since one: the files of that version are not in this clone"):
        since(tmp_path / "partial" / "hw" / "tag", "one", tmp_path / "old")
