"""A few checks of our own, for what KiCad does not say, or only says in one of its versions.

Is the board finished: its outline, its zones, its sheets, and the texts that came with the project template? Can it be
made as it is meant, with a metal core or a thick board? Does every supply pin have a capacitor near it? Each finding is
about one thing, and its id says which: "check-capacitor-U5".

What KiCad 9, 10 and 11 report themselves is not checked again, but where they are silent:

- A report that was made without comparing the board with the schematic looks like one that found no difference. So the
  differences that make another circuit are looked for here as well: a part that is missing or one too many, a pin on
  another net.
- KiCad 11 says nothing of a pin without a pad if the footprint in the library has no such pad either.
- KiCad 9 says nothing of a cutout that goes over the edge of the board.
- A text variable that nobody filled in is an error of theirs, but not in a label, and KiCad 9 and 10 only look into the
  title block of the first sheet. Which variable it is and on which sheet is not in their reports.
"""
import hashlib
import re
from collections import Counter
from dataclasses import replace

from . import curves
from .copied.kicad_physics.board import in_polygon
from .findings import pad_place, part_place, pin_place
from .model import Checked, Finding, Place
from .notes import CAPACITOR_DISTANCE
from .rules import (NO_PAD, ONLY_THERE, UPDATE, Shape, called, joins, nearest, nets_of, pin_differs,
                    renamed, shapes, tell_apart)
from .text import joins_nothing, many, short

GROUPS = {
    "project": "Project file that is missing", "sheet": "Sheet file that is missing",
    "outline": "Outline of the board is not closed", "zone": "Copper zone that was never filled",
    "missing": "Part that is not on the board", "extra": "Part that is not in the schematic",
    "renamed": "Part with another reference on the board",
    "net": "Pin that is not joined as in the schematic", "core": "Plated hole through a metal core",
    "outside": "Part beside the board", "reference": "Parts with the same reference",
    "thick": "Through-hole connector on a thick board", "hole": "Plated mounting hole without a net",
    "capacitor": "Supply pin without a capacitor near it", "apart": "Capacitor that is kept apart from the ground zone",
    "fitted": "Part that only words call not fitted", "print": "Parts without a printed reference",
    "diagram": "Block diagram that is not drawn yet", "example": "Example text of the project template",
    "variable": "Text variable without a value",
}
# The rule of KiCad's that says the same as one of these.
SAME_RULE = {"outline": "invalid_outline", "outside": "copper_outside_board", "reference": "duplicate_footprints",
             "missing": "missing_footprint", "renamed": "missing_footprint", "extra": "extra_footprint",
             "net": "net_conflict"}
# What that rule says for each of our titles about an outline. It knows more ways in which one can be wrong.
SAME_FAULT = {"is not closed": "(not a closed shape)", "cross each other": "(self-intersecting)",
              "has no outline": "(no edges found"}

THICK = 2.2                 # mm: from here on the pins of a usual connector may be too short
CONNECTOR = re.compile(r"(J|P|CN|CON|USB)\d+[A-Z]?")
HOLE = re.compile(r"M?H\d+")
GROUND = re.compile(r"GND|GROUND|EARTH|VSS|^0V(?!\d)")
SWITCH = re.compile(r"(SW|LX|PH|PHASE)[ABNP]?\d*", re.I)      # a converter's pin for its coil, where a capacitor is wrong
# The texts that a new project gets from kicad-project-template, to be replaced.
EXAMPLES = re.compile(r"Starter board\b|Company name$|Project name$|One line about this board: |"
                      r"What this board does, what it connects to, ")
DIAGRAM = re.compile(r"ARCHITECTURE DIAGRAM: NOT DRAWN YET", re.I)
NO_NAME = re.compile(r"(TP|FID|LOGO|M?H)\d*[A-Z]?")            # references that nobody looks for on the board
ANNOTATE = "Give each part a reference of its own with Tools > Annotate Schematic in KiCad's schematic editor. Then run " \
           "Tools > Update PCB from Schematic in its board editor."
# How people say that a part is not fitted. KiCad knows only its own tick for it.
UNFITTED = re.compile(r"\b(DNP|DNF|DNI)\b|\bno[- ]stuff\b|\b(do )?not[- ](be )?(fit(ted)?|populated?|placed?)\b", re.I)
SAYS_NO = {"populate", "populated", "fit", "fitted"}, {"0", "no", "n", "false"}
SAYS_YES = {"dnp", "dnf", "dni", "donotpopulate", "donotfit", "nostuff"}, {"1", "yes", "y", "true", "x", "dnp", "dnf", "dni"}
VARIABLE = re.compile(r"\$\{(?!ERC_|DRC_)([^${}]+)\}")
# Those that KiCad fills in itself in a title block. The readers of this tool leave them as they are.
KICADS = {"FILEPATH", "KICAD_VERSION", "LAYER", "PAPER", "SHEETNAME", "SHEETPATH", "VARIANT_DESC", "VCSHASH",
          "VCSSHORTHASH", "#", "##"}


def run(board, schematic, parts, settings=None, known=()):
    """The findings of all checks, after those of KiCad's own checks in `known`. settings: {"capacitor_distance": mm,
    "variables": the text variables of the project, "no_project": the name of the project file if it is missing}."""
    settings = {"capacitor_distance": CAPACITOR_DISTANCE, "variables": {}, "no_project": "", **(settings or {})}
    out = _project(settings["no_project"]) + (_sheets(schematic) if schematic else [])
    if board:
        out += _outline(board) + _zones(board) + _outside(board, parts, schematic)
        for check in (_references, _core, _thick, _holes, _prints, _apart):
            out += check(board, parts)
        out += _capacitors(board, parts, settings["capacitor_distance"])
        out += _differences(board, parts, schematic) if schematic else []
    out += _unfitted(board, schematic, parts) + _examples(board, schematic, settings["variables"])
    out += _variables(board, schematic)
    tell_apart(out)
    return _join(out, [*known])


def _join(ours, kicads):
    """Both lists as one. What both say is one finding: KiCad's, but with our id and title, because a decision about it has
    to hold with KiCad and without, and with our severity if that is higher. KiCad says some of it once for each pad or
    each place. Lines of an outline can cross where we do not see it: there no more of its findings are ours than we have
    places."""
    for n, f in enumerate(ours):
        same = [k for k in kicads if k.rule == SAME_RULE.get(f.rule) and (not f.parts or {*f.parts} & {*k.parts}) and
                (f.rule != "net" or f.pins == k.pins and {*f.nets} == {x for x in k.nets if not joins_nothing(x)}) and
                (f.rule != "outline" or any(a in f.title and b in k.title for a, b in SAME_FAULT.items()))]
        same.sort(key=lambda k: (k.status != "open", k.id))
        if f.rule == "outline":
            same = same[:len(f.places) or 1]
        if same:
            kicads = [k for k in kicads if k not in same]
            ours[n] = replace(same[0], id=f.id, title=f.title, advice=f.advice, places=f.places, parts=f.parts,
                              severity="high" if f.severity == "high" else same[0].severity)
    return kicads + ours


def checked(board, schematic, parts, settings=None):
    """The lines about these checks for the answer to: what was checked, and what was not?"""
    looked = [("project file", True), ("sheet files", schematic), ("outline, zones", board),
              ("parts and nets against the schematic", board and schematic), ("references, holes", board), ("texts", True)]
    out = [Checked("Checks of kicad-review", "done", ", ".join(what for what, there in looked if there), False)]
    if board and (board.gaps or not board.outlines):    # see _outside
        out.append(Checked("Parts beside the board", "skipped", "the outline of the board is not closed", False))
    if board:
        pins = [len(pads) for _, pads in _supply_pins(board, parts)]
        distance = (settings or {}).get("capacitor_distance", CAPACITOR_DISTANCE)
        said = f"looked for one within {distance:g} mm of {many(sum(pins), 'supply pin')} of {many(len(pins), 'part')}"
        out.append(Checked("Capacitors at supply pins", "done" if pins else "skipped", said if pins else
                           "no IC on the board has a supply pin (a power input that is no ground)", False))
    return out


def _finding(rule, name, severity, title, text, advice, places=(), **more):
    name = re.sub(r"[^\w+-]+", "_", name).strip("_")        # no dot: an id may be a key in a file of notes
    return Finding(f"check-{rule}-{name}" if name else f"check-{rule}", "check", rule, GROUPS[rule], severity, title,
                   text, advice, list(places), **more)


def _about(board, parts, n, rule, severity, title, text, advice, **more):
    """A finding about the part with the number n. The title goes on after the name of the part. Its id holds the
    reference, or the end of the part's own id if that says nothing, as REF** does. It holds both if the finding blocks:
    who accepts it means this part and not another one that gets its reference later."""
    fp = board.footprints[parts[n].footprint]
    name, its = fp.ref or f"A part without a reference ({fp.lib.rsplit(':', 1)[-1]})", fp.uuid[-8:]
    which = its if not fp.ref or "*" in fp.ref else f"{fp.ref}-{its}" if severity == "high" else fp.ref
    return _finding(rule, which, severity, f"{name} {title}", text, advice,
                    **{"places": [part_place(parts[n], board, None)], "parts": [n], **more})


def _digits(*some):
    """The end of an id that is another one as soon as one of these texts is."""
    return hashlib.sha256(" ".join(some).encode()).hexdigest()[:8]


def _on_board(board, parts):
    """(number, footprint) of every part on the board."""
    return [(n, board.footprints[p.footprint]) for n, p in enumerate(parts) if p.footprint >= 0]


def _symbols(part, schematic):
    return [schematic.sheets[s].symbols[k] for s, k in part.symbols] if schematic else []


def _offboard(part, schematic):
    """Is it not meant for the board, or not in the schematic?"""
    return all(x.offboard for x in _symbols(part, schematic)) if part.offboard is None else part.offboard


# ---------------------------------------------------------------- is it finished?
def _outline(board):
    if board.gaps:
        title, text, spots = f"The outline of the board is not closed: {many(len(board.gaps), 'loose end')}", \
            "A line is missing, or some are left over.", board.gaps
    elif not board.outlines:
        title, text, spots = "The board has no outline", "No closed line is drawn on the layer Edge.Cuts.", []
    elif board.crossed:
        title, text, spots = f"Lines of the outline cross each other in {many(len(board.crossed), 'place')}", \
            "A cutout goes over the edge of the board or over another cutout.", board.crossed
    else:
        return []
    its = _digits(title, *(f"{x:.1f} {y:.1f}" for x, y in sorted(spots))) if spots else ""
    return [_finding("outline", its, "high", title, text,
                     "The fab needs one closed line round the board and one round each cutout, on the layer Edge.Cuts, and "
                     "nothing else there.", [Place(x, y, "Edge.Cuts") for x, y in spots])]


def _zones(board):
    titles, out = {x.name: x.title for x in board.layers}, []
    owners = {i: fp for fp in board.footprints for i in fp.zones}
    for i, z in enumerate(board.zones):
        if not (z.filled or z.rule or z.teardrop):
            name = z.name or (f"of {short(z.net)}" if z.net else "without a net")
            on = [titles.get(x, x) for x in z.layers]
            on = " and ".join(on) if len(on) < 3 else f"{len(on)} layers"
            severity, title, text, advice = "high", f"The zone {name} on {on} was never filled", \
                "The board file holds its outline, but nothing that was poured.", \
                "Fill all zones in KiCad's board editor (key B) and save the board."
            if i in owners:
                severity, title, text, advice = "medium", f"The zone {name} in {owners[i].ref} on {on} stays empty", \
                    "KiCad does not fill a copper zone that is a part of a footprint.", \
                    "Draw the zone on the board itself, or its copper as a shape in the footprint."
            out.append(_finding("zone", z.uuid[-8:], severity, title, text, advice,
                                [Place(*curves.middle(z.outline), z.layers[0] if len(z.layers) == 1 else "")],
                                nets=[z.net] if z.net else []))
    return out


def _project(file):
    return [_finding("project", "", "high", f"The project file {file} is missing",
                     "The net classes, limits and severities of this design are in it. Without it KiCad checks with its "
                     "standard ones.",
                     "Put the file beside the board. If there never was one, accept this finding with the reason.")
            ] if file else []


def _sheets(schematic):
    return [_finding("sheet", file, "high", f"The sheet file {file} is missing or cannot be read",
                     "What is drawn on it is not in this review, nor in what KiCad makes from the schematic.",
                     "Bring the file back, or delete the box that stands for it.",
                     [Place(*curves.middle([b.box[:2], b.box[2:]]), sheet=n) for n, sheet in enumerate(schematic.sheets)
                      for b in sheet.boxes if b.sheet < 0 and b.file == file and b.box]) for file in schematic.missing]


def _differences(board, parts, schematic):
    """Parts that are not on the board, or only there although they are on a net, or have another reference there, pins
    without a pad, and pads that are on another net than their pin. The part's own id, its value, the nets and whether it
    is fitted go into the id of the finding: a decision about one of them must not go over to another."""
    out, drawn = [], Counter(p.ref for p in parts if p.symbols)
    placed = Counter(p.ref for p in parts if p.symbols and p.footprint >= 0)
    for n, p in enumerate(parts):
        who = called(p.ref, dnp=p.dnp)
        if p.footprint >= 0 and not (p.symbols or schematic.missing):       # it may be on a sheet that is missing
            fp = board.footprints[p.footprint]
            nets = sorted(nets_of(fp.pads))
            if nets and not fp.boardonly:
                where = "is on the board more than once, but only once in the schematic" if p.ref in drawn else \
                    "is on the board, but not in the schematic"
                out.append(_finding("extra", f"{p.ref}-{_digits(who, fp.uuid, fp.value, *nets)}",
                                    "high" if len(nets) > 1 else "medium",
                                    f"{called(p.ref, fp.value, p.dnp)} {where}{joins(nets)}", "", ONLY_THERE,
                                    [part_place(p, board, None)], parts=[n], nets=nets))
        its = _symbols(p, schematic)
        if _offboard(p, schematic):
            continue
        if p.footprint < 0:
            title, advice = f"{called(p.ref, p.value, p.dnp)} is in the schematic, but not on the board", UPDATE
            if placed[p.ref]:
                title, advice = f"{drawn[p.ref]} parts of the schematic are called {p.ref}, and only {placed[p.ref]} of " \
                    f"them {'is' if placed[p.ref] == 1 else 'are'} on the board", ANNOTATE
            out.append(_finding("missing", f"{p.ref}-{_digits(who, p.value, *(x.uuid for x in its))}", "high", title, "",
                                advice, [part_place(p, None, schematic)], parts=[n]))
            continue
        there = board.footprints[p.footprint].ref
        if there != p.ref:
            out.append(_finding("renamed", f"{p.ref}-{_digits(who, there, *(x.uuid for x in its))}", "high",
                                renamed(who, there), "", UPDATE,
                                [part_place(p, board, None), part_place(p, None, schematic)], parts=[n]))
        pins, pads = {}, {}                             # {number: [its nets]} and {number: {net: [the pads on it]}}
        for number, _, net, _ in p.pins:
            pins.setdefault(number, []).append("" if joins_nothing(net) else net)
        for x in board.footprints[p.footprint].pads:
            pads.setdefault(x.number, {}).setdefault("" if joins_nothing(x.net) else x.net, []).append(x)
        wrong = [(number, nets[0], net, some) for number, nets in pins.items()
                 for net, some in pads.get(number, {"": []}).items() if net not in nets]
        for number, there, here, some in wrong:
            places = [*map(pad_place, some)] or [part_place(p, board, None)]
            places.append(pin_place(p, number, None, schematic))
            digits = _digits(who, there, here, *(x.uuid for x in its))
            out.append(_finding("net", f"{p.ref}-{number or 'unnumbered'}-{digits}", "high",
                                pin_differs(who, number, there, here if some else None), "",
                                UPDATE if some else NO_PAD, places, parts=[n], pins=[(n, number)] if number else [],
                                nets=[x for x in (here, there) if x]))
    return out


def _outside(board, parts, schematic):
    """Parts with no pad on the board, also those in a cutout. Their outlines do not count: a plug or an antenna may
    well stick out. One that is fitted by the schematic would be missing on the board, as if nobody had placed it."""
    if board.gaps or not board.outlines:
        return []
    edges, out = [Shape([*line, line[0]]) for line in (*board.outlines, *board.cutouts)], []

    def on_board(p):
        within, cut = (sum(in_polygon(o, p.x, p.y) for o in some) for some in (board.outlines, board.cutouts))
        return within > cut or nearest(shapes("pad", p), edges)[0] < .01

    for n, fp in _on_board(board, parts):
        if fp.pads and not any(map(on_board, fp.pads)):
            meant = not (parts[n].dnp or _offboard(parts[n], schematic))
            out.append(_about(board, parts, n, "outside", "high" if meant else "medium", "lies beside the board",
                              "None of its pads is on the board.",
                              "Place it on the board, or delete it from the board and the schematic."))
    return out


def _references(board, parts):
    """Parts that share a reference, if one of them is joined to a net. What is only on the board, such as stitching
    vias that are footprints, is in no list of parts."""
    by_ref = {}
    for n, fp in _on_board(board, parts):
        if fp.ref and not fp.boardonly:
            by_ref.setdefault(fp.ref, []).append((n, fp))
    return [_finding("reference", ref, "medium", f"{len(some)} parts on the board are called {ref}",
                     "The parts list and the placement file cannot tell them apart.",
                     "Give each of them a reference of its own.",
                     [part_place(parts[n], board, None) for n, _ in some], parts=[n for n, _ in some])
            for ref, some in by_ref.items() if len(some) > 1 and any(p.net for _, fp in some for p in fp.pads)]


def _title_blocks(board, schematic):
    """[(text, [its place])] of the title blocks of all sheets, and of the board, whose title block is on no layer."""
    some = [(x, [Place(x.width - 65, x.height - 25, sheet=n)])
            for n, x in enumerate(schematic.sheets if schematic else [])] + ([(board, [])] if board else [])
    return [(text, places) for x, places in some for text in (x.title, x.rev, x.date, x.company, *x.comments)]


def _unfitted(board, schematic, parts):
    """Parts that their value or a field calls not fitted, and that KiCad has in its parts list or placement file."""
    out = []
    for n, part in enumerate(parts):
        fp = board.footprints[part.footprint] if board and part.footprint >= 0 else None
        if part.dnp or part.nobom and (not fp or fp.nopos):
            continue
        said = [f'Its value is "{part.value}".'] if UNFITTED.search(part.value) else []
        for name, text in {**(fp.fields if fp else {}), **part.fields}.items():      # some stand only on the board
            word, answer = re.sub(r"[\W_]", "", name).lower(), text.strip().lower()
            if any(word in names and answer in answers for names, answers in (SAYS_NO, SAYS_YES)):
                said.append(f'Its field {name} says "{text}".')
        if said:
            out.append(_finding("fitted", part.ref, "medium",
                                f"{part.ref} is called not fitted, but KiCad counts it as fitted",
                                f"{' '.join(said)} KiCad does not know these words, so the part is ordered and placed.",
                                'Tick "Do not populate" in the properties of its symbol and update the board, or change '
                                'the words.', [part_place(part, board, schematic)], parts=[n]))
    return out


def _prints(board, parts):
    """One finding for all fitted parts whose reference cannot be read on the board."""
    def printed(texts):
        return {word for t in texts if t.layer.endswith(".SilkS") and t.size > .1 for word in t.text.split()}

    board_says = printed(board.texts)
    bare = [n for n, fp in _on_board(board, parts)
            if fp.ref and fp.pads and not (parts[n].dnp or fp.boardonly or NO_NAME.fullmatch(fp.ref) or _is_hole(fp)) and
            fp.ref not in board_says | printed(fp.texts)]
    if not bare:
        return []
    which = f"{parts[bare[0]].ref} has" if len(bare) == 1 else f"{len(bare)} parts have"
    return [_finding("print", "", "low", f"{which} no printed reference",
                     "The reference is hidden, or it stands on another layer than the silkscreen.",
                     "Show it if there is room. If the board is too dense, accept this and keep an assembly drawing at hand "
                     "for the bench.", [part_place(parts[n], board, None) for n in bare], parts=bare)]


def _examples(board, schematic, variables):
    """Texts that came with the project template, each once with all its places."""
    found, out = {}, []

    def look(text, *places):
        if EXAMPLES.match(text):
            found.setdefault(" ".join(text.split()), []).extend(places)

    for text, places in _title_blocks(board, schematic):
        look(text, *places)
    for n, sheet in enumerate(schematic.sheets if schematic else []):
        for t in sheet.texts:
            look(t.text, Place(t.x, t.y, sheet=n))
            if DIAGRAM.match(t.text):
                out.append(_finding("diagram", sheet.name, "low", f"The block diagram on the sheet {sheet.name} is not "
                                    "drawn yet", "The sheet still holds the note of the project template.",
                                    "Describe the diagram beside the project and draw it with archdiagram.py of the "
                                    "project template, or delete the sheet.", [Place(t.x, t.y, sheet=n)]))
    for t in board.texts if board else []:
        look(t.text, Place(t.x, t.y, t.layer))
    for text in variables.values():
        look(str(text))
    advice = "Replace it. The names are text variables of the project, the other texts are in frontpages.json."
    for text, places in found.items():
        shown = text if len(text) < 60 else f"{text[:57]}..."
        out.append(_finding("example", text[:30], "low", f'"{shown}" is an example text',
                            "It came with the project template.", advice, places))
    return out


def _variables(board, schematic):
    """Text variables without a value, each once with all its places, where KiCad does not find or not name them."""
    found, texts = {}, _title_blocks(board, schematic)
    texts += [(x.text, [Place(x.x, x.y, sheet=n)]) for n, sheet in enumerate(schematic.sheets if schematic else [])
              for x in sheet.labels]
    for text, places in texts:
        for name in VARIABLE.findall(text):
            if name not in KICADS:
                found.setdefault(name, []).extend(p for p in places if p not in found[name])
    return [_finding("variable", name, "low", f"The text variable {name} has no value",
                     f"${{{name}}} is written in a title block or a label.",
                     "Give it a value in Schematic Setup or Board Setup, under Text Variables, or write the text.",
                     places) for name, places in found.items()]


# ---------------------------------------------------------------- can it be made?
def _core(board, parts):
    """Plated holes that carry a net through a core of metal."""
    if not board.metal_core:
        return []
    out, advice = [], "Do without the holes, or ask the fab for insulated ones and accept this with their answer."
    text = "A plated hole touches the metal core, and so shorts its net to it, unless the fab insulates the hole."

    def of(nets):
        return f"of {short(nets[0]) if len(nets) == 1 else many(len(nets), 'net')} through the metal core"

    for n, fp in _on_board(board, parts):
        nets = list(dict.fromkeys(p.net for p in fp.pads if p.kind == "through" and not joins_nothing(p.net)))
        if nets:
            out.append(_about(board, parts, n, "core", "high", f"has plated holes {of(nets)}", text, advice, nets=nets))
    vias = [v for v in board.vias if v.net and v.kind == "through"]
    if vias:
        nets = list(dict.fromkeys(v.net for v in vias))
        out.append(_finding("core", "vias", "high", f"{many(len(vias), 'via')} {of(nets)}", text, advice,
                            [Place(v.x, v.y) for v in vias], nets=nets))
    return out


def _thick(board, parts):
    """Connectors with more pins in holes than on pads: the shell of a USB socket may be held by holes too."""
    out = []
    for n, fp in _on_board(board, parts) if board.thickness >= THICK else []:
        kinds = [p.kind for p in fp.pads]
        if _is_connector(fp) and not fp.ref.startswith("JP") and not _is_hole(fp) and \
                kinds.count("through") > kinds.count("smd"):
            out.append(_about(board, parts, n, "thick", "medium",
                              f"is a through-hole connector on a board of {board.thickness:g} mm",
                              "The pins of most connectors are made for a board of 1.6 mm. In a thicker one too little "
                              "of them comes out to be soldered.",
                              "Compare the length of its pins with the thickness of the board."))
    return out


def _holes(board, parts):
    out = []
    for n, fp in _on_board(board, parts):
        if _is_hole(fp) and any(p.kind == "through" for p in fp.pads) and \
                all(joins_nothing(p.net) for p in fp.pads):
            text = "A screw in it joins its copper to the case, and to nothing on the board."
            if board.metal_core:
                text += " Its plating also touches the metal core."
            out.append(_about(board, parts, n, "hole", "medium" if board.metal_core else "low",
                              "is a plated mounting hole without a net", text,
                              "Join it to a net, usually to ground, or take a bare hole."))
    return out


def _is_hole(fp):
    return fp.lib.rsplit(":", 1)[-1].startswith("MountingHole") or bool(HOLE.fullmatch(fp.ref))


def _is_connector(fp):
    fingers = sum(p.kind == "edge" for p in fp.pads)
    return bool(CONNECTOR.fullmatch(fp.ref)) or fp.lib.startswith(("Connector", "TerminalBlock")) or \
        2 * fingers > len(fp.pads)


# ---------------------------------------------------------------- capacitors at supply pins
def _capacitors(board, parts, distance):
    """Supply pins with no capacitor between their net and a ground within `distance` mm, from pad to pad."""
    near, grounds, out = {}, _grounds(board), []            # near: {net: [(shape of a capacitor's pad, its reference)]}
    for n, fp in _on_board(board, parts):
        nets = {p.net for p in fp.pads if p.net}            # more than two if it has three pins, or holds several
        if re.match(r"C\d", fp.ref) and nets & grounds and not parts[n].dnp:
            for p in fp.pads:
                near.setdefault(p.net, []).extend((shape, fp.ref) for shape in shapes("pad", p))
    for n, pins in _supply_pins(board, parts):
        bad = []                                            # [(first pad of a pin, what is wrong with it)]
        for pads in pins:
            its, some = [shape for p in pads for shape in shapes("pad", p)], near.get(pads[0].net, [])
            if some and nearest(its, [shape for shape, _ in some])[0] <= distance:
                continue
            gap, ref = min(((nearest(its, [shape])[0], ref) for shape, ref in some), default=(0, ""))
            bad.append((pads[0], f"{_pin(pads[0])}: " + (f"the nearest one is {ref}, {gap:.1f} mm away" if ref else
                                                         "there is none between this net and a ground")))
        if bad:
            which = f"supply pin {_pin(bad[0][0])}" if len(bad) == 1 else \
                f"{'any' if len(bad) == len(pins) else len(bad)} of its {len(pins)} supply pins"
            out.append(_about(board, parts, n, "capacitor", "medium",
                              f"has no capacitor within {distance:g} mm of {which}", "\n".join(text for _, text in bad),
                              "Put a capacitor close to each supply pin, or accept this if the pin does without.",
                              places=[pad_place(p) for p, _ in bad],
                              pins=[(n, p.number) for p, _ in bad], nets=list(dict.fromkeys(p.net for p, _ in bad))))
    return out


def _apart(board, parts):
    """Capacitors with a ground pad that is set to have no connection to a copper zone, where there is such a zone."""
    grounds, out = _grounds(board), []
    zones = {(z.net, layer) for z in board.zones if not (z.rule or z.teardrop) for layer in z.layers}
    for n, fp in _on_board(board, parts):
        pads = [p for p in fp.pads if p.apart and p.net in grounds and any((p.net, layer) in zones for layer in p.layers)]
        if pads and re.fullmatch(r"C\d+[A-Z]?", fp.ref) and not parts[n].dnp:
            out.append(_about(board, parts, n, "apart", "low", "is kept apart from the ground zone",
                              f"{many(len(pads), 'pad')} of it on {short(pads[0].net)} may not join a copper zone, so its "
                              "current goes the longer way through a track.",
                              "Let the zone join the pad, or accept this if the separate way is meant.",
                              pins=[(n, p.number) for p in pads], nets=list(dict.fromkeys(p.net for p in pads))))
    return out


def _pin(pad):
    return f"{pad.number} ({short(pad.net)})"


def _supply_pins(board, parts):
    """[(number of a part, [the pads of a pin that takes in power, ...])] of every IC: a part with three pins or more
    that is no connector. The ground pins are not among them, although KiCad calls them power inputs too."""
    out, grounds = [], _grounds(board)
    for n, fp in _on_board(board, parts):
        pins = {}
        for p in fp.pads:
            if _power_in(p) and p.copper and not joins_nothing(p.net) and p.net not in grounds and \
                    not SWITCH.fullmatch(p.name):
                pins.setdefault(p.number, []).append(p)
        if pins and len({p.number for p in fp.pads}) > 2 and not parts[n].dnp and not _is_connector(fp):
            out.append((n, [*pins.values()]))
    return out


def _power_in(pad):
    return pad.net and pad.type.split("+")[0] == "power_in"


def _grounds(board):
    """The nets that are a ground by their name, or by the name of a pin that takes in power from them."""
    pads = [p for fp in board.footprints for p in fp.pads if p.net]
    return {p.net for p in pads
            if GROUND.search(short(p.net).upper()) or _power_in(p) and GROUND.search(p.name.upper())}
