"""The files copied from the sister tools: they are unchanged, and the one that is written anew works like its
original."""
import hashlib
import json
import random
from pathlib import Path

import pytest

from kicad_review.copied.kicad_physics import board

COPIED = Path(board.__file__).parents[1]
SOURCES = json.loads((COPIED / "SOURCES.json").read_text(encoding="utf-8"))
OURS = {"kicad_physics/geometry.py"}
SISTERS = Path(__file__).parents[2]                    # where the sister repositories lie, if they lie beside this one


@pytest.mark.parametrize("source", SOURCES, ids=[s["file"] for s in SOURCES])
def test_a_copied_file_is_as_it_was_when_it_was_copied(source):
    text = (COPIED / source["file"]).read_text(encoding="utf-8")       # with "\n" line ends, also on Windows
    assert hashlib.sha256(text.encode()).hexdigest() == source["sha256"]


@pytest.mark.parametrize("source", SOURCES, ids=[s["file"] for s in SOURCES])
def test_a_copied_file_is_the_one_of_the_sister_tool(source):
    original = SISTERS / source["repository"].rsplit("/", 1)[1] / source["path"]
    if not original.is_file():
        pytest.skip("the sister repository is not beside this one")
    assert (COPIED / source["file"]).read_text(encoding="utf-8") == original.read_text(encoding="utf-8"), (
        "the sister tool has another version of it: copy it again and renew SOURCES.json")


def test_every_copied_file_has_its_source():
    files = {p.relative_to(COPIED).as_posix() for p in COPIED.rglob("*.py") if p.name != "__init__.py"}
    assert files == {s["file"] for s in SOURCES} | OURS


# ---------------------------------------------------------------- lands that are left out
LAYERS = ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")


def off(ends=True, poured=()):
    """The setting of a via or a hole with no land where nothing joins it. ends: it keeps the first and the last."""
    return (f'(remove_unused_layers yes) (keep_end_layers {"yes" if ends else "no"}) '
            f'(zone_layer_connections {" ".join(map(json.dumps, poured))})')


def via(x, y, more="", bottom="B.Cu", net="A"):
    return f'(via (at {x} {y}) (size 0.6) (drill 0.3) (layers "F.Cu" "{bottom}") {more} (net "{net}"))'


def track(x, y, to_x, to_y, layer="In1.Cu", net="A"):
    return f'(segment (start {x} {y}) (end {to_x} {to_y}) (width 0.2) (layer "{layer}") (net "{net}"))'


def pad(shape, x, y, w, h, angle=0, more="", net="A"):
    return (f'(footprint "a:b" (layer "F.Cu") (at {x} {y}) (property "Reference" "J{x:g}/{y:g}") '
            f'(pad "1" thru_hole {shape} (at 0 0 {angle}) (size {w} {h}) (drill {min(w, h) / 2}) (layers "*.Cu") '
            f'(net "{net}") {more}))')


def write(path, items):
    layers = " ".join(f'({i} "{name}" signal)' for i, name in enumerate(LAYERS))
    path.write_text(f'(kicad_pcb (version 20260206) (layers {layers})\n' + "\n".join(items) + ")", encoding="utf-8")
    return path


def bare(reader, path):
    """{place: the layers on which a pad or a via has no land}."""
    b = reader.load(path)
    return {(o.x, o.y): o.bare for o in b.vias + b.all_pads()}


def test_a_land_is_left_out_where_nothing_joins_it(tmp_path):
    found = bare(board, write(tmp_path / "a.kicad_pcb", [
        via(1, 0), via(2, 0, off()), via(3, 0, off(ends=False)), track(3, 0, 3, 5, "F.Cu"),
        via(4, 0, off(poured=["In2.Cu"])), via(5, 0, "(start_end_only yes)"), track(5, 0, 5, 5),
        via(7, 0, off(), bottom="In2.Cu"), track(7, 0, 7, 5), via(8, 0, off()), track(8, 0, 8, 5, net="B"),
        via(9, 0, off()), track(9.4, 0, 9.4, 5)]))
    both = "In1.Cu", "In2.Cu"
    assert found == {(1, 0): (), (2, 0): both, (3, 0): (*both, "B.Cu"), (4, 0): ("In1.Cu",), (5, 0): both, (7, 0): (),
                     (8, 0): both, (9, 0): both}       # the last track reaches the land and not the hole


def test_a_pad_or_a_via_that_touches_another_joins_it_on_each_layer(tmp_path):
    found = bare(board, write(tmp_path / "a.kicad_pcb", [
        via(1, 0, off()), via(1.5, 0), via(4, 0, off()), via(4.5, 0, bottom="In1.Cu"), via(7, 0, off()), via(7.7, 0),
        pad("oval", 10, 0, 3, 1, 90, off()), pad("rect", 10, 2.4, 1, 2), pad("roundrect", 20, 0, 2, 2, 45, off()),
        track(21.3, -5, 21.3, 5), track(30, 0, 35, 0), pad("circle", 32, 0.2, 2, 2, 0, off())]))
    assert [found[k] for k in ((1, 0), (4, 0), (7, 0), (10, 0), (20, 0), (32, 0.2))] == [
        (), ("In2.Cu",), ("In1.Cu", "In2.Cu"), (), ("In1.Cu", "In2.Cu"), ("In2.Cu",)]


def test_our_rules_for_lands_give_what_those_of_kicad_physics_give(tmp_path, monkeypatch):
    pytest.importorskip("shapely")
    if (SISTERS / "kicad-physics" / "src").is_dir():
        monkeypatch.syspath_prepend(SISTERS / "kicad-physics" / "src")
    original = pytest.importorskip("kicad_physics.board")
    rng, items = random.Random(1), []
    for i in range(400):
        x, y = (round(rng.uniform(0, 30), 3) for _ in "xy")
        more = off(rng.random() < 0.5, [q for q in LAYERS if rng.random() < 0.1]) if rng.random() < 0.7 else ""
        net, angle, size = rng.choice("AB"), rng.choice((0, 90, 30, 137.5)), rng.choice(((1, 1), (1.6, 0.8), (0.6, 2)))
        kind = rng.choice(("via", "track", "circle", "oval", "rect", "roundrect", "custom"))
        if kind == "via":
            items.append(via(x, y, more, rng.choice(LAYERS[1:]), net))
        elif kind == "track":
            items.append(track(x, y, round(x + rng.uniform(-3, 3), 3), round(y + rng.uniform(-3, 3), 3),
                               rng.choice(LAYERS), net))
        else:
            if kind == "roundrect":
                more += f" (roundrect_rratio {rng.choice((0, 0.2, 0.5))})"
            elif kind == "custom":
                more += (f' (options (anchor {rng.choice(("rect", "circle"))})) (primitives '
                         "(gr_line (start 0 0) (end 1 1) (width 0.2)) "
                         "(gr_poly (pts (xy 0 0) (xy 0 -1.5) (xy 0.7 -1)) (width 0.1) (fill yes)))")
            items.append(pad(kind, x, y, *size, angle, more, net))
    file = write(tmp_path / "a.kicad_pcb", items)
    ours = bare(board, file)
    assert ours == bare(original, file)
    assert len(set(ours.values())) > 8         # it did try many cases
