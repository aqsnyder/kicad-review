"""One review: all that is known about a project now, and whether it may be released.

make() reads the project, lets KiCad check it, reads the studies and the notes, and puts together what stands in the way of
a release. It writes nothing: the page, the record and what the command line prints are made from the Review it gives.

What was not looked at matters as much as what was found. Everything that can be checked gets a line in `checked`, and one
that is needed and not done means that there is no OK, whatever else was found.
"""
import html
import os
import re
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

from . import checks, findings, nets, notes, parts, pcb, picture, project, rules, schematic, simple, solid, studies
from .errors import ReviewError
from .model import Checked
from .text import for_xml, listed, many

DRC, ERC, PARITY = "Design rules (DRC)", "Electrical rules (ERC)", "Board against schematic"
STUDY = {"error": "failed", "unreadable": "failed", "missing": "missing"}      # the others were done, also if they failed


@dataclass
class Review:
    project: object
    kicad: object = None                                # kicad.KiCad, None if it was not found or not wanted
    board: object = None                                # model.Board
    schematic: object = None                            # model.Schematic
    nets: dict = field(default_factory=dict)            # {full name: class}
    parts: list = field(default_factory=list)           # [model.Part]
    studies: list = field(default_factory=list)         # [model.Study]
    findings: list = field(default_factory=list)        # [model.Finding], the first to look at first
    notes: object = None                                # notes.Notes, None if there is no notes file
    messages: list = field(default_factory=list)        # about the notes: what they name and the design does not have
    need: list = field(default_factory=list)            # what must have been checked: some of notes.NEEDS
    checked: list = field(default_factory=list)         # [model.Checked]
    reports: list = field(default_factory=list)         # [{kind, file, sha256, date, kicad}] of KiCad that were given
    settings: dict = field(default_factory=dict)        # {file with settings of the studies: its checksum}
    git: dict = None                                    # {commit, dirty}
    variant: str = ""                                   # the design variant that is reviewed; "" is the default
    pictures: dict = field(default_factory=dict)        # {by, layers: {name: picture}, sheets: [picture], solid}

    @property
    def result(self):
        """"unchecked" if something that is needed was not checked, else "fail" if a finding blocks, else "pass"."""
        if any(c.needed and c.state != "done" for c in self.checked):
            return "unchecked"
        return "fail" if any(f.blocks for f in self.findings) else "pass"


def make(pro, kicad=None, drc="", erc="", notes_file="", need=None, variant="", check=True, draw=False):
    """The review of a project (project.find). drc, erc: reports of KiCad to use instead of making them. notes_file:
    another one than the project's own, or None to do without notes. need: what must have been checked, instead of what
    the notes file or notes.NEED says. check=False leaves KiCad's checks out."""
    r = Review(pro, kicad, variant=variant)
    given = {"drc": _given(r, drc, "drc"), "erc": _given(r, erc, "erc")}
    its_notes = pro.notes if notes_file == "" and pro.notes.is_file() else notes_file
    if its_notes:
        r.notes = notes.load(its_notes)
    read = r.notes.file if r.notes else pro.notes.name
    for f in sorted(pro.folder.glob("*.toml*")) if notes_file is not None else ():
        # a browser saves motor.review (1).toml beside an older one
        if f.name.startswith(f"{pro.name}.review") and f.suffix in (".toml", ".txt") and f.name != read:
            pro.warnings.append(f"{f.name} is not read: the notes of this board are in {read}")
    r.need = list(need if need is not None else r.notes.need if r.notes else notes.NEED)
    started = time.time()
    with tempfile.TemporaryDirectory(prefix="kicad-review-", ignore_cleanup_errors=True) as tmp, \
            ThreadPoolExecutor(3) as pool:
        jobs = {}

        def run(name, work, *args):
            jobs[name] = pool.submit(_try, work, *args)

        if kicad and check and pro.board and not given["drc"]:
            run("drc", kicad.drc, pro.board, variant)
        if kicad and check and _skips_rules(given["drc"], kicad) and _has_rules(pro):
            run("rules", kicad.reads_rules, pro.rules)
        if kicad and pro.schematic:
            run("netlist", kicad.netlist, pro.schematic)
            if check and not given["erc"]:
                run("erc", kicad.erc, pro.schematic)
        try:
            if pro.board:
                r.board = pcb.read(pro.board, pro.variables)
            if pro.schematic:
                r.schematic = schematic.read(pro.schematic, pro.variables, pro.settings, kicad.major if kicad else 0)
            if variant and not (r.schematic and variant in r.schematic.variants):
                known = ", ".join(r.schematic.variants) if r.schematic and r.schematic.variants else "none"
                raise ReviewError(f"this design has no variant {variant} (its variants: {known})")
            if draw and r.board:
                run("solid", _solid, r, Path(tmp) / "board.glb")
                run("layers", _layers, r, Path(tmp) / "layers")
            if draw and r.schematic:
                run("sheets", _drawn_sheets, r, Path(tmp) / "sheets")
            done = {name: job.result() for name, job in jobs.items()}
        except BaseException:
            pool.shutdown(cancel_futures=True)
            raise

    if draw:
        layers, sheets, body = ((done.pop(name, None) or [(None, [])])[0] for name in ("layers", "sheets", "solid"))
        pro.warnings += layers[1] + sheets[1] + body[1]
        made = [*(layers[0] or {}).values(), *(sheets[0] or [])]
        r.pictures = {"by": "simple" if any(p.get("simple") for p in made) else "kicad", "layers": layers[0] or {},
                      "sheets": sheets[0] or [], "solid": body[0]}
    netlist = None
    if "netlist" in done:
        text, error = done["netlist"]
        netlist = nets.read_netlist(text) if text else None
        if error:
            pro.warnings.append(f"KiCad could not make its netlist, so net names are worked out here: {error}")
    if r.schematic:
        r.nets = nets.connect(r.schematic, netlist, r.board)
    r.parts = parts.join(r.board, r.schematic, netlist)
    if variant:
        parts.choose(r.parts, variant)
    r.git = project.git(pro.folder, [*_design(r), *studies.settings(pro), its_notes])

    for f in studies.settings(pro):                     # before they are read, so that status sees a later change
        with suppress(OSError):                         # one that cannot be opened is a finding
            r.settings[f.name] = project.sha256(f)
    r.studies = studies.read(pro, r.board, r.schematic)
    _sheets(r, netlist)
    _variants(r)
    r.findings = _drc(r, given["drc"], done, "drc" in r.need)
    r.findings += _erc(r, given["erc"], done.get("erc"), "erc" in r.need)
    settings = {"variables": pro.variables, "no_project": "" if pro.pro else f"{pro.name}.kicad_pro",
                "capacitor_distance": r.notes.capacitor_distance if r.notes else notes.CAPACITOR_DISTANCE}
    r.findings = checks.run(r.board, r.schematic, r.parts, settings, r.findings)
    own = checks.checked(r.board, r.schematic, r.parts, settings)
    own[0].key = ("check",)
    r.checked += own
    r.findings += studies.findings(r.studies, r.parts)
    _studies(r)
    if check:
        _meanwhile(r, started)
    findings.unique_ids(r.findings)
    if r.notes:
        its = notes.findings(r.notes, r.board, r.schematic, r.parts)
        if taken := {f.id for f in r.findings} & {f.id for f in its}:       # a sign-off of the note would be one of both
            raise ReviewError(f"{r.notes.file}: a note cannot have the id of a finding ({listed(sorted(taken))}): give it "
                              "another one")
        r.findings += its
        r.messages = [*r.notes.messages, *findings.apply(r.findings, r.notes.decisions, _looked(r))]
    r.findings = findings.sort(r.findings)
    return r


def _given(r, file, kind):
    """A report of KiCad that was given, None without one. The review keeps which file it was."""
    if not file:
        return None
    file, report = Path(file), rules.load(file, kind)
    r.reports.append({"kind": kind, "file": file.name, "sha256": project.sha256(file),
                      "date": str(report.get("date", "")), "kicad": report["kicad_version"]})
    return {**report, "written": file.stat().st_mtime}


def _try(work, *args):
    """(what it gives, "") or (None, why it did not work): one job of KiCad must not stop the others."""
    try:
        return work(*args), ""
    except ReviewError as e:
        return None, str(e)


def _sheet_files(r):
    return [r.schematic.path.parent / f for f in r.schematic.files] if r.schematic else []


def _design(r):
    """The files of the design that the answer is about."""
    return [f for f in (r.project.pro, r.project.board, r.project.rules, *_sheet_files(r)) if f]


# ---------------------------------------------------------------- the lines of what was checked
def _sheets(r, netlist):
    """Without every sheet no answer about the schematic is one, whatever KiCad says about the rest. KiCad leaves out a
    sheet that it cannot read and does not say so: then nothing on that sheet is in its netlist."""
    if not r.schematic:
        return
    said = [f"missing or not to be read: {', '.join(r.schematic.missing)}"] if r.schematic.missing else []
    if netlist:
        ids, lost = {uuid for _, uuid in netlist.refs}, []
        for sheet in r.schematic.sheets:
            some = [s for s in sheet.symbols if s.pins and not (s.power or s.ref.startswith("#"))]
            if some and not any(s.uuid in ids or s.ref in netlist.parts for s in some):
                lost.append(sheet.file)
        if lost:
            said.append(f"KiCad {r.kicad.version} cannot read {', '.join(dict.fromkeys(lost))} and has left out what "
                        f"is on it")
    if said:
        r.checked.append(Checked("Sheets", "failed", "; ".join(said), bool(r.need)))


def _variants(r):
    """A review is about one design variant, and says which others there are. The tools for the studies know none."""
    others = [f'{x} (--variant "{x}")' if " " in x else f"{x} (--variant {x})"
              for x in (r.schematic.variants if r.schematic else ()) if x != r.variant]
    others = ["the default one", *others] if r.variant else others
    if others:
        text = f"this is {r.variant or 'the default one'}. Not looked at: {', '.join(others)}"
        text += ". The studies are about the default one" if r.variant and r.studies else ""
        r.checked.append(Checked("Design variants", "skipped", text, False))


def _drc(r, given, done, needed):
    """The findings of KiCad's design rule check, and its lines in `checked`."""
    if not r.board:
        r.checked.append(Checked(DRC, "missing", _there_is_no(r, "board", "erc"), needed))
        return []
    depends = [r.project.rules, *_sheet_files(r)] if given and given.get("schematic_parity") else [r.project.rules]
    report = _report(r, DRC, "drc", r.board.path, given, done.get("drc"), needed, [f for f in depends if f])
    if report is None:
        return []
    if _skips_rules(given, r.kicad) and _has_rules(r.project):
        _own_rules(r, done.get("rules"), needed)
    some = rules.drc(report, r.board, r.parts, r.schematic, r.project.rules)
    some += rules.not_looked_for(report, r.project.settings, r.project.rules)
    differences = sum(f.source == "parity" for f in some)
    if not r.schematic:
        r.checked.append(Checked(PARITY, "skipped", "there is no schematic", False))
    elif differences or not given:
        where = "" if given or report.get("variant", "") == r.variant else " in the default variant"
        r.checked.append(Checked(PARITY, "done", many(differences or "no", "difference") + where, needed, ("parity",)))
    else:
        r.checked.append(Checked(PARITY, "skipped", "the given report holds no difference, and does not say whether KiCad "
                                 "compared them (it does with --schematic-parity). kicad-review has compared the parts, "
                                 "pins and nets, but not the values and footprints", False))
    return some


def _skips_rules(given, kicad):
    """KiCad 9 and 10 stop reading a file with custom rules at a mistake and say nothing. KiCad 11 says so."""
    return int(str(given.get("kicad_version") or 0).split(".")[0]) < 11 if given else bool(kicad) and kicad.major < 11


def _has_rules(pro):
    """Is there something in the file with the custom rules, beside comments and the number of its version? It need not be a
    rule: git on Windows writes a link as a text, and then KiCad skips the name of another file."""
    text = project.read_text(pro.rules, "replace") if pro.rules else ""
    return bool(re.sub(r"(?m)^\s*#.*|\(version\s+\d+\)", "", text).strip())


def _own_rules(r, looked, needed):
    """Has KiCad read the project's custom rules? looked: (yes or no, why it could not be found out), None without KiCad."""
    file, look = r.project.rules.name, "Board Setup > Custom Rules, Check Rule Syntax"
    if not looked:
        state, text = "skipped", f"KiCad says nothing if a mistake in {file} makes it skip rules. {look} tells"
    elif looked[1]:
        state, text = "failed", f"whether KiCad reads {file} could not be found out: {looked[1]}"
    elif looked[0]:
        state, text = "done", f"KiCad reads {file}"
    else:
        state, text = "failed", f"KiCad has skipped rules in {file} because of a mistake in it. {look} says where it is"
    r.checked.append(Checked("Custom rules", state, text, needed and state != "skipped"))


def _erc(r, given, made, needed):
    if not r.schematic:
        r.checked.append(Checked(ERC, "missing", _there_is_no(r, "schematic", "drc"), needed))
        return []
    report = _report(r, ERC, "erc", r.schematic.path, given, made, needed, _sheet_files(r))
    return rules.erc(report, r.schematic, r.parts) if report is not None else []


def _there_is_no(r, what, other):
    """A project can be without one of the two. Who says so in the notes file also gets an OK from status."""
    return f'there is no {what}. If that is right, write need = ["{other}"] below [check] in {r.project.notes.name}. ' \
           f"For this once --need {other} is enough"


def _report(r, what, kind, file, given, made, needed, depends):
    """KiCad's report, given or made now, or None, and the lines that say so. depends: the other files it is about."""
    if given is not None:
        old = rules.fits(given, file, kind, depends)
        report, state = given, "stale" if old else "done"
        text = f"the given report of KiCad {given['kicad_version']}: " \
               f"{old or rules.summary(given, kind) + _unsaid(r, given, kind)}"
    elif made is None:
        why = "left out" if r.kicad else f"there is no KiCad to run it: name its kicad-cli with --kicad-cli or KICAD_CLI, " \
                                         f"or give a report with --{kind}"
        r.checked.append(Checked(what, "missing", why, needed))
        return None
    elif made[1]:
        r.checked.append(Checked(what, "failed", made[1], needed))
        return None
    else:
        report, state = made[0], "done"
        where = "" if report.get("variant", "") == r.variant else ", run for the default variant"
        text = f"KiCad {r.kicad.version}{where}: {rules.summary(report, kind)}"
    r.checked.append(Checked(what, state, text, needed, (kind,)))
    own, usual = (rules.switched_off(report, r.project.settings, kind, usual) for usual in (False, True))
    some = rules.custom(r.project.rules) or [] if kind == "drc" else []
    custom = [name for name, said in some if rules.lets_pass(said, report)]
    pins = rules.may_be_joined(r.project.settings) if kind == "erc" else []
    text = [f"{words}: {names}" for words, names in (
        (f"This project has {many(len(own), 'rule')} switched off", ", ".join(own)),
        ("These custom rules let everything pass that they are about", ", ".join(custom)),
        ("The Pin Conflicts Map of this project lets pins be joined that are a conflict in every new project",
         listed(pins)),
        (f"KiCad has {many(len(usual), 'rule')} switched off in every new project", ", ".join(usual))) if names]
    if text:
        r.checked.append(Checked(f"{what}: switched off", "skipped", ". ".join(text), False))
    return report


def _unsaid(r, given, kind):
    """What a given report leaves open. That of ERC names its sheets by their ids, so rules.erc knows whose it is."""
    text = "; it does not say for which variant KiCad was run" if r.schematic and r.schematic.variants else ""
    if kind == "erc":
        return text
    if given["violations"]:
        text += "; it does not say whether KiCad was asked for all errors of each track (--all-track-errors)"
    named = {i.get("uuid") for v in rules.items(given, kind) for i in v["items"]}
    if not any(x.uuid in named for _, x in r.board.items()):
        text += ". Nothing in the given report shows that it is of this very board, only the file name fits"
    return text


def _studies(r):
    """A study that failed, is out of date or was never run is a finding, so that it can be signed off like one. Only if a
    tool's studies are needed and there are none at all, something was not checked. The self-test of kicad-physics is none:
    it says that the board can be read, and nothing about the design."""
    some = {s.tool for s in r.studies if (s.tool, s.name) != (studies.PHYSICS, "selftest")}
    for tool, more in ("physics", " beside the self-test"), ("spice", ""):
        if tool in r.need and f"kicad-{tool}" not in some:
            r.checked.append(Checked(f"Studies of kicad-{tool}", "missing", f"none is set up{more}", True))
    for s in r.studies:
        r.checked.append(Checked(f"{s.title} ({s.tool})", "stale" if s.stale else STUDY.get(s.state, "done"),
                                 s.state + (f", but {' and '.join(s.stale)} changed since" if s.stale else
                                            f", but {studies.not_here(s)}" if s.away else ""), False,
                                 ("study", s.tool, s.name)))


def _meanwhile(r, started):
    """KiCad reads the files by itself. If one was saved since it started, the answer may be about the old and the new
    design at once. A time that is still to come is a wrong one, not that of a change."""
    late = [f.name for f in _design(r) if f.is_file() and started < f.stat().st_mtime <= time.time()]
    if late:
        r.checked.append(Checked("The design as it is now", "failed", f"{', '.join(late)} changed while the check was "
                                 "running, so run it again", bool(r.need)))


def _looked(r):
    """The sources of findings that were looked at this time: a decision about another one is not out of date."""
    done = {c.what for c in r.checked if c.state in ("done", "stale")}
    return {"check", "note", "study"} | {k for k, what in (("drc", DRC), ("erc", ERC), ("parity", PARITY)) if what in done}


# ---------------------------------------------------------------- the pictures
# Each gives (pictures, what to say about them). They are KiCad's own; what KiCad has not drawn is drawn here, simplified.
def _layers(r, folder):
    """{layer: picture} of the board"""
    names = [x.name for x in r.board.layers]
    files, said = _files(r, "the board", lambda: r.kicad.layers(r.board.path, names, folder, r.variant))
    out = {}
    for x in r.board.layers:
        pours = [points for z in r.board.zones for layer, points in z.fills if layer == x.name]
        out[x.name] = made = _picture(r, f"the layer {x.title}", files.get(x.name), pours, said) or \
            {**simple.layer(r.board, x.name), "simple": 1}
        made["color"] = made["color"] or simple.LAYERS.get(x.name, "")      # KiCad's file of an empty layer has none
    return out, said + _folders(r, "the board", [r.board.path], said)


def _drawn_sheets(r, folder):
    """[picture] of the sheets of the schematic, in their order"""
    files, said = _files(r, "the schematic", lambda: r.kicad.sheets(r.schematic.path, folder, r.variant))
    out = []
    for i, x in enumerate(r.schematic.sheets):
        file = files.get(r.kicad.sheet_file(r.schematic, x)) if files else None
        if files and not file:
            said.append(f"the sheet {x.path} is shown as a simplified drawing: which of KiCad's drawings is its own is "
                        "not sure")
        out.append(_picture(r, f"the sheet {x.path}", file, (), said) or {**simple.sheet(r.schematic, i), "simple": 1})
    return out, said + _folders(r, "the schematic", [f for f in _sheet_files(r) if f.is_file()], said)


def _folders(r, what, files, said):
    """_picture finds the folders of this computer in KiCad's drawing if they stand there as one text. A text in a box is
    broken at a space, and a board has one in an outline font only as shapes: then the files tell."""
    if not r.kicad or any("${FILEPATH}" in x for x in said):
        return []
    return [f"{what} can show the folders of this computer, because a text in {f.name} has the variable ${{FILEPATH}}: "
            f"${{FILENAME}} gives the name of the file alone"
            for f in files if "${FILEPATH}" in project.read_text(f, "replace")]


def _solid(r, file):
    """The 3D models of the board's parts, None without KiCad."""
    if r.kicad:
        try:
            return solid.read(Path(r.kicad.glb(r.board.path, file, r.variant)).read_bytes(), r.board), []
        except ReviewError as e:
            return None, [f"the 3D view has no parts, because KiCad could not export them: {e}"]
    return None, []


def _files(r, what, draw):
    if r.kicad:
        try:
            return draw(), []
        except ReviewError as e:
            return {}, [f"KiCad could not draw {what}, a simplified drawing is shown: {e}"]
    return {}, []


def _picture(r, name, file, pours, said):
    if file:
        svg = for_xml(Path(file).read_text(encoding="utf-8", errors="replace"))
        if html.escape(f"{r.project.folder}{os.sep}", quote=False) in svg:
            said.append(f"{name} shows the folders of this computer, because a text on it has the variable ${{FILEPATH}}: "
                        f"${{FILENAME}} gives the name of the file alone")
        try:
            return picture.from_svg(svg, pours)
        except ReviewError as e:
            said.append(f"{name} is shown as a simplified drawing: {e}")
    return None
