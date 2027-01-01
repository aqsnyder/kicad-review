"""The parts of a design: every footprint on the board together with the symbol or symbols it was made from.

A footprint keeps the path of its symbol, "/<sheet id>/.../<symbol id>", without the id of the sheet at the top (KiCad
9, 10 and 11 do the same, also for a project with several sheets at the top). That finds its symbol even if one of the
two has got another reference since. A footprint without a path that leads somewhere is matched by its reference, but
only if no other footprint and no other part of the schematic has the same one.

Nothing is left out and nothing is put together that may be two things: 130 footprints called STITCH1 are 130 parts, two
symbols called R1 are two parts (KiCad's netlist would make them one), and what is only on the board or only on a sheet
is a part as well. Only the units of one symbol make one part. KiCad makes the parts list from the schematic, so what is
only on the board is not in it, and what both have is as the schematic says.
"""
from collections import Counter, defaultdict
from dataclasses import replace

from . import model as M
from .schematic import natural
from .text import readable


def pair(board, schematic):
    """[(number of the footprint or -1, [(number of the sheet, number of the symbol on it), ...]), ...]. board or
    schematic can be None."""
    parts, names, paths = _of_sheets(schematic.sheets if schematic else [])
    footprints = board.footprints if board else []
    found = {}                                          # {part of the sheets: its footprint}
    for f, fp in enumerate(footprints):
        part = paths.get(fp.path)
        # of two footprints with one path (one is a copy) the one with the right reference is meant
        if part is not None and (part not in found or fp.ref == names[part] != footprints[found[part]].ref):
            found[part] = f
    taken, here, there = set(found.values()), Counter(fp.ref for fp in footprints), Counter(names)
    for f, fp in enumerate(footprints):
        if f not in taken and here[fp.ref] == there[fp.ref] == 1:
            found.setdefault(names.index(fp.ref), f)
    left = sorted(set(range(len(footprints))) - set(found.values()))
    return [(found.get(n, -1), some) for n, some in enumerate(parts)] + [(f, []) for f in left]


def _of_sheets(sheets):
    """([[(sheet, number of the symbol), ...] of each part], [its reference], {path of a symbol: number of its part})"""
    parts, names, paths = [], [], {}
    units = defaultdict(dict)                           # {(reference, how many units): {part: the units it has}}
    for i, sheet in enumerate(sheets):
        for k, s in enumerate(sheet.symbols):
            if s.ref.startswith("#"):                   # power symbols, flags and logos
                continue
            some = units[s.ref, s.units]
            single = s.units < 2 or not s.ref[-1:].isalnum()                    # "U?" has no number yet
            part = None if single else next((n for n, has in some.items() if s.unit not in has), None)
            if part is None:
                part = len(parts)
                parts.append([])
                names.append(s.ref)
                some[part] = set()
            parts[part].append((i, k))
            some[part].add(s.unit)
            paths["/" + "/".join([*sheet.ids.split("/")[2:], s.uuid])] = part
    return parts, names, paths


def join(board, schematic, netlist=None):
    """[model.Part], in the order of their references. nets.connect() must have put the nets on the pins before."""
    parts = []
    for f, places in pair(board, schematic):
        fp = board.footprints[f] if f >= 0 else M.Footprint("")
        symbols = sorted((schematic.sheets[i].symbols[k] for i, k in places), key=lambda s: s.unit)
        _name(fp.pads, symbols)
        s = _together(symbols) if symbols else M.Symbol(fp.ref, 1, 1, fp.value, fields=fp.fields, dnp=fp.dnp,
                                                        nobom=fp.nobom or bool(schematic) or not fp.ref)
        parts.append(M.Part(s.ref, s.value, s.footprint or fp.lib, s.description or fp.description,
                            s.datasheet or fp.datasheet, s.fields, s.dnp, s.nobom, f, places,
                            _pins(symbols, fp.pads), s.variants))
    known = {p.ref for p in parts}
    lost = {ref: about for ref, about in (netlist.parts if netlist else {}).items() if ref not in known}
    for ref, (value, lib) in lost.items():
        pins = [(number, readable(name), net, kind) for (r, number), some in netlist.pins.items() if r == ref
                for net, name, kind in some]
        parts.append(M.Part(ref, value, lib, pins=sorted(pins, key=lambda p: natural(p[0]))))
    if lost and schematic:
        schematic.notes.append(f"KiCad's netlist has parts that were not found on the sheets: {', '.join(lost)}")
    return sorted(parts, key=lambda p: natural(p.ref))


def choose(parts, variant):
    """Change the parts to what they are in a design variant (KiCad 10 and newer): not fitted, or another part."""
    for p in parts:
        its = p.variants.get(variant, {})
        fields = {**p.fields, **its.get("fields", {})}
        p.value, p.dnp, p.nobom, p.offboard = (its.get(k, getattr(p, k)) for k in ("value", "dnp", "nobom", "offboard"))
        p.lib, p.datasheet, p.description = (fields.pop(k, own) for k, own in (
            ("Footprint", p.lib), ("Datasheet", p.datasheet), ("Description", p.description)))
        p.fields = fields


def _name(pads, symbols):
    """Give the pads the names and the types of their pins where the board file has none. KiCad writes them into it, but
    a board that a script has made can lack them."""
    pins = {p.number: p for s in symbols for p in s.pins}
    for pad in pads:
        if pad.number in pins and not pad.type:
            pad.name, pad.type = pad.name or readable(pins[pad.number].name), pins[pad.number].type


def _together(units):
    """What the units of a part say, as one symbol. They can differ, and then it is as in KiCad's own parts list: the first
    unit that has a text gives it, a part with one unit that is not fitted is not fitted, and it is left out of the list
    only if all its units are."""
    def first(texts):
        return next(filter(None, texts), "")

    texts = {key: first(getattr(s, key) for s in units) for key in ("value", "footprint", "datasheet", "description")}
    return replace(units[0], **texts, fields={name: first(s.fields.get(name) for s in units)
                                              for s in units for name in s.fields},
                   dnp=any(s.dnp for s in units), nobom=all(s.nobom for s in units),
                   variants={name: its for s in reversed(units) for name, its in s.variants.items()})


def _pins(symbols, pads):
    """[(number, name, net, type)] of the pins on the sheets, and of the pads that none of them has."""
    of_sheets = {(p.number, p.net): (p.number, readable(p.name), p.net, p.type) for s in symbols for p in s.pins}
    numbers = {"", *(number for number, _ in of_sheets)}
    of_board = {(p.number, p.net): (p.number, readable(p.name), p.net, p.type) for p in pads if p.number not in numbers}
    return sorted([*of_sheets.values(), *of_board.values()], key=lambda p: natural(p[0]))
