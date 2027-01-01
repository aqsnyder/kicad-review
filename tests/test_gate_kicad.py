"""`kicad-review check` with KiCad itself: the small project is right in KiCad 9, 10 and 11, and every change here makes it
wrong. test_gate.py has the rest, without KiCad."""
import json
import re

import pytest

from conftest import MAJOR, needs_kicad, read_page
from kicad_review import cli

pytestmark = needs_kicad


def change(file, old, new):
    """Replace a text that the file holds once."""
    text = file.read_text(encoding="utf-8")
    assert text.count(old) == 1, (text.count(old), old)
    file.write_text(text.replace(old, new), encoding="utf-8")


def tracks(folder, *some):
    """Add tracks to the board: (x1, y1, x2, y2, the number of its net) of each."""
    change(folder / "tiny.kicad_pcb", "\t(via ", "".join(
        f'\t(segment (start {a} {b}) (end {c} {d}) (width 0.25) (layer "F.Cu") (net {net}) '
        f'(uuid "11111111-0000-4000-8000-{n:012}"))\n' for n, (a, b, c, d, net) in enumerate(some, 1)) + "\t(via ")


@pytest.fixture
def check(tiny, capsys):
    """check(*options) gives (exit code, what the record says, stderr) for the small project."""
    def run(*options):
        code = cli.main(["check", str(tiny), "--json", *options])
        out, err = capsys.readouterr()
        print(err)                                          # what was not checked, and why: pytest shows it if a test fails
        return code, json.loads(out) if out else {}, err
    return run


def state(data, what):
    return next(c["state"] for c in data["checked"] if c["what"].startswith(what))


def test_what_is_right_passes(check, tiny):
    code, data, err = check()
    assert (code, err) == (0, ""), data
    assert state(data, "Design rules") == state(data, "Electrical rules") == state(data, "Board against") == "done"
    assert str(MAJOR) in json.dumps(data["checked"])


def test_a_missing_track_whose_rule_is_switched_off(check, tiny):
    board, pro = tiny / "tiny.kicad_pcb", tiny / "tiny.kicad_pro"
    text, settings = board.read_text(encoding="utf-8"), json.loads(pro.read_text(encoding="utf-8"))
    line = next(x for x in text.splitlines(True) if "(segment" in x and "(net 3)" in x)
    board.write_text(text.replace(line, ""), encoding="utf-8")
    settings.setdefault("board", {}).setdefault("design_settings", {})["rule_severities"] = {"unconnected_items": "ignore"}
    pro.write_text(json.dumps(settings), encoding="utf-8")
    code, data, _ = check()
    assert code == 1 and [f["id"] for f in data["findings"] if f["blocks"]] == ["DRC-off-unconnected_items"]


def test_a_track_that_is_missing(check, tiny):
    board = tiny / "tiny.kicad_pcb"
    text = board.read_text(encoding="utf-8")
    line = next(x for x in text.splitlines(True) if "(segment" in x and "(net 3)" in x)
    board.write_text(text.replace(line, ""), encoding="utf-8")
    code, data, _ = check()
    assert code == 1 and any(f["rule"] == "unconnected_items" and f["blocks"] for f in data["findings"])


def test_a_short_circuit_behind_a_clearance_that_is_too_small(check, tiny):
    """A track of ground goes past pad 1 of R1 and across the one to the LED. KiCad 10 and 11 stop at its first error."""
    tracks(tiny, (117.825, 106.27, 111, 104.7, 1), (112.825, 104, 114.5, 105.9, 3))
    change(tiny / "tiny.kicad_pro", '"lib_footprint_issues"', '"clearance": "warning", "lib_footprint_issues"')
    code, data, _ = check()
    assert code == 1 and [f["rule"] for f in data["findings"] if f["blocks"]] == ["tracks_crossing"]


def test_two_lines_that_are_left_over_in_the_outline_are_one_finding(check, tiny):
    """KiCad names each of them."""
    change(tiny / "tiny.kicad_pcb", "\t(via ", "".join(
        f'\t(gr_line (start {x} 99) (end {x} 100) (stroke (width 0.05) (type default)) (layer "Edge.Cuts") '
        f'(uuid "11111111-0000-4000-8000-{x:012}"))\n' for x in (101, 121)) + "\t(via ")
    code, data, _ = check()
    assert code == 1 and [f["title"] for f in data["findings"] if f["rule"] == "invalid_outline"] == \
        ["The outline of the board is not closed: 4 loose ends"]


def test_a_pin_that_nothing_is_joined_to(check, tiny):
    sheet = tiny / "light.kicad_sch"
    text = sheet.read_text(encoding="utf-8")
    line = next(x for x in text.splitlines(True) if "(wire" in x and "66.04 50.8" in x)
    sheet.write_text(text.replace(line, ""), encoding="utf-8")
    code, data, _ = check()
    assert code == 1 and any(f["source"] == "erc" and f["blocks"] for f in data["findings"])


def test_a_part_that_is_only_in_the_schematic(check, tiny):
    board = tiny / "tiny.kicad_pcb"
    text = board.read_text(encoding="utf-8")
    start = text.index('\t(footprint "Tiny:LED_0603"')
    board.write_text(text[:start] + text[text.index("\n\t)", start) + 4:], encoding="utf-8")
    code, data, _ = check()
    assert code == 1 and any(f["source"] == "parity" and "D1" in f["title"] + f["text"] for f in data["findings"])


@pytest.mark.skipif(MAJOR < 11, reason="KiCad 9 and 10 check the default variant only")
def test_the_board_is_compared_in_the_variant_that_is_reviewed(check, tiny):
    """Here the sheet does not fit R1 in the variant, and the board has not heard of that."""
    change(tiny / "light.kicad_sch", '(reference "R1")', '(reference "R1") (variant (name "Cheap") (dnp yes))')
    first = '(footprint "Tiny:R_0603"'
    change(tiny / "tiny.kicad_pcb", first, f'(variants (variant (name "Cheap"))) {first}')

    def found(*options):
        return [f["rule"] for f in check(*options)[1]["findings"] if f["source"] == "parity"]
    assert found() == [] and found("--variant", "Cheap") == ["footprint_symbol_mismatch"]


@pytest.mark.skipif(MAJOR < 10, reason="KiCad 9 knows no design variants")
def test_a_board_that_was_not_updated_since_a_variant_was_drawn(check, tiny):
    """KiCad 11 refuses to check a variant that the board file does not list, so the default one is checked as before."""
    change(tiny / "light.kicad_sch", '(reference "R1")', '(reference "R1") (variant (name "Cheap") (dnp yes))')
    code, data, text = check("--variant", "Cheap")
    assert code == 0, text
    assert any("run for the default variant" in row["text"] for row in data["checked"] if "DRC" in row["what"])


def test_custom_rules_are_checked(check, tiny):
    (tiny / "tiny.kicad_dru").write_text(
        '(version 1)\n(rule "wide" (constraint track_width (min 5mm)) (condition "A.NetName == \'/VIN\'"))\n',
        encoding="utf-8")
    code, data, _ = check()
    assert code == 1 and any(f["rule"] == "track_width" for f in data["findings"])


CROSSING = (110, 104, 110, 102, 2), (110, 102, 114, 102, 2), (114, 102, 114, 105, 2)    # the supply, over the LED's net


@pytest.mark.parametrize("said", [
    "(constraint clearance (min 0mm))", "(constraint clearance (min 0.2mm)) (severity ignore)",
    "(constraint clearance (min 0.2mm)) (severity exclusion)",
    "(constraint clearance (min 0.2mm)) (severity warning)", "(constraint clearance (max 1mm))",
    "(constraint physical_clearance (min 0mm)) (severity ignore)"])
def test_tracks_that_cross_block_whatever_the_custom_rules_say(check, tiny, said):
    """With some rules KiCad does not see them. Then the rule itself is a finding, and else it is none."""
    tracks(tiny, *CROSSING)
    (tiny / "tiny.kicad_dru").write_text(f'(version 1)\n(rule "quiet" {said})\n', encoding="utf-8")
    code, data, _ = check()
    assert code == 1 and [f["rule"] for f in data["findings"] if f["blocks"]] in (["off"], ["tracks_crossing"])


def test_tracks_that_cross_block_if_their_net_class_has_no_clearance(check, tiny):
    tracks(tiny, *CROSSING)
    change(tiny / "tiny.kicad_pro", '"min_clearance": 0.2', '"min_clearance": 0')
    change(tiny / "tiny.kicad_pro", '"clearance": 0.2', '"clearance": 0')
    code, data, _ = check()
    assert code == 1 and [f["rule"] for f in data["findings"] if f["blocks"]] == ["tracks_crossing" if MAJOR == 9 else "off"]


def test_outputs_that_are_joined_are_named_if_the_project_allows_them(check, tiny):
    """KiCad asks the Pin Conflicts Map of the project, and is silent about what it allows."""
    sheet, pro = tiny / "light.kicad_sch", tiny / "tiny.kicad_pro"
    sheet.write_text(sheet.read_text(encoding="utf-8").replace("(pin passive", "(pin output"), encoding="utf-8")
    code, data, _ = check()
    assert code == 1 and {f["rule"] for f in data["findings"] if f["blocks"]} == {"pin_to_pin"}
    settings = json.loads(pro.read_text(encoding="utf-8"))
    settings["erc"] = {**settings.get("erc", {}), "pin_map": [[0] * 12] * 12}
    pro.write_text(json.dumps(settings), encoding="utf-8")
    code, data, _ = check()
    assert code == 0 and any("lets pins be joined" in c["text"] for c in data["checked"])


@pytest.mark.parametrize("mistake", [
    '(rule "wrong" (constraint tracc_width (min 0.1mm)))', '(rule "wrong" (constraint track_width (min 0.1mm))',
    pytest.param('(rule "wrong" (constraint track_width (min 0.1mm)) (condition "A.NetNam == \'/VIN\'"))',
                 marks=pytest.mark.skipif(MAJOR == 9, reason="KiCad 9 takes a misspelt property for an empty one"))])
def test_custom_rules_with_a_mistake(check, tiny, mistake):
    """KiCad 9 and 10 leave rules out because of it and do not say so."""
    (tiny / "tiny.kicad_dru").write_text(
        f'(version 1)\n(rule "good" (constraint track_width (min 0.1mm)))\n{mistake}\n', encoding="utf-8")
    code, data, err = check()
    assert code == 2 and len(err.splitlines()) == 1 and ("tiny.kicad_dru" in err or "custom design rules" in err), err


def test_a_sheet_that_is_missing(check, tiny):
    (tiny / "light.kicad_sch").unlink()
    code, _, err = check()
    assert code == 2 and "light.kicad_sch" in err and len(err.splitlines()) == 1


def test_a_sheet_that_kicad_cannot_read(check, tiny):
    """KiCad goes on without a word, as if nothing were on it."""
    change(tiny / "light.kicad_sch", "(version 2025", "(version 2099")
    code, data, err = check()
    assert code == 2 and "light.kicad_sch" in err and len(err.splitlines()) == 1, err


def test_a_board_of_a_newer_kicad(check, tiny):
    change(tiny / "tiny.kicad_pcb", "(version 20241229)", "(version 20990101)")
    code, _, err = check()
    assert code == 2 and len(err.splitlines()) == 1, err


@pytest.mark.parametrize("program", ["nosuch-kicad-cli", "python3"])
def test_a_program_that_is_not_kicad(check, program):
    code, data, err = check("--kicad-cli", program)
    assert code == 2 and len(err.splitlines()) == 1 and program in err, err


def test_the_page_is_drawn_by_kicad(tiny, capsys):
    assert cli.main(["build", str(tiny), "--json"]) == 0
    out, err = capsys.readouterr()
    assert err == "" and json.loads(out)["drawn_by"] == "kicad"
    data = read_page((tiny / "tiny_review.html").read_text(encoding="utf-8"))
    assert data["drawn"] == "kicad" and data["result"] == "pass"
    assert not re.search(r"tiny-?\d*/tiny", json.dumps(data))           # the folder is in no part of it


def test_a_track_in_a_zone_of_another_net_is_a_short_circuit(check, tiny):
    """KiCad calls it a clearance of 0, and the project only warns of clearances."""
    change(tiny / "tiny.kicad_pcb", "\t(via ", '\t(segment (start 105 103.73) (end 112 103.73) (width 0.25) (layer "B.Cu") '
           '(net 2) (uuid "11111111-0000-4000-8000-000000000001"))\n\t(via ')
    change(tiny / "tiny.kicad_pro", '"lib_footprint_issues"', '"clearance": "warning", "lib_footprint_issues"')
    code, data, _ = check()
    assert code == 1 and any(f["rule"] == "clearance" and f["blocks"] for f in data["findings"])


@pytest.mark.skipif(MAJOR < 10, reason="KiCad 9 knows no design variants")
def test_a_part_that_only_one_variant_wants_on_the_board(check, tiny):
    sheet, board = tiny / "light.kicad_sch", tiny / "tiny.kicad_pcb"
    text = sheet.read_text(encoding="utf-8")
    start = text.rindex("(on_board yes)", 0, text.index('(property "Reference" "D1"'))
    sheet.write_text(text[:start] + "(on_board no)" + text[start + 14:], encoding="utf-8")
    change(sheet, '(reference "D1")', '(reference "D1") (variant (name "Full") (on_board yes))')
    text = board.read_text(encoding="utf-8")
    start = text.rindex("\t(footprint ", 0, text.index('"Reference" "D1"'))
    board.write_text(text[:start] + text[text.index("\n\t)", start) + 4:], encoding="utf-8")
    assert check()[0] == 0
    code, data, _ = check("--variant", "Full")
    assert code == 1 and [f["title"] for f in data["findings"] if f["blocks"]] == \
        ["D1 (green) is in the schematic, but not on the board"]
