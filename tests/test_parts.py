"""The parts of a design: which footprint and which symbols belong together, on small projects made by hand."""
import pytest
from test_nets import netlist
from test_sheets import LIBS, MARKS, R, box, field, ident, label, lib, pin, power, read, symbol

from kicad_review import model, nets, parts

assert read                                             # a fixture


def path(boxes, name):
    """The path of a symbol as a footprint keeps it. boxes: as in test_sheets.way(), "" for the root sheet."""
    return "/" + "/".join(ident(part) for part in (*boxes.split("/"), name) if part)


def footprint(ref, where="", *pads, **more):
    """where: the path to its symbol. pads: (number, net)."""
    return model.Footprint(ref, path=where, pads=[model.Pad(number, net) for number, net in pads], **more)


@pytest.fixture
def join(read):
    """join([footprint(...), ...], symbol(...), ...) gives the parts of a board and of a schematic with these items."""
    def make(footprints, *items, netlist=None, **how):
        plan = read(*items, **how)
        assert plan.notes == []
        nets.connect(plan, netlist)
        return parts.join(model.Board(None, footprints=footprints), plan, netlist)
    return make


def pairs(some):
    """[(reference, number of its footprint, how many symbols it has)]"""
    return [(p.ref, p.footprint, len(p.symbols)) for p in some]


# ---------------------------------------------------------------- what belongs together
def test_a_footprint_finds_its_symbol_by_the_path_although_the_references_differ(join):
    some = join([footprint("R2", path("", "R1.1")), footprint("R1", path("", "R2.1"))],
                symbol("R1", 20, 20), symbol("R2", 50, 20))
    assert pairs(some) == [("R1", 0, 1), ("R2", 1, 1)]


def test_a_symbol_on_a_sheet_that_is_used_twice_has_a_footprint_for_each_place(join):
    some = join([footprint("R11", path("CH2", "R1.1")), footprint("R1", path("CH1", "R1.1"))],
                box("CH1", "ch", page="2"), box("CH2", "ch", 150, page="3"),
                below={"ch": [symbol("R1", 50, 50, on={"CH1": "R1", "CH2": "R11"})]})
    assert [(p.ref, p.footprint, p.symbols) for p in some] == [("R1", 1, [(1, 0)]), ("R11", 0, [(2, 0)])]


def test_the_path_leaves_out_the_sheet_at_the_top_whichever_it_is(join):
    tops = [{"filename": f"{file}.kicad_sch", "uuid": ident(id), "name": file} for file, id in (("top", "root"),
                                                                                                ("second", "two"))]
    some = join([footprint("R7", path("", "R2.1")), footprint("R8", path("A", "R3.1"))], symbol("R1", 50, 50),
                settings={"schematic": {"top_level_sheets": tops}},
                below={"second": [symbol("R2", 50, 50, on={"/two": "R2"}), box("A", "a", on=["/two"])],
                       "a": [symbol("R3", 50, 50, on={"/two/A": "R3"})]})
    assert pairs(some) == [("R1", -1, 1), ("R2", 0, 1), ("R3", 1, 1)]


def test_without_a_path_the_reference_decides(join):
    some = join([footprint("R1"), footprint("R2", "/gone")], symbol("R1", 20, 20), symbol("R2", 50, 20))
    assert pairs(some) == [("R1", 0, 1), ("R2", 1, 1)]


@pytest.mark.parametrize("footprints, symbols, expected", [
    (["R1", "R1"], ["R1"], [("R1", -1, 1), ("R1", 0, 0), ("R1", 1, 0)]),
    (["R1"], ["R1", "R1"], [("R1", -1, 1), ("R1", -1, 1), ("R1", 0, 0)])])
def test_a_reference_that_is_there_twice_joins_nothing(join, footprints, symbols, expected):
    some = join([footprint(ref) for ref in footprints],
                *(symbol(ref, 20 + 20 * i, 20, id=str(i)) for i, ref in enumerate(symbols)))
    assert sorted(pairs(some)) == expected


def test_footprints_that_share_a_reference_stay_parts_of_their_own(join):
    some = join([footprint("STITCH1", value="Via") for _ in range(130)], symbol("R1", 20, 20))
    assert pairs(some)[0] == ("R1", -1, 1)
    assert sorted(p.footprint for p in some[1:]) == list(range(130)) and {p.ref for p in some[1:]} == {"STITCH1"}


@pytest.mark.parametrize("refs", [["R1_copy", "R1"], ["R1", "R1_copy"]])
def test_of_a_footprint_and_its_copy_the_one_with_the_right_reference_is_meant(join, refs):
    some = join([footprint(ref, path("", "R1.1")) for ref in refs], symbol("R1", 20, 20))
    assert pairs(some) == [("R1", refs.index("R1"), 1), ("R1_copy", refs.index("R1_copy"), 0)]


def test_a_symbol_that_has_its_footprint_gets_no_other_one_with_its_reference(join):
    some = join([footprint("R9", path("", "R1.1")), footprint("R1")], symbol("R1", 20, 20))
    assert pairs(some) == [("R1", 0, 1), ("R1", 1, 0)]


def test_the_units_of_a_part_are_one_part_and_a_second_part_of_that_name_is_another(join):
    some = join([footprint("U1", path("", "U1.2"))], symbol("U1", 90, 20, "AMP", unit=2), symbol("U1", 20, 20, "AMP"),
                symbol("U1", 160, 20, "AMP", unit=3), symbol("U1", 20, 90, "AMP", id="again"),
                symbol("U?", 90, 90, "AMP"), symbol("U?", 160, 90, "AMP", unit=2))
    assert [(p.ref, p.footprint, p.symbols) for p in some if p.ref == "U1"] == [
        ("U1", 0, [(0, 0), (0, 1), (0, 2)]), ("U1", -1, [(0, 3)])]
    assert pairs(some)[2:] == [("U?", -1, 1)] * 2       # which of them belong together is not known yet


def test_the_units_of_a_part_can_be_on_different_sheets(join):
    some = join([footprint("U1", path("A", "U1.2"))], symbol("U1", 20, 20, "AMP"), box("A", "a"),
                below={"a": [symbol("U1", 50, 50, "AMP", unit=2, on={"A": "U1"})]})
    assert [(p.ref, p.footprint, p.symbols) for p in some] == [("U1", 0, [(0, 0), (1, 0)])]


def test_power_symbols_and_logos_are_no_parts(join):
    logo = lib("LOGO", ref="#G")
    some = join([], symbol("#PWR1", 20, 20, "VCC"), symbol("#G1", 50, 20, "LOGO"), libs=[power("VCC"), logo])
    assert some == []


@pytest.mark.parametrize("kicad, expected", [(9, []), (10, [("TP1", -1, 1)]), (11, [("TP1", -1, 1)])])
def test_a_power_symbol_with_the_reference_of_a_part_is_one_since_kicad_10(join, kicad, expected):
    assert pairs(join([], symbol("TP1", 20, 20, "VCC"), kicad=kicad)) == expected


def test_either_side_can_be_missing(read):
    plan = read(symbol("R2", 20, 20), symbol("R10", 50, 20))
    board = model.Board(None, footprints=[footprint("C10"), footprint("C2")])
    assert pairs(parts.join(None, plan)) == [("R2", -1, 1), ("R10", -1, 1)]
    assert pairs(parts.join(board, None)) == [("C2", 1, 0), ("C10", 0, 0)]
    assert parts.join(None, None) == []


# ---------------------------------------------------------------- what is known about a part
def test_a_part_has_what_its_symbol_says_and_what_only_the_board_knows(join):
    """Its fields are only those of the symbol: on the board can be the part number of what was there before."""
    its = footprint("R1", path("", "R1.1"), value="old", lib="Resistor_SMD:R_0402", description="on the board",
                    datasheet="board.pdf", fields={"MPN": "old", "Height": "0.4"}, dnp=True, nobom=True)
    (part,) = join([its], symbol("R1", 20, 20, value="10k", fields='(property "MPN" "new" (at 0 0 0))'))
    assert (part.value, part.lib, part.description, part.datasheet) == (
        "10k", "Resistor_SMD:R_0402", "on the board", "board.pdf")
    assert part.fields == {"MPN": "new"} and (part.dnp, part.nobom) == (False, False)


def test_the_units_of_a_part_say_together_what_it_is(join):
    def unit(n, value, mpn, more="", marks=MARKS, stored=""):
        return symbol("U1", 50 * n, 50, "AMP", unit=n, value=value, fields=field("MPN", mpn) + more, marks=marks,
                      stored=stored)

    off = MARKS.replace("(dnp no)", "(dnp yes)").replace("(in_bom yes)", "(in_bom no)")
    (part,) = join([], unit(1, "", ""), unit(3, "TL072", "M3"),
                   unit(2, "LM358", "M2", field("Own", "two"), off, '(variant (name "Lite") (dnp no))'))
    assert (part.value, part.fields, part.dnp, part.nobom) == ("LM358", {"MPN": "M2", "Own": "two"}, True, False)
    assert part.variants == {"Lite": {"dnp": False}}


def test_a_part_that_is_only_on_the_board_has_what_the_footprint_says(join):
    (part,) = join([footprint("H1", value="Hole", lib="Hole:M3", fields={"MPN": "1"}, dnp=True, nobom=True)])
    assert (part.ref, part.value, part.lib, part.fields, part.dnp, part.nobom, part.footprint, part.symbols) == (
        "H1", "Hole", "Hole:M3", {"MPN": "1"}, True, True, 0, [])


def test_what_is_only_on_the_board_is_in_no_parts_list(join):
    """KiCad makes the list from the schematic. Without one all count that have a reference, a drawn logo has none."""
    some = [footprint("H1"), footprint("R1", path("", "R1.1")), footprint(""), footprint("C1", nobom=True)]
    assert [(p.ref, p.nobom) for p in join(some, symbol("R1", 20, 20))] == [
        ("", True), ("C1", True), ("H1", True), ("R1", False)]
    assert [(p.ref, p.nobom) for p in parts.join(model.Board(None, footprints=some), None)] == [
        ("", True), ("C1", True), ("H1", False), ("R1", False)]


def test_a_part_that_is_only_on_a_sheet_has_the_footprint_that_the_symbol_asks_for(join):
    marks = "(exclude_from_sim no) (in_bom no) (on_board yes) (dnp yes)"
    asks = symbol("R1", 20, 20, marks=marks).replace('"Footprint" ""', '"Footprint" "Resistor_SMD:R_0603"')
    (part,) = join([], asks)
    assert (part.lib, part.dnp, part.nobom, part.footprint) == ("Resistor_SMD:R_0603", True, True, -1)


def test_the_footprint_of_a_part_is_the_one_in_the_schematic_as_in_kicad_s_parts_list(join):
    asks = symbol("R1", 20, 20).replace('"Footprint" ""', '"Footprint" "Resistor_SMD:R_0402"')
    some = [footprint(ref, path("", f"{ref}.1"), lib="Old:R_0603") for ref in ("R1", "R2")]
    assert [p.lib for p in join(some, asks, symbol("R2", 50, 20))] == ["Resistor_SMD:R_0402", "Old:R_0603"]


def test_a_part_has_the_variants_of_its_symbol(join):
    (part,) = join([], symbol("R1", 20, 20, stored='(variant (name "Lite") (dnp yes))'),
                   settings={"schematic": {"variants": [{"name": "Lite", "description": ""}]}})
    assert part.variants == {"Lite": {"dnp": True}}


def test_a_part_has_the_pins_of_all_its_units_and_the_pads_that_no_pin_has(join):
    pads = [("10", "Net-(U1-10)"), ("2", "/B"), ("1", "/A"), ("", "")]
    unit = pin(1, 0, 0, kind="input", name="~{CS}"), pin(2, 0, 0, kind="output", name="Y")
    (part,) = join([footprint("U1", path("", "U1.1"), *pads)], symbol("U1", 50, 50, "TWO", unit=2),
                   symbol("U1", 20, 20, "TWO"), label("A", 20, 20), label("B", 50, 50), libs=[lib("TWO", "", *unit)])
    assert part.pins == [("1", "~CS", "/A", "input"), ("2", "Y", "/B", "output"), ("10", "", "Net-(U1-10)", "")]


def test_pads_have_the_names_and_kinds_of_their_pins_also_if_the_board_file_has_none(join):
    """KiCad writes them into the board file, but a board that a script has made can lack them."""
    its = footprint("U1", path("", "U1.1"), ("1", "/A"), ("1", "/A"), ("2", "/B"), ("3", "/C"))
    its.pads[2].name, its.pads[2].type = "Q", "output"
    unit = pin(1, 0, 0, kind="power_in", name="~{VDD}"), pin(2, 0, 20, kind="input", name="D")
    join([its], symbol("U1", 20, 20, "ONE"), libs=[lib("ONE", "", "".join(unit))])
    assert [(p.name, p.type) for p in its.pads] == [("~VDD", "power_in")] * 2 + [("Q", "output"), ("", "")]


def test_a_pin_number_that_a_symbol_has_twice_is_listed_once_for_each_net(join):
    twice = lib("TWICE", "", pin(1, 0, 0) + pin(1, 0, -20) + pin(1, 0, -40))
    (part,) = join([], symbol("J1", 50, 50, "TWICE"), label("A", 50, 50), label("A", 50, 70), label("B", 50, 90),
                   libs=[twice])
    assert part.pins == [("1", "", "/A", "passive"), ("1", "", "/B", "passive")]


# ---------------------------------------------------------------- KiCad's netlist
def test_a_part_that_only_the_netlist_has_is_a_part_and_a_note_says_so(read):
    its = netlist({"/A": "U9.2 U9.10 R1.1"}, parts=[("R1", "/", ident("R1.1")), ("U9", "/gone/", "id")])
    plan = read(symbol("R1", 20, 20), libs=[R, *LIBS[1:]])
    nets.connect(plan, its)
    some = parts.join(None, plan, its)
    assert pairs(some) == [("R1", -1, 1), ("U9", -1, 0)] and [p[0] for p in some[1].pins] == ["2", "10"]
    assert some[1].pins[0] == ("2", "F_2", "/A", "passive+no_connect")
    assert plan.notes == ["KiCad's netlist has parts that were not found on the sheets: U9"]
    assert pairs(parts.join(None, None, its)) == [("R1", -1, 0), ("U9", -1, 0)]
