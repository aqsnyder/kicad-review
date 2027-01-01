"""The nets of small schematics written by hand. CASES says what joins and how KiCad calls it, and
tests/test_sheets_kicad.py gives the same projects to KiCad itself."""
from collections import defaultdict
from types import SimpleNamespace

import pytest
from test_sheets import (LIBS, R, VCC, area, box, box_pin, bus, cross, door, entry, field, flag, ident, junction,
                         label, lib, pin, power, read, sheet, symbol, wire, words)

from kicad_review import model, nets
from kicad_review.errors import ReviewError

assert read                                             # a fixture


def at(ref, x, y, **how):
    """A resistor with its pin 1 at a place."""
    return symbol(ref, x, y + 5, **how)


def tap(ref, x, name="", y=20, **how):
    """A resistor on a bus that runs along y: a bus entry, a wire, and a label if it has a name."""
    return "\n".join([entry(x, y), wire((x + 2.5, y + 2.5), (x + 2.5, y + 10)), at(ref, x + 2.5, y + 10, **how),
                      label(name, x + 2.5, y + 5) if name else ""])


def case(*items, nets, since=9, until=11, classes={}, **how):
    """A project, {name of a net: its pins}, {name of a net: its class}. since, until: the versions that do it so."""
    return SimpleNamespace(items=items, nets=nets, versions=range(since, until + 1), classes=classes, how=how)


def rules(patterns=(), **classes):
    """The settings of a project with net classes, {name: priority}, and [(pattern, class)]."""
    values = {name: 1 for name in nets.VALUES}
    return {"net_settings": {"classes": [{"name": name, "priority": priority, **(values if priority else {})}
                                         for name, priority in {"Default": 99, **classes}.items()],
                             "netclass_patterns": [{"pattern": p, "netclass": c} for p, c in patterns]}}


HIDDEN = lib("HIDDEN", "", pin(1, 0, 0, name="A") + pin(2, 5, 0, kind="power_in", name="GND", more="(hide yes)"))
NC = lib("NC", "", pin(1, 0, 0, kind="no_connect"))
TWIN = lib("TWIN", "", pin(1, 0, 0, name="S") + pin(2, 0, 20, name="S") + pin(3, 0, -20, name="G"))
STACK = lib("STACK", "", pin("[3,1,2]", 0, 0, name="S"))
LOCAL = power("LOCAL", head="(power local)")
SAME = lib("SAME", "", pin(1, 0, 0) + pin(1, 0, -20) + pin(2, 0, -40), head="(duplicate_pin_numbers_are_jumpers yes)")
GROUP = lib("GROUP", "", pin(1, 0, 0) + pin(2, 0, -20) + pin(3, 0, -40), head='(jumper_pin_groups ("1" "3"))')
CPU = lib("CPU", "", pin(1, 0, 0, name="PA0", more='(alternate "MOSI" output line)'))
MAPPED = lib("MAPPED", "", pin(1, 0, 0) + pin(2, 0, -20) + pin("[4,5]", 0, -40), more="""
    (associated_footprints (footprint "F:BGA" (map "bga")) (footprint "F:QFN" (map "qfn")) (footprint "F:BGA" (map "x")))
    (pin_maps (pin_map "bga" (entry "1" "A1") (entry "2" "[B1-B3]") (entry "[4,5]" "C1") (entry "4" "no"))
              (pin_map "qfn" (entry "1" "no") (entry "1" "2") (entry "2" "1")))""")
# a footprint, what the symbol on the sheet says about its map, and the pads of its pins 1, 2 and [4,5]
MAPS = [("F:BGA", "", "A1", "B1 B2 B3", "C1"),
        ("F:BGA", '(mode library_default) (edit "1" "X") (edit "1" "no")', "X", "B1 B2 B3", "C1"),
        ("F:BGA", '(mode named_map) (map "qfn")', "2", "1", "4 5"),
        ("F:QFN", '(mode named_map) (map "gone") (edit "2" "")', "2", "", "4 5"),
        ("F:BGA", '(mode identity) (edit "1" "no")', "1", "2", "4 5"),
        ("F:bga", '(mode library_default) (edit "[4,5]" "[Y1,Y2]")', "1", "2", "Y1 Y2"),
        ("F:QFN", '(mode delegate) (edit "1" "no")', "2", "1", "4 5")]
I2C = '(bus_alias "I2C" (members "SDA" "SCL"))'
PAIR = [at("R1", 20, 20), wire((20, 20), (60, 20)), at("R2", 60, 20)]           # two resistors on one wire
MIDDLE = [*PAIR, label("A", 40, 20), at("R3", 40, 20)]                          # and a label and a pin on its middle
END = [wire((40, 20), (40, 5)), symbol("R4", 40, 0)]                            # or the end of another wire
BOX_PIN = [at("R3", 40, 20), box("CH1", "ch", 40, 10, pins=box_pin("OUT", 40, 20))]
CROSSED = [at("R1", 40, 40), wire((40, 40), (40, 20)), at("R2", 60, 30), wire((60, 30), (20, 30))]
CHANNELS = [box("CH1", "ch", pins=box_pin("OUT", 100, 60)), wire((60, 60), (100, 60)), at("R1", 60, 60),
            box("CH2", "ch", y=100, pins=box_pin("OUT", 100, 110), page="3"), wire((60, 110), (100, 110)),
            at("R2", 60, 110)]
CHANNEL = {"ch": [door("OUT", 20, 20), at("R3", 20, 20, on={"CH1": "R3", "CH2": "R4"}), label("IN", 20, 30)]}
NO_DOOR = [*CHANNELS[:3], at("R2", 60, 100), wire((60, 100), (90, 100)), label("OUT", 70, 100)]
NO_DOORS = [*NO_DOOR, at("R4", 60, 120), wire((60, 120), (90, 120)), label("OUT", 70, 120),
            label("X", 80, 120, "global_label")]
NOTHING = {"ch": [at("R3", 20, 20, on={"CH1": "R3"})]}
RAILS = [at("R1", 20, 20), symbol("#PWR1", 20, 20, "VCC", value="GND "), at("R2", 60, 20),
         symbol("#PWR2", 60, 20, "VCC", value="GND")]
# KiCad cuts a bus where an entry begins
BOX = [box("A", "a", 100, 10, pins=box_pin("D[0..1]", 100, 20)), bus((30, 20), (40, 20), (60, 20), (80, 20), (100, 20)),
       tap("R1", 40, "D0"), tap("R2", 60, "D1")]
BELOW = [bus((20, 20), (30, 20), (50, 20), (80, 20)), door("D[0..1]", 20, 20, angle=180, how="right"),
         tap("R3", 30, "D0", on={"A": "R3"})]
TWICE = [box("B", "a", 100, 50, pins=box_pin("D[0..1]", 100, 60), page="3"), bus((60, 60), (100, 60))]
BELOW_TWICE = {"a": [*BELOW[:2], tap("R3", 30, "D0", on={"A": "R3", "B": "R4"})]}
GLOBAL_TWIN = [bus((20, 100), (40, 100)), label("D[0..1]", 20, 100, "global_label"), at("R1", 60, 100),
               label("D0", 60, 100)]
# a pin of a box with the name of one net in a bus that is somewhere else on the sheet
D0 = [box("CH1", "ch", y=150, pins=box_pin("D0", 100, 160), page="3"), wire((60, 160), (100, 160)), at("R9", 60, 160)]

# a global name on both sides of the pin of a box, and the lower one once more above
BRIDGE = [*CHANNELS[:3], symbol("#PWR1", 60, 60, "VCC", value="VCC"), at("R2", 20, 20),
          symbol("#PWR2", 20, 20, "VCC", value="+3V3")]
UNDER_BRIDGE = {"ch": [*NOTHING["ch"], door("OUT", 20, 20), symbol("#PWR3", 20, 20, "VCC", value="+3V3",
                                                                   on={"CH1": "#PWR3"})]}
# a label above on a net that is in a bus below
IN_BUS = {"ch": [*NOTHING["ch"], door("OUT", 20, 20), bus((20, 60), (30, 60)), label("{OUT IN}", 20, 60)]}
# a net that goes through a box by itself and in a bus
TWO_WAYS = [box("CH1", "ch", pins=box_pin("D0", 100, 60) + box_pin("D[0..1]", 100, 65)), *CHANNELS[1:3],
            label("TX", 70, 60), bus((60, 65), (100, 65)), label("D[0..1]", 60, 65)]
BELOW_TWO_WAYS = {"ch": [*NOTHING["ch"], door("D0", 20, 20), bus((20, 60), (30, 60)), door("D[0..1]", 20, 60)]}

CASES = {
    "wires that meet": case(
        at("R1", 20, 20), wire((20, 20), (50, 20), (50, 40)), at("R2", 50, 40), label("OUT", 30, 20),
        nets={"/OUT": "R1.1 R2.1", "unconnected-(R1-Pad2)": "R1.2", "unconnected-(R2-Pad2)": "R2.2"}),
    "wires that only cross": case(
        *CROSSED, nets={"unconnected-(R1-Pad1)": "R1.1", "unconnected-(R2-Pad1)": "R2.1"}),
    "wires with a junction": case(*CROSSED, junction(40, 30), nets={"Net-(R1-Pad1)": "R1.1 R2.1"}),
    "pins at one place": case(at("R1", 20, 20), symbol("R2", 20, 15), nets={"Net-(R1-Pad1)": "R1.1 R2.2"}),
    "a label beside a wire": case(
        *PAIR, label("NEAR", 40, 20.0001), at("R3", 20, 50), wire((20, 50), (60, 50)), label("FAR", 40, 50.0002),
        nets={"/NEAR": "R1.1 R2.1", "unconnected-(R3-Pad1)": "R3.1"}),
    "a label beside a slanted wire": case(
        at("R1", 20, 20), wire((20, 20), (60, 40)), label("ON", 40, 30), at("R2", 20, 50), wire((20, 50), (60, 70)),
        label("BESIDE", 40, 60.01), nets={"/ON": "R1.1", "unconnected-(R2-Pad1)": "R2.1"}),
    "a pin that joins nothing": case(
        symbol("U1", 20, 20, "NC"), *PAIR[1:], libs=[R, NC],
        nets={"unconnected-(U1-Pad1)": "U1.1", "unconnected-(R2-Pad1)": "R2.1"}),
    "a pin on the middle of a wire": case(
        *PAIR, label("A", 30, 20), at("R3", 40, 20), until=10,
        nets={"/A": "R1.1 R2.1", "unconnected-(R3-Pad1)": "R3.1"}),
    "a pin on the middle of a wire in KiCad 11": case(
        *PAIR, label("A", 30, 20), at("R3", 40, 20), since=11, nets={"/A": "R1.1 R2.1 R3.1"}),
    "a label at a pin on the middle of a wire": case(
        *MIDDLE, until=10, nets={"/A": "R3.1", "Net-(R1-Pad1)": "R1.1 R2.1"}),
    "a label at a pin on the middle of a wire in KiCad 11": case(*MIDDLE, since=11, nets={"/A": "R1.1 R2.1 R3.1"}),
    "a label at a cross on the middle of a wire": case(
        *PAIR, label("A", 40, 20), cross(40, 20), until=10, nets={"Net-(R1-Pad1)": "R1.1 R2.1"}),
    "a label at a cross on the middle of a wire in KiCad 11": case(
        *PAIR, label("A", 40, 20), cross(40, 20), since=11, nets={"/A": "R1.1 R2.1"}),
    "the end of another wire is there too": case(
        *MIDDLE, *END, nets={"/A": "R1.1 R2.1 R3.1 R4.2"}),
    "a label at a pin where two wires cross": case(
        *CROSSED, label("A", 40, 30), symbol("#FLG1", 40, 30, "FLAG"), nets={"/A": "R1.1 R2.1"}),
    "a label at a cross where two wires cross": case(
        *CROSSED, label("A", 40, 30), cross(40, 30), nets={"/A": "R1.1 R2.1"}),
    "two labels where two wires cross": case(
        *CROSSED, label("A", 40, 30), label("B", 40, 30), nets={"/A": "R1.1 R2.1"}),
    "the pin of a box at a pin on the middle of a wire": case(
        *PAIR, *BOX_PIN, *END, until=10, nets={"Net-(R1-Pad1)": "R1.1 R2.1", "/OUT": "R3.1 R4.2"}, below={"ch": []}),
    "the pin of a box at a pin on the middle of a wire in KiCad 11": case(
        *PAIR, *BOX_PIN, *END, since=11, nets={"/OUT": "R1.1 R2.1 R3.1 R4.2"}, below={"ch": []}),
    "two labels on the middle of a wire": case(
        *PAIR, label("A", 40, 20), label("B", 40, 20), until=9, nets={"Net-(R1-Pad1)": "R1.1 R2.1"}),
    "two labels on the middle of a wire since KiCad 10": case(
        *PAIR, label("A", 40, 20), label("B", 40, 20), since=10, nets={"/A": "R1.1 R2.1"}),
    "two power symbols whose values differ by a blank": case(
        *RAILS, until=9, nets={"GND ": "R1.1", "GND": "R2.1"}),
    "two power symbols whose values differ by a blank since KiCad 10": case(*RAILS, since=10, nets={"GND": "R1.1 R2.1"}),
    "a cross on a net": case(*PAIR, cross(60, 20), nets={"unconnected-(R1-Pad1)": "R1.1 R2.1"}),
    "a cross on a net of a pin with a name": case(
        *PAIR[:2], symbol("U1", 60, 30, "AMP", unit=3), cross(60, 20), until=10,
        nets={"unconnected-(R1-Pad1)": "R1.1 U1.8"}),
    "a cross on a net of a pin with a name in KiCad 11": case(
        *PAIR[:2], symbol("U1", 60, 30, "AMP", unit=3), cross(60, 20), since=11,
        nets={"unconnected-(U1C-V+-Pad8)": "R1.1 U1.8"}),
    "a bus entry does not join its bus": case(
        bus((20, 20), (30, 20), (50, 20)), label("D[0..1]", 22, 20), tap("R1", 30), tap("R2", 50, "D1"),
        nets={"unconnected-(R1-Pad1)": "R1.1", "/D1": "R2.1"}),
    "two bus entries at one place, with labels at their ends": case(
        bus((20, 20), (30, 20), (50, 20)), label("D[0..1]", 22, 20), tap("R1", 30), label("D0", 32.5, 22.5),
        entry(30, 20, -2.5), label("D1", 27.5, 22.5), wire((27.5, 22.5), (27.5, 30)), at("R2", 27.5, 30),
        nets={"/D0": "R1.1", "/D1": "R2.1"}),
    "two slanted wires that end at one place of a bus": case(
        bus((20, 20), (30, 20), (50, 20)), wire((30, 20), (40, 30)), at("R1", 40, 30), wire((30, 20), (20, 30)),
        at("R2", 20, 30), label("OUT", 35, 25), nets={"/OUT": "R1.1 R2.1"}),
    "names of pins": case(
        symbol("U1", 50, 50, "AMP"), at("R1", 40, 55), at("R2", 60, 50), symbol("U1", 100, 50, "AMP", unit=2),
        nets={"Net-(U1A-+)": "U1.3 R1.1", "Net-(R2-Pad1)": "U1.1 R2.1", "unconnected-(U1A---Pad2)": "U1.2",
              "unconnected-(U1B---Pad6)": "U1.6", "unconnected-(U1-Pad7)": "U1.7"}),
    "two pins of one name": case(
        symbol("Q1", 50, 50, "TWIN"), at("R1", 50, 50), at("R2", 50, 30), at("R3", 50, 70), libs=[R, TWIN],
        nets={"Net-(Q1-S-Pad1)": "Q1.1 R1.1", "Net-(Q1-S-Pad2)": "Q1.2 R2.1", "Net-(Q1-G)": "Q1.3 R3.1"}),
    "pins that share a place": case(
        symbol("Q1", 50, 50, "STACK"), symbol("Q2", 90, 50, "STACK"), at("R1", 90, 50), libs=[R, STACK], since=10,
        nets={"unconnected-(Q1-S-Pad3)": "Q1.1 Q1.2 Q1.3", "Net-(Q2-S)": "Q2.1 Q2.2 Q2.3 R1.1"}),
    "a pin with another function": case(
        symbol("U1", 50, 50, "CPU", more='(pin "1" (alternate "MOSI"))'), at("R1", 50, 50), libs=[R, CPU],
        nets={"Net-(U1-PA0)": "U1.1 R1.1"}),
    "pins that a map sends to other pads": case(
        *(symbol(f"U{i}", 30 * i, 20, "MAPPED", footprint=footprint, more=f"(pin_map_override {how})" if how else "")
          for i, (footprint, how, *_) in enumerate(MAPS, 1)), libs=[MAPPED], since=11,
        nets={f"unconnected-(U{i}-Pad{pin})": " ".join(f"U{i}.{pad}" for pad in pads.split() or [""])
              for i, (_, _, *some) in enumerate(MAPS, 1) for pin, pads in zip("124", some)}),
    "jumpers of one number": case(
        symbol("JP1", 50, 50, "SAME"), at("R1", 50, 50), at("R2", 50, 70), at("R3", 50, 90), libs=[R, SAME], since=10,
        nets={"Net-(JP1-Pad1)": "JP1.1 R1.1 R2.1", "Net-(JP1-Pad2)": "JP1.2 R3.1"}),
    "groups of jumpers": case(
        symbol("JP1", 50, 50, "GROUP"), at("R1", 50, 50), at("R2", 50, 70), at("R3", 50, 90), libs=[R, GROUP],
        since=10,
        nets={"Net-(JP1-Pad1)": "JP1.1 R1.1 JP1.3 R3.1", "Net-(JP1-Pad2)": "JP1.2 R2.1"}),
    "power symbols": case(
        at("R1", 20, 20), symbol("#PWR1", 20, 20, "VCC", value="+5V"), symbol("#FLG1", 20, 20, "FLAG"),
        at("R2", 60, 20), symbol("#PWR2", 60, 20, "VCC", value="+5V"), at("R3", 90, 20),
        symbol("#FLG2", 90, 20, "FLAG"), at("R4", 90, 20), nets={"+5V": "R1.1 R2.1", "Net-(R3-Pad1)": "R3.1 R4.1"}),
    "power symbols of one sheet": case(
        at("R1", 20, 20), symbol("#PWR1", 20, 20, "LOCAL", value="VDD"), box("A", "a"), libs=[R, LOCAL], since=10,
        below={"a": [at("R2", 20, 20, on={"A": "R2"}),
                     symbol("#PWR2", 20, 20, "LOCAL", value="VDD", on={"A": "#PWR2"})]},
        nets={"/VDD": "R1.1", "/A/VDD": "R2.1"}),
    "hidden power pins": case(
        symbol("U1", 20, 20, "HIDDEN"), at("R1", 60, 20), symbol("#PWR1", 60, 20, "VCC", value="GND"),
        libs=[R, VCC, HIDDEN], nets={"GND": "U1.2 R1.1"}),
    "labels of one name": case(
        at("R1", 20, 20), label("A", 20, 20), at("R2", 50, 20), label("A", 50, 20), at("R3", 80, 20),
        label("B", 80, 20, "global_label"), at("R4", 110, 20), label("B", 110, 20),
        nets={"/A": "R1.1 R2.1", "B": "R3.1 R4.1"}),
    "a slash in a name": case(*PAIR, label("A{slash}B ~{C}", 20, 20), nets={"/A{slash}B ~{C}": "R1.1 R2.1"}),
    "a power symbol wins over a label": case(
        *PAIR, label("AAA", 30, 20), symbol("#PWR1", 60, 20, "VCC", value="VDD"), nets={"VDD": "R1.1 R2.1"}),
    "a global label wins over a power symbol": case(
        *PAIR, label("ZZZ", 30, 20, "global_label"), symbol("#PWR1", 60, 20, "VCC", value="VDD"),
        nets={"ZZZ": "R1.1 R2.1"}),
    "two power symbols on one wire, and the second name on the sheet above": case(
        at("R1", 20, 20), symbol("#PWR1", 20, 20, "VCC", value="B"), box("A", "a"), nets={"A": "R1.1 R2.1"}, below={
            "a": [at("R2", 20, 20, on={"A": "R2"}), symbol("#PWR2", 20, 20, "VCC", value="A", on={"A": "#PWR2"}),
                  symbol("#PWR3", 20, 20, "VCC", value="B", on={"A": "#PWR3"})]}),
    "a box between two global names": case(*BRIDGE, below=UNDER_BRIDGE, until=10, nets={
        "VCC": "R1.1 R3.1", "+3V3": "R2.1"}),
    "a box between two global names in KiCad 11": case(
        *BRIDGE, below=UNDER_BRIDGE, since=11, nets={"+3V3": "R1.1 R2.1 R3.1"}),
    "a sheet that is used twice": case(
        *CHANNELS, below=CHANNEL, nets={"/CH1/OUT": "R1.1 R3.1", "/CH2/OUT": "R2.1 R4.1", "/CH1/IN": "R3.2",
                                        "/CH2/IN": "R4.2"}),
    "a label above names the net below": case(
        *CHANNELS, label("MIX", 70, 60), below=CHANNEL, nets={"/MIX": "R1.1 R3.1", "/CH2/OUT": "R2.1 R4.1"}),
    "a sheet with a slash in its name": case(
        box("A{slash}B", "ch", id="CH1"), below=CHANNEL, since=10, nets={"/A{slash}B/IN": "R3.2"}),
    "a sheet with a variable in its name": case(
        box("CH${N}", "ch", id="CH1"), below=CHANNEL, settings={"text_variables": {"N": "7"}},
        nets={"/CH7/IN": "R3.2"}),
    "a pin of a box with a variable that is a field of the box": case(
        box("CH1", "ch", pins=box_pin("${SIDE}_OUT", 100, 60), fields=field("SIDE", "L")), *CHANNELS[1:3],
        below={"ch": [*NOTHING["ch"], door("${SIDE}_OUT", 20, 20)]}, nets={"/CH1/L_OUT": "R1.1 R3.1"}),
    "a pin of a box without its label": case(
        *CHANNELS[:3], below=NOTHING, nets={"/OUT": "R1.1", "unconnected-(R3-Pad1)": "R3.1"}),
    "a pin of a box and a label below that leads nowhere": case(
        *CHANNELS[:3], below={"ch": [*NOTHING["ch"], label("OUT", 20, 20)]}, nets={"/OUT": "R1.1", "/CH1/OUT": "R3.1"}),
    "a pin of a box that is called like another net": case(
        *NO_DOOR, below=NOTHING, nets={"/OUT": "R2.1", "/OUT_1": "R1.1"}),
    "a pin of a box that is called like a global net": case(
        *NO_DOOR[:-1], label("OUT", 70, 100, "global_label"), below=NOTHING, nets={"/OUT": "R1.1", "OUT": "R2.1"}),
    "a pin of a box and its name on a net of another name": case(
        *NO_DOOR, label("X", 80, 100, "global_label"), below=NOTHING, until=10, nets={"X": "R1.1 R2.1"}),
    "a pin of a box and its name on a net of another name in KiCad 11": case(
        *NO_DOOR, label("X", 80, 100, "global_label"), below=NOTHING, since=11, nets={"/OUT": "R1.1", "X": "R2.1"}),
    "a pin of a box and its name on two wires of another net": case(
        *NO_DOORS, below=NOTHING, until=10, nets={"/OUT_1": "R1.1", "X": "R2.1 R4.1"}),
    "a pin of a box and its name on two wires of another net in KiCad 11": case(
        *NO_DOORS, below=NOTHING, since=11, nets={"/OUT": "R1.1", "X": "R2.1 R4.1"}),
    "a bus through a box": case(
        *BOX, label("D[0..1]", 80, 20), below={"a": BELOW}, nets={"/D0": "R1.1 R3.1", "/D1": "R2.1"}),
    "a bus without a label": case(*BOX, below={"a": BELOW}, nets={"/A/D0": "R1.1 R3.1", "/A/D1": "R2.1"}),
    "a name that only the sheet below gives to a bus": case(
        *BOX[:2], *D0, below={"a": BELOW, **NOTHING}, nets={"/A/D0": "R3.1", "/D0": "R9.1"}),
    "a bus and a label below that leads nowhere": case(
        *BOX, label("D[0..1]", 80, 20), below={"a": [BELOW[0], label("D[0..1]", 20, 20), BELOW[2]]},
        nets={"/D0": "R1.1", "/A/D0": "R3.1"}),
    "a bus with a label and a pin of another name": case(
        *BOX, label("E[0..1]", 80, 20), at("R4", 20, 60), label("D0", 20, 60), below={"a": BELOW},
        nets={"/E0": "R3.1", "/D0": "R1.1 R4.1"}),
    "a bus without a label and with two pins": case(
        *BOX, box("B", "b", 10, 10, pins=box_pin("C[0..1]", 30, 20, 0), page="3"), below={"a": BELOW, "b": []},
        nets={"/A/D0": "R3.1", "/D0": "R1.1"}),
    "a bus through two boxes, in one of them with a label": case(
        *BOX[:2], box("B", "b", 10, 10, pins=box_pin("D[0..1]", 30, 20, 0), page="3"), nets={"/B/D0": "R3.1 R4.1"},
        below={"a": BELOW, "b": [*BELOW[:2], label("D[0..1]", 80, 20), tap("R4", 30, "D0", on={"B": "R4"})]}),
    "a bus that is global on the sheet below": case(
        *BOX, label("D[0..1]", 80, 20), below={"a": [*BELOW, label("D[0..1]", 80, 20, "global_label")]},
        nets={"D0": "R1.1 R3.1", "D1": "R2.1"}),
    "buses of one name at two boxes": case(
        *BOX[:2], *TWICE, below=BELOW_TWICE, nets={"/A/D0": "R3.1", "/B/D0": "R4.1"}),
    "buses of one name at two boxes and a label of a net in them": case(
        *BOX, *TWICE, below=BELOW_TWICE, until=9, nets={"/A/D0": "R3.1", "/B/D0": "R4.1", "/D0": "R1.1"}),
    "buses of one name at two boxes and a label of a net in them since KiCad 10": case(
        *BOX, *TWICE, below=BELOW_TWICE, since=10, nets={"/A/D0": "R1.1 R3.1 R4.1", "/A/D1": "R2.1"}),
    "a bus at a box, a label of a net in it, and a global bus of its name": case(
        *BOX[:2], *GLOBAL_TWIN, below={"a": BELOW}, until=10, nets={"/A/D0": "R3.1", "D0": "R1.1"}),
    "a bus at a box, a label of a net in it, and a global bus of its name in KiCad 11": case(
        *BOX[:2], *GLOBAL_TWIN, below={"a": BELOW}, since=11, nets={"D0": "R1.1 R3.1"}),
    "a name that a bus has wins over other labels": case(
        *PAIR, label("A", 30, 20), label("D1", 50, 20), bus((20, 60), (30, 60)), label("D[0..1]", 20, 60),
        nets={"/D1": "R1.1 R2.1"}),
    "a global label wins over a name that a global bus has": case(
        *PAIR, label("Z", 30, 20, "global_label"), label("D1", 50, 20), bus((20, 60), (30, 60)),
        label("D[0..1]", 20, 60, "global_label"), nets={"Z": "R1.1 R2.1"}),
    "a label above wins over a name that a bus below has": case(
        *CHANNELS[:3], label("MIX", 70, 60), below=IN_BUS, until=10, nets={"/MIX": "R1.1 R3.1"}),
    "a label above and a name that a bus below has in KiCad 11": case(
        *CHANNELS[:3], label("MIX", 70, 60), below=IN_BUS, since=11, nets={"/CH1/OUT": "R1.1 R3.1"}),
    "a label above and a name that a bus gives below": case(
        *TWO_WAYS, below=BELOW_TWO_WAYS, until=10, nets={"/TX": "R1.1 R3.1"}),
    "a label above and a name that a bus gives below in KiCad 11": case(
        *TWO_WAYS, below=BELOW_TWO_WAYS, since=11, nets={"/D0": "R1.1 R3.1"}),
    "the name of a bus on a wire": case(*PAIR, label("D[0..1]", 30, 20), until=10, nets={"/D[0..1]": "R1.1 R2.1"}),
    "pins at the ends of a bus": case(
        PAIR[0], bus((20, 20), (60, 20)), PAIR[2], nets={"Net-(R1-Pad1)": "R1.1 R2.1"}),
    "a name that only a bus has": case(
        bus((20, 20), (30, 20)), label("D[0..1]", 20, 20), *D0, below=NOTHING, until=10, nets={"/D0": "R9.1"}),
    "a name that only a bus has in KiCad 11": case(
        bus((20, 20), (30, 20)), label("D[0..1]", 20, 20), *D0, below=NOTHING, since=11, nets={"/D0_1": "R9.1"}),
    "a name that a bus has and a wire that is called otherwise": case(
        bus((20, 20), (30, 20)), label("D[0..1]", 20, 20), tap("R1", 30, "D0"), label("X", 32.5, 24, "global_label"),
        *D0, below=NOTHING, nets={"X": "R1.1", "/D0": "R9.1"}),
    "two names of one bus": case(
        *BOX, label("D[0..1]", 80, 20), nets={"/D0": "R1.1 R4.1", "/D1": "R2.1 R5.1"},
        below={"a": [*BELOW[:2], label("E[6..7]", 80, 20), tap("R4", 30, "E6", on={"A": "R4"}),
                     tap("R5", 50, "E7", on={"A": "R5"})]}),
    "a bus of names": case(
        bus((20, 20), (30, 20), (60, 20)), label("USB{DP DM}", 20, 20), tap("R1", 30, "USB.DP"),
        tap("R2", 60, "USB.DM"), bus((20, 60), (30, 60), (60, 60), (100, 60)), label("{I2C}", 20, 60),
        tap("R3", 30, "SDA", 60), tap("R4", 60, "SCL", 60), box("A", "a", 100, 50, pins=box_pin("{I2C}", 100, 60)),
        below={"a": [bus((20, 20), (30, 20)), door("{I2C}", 20, 20), tap("R5", 30, "SDA", on={"A": "R5"})]}, head=I2C,
        nets={"/USB.DP": "R1.1", "/USB.DM": "R2.1", "/SDA": "R3.1 R5.1", "/SCL": "R4.1"}),
    "classes by their patterns": case(
        *(text for i, name in enumerate(("HV_IN", "hv_out", "LINE1", "LINE12", "BOTH"))
          for text in (at(f"R{i}", 20 + 20 * i, 20), label(name, 20 + 20 * i, 20))),
        settings=rules([("/HV*", "High"), ("/LINE?", "Line"), ("/B.TH", "Line"), ("*OTH", "High")], High=2, Line=1),
        nets={"/HV_IN": "R0.1", "/hv_out": "R1.1"}, classes={
            "/HV_IN": "High", "/hv_out": "Default", "/LINE1": "Line", "/LINE12": "Default", "/BOTH": "Line,High"}),
    "classes that are not in the project": case(
        *PAIR, label("A", 30, 20), flag("Gone", 40, 20), flag("High", 50, 20), settings=rules(High=1),
        nets={"/A": "R1.1 R2.1"}, classes={"/A": "High,Gone"}),
    "a class that leaves something open": case(
        *PAIR, label("A", 30, 20), settings=rules([("/A", "Open")], Open=0), nets={"/A": "R1.1 R2.1"},
        classes={"/A": "Open,Default"}),
    "net class flags": case(
        *PAIR, label("A", 30, 20), flag("High", 40, 20), at("R3", 20, 70), label("B", 20, 70),
        area(10, 60, 20, 30), flag("Line", 15, 60), at("R4", 60, 70), label("C", 60, 70),
        area(10, 40, 20, 20), at("R5", 20, 45), label("D", 20, 45),             # the flag is on the border of both areas
        settings=rules(High=2, Line=1), nets={"/A": "R1.1 R2.1"},
        classes={"/A": "High", "/B": "Line", "/C": "Default", "/D": "Line"}),
    "a net class flag on a bus": case(
        bus((20, 20), (30, 20), (80, 20)), label("D[0..1]", 20, 20), flag("High", 80, 20), tap("R1", 30, "D0"),
        at("R2", 80, 60), label("D1", 80, 60), at("R3", 100, 60), label("D2", 100, 60), settings=rules(High=1),
        since=10, nets={"/D0": "R1.1", "/D1": "R2.1"}, classes={"/D0": "High", "/D1": "High", "/D2": "Default"})}


def on(plan):
    """{name of a net: the pins on it}"""
    out = defaultdict(set)
    for s in (s for sheet in plan.sheets for s in sheet.symbols if not s.power):
        for p in s.pins:
            out[p.net].add(f"{s.ref}.{p.number}")
    return out


@pytest.fixture
def joined(read):
    """joined(wire(...), ...) gives (the schematic with its nets, {net: class})."""
    def make(*items, netlist=None, board=None, **how):
        plan = read(*items, **how)
        return plan, nets.connect(plan, netlist, board)
    return make


@pytest.mark.parametrize("name, kicad", [(name, kicad) for name, its in CASES.items() for kicad in its.versions])
def test_nets_are_joined_and_called_as_in_kicad(joined, name, kicad):
    its = CASES[name]
    plan, classes = joined(*its.items, **its.how, kicad=kicad)
    found = on(plan)
    assert {net: found[net] for net in its.nets} == {net: set(some.split()) for net, some in its.nets.items()}
    assert {net: classes[net] for net in its.classes} == its.classes and plan.notes == []
    for s in plan.sheets:                               # a wire is on the net of the pins that it touches
        pins = {(p.x, p.y): p.net for y in s.symbols for p in y.pins if p.type != "no_connect"}
        assert all(w.net == pins.get(end, w.net) for w in s.wires if not w.bus
                   for end in ((w.x1, w.y1), (w.x2, w.y2)))


@pytest.mark.parametrize("files, version, net", [
    (10, "", ""), (11, "", "/A"), (10, "11.0.0", "/A"), (11, "10.0.9", "")])
def test_the_netlist_says_whose_rules_hold_and_without_one_the_file(joined, files, version, net):
    """Only KiCad 11 joins the end of a wire with the middle of another."""
    plan, _ = joined(*PAIR, label("A", 30, 20), wire((40, 40), (40, 20)), kicad=files,
                     netlist=nets.Netlist(version) if version else None)
    assert plan.sheets[0].wires[-1].net == net


def test_the_newest_sheet_file_tells_which_kicad_is_in_use(joined):
    plan, _ = joined(*PAIR, label("A", 30, 20), wire((40, 40), (40, 20)), box("B", "b"), kicad=10,
                     below={"b": sheet(id="b", page="", kicad=11)})
    assert plan.sheets[0].wires[-1].net == "/A"


@pytest.mark.parametrize("kicad, name", [(10, "Net-(R1-Pad1)"), (11, "unconnected-(R1-Pad1)")])
def test_a_power_flag_counts_as_a_pin_until_kicad_10(joined, kicad, name):
    plan, _ = joined(at("R1", 20, 20), symbol("#FLG1", 20, 20, "FLAG"), kicad=kicad)
    assert "R1.1" in on(plan)[name]


def test_parts_without_a_number_are_told_apart_by_their_ids(joined):
    plan, _ = joined(at("R?", 20, 20, id="one"), at("R?", 60, 20, id="two"), at("R1", 60, 20))
    assert [s.pins[0].net for s in plan.sheets[0].symbols] == [
        f"unconnected-({ident('one')}-Pad1)", *[f"Net-({ident('two')}-Pad1)"] * 2]


def test_nets_that_would_have_one_name_are_counted(joined):
    twice = lib("TWICE", "", pin(1, 0, 0) + pin(1, 0, -20))
    plan, _ = joined(symbol("J1", 50, 50, "TWICE"), libs=[twice])
    assert [p.net for p in plan.sheets[0].symbols[0].pins] == ["unconnected-(J1-Pad1)", "unconnected-(J1-Pad1)_1"]


def test_labels_and_pins_of_boxes_are_on_the_net_of_their_wire(joined):
    plan, _ = joined(*CHANNELS, label("MIX", 70, 60), below=CHANNEL)
    root, first, second = plan.sheets
    assert [x.net for x in root.labels] == ["/MIX"] and [b.pins[0].net for b in root.boxes] == ["/MIX", "/CH2/OUT"]
    assert [[x.net for x in s.labels] for s in (first, second)] == [["/MIX", "/CH1/IN"], ["/CH2/OUT", "/CH2/IN"]]


def test_the_net_of_a_bus_is_the_text_of_its_label(joined):
    plan, _ = joined(*CASES["a bus through a box"].items, bus((20, 90), (40, 90)), below={"a": BELOW})
    assert [w.net for w in plan.sheets[0].wires if w.bus] == ["D[0..1]"] * 4 + [""]
    assert [w.net for w in plan.sheets[1].wires if w.bus] == ["D[0..1]"] * 3
    assert [x.net for x in plan.sheets[0].labels if x.text == "D[0..1]"] == [""]


def test_a_bus_its_labels_and_its_pins_know_the_nets_in_it(joined):
    its, both = CASES["two names of one bus"], ["/D0", "/D1"]
    plan, _ = joined(*its.items, bus((20, 90), (40, 90)), **its.how)
    root, below = plan.sheets
    assert [w.nets for w in root.wires if w.bus] == [both] * 4 + [[]]
    assert {x.text: x.nets for x in below.labels} == {"D[0..1]": both, "E[6..7]": both, "E6": None, "E7": None}
    assert root.boxes[0].pins[0].nets == both and {str(w.nets) for w in root.wires if not w.bus} == {"None"}
    plan, _ = joined(bus((20, 20), (30, 20), (60, 20), (80, 20)), label("D[0..1]", 20, 20), tap("R1", 30, "D0"),
                     tap("R2", 60, "D1"), wire((32.5, 30), (62.5, 30)), label("{CLK}", 80, 20), at("R3", 20, 60),
                     label("CLK", 20, 60))
    assert {x.text: x.nets for x in plan.sheets[0].labels if x.nets} == {"D[0..1]": ["/D0"], "{CLK}": ["/CLK"]}


def test_a_net_class_flag_knows_the_nets_that_it_is_for(joined):
    """On the border of a rule area and on a bus. One on a wire has the net of the wire."""
    plan, _ = joined(*CASES["net class flags"].items, flag("Lost", 200, 200))
    assert {x.text: (x.net, x.nets) for x in plan.sheets[0].labels if x.kind == "class"} == {
        "High": ("/A", None), "Lost": ("", None),
        "Line": ("", ["/B", "/D", "unconnected-(R3-Pad2)", "unconnected-(R5-Pad2)"])}
    plan, _ = joined(*CASES["a net class flag on a bus"].items)
    assert [x.nets for x in plan.sheets[0].labels if x.kind == "class"] == [["/D0", "/D1"]]


@pytest.mark.parametrize("text, names", [
    ("D[0..2]", "D0 D1 D2"), ("D[2..0]", "D0 D1 D2"), ("{SDA SCL}", "SDA SCL"), ("USB{DP DM}", "USB.DP USB.DM"),
    ("M{A[0..1],~{WE}}", "M.A0 M.A1 M.~{WE}"), ("~{CS}[0..1]", "~{CS}0 ~{CS}1"), ("SDA", ""), ("~{RESET}", ""),
    ("D[1]", ""), ("A B[0..1]", ""), ("V_{IN}", ""), ("", ""), ("D[0..123456]", "")])
def test_the_names_in_a_bus(text, names):
    assert [name for _, name in nets.members(text)] == names.split()


# ---------------------------------------------------------------- KiCad's netlist
def netlist(named, version="10.0.9", classes={}, parts=()):
    """What read_netlist() makes of KiCad's netlist with these nets, {name: its pins}, and [(reference, the ids of its
    sheet, the id of its symbol)]."""
    def node(name):
        ref, number = name.split(".")
        return f'<node ref="{ref}" pin="{number}" pinfunction="F_{number}" pintype="passive+no_connect"/>'

    found = "".join(f'<comp ref="{ref}"><value>~</value><sheetpath names="/" tstamps="{ids}"/><tstamps>{uuid}</tstamps>'
                    "</comp>" for ref, ids, uuid in parts)
    joined = "".join(f'<net code="{i}" name="{name}" class="{classes.get(name, "Default")}">'
                     f'{"".join(map(node, some.split()))}</net>' for i, (name, some) in enumerate(named.items()))
    return nets.read_netlist(f'<?xml version="1.0" encoding="UTF-8"?><export version="E"><design>'
                             f"<tool>Eeschema {version}</tool></design><components>{found}</components>"
                             f"<nets>{joined}</nets></export>")


def test_the_netlist_of_kicad_is_read():
    its = netlist({"/A": "R1.1 R2.1"}, classes={"/A": "High"}, parts=[("R1", "/", "id1 id2"), ("R2", "/ch/", "id3")])
    assert (its.version, its.nets) == ("10.0.9", {"/A": "High"})
    assert its.pins[("R1", "1")] == [("/A", "F_1", "passive+no_connect")]
    assert its.refs == {("/", "id1"): "R1", ("/", "id2"): "R1", ("/ch/", "id3"): "R2"}
    assert its.parts == {"R1": ("~", ""), "R2": ("~", "")}


@pytest.mark.parametrize("text", ["", "<export", "<html></html>", "(export (version D))"])
def test_a_text_that_is_no_netlist_is_refused_in_one_line(text):
    with pytest.raises(ReviewError, match="^KiCad's netlist cannot be read: [^\n]+$"):
        nets.read_netlist(text)


def test_signs_that_xml_does_not_allow_do_not_make_the_netlist_unreadable():
    """KiCad writes them into it as they are in the fields of a part."""
    assert netlist({"/A\x01\x0b\ufffe": "R1.1"}).nets == {"/A\ufffd\ufffd\ufffd": "Default"}


def test_the_netlist_says_what_nets_are_called(joined):
    its = netlist({"/BUS/X": "R1.1 R2.1", "Net-(R1-2)": "R1.2"}, classes={"/BUS/X": "High"})
    plan, classes = joined(*PAIR, label("A", 30, 20), netlist=its)
    assert on(plan)["/BUS/X"] == {"R1.1", "R2.1"} and plan.sheets[0].wires[0].net == "/BUS/X"
    assert on(plan)["Net-(R1-2)"] == {"R1.2"} and plan.notes == []
    assert classes["/BUS/X"] == "High" and classes["Net-(R1-2)"] == "Default"


def test_a_name_of_the_netlist_is_spelled_as_the_board_spells_it(joined):
    pad = model.Pad("1", "/A{slash}B")
    board = SimpleNamespace(footprints=[model.Footprint("R1", path=f"/{ident('R1.1')}", pads=[pad])])
    its = netlist({"/A/B": "R1.1 R2.1", "/C/D": "R1.2"}, classes={"/A/B": "High"})
    plan, classes = joined(*PAIR, label("C{slash}D", 20, 30), netlist=its, board=board)
    assert set(on(plan)) == {"/A{slash}B", "/C{slash}D", "unconnected-(R2-Pad2)"}
    assert classes["/A{slash}B"] == "High"


def test_a_part_has_the_reference_that_the_netlist_gives_it(joined):
    its = netlist({"/A": "R7.1"}, parts=[("R7", f"/{ident('CH')}/", ident("R1.1"))])
    plan, _ = joined(box("CH", "ch"), below={"ch": [symbol("R1", 50, 50, on={"CH": "R1"})]}, netlist=its)
    (part,) = plan.sheets[1].symbols
    assert (part.ref, part.pins[0].net) == ("R7", "/A")


def test_a_wire_between_two_nets_of_the_netlist_is_on_none_and_a_note_says_so(joined):
    """The netlist is older than the sheets: the wires between R1, R2 and R3 were drawn since."""
    its = netlist({"/A": "R1.1", "/B": "R2.1 R3.1"})
    plan, _ = joined(at("R1", 20, 20), at("R2", 60, 20), at("R3", 90, 20), wire((20, 20), (40, 20), (60, 20), (90, 20)),
                     netlist=its)
    assert on(plan)["/A"] == {"R1.1"} and on(plan)["/B"] == {"R2.1", "R3.1"}
    assert [w.net for w in plan.sheets[0].wires] == ["/A", "/B", "/B"]
    plan, _ = joined(*PAIR, netlist=netlist({"/A": "R1.1", "/B": "R2.1"}))
    assert plan.sheets[0].wires[0].net == "" and plan.notes == [
        "/: 1 wire is shown without a net, because nets meet there that are different ones in KiCad's netlist: /A, /B"]


def test_of_two_parts_with_one_reference_each_has_the_net_that_its_label_names(joined):
    """KiCad's netlist knows only one R1 with a pin 1 on both nets."""
    plan, _ = joined(at("R1", 20, 20), label("A", 20, 20), at("R1", 60, 20, id="two"), label("B", 60, 20),
                     netlist=netlist({"/A": "R1.1", "/B": "R1.1"}))
    assert [s.pins[0].net for s in plan.sheets[0].symbols] == ["/A", "/B"] and plan.notes == []


# ---------------------------------------------------------------- the board
def board(**pads):
    """A board with resistors, {reference: [the nets of its pads 1 and 2]}."""
    return SimpleNamespace(footprints=[model.Footprint(ref, path=f"/{ident(f'{ref}.1')}", pads=[
        model.Pad(str(n), net) for n, net in enumerate(its, 1)]) for ref, its in pads.items()])


def test_the_board_says_how_an_older_kicad_called_a_pin_s_net(joined):
    plan, _ = joined(*PAIR, board=board(R1=["Net-(R1-1)", "unconnected-(R1-X-Pad2)_1"], R2=["Net-(R1-1)", "Else"]))
    assert dict(on(plan)) == {"Net-(R1-1)": {"R1.1", "R2.1"}, "unconnected-(R1-X-Pad2)": {"R1.2"},
                              "unconnected-(R2-Pad2)": {"R2.2"}}


def test_a_net_whose_name_one_of_its_pads_has_keeps_it(joined):
    plan, _ = joined(*PAIR, wire((60, 20), (90, 20)), at("R3", 90, 20), board=board(
        R1=["Net-(R1-Pad1)", ""], R2=["Net-(R2-Pad1)", ""], R3=["Net-(R2-Pad1)", ""]))
    assert on(plan)["Net-(R1-Pad1)"] == {"R1.1", "R2.1", "R3.1"}


def test_a_board_that_is_out_of_date_gives_no_two_nets_one_name(joined):
    """On the board all pads are on one net, on the sheets the wire between R1 and R2 is gone."""
    old = "Net-(R1-1)"
    plan, _ = joined(at("R1", 20, 20), at("R2", 60, 20), board=board(R1=[old, old], R2=[old, old]))
    assert {name: len(some) for name, some in on(plan).items()} == {f"unconnected-(R{n}-Pad{k})": 1 for n in (1, 2)
                                                                    for k in (1, 2)}


def test_a_name_on_a_sheet_does_not_depend_on_the_board(joined):
    plan, _ = joined(*PAIR, label("NEW", 30, 20), board=board(R1=["/OLD", ""], R2=["/OLD", ""]))
    assert on(plan)["/NEW"] == {"R1.1", "R2.1"}


# ---------------------------------------------------------------- classes, and texts that ask for a net
def test_classes_that_cannot_be_read_are_left_out_with_a_note(joined):
    plan, classes = joined(*PAIR, settings={"net_settings": {"classes": [{"colour": "red"}]}})
    assert set(classes.values()) == {""}
    assert plan.notes == ["the net classes in the .kicad_pro file cannot be read, so they are not shown"]


def test_classes_need_no_project_file(joined, tmp_path):
    plan, _ = joined(*PAIR)
    (tmp_path / "top.kicad_pro").write_text("no JSON", encoding="utf-8")
    assert set(nets.connect(plan).values()) == {"Default"}


@pytest.mark.parametrize("fine", ["/[A]|(no)?", ".*(A|B).*(C|D)?.*"])
@pytest.mark.parametrize("pattern", ["(/.+)+!", "(/|/A)*!", ".*.*.*.*.*!", "(?=(.+)+!)/A"])
def test_a_pattern_that_could_take_for_ever_is_no_regular_expression(joined, pattern, fine):
    settings = rules([(pattern, "High"), (fine, "Low")], High=1, Low=2)
    plan, classes = joined(*PAIR, label("A", 30, 20), settings=settings)
    assert classes["/A"] == "Low" and plan.notes == [
        f'the net class pattern "{pattern}" is read with * and ? for any letters only, because as a regular expression it '
        "could take for ever"]


def test_a_value_can_ask_for_the_net_of_a_pin(joined):
    asks = "${NET_NAME(1)} ${SHORT_NET_NAME(1)} ${NET_CLASS(1)} ${SHORT_NET_NAME(2)} ${NET_NAME(9)}"
    part = symbol("TP1", 20, 25, value=asks, fields=field("Pin", "${PIN_NAME(3)}", 30, 30), name="NAMED")
    named = lib("NAMED", "", pin(1, 0, 5) + pin(2, 0, -5) + pin(3, 5, 0, name="~{CS}"))
    plan, _ = joined(part, label("A{slash}B", 20, 20), box("CH", "ch"), libs=[named, *LIBS],
                     below={"ch": [symbol("TP2", 20, 25, "NAMED", value="${SHORT_NET_NAME(1)}", on={"CH": "TP2"}),
                                   label("SDA", 20, 20)]}, settings=rules([("/A*", "High")], High=1))
    first, second = (s.symbols[0] for s in plan.sheets)
    assert first.value == "/A/B A{slash}B High NC ${NET_NAME(9)}".replace("{slash}", "/")
    assert first.fields == {"Pin": "~{CS}"} and second.value == "SDA"
    assert words(plan.sheets[0], "value", "field") == [first.value, "~CS"] and words(plan.sheets[1], "value") == ["SDA"]


def test_a_value_asks_for_a_pin_by_what_its_symbol_says(joined):
    """And not by the numbers in a stack, or by the pad that a pin map gives it."""
    asks = "${NET_NAME([4,5])} ${NET_NAME(4)} ${NET_NAME(1)} ${NET_NAME(A1)}"
    plan, _ = joined(symbol("U1", 50, 50, "MAPPED", footprint="F:BGA", value=asks), label("A", 50, 50),
                     label("B", 50, 90), libs=[MAPPED], kicad=11)
    assert plan.sheets[0].symbols[0].value == "/B ${NET_NAME(4)} /A ${NET_NAME(A1)}"
