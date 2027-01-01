"""The shapes of the parts for the view in space, from the GLB file that KiCad exports.

KiCad puts the 3D models of all parts into one file (binary glTF: a JSON text and one block of numbers). It holds a node
for each model of each part, named after the part, with its place and turn; below it are the triangles, every face of a
body on its own. Here the faces of one colour become one body, equal models are kept once however many parts use them,
and places become whole numbers of 16 bits. A model with very many triangles loses its finest details.

    {"models": [[[colour, from, step, places, order], ...], ...],
     "parts": [[footprint, model, [12 numbers: x y z axes and the origin, by rows]], ...],
     "missing": how many parts name a model that KiCad did not find}

`from` and `step` turn a place (three whole numbers) into millimetres in the model's own frame, and the 12 numbers put
that on the board: x and y as in the board's file (y down), z from the front face of the board upwards.
"""
import base64
import hashlib
import json
import struct
from array import array

from .errors import ReviewError

MOST = 500_000                  # triangles in one page
GRIDS = (0.02, 0.05, 0.1, 0.2)  # mm: how coarse a model may get to stay below that
AIR = 0.05                      # mm: KiCad puts every model this far off the copper it stands on
COPPER, MASK = 0.035, 0.01      # mm: what KiCad takes for a board whose file does not say how it is built up


def read(data, board):
    """The shapes of a GLB file made by kicad.KiCad.glb(), or None if it holds none."""
    try:
        return _read(data, board)
    except (KeyError, IndexError, TypeError, ValueError, struct.error) as e:
        raise ReviewError(f"KiCad's 3D export cannot be read: {type(e).__name__} {e}") from None


def _read(data, board):
    scene, numbers = _chunks(data)
    refs = {}
    for i, fp in enumerate(board.footprints):
        refs.setdefault(fp.ref, []).append(i)
    models, known, parts = [], {}, []
    for name, node, turn, origin in (_place(node) for node in _tops(scene)):
        some = refs.get(name)
        if not some:
            continue
        fp = min(some, key=lambda i: abs(board.footprints[i].x - origin[0]) + abs(board.footprints[i].y - origin[1]))
        bodies = _bodies(scene, numbers, node)
        key = hashlib.sha256(repr([(c, t.tobytes(), o.tobytes()) for c, t, o in bodies]).encode()).digest()
        if key not in known:
            known[key] = len(models)
            models.append(bodies)
        parts.append([fp, known[key], turn, origin])
    if not parts:
        return None
    front, back = _faces(board)
    zero = {"front": front, "back": back + board.thickness}
    shown = {fp for fp, *_ in parts}
    for fp, _, _, origin in parts:
        origin[2] -= zero[board.footprints[fp].side]
    return {"models": [[_pack(*b) for b in model] for model in _thin(models)],
            "parts": [[fp, model, [round(v, 5) for row, at in zip(turn, origin) for v in (*row, at)]]
                      for fp, model, turn, origin in parts],
            "missing": sum(1 for i, f in enumerate(board.footprints) if f.models and i not in shown)}


def _chunks(data):
    """(the JSON, the numbers) of a binary glTF file."""
    magic, version, _ = struct.unpack_from("<4sII", data)
    if magic != b"glTF" or version != 2:
        raise ValueError("it is not binary glTF 2")
    size, kind = struct.unpack_from("<I4s", data, 12)
    scene = json.loads(data[20:20 + size].decode("utf-8", "replace"))
    return scene, data[28 + size:]


def _tops(scene):
    """The nodes of the parts: those right below the root."""
    for root in scene["scenes"][scene.get("scene", 0)].get("nodes", []):
        yield from (scene["nodes"][i] for i in scene["nodes"][root].get("children", []))


def _matrix(node):
    """[[3 numbers for the axes and 1 for the origin] for x, y, z] of a node in its parent's frame."""
    if "matrix" in node:
        m = node["matrix"]
        return [[m[c * 4 + r] for c in range(4)] for r in range(3)]
    x, y, z, w = node.get("rotation", (0, 0, 0, 1))
    s, t = node.get("scale", (1, 1, 1)), node.get("translation", (0, 0, 0))
    turn = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]
    return [[*(turn[r][c] * s[c] for c in range(3)), t[r]] for r in range(3)]


def _times(a, b):
    return [[sum(a[r][k] * b[k][c] for k in range(3)) + (a[r][3] if c == 3 else 0) for c in range(4)] for r in range(3)]


def _place(node):
    """(name, node, axes, origin): glTF has y up and z to the front, in metres; the board x right, y down, z up, in mm."""
    x, up, down = _matrix(node)
    rows = (x, down, up)
    return node.get("name", ""), node, [r[:3] for r in rows], [r[3] * 1000 for r in rows]


def _bodies(scene, numbers, top):
    """[(colour, triangles, order)] of a part's model: all faces of one colour together, in mm, in its own frame."""
    out = {}

    def walk(node, frame):
        for face in scene["meshes"][node["mesh"]]["primitives"] if "mesh" in node else []:
            if face.get("mode", 4) != 4 or "indices" not in face:
                continue
            places, order = out.setdefault(_colour(scene, face), (array("f"), array("I")))
            first = len(places) // 3
            raw = _numbers(scene, numbers, face["attributes"]["POSITION"])
            for i in range(0, len(raw), 3):
                p = (*raw[i:i + 3], 1)
                places.extend(sum(row[k] * p[k] for k in range(4)) * 1000 for row in frame)
            order.extend(first + i for i in _numbers(scene, numbers, face["indices"]))
        for i in node.get("children", []):
            child = scene["nodes"][i]
            walk(child, _times(frame, _matrix(child)))

    walk({k: v for k, v in top.items() if k in ("mesh", "children")}, [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]])
    return [(colour, places, order) for colour, (places, order) in out.items() if order]


def _numbers(scene, numbers, which):
    a = scene["accessors"][which]
    view = scene["bufferViews"][a["bufferView"]]
    kind = {5120: "b", 5121: "B", 5122: "h", 5123: "H", 5125: "I", 5126: "f"}[a["componentType"]]
    out = array(kind)
    wide = {"SCALAR": 1, "VEC3": 3}[a["type"]]
    if view.get("byteStride", wide * out.itemsize) != wide * out.itemsize:
        raise ValueError("its numbers are not packed closely")
    start = view.get("byteOffset", 0) + a.get("byteOffset", 0)
    out.frombytes(numbers[start:start + a["count"] * wide * out.itemsize])
    if len(out) != a["count"] * wide:
        raise ValueError("it is cut off")
    return out


def _colour(scene, face):
    """glTF holds the strength of light, a screen wants it with its own curve."""
    base = scene["materials"][face["material"]].get("pbrMetallicRoughness", {}).get("baseColorFactor", (0.6, 0.6, 0.6)) \
        if "material" in face else (0.6, 0.6, 0.6)
    return "#" + "".join(f"{round(255 * max(0, min(1, v)) ** (1 / 2.2)):02x}" for v in base[:3])


def _faces(board):
    """The heights in KiCad's file of a model that stands on the front and of one on the back. Its zero is where the core
    of the board ends and the copper of the back begins. (Measured with KiCad 9, 10 and 11.)"""
    thick = {layer["name"]: layer["thickness"] for layer in board.stack}
    front, back = (thick.get(f"{side}.Cu", COPPER) for side in "FB")
    mask = sum(v for name, v in thick.items() if name.endswith(".Mask")) if thick else 2 * MASK
    return board.thickness - mask - back + AIR, -back - AIR


def _thin(models):
    """The models, the largest of them coarser until all together have at most MOST triangles."""
    models, size = list(models), lambda m: sum(len(order) for _, _, order in m) // 3
    for grid in GRIDS:
        for i in sorted(range(len(models)), key=lambda i: -size(models[i])):
            if sum(map(size, models)) <= MOST:
                return models
            models[i] = [(c, *_coarse(places, order, grid)) for c, places, order in models[i]]
    return models


def _coarse(places, order, grid):
    """All points moved to a grid. Triangles that lose their area are left out, and so are repeated ones."""
    at = [tuple(round(v / grid) for v in places[i:i + 3]) for i in range(0, len(places), 3)]
    number, seen, out = {}, set(), array("I")
    for i in range(0, len(order), 3):
        three = [at[k] for k in order[i:i + 3]]
        if len(set(three)) == 3 and frozenset(three) not in seen:
            seen.add(frozenset(three))
            out.extend(number.setdefault(p, len(number)) for p in three)
    return array("f", (v * grid for p in number for v in p)), out


def _pack(colour, places, order):
    """[colour, from, step, places, order] with 16 bit numbers, every point once."""
    low = [min(places[k::3]) for k in range(3)]
    step = [(max(places[k::3]) - low[k]) / 65535 or 1e-6 for k in range(3)]
    whole = [[round((v - low[k]) / step[k]) for v in places[k::3]] for k in range(3)]
    number, out, use = {}, [], []
    for p in zip(*whole):
        use.append(number.setdefault(p, len(number)))
    for i in range(0, len(order), 3):
        three = [use[k] for k in order[i:i + 3]]
        if len(set(three)) == 3:
            out += three
    points = array("H", (v for p in number for v in p))
    return [colour, [round(v, 5) for v in low], [float(f"{v:.6g}") for v in step], _text(points),
            _text(array("I" if len(number) > 65535 else "H", out))]


def _text(numbers):
    return base64.b64encode(numbers.tobytes()).decode()
