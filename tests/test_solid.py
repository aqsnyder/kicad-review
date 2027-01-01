"""The shapes of the parts, read from KiCad's 3D export."""
import base64
import json
import struct
from array import array

import pytest

from kicad_review import model as m
from kicad_review import solid
from kicad_review.errors import ReviewError

CUBE = [(x, y, z) for x in (0, .002) for y in (0, .001) for z in (0, .004)]                  # metres: 2 x 1 x 4 mm, y up
SIDES = [0, 1, 3, 0, 3, 2, 4, 6, 7, 4, 7, 5, 0, 4, 5, 0, 5, 1, 2, 3, 7, 2, 7, 6, 0, 2, 6, 0, 6, 4, 1, 5, 7, 1, 7, 3]
TURNED = (0, .70710678, 0, .70710678)                                                       # a quarter turn round the height


def glb(*nodes, colour=(0.2122, 1, 0, 1), indices=SIDES):
    """A file like KiCad's: each node is (name, place in metres, turn) and gets a cube of its own."""
    places = array("f", (v for p in CUBE for v in p)).tobytes()
    order = array("H", indices).tobytes()
    scene = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}],
             "materials": [{"pbrMetallicRoughness": {"baseColorFactor": colour}}],
             "nodes": [{"children": [1 + 2 * i for i in range(len(nodes))]}], "meshes": [],
             "buffers": [{"byteLength": len(places + order)}],
             "bufferViews": [{"buffer": 0, "byteLength": len(places)},
                             {"buffer": 0, "byteOffset": len(places), "byteLength": len(order)}],
             "accessors": [{"bufferView": 0, "componentType": 5126, "count": len(CUBE), "type": "VEC3"},
                           {"bufferView": 1, "componentType": 5123, "count": len(indices), "type": "SCALAR"}]}
    for i, (name, place, turn) in enumerate(nodes):
        scene["nodes"] += [{"name": name, "translation": place, "rotation": turn, "children": [2 + 2 * i]},
                           {"mesh": i, "name": "=>[0:1:1:3]"}]
        scene["meshes"].append({"primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "material": 0}]})
    text = json.dumps(scene).encode()
    text += b" " * (-len(text) % 4)
    numbers = places + order + b"\0" * (-len(places + order) % 4)
    return b"".join([struct.pack("<4sII", b"glTF", 2, 28 + len(text) + len(numbers)),
                     struct.pack("<I4s", len(text), b"JSON"), text,
                     struct.pack("<I4s", len(numbers), b"BIN\0"), numbers])


def board(*parts):
    b = m.Board("x.kicad_pcb", thickness=1.6)
    b.footprints = [m.Footprint(ref, x=x, y=y, side=side, models=["a.step"]) for ref, x, y, side in parts]
    return b


def corners(shape, part):
    """The box of a part on the board, in mm: x, y (down) and z (up from the front)."""
    _, which, put = shape["parts"][part]
    points = []
    for _, low, step, places, _ in shape["models"][which]:
        numbers = array("H", base64.b64decode(places))
        for i in range(0, len(numbers), 3):
            p = [low[k] + numbers[i + k] * step[k] for k in range(3)] + [1]
            points.append([sum(put[r * 4 + k] * p[k] for k in range(4)) for r in range(3)])
    return [round(v, 2) for v in (*map(min, zip(*points)), *map(max, zip(*points)))]


def test_a_part_stands_where_its_footprint_is_and_on_the_front_face():
    s = solid.read(glb(("U1", (.1, .001595, .05), (0, 0, 0, 1))), board(("U1", 100, 50, "front")))
    assert corners(s, 0) == [100, 50, 0, 102, 54, 1]


def test_a_turned_part_turns_as_in_kicad():
    s = solid.read(glb(("U1", (.1, .001595, .05), TURNED)), board(("U1", 100, 50, "front")))
    assert corners(s, 0) == [100, 48, 0, 104, 50, 1]           # a quarter turn counter-clockwise, seen from the front


def on_a_back(x, z, lift=0.0):
    """The place and the turn of a model on the back: KiCad turns it round the axis to the right."""
    return "U2", (x, z - lift, .05), (1, 0, 0, 0)


def test_parts_stand_on_their_own_face_whatever_the_others_do():
    s = solid.read(glb(("U1", (.1, .006595, .05), (0, 0, 0, 1)), on_a_back(.2, -.000085), ), board(
        ("U1", 100, 50, "front"), ("U2", 200, 50, "back")))
    assert corners(s, 0)[2::3] == [5, 6]                                          # lifted by 5 mm, and it stays there
    assert corners(s, 1)[2::3] == [-2.6, -1.6]                                    # and this one hangs on the back


@pytest.mark.parametrize("copper, mask, front, back", [(.07, .01, .00156, -.00012), (.035, .02, .001575, -.000085),
                                                       (.035, None, .001615, -.000085)])
def test_the_copper_and_the_mask_of_the_board_count(copper, mask, front, back):
    b = board(("U1", 100, 50, "front"), ("U2", 200, 50, "back"))
    core = 1.6 - 2 * copper - 2 * (mask or 0)
    b.stack = [{"name": name, "thickness": v} for name, v in (("F.Mask", mask), ("F.Cu", copper), ("dielectric 1", core),
                                                             ("B.Cu", copper), ("B.Mask", mask)) if v]
    s = solid.read(glb(("U1", (.1, front, .05), (0, 0, 0, 1)), on_a_back(.2, back)), b)
    assert corners(s, 0)[2::3] == [0, 1] and corners(s, 1)[2::3] == [-2.6, -1.6]


def test_equal_models_are_kept_once():
    s = solid.read(glb(("R1", (.1, .001595, .05), (0, 0, 0, 1)), ("R2", (.2, .001595, .05), TURNED)),
                   board(("R1", 100, 50, "front"), ("R2", 200, 50, "front")))
    assert len(s["models"]) == 1 and [p[:2] for p in s["parts"]] == [[0, 0], [1, 0]]


def test_parts_with_one_reference_are_told_apart_by_their_place():
    s = solid.read(glb(("H", (.2, .001595, .05), (0, 0, 0, 1)), ("H", (.1, .001595, .05), (0, 0, 0, 1))),
                   board(("H", 100, 50, "front"), ("H", 200, 50, "front")))
    assert [p[0] for p in s["parts"]] == [1, 0]


def test_the_strength_of_light_becomes_a_colour_of_the_screen():
    s = solid.read(glb(("U1", (.1, .001595, .05), (0, 0, 0, 1))), board(("U1", 100, 50, "front")))
    assert s["models"][0][0][0] == "#7eff00"


def test_a_model_that_kicad_did_not_find_is_counted():
    s = solid.read(glb(("U1", (.1, .001595, .05), (0, 0, 0, 1))), board(("U1", 100, 50, "front"), ("U2", 1, 1, "front")))
    assert s["missing"] == 1


def test_an_export_without_any_model_gives_nothing():
    assert solid.read(glb(), board(("U1", 1, 1, "front"))) is None


@pytest.mark.parametrize("data", [b"", b"no glTF at all, but long enough", glb(("U1", (0, 0, 0), (0, 0, 0, 1)))[:-90]])
def test_a_damaged_export_is_said_in_one_line(data):
    with pytest.raises(ReviewError, match="3D export cannot be read"):
        solid.read(data, board(("U1", 1, 1, "front")))


def test_very_many_triangles_become_fewer_and_the_shape_stays():
    n = 120                                                                  # a wavy sheet of 28,800 triangles, 12 x 12 mm
    places = array("f", (v for i in range(n + 1) for j in range(n + 1) for v in (i / 10, j / 10, (i * j % 3) / 1000)))
    order = array("I", (v for i in range(n) for j in range(n) for a in [i * (n + 1) + j]
                        for v in (a, a + 1, a + n + 2, a, a + n + 2, a + n + 1)))
    new, less = solid._coarse(places, order, 0.5)
    assert len(less) < len(order) / 10
    for k in range(3):
        assert abs(max(new[k::3]) - max(places[k::3])) <= 0.5 and abs(min(new[k::3]) - min(places[k::3])) <= 0.5
