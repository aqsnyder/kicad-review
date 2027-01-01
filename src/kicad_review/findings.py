"""What all findings have in common, wherever they come from: their order, their ids, the decisions about them, and the
place of the part or pin they are about.

A finding blocks a release if it is high and open. A decision of the notes file changes that: "accept" (seen, may stay,
with a reason and a name) takes it out of the way, "fix" only says that somebody will see to it.
"""
import re

from . import curves
from .model import Place
from .text import listed, printable, readable, short

SEVERITIES = ("high", "medium", "low")
SOURCES = ("note", "check", "drc", "parity", "erc", "study")    # in the order of a list


def sort(findings):
    """The findings in the order to work through them: what blocks first, then by severity, source, kind and place."""
    def key(f):
        at = f.places[0] if f.places else Place(0, 0)
        return (not f.blocks, SEVERITIES.index(f.severity), SOURCES.index(f.source), f.group,
                at.sheet, at.y, at.x, f.id)
    return sorted(findings, key=key)


def counts(findings):
    """{severity: {status: how many}}, with all three of both."""
    out = {s: {"open": 0, "accepted": 0, "fixed": 0} for s in SEVERITIES}
    for f in findings:
        out[f.severity][f.status] += 1
    return out


def unique_ids(findings):
    """Give a second finding with the same id the ending "-2", a third one "-3"."""
    used = set()
    for f in findings:
        wanted, n = f.id, 1
        while f.id in used:
            n += 1
            f.id = f"{wanted}-{n}"
        used.add(f.id)


def apply(findings, decisions, looked=None):
    """Put the decisions of the notes file on the findings they name. Returns a sentence for each one that names a
    finding which is not there, and for each finding that was accepted when it said something else. looked: the sources
    that were looked at this time, if not all of them were: a finding of KiCad's design rules is not gone because KiCad
    was not run."""
    by_id, messages = {f.id: f for f in findings}, []
    for d in decisions:
        gone = []
        for name, said in d["findings"].items():
            f, source = by_id.get(name), name.split("-")[0].lower()
            if f and said and d["decision"] == "accept" and not _still_says(f, said):
                messages.append(f'{name} was accepted when it said "{said}". Now it says "{f.title}"'
                                + (", so it is open again" if f.status == "open" else ""))
            elif f:
                f.decision = {**{k: d.get(k, "") for k in ("decision", "reason", "by", "date")}, "said": said}
                f.status = f.status if f.status == "fixed" else "accepted" if d["decision"] == "accept" else "open"
            elif looked is None or source in looked or source not in SOURCES:
                gone.append(name)
        if gone:
            what = "accepted" if d["decision"] == "accept" else "marked to be fixed"
            messages.append(f"{listed(gone, 3)}: {what} in the notes, but not among the findings now")
    return messages


def _still_says(f, said):
    """Is it what somebody has accepted? What can get worse in a finding of a tool are the numbers in its title, without
    those of names such as U5, and it can be about another net. KiCad gives its items in any order, and a net that it has
    named after a part, as Net-(D1-K), gets another name when that part gets another number. A note says the same only if
    its title is the same. The page has the same rule: stillSays in 75-notes.js. It has one sign in the place of all that
    nobody sees, so they are the same here too."""
    title, said = printable(f.title), printable(said)

    def numbers(title):
        return sorted(re.findall(r"(?<![\w.])\d(?:[\w.]*\w)?", title))

    def bare(text):
        return re.sub(r"(Net|unconnected)-\(\S*\)", r"\1-()", text)

    def nets(title):                                        # GND is not in AGND, and USB_D not in USB_D+
        return {net for net in f.nets for name in (short(net), readable(net))
                if re.search(rf"(?<![^\s(]){re.escape(bare(printable(name)))}(?![^\s:;,.)])", bare(title))}
    return said == title or f.source != "note" and numbers(said) == numbers(title) and nets(title) <= nets(said)


# ---------------------------------------------------------------- where the part or pin of a finding is
def part_place(part, board, schematic, sheet=-1):
    """The middle of a part on the board, else the place of its first symbol. With the number of a sheet: the place of
    its first symbol there. None if it is not there."""
    if board and part.footprint >= 0 and sheet < 0:
        return footprint_place(board.footprints[part.footprint], board)
    for s, n in part.symbols if schematic else []:
        if sheet in (-1, s):
            symbol = schematic.sheets[s].symbols[n]
            return Place(symbol.x, symbol.y, sheet=s)
    return None


def pin_place(part, number, board, schematic, sheet=-1):
    """The same for one of its pins: its pad on the board, else the end that a wire joins."""
    if board and part.footprint >= 0 and sheet < 0:
        for pad in board.footprints[part.footprint].pads:
            if pad.number == number:
                return pad_place(pad)
    for s, n in part.symbols if schematic else []:
        for pin in schematic.sheets[s].symbols[n].pins if sheet in (-1, s) else []:
            if pin.number == number:
                return Place(pin.x, pin.y, sheet=s)
    return None


def footprint_place(fp, board):
    """The middle of a footprint."""
    return Place(*curves.middle(fp.body or [(fp.x, fp.y)]), side_layer(board, fp.side))


def pad_place(pad):
    """The middle of a pad, and its layer if it is on one only."""
    return Place(pad.x, pad.y, pad.layers[0] if len(pad.layers) == 1 else "")


def side_layer(board, side):
    """The outer copper layer of a side, "front" or "back": the layer that a place on this side is given."""
    return board.copper[-1 if side == "back" else 0] if board.copper else ""
