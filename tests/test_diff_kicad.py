"""The list of changes beside KiCad itself. A design that KiCad has only saved again has not changed. And KiCad 11
compares two files too: both must find the same.

kicad-review has its own comparison because KiCad 9 and 10 have none, and because KiCad's tells which items of a file
are others, not what that means for the design: that a pin is on another net, or that a part has another value on every
sheet."""
import json
import re
import shutil

import pytest

from conftest import CLI, MAJOR, kicad, needs_kicad
from kicad_review import diff, pcb, project, review
from kicad_review.kicad import KiCad

pytestmark = needs_kicad
compares = pytest.mark.skipif(MAJOR < 11, reason="KiCad 9 and 10 do not compare files")


@pytest.mark.skipif(MAJOR < 10, reason="KiCad 9 cannot save a design from the command line")
@pytest.mark.parametrize("name", ["tiny", "complex_hierarchy", "pic_programmer", "stickhub", "tiny_tapeout"])
def test_a_design_that_kicad_has_only_saved_again_has_not_changed(demo, tiny, name):
    """The small project is as KiCad 9 writes it, and some of the demos are older still."""
    folder = tiny if name == "tiny" else demo(name)
    before = shutil.copytree(folder, folder.with_name("before"))
    for file in [*folder.glob("*.kicad_pcb"), *folder.rglob("*.kicad_sch")]:
        kicad(file.suffix[-3:], "upgrade", "--force", file)
    some = diff.compare(*(review.make(project.find(x), check=False) for x in (before, folder)))
    assert {(c.group, c.kind) for c in some} <= {(diff.FILES, "changed")}
    assert name != "tiny" or some[0].lines[0].startswith(f"saved by KiCad {MAJOR}.0 now and by 9.0 then, but nothing")


def test_a_new_annotation_changes_no_connection(demo, demos):
    """Every part has the number of the next one of its kind, and KiCad calls most nets after a part. So the names of
    these nets are still there, but they are those of other nets."""
    old, new = demos / "pic_programmer", demo("pic_programmer")
    numbers, mark = {}, re.compile(r'(\((?:property "Reference"|reference) ")([A-Z]+)(\d+)"')
    for file in new.glob("*.kicad_sch"):
        for m in mark.finditer(file.read_text(encoding="utf-8")):
            numbers.setdefault(m[2], set()).add(int(m[3]))
    other = {kind: dict(zip(sorted(some), [*sorted(some)[1:], min(some)])) for kind, some in numbers.items()}
    for file in new.glob("*.kicad_sch"):
        text = file.read_text(encoding="utf-8")
        file.write_text(mark.sub(lambda m: f'{m[1]}{m[2]}{other[m[2]][int(m[3])]}"', text), encoding="utf-8")
    some = diff.compare(*(review.make(project.find(x), KiCad(CLI), check=False) for x in (old, new)))
    assert {c.group for c in some} == {diff.PARTS} and len(some) > 50
    assert all(line.startswith("reference: ") for c in some for line in c.lines)


@pytest.mark.skipif(MAJOR < 10, reason="KiCad 9 has neither of them")
def test_variants_and_holes_that_are_drilled_back_are_read_as_kicad_writes_them(tiny):
    board, before = tiny / "tiny.kicad_pcb", shutil.copytree(tiny, tiny.with_name("before"))
    text = board.read_text(encoding="utf-8").replace("(attr smd)", """(attr smd) (variant (name "Cheap") (dnp yes)
        (exclude_from_bom yes) (exclude_from_pos_files yes) (field (name "Value") (value "22k")))""", 1)
    text = text.replace("(drill 0.4)", """(drill 0.4) (backdrill (size 0.6) (layers "B.Cu" "F.Cu"))
        (front_post_machining counterbore (size 0.9) (depth 0.3)) (remove_unused_layers yes) (keep_end_layers yes)
        (padstack (mode front_inner_back) (layer "Inner" (size 0.6)) (layer "B.Cu" (size 0.7)))""")
    board.write_text(text, encoding="utf-8")
    kicad("pcb", "upgrade", "--force", board)
    some = diff.compare(*(review.make(project.find(x), check=False) for x in (before, tiny)))
    assert {c.title: c.lines for c in some} == {
        "R1 1k, on the board": [f"in the variant Cheap: {x}" for x in (
            "value: 1k to 22k", "fitted: yes to no", "in the parts list: yes to no",
            "in the placement file: yes to no")],
        "Vias": ["1 via: unused rings: kept to left out",
                 "1 via: padstack: none to mode front_inner_back, layer Inner size 0.6, layer B.Cu size 0.7",
                 "1 via: drilled back: no to size 0.6, layers B.Cu F.Cu",
                 "1 via: widened at the front: no to counterbore, size 0.9, depth 0.3"]}


def edit(file, *changes):
    """Change items of a KiCad file: (kind of item, a text that the first one meant holds, what makes its new text of
    the old one). Gives the ids of these items."""
    text, ids = file.read_text(encoding="utf-8"), []
    for kind, holds, new in changes:
        for m in re.finditer(r"\n\t\(" + kind + r"\b.*?\n\t\)", text, re.S):
            if holds in m[0]:
                ids.append(re.search(r'\(uuid "([^"]+)"\)', m[0])[1])
                text = text[:m.start()] + new(m[0]) + text[m.end():]
                break
        else:
            raise AssertionError(f"no {kind} holds {holds}")
    file.write_text(text, encoding="utf-8")
    return ids


def gone(text):
    return ""


def other(pattern, value):
    """Sets the first number or text behind the pattern; value may be a function of the number that was there."""
    def new(text):
        def put(m):
            return f"{m[1]}{value(float(m[2])) if callable(value) else value}"
        changed, n = re.subn(rf'({pattern})([^\s")]+)', put, text, count=1)
        assert n and changed != text
        return changed
    return new


@pytest.fixture
def versions(demo, demos):
    """The demo complex_hierarchy and a copy with one change of every kind: (old project, new project, the nets of the
    two tracks that were changed)."""
    old, new = demos / "complex_hierarchy", demo("complex_hierarchy")
    *_, removed, wider = edit(
        new / "complex_hierarchy.kicad_pcb",
        ("footprint", '"Reference" "C104"', other(r"\((?:translate|at) ", lambda x: x + 1)),
        ("footprint", '"Reference" "C101"', gone), ("gr_text", "Complex hierarchy", other(r'\(gr_text "', "NEW")),
        ("segment", '(layer "F.Cu")', gone), ("segment", '(layer "B.Cu")', other(r"\(width ", 0.9)))
    edit(new / "ampli_ht.kicad_sch", ("symbol", '"Reference" "R', other(r'"Value" "', "4K7")), ("wire", "", gone),
         ("label", "", other(r'\(label "', "NEWNAME")))
    nets = {t.uuid: t.net for t in pcb.read(old / "complex_hierarchy.kicad_pcb").tracks}
    return project.find(old), project.find(new), {nets[removed], nets[wider]}


def test_every_change_is_told_and_nothing_else(versions):
    """The nets have the names that each KiCad gives them in its netlist."""
    old, new, nets = versions
    told = {}
    for c in diff.compare(*(review.make(p, KiCad(CLI), check=False) for p in (old, new))):
        told.setdefault(c.group, []).append(c)
    first, *pins = told.pop(diff.CONNECTIONS)
    assert first.title == "Net NEWNAME, in the schematic" and len(first.nets) == 2                      # on two sheets
    assert pins and all(c.title.endswith(", in the schematic") for c in pins)                           # the wire
    assert {n for c in told.pop(diff.COPPER) for n in c.nets} == nets
    assert [c.lines[0].split(" to ")[-1] for c in told.pop(diff.PARTS)] == ["not on the board any more", "4K7"]
    assert {group: [c.lines[0] for c in some] for group, some in told.items()} == {
        diff.PLACEMENT: ["moved by 1 mm"], diff.BOARD: ["it was “Complex hierarchy Demo”"],
        diff.SCHEMATIC: ["1 wire removed"]}


def theirs(kind, old, new):
    return json.loads(kicad(kind, "diff", old, new, "--format", "json", ok=(0, 5)))["changes"]


@compares
def test_the_board(versions):
    old, new, nets = versions
    ours = diff.compare(review.make(old), review.make(new))
    said = theirs("pcb", old.board, new.board)
    moved = {(c["refdes"], c["kind"]) for c in said if c["typeName"] == "FOOTPRINT"}
    assert moved == {("C104", "modified"), ("C101", "removed")}
    assert [c.title.split()[0] for c in ours if c.group == diff.PLACEMENT] == ["C104"]
    assert [(c.kind, c.title.split()[0]) for c in ours if c.group == diff.PARTS
            and "board" in " ".join(c.lines)] == [("changed", "C101")]
    assert {c["refdes"] for c in said if c["typeName"] == "PCB_TRACK"} == nets
    assert {n for c in ours if c.group == diff.COPPER for n in c.nets} == nets
    assert sum(c["typeName"] == "PCB_TEXT" for c in said) == sum(c.group == diff.BOARD for c in ours) == 1


@compares
def test_the_schematic(versions):
    old, new, _ = versions
    ours = diff.compare(review.make(old), review.make(new))
    said = theirs("sch", old.schematic, new.schematic)
    values = {c["refdes"] for c in said if c["typeName"] == "SCH_SYMBOL"}
    told = [c for c in ours if c.group == diff.PARTS and any("4K7" in x for x in c.lines)]
    assert len(values) == 2 and values == {r for c in told for r in re.findall(r"[A-Z]+\d+", c.title)}
    drawing, = (c for c in ours if c.group == diff.SCHEMATIC)                   # both sheets in one row
    assert drawing.lines == ["1 wire removed", "1 label changed"] and len({p.sheet for p in drawing.places}) == 2
    assert sum(c["typeName"] == "SCH_LINE" for c in said) == sum(c["typeName"] == "SCH_LABEL" for c in said) == 2


@compares
def test_nothing_has_changed(versions):
    old, _, _ = versions
    assert theirs("pcb", old.board, old.board) == [] == diff.compare(review.make(old), review.make(old))
