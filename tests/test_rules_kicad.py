"""KiCad's reports as findings, with the KiCad that is here: of all its demo boards, and of one that is broken on
purpose. And the checks of our own on the same boards."""
import functools
import json
import math
import re
import shutil
from pathlib import Path

import pytest
from conftest import DEMOS, MAJOR, demo_boards, kicad, needs_kicad

from kicad_review import checks, nets, pcb, rules, schematic
from kicad_review.errors import ReviewError
from kicad_review.parts import join

pytestmark = needs_kicad
DRC = "pcb", "drc", "--format", "json", "--severity-all", "--schematic-parity", "--all-track-errors"
ERC = "sch", "erc", "--format", "json", "--severity-all"
WITH_SHEETS = [name for name in demo_boards() if (DEMOS / name).with_suffix(".kicad_sch").is_file()]


@pytest.fixture(scope="module")
def look(tmp_path_factory):
    """look(name, "drc") gives KiCad's report of a demo, and the file it is of. Each report is made only once."""
    folder = tmp_path_factory.mktemp("demos")

    @functools.cache
    def one(name, kind, *more):
        here, name = folder / Path(name).parent, Path(name).name
        if not here.is_dir():
            shutil.copytree(DEMOS / here.relative_to(folder), here, copy_function=shutil.copyfile,
                            ignore=shutil.ignore_patterns("*.step", "*.stp", "*.wrl", "*.html"))
        file, to = here / f"{name}{'.kicad_pcb' if kind == 'drc' else '.kicad_sch'}", folder / f"{name}{more}.json"
        kicad(*(DRC if kind == "drc" else ERC), *more, "-o", to, file)
        assert rules.fits(rules.load(to, kind), file, kind) == ""
        return rules.load(to, kind), file
    return one


# ---------------------------------------------------------------- all demo boards
@pytest.mark.parametrize("name", demo_boards())
def test_everything_in_a_design_rule_report_is_found_on_the_board(name, look):
    report, file = look(name, "drc")
    board = pcb.read(file)
    known, entries = rules._Board(board, [], 1).by_id, rules.items(report, "drc")
    lost = [i["description"] for v in entries for i in v["items"] if i["uuid"] not in known]
    assert len(lost) <= .01 * len(entries), lost[:5]

    found = [f for f in rules.drc(report, board, join(board, None)) if not f.id.endswith("-more")]
    assert len(found) == len(entries) == len({f.id for f in found})
    without_items = ("missing_footprint", "connection_width", "isolated_copper")
    assert not [f.title for f in found if not f.places and f.rule not in without_items]
    assert not [f.title for f in found if re.search(r"actual [-<\d]|/home/", f.title)]


@pytest.mark.parametrize("name", WITH_SHEETS)
def test_everything_in_an_electrical_rule_report_is_found_on_its_sheet_where_kicad_says(name, look):
    report, file = look(name, "erc")
    sheets = schematic.read(file)
    know = rules._Sheets(report, sheets, [])
    for listed in report["sheets"]:
        numbers = [n for n, sheet in enumerate(sheets.sheets) if sheet.ids == listed["uuid_path"]]
        assert numbers, listed["path"]
        for v in listed["violations"]:
            uses = [i for item in v["items"] for i in know.uses(item, numbers)]
            assert len(uses) >= len(v["items"]) and all(i.thing for i in uses), v
            for x, i in ((i.thing, i) for i in uses if i.kind != "mark"):       # a mark is a "no connect" flag
                at = (x.x1, x.y1) if i.kind == "wire" else x.box[:2] if i.kind == "box" else (x.x, x.y)
                assert math.dist(at, (i.x, i.y)) < .02, v
            assert MAJOR < 11 or {*numbers} & {i.sheet for i in uses}, v    # the other item may be on another sheet

    found = rules.erc(report, sheets, join(None, sheets))
    assert len(found) == len(rules.items(report, "erc")) == len({f.id for f in found})
    assert all(f.places and all(p.sheet >= 0 for p in f.places) for f in found)


@pytest.mark.skipif(MAJOR < 11, reason="KiCad 11 is the first to say where a violation is")
def test_our_places_are_where_kicad_11_puts_its_markers(look):
    """They are what a review with KiCad 9 or 10 shows. KiCad marks one end of a gap, and we the middle of it."""
    off = {}
    for name in demo_boards():
        report, file = look(name, "drc")
        marked = [v for v in report["violations"] if v["type"] not in ("connection_width", "isolated_copper")]
        without = [{k: x for k, x in v.items() if k not in ("pos", "layer")} for v in marked]
        for v, f in zip(marked, rules.drc({**report, "violations": without}, pcb.read(file), []), strict=False):
            marker = v["pos"]["x"], v["pos"]["y"]
            off.setdefault(v["type"], []).append(min(math.dist(marker, (p.x, p.y)) for p in f.places))
    for rule, some in off.items():
        most = sorted(some)[int(len(some) * .9)]
        assert most < (4 if rule == "courtyards_overlap" else 2), (rule, len(some), most)


# ---------------------------------------------------------------- one demo, asked in other ways
def test_inches_and_mils_give_the_same_findings_as_millimetres(look):
    def seen(*units):
        report, file = look("interf_u/interf_u", "drc", *units)
        return [(f.id, [(p.layer, p.x, p.y) for p in f.places]) for f in rules.drc(report, pcb.read(file), [])]

    mm = seen()
    for unit in ("in", "mils"):
        other = seen("--units", unit)
        assert [name for name, _ in other] == [name for name, _ in mm] and mm
        for (_, some), (_, others) in zip(mm, other):
            assert [x[0] for x in some] == [x[0] for x in others]
            assert all(math.dist(x[1:], y[1:]) < .01 for x, y in zip(some, others, strict=True))


def test_a_report_as_text_is_refused(demo):
    folder = demo("interf_u")
    for kind, command, file in (("drc", "pcb", "interf_u.kicad_pcb"), ("erc", "sch", "interf_u.kicad_sch")):
        kicad(command, kind, "-o", folder / "report.rpt", folder / file)
        with pytest.raises(ReviewError, match="is a report as text, and only JSON can be read"):
            rules.load(folder / "report.rpt", kind)


def test_rules_that_a_project_switches_off_are_named(demo):
    folder = demo("interf_u")
    pro = folder / "interf_u.kicad_pro"
    settings = json.loads(pro.read_text(encoding="utf-8"))
    settings["board"]["design_settings"].setdefault("rule_severities", {})["silk_overlap"] = "ignore"
    settings.setdefault("erc", {}).setdefault("rule_severities", {})["pin_not_driven"] = "ignore"
    pro.write_text(json.dumps(settings), encoding="utf-8")
    for kind, ending, rule, words in (
            ("drc", "kicad_pcb", "silk_overlap", "Silkscreen clearance"),
            ("erc", "kicad_sch", "pin_not_driven", "Input pin not driven by any Output pins")):
        kicad(*(DRC if kind == "drc" else ERC), "-o", folder / "report.json", folder / f"interf_u.{ending}")
        report = rules.load(folder / "report.json", kind)
        assert not [v for v in rules.items(report, kind) if v["type"] == rule]
        assert ("ignored_checks" in report) == (MAJOR > 9)
        assert words in rules.switched_off(report, settings, kind)
        assert rules.switched_off(report, settings, kind, usual=True), "KiCad leaves some off in every project"


def test_the_demos_have_the_pin_map_of_a_new_project():
    maps = [json.loads(file.read_text(encoding="utf-8"))["erc"]["pin_map"] for file in DEMOS.rglob("*.kicad_pro")]
    assert {tuple("".join(map(str, row)) for row in rows) for rows in maps} == {rules.PIN_MAP}


# ---------------------------------------------------------------- what KiCad calls by another name on every run
def test_the_missing_connections_of_a_board_are_the_same_on_every_run(demo):
    """Of the pads, vias and tracks that end at one point KiCad 9 and 10 name any."""
    file, runs = demo("multichannel") / "multichannel_mixer-unrouted.kicad_pcb", []
    for n in range(4):
        kicad("pcb", "drc", "--format", "json", "--severity-all", "-o", file.with_name(f"{n}.json"), file)
        report, board = rules.load(file.with_name(f"{n}.json"), "drc"), pcb.read(file)
        runs.append({(f.id, f.title) for f in rules.drc(report, board, join(board, None)) if f.rule == "unconnected_items"})
    assert len(runs[0]) > 100 and all(run == runs[0] for run in runs)


def test_the_nets_of_teardrops_are_named_although_kicad_makes_them_anew(demo):
    """KiCad 10 and 11 do so with a board that they have saved."""
    file = demo("complex_hierarchy") / "complex_hierarchy.kicad_pcb"
    if MAJOR > 9:
        kicad("pcb", "upgrade", "--force", file)
    settings = json.loads(file.with_suffix(".kicad_pro").read_text(encoding="utf-8"))
    settings["board"]["design_settings"]["rules"]["min_clearance"] = .9
    file.with_suffix(".kicad_pro").write_text(json.dumps(settings), encoding="utf-8")
    kicad(*DRC, "-o", file.with_name("drc.json"), file)
    board, report = pcb.read(file), rules.load(file.with_name("drc.json"), "drc")
    know, near = rules._Board(board, [], 1), []
    for v in report["violations"]:
        found = know.items(v)
        if v["type"] == "clearance" and "eardrop" in v["items"][1]["description"]:
            near.append(abs(rules._tightest(know, v, *found)[0] - float(re.search(r"actual (\S+)", v["description"])[1])))
            assert " [" + found[1].net.replace("{slash}", "/") + "] on " in found[1].text
    assert len(near) > 12 and max(near) < .01, "measured from the teardrop that KiCad has measured from"


# ---------------------------------------------------------------- a board that is not what its schematic says
def test_every_difference_between_a_board_and_its_schematic_is_said_in_plain_words(demo):
    """The same words, ids and places in KiCad 9, 10 and 11, which do not all write the same."""
    file = demo("interf_u") / "interf_u.kicad_pcb"
    text = file.read_text(encoding="utf-8")
    footprints = re.findall(r"\n\t\(footprint .*?\n\t\)", text, re.S)
    blocks = {re.search(r'"Reference" "([^"]*)"', x)[1]: x for x in footprints}
    net = re.compile(r'\(net (?:\d+ )?"[^"]*"\)')
    one, other = net.findall(blocks["C3"])[:2]
    for ref, new in {
            "R1": "",
            "C1": blocks["C1"] + re.sub(r'\(uuid "....', '(uuid "ffff', blocks["C1"]),
            "C2": blocks["C2"].replace('(pad "1"', '(pad "7"'),
            "C3": blocks["C3"].replace(one, other),
            "C4": net.sub("", blocks["C4"], 1),
            "C5": blocks["C5"].replace('"Value" "', '"Value" "X'),
            "U1": re.sub(r'\n\t\t\(path "[^"]*"\)', "", blocks["U1"]).replace('"U1"', '"X99"')}.items():
        text = text.replace(blocks[ref], new)
    file.write_text(text, encoding="utf-8")
    kicad(*DRC, "-o", file.with_name("drc.json"), file)

    board, sheets = pcb.read(file), schematic.read(file.with_suffix(".kicad_sch"))
    nets.connect(sheets, None, board)
    parts = join(board, sheets)
    found = rules.drc(rules.load(file.with_name("drc.json"), "drc"), board, parts, sheets)
    parity = {f.title: f for f in found if f.source == "parity" and "has the footprint" not in f.title}
    blocks = {
        "R1 (100K) is in the schematic, but not on the board", "U1 (74LS245) is in the schematic, but not on the board",
        "Pin 1 of C2 has no pad on the board. In the schematic it is on Net-(U9-P/A3)",
        "Pin 1 of C3 is on Net-(C3-Pad1) in the schematic, but on GND on the board",
        "Pin 1 of C4 is on VCC in the schematic, but joined to nothing on the board",
        "X99 (74LS245) is on the board, but not in the schematic, and joins 20 nets"}
    assert {title for title, f in parity.items() if f.blocks} == blocks
    assert {title for title, f in parity.items() if not f.blocks} == {
        "Pad 7 of C2 has no pin in the schematic", "More than one part on the board is called C1",
        "C5 has the value X47uF on the board, but 47uF in the schematic"}
    assert parity["R1 (100K) is in the schematic, but not on the board"].id == "PARITY-missing_footprint-67126f23"
    for title in blocks:
        ref, = (parts[i].ref for i in parity[title].parts)
        assert f"{ref} " in title and [p.sheet >= 0 for p in parity[title].places] in (
            [[False]] if ref == "X99" else [[True], [False, True]])
    alone = [f for f in checks.run(board, sheets, parts) if f.rule in ("missing", "extra", "net")]
    again, = [f for f in alone if f.title.startswith("C1 ")]            # KiCad only warns of the name
    assert again.title == "C1 (47uF) is on the board more than once, but only once in the schematic, and joins GND and VCC"
    assert {f.title: (f.severity, f.parts, f.pins, f.places) for f in alone if f is not again} == {
        title: (f.severity, f.parts, f.pins, f.places) for title, f in parity.items() if f.blocks}
    both = [f for f in checks.run(board, sheets, parts, known=found) if f.blocks and f.source in ("parity", "check")]
    assert [(f.id, f.title) for f in both] == [(f.id, f.title) for f in alone], "with KiCad as without it"
    assert [f.id for f in both if f.source == "check"] == [again.id]


@pytest.mark.parametrize("name", [x for x in WITH_SHEETS if x.startswith(("cm5", "openair", "complex"))])
def test_our_own_comparison_with_the_schematic_finds_what_kicad_finds(name, look):
    """With the names of the nets that this tool gives, so that it also works without a KiCad."""
    report, file = look(name, "drc")
    board, sheets = pcb.read(file), schematic.read(file.with_suffix(".kicad_sch"))
    nets.connect(sheets, None, board)
    parts = join(board, sheets)
    kicads = {f.title for f in rules.drc(report, board, parts, sheets) if f.source == "parity" and f.blocks}
    ours = {f.title for f in checks.run(board, sheets, parts) if f.rule in ("missing", "extra", "net")}
    only_ours = {"Pin M1 of J701 has no pad on the board. In the schematic it is on GND"} if MAJOR > 10 else set()
    assert ours - kicads == (only_ours if "CM5" in name else set()) and kicads <= ours
    assert bool(ours) == (not name.startswith("complex"))


def test_a_pin_without_a_pad_is_found_although_kicad_11_says_nothing_if_the_library_has_no_such_pad(tiny):
    """That is how the wrong footprint looks."""
    file = tiny / "tiny.kicad_pcb"
    text = re.sub(r'\n.*\(pad "2" .*(?=\n\t\t\(embedded_fonts no\)\n\t\)\n\t\(footprint "Tiny:LED)', "",
                  file.read_text(encoding="utf-8"))
    file.write_text(text, encoding="utf-8")
    (tiny / "Tiny.pretty").mkdir()
    (tiny / "Tiny.pretty/R_0603.kicad_mod").write_text(
        '(footprint "R_0603" (version 20241229) (generator "pcbnew") (layer "F.Cu")\n'
        '(pad "1" smd rect (at -0.825 0) (size 0.8 0.95) (layers "F.Cu" "F.Mask" "F.Paste")))', encoding="utf-8")
    (tiny / "fp-lib-table").write_text('(fp_lib_table (version 7) (lib (name "Tiny") (type "KiCad") (options "") '
                                       '(descr "") (uri "${KIPRJMOD}/Tiny.pretty")))', encoding="utf-8")
    kicad(*DRC, "-o", tiny / "drc.json", file)
    board, sheets = pcb.read(file), schematic.read(file.with_suffix(".kicad_sch"))
    nets.connect(sheets, None, board)
    parts = join(board, sheets)
    found = rules.drc(rules.load(tiny / "drc.json", "drc"), board, parts, sheets)
    assert len([f for f in found if f.blocks]) == (MAJOR < 11)
    f, = [f for f in checks.run(board, sheets, parts, known=found) if f.blocks]
    assert f.title == "Pin 2 of R1 has no pad on the board. In the schematic it is on LED_A"


def test_a_sheet_that_kicad_cannot_read_blocks_although_kicad_says_nothing(demo):
    """It lists the sheets that use the file as if nothing were wrong on them."""
    folder = demo("complex_hierarchy")
    file, name = folder / "ampli_ht.kicad_sch", folder / "complex_hierarchy"
    file.write_text(re.sub(r"\(version \d+\)", "(version 20990101)", file.read_text(encoding="utf-8"), count=1),
                    encoding="utf-8")
    kicad(*DRC, "-o", folder / "drc.json", name.with_suffix(".kicad_pcb"))
    kicad(*ERC, "-o", folder / "erc.json", name.with_suffix(".kicad_sch"))
    board, sheets = pcb.read(name.with_suffix(".kicad_pcb")), schematic.read(name.with_suffix(".kicad_sch"))
    report, parts = rules.load(folder / "erc.json", "erc"), join(board, sheets)
    assert [len(x["violations"]) for x in report["sheets"]][1:] == [0, 0]
    newer = [f.title for f in rules.erc(report, sheets, parts) if f.blocks and f.rule == "sheet_left_out"]
    assert len(newer) == (MAJOR < 11) and all("cannot read ampli_ht.kicad_sch" in title for title in newer)

    lost = [f for f in rules.drc(rules.load(folder / "drc.json", "drc"), board, parts, sheets)
            if f.title.startswith("KiCad does not find ")]
    there = [p for p in parts if p.footprint >= 0 and any(s > 0 for s, _ in p.symbols)]
    assert len(lost) == len(there) > 20 and all(f.blocks for f in lost)


# ---------------------------------------------------------------- the checks of our own
def ours(name, change=lambda board: None):
    """What our own checks find on a demo board: {rule: [finding, ...]}."""
    board, out = pcb.read((DEMOS / name).with_suffix(".kicad_pcb")), {}
    change(board)
    for f in checks.run(board, None, join(board, None)):
        out.setdefault(f.rule, []).append(f)
    return out


def test_our_checks_block_none_of_the_demo_boards():
    """They are finished, so it would be a false alarm. Only one is meant to be unfinished, and has parts beside it."""
    for name in demo_boards():
        found = ours(name)
        assert not [f.title for some in found.values() for f in some if f.blocks], name
        assert ("outside" in found) == name.endswith("mixer-unrouted"), name


def test_supply_pins_without_a_capacitor_are_the_right_ones():
    """Measured by hand on the video board: 39 of its 63 supply pins are further than 8 mm from one."""
    board = pcb.read(DEMOS / "video/video.kicad_pcb")
    assert checks.checked(board, None, join(board, None))[1].text.endswith("63 supply pins of 19 parts")
    assert sum(len(f.pins) for f in ours("video/video")["capacitor"]) == 39
    assert len(ours("pic_programmer/pic_programmer")["capacitor"]) == 5 and "capacitor" not in ours("stickhub/StickHub")


def test_mounting_holes_and_connectors_are_the_right_ones():
    def named(name, rule):
        return {f.id.removeprefix(f"check-{rule}-") for f in ours(name, thicker).get(rule, [])}

    def thicker(board):
        board.thickness = 3.2
    assert named("ecc83/ecc83-pp", "hole") == {"P5", "P6", "P7", "P8"} and not named("video/video", "hole")
    assert named("ecc83/ecc83-pp", "thick") == {"P1", "P2", "P3", "P4"}
    assert named("interf_u/interf_u", "thick") == {"P1"}
    assert named("royalblue54L_feather/RoyalBlue54L-Feather", "thick") == {"J1", "J2"}


def test_a_text_variable_without_a_value_is_an_error_of_kicads_own_in_a_text(demo):
    """The reason why checks.py does not look for them there."""
    folder = demo("ecc83")
    for kind, ending, text in (("drc", "kicad_pcb", '(gr_text "${NOBODY} 1" (at 120 90) (layer "Dwgs.User")'),
                               ("erc", "kicad_sch", '(text "${NOBODY} 1" (at 50 50 0)')):
        file = folder / f"ecc83-pp.{ending}"
        words = file.read_text(encoding="utf-8").rstrip()
        file.write_text(f"{words[:-1]}{text} (effects (font (size 1 1)))))\n", encoding="utf-8")
        kicad(*(DRC if kind == "drc" else ERC), "-o", folder / "report.json", file)
        report = rules.load(folder / "report.json", kind)
        assert [v["severity"] for v in rules.items(report, kind) if v["type"] == "unresolved_variable"] == ["error"]


def test_a_text_variable_without_a_value_is_found_where_kicad_is_silent(demo):
    """That is in a label, and before KiCad 11 also in the title block of every sheet but the first."""
    folder = demo("complex_hierarchy")
    file = folder / "ampli_ht.kicad_sch"
    words = file.read_text(encoding="utf-8")
    file.write_text(words.replace('(rev "1")', '(rev "${REV}")', 1).replace('(label "', '(label "${RAIL}', 1),
                    encoding="utf-8")
    kicad(*ERC, "-o", folder / "report.json", folder / "complex_hierarchy.kicad_sch")
    report = rules.load(folder / "report.json", "erc")
    said = [v for v in rules.items(report, "erc") if v["type"] == "unresolved_variable"]
    assert "RAIL" not in json.dumps(said) and bool(said) == (MAJOR > 10)
    found = checks.run(None, schematic.read(folder / "complex_hierarchy.kicad_sch"), [])
    assert [(f.id, [p.sheet for p in f.places]) for f in found] == [
        ("check-variable-REV", [1, 2]), ("check-variable-RAIL", [1, 2])]


def test_a_missing_sheet_file_is_found(demo):
    """KiCad 10 and 11 check the other sheets and do not say a word about it."""
    folder = demo("complex_hierarchy")
    (folder / "ampli_ht.kicad_sch").unlink()
    f, = checks.run(None, schematic.read(folder / "complex_hierarchy.kicad_sch"), [])
    assert f.id == "check-sheet-ampli_ht_kicad_sch" and len(f.places) == 2 and f.blocks
