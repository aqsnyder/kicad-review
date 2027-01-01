"""What has changed since another version of the design: a revision in git, or a folder that holds a copy of it.

Both versions are read in the same way, and what was read is compared. So this works with every version of KiCad, and
a file that a newer KiCad has only written anew has not changed. Things are matched by the ids KiCad gives them: a part
that got another number is still the same part. What has no id, or got a new one, is matched by its name or its place.

The sheets are compared with the sheets, and the board with the board. What has changed in both is told once. What has
changed in only one of them is told with the word where, because the board often follows a version later.

What only follows from another change is not told: a zone that was poured again because a track moved, the many pins of
a net that got another name, the name that KiCad gives a net after a part which got another number, the parts of a board
that was moved as a whole. There is always something in a file that is not compared here. So a file that is another one,
and in which no change was found, is named at the end.
"""
import math
import os
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from . import curves, project, review
from .copied.kicad_physics.board import _rot
from .copied.kicad_physics.sexpr import find, findall, parse, val
from .errors import ReviewError
from .model import Place
from .pcb import _uuid
from .record import NO_RULES
from .rules import custom, flat
from .schematic import natural
from .text import joins_nothing, listed, many, readable, short

MANY = 200                      # places of one change that are kept: they are drawn as rings
NEAR = 0.002                    # mm: what is closer is in the same place, for KiCad rounds when it turns something
CONNECTIONS, PARTS, PLACEMENT, COPPER, BOARD, RULES, SCHEMATIC, FILES = (
    "Connections", "Parts", "Placement", "Copper", "Board", "Rules", "Drawing of the schematic", "Files")
ON_SHEETS, ON_BOARD = ", in the schematic", ", on the board"

# what can be set in a board file and is seen in the copper, the holes, the mask or the paste: its word there, and ours
ZONE = {"clearance": "clearance", "min_thickness": "smallest width", "connect_pads": "pads are joined",
        "thermal_gap": "gap round pads with spokes", "thermal_bridge_width": "width of the spokes",
        "island_removal_mode": "islands", "island_area_min": "smallest island", "mode": "fill", "smoothing": "corners",
        "radius": "size of the corners", "hatch_thickness": "width of the hatching",
        "hatch_gap": "gap in the hatching", "hatch_orientation": "angle of the hatching"}
HOLE = {"backdrill": "drilled back", "tertiary_drill": "drilled back on the other side",
        "front_post_machining": "widened at the front", "back_post_machining": "widened at the back"}
BY_LAYER = {"remove_unused_layers": "unused rings", "padstack": "padstack"}
PAD = {"clearance": "clearance", "solder_mask_margin": "solder mask", "solder_paste_margin": "solder paste",
       "solder_paste_margin_ratio": "solder paste ratio", "solder_paste_ratio": "solder paste ratio",
       "zone_connect": "joined to zones", "thermal_gap": "gap to zones", "thermal_bridge_width": "width of the spokes",
       "thermal_width": "width of the spokes", "thermal_bridge_angle": "angle of the spokes", **BY_LAYER, **HOLE}
COVER = {"covering": "covered twice", "plugging": "plugged", "filling": "filled", "capping": "capped"}
VIA = {**COVER, **BY_LAYER, **HOLE}
SETUP = {"pad_to_mask_clearance": "solder mask expansion", "solder_mask_min_width": "smallest web of solder mask",
         "pad_to_paste_clearance": "solder paste expansion", "pad_to_paste_clearance_ratio": "solder paste ratio",
         "allow_soldermask_bridges_in_footprints": "footprints may have bridges of solder mask", **COVER}
STACK = {"edge_connector": "edge connector", "edge_plating": "plated edge",
         "dielectric_constraints": "impedance control"}
MEANS = {"connect_pads": {"": "by spokes", "yes": "solidly", "no": "not at all",
                          "thru_hole_only": "solidly, through-hole pads by spokes"},
         "zone_connect": {"": "as the zone says", "0": "not at all", "1": "by spokes", "2": "solidly",
                          "3": "solidly, through-hole pads by spokes"},
         "thermal_bridge_angle": {"": "as usual"},
         "island_removal_mode": {"": "removed", "0": "removed", "1": "kept", "2": "removed if they are small"},
         "mode": {"": "solid", "hatch": "hatched"}, "remove_unused_layers": {"": "kept", "yes": "left out"},
         **dict.fromkeys(("allow_soldermask_bridges_in_footprints", "edge_plating", "dielectric_constraints", "filling",
                          "capping", *HOLE), {"": "no"})}


@dataclass
class Change:
    group: str                  # one of the groups above
    kind: str                   # added, removed or changed; "note" for what there is to know about the old version
    title: str
    lines: list = field(default_factory=list)       # what is different, in short sentences
    places: list = field(default_factory=list)      # [Place]; what is gone has the place where it was
    parts: list = field(default_factory=list)       # numbers in the new list of parts
    nets: list = field(default_factory=list)        # full names in the new version
    names: list = field(default_factory=list)       # what changed in the same way gets one title: "Sheets A, B"
    word: str = ""                                  # what stands before the names in it: "Sheet"
    where: str = ""                                 # and behind them: ON_BOARD
    files: set = field(default_factory=set)         # in which it was found


# ---------------------------------------------------------------- the other version
@dataclass
class Version:
    """Another version of the design."""
    name: str                   # as it was asked for, "v1.0"; of a copy the name of its folder
    commit: str = ""            # of a revision in git, and its day, "2026-12-31"
    day: str = ""
    review: object = None       # its review.Review

    @property
    def title(self):
        """What people call it: "v1.0 (commit 0123abc of 2026-12-31)"."""
        if not self.commit:
            return self.name
        commit = f"commit {self.commit[:7]} of {self.day}"
        return commit if self.commit.startswith(self.name) else f"{self.name} ({commit})"


def version(pro, since, folder, kicad=None, variant=""):
    """The Version of `pro` that `since` names: a folder, a KiCad file or a revision in git. The files of a revision are
    put into `folder`, and have to stay there until compare() is done."""
    try:
        old, out = _other(pro, since, Path(folder))
        try:
            out.review = review.make(old, kicad, notes_file=None, check=False, variant=variant)
        except ReviewError:
            if not variant:
                raise
            # it had no such variant yet: compare() says so
            out.review = review.make(old, kicad, notes_file=None, check=False)
        return out
    except ReviewError as e:
        raise ReviewError(f"--since {since or repr(since)}: {e}") from None


def _other(pro, since, folder):
    """(project, Version) of what `since` names. The version is not read yet."""
    if not since.strip():
        raise ReviewError("this names no version. Give a git revision, or the folder of a copy")
    said = ""
    if os.path.exists(os.path.expanduser(since)):
        try:
            old = project.find(since)
            return old, Version(old.folder.name)
        except ReviewError as e:                        # a revision can have the name of a folder that is no copy
            said = str(e)
    commit = _commit(pro.folder, since)
    if not commit:
        raise ReviewError(said or f"there is no folder and no git revision of this name{_why(pro.folder)}")
    stem = _git(pro.folder, "rev-parse", "--show-prefix") + pro.name
    _fetch(pro.folder, commit, stem, folder)
    for file in (folder / (stem + ending) for ending in (".kicad_pcb", ".kicad_sch")):
        if file.is_file():
            return project.find(file), Version(since, commit, _git(pro.folder, "show", "-s", "--format=%cs", commit))
    raise ReviewError(f"there was no board and no schematic called {pro.name} in this folder then. If they had another "
                      "name or lay elsewhere, check that version out into another folder, and give its KiCad file")


def _commit(folder, name):
    """The commit of a revision, "" if there is none of this name. With the ending git takes no name for an option."""
    try:
        return _git(folder, "rev-parse", "--verify", name + "^{commit}")
    except ReviewError:
        return ""


def _why(folder):
    """What may stand in the way beside the name: git does not work here, or not all commits are here."""
    try:
        shallow = _git(folder, "rev-parse", "--is-shallow-repository") == "true"
    except ReviewError as e:
        return f". Git says: {e}"
    return (". This clone holds only the newest commits. Get the others with git fetch --unshallow --tags, or in a "
            "GitHub workflow with fetch-depth: 0 for actions/checkout") if shallow else ""


def _fetch(repository, commit, stem, folder):
    """Put the files of the project into `folder`, and every sheet of the repository, because a sheet can lie anywhere."""
    own = {stem + ending for ending in (".kicad_pro", ".kicad_pcb", ".kicad_dru")}
    names = _git(repository, "ls-tree", "-r", "-z", "--full-tree", "--name-only", commit).split("\0")
    for name, data in project.committed(repository, commit, [n for n in names if n in own or n.endswith(".kicad_sch")]):
        if data is None:
            raise ReviewError("the files of that version are not in this clone. Check it out into another folder, and name "
                              "that folder")
        file = folder / name
        if Path(os.path.abspath(file)).is_relative_to(folder):         # a commit can hold a name such as ../../x
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(data)


def _git(folder, *args):
    """What git answers, as a text."""
    return project.ask_git(folder, *args).decode("utf-8", "surrogateescape").removesuffix("\n")


# ---------------------------------------------------------------- all changes
def compare(old, new):
    """[Change] between two reviews (review.Review), what matters most first. What there is to know about the old
    version comes before that."""
    both = _Both(old, new)
    out = _net_names(both) + _connections(both) + _parts(both)
    if both.things:
        out += _in(new.board.path.name, _placement(both) + _copper(both) + _board(both))
    elif bool(old.board) != bool(new.board):
        out.append(Change(BOARD, _kind(old.board, new.board), "The board"))
    out += _rules(both) + _net_classes(both) + _custom_rules(both)
    if old.schematic and new.schematic:
        out += _sheets(both)
    elif bool(old.schematic) != bool(new.schematic):
        out.append(Change(SCHEMATIC, _kind(old.schematic, new.schematic), "The schematic"))
    return _notes(old, new) + _joined(out + _files(both, {file for c in out for file in c.files}))


def _in(file, changes):
    """The changes, which were found in this file."""
    for c in changes:
        c.files.add(file)
    return changes


def _joined(changes):
    """The things that changed in the same way in one line: "R1, R2, R3" or "Sheets A, B"."""
    out = {}
    for c in changes:
        first = out.setdefault((c.group, c.kind, c.word, c.where, *c.lines) if c.names else id(c), c)
        if first is not c:
            first.names += [n for n in c.names if n not in first.names]
            first.nets += [n for n in c.nets if n not in first.nets]
            first.parts, first.places = first.parts + c.parts, (first.places + c.places)[:MANY]
    for c in out.values():
        if len(c.names) > 1:
            c.title = f"{c.word and c.word + 's '}{listed(c.names, 6)}{c.where}"
    return list(out.values())


def _notes(old, new):
    """What there is to know about the old version and the comparison, as changes of the kind "note"."""
    def warnings(r):
        return [*r.project.warnings, *(r.board.notes if r.board else []), *(r.schematic.notes if r.schematic else [])]

    said = [f"In the old version: {w}" for w in warnings(old) if w not in warnings(new)]
    if new.variant != old.variant:
        said.insert(0, f"There was no variant {new.variant} then. It is compared with the default of the old version")
    if any(r.schematic and r.schematic.missing for r in (old, new)):
        said.append("A sheet whose file was missing then, or is missing now, is not compared")
    return [Change("", "note", f"{text}.") for text in said]


def _files(both, told):
    """The files that are not the same as then, although no change was told that is in them."""
    old, new = both.old, both.new
    files = {b.name: (a, b) for a, b in ((old.project.board, new.project.board), (old.project.rules, new.project.rules))
             if a and b}
    for i, j in both.sheets.items():
        then, now = both.olds[j], both.news[i]
        files[now.file] = old.schematic.path.parent / then.file, new.schematic.path.parent / now.file
        if new.board and (then.path, then.file) != (now.path, now.file):
            told = told | {new.board.path.name}             # its nets and its parts have the names of their sheets
    lines = {}
    for name, some in files.items():
        a, b = map(_content, some)
        if a != b:
            was, now = map(_saved_by, (a, b))
            lines[name] = "not the same as then" if was == now else f"saved by KiCad {now} now and by {was} then"
    if not _agree(_chosen(old.project), _chosen(new.project)):
        lines[new.project.pro.name] = "not the same as then"
    return [Change(FILES, "changed", f"File {name}", [f"{line}, but nothing that is compared here has changed"],
                   names=[name], word="File") for name, line in lines.items() if name not in told]


def _content(file):
    """What is in a file, whichever way its lines end: git can change that."""
    return project.read_file(file).replace(b"\r\n", b"\n")


def _saved_by(content):
    """The version of the KiCad that has written a file."""
    said = re.search(rb'\(generator_version "([^"]+)"\)', content[:1000])
    return said[1].decode() if said else "an older one"


def _chosen(pro):
    """What a project file says beside the state of KiCad's windows."""
    return {part: {key: value for key, value in some.items() if f"{part}.{key}" not in NO_RULES}
            for part, some in pro.settings.items() if isinstance(some, dict)}


def _agree(a, b):
    """Do two settings say the same? What only one of them has is new in KiCad, and was decided by nobody. Nor was
    "meta", the number of KiCad's way to write them."""
    if isinstance(a, dict) and isinstance(b, dict):
        return all(_agree(a[k], b[k]) for k in a.keys() & b.keys() - {"meta"})
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(map(_agree, a, b))
    return a == b or not (a or b)                           # null and {} both say that nothing is set


# ---------------------------------------------------------------- how a difference is found and told
@dataclass
class _Thing:
    """Something drawn on the board or on a sheet, in the form in which it is compared."""
    uuid: str
    facts: dict                 # {what: value}
    points: list                # [(x, y), ...] that say where it is and how big
    place: Place
    net: str = ""

    def __post_init__(self):
        if joins_nothing(self.net):
            self.net = ""       # KiCad calls it after the pin: "unconnected-(R1-Pad2)"


def _difference(olds, news, moved="moved"):
    """[(old _Thing or None, new one or None, [what has changed])]. What is alike in both versions is left out first,
    so that a thing that was drawn again in the same place is no change. The others are matched by KiCad's ids, else by
    their places."""
    def at(x):
        return frozenset((round(x, 6), round(y, 6)) for x, y in x.points)

    def look(x):
        return x.net, *map(_word, x.facts.values()), at(x)

    alike, added = defaultdict(list), []
    for a in olds:
        alike[look(a)].append(a)
    for b in news:
        same = alike[look(b)]
        same.pop() if same else added.append(b)
    removed = [a for some in alike.values() for a in some]
    pairs = _paired(*([(_said(x.uuid), [at(x)]) for x in some] for some in (removed, added)))
    known = set(pairs.values())
    out = [(a, None, []) for j, a in enumerate(removed) if j not in known]
    for i, b in enumerate(added):
        a = removed[pairs[i]] if i in pairs else None
        lines = _told(a.facts, b.facts) + _said(a.net != b.net and "net: {} to {}".format(*_nets([a.net], [b.net])),
                                                not _alike(a.points, b.points) and moved) if a else []
        if lines or not a:
            out.append((a, b, lines))
    return out


def _counted(then, now, group, say, moved={}):
    """{group: ([line], [Place])} of what is told by its number: "3 tracks added". then, now: {kind: [_Thing]}. group:
    what a thing is told with. say: makes one text of the changes of a thing. moved: {kind: what a move is called}"""
    out = defaultdict(lambda: (Counter(), []))
    for kind in now:
        for a, b, lines in _difference(then[kind], now[kind], moved.get(kind, "moved")):
            counts, places = out[group(b or a)]
            counts[kind, say(lines) if lines else "added" if b else "removed"] += 1
            places.append((b or a).place)
    return {name: ([f"{many(n, kind)}{'' if word in ('added', 'removed', 'moved', 'changed') else ':'} {word}"
                    for (kind, word), n in counts.items()], places[:MANY]) for name, (counts, places) in out.items()}


def _roughly(lines):
    return "moved" if lines == ["moved"] else "changed"


def _alike(olds, news):
    """Do two lists of (words..., x, y) hold the same, in any order?"""
    return olds == news or not _strays(olds, news) and not _strays(news, olds)


def _strays(some, others):
    """Those of some (words..., x, y) that are not among the others."""
    def cell(one):
        return one[:-2], round(one[-2] / NEAR), round(one[-1] / NEAR)

    cells, out = set(map(cell, others)), []
    for one in some:
        words, i, j = cell(one)
        if not any((words, i + a, j + b) in cells for a in (0, -1, 1) for b in (0, -1, 1)):
            out.append(one)
    return out


def _by_side(sheets, board, two):
    """[(where, (is it on the sheets, on the board), {key: line})] of what has changed on the sheets and on the board.
    What has changed in both comes first, without a word about where. two: is there anything on both sides?"""
    if not two:
        return [("", (bool(sheets), bool(board)), {**board, **sheets})]
    return [("", (True, True), {k: x for k, x in sheets.items() if k in board}),
            (ON_SHEETS, (True, False), {k: x for k, x in sheets.items() if k not in board}),
            (ON_BOARD, (False, True), {k: x for k, x in board.items() if k not in sheets})]


def _told(was, now):
    """What is different between two {what: value}, in short lines: "value: 10k to 22k"."""
    if not was:
        return [f"{what}: {_word(value)}" for what, value in now.items()]
    both = [(what, _word(was.get(what)), _word(now.get(what))) for what in {**was, **now}]
    return [f"{what}: {a} to {b}" for what, a, b in both if a != b]


def _word(value):
    """A value as people write it. What is not set is "none"."""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (int, float)):
        return _mm(value)
    if isinstance(value, (list, tuple)):
        return ", ".join(map(str, value)) or "none"
    if isinstance(value, set):
        return " and ".join(sorted(map(_word, value)))
    text = " ".join(str(value or "").split())
    return "none" if text in ("", "~") else text


def _mm(value):
    return f"{value:z.3f}".rstrip("0").rstrip(".")          # z: never -0. What has no line can be -0.000001 wide


def _said(*lines):
    return [x for x in lines if x]


def _kind(old, new):
    return "changed" if old and new else "added" if new else "removed"


def _nets(a, b=()):
    """The names of two groups of nets for people: in full if their short names are the same."""
    for how in (short, readable):
        x, y = (" and ".join(sorted(how(n) for n in some if not joins_nothing(n))) or "no net" for some in (a, b))
        if x != y:
            break
    return x, y


# ---------------------------------------------------------------- what of the one version is what of the other
class _Both:
    """The two versions side by side. Numbers are those of the new one. sheets and parts are {new number: old one}."""

    def __init__(self, old, new):
        self.old, self.new = old, new
        self.olds, self.news = (r.schematic.sheets if r.schematic else [] for r in (old, new))
        self.sheets = _paired(map(_sheet_names, self.olds), map(_sheet_names, self.news))
        self.then = {j: i for i, j in self.sheets.items()}              # {old number of a sheet: its new number}
        self.unread = _unread(self.olds, self.news), _unread(self.news, self.olds)
        self.parts = _paired(_part_names(old, self.then), _part_names(new, range(len(self.news))))
        boards = old.board and new.board and old.board.sha256 != new.board.sha256
        self.nodes = [_nodes(r.board.path) if boards else {} for r in (old, new)]
        self.sides = [[_sides(r, p, *more) for p in r.parts] for r, *more in zip((old, new), self.unread, self.nodes)]
        self.paths = {self.olds[j].path: self.news[i].path for i, j in self.sheets.items()}
        self.renamed = [self._renamed(side) for side in (0, 1)]         # on the sheets, on the board
        self.two = all(r.board and r.schematic for r in (old, new))     # can the one be right and the other not yet?
        self.shift, self.things = (0, 0), None
        if boards:
            self._boards()

    def _boards(self):
        """Put the footprints side by side, and all that is drawn on the boards. What is on the old one gets the place
        and the net's name that it would have if only the whole board had been moved and only the names had changed."""
        old, new = self.old, self.new
        numbers = [(i, old.parts[j].footprint, new.parts[i].footprint) for i, j in sorted(self.parts.items())]
        self.footprints = [(i, old.board.footprints[a], new.board.footprints[b])
                           for i, a, b in numbers if min(a, b) >= 0]
        self.shift = self._shift()
        self.titles = {x.name: x.title for r in (old, new) for x in r.board.layers}
        self.drawn = defaultdict(list), defaultdict(list)               # {reference: copper drawn in its footprint}
        for some, r in zip(self.drawn, (old, new)):
            for d in r.board.drawn:
                some[d.ref].append(d)
        self.things = [_things(r.board, nodes, self.titles) for r, nodes in zip((old, new), self.nodes)]
        for t in (t for some in self.things[0].values() for t in some):
            t.net, t.points = self.renamed[1].get(t.net, t.net), self.moved(t.points)
            t.place = Place(*self.moved([(t.place.x, t.place.y)])[0], t.place.layer)

    def moved(self, points):
        """Places on the old board as they are on the new one."""
        return [(x + self.shift[0], y + self.shift[1]) for x, y in points]

    def _shift(self):
        """(x, y) by which the whole board was moved on its page. Many of its parts went that way, and so did its
        outline: parts that were moved on a board that stayed are another thing."""
        there, here = ([p for o in r.board.outlines + r.board.cutouts for p in o] for r in (self.old, self.new))
        moves = Counter((round(p.x - q.x, 6), round(p.y - q.y, 6)) for _, q, p in self.footprints)
        if not moves and there and here:                    # no parts: the corners tell it
            moves[tuple(round(min(p[k] for p in here) - min(p[k] for p in there), 6) for k in (0, 1))] = 1
        some = [(0, 0), *(move for move, _ in moves.most_common(3))]
        if there and here:
            return min(some, key=lambda m: len(_strays([(x + m[0], y + m[1]) for x, y in there], here)))
        most = max(moves.values(), default=0)
        return some[1] if most >= 3 and 2 * most > len(self.footprints) else (0, 0)

    def _renamed(self, side):
        """{old name: new name} of the nets that only got another name: because their sheet or a part has another one,
        or else because most of their pins have one that is new."""
        then, now = ({net for part in version if part[side] for _, nets in part[side].pins.values() for net in nets}
                     for version in self.sides)
        parts = [(self.sides[0][j][side], self.sides[1][i][side]) for i, j in self.parts.items()]
        parts = [(a, b) for a, b in parts if a and b]
        refs = {a.facts("")["reference"]: b.facts("")["reference"] for a, b in parts}
        moves = Counter((x, y) for a, b in parts for n in a.pins.keys() & b.pins.keys()
                        for x in a.pins[n][1] for y in b.pins[n][1])
        out = {x: y for x in then
               if (y := self.following(x, refs)) in now and (y == x or moves[x, y] > moves[x, x])}
        taken = set(out.values())
        for x, y in sorted(moves, key=lambda m: (-moves[m], m[1] in taken, m)):
            if x not in out:
                out[x] = "" if y in taken else y            # "": it became a part of another net
                taken.add(y)
        return {x: y for x, y in out.items() if y and y != x}

    def following(self, net, refs={}):
        """The name of an old net, but with the new names of the sheet and the part that are in it: "/Light/LED_A",
        "Net-(R1-Pad2)". refs: {old reference: new one}"""
        path, slash, name = net.rpartition("/")
        return self.paths.get(path + slash, path + slash) + re.sub(
            r"(?<=^Net-\().*?\d+(?=[A-Z]*-)", lambda m: refs.get(m[0], m[0]), name)

    def place(self, r, part, where=""):
        """[Place] of a part: on the board, else on its sheet. What is gone has the place where it would be now."""
        gone = r is self.old
        if part.footprint >= 0 and self.new.board and where != ON_SHEETS:
            fp = r.board.footprints[part.footprint]
            return [Place(*(self.moved([(fp.x, fp.y)])[0] if gone else (fp.x, fp.y)))]
        for i, k in part.symbols[:1]:
            symbol, sheet = r.schematic.sheets[i].symbols[k], self.then.get(i, -1) if gone else i
            return [Place(symbol.x, symbol.y, "", sheet)] if sheet >= 0 else []
        return []

    def files(self, found, r=None, part=None):
        """The names of the files in which something was found. found: (is it on the sheets, on the board). part: what
        it was found at, a part of the review r"""
        out = {r.schematic.sheets[i].file for i, _ in part.symbols} if part and found[0] else set()
        return out | ({self.new.board.path.name} if self.new.board and found[1] else set())


def _paired(olds, news):
    """{number of a new thing: number of the same thing in the old version}. A thing is given by lists of its names,
    the surest names first: one of the first list has to fit, else one of the second, and so on."""
    olds, news, pairs = list(olds), list(news), {}
    left = dict.fromkeys(range(len(olds)))
    for level in range(max(map(len, olds + news), default=0)):
        known = defaultdict(list)
        for j in left:
            for name in olds[j][level]:
                known[name].append(j)
        for i, names in enumerate(news):
            found = [j for name in names[level] for j in known.get(name, ()) if j in left] if i not in pairs else []
            if found:
                pairs[i] = found[0]
                del left[found[0]]
    return pairs


def _sheet_names(s):
    """For _paired: KiCad's ids of a sheet, its path, the ids without that of the root sheet, its file and its name."""
    return [s.ids], [s.path], s.ids.split("/", 2)[2:], [(s.file, s.name)]


def _part_names(r, sheets):
    """For _paired: the ids of the symbols of each part, those of its footprint, its reference. sheets: the number that
    each sheet has in the new version"""
    for p in r.parts:
        ids = [(sheets[i], r.schematic.sheets[i].symbols[k].uuid) for i, k in p.symbols if i in sheets]
        fp = r.board.footprints[p.footprint] if p.footprint >= 0 else None
        yield [x for x in ids if x[1]], _said(fp.path, fp.uuid) if fp else [], _said(p.ref)


def _unread(sheets, others):
    """The numbers of the sheets that the other version has too, but could not read, because their file is missing."""
    lost = tuple(f"{s.ids}/{box.uuid}/" for s in others for box in s.boxes if box.sheet < 0)
    return {i for i, s in enumerate(sheets) if f"{s.ids}/".startswith(lost)}


@dataclass
class _Side:
    """What the sheets say about a part, or what the board says."""
    pins: dict = field(default_factory=dict)        # {number: (name, {net, ...})}
    variants: dict = field(default_factory=lambda: {"": {}})    # {design variant, "" for none: {what: value}}

    def facts(self, variant):
        """{what: value} in a design variant. A part that it does not change is as it is without one."""
        return self.variants.get(variant, self.variants[""])


def _sides(r, part, unread, nodes):
    """(what the sheets say, what the board says) about a part, None for a side where it is not."""
    symbols = [r.schematic.sheets[i].symbols[k] for i, k in part.symbols if i not in unread]
    sheets = board = None
    if symbols:
        s = min(symbols, key=lambda s: s.unit)
        sheets = _Side(_pads(p for s in symbols for p in s.pins), {
            name: _facts(s, s.footprint, its, {"meant for the board": not its.get("offboard", s.offboard),
                                               "symbol": s.lib})
            for name, its in {"": {}, **s.variants}.items()})
    if part.footprint >= 0:
        fp = r.board.footprints[part.footprint]
        board = _Side(_pads(fp.pads), {
            name: _facts(fp, fp.lib, its, {}) for name, its in {"": {}, **_variants(nodes.get(fp.uuid))}.items()})
    return sheets, board


def _variants(footprint):
    """{name of a design variant: what it changes} of a footprint in a board file, in the form of Symbol.variants."""
    marks, out = {"dnp": "dnp", "exclude_from_bom": "nobom", "exclude_from_pos_files": "nopos"}, {}
    for v in findall(footprint or [], "variant"):
        fields = {val(f, "name"): val(f, "value") for f in findall(v, "field")}
        its = out[val(v, "name")] = {marks[x[0]]: x[1] == "yes" for x in v[1:] if x[0] in marks}
        if "Value" in fields:
            its["value"] = fields.pop("Value")
        its["fields"] = fields
    return out


def _facts(x, footprint, its, more):
    """{what: value} of a symbol or a footprint, with all its fields. its: what a design variant changes"""
    return {"reference": x.ref, "value": its.get("value", x.value), "footprint": footprint,
            "fitted": not its.get("dnp", x.dnp), "in the parts list": not its.get("nobom", x.nobom),
            "in the placement file": not its.get("nopos", x.nopos), **more,
            **_fields(x), **its.get("fields", {})}


def _fields(x):
    """The other fields, without KiCad's own notes about its libraries."""
    some = {"datasheet": x.datasheet, **x.fields}
    return {k: v for k, v in some.items() if not k.lower().startswith(("ki_", "kilib"))}


def _pads(pins):
    """{number: (name, {net, ...})} of pins or pads: a number can be there more than once."""
    out = {}
    for p in (p for p in pins if p.number):
        _, nets = out.setdefault(p.number, (readable(p.name), set()))
        if not joins_nothing(p.net):
            nets.add(p.net)
    return out


def _named(part):
    return " ".join(_said(part.ref, part.value)) or "A part without a reference or a value"


def _of_part(both, group, i, where, found, lines, nets=()):
    """What has changed at a part, given by its new number. where, found: see _by_side()"""
    p, was = both.new.parts[i], both.old.parts[both.parts[i]]
    files = both.files(found, both.new, p) | both.files(found, both.old, was)
    return Change(group, "changed", _named(p) + where, lines, both.place(both.new, p, where), [i], list(nets),
                  [p.ref or _named(p)], where=where, files=files)


# ---------------------------------------------------------------- connections
def _net_names(both):
    """The nets that have another name, but not those whose names only follow the name of a sheet or of a part."""
    def follows(a, b):                                      # KiCad makes up names like "Net-(R1-Pad2)"
        return a.startswith("Net-(") and b.startswith("Net-(") or b == both.following(a)

    names = ({(a, b): _nets([a], [b]) for a, b in some.items() if not follows(a, b)} for some in both.renamed)
    return [Change(CONNECTIONS, "changed", f"Net {y}{where}", [f"it was called {x}"], [], [], [b], [y], "Net", where,
                   both.files(found))
            for where, found, some in _by_side(*names, both.two) for (_, b), (x, y) in some.items()]


def _connections(both):
    """The pins and pads that are on another net, that are new or gone, and pins with another name."""
    out = []
    for i, j in sorted(both.parts.items()):
        (a, c), (b, d) = both.sides[0][j], both.sides[1][i]                 # on the sheets, on the board: then and now
        sheets = _pins(a.pins, b.pins, both.renamed[0], "pin") if a and b else {}
        board = _pins(c.pins, d.pins, both.renamed[1], "pad") if c and d else {}
        here = {n for side in (b, d) if side for _, nets in side.pins.values() for n in nets}
        for where, found, some in _by_side(sheets, board, a and b and c and d):
            if some:
                lines, nets = defaultdict(list), set()
                for line, pin, its in some.values():
                    lines[line].append(pin)
                    nets |= its
                out.append(_of_part(both, CONNECTIONS, i, where, found,
                                    [line + listed(pins, 12) for line, pins in lines.items()], sorted(here & nets)))
    return out


def _pins(was, now, renamed, word):
    """{what tells this change from others: (its line, what is said of several pins in one such line, its nets)} between
    two {number of a pin: (its name, its nets)}"""
    was = {n: (name, {renamed.get(x, x) for x in nets}) for n, (name, nets) in was.items()}
    out = {}
    for n in sorted(was.keys() & now.keys(), key=natural):
        (old, a), (name, b) = was[n], now[n]
        if a != b:
            x, y = _nets(a, b)
            called = f" ({name})" if name not in ("", "~", n) else ""
            out[n, frozenset(a), frozenset(b)] = f"{word} {n}{called}: {x} to {y}", "", a | b
        elif word == "pin" and _word(old) != _word(name):       # each KiCad makes other names of them for the pads
            out[n, old, name] = f"{word} {n}: name: {_word(old)} to {_word(name)}", "", set()
    for state, some, others in (("gone", was, now), ("new", now, was)):
        for n in sorted(some.keys() - others.keys(), key=natural):
            nets = some[n][1]
            out[state, n, frozenset(nets)] = f"{word}s that are {state}: ", f"{n} on {_nets(nets)[0]}", nets
    return out


# ---------------------------------------------------------------- parts
def _parts(both):
    out, old, new = [], both.old, both.new
    for kind, r, sides, known in (("removed", old, both.sides[0], set(both.parts.values())),
                                  ("added", new, both.sides[1], both.parts)):
        for i, p in enumerate(r.parts):
            sheets, board = sides[i]
            if i not in known and (sheets or board):
                where = "" if sheets and board or not both.two else ON_SHEETS if sheets else ON_BOARD
                out.append(Change(PARTS, kind, _named(p) + where, _joins(p), both.place(r, p, where),
                                  [i] if r is new else [], files=both.files(sides[i], r, p)))
    for i, j in sorted(both.parts.items()):
        (a, c), (b, d) = both.sides[0][j], both.sides[1][i]                 # on the sheets, on the board: then and now
        sheets = _facts_told(both, a, b) if a and b else _said(
            old.schematic and new.schematic and _seen(a, b, "in the schematic"))
        board = _facts_told(both, c, d, (a or b or _Side(), b or _Side())) if c and d else _said(
            old.board and new.board and _seen(c, d, "on the board"))
        for where, found, lines in _by_side(*({x: x for x in some} for some in (sheets, board)), a and b and c and d):
            if lines:
                out.append(_of_part(both, PARTS, i, where, found, list(lines)))
    return out


def _seen(was, now, where):
    """For a part that is not there in both versions."""
    return f"{where} now" if now else f"not {where} any more" if was else ""


def _facts_told(both, was, now, symbols=()):
    """What is different at a symbol or at a footprint: as it is reviewed, and in the design variants that nobody looks
    at here. symbols: what the sheets said then and what they say now, for a footprint"""
    def told(then, name):
        some = was.facts(then), now.facts(name)
        return _told(*(_as_copied(*some, *(s.facts(v) for s, v in zip(symbols, (then, name)))) if symbols else some))

    lines = told(both.old.variant, both.new.variant)
    for name in {**was.variants, **now.variants}:
        lines += [f"{f'in the variant {name}' if name else 'without a variant'}: {x}"
                  for x in told(name, name) if x not in lines]
    return lines


def _as_copied(was, now, symbol, symbol_now):
    """{what: value} of a footprint, then and now. KiCad copies all the fields of the symbols when a board is brought up
    to date: one that the footprint only has now, and that says what its symbol says, has always followed the symbol."""
    copied = {k: symbol.get(k) for k in now if k not in was and _word(now[k]) == _word(symbol_now.get(k))}
    # KiCad 10 makes a field with such a name of a hidden text
    hidden = {k for k in (was.keys() ^ now.keys()) - symbol.keys() - symbol_now.keys() if re.fullmatch(r"Field\d+", k)}
    return [{k: value for k, value in x.items() if k not in hidden} for x in ({**was, **copied}, now)]


def _joins(part):
    """What a part with two pins lies between: that says more about a resistor than its value."""
    return ["between " + " and ".join(_nets([net])[0] for _, _, net, _ in part.pins)] if len(part.pins) == 2 else []


# ---------------------------------------------------------------- where the parts are, and what they look like
def _placement(both):
    out, (dx, dy) = [], both.shift
    if dx or dy:
        lines = [f"moved by {_mm(math.hypot(dx, dy))} mm on its page"]
        out.append(Change(PLACEMENT, "changed", "The whole board", lines))
    for i, q, p in both.footprints:
        far, turned = math.hypot(p.x - q.x - dx, p.y - q.y - dy), abs((p.angle - q.angle + 180) % 360 - 180)
        lines = _said(p.side != q.side and f"on the {p.side} side now", far > 0.001 and f"moved by {_mm(far)} mm",
                      turned > 0.01 and p.side == q.side and f"turned from {q.angle % 360:g}° to {p.angle % 360:g}°")
        if p.lib.rpartition(":")[2] == q.lib.rpartition(":")[2]:            # else it is another one, which was told
            lines += _other_look(both, q, p)
        if lines:
            out.append(_of_part(both, PLACEMENT, i, "", (False, True), lines))
    return out


def _other_look(both, was, now):
    """What is different in a footprint, wherever it lies."""
    nodes = [nodes.get(fp.uuid, []) for nodes, fp in zip(both.nodes, (was, now))]
    if nodes[0] == nodes[1]:
        return []                                           # it was not even written in another way
    old, new = (_pads_look(fp, nodes) for fp, nodes in zip((was, now), both.nodes))
    pads = defaultdict(list)
    for n in sorted(old.keys() & new.keys() | {""}, key=natural):           # new and gone numbers are told as pads
        (marks, its), (marks_now, its_now) = old[n], new[n]
        more = len(marks_now["place"]) - len(marks["place"])                # several pads can have the same number
        lines = [f"{abs(more)} {'added' if more > 0 else 'removed'}"] if more else [
            f"other {what}" for what in _unlike(marks, marks_now)]
        pads[", ".join(lines + _told(its or its_now, its_now or its))].append(n or "without a number")
    out = [f"pad{'s' if len(some) > 1 else ''} {listed(some, 12)}: {lines}" for lines, some in pads.items() if lines]
    layers = _unlike(_drawings(both, 0, was, now), _drawings(both, 1, now, now))
    its = [{"kind of mounting": fp.kind, **_settings(x, PAD)} for fp, x in zip((was, now), nodes)]
    return out + _said(layers and f"other drawing on {', '.join(layers)}") + _told(*its)


def _unlike(was, now):
    return [what for what in {**was, **now} if not _alike(was.get(what, []), now.get(what, []))]


def _frame(fp):
    """A function that gives a place on the board in the frame of this footprint, as if that lay on the front."""
    def own(x, y):
        u, v = _rot(x - fp.x, y - fp.y, -fp.angle)
        return u, -v if fp.side == "back" else v
    return own


def _pads_look(fp, nodes):
    """{number: ({what: [(words..., x, y)]}, {what is set: {value, ...}})} of the pads of a footprint."""
    out, own = defaultdict(lambda: (defaultdict(list), defaultdict(set))), _frame(fp)
    for p in fp.pads:
        (marks, its), (x, y) = out[p.number], own(p.x, p.y)
        marks["place"].append((x, y))
        marks["shape"] += [(u - x, v - y) for s in p.copper for u, v in _corners(s, own)]
        marks["hole"] += [(p.kind, u - x, v - y) for u, v in (_corners(curves.slot(*p.hole), own) if p.hole else [(x, y)])]
        outer = sorted(_across(layer, fp) for layer in (*p.layers, *p.openings) if not layer.startswith("In"))
        marks["layers"].append((*outer, 0, 0))              # how many lie within is a matter of the board
        for what, value in _settings(nodes.get(p.uuid), PAD).items():
            its[what].add(value)
    return out


def _drawings(both, version, fp, now):
    """{layer: [(words..., x, y)]} of what is drawn in a footprint beside its pads. now: the footprint in the new
    version, by whose side the layers are called."""
    marks, own = defaultdict(list), _frame(fp)

    def on(layer):
        layer = _across(_across(layer, fp), now)
        return marks[both.titles.get(layer, layer)]

    for d in fp.drawings:                                   # a rectangle and its four lines are the same drawing
        on(d.layer).extend((d.filled, _mm(d.width), *own(*at)) for at in d.points)
    said = {readable(fp.ref): "its reference", readable(fp.value): "its value"}
    for t in fp.texts:
        turned = (t.angle - fp.angle) * (-1 if fp.side == "back" else 1)
        # KiCad turns a text round that would stand on its head, and may let it begin at its other end then
        on(t.layer).append((said.get(t.text, t.text), _mm(t.size), *_writing(t, both.nodes[version]).values(),
                            round(turned, 1) % 180, t.align == "center", t.level == "middle", *own(t.x, t.y)))
    inside = _inside(fp, both.nodes[version])
    for d in both.drawn[version][fp.ref]:
        if d.uuid in inside:
            on(d.layer).extend(at for s in d.shapes for at in _corners(s, own))
    for z in ((both.old, both.new)[version].board.zones[n] for n in fp.zones):
        for layer in z.layers:
            on(layer).extend((z.keepout, *own(*at)) for at in z.outline)
    return marks


def _inside(fp, nodes):
    """The ids of all that is drawn in a footprint."""
    return {_uuid(x) for x in nodes.get(fp.uuid, []) if isinstance(x, list)}


def _across(layer, fp):
    """The layer on the front that is meant by one of a footprint on the back, and the other way round."""
    other = {"F.": "B.", "B.": "F."}.get(layer[:2]) if fp.side == "back" else None
    return other + layer[2:] if other else layer


def _corners(shape, at=lambda x, y: (x, y)):
    """The places that say where a shape is and how big. at: puts a place into another frame"""
    if shape[0] == "poly":
        return [at(x, y) for x, y in shape[1]]
    ends, r = ([shape[1:3]], shape[3]) if shape[0] == "circle" else ([shape[1:3], shape[3:5]], shape[5] / 2)
    return [(x + d, y + d) for x, y in (at(*end) for end in ends) for d in (-r, r)]


# ---------------------------------------------------------------- the board
def _nodes(file):
    """{id: item} of a board file and of its footprints, and "": the setup of the board. The settings of zones, pads
    and vias are read from these items, because a model.Board does not hold them."""
    text = project.read_text(file).replace(")filter_ratio ", ")(filter_ratio ")    # see copied/kicad_physics
    items = [x for x in parse(text) if isinstance(x, list)]
    inside = [x for fp in findall(items, "footprint") for x in fp if isinstance(x, list)]
    return {**{_uuid(x): x for x in items + inside}, "": find(items, "setup") or []}


def _settings(item, words):
    """{what: value} of what is set in an item of a board file. words: one of the tables above"""
    parts = [item or [], *(find(item or [], key) or [] for key in ("fill", "connect_pads"))]
    some = {x[0]: x[1:] for part in parts for x in part if isinstance(x, list)}
    out = {}
    for key, what in words.items():
        value, means = _value(key, some[key]) if key in some else "", MEANS.get(key, {})
        if value in ("no", "none") and value not in means:
            value = ""                                      # KiCad may write it, or leave it out
        out[what] = out.get(what) or means.get(value) or _number(value)
    if out.get("islands") != MEANS["island_removal_mode"]["2"]:
        out.pop("smallest island", None)                    # KiCad 9 writes it even if it means nothing
    return out


def _value(key, some):
    """The value of a setting: (clearance 0.2), (remove_unused_layers), by side (covering (front yes) (back no)) or in
    parts (backdrill (size 0.5) (layers "B.Cu" "In1.Cu"))."""
    if key in HOLE or key == "padstack":
        return ", ".join(map(flat, some))
    words = [x for x in some if isinstance(x, str)]
    return words[0] if words else " and ".join(x[0] for x in some if x[1:] == ["yes"]) if some else "yes"


def _number(text):
    """The number in a text, "" for 0, else the text."""
    try:
        return float(text) or ""
    except ValueError:
        return text


def _things(b, nodes, titles):
    """{kind: [_Thing]} of what is drawn on the board itself, and not in its footprints."""
    def on(layer):
        return {"layer": titles.get(layer, layer)}

    def mask(uuid):
        layers = find(nodes.get(uuid, []), "layers") or []
        return {"open in the solder mask": any(x.endswith(".Mask") for x in layers)}

    def line(d, **facts):
        return _Thing(d.uuid, {**on(d.layer), "closed": d.closed, "filled": d.filled, "width": d.width, **facts},
                      d.points, Place(*curves.middle(d.points), d.layer))

    codes = {uuid: find(x, "text") for uuid, x in nodes.items() if x[:1] == ["barcode"]}        # it is read as a box
    # in Drawn.ref, copper of a part without a reference looks like copper of the board itself
    held = {uuid for fp in b.footprints if not fp.ref for uuid in _inside(fp, nodes)}
    return {
        **_areas(b, nodes, titles),
        "track": [_Thing(t.uuid, {"width": t.width, **on(t.layer), **mask(t.uuid)}, t.points,
                         Place(*(t.points[1] if len(t.points) > 2 else curves.middle(t.points)), t.layer), t.net)
                  for t in b.tracks],
        "via": [_Thing(v.uuid, {"size": v.size, "hole": v.drill, "kind": v.kind,
                                "layers": " and ".join(titles.get(x, x) for x in (v.top, v.bottom))},
                       [(v.x, v.y)], Place(v.x, v.y), v.net) for v in b.vias],
        "cover": [_Thing(v.uuid, {"covered by solder mask": " and ".join(v.tented),
                                  **_settings(nodes.get(v.uuid), VIA)}, [(v.x, v.y)], Place(v.x, v.y)) for v in b.vias],
        "drawing": [_Thing(d.uuid, on(d.layer), [p for s in d.shapes for p in _corners(s)],
                           Place(*curves.middle(_corners(d.shapes[0])), d.layer), d.net)
                    for d in b.drawn if d.shapes and not d.ref and d.uuid not in held],
        "line": [line(d) for d in b.drawings if d.uuid not in codes],
        "barcode": [line(d, text=codes[d.uuid]) for d in b.drawings if d.uuid in codes],
        "text": [_text(t, {**on(t.layer), **_writing(t, nodes), "justified": f"{t.align}, {t.level}"}, t.layer)
                 for t in b.texts]}


def _areas(b, nodes, titles):
    """The same of its zones and its rule areas."""
    def area(z, facts):
        return _Thing(z.uuid, {"name": z.name, "layers": [titles.get(x, x) for x in z.layers], **facts}, z.outline,
                      Place(*curves.middle(z.outline)), z.net)

    inside = {n for fp in b.footprints for n in fp.zones}
    zones = [z for n, z in enumerate(b.zones) if n not in inside and not z.teardrop]
    return {"zone": [area(z, {"poured": z.filled, "priority": z.priority, **_settings(nodes.get(z.uuid), ZONE)})
                     for z in zones if not z.rule],
            "rule area": [area(z, {"forbids": ["zone fills" if x == "copperpour" else x for x in z.keepout]})
                          for z in zones if z.rule]}


def _text(t, facts, layer="", sheet=-1):
    said = " ".join(t.text.split())
    if re.fullmatch(r"\W*\d+,\d+ *(mm|in|mils?)?\W*", said):    # the length in a dimension: a comma or a point, as the
        said = said.replace(",", ".")                           # computer had it that saved the board
    return _Thing(t.uuid, {"text": said, **facts, "size": t.size, "angle": t.angle % 360}, [(t.x, t.y)],
                  Place(t.x, t.y, layer, sheet))


def _copper(both):
    """The tracks, vias, zones and drawn copper that changed, one line for each net, and how the vias are made."""
    copper = ({kind: things[kind] for kind in ("track", "via", "zone", "drawing")} for things in both.things)
    nets = _counted(*copper, lambda t: t.net, "; ".join, {"zone": "outline changed", "drawing": "other shape or place"})
    same, out = Counter(map(short, nets)), []               # two channels can have a net of the same name
    for name in sorted(nets, key=lambda n: (not n, short(n), n)):
        title = (readable if same[short(name)] > 1 else short)(name) if name else "Copper without a net"
        out.append(Change(COPPER, "changed", title, *nets[name], nets=_said(name)))
    covers, places = Counter(), []
    for a, b, _ in _difference(*(things["cover"] for things in both.things)):
        lines = _told(a.facts, b.facts) if a and b else []
        covers.update(lines)
        places += [b.place] if lines else []
    if covers:
        lines = [f"{many(n, 'via')}: {line}" for line, n in covers.items()]
        out.insert(0, Change(COPPER, "changed", "Vias", lines, places[:MANY]))
    drops = [any(z.teardrop for z in r.board.zones) for r in (both.old, both.new)]
    if drops[0] != drops[1]:
        out.insert(0, Change(COPPER, _kind(*drops), "Teardrops"))
    return out


def _board(both):
    """The shape of the board, its build-up, its keep-outs, and what is printed and drawn on it."""
    old, new, (then, now) = both.old.board, both.new.board, both.things
    setups = [nodes.get("", []) for nodes in both.nodes]
    known = {x.name for x in old.layers} & {x.name for x in new.layers}
    build = _told(*({"copper layers": len(b.copper), "thickness": b.thickness, "finish": b.finish,
                     **_settings(find(setup, "stackup"), STACK)} for b, setup in zip((old, new), setups)))
    out = _outline(both) + [Change(BOARD, "changed", title, lines) for title, lines in (
        ("Build-up of the board", build + _layers(old.stack, new.stack)),
        ("Solder mask and paste of the board", _told(*(_settings(setup, SETUP) for setup in setups))),
        ("Names of the layers", _told(*({x.name: x.title for x in b.layers if x.name in known} for b in (old, new)))),
        ("Title block of the board", _told(_block(old), _block(new)))) if lines]
    for a, b, lines in _difference(then["rule area"], now["rule area"], "outline changed"):
        z = b or a
        out.append(Change(BOARD, _kind(a, b), f"Rule area {z.facts['name']}".strip(),
                          lines or _told({}, {"forbids": z.facts["forbids"]}), [z.place]))
    out += _texts(BOARD, then["text"], now["text"])
    done = "Edge.Cuts" if old.outlines or new.outlines else ""              # the outline was compared as a whole
    lines = ({kind: [t for t in some[kind] if t.place.layer != done] for kind in ("line", "barcode")}
             for some in both.things)
    return out + [Change(BOARD, "changed", f"Drawing on {layer}", *some)
                  for layer, some in _counted(*lines, lambda t: t.facts["layer"], _roughly).items()]


def _outline(both):
    old, new = both.old.board, both.new.board
    there, here = [both.moved(o) for o in old.outlines + old.cutouts], new.outlines + new.cutouts
    was, now = ([p for o in some for p in o] for some in (there, here))
    if _alike(was, now):
        return []
    if bool(old.outlines) != bool(new.outlines):
        lines = ["it is closed now" if new.outlines else "it is not closed any more"]
    else:
        lines = _told({"size": _size(was)}, {"size": _size(now)}) or ["another shape of the same size"]
    places = [o for o in here if _strays(o, was)] + [o for o in there if _strays(o, now)]
    return [Change(BOARD, "changed", "Outline of the board", lines,
                   [Place(*curves.middle(o), "Edge.Cuts") for o in places[:MANY]])]


def _size(points):
    x0, y0, x1, y1 = curves.box(points)
    return f"{_mm(x1 - x0)} × {_mm(y1 - y0)} mm"


def _layers(old, new):
    """What is different in the build-up, the layers with the same difference together."""
    if bool(old) != bool(new):
        return ["what its layers are made of is " + ("written down now" if new else "not written down any more")]
    words = {"thickness": "thickness", "material": "material", "epsilon_r": "dielectric constant", "color": "colour"}
    was, now = ({x["name"]: {word: x[k] for k, word in words.items()} for x in some} for some in (old, new))
    same = defaultdict(list)
    for name in {**was, **now}:
        same["; ".join(_told(was.get(name, {}), now.get(name, {})))].append(name)
    return [f"{', '.join(names)}: {line}" for line, names in same.items() if line]


def _block(x):
    """The title block of a board or a sheet."""
    return {"title": x.title, "revision": x.rev, "date": x.date, "company": x.company,
            **{f"comment {n}": text for n, text in enumerate(x.comments, 1)}}


def _texts(group, then, now):
    """Texts that are new, gone, or say something else."""
    out = []
    for a, b, lines in _difference(then, now):
        t, was = b or a, _quoted(a or b)
        if lines and was != _quoted(b):
            lines[0] = f"it was {was}"
        out.append(Change(group, _kind(a, b), f"Text {_quoted(t)}", lines + _said(
            "layer" in t.facts and f"on {t.facts['layer']}"), [t.place], names=[_quoted(t)], word="Text"))
    return out


def _writing(t, nodes):
    """{what: value} that says how a text on the board is written. mirrored: for who looks at its side"""
    font = find(find(nodes.get(t.uuid, []), "effects") or [], "font") or []
    width = "bold" if t.bold else _number(val(font, "thickness", ""))       # KiCad 11 has another one for bold texts
    return {"font": val(font, "face", "KiCad's own"), "width of the lines": width,
            "mirrored": t.mirror != t.layer.startswith("B.")}


def _quoted(t):
    text = t.facts["text"]
    return f"“{text if len(text) <= 80 else text[:79] + '…'}”"


# ---------------------------------------------------------------- the rules of the project
def _rules(both):
    """What the project file allows now and did not allow before, or the other way round."""
    pros = both.old.project, both.new.project

    def common(*keys):                              # what only one version has is new in KiCad, and decided by nobody
        a, b = (_part_of(pro, *keys) for pro in pros)
        return _told(*({k.replace("_", " "): x[k] for k in sorted(a.keys() & b.keys())} for x in (a, b)))

    def excluded(pro):
        return {"design rules": len(_list(_part_of(pro, "board", "design_settings").get("drc_exclusions"))),
                "electrical rules": len(_list(_part_of(pro, "erc").get("erc_exclusions")))}

    out = [] if bool(pros[0].pro) == bool(pros[1].pro) else [
        Change(RULES, _kind(pros[0].pro, pros[1].pro), "The project file, which holds the rules")]
    out += [Change(RULES, "changed", title, lines) for title, lines in (
        ("Smallest sizes and distances", common("board", "design_settings", "rules")),
        ("Which design rules are errors", common("board", "design_settings", "rule_severities")),
        ("Which electrical rules are errors", common("erc", "rule_severities")),
        ("Violations that are excluded in KiCad", _told(*map(excluded, pros))),
        ("Text variables", _told(*(pro.variables for pro in pros)))) if lines]
    return _in(pros[1].pro.name, out) if pros[1].pro else out


def _part_of(pro, *keys):
    """A part of the project file, {} if it is not there or has another form."""
    value = pro.settings
    for key in keys:
        value = value.get(key) if isinstance(value, dict) else None
    return value if isinstance(value, dict) else {}


def _list(value):
    """A list of the project file, an empty one if it is not there or has another form."""
    return value if isinstance(value, list) else []


def _net_classes(both):
    """Net classes with other values, and the nets that went to another class."""
    out, pros = [], (both.old.project, both.new.project)
    a, b = map(_classes, pros)
    for name in sorted({**a, **b}):
        if name in a and name in b:
            lines = _told(*({k: v for k, v in x[name].items() if k in a[name] and k in b[name]} for x in (a, b)))
        else:
            lines = _told({}, b.get(name, {}))
        if lines or name not in a or name not in b:
            out.append(Change(RULES, _kind(name in a, name in b), f"Net class {name}", lines))
    was = {both.renamed[0].get(net, net): name for net, name in both.old.nets.items()}
    for net, name in sorted(both.new.nets.items()):
        if was.get(net, name) != name and not joins_nothing(net):
            out.append(Change(RULES, "changed", f"Net {short(net)}", [f"net class: {_word(was[net])} to {_word(name)}"],
                              nets=[net], names=[short(net)], word="Net"))
    return _in(pros[1].pro.name, out) if pros[1].pro else out


def _classes(pro):
    """{name of a net class: {what it sets: number}}"""
    some = _list(_part_of(pro, "net_settings").get("classes"))
    looks = ("priority", "line_style", "bus_width", "wire_width")
    return {str(c.get("name", "")): {k.replace("_", " "): v for k, v in sorted(c.items())
                                     if isinstance(v, (int, float)) and k not in looks}
            for c in some if isinstance(c, dict)}


def _custom_rules(both):
    """The rules of the project's .kicad_dru that are new, gone or others."""
    files, lines = (both.old.project.rules, both.new.project.rules), []
    some = [custom(file) for file in files]
    a, b = ({} if None in some else dict(x) for x in some)
    for name in {**a, **b}:
        said = "; ".join(_told(a.get(name), b.get(name, {})))
        if name not in a or name not in b:
            lines.append(f"“{name}” is new: {said}" if name in b else f"“{name}” is gone")
        elif said:
            lines.append(f"“{name}”: {said}")
    if some.count(None) == 1:
        lines = [f"cannot be read {'now' if some[1] is None else 'as they were then'}, so they are not compared"]
    if not lines and bool(files[0]) == bool(files[1]):
        return []
    name = (files[1] or files[0]).name
    return [Change(RULES, _kind(*files), f"Custom rules ({name})", lines, files={name})]


# ---------------------------------------------------------------- the sheets
def _sheets(both):
    """Sheets that are new or gone, and what is drawn differently on the others. What that means is told above."""
    out = []
    for j, s in enumerate(both.olds):
        if j not in both.then and j not in both.unread[0]:
            files = _above(both, -1) if s.up < 0 else set()
            out.append(Change(SCHEMATIC, "removed", f"Sheet {s.name}", files=files))
    for i, s in enumerate(both.news):
        if i in both.sheets:
            out += _redrawn(both, i)
        elif i not in both.unread[1]:
            out.append(Change(SCHEMATIC, "added", f"Sheet {s.name}", [], [Place(s.width / 2, s.height / 2, "", i)],
                              files=_above(both, s.up)))
    return out


def _above(both, up):
    """The file that names a sheet: that of the sheet which holds its box and has the number `up`, or the project file
    for a sheet at the top, where `up` is -1."""
    pro = both.new.project.pro
    return {both.news[up].file} if up >= 0 else {pro.name} if pro else set()


def _redrawn(both, i):
    """What is different on the sheet with the number i."""
    old, new = both.olds[both.sheets[i]], both.news[i]
    named = _said(old.name != new.name and f"it was called {old.name}") + _told(
        {"file": old.file, "page": old.page}, {"file": new.file, "page": new.page})
    paper = _told(*({"size of the page": f"{_mm(s.width)} × {_mm(s.height)} mm"} for s in (old, new)))
    was, now = ({y.uuid: {p.number for p in y.pins} for y in s.symbols} for s in (old, new))
    same = {uuid: was[uuid] & now[uuid] for uuid in was.keys() & now.keys()}
    then, now = _on_sheet(old, i, same), _on_sheet(new, i, same)
    texts = _texts(SCHEMATIC, then.pop("text"), now.pop("text"))
    drawn, places = _counted(then, now, lambda t: 0, _roughly).get(0, ([], []))
    places = places or [Place(new.width / 2, new.height / 2, "", i)]
    out = []
    for lines, where, files in ((named + paper + drawn, "", _above(both, new.up) if named else set()),
                                (_told(_block(old), _block(new)), ", title block", set())):
        if lines:
            out.append(Change(SCHEMATIC, "changed", f"Sheet {new.name}{where}", lines, places, names=[new.name],
                              word="Sheet", where=where, files=files))
    return _in(new.file, out + texts)


def _on_sheet(s, number, same):
    """{kind: [_Thing]} of what is drawn on a sheet. same: {id of a symbol that both versions have: the pins that both
    have}. The others belong to parts that are new or gone, or are new or gone at a part, and are told as such."""
    def thing(uuid, facts, points):
        return _Thing(uuid, facts, points, Place(*curves.middle(points), "", number))

    def ends(y):
        return [(y.x, y.y), *((p.x, p.y) for p in y.pins if p.number in same.get(y.uuid, ()))]

    crosses = [d for d in s.drawings if d.layer == "noconnect"]
    return {
        "wire": [thing(w.uuid, {"bus": w.bus}, [(w.x1, w.y1), (w.x2, w.y2)]) for w in s.wires],
        "label": [thing(n.uuid, {"kind": n.kind, "text": n.text, "angle": n.angle}, [(n.x, n.y)])
                  for n in [*s.labels, *(n for box in s.boxes for n in box.pins)]],
        "no-connect mark": [thing(d.uuid, {}, d.points) for d in crosses[::2]],             # each has two lines
        "symbol": [thing(y.uuid, {"id": y.uuid}, ends(y)) for y in s.symbols if y.uuid in same and not y.power],
        "power symbol": [thing(y.uuid, {"value": y.value}, ends(y)) for y in s.symbols if y.power],
        "sheet box": [thing(b.uuid, {}, [b.box[:2], b.box[2:]]) for b in s.boxes],
        "line": [thing(d.uuid, {"closed": d.closed, "filled": d.filled, "width": d.width}, d.points)
                 for d in s.drawings if d.layer in ("note", "rule area")],
        "picture": [thing("", {"data": data}, [(x, y), (x + w, y + h)]) for x, y, w, h, data in s.images],
        "text": [_text(t, {}, "", number) for t in s.texts if t.layer == "note"]}
