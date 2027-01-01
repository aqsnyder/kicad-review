"""What `kicad-review inspect` tells about a design."""
import json

import pytest
from sample import EVIL, changes, review

from kicad_review import diff, parts, tell
from kicad_review import model as m
from kicad_review.errors import ReviewError


def test_everything_can_be_written_as_json():
    data = json.loads(json.dumps(tell.everything(review())))
    board, sheets = data["board"], data["schematic"]["sheets"]
    assert board["size_mm"] == [60, 40] and board["box_mm"] == [10, 10, 70, 50] and board["vias"] == 2
    assert [x["name"] for x in board["copper_layers"]] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    assert board["copper_layers"][1]["title"].startswith("GND ")
    assert [s["path"] for s in sheets] == ["/", "/CH1/"] and sheets[0]["parts"] == ["R1", "R2"]
    assert [p["ref"] for p in data["parts"]] == ["R1", "R2", "U1", "H1"]
    assert [n["name"] for n in data["nets"]] == ["+3V3", "/CH1/OUT", "GND"]
    assert len(data["findings"]) == 7 and data["findings"][0]["decision"] is None
    assert data["findings"][0]["places"] == [{"x": 20, "y": 20, "layer": "F.Cu"}]
    assert [c["state"] for c in data["checked"]] == ["done", "done", "missing", "skipped"]
    assert data["studies"][0]["tables"][0]["rows"][0][:2] == ["VDD", "212 mV"]
    assert data["studies"][1]["out_of_date"] == ["the schematic"]
    assert "/secret/" not in json.dumps(data)


def test_one_part_with_its_pins():
    data = tell.everything(review(), parts=["U1"])
    assert [p["ref"] for p in data["parts"]] == ["U1"] and not {"nets", "studies", "checked"} & set(data)
    part = data["parts"][0]
    assert part["pins"][1] == {"number": "2", "name": "PA0", "net": "/CH1/OUT", "type": "output"}
    assert part["sheets"] == ["/CH1/"] and part["fitted"]
    assert part["board"] == {"x": 40, "y": 30, "angle": 0, "side": "front"}


def test_parts_by_the_beginning_of_their_names():
    assert [p["ref"] for p in tell.everything(review(), parts=["R*", "R1"])["parts"]] == ["R1", "R2"]


@pytest.mark.parametrize("name", ["OUT", "/CH1/OUT"])
def test_one_net_by_its_short_or_its_full_name(name):
    data = tell.everything(review(), nets=[name])
    net, = data["nets"]
    assert "parts" not in data and net["name"] == "/CH1/OUT"
    assert net["pins"] == [{"pin": "R1.2", "name": "", "type": "passive"}, {"pin": "R2.1", "name": "", "type": "passive"},
                           {"pin": "U1.2", "name": "PA0", "type": "output"}]
    assert net["board"]["tracks"] == 4 and net["board"]["vias"] == 1 and net["board"]["layers"] == ["F.Cu", "B.Cu"]
    assert net["board"]["widths_mm"] == [0.25, 0.3]


@pytest.mark.parametrize("way", ["/CH1/A{slash}~{B}", "/CH1/A/~{B}", "CH1/A/~B", "A/~B"])
def test_a_net_can_be_named_as_the_files_or_as_kicad_shows_it(way):
    r = review()
    r.nets["/CH1/A{slash}~{B}"] = "Default"
    data = tell.everything(r, nets=[way])
    assert [n["name"] for n in data["nets"]] == ["/CH1/A{slash}~{B}"] and "## /CH1/A/~B" in tell.summary(data)


def test_a_short_name_of_two_nets_gives_both():
    r = review()
    r.nets["/CH2/OUT"] = "Default"
    assert [n["name"] for n in tell.everything(r, nets=["OUT"])["nets"]] == ["/CH1/OUT", "/CH2/OUT"]


def test_nets_by_the_beginning_of_their_names():
    r = review()
    r.nets.update({"/CH2/OUT": "Default", "/OUT_2": "Default", "OUT*": "Default"})
    assert [n["name"] for n in tell.everything(r, nets=["OU*", "OUT_2"])["nets"]] == [
        "/CH1/OUT", "/CH2/OUT", "/OUT_2", "OUT*"]
    assert [n["name"] for n in tell.everything(r, nets=["OUT*"])["nets"]] == ["OUT*"]           # that is a name itself


def test_nets_that_only_the_board_has():
    r = review(nets={}, parts=[])
    r.board.tracks += [m.Track(name, "F.Cu", .2, [(1, 1), (2, 2)]) for name in ("TEST", "", "unconnected-(R9-Pad1)")]
    assert tell.names(r) == ["+3V3", "/CH1/OUT", "GND", "TEST"]


@pytest.mark.parametrize("more, said", [
    ({"parts": ["U9"]}, "no part U9 in this design$"), ({"parts": ["r2"]}, "no part r2 in this design. Is it R2.$"),
    ({"parts": ["X*"]}, "no part X. in this design$"), ({"parts": ["R1,R2"]}, "Give --part once for each name$"),
    ({"nets": ["ch1/out"]}, "no net ch1/out in this design. Is it /CH1/OUT.$"),
    ({"nets": ["OUTX"]}, "no net OUTX in this design. Is it /CH1/OUT.$"),
    ({"nets": ["NOPE*"]}, "no net NOPE. in this design$")])
def test_a_name_that_is_not_in_the_design_is_an_error(more, said):
    with pytest.raises(ReviewError, match=said):
        tell.everything(review(), **more)


def test_warnings_are_told_with_every_answer():
    """An answer about one net can be less certain too, for example if KiCad could not make its netlist."""
    for more in {}, {"parts": ["U1"]}, {"nets": ["GND"]}:
        data = tell.everything(review(), **more)
        assert data["warnings"][:2] == ["Keep in mind " + EVIL, "A note names X9 " + EVIL]
        assert len(data["warnings"]) == 4
        assert "- Note: Keep in mind" in tell.summary(data)


def test_the_sheets_name_the_parts_that_can_be_asked_for():
    r = review()
    some = r.schematic.sheets[0].symbols
    some[0].ref, some[2].ref, some[2].power = "#FLG01", "VCC", "global"     # KiCad calls its own power symbols "#PWR01"
    r.parts, r.findings = parts.join(None, r.schematic), []
    sheets = tell.everything(r)["schematic"]["sheets"]
    assert [x["parts"] for x in sheets] == [["R2", "VCC"], ["U1"]]
    for ref in "R2", "VCC", "U1":
        assert [p["ref"] for p in tell.everything(r, parts=[ref])["parts"]] == [ref]
    assert not any("parts" in x for x in tell.everything(r, nets=["GND"])["schematic"]["sheets"])


def test_what_has_changed_since_another_version():
    since = diff.Version("v1.0", "0123abcdef", "2026-12-24")
    some = [diff.Change("", "note", "In the old version: a sheet is missing."), *changes()]
    data = json.loads(json.dumps(tell.everything(review(), since=since, changes=some)))
    assert data["since"] == {"title": "v1.0 (commit 0123abc of 2026-12-24)", "name": "v1.0", "day": "2026-12-24",
                             "commit": "0123abcdef"}
    assert [c["title"] for c in data["changes"]] == [c.title for c in changes()]
    assert data["changes"][3] == {
        "group": "Parts", "kind": "changed", "title": "R1, R2", "lines": ["value: 4k7 to " + EVIL],
        "parts": ["R1", "R2"], "nets": [], "places": [{"x": 20, "y": 20}, {"x": 20, "y": 40}]}
    assert data["changes"][5]["places"] == [{"x": 75, "y": 70, "sheet": "/CH1/"}]
    assert data["warnings"][-1] == "In the old version: a sheet is missing."
    assert tell.summary(data).partition("\n\n## 6 changes ")[2].split("\n") == [
        "since v1.0 (commit 0123abc of 2026-12-24)", "", "Lengths are in mm, angles in degrees.", "",
        "### Connections", "", "- Net OUT: it was called PWM " + EVIL, "",
        "### Parts", "", "- gone: C9 100n: between +3V3 and GND", "- new: U1 MCU",
        "- R1, R2: value: 4k7 to " + EVIL, "",
        "### Rules", "", "- Which design rules are errors: clearance: error to ignore", "",
        "### Drawing of the schematic", "", "- Sheet CH1: 1 wire added"]


@pytest.mark.parametrize("more, titles", [
    ({"parts": ["R1"]}, ["R1, R2"]), ({"nets": ["OUT"]}, ["Net OUT"]), ({"parts": ["H1"]}, []),
    ({"parts": ["U*"], "nets": ["OUT"]}, ["Net OUT", "U1 MCU"])])
def test_only_the_changes_of_what_was_asked_for(more, titles):
    data = tell.everything(review(), **more, since=diff.Version("v1.0"), changes=changes())
    assert [c["title"] for c in data["changes"]] == titles
    title = f"## {len(titles)} change{'' if len(titles) == 1 else 's'} since v1.0 at these parts and nets"
    said = tell.summary(data).split("\n")
    assert title in said and ("Lengths are in mm, angles in degrees." in said) == bool(titles)
    assert "since" not in tell.everything(review(), **more)


def test_the_changes_alone_if_no_part_and_no_net_is_named():
    """The whole design beside them is a hundred times as long."""
    data = tell.everything(review(), since=diff.Version("v1.0"), changes=changes())
    assert set(data) == {"kicad_review", "name", "result", "board", "schematic", "since", "changes", "warnings"}
    assert not any("parts" in x for x in data["schematic"]["sheets"])
    more = tell.everything(review(), nets=["OUT"], since=diff.Version("v1.0"), changes=changes())
    assert set(more) - set(data) == {"nets", "findings"}


def test_a_finding_names_its_parts_pins_and_places():
    f = {x["id"]: x for x in tell.everything(review())["findings"]}["ERC-pin_not_connected-33333333"]
    assert f["parts"] == ["U1"] and f["pins"] == ["U1.4"] and f["places"] == [{"x": 110, "y": 64, "sheet": "/CH1/"}]


@pytest.mark.parametrize("more, accepted, found", [
    ({"parts": ["U1"]}, [], ["clearance-22222222", "VDD-drop", "pin_not_connected-33333333"]),
    ({"nets": ["+3V3"]}, [], ["clearance-11111111", "VDD-drop"]), ({"nets": ["GND"]}, [], []),
    ({"parts": ["R2", "H1"], "nets": ["GND"]}, ["silk_overlap-44444444"], ["check-hole-H1"])])
def test_what_was_found_about_a_part_or_a_net_comes_with_it(more, accepted, found):
    """For programs with what somebody has accepted, for people what is open."""
    data = tell.everything(review(), **more)
    ids = [f["id"] for f in data["findings"]]
    assert len(ids) == len(accepted + found) and all(map(str.endswith, ids, accepted + found))
    end = [f"- {f['severity']}: {f['title']} `{f['id']}`" for f in data["findings"][len(accepted):]] or ["None."]
    title = f"## {len(found)} open finding{'' if len(found) == 1 else 's'} about these parts and nets, without KiCad's "
    assert tell.summary(data).split("\n")[-len(end) - 2:] == [title + "own checks (`kicad-review check` runs them)", "",
                                                              *end]


def test_the_text_for_people():
    r = review()
    r.studies, r.board.layers[1].title, r.schematic.variants = r.studies[1:3], "GND", ["Cheap", "Full"]
    board = "- Board: sample.kicad_pcb, {} 4 copper layers (F.Cu, GND, In2.Cu, B.Cu), 1.6 mm thick, ENIG"
    text = tell.summary(tell.everything(r))
    assert text.startswith("\n".join([
        "# sample", "", board.format("rev B, 60 × 40 mm,"), "- Schematic: sample.kicad_sch, 2 sheets: sample, CH1",
        "- Variants: Cheap, Full", "- 4 parts, 3 of them fitted, and 3 nets",
        "- Study Input filter (kicad-spice): passed, out of date", "- Study Gate driver (kicad-spice): passed",
        "- Note: "]))
    assert text.endswith("\n- low: H1 has no net `check-hole-H1`") and "\n\n## 6 open findings, without" in text
    r.board.outlines, r.board.rev, r.schematic.variants, r.findings = [], "", [], []
    data = tell.everything(r)
    assert data["board"]["size_mm"] is data["board"]["box_mm"] is None
    assert board.format("no closed outline,") in tell.summary(data) and "Variants" not in tell.summary(data)
    assert tell.summary(data).endswith("(`kicad-review check` runs them)\n\nNone.")


NONE = "## 0 open findings about these parts and nets, without KiCad's own checks (`kicad-review check` runs them)"


def test_the_text_about_parts():
    r = review()
    r.parts[2].value, r.parts[2].description, r.parts[2].fields = "MCU", "A controller", {"MPN": "X-1", "Height": ""}
    r.parts.append(m.Part("X1", "Fiducial", datasheet="~", dnp=True, nobom=True))
    r.findings = []
    assert tell.summary(tell.everything(r, parts=["U1", "X1"])).partition("\n\n## ")[2].split("\n") == [
        "U1 MCU", "", "- SOIC-4", "- A controller", "- https://example.com/u1.pdf", "- MPN: X-1",
        "- on the front, x 40, y 30 mm, turned by 0°", "- on sheet /CH1/", "",
        "| Pin | Name | Net | Type |", "|---|---|---|---|", "| 1 | VDD | +3V3 | power_in |",
        "| 2 | PA0 | /CH1/OUT | output |", "| 3 | GND | GND | power_in |",
        "| 4 | NC | unconnected-(U1-NC-Pad4) | no_connect |", "",
        "## X1 Fiducial", "", "- no footprint, not fitted, not in the parts list", "- not on the board", "", NONE, "",
        "None."]


def test_the_text_about_nets():
    r = review(findings=[])
    r.nets["SPARE"] = ""
    assert tell.summary(tell.everything(r, nets=["GND", "+3V3", "SPARE"])).partition("\n\n## ")[2].split("\n") == [
        "GND", "", "- Class Default", "- Pins: R2.2, U1.3 GND (power_in)", "- no tracks", "- 1 via", "- zones on In1.Cu",
        "", "## +3V3", "", "- Class Power", "- Pins: R1.1, U1.1 VDD (power_in)",
        "- 2 tracks, 28 mm in all, 0.5 mm wide, on F.Cu", "",
        "## SPARE", "", "- Class Default", "- Pins: none", "- no tracks", "", NONE, "", "None."]


def test_a_bar_in_a_name_does_not_break_the_table():
    r = review()
    r.parts[2].pins[0] = ("1", "A|B", "+3V3", "power_in")
    assert "| 1 | A\\|B | +3V3 | power_in |" in tell.summary(tell.everything(r, parts=["U1"]))


def test_a_design_without_a_board_or_without_sheets():
    r = review(board=None, findings=[], studies=[])
    for p in r.parts:
        p.footprint = -1
    data = tell.everything(r)
    assert "board" not in data and "board" not in data["parts"][0] and "- Schematic:" in tell.summary(data)
    assert "\n- Class Default\n- Pins: R2.2, U1.3 GND (power_in)\n\n" in tell.summary(tell.everything(r, nets=["GND"]))
    r = review(schematic=None, findings=[], studies=[], parts=[m.Part("R1", footprint=0)])
    data = tell.everything(r, parts=["R1"])
    assert "schematic" not in data and data["parts"][0]["sheets"] == [] and "- not on" not in tell.summary(data)


def test_teardrops_are_no_zones():
    r = review(findings=[])
    r.board.zones.append(m.Zone("+3V3", "$teardrop_padvia$", ("F.Cu",), teardrop=True))
    assert "zones" not in tell.summary(tell.everything(r, nets=["+3V3"]))
