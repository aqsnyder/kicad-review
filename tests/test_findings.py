"""What all findings have in common: order, ids, and the decisions of the notes file."""
from pathlib import Path

import pytest

from kicad_review import findings as fs
from kicad_review import model as m


def finding(name, source="drc", severity="high", group="Clearance violation", title="", **more):
    return m.Finding(name, source, group.split()[0].lower(), group, severity, title or name, **more)


def decision(*names, word="accept", said=""):
    return {"findings": dict.fromkeys(names, said), "decision": word, "reason": "Seen", "by": "someone",
            "date": "2026-12-31"}


def test_what_blocks_comes_first_then_severity_source_kind_and_place():
    some = [
        finding("low", severity="low"),
        finding("accepted", status="accepted"),
        finding("erc", source="erc"),
        finding("right", places=[m.Place(9, 1)]),
        finding("study", source="study"),
        finding("left", places=[m.Place(2, 1)]),
        finding("top", places=[m.Place(9, 0)]),
        finding("medium", severity="medium"),
        finding("note", source="note"),
        finding("annular", group="Annular width"),
        finding("fixed", source="note", status="fixed")]
    assert [f.id for f in fs.sort(some)] == [
        "note", "annular", "top", "left", "right", "erc", "study", "fixed", "accepted", "medium", "low"]


def test_findings_are_counted_by_severity_and_status():
    some = [finding("a"), finding("b"), finding("c", status="accepted"), finding("d", severity="low", status="fixed")]
    assert fs.counts(some) == {"high": {"open": 2, "accepted": 1, "fixed": 0},
                               "medium": {"open": 0, "accepted": 0, "fixed": 0},
                               "low": {"open": 0, "accepted": 0, "fixed": 1}}


def test_equal_ids_are_numbered():
    some = [finding(x) for x in ("a", "b", "a", "a-2", "a")]
    fs.unique_ids(some)
    assert [f.id for f in some] == ["a", "b", "a-2", "a-2-2", "a-3"]


def test_an_accepted_finding_no_longer_blocks_and_says_why():
    some = [finding("DRC-a-1"), finding("DRC-a-2")]
    assert fs.apply(some, [decision("DRC-a-1")]) == []
    assert [f.blocks for f in some] == [False, True]
    assert some[0].status == "accepted"
    assert some[0].decision == {"decision": "accept", "reason": "Seen", "by": "someone", "date": "2026-12-31", "said": ""}


def test_a_finding_that_will_be_fixed_still_blocks():
    some = [finding("DRC-a-1")]
    fs.apply(some, [decision("DRC-a-1", word="fix")])
    assert some[0].blocks and some[0].decision["decision"] == "fix"


@pytest.mark.parametrize("now, holds", [
    ("Track of GND too close to pad 3 of U5: 0.12 mm, needs 0.2 mm", True),
    ("Pad 3 of U7 too close to track of GND: 0.12 mm, needs 0.2 mm", True),         # other words, another reference
    ("Track of GND too close to pad 3 of U5: 0.119 mm, needs 0.2 mm", False),
    ("Track of GND too close to pad 3 of U5: 0.12 mm, needs 0.25 mm", False)])
def test_an_acceptance_holds_as_long_as_the_finding_says_the_same_numbers(now, holds):
    then = "Track of GND too close to pad 3 of U5: 0.12 mm, needs 0.2 mm"
    some = [finding("DRC-a-1", title=now)]
    said = fs.apply(some, [decision("DRC-a-1", said=then)])
    assert (some[0].status == "accepted") == holds and len(said) == (not holds)
    assert holds or then in said[0] and now in said[0]
    some = [finding("DRC-a-1", title=now)]
    assert fs.apply(some, [decision("DRC-a-1")]) == [] and some[0].status == "accepted"     # accepted whatever it says
    fs.apply(some, [decision("DRC-a-1", said=then, word="fix")])
    assert some[0].decision["decision"] == "fix"


NETS = ["/GND", "MAINS", "/usb/USB_D", "/usb/USB_D+", "AGND", "Net-(D1-K)", "Net-(D7-K)", "Net-(D1-A)", "/A/OUT", "/B/OUT",
        "unconnected-(J1-Pad3)", "/VPP{slash}MCLR", "~{RST}", "D[0]", "IN-", "3V3", "+3V3"]
SAID = [                                                    # what was accepted, what it says now, and if that is the same
    ("Track of GND too close to track of USB_D+", "Track of USB_D+ too close to via of GND", True),
    ("Pad 1 of U5 is shorted to pad 2 of C1", "Pad 2 of C1 is shorted to pad 1 of U5", True),
    ("Track of GND too close to track of USB_D+", "Track of MAINS too close to track of USB_D+", False),
    ("Track of GND too close to track of USB_D+", "Track of GND too close to track of USB_D", False),
    ("Track of GND too close to track of USB_D+", "Track of AGND too close to track of USB_D+", False),
    ("Track of GND too close to track of USB_D+", "Track of GND too close to the edge of the board", True),
    ("Track of Net-(D1-K) too close to pad 3 of U5: 0.12 mm", "Track of Net-(D7-K) too close to pad 3 of U9: 0.12 mm", True),
    ("Track of Net-(D1-K) too close to pad 3 of U5", "Track of GND too close to pad 3 of U5", False),
    ("JP1 is on the board, and joins /A/OUT and GND", "JP1 is on the board, and joins /B/OUT and GND", False),
    ("Track of OUT, GND", "Track of GND; OUT (too close).", True), ("Via of MCLR too close", "Via of ~RST too close", False),
    ("Via of D[0]: 0.1 mm", "Via of IN-: 0.1 mm", False), ("Via of 3V3 too close", "Via of +3V3 too close", False),
    ("Track of GND: 0.12 mm", "Track of GND: 0.11 mm", False)]


@pytest.mark.parametrize("then, now, holds", SAID)
def test_an_acceptance_ends_when_the_finding_is_about_another_net(then, now, holds):
    """KiCad changes the order of the two items from run to run."""
    f = finding("DRC-a-1", title=now, nets=NETS)
    fs.apply([f], [decision("DRC-a-1", said=then)])
    assert (f.status == "accepted") == holds and (not holds or f.decision["said"] == then)


def test_a_note_is_accepted_as_it_was_written():
    def note(title, **more):
        return finding("N-1", source="note", title=title, **more)

    said = decision("N-1", said="Swap H1 for a bare hole")
    some = [note("Swap H1 for a bare hole")]
    assert fs.apply(some, [said]) == [] and some[0].status == "accepted" and some[0].decision["by"] == "someone"
    some = [note("The battery can catch fire")]
    assert "so it is open again" in fs.apply(some, [said])[0] and some[0].blocks
    some = [note("Swap H1 for a bare hole", status="fixed")]
    fs.apply(some, [said])
    assert some[0].status == "fixed", "what is fixed needs nobody to accept it"


def test_a_decision_about_a_finding_that_is_gone_is_named():
    some = [finding("DRC-a-1")]
    gone = "DRC-a-2: accepted in the notes, but not among the findings now"
    assert fs.apply(some, [decision("DRC-a-1", "DRC-a-2")]) == [gone]
    assert fs.apply([], [decision(*"abcde", word="fix")]) == [
        "a, b, c and 2 more: marked to be fixed in the notes, but not among the findings now"]


def test_a_finding_is_not_gone_if_nobody_looked():
    names = [decision(name) for name in ("DRC-a-1", "ERC-a-1", "PARITY-a-1", "check-outline", "N-1")]
    said = fs.apply([], names, looked={"erc", "check", "note", "study"})
    assert [s.split(":")[0] for s in said] == ["ERC-a-1", "check-outline", "N-1"]


def test_a_part_on_the_board_and_a_part_only_on_a_sheet_have_a_place():
    board = m.Board(Path("a.kicad_pcb"), layers=[m.Layer(name, "", "copper") for name in ("F.Cu", "In1.Cu", "B.Cu")])
    board.footprints = [m.Footprint("R1", x=5, y=5, side="back", pads=[m.Pad("1", x=4, y=5, layers=("B.Cu",))])]
    sheet = m.Sheet("a", symbols=[m.Symbol("R2", x=7, y=8, pins=[m.Pin("1", x=7, y=4)])])
    schematic = m.Schematic(Path("a.kicad_sch"), [m.Sheet("root"), sheet])
    r1, r2, nowhere = m.Part("R1", footprint=0), m.Part("R2", symbols=[(1, 0)]), m.Part("R3")
    assert fs.part_place(r1, board, schematic) == m.Place(5, 5, "B.Cu"), "without an outline: its own place"
    assert fs.part_place(r2, board, schematic) == fs.part_place(r2, None, schematic) == m.Place(7, 8, sheet=1)
    assert fs.pin_place(r1, "1", board, None) == m.Place(4, 5, "B.Cu")
    assert fs.pin_place(r2, "1", board, schematic) == m.Place(7, 4, sheet=1)
    assert fs.pin_place(r1, "9", board, schematic) is fs.part_place(nowhere, board, schematic) is None
    assert fs.part_place(r2, board, schematic, sheet=0) is None
