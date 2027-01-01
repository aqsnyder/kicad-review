"""Read the notes of a review: the file <board>.review.toml, written by hand or by the page.

It holds what people have to say. A `[[note]]` is something that no tool can find; a `[[decision]]` is what somebody
decided about findings of the tools. `[board]` names the board file they were written for, and `[check]` says what a
release needs:

    format = 1

    [[note]]
    id = "N-7f3a2c"               # never changes; without one it is made from the title
    status = "open"               # open or fixed. To accept a note, write a decision about it as about any finding
    severity = "high"             # high, medium or low
    title = "Swap H1 for a bare hole"
    parts = ["H1"]                # also: pins = ["U1.3"], nets = ["/CM5/BL_GPIO24"], x, y, side, sheet

    [[decision]]
    decision = "accept"           # accept: seen, may stay (with a reason and a name). fix: will be fixed, still blocks
    reason = "The antenna needs it"
    by = "..."

    [decision.findings]           # which findings, with what they said then: no longer accepted if a number changes
    DRC-clearance-9b661cca = "Track of GND too close to pad 3 of U5 (SDA): 0.12 mm, needs 0.2 mm"

(For a note: no longer if its title changes.) Instead of this last table `findings = ["DRC-clearance-9b661cca"]` in the
decision accepts them whatever they say. The page ends the file with `[versions]`, by which it knows which of two notes
files has the newer version of a note or a decision. Nothing else goes by it.
`KEYS` below lists every key. A table, a key or a word that is not known is an error that names the note, never a guess:
a note marked "hihg" that lets a release pass is worse than none. The format of 0.1.0 (`[[finding]]`) is read as well.
"""
import datetime
import hashlib
import re
import tomllib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from . import curves
from .errors import ReviewError
from .findings import part_place, pin_place, side_layer
from .model import Finding, Place
from .project import read_file, sha256
from .text import listed, spellings, unescape

FORMAT = 1
# The name of a notes file without a board in it, also as a browser writes it that has saved one before: "(1)" or "-1"
NAMED = re.compile(r"(.+)\.review(?: ?\(\d+\)|-\d+)?\.toml", re.I)
NEED = ("drc", "erc")           # what a release needs if the file does not say
CAPACITOR_DISTANCE = 8.0        # mm
FAR = 100                       # mm: a place further off the board or the sheet than this must be a mistake
HIDDEN = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")       # as in 75-notes.js
LONG = 200                      # letters of a title, as in the form of the page, which a far longer one brings to a stop

SEVERITIES = {"high": "high", "critical": "high", "blocker": "high", "error": "high", "major": "high",
              "medium": "medium", "med": "medium", "warning": "medium", "low": "low", "minor": "low", "info": "low"}


def _words(*words):
    return {w: w for w in words}


# The keys of each table in the order the page writes them, with what they hold: one of KINDS, or one of the words of a
# dict {word: what it stands for}, which may be written in capitals. The page goes by this list as well. What matters most of
# a note stands right below its id: if git joins a file in which this note is a new one with a file in which the last one is
# fixed now, that is a conflict. With other lines between the two, the new note would be fixed.
KEYS = {
    "board": {"file": "text", "sha256": "text"},
    "check": {"need": "texts", "capacitor_distance": "number"},
    "note": {"id": "text", "status": _words("open", "fixed"), "severity": SEVERITIES, "title": "text",
             "text": "text", "suggestion": "text", "author": "text", "date": "date", "parts": "texts", "pins": "texts",
             "nets": "texts", "x": "number", "y": "number", "side": _words("front", "back"), "sheet": "text"},
    "decision": {"findings": "findings", "decision": _words("accept", "fix"), "reason": "text", "by": "text",
                 "date": "date"},
    "versions": {"seen": "texts"},      # for the page alone, see 75-notes.js
}
NEEDS = _words("drc", "erc", "physics", "spice")
KINDS = {
    "text": ("a text in quotes", lambda v: isinstance(v, str)),
    "texts": ('a list of texts, as in ["U1", "U2"]',
              lambda v: isinstance(v, list) and all(isinstance(x, str) for x in v)),
    "findings": ("a list of ids, or a table [decision.findings] of ids with what each of them says",
                 lambda v: KINDS["texts"][1]([*v.values()] if isinstance(v, dict) else v)),
    "number": ("a number, as in 12.5", lambda v: type(v) in (int, float) and abs(v) < 1e6),
    "date": ("a date, as in 2026-12-31", lambda v: isinstance(v, (str, datetime.date))),
}

# How 0.1.0 wrote a note, and the entries that its export and `init-notes` copied into the file from its own checks and
# from KiCad's report, as "severity | tag | title | summary | action".
OLD_KEYS = {"sev": "severity", "summary": "text", "action": "suggestion", "refs": "parts"}
OLD_SIDES = {"top": "front", "bottom": "back"}
OLD_COPIES = re.compile("|".join((
    r"high \| Fab / Thermal \| .* plated through metal core .* \| Consider switching unconnected .* footprints\.",
    r"low \| Fab / Mechanical \| .* unconnected plated mounting holes \| .* assigned\. \| Confirm whether .* to NPTH\.",
    r"med \| Silkscreen \| Hidden silkscreen refdes: .* rework harder\. \| Unhide Reference silkscreen .* density\.",
    r"med \| Silkscreen \| .* overlaps .* cut through the artwork\. \| Shift .* clear of .*'s pads\.",
    r"high \| Assembly / DFM \| Through-hole connector .* barrel fill\. \| Verify connector tail .* an SMT header\.",
    r"med \| BOM \| .* missing MPN \| No MPN / Manufacturer.*\. \| Populate MPN .* turnkey assembly packages\.",
    r"low \| Layout \| .* GND pad has zone_connect=0 \| .* return loop\. \| Verify whether .* pour connection\.",
    r"low \| Documentation \| PCB title-block revision blank .* is empty\. \| Set the board .* match the silkscreen\.",
    r"med \| Documentation \| Revision mismatch: .* will disagree\. \| Update the PCB title .* same revision\.",
    r"low \| Schematic \| Template placeholder notes .* \| Remove unused template boxes .* release\.",
    r"low \| Provenance \| Stale .* study record\(s\): .* SHA-256\. \| Re-run `kicad-.*",
    r"(high|med) \| DRC \(.*\) \| .* \| Resolve in KiCad PCB editor and re-run DRC\.")), re.DOTALL)


@dataclass
class Notes:
    file: str = ""              # its name
    sha256: str = ""
    board: dict = field(default_factory=dict)           # {file, sha256} of the board the notes were written for
    need: list = field(default_factory=lambda: list(NEED))
    capacitor_distance: float = CAPACITOR_DISTANCE
    check: dict = field(default_factory=dict)           # those of these two that stand in the file
    seen: list = field(default_factory=list)            # the numbers of [versions]
    notes: list = field(default_factory=list)           # [dict] with the keys of the file
    decisions: list = field(default_factory=list)       # [dict] with the keys of the file
    messages: list = field(default_factory=list)        # what does not fit, in plain sentences


# ---------------------------------------------------------------- reading
def load(path):
    """The notes of a file. A ReviewError that names what is wrong with it, if there is something."""
    path = Path(path)
    try:
        data = read_file(path)
        file = _shown(tomllib.loads(data.decode("utf-8-sig")))
    except FileNotFoundError:
        raise ReviewError(f"the notes file {path} is not there") from None
    except OSError as e:
        raise ReviewError(f"the notes file {path} cannot be read: {e.strerror}") from None
    except UnicodeDecodeError:
        raise ReviewError(f"{path.name} is not saved as UTF-8: save it as UTF-8 in your editor") from None
    except (ValueError, RecursionError) as e:           # also a number of more digits than Python reads
        raise ReviewError(f"{path.name} is not valid TOML: {e}. A text stands in straight quotes, and each note starts "
                          f"with [[note]]") from None

    notes, wrong, copies = Notes(path.name, hashlib.sha256(data).hexdigest()), [], []
    tables = _tables(file, wrong)
    notes.board = _table("board", tables["board"], "[board]", wrong)
    check = _table("check", tables["check"], "[check]", wrong)
    notes.need = [_word(w, NEEDS, "[check]: need", wrong) for w in check.get("need", NEED)]
    notes.capacitor_distance = check.get("capacitor_distance", CAPACITOR_DISTANCE)
    notes.check = {key: getattr(notes, key) for key in check}
    notes.seen = _table("versions", tables["versions"], "[versions]", wrong).get("seen", [])
    if notes.capacitor_distance <= 0:
        wrong.append("[check]: capacitor_distance must be more than 0")
    for i, old in enumerate(tables["finding"], 1):
        entry = " | ".join(str(old.get(key)) for key in ("severity", "tag", "title", "summary", "action"))
        if OLD_COPIES.fullmatch(entry):
            copies.append(old["title"])
        else:
            notes.notes.append(_note(_new_keys(old), f"finding {i}", wrong))
    notes.notes += [_note(x, f"note {i}", wrong) for i, x in enumerate(tables["note"], 1)]
    notes.decisions = [_decision(x, f"decision {i}", wrong) for i, x in enumerate(tables["decision"], 1)]
    _no_doubles(notes, wrong)
    if wrong:
        raise ReviewError(f"{path.name}: {listed(wrong, 5, '; ')}")
    for note in notes.notes:
        title = note["title"]
        if len(title) > LONG:                           # the page writes the file anew, so the rest must not get lost
            note["title"], note["text"] = title[:LONG], "\n\n".join(filter(None, (title, note.get("text"))))
            notes.messages.append(f'the title of the note "{title[:40]}..." has more than {LONG} letters: all of it now '
                                  f"stands at the top of its text")
            for its in (d["findings"] for d in notes.decisions):        # who has signed it off has signed the whole title
                if its.get(note["id"]) == title:
                    its[note["id"]] = note["title"]
    if copies:
        notes.messages.append("left out, because kicad-review 0.1.0 had copied it from its own findings: "
                              + listed(copies, 3, "; "))
    return notes


def _shown(value):
    """A value of the file with its texts as page.py writes them into a page: for signs that nobody sees stands another one.
    Else two notes could be one there, and a title the same that is another one here."""
    if isinstance(value, dict):
        return {_shown(k): _shown(v) for k, v in value.items()}
    if isinstance(value, list):
        return [*map(_shown, value)]
    return HIDDEN.sub("\ufffd", value) if isinstance(value, str) else value


def _tables(file, wrong):
    """{name: table or list of tables} of a file, with an empty one for each that it does not have."""
    out = {"board": {}, "check": {}, "versions": {}, "note": [], "decision": [], "finding": []}
    for name, value in file.items():
        if name == "format":
            if value != FORMAT:
                wrong.append(f"format {value!r} is not known, this kicad-review reads format {FORMAT}")
        elif name in ("board", "check", "versions") and not isinstance(value, dict):
            wrong.append(f"{name} must be written as one table, [{name}]")
        elif name in ("note", "decision", "finding") and not (isinstance(value, list) and value
                                                              and all(isinstance(x, dict) for x in value)):
            wrong.append(f"each {name} must be written as a table of its own, [[{name}]]")
        elif name not in out:
            wrong.append(f"{name} is not known (known: format, [board], [check], [[note]], [[decision]] and [versions])")
        else:
            out[name] = value
    return out


def _table(name, table, where, wrong):
    """The keys of one table that are right, with their words in the spelling of KEYS."""
    out = {}
    for key, value in table.items():
        kind = KEYS[name].get(key)
        if kind is None:
            wrong.append(f"{where}: {key} is not known (known: {', '.join(KEYS[name])})")
        elif isinstance(kind, dict):
            out[key] = _word(value, kind, f"{where}: {key}", wrong)
        elif not KINDS[kind][1](value):
            what = 'a list, as in ["drc", "erc"]' if key == "need" else KINDS[kind][0]
            wrong.append(f"{where}: {key} must be {what}")
        else:
            out[key] = value.date() if isinstance(value, datetime.datetime) else value          # without the time
    return out


def _word(value, words, where, wrong):
    known = words.get(str(value).strip().lower())
    if known is None:
        *some, last = dict.fromkeys(words.values())
        wrong.append(f"{where} {value!r} is not known, use {', '.join(some)} or {last}")
    return known


def _note(table, where, wrong):
    title = table.get("title")
    where += f' ("{" ".join(title.split())[:60]}")' if isinstance(title, str) else ""
    if str(table.get("status")).strip().lower() == "accepted":
        wrong.append(f"{where}: to accept a note, name its id in a [[decision]], as for any other finding")
        table = {**table, "status": "open"}
    note = _table("note", table, where, wrong)
    if _empty(note.get("title", "?" if "title" in table else "")):
        wrong.append(f"{where} has no title")
    if "severity" not in table:
        wrong.append(f"{where} has no severity: high, medium or low")
    if ("x" in table) != ("y" in table):
        wrong.append(f"{where} has only one of x and y")
    return {"status": "open", **note}


def _empty(text):
    """Is there nothing to be seen in it? Some signs have no width."""
    return not any(sign.isprintable() and sign != " " for sign in text)


def _new_keys(old):
    """An entry of 0.1.0 with the keys of a [[note]]. Its tag goes in front of its text."""
    note = {OLD_KEYS.get(k, k): v for k, v in old.items() if k not in ("tag", "side")}
    note.setdefault("severity", "medium")             # what 0.1.0 took it for
    if old.get("side", "xray") != "xray":
        note["side"] = OLD_SIDES.get(str(old["side"]), old["side"])
    if old.get("tag", "Review Note") != "Review Note":
        note["text"] = f"{old['tag']}: {note['text']}" if note.get("text") else str(old["tag"])
    return note


def _decision(table, where, wrong):
    decision = _table("decision", table, where, wrong)
    some = decision.get("findings", [])
    decision["findings"] = some if isinstance(some, dict) else dict.fromkeys(some, "")      # {id: what it said}
    if not table.get("findings"):
        wrong.append(f"{where} names no findings")
    if "decision" not in table:
        wrong.append(f"{where} does not say whether to accept or to fix")
    for key, what in (("reason", "without a reason"), ("by", "without saying by whom")):
        if decision.get("decision") == "accept" and _empty(decision.get(key, "?" if key in table else "")):
            wrong.append(f"{where} accepts {', '.join([*decision['findings']][:3])} {what}")
    return decision


def _no_doubles(notes, wrong):
    """Refuse an id that two notes have, or a finding that two decisions name. A note without an id is given one that
    stays the same as long as its title does."""
    used = {}
    for note in notes.notes:
        name, title = note.get("id"), note.get("title", "")
        if name in used:
            wrong.append(f'two notes have the id {name}: "{used[name]}" and "{title}"')
        if name:
            used[name] = title
    for note in notes.notes:
        title, n = note.get("title", ""), 0
        while not note.get("id"):
            name = "N-" + hashlib.sha256(f"{title}{n or ''}".encode()).hexdigest()[:6]
            if name not in used:
                note["id"], used[name] = name, title
            n += 1
    for name, times in Counter(f for d in notes.decisions for f in d["findings"]).items():
        if times > 1:
            wrong.append(f"{name} is decided more than once")


# ---------------------------------------------------------------- as findings
def findings(notes, board, schematic, parts):
    """The notes as findings. What they name and the design does not have goes into `notes.messages`. A ReviewError if
    they were written for another board: what somebody accepted there must not let this one pass."""
    out, said, nets = [], _written_for(notes, board, schematic), _net_names(board, schematic, parts)
    for note in notes.notes:
        f = Finding(note["id"], "note", rule=note["id"], group=note["title"], severity=note["severity"],
                    title=note["title"], text=note.get("text", ""), advice=note.get("suggestion", ""),
                    status=note["status"], note=note)
        unknown = _link(f, parts, nets)
        sheet = _sheet(note.get("sheet"), schematic)
        if sheet is None:
            unknown.append(f"the sheet {note['sheet']}")
        else:
            f.places = _places(f, sheet, board, schematic, parts)
        if unknown:
            said.append(f'the note "{f.title}" names {", ".join(unknown)}: this design has nothing of that name')
        if "x" in note and f.places and _far_off(f.places[0], board, schematic):
            said.append(f'the place of the note "{f.title}", x = {note["x"]} and y = {note["y"]}, is far off the '
                        + ("board" if sheet < 0 else "sheet"))
        out.append(f)
    said = [" ".join(m.split()) for m in said]
    notes.messages += [m for m in said if m not in notes.messages]
    return out


def _written_for(notes, board, schematic):
    """What to say if the notes were written for this board as it was. The page names the schematic if there is none.
    Without [board] the name of the file says it: motor.review.toml is for the board motor."""
    file, this = notes.board.get("file", "").replace("\\", "/").rsplit("/", 1)[-1], (board or schematic).path
    if not file and (named := NAMED.fullmatch(notes.file)):
        file = named[1] + this.suffix
    if file and Path(file).stem.casefold() != this.stem.casefold():
        raise ReviewError(f"{notes.file} was written for {file}, and this is {this.name}: if its notes and decisions "
                          f"are right for this board too, write file = \"{this.name}\" into its table [board]")
    was = notes.board.get("sha256", "")
    if board and was not in ("", board.sha256) and any("x" in n for n in notes.notes) and sha256(board.path, was) != was:
        return ["the board has changed since the notes were saved: places given as x and y may be off"]
    return []


def _net_names(board, schematic, parts):
    """{name: [net, ...]}: every way to write a net, with the nets it fits. The full name comes first."""
    nets = {net for part in parts for _, _, net, _ in part.pins}
    if board:
        nets.update(x.net for x in (*board.tracks, *board.vias, *board.zones, *board.drawn))
    for sheet in schematic.sheets if schematic else []:
        nets.update(x.net for x in (*sheet.wires, *sheet.labels))
    nets.discard("")
    names = {net: [net] for net in nets}
    for net in sorted(nets):
        for name in spellings(net) - nets:
            names.setdefault(name, []).append(net)
    return names


def _link(f, parts, nets):
    """Put the parts, pins and nets that a note names on its finding. Returns those that are not there."""
    unknown = []
    for ref in f.note.get("parts", []):
        some = [i for i, part in enumerate(parts) if part.ref == ref]
        f.parts += some
        unknown += [] if some else [f"the part {ref}"]
    for name in f.note.get("pins", []):
        ref, _, number = name.rpartition(".")
        some = [i for i, part in enumerate(parts) if part.ref == ref and any(pin[0] == number for pin in part.pins)]
        f.parts += some
        f.pins += [(i, number) for i in some]
        unknown += [] if some else [f"the pin {name}" + ("" if ref else " (write U1.3 for pin 3 of U1)")]
    for name in f.note.get("nets", []):
        f.nets += nets.get(name, [])
        unknown += [] if name in nets else [f"the net {name}"]
    f.parts, f.nets = list(dict.fromkeys(f.parts)), list(dict.fromkeys(f.nets))
    return unknown


def _sheet(path, schematic):
    """The number of the sheet a note names, -1 if it names none, None if there is no such sheet."""
    if not path:
        return -1
    wanted = f"/{path.strip('/')}/".replace("//", "/")
    sheets = schematic.sheets if schematic else []
    return next((i for i, sheet in enumerate(sheets) if wanted in (sheet.path, unescape(sheet.path))), None)


def _places(f, sheet, board, schematic, parts):
    """The place a note gives, else those of its pins, else of its parts, else the middle of its sheet."""
    if "x" in f.note:
        layer = side_layer(board, f.note["side"]) if board and sheet < 0 and "side" in f.note else ""
        return [Place(f.note["x"], f.note["y"], layer, sheet)]
    pins = [pin_place(parts[i], number, board, schematic, sheet) for i, number in f.pins]
    places = [p for p in pins if p] or [p for i in f.parts if (p := part_place(parts[i], board, schematic, sheet))]
    if not places and sheet >= 0:
        places = [Place(schematic.sheets[sheet].width / 2, schematic.sheets[sheet].height / 2, sheet=sheet)]
    return places


def _far_off(place, board, schematic):
    if place.sheet >= 0:
        x0, y0, x1, y1 = 0, 0, schematic.sheets[place.sheet].width, schematic.sheets[place.sheet].height
    else:
        points = [p for outline in board.outlines for p in outline] if board else []
        x0, y0, x1, y1 = curves.box(points or [(place.x, place.y)])
    return max(x0 - place.x, place.x - x1, y0 - place.y, place.y - y1) > FAR
