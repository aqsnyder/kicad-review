"""Turn a review into the data of its page.

The browser gets one object. What is large in it (the board, the sheets, the pictures) is packed: places are whole
micrometres, and nets, parts, layers and sheets are numbers into their lists. `assets/js/20-data.js` unpacks it, and is the
only other place that knows the order of the packed fields:

    checked   [what, state, text, 1 if needed, the findings that come from it: [source] or ["study", tool, name]]
    nets      [name, short name, class, 1 if it is KiCad's name for a pin joined to nothing] and, if KiCad shows the name
              in another way, that: "/VPP/MCLR" for "/VPP{slash}MCLR"; number 0 is "no net"
    parts     {ref, value, lib, description, datasheet, fields, dnp, nobom, fp, syms, pins}
              fp: its footprint's number or -1; syms: [[sheet, number of the symbol on it], ...];
              pins: [[number, name, net, type], ...]
    board     box [x0, y0, x1, y1]; outlines and cutouts [[x, y, x, y, ...], ...]; thickness; stack; mask, silk (colours)
              lengths {net: how long its tracks are together, in mm}
              layers  [name, title, kind, side, colour, number of its picture or -1], copper first, from top to bottom
              fps     [part, x, y, angle, 1 on the back, [body x, y, ...]]
              pads    [footprint, number, net, [copper layers], kind, x, y, [shapes]]
              holes   [x, y, width, height, angle, 1 if plated]
              tracks  [net, layer, width, x1, y1, x2, y2] or, for an arc, [.., x1, y1, middle x, y, x2, y2]
              vias    [net, x, y, size, drill, first layer, last layer, kind]
              zones   [net, name, [layers], 1 if filled or 2 if a teardrop, what it forbids or 0, [outline],
                       [[layer, [x, y, ...]], ...]]
              drawn   [net, layer, [shapes], text]
              shape   ["c", x, y, radius], ["o", x1, y1, x2, y2, width] or ["p", x, y, x, y, ...]
    sheets    {name, path, page, file, title, up, size, picture, syms, power, wires, labels, boxes}
              syms    [part, unit, x0, y0, x1, y1, [[number, net, x, y], ...]]
              power   [net, text, x0, y0, x1, y1]
              wires   [net, x1, y1, x2, y2, bundle]
              labels  [net, kind, text, x0, y0, x1, y1, bundle]; a flag without a net class, for parts only, is left out
              boxes   [sheet it opens or -1, name, x0, y0, x1, y1, [[net, text, x0, y0, x1, y1, bundle], ...]]
              bundle  [what it is, [its nets]], such as ["bus D[0..1]", [4, 5]], of a bus, of what is on it and of a net
                      class flag on the border of a rule area; 0 of everything else
    solid     the 3D shapes as in solid.py; not there without KiCad
    changes   {since, rows}: rows [[group, kind, title, [lines], places, parts, nets], ...]; kind is added, removed or
              changed, or note (without a group) for what there is to know about the other version
    findings  {id, source, rule, group, severity, title, text, advice, places, parts, pins, nets, status, decision, study,
              note}; places [[x, y, layer or -1, sheet or -1], ...]
    notes     what the notes file holds besides the notes, which are findings: {file, exists, board, check, decisions, seen,
              messages}, and order: the ids of the notes as they stand there. keys and needs: KEYS and NEEDS of notes.py, by
              which the page reads such a file. A page that was saved with its notes in it has also now (their present
              state) and copied (when)
    pictures  as in picture.py, with simple: 1 if KiCad did not draw it
"""
import base64
import datetime
import hashlib
import io

from . import __version__, curves
from .notes import KEYS, NEEDS
from .project import read_file
from .text import readable, short, unconnected

try:
    from PIL import Image
except ImportError:
    Image = None

FORMAT = 2
HEAVY = ("board", "sheets", "pictures", "solid", "changes")     # packed into the compressed part of the page
MASKS = {"green": "#0b5d35", "red": "#a3201f", "blue": "#123f8c", "black": "#1b1d21", "white": "#e9ebee",
         "yellow": "#c9a40c", "purple": "#4a1f6e", "matte black": "#222428", "matte green": "#0e5a38"}
WIDE = 1800                 # pixels of the longer side of a study's picture
LARGEST = 20_000_000        # bytes of its file
PNG = b"\x89PNG\r\n\x1a\n"                                     # how that starts
SILKS = {"white": "#f2f2ea", "black": "#17181b", "yellow": "#e8d44d"}


def um(mm):
    return round(mm * 1000)


def flat(points):
    return [um(v) for p in points for v in p]


def shape(s):
    if s[0] == "circle":
        return ["c", *map(um, s[1:])]
    if s[0] == "oval":
        return ["o", *map(um, s[1:])]
    return ["p", *flat(s[1])]


def colour(name, table, default):
    """KiCad's name of a mask or silkscreen colour, or its own "#RRGGBBAA", as a colour of the page."""
    if name.startswith("#"):
        return name[:7]
    return table.get(name.lower(), default)


class Nets:
    """Every net once, with its number. Number 0 is "no net"."""

    def __init__(self, classes):
        self.classes, self.rows, self._at = classes, [["", "", "", 0]], {"": 0}

    def __call__(self, name):
        if name not in self._at:
            self._at[name] = len(self.rows)
            row, shown = [name, short(name), self.classes.get(name, ""), int(unconnected(name))], readable(name)
            self.rows.append(row if shown == name else [*row, shown])
        return self._at[name]


def make(review, pictures=None, since="", changes=()):
    """The page's data. pictures: {by, layers: {layer name: picture}, sheets: [picture of each sheet or None], solid: what
    solid.read gives}. since: the name of the version it was compared with, changes: what diff.compare found."""
    pictures = pictures or {}
    nets, drawn = Nets(review.nets), []

    def picture(p):
        if p is None:
            return -1
        drawn.append(p)
        return len(drawn) - 1

    def place(p):
        return [um(p.x), um(p.y), layers.get(p.layer, -1), p.sheet]

    layers = {x.name: i for i, x in enumerate(review.board.layers)} if review.board else {}
    owner = {fp: i for i, p in enumerate(review.parts) for fp in [p.footprint] if fp >= 0}
    symbol = {tuple(s): i for i, p in enumerate(review.parts) for s in p.symbols}
    b, s = review.board, review.schematic
    title = b if b and (b.title or b.rev) or not s or not s.sheets else s.sheets[0]
    data = {
        "format": FORMAT, "tool": __version__, "made": now(), "name": review.project.name, "key": key(review),
        "title": title.title if title else "", "rev": title.rev if title else "", "date": title.date if title else "",
        "company": title.company if title else "",
        "files": files(review), "git": review.git, "kicad": review.kicad.version if review.kicad else "",
        "drawn": pictures.get("by", "simple"), "result": review.result,
        "checked": [[c.what, c.state, c.text, int(c.needed), list(c.key)] for c in review.checked],
        "warnings": review.project.warnings,
        "unread": (b.notes if b else []) + (s.notes if s else []) + ([f"the sheet file {f} is missing" for f in s.missing]
                                                                     if s else []),
        "variants": s.variants if s else {}, "variant": review.variant,
        "parts": [part(p, nets) for p in review.parts],
        "board": board(b, nets, owner, pictures.get("layers", {}), picture) if b else None,
        "sheets": [sheet(x, i, nets, symbol, pictures.get("sheets", []), picture) for i, x in enumerate(s.sheets)]
        if s else [],
        "notes": notes(review),
        "studies": [study(x, place, review.parts, nets) for x in review.studies],
        "findings": [finding(f, place, nets) for f in review.findings],
    }
    if pictures.get("solid"):
        data["solid"] = pictures["solid"]
    if since:
        data["changes"] = {"since": since, "rows": [
            [c.group, c.kind, c.title, c.lines, [place(q) for q in c.places], c.parts, [nets(n) for n in c.nets]]
            for c in changes]}
    data["nets"], data["pictures"] = nets.rows, drawn
    return data


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def key(review):
    """Tells this project from another one of the same name: the notes that a browser keeps go by it. It is made from the id
    of the root sheet, which need not be the first page, without a schematic from that of the part with the first reference,
    because a new part gets a later one. Both stay when the project is worked on."""
    if review.schematic and review.schematic.sheets:
        sheets, root = review.schematic.sheets, review.schematic.path.name
        one = next((s for s in sheets if s.up < 0 and s.file == root), sheets[0]).ids
    else:
        parts = [(not f.ref, f.ref, f.uuid) for f in review.board.footprints if f.uuid] if review.board else []
        one = min(parts, default=("",))[-1]
    return hashlib.sha256(f"{review.project.name} {one}".encode()).hexdigest()[:12]


def files(review):
    out = []
    if review.board:
        out.append({"what": "board", "file": review.board.path.name, "sha256": review.board.sha256})
    if review.schematic:
        out.append({"what": "schematic", "file": review.schematic.path.name, "sha256": review.schematic.sha256,
                    "sheets": len(review.schematic.files)})
    return out


def part(p, nets):
    return {"ref": p.ref, "value": p.value, "lib": p.lib, "description": p.description, "datasheet": p.datasheet,
            "fields": p.fields, "dnp": int(p.dnp), "nobom": int(p.nobom), "fp": p.footprint,
            "syms": [list(x) for x in p.symbols], "pins": [[n, name, nets(net), kind] for n, name, net, kind in p.pins]}


def board(b, nets, owner, pictures, picture):
    at = {x.name: i for i, x in enumerate(b.layers)}
    pads, holes, shapes, lengths = [], [], [], {}
    for i, fp in enumerate(b.footprints):
        for p in fp.pads:
            pads.append([i, p.number, nets(p.net), [at[x] for x in p.layers if x in at], p.kind, um(p.x), um(p.y),
                         [shape(x) for x in p.copper]])
            if p.hole:
                holes.append([*map(um, p.hole[:4]), round(p.hole[4], 3), int(p.kind != "hole")])
    for d in b.drawn:
        shapes.append([nets(d.net), at.get(d.layer, -1), [shape(x) for x in d.shapes], d.text])
    for t in b.tracks:
        lengths.setdefault(nets(t.net), []).append(curves.length(t.points))
    points = [q for o in b.outlines for q in o] or [q for f in b.footprints for q in f.body] or \
             [q for t in b.tracks for q in t.points] or [(0, 0), (100, 100)]
    layers = []
    for x in b.layers:
        p = pictures.get(x.name)
        layers.append([x.name, x.title, x.kind, x.side, (p or {}).get("color") or "", picture(p)])
    return {
        "box": [*map(um, curves.box(points))], "layers": layers,
        "outlines": [flat(o) for o in b.outlines], "cutouts": [flat(o) for o in b.cutouts],
        "thickness": um(b.thickness), "stack": b.stack, "finish": b.finish, "metal": int(b.metal_core),
        "mask": colour(b.mask_color, MASKS, MASKS["green"]), "silk": colour(b.silk_color, SILKS, SILKS["white"]),
        "fps": [[owner.get(i, -1), um(f.x), um(f.y), round(f.angle, 3), int(f.side == "back"), flat(f.body)]
                for i, f in enumerate(b.footprints)],
        "pads": pads, "holes": holes, "drawn": shapes, "lengths": {net: round(sum(x), 2) for net, x in lengths.items()},
        "tracks": [[nets(t.net), at.get(t.layer, -1), um(t.width), *flat(t.points)] for t in b.tracks],
        "vias": [[nets(v.net), um(v.x), um(v.y), um(v.size), um(v.drill), at.get(v.top, 0), at.get(v.bottom, 0), v.kind]
                 for v in b.vias],
        "zones": [[nets(z.net), z.name, [at[x] for x in z.layers if x in at], 2 if z.teardrop else int(z.filled),
                   list(z.keepout) or 1 if z.rule else 0, flat(z.outline),
                   [[at.get(layer, -1), flat(pts)] for layer, pts in z.fills]] for z in b.zones],
    }


def sheet(x, i, nets, symbol, pictures, picture):
    def box(b):
        return [um(v) for v in b] if b else [0, 0, 0, 0]

    def bundle(name, some):
        return 0 if some is None else [readable(name).strip(), [nets(n) for n in some if not unconnected(n)]]

    return {
        "name": x.name, "path": x.path, "page": x.page, "file": x.file, "title": x.title, "up": x.up,
        "size": [um(x.width), um(x.height)], "picture": picture(pictures[i] if i < len(pictures) else None),
        "syms": [[symbol.get((i, k), -1), y.unit if y.units > 1 else 0, *box(y.box),
                  [[p.number, nets(p.net), um(p.x), um(p.y)] for p in y.pins]] for k, y in enumerate(x.symbols)],
        "power": [[nets(y.pins[0].net) if y.pins else 0, y.value, *box(y.box)] for y in x.symbols if y.power],
        "wires": [[0 if w.bus else nets(w.net), um(w.x1), um(w.y1), um(w.x2), um(w.y2), bundle(f"bus {w.net}", w.nets)]
                  for w in x.wires],
        "labels": [[nets(n.net), n.kind, n.text, *box(n.box),
                    bundle(f"{'net class flag' if n.kind == 'class' else 'bus'} {n.text}", n.nets)]
                   for n in x.labels if n.text],
        "boxes": [[y.sheet, y.name, *box(y.box), [[nets(n.net), n.text, *box(n.box), bundle(f"bus {n.text}", n.nets)]
                                                  for n in y.pins]] for y in x.boxes],
    }


def finding(f, place, nets):
    return {
        "id": f.id, "source": f.source, "rule": f.rule, "group": f.group, "severity": f.severity, "title": f.title,
        "text": f.text, "advice": f.advice, "parts": f.parts, "pins": [list(p) for p in f.pins],
        "nets": [nets(n) for n in f.nets], "status": f.status, "decision": plain(f.decision) or None,
        "study": list(f.study) or None, "note": plain(f.note) or None, "places": [place(p) for p in f.places],
    }


def plain(value):
    """A value of a TOML file as JSON can hold it: dates become texts."""
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    return value.isoformat() if hasattr(value, "isoformat") else value


def notes(review):
    n = review.notes
    return {"file": review.project.notes.name, "exists": int(n is not None),
            "board": {"file": n.board.get("file", ""), "sha256": n.board.get("sha256", "")} if n and n.board else None,
            "check": n.check if n else {}, "keys": KEYS, "needs": [*NEEDS],
            "order": [note["id"] for note in n.notes] if n else [], "decisions": plain(n.decisions) if n else [],
            "seen": n.seen if n else [], "messages": review.messages}


def study(x, place, parts, nets):
    number = {}
    for i, p in enumerate(parts):
        number.setdefault(p.ref, i)

    def row(r):
        return [r.cells, r.state, place(r.place) if r.place else None, [number[ref] for ref in r.parts if ref in number],
                [nets(n) for n in r.nets]]

    said = [*x.notes]
    pictures = [[name, src] for name, file in x.pictures for src in [image(file, said)] if src]
    return {"tool": x.tool, "name": x.name, "title": x.title, "state": x.state, "stale": x.stale, "reason": x.reason,
            "made": x.made, "version": x.version, "notes": said, "guessed": bool(x.guessed), "pictures": pictures,
            "tables": [[t.title, t.columns, [row(r) for r in t.rows]] for t in x.tables]}


def image(file, said):
    """A picture of a study as a data URL: smaller if Pillow is there (pip install "kicad-review[images]"), else as it is. ""
    if it is none, and then `said` gets the reason. A link could lead to any file of this computer, and a page is given to
    others."""
    kind, why, data = "png", "it is a link", b""
    try:
        if file.resolve() == file:
            why, data = "it is not a PNG file", read_file(file, LARGEST)
    except OSError as e:
        why = e.strerror
    if not data.startswith(PNG):
        said.append(f"The picture {file.name} is left out: {why}.")
        return ""
    if Image:
        try:
            with Image.open(io.BytesIO(data)) as picture, io.BytesIO() as small:
                picture.thumbnail((WIDE, WIDE))
                clear = "A" in picture.getbands() or "transparency" in picture.info
                picture.convert("RGBA" if clear else "RGB").save(small, "WEBP", quality=82, method=4)
                if small.tell() < len(data):
                    kind, data = "webp", small.getvalue()
        except (OSError, ValueError, Image.DecompressionBombError):
            said.append(f"The picture {file.name} is left out: it is damaged.")
            return ""
    return f"data:image/{kind};base64,{base64.b64encode(data).decode()}"
