"""The record of a review: which files it is about, what was checked, what was found, and who signed it off.

write() puts two files into <board>.review/ beside the board: summary.json for programs and report.md for people. They
are made to be committed with the design. status() says later whether the record passed, whether every file that it is
about is still the same, and whether it was asked for all that is needed. It runs nothing and needs no KiCad.
"""
import datetime
import hashlib
import json
import os
import re
import tempfile
from collections import Counter
from contextlib import suppress
from pathlib import Path

from . import __version__, notes, studies, tell
from .errors import ReviewError
from .findings import counts
from .model import Board, Schematic
from .project import read_file, sha256, write_files
from .text import many, printable, when

SCHEMA = 1      # of summary.json: goes up when a key changes its meaning or goes away, not when one is added
RESULTS = {"pass": "ok", "fail": "FAIL", "unchecked": "NOT CHECKED"}
MARKS = {"report.md": r"\| *Tool *\| *kicad-review ", "summary.json": r'"name": *"kicad-review"'}     # what only ours hold
MOST = 10       # of what blocks the report names so many of each kind, and says how many more there are

# KiCad also keeps in a .kicad_pro what its windows looked like and where it exported to. That is no rule of the design,
# and a record must not go out of date because somebody has looked at the board or made the files for the board house.
NO_RULES = set("""
board.viewports board.3dviewports board.layer_presets board.layer_pairs board.ipc2581 board.idf_export
pcbnew.last_paths pcbnew.find_by_properties
schematic.plot_directory schematic.bom_export_filename schematic.bom_settings schematic.bom_presets
schematic.bom_fmt_settings schematic.bom_fmt_presets schematic.net_format_name
libraries.pinned_symbol_libs libraries.pinned_footprint_libs libraries.pinned_design_block_libs
""".split())


def summary(r):
    """A review as plain data, with names in the place of numbers: what summary.json holds."""
    pro, board, sheets = r.project, r.board, r.schematic
    messages = [*pro.warnings, *r.messages, *(board.notes if board else []), *(sheets.notes if sheets else [])]
    return {
        "schema": SCHEMA, "tool": {"name": "kicad-review", "version": __version__},
        "generated": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "name": pro.name, "variant": r.variant, "need": r.need, "result": r.result,
        "blocks": sum(f.blocks for f in r.findings),
        "board": board and {"file": board.path.name, "sha256": board.sha256, "format": board.format, "git": r.git},
        "schematic": sheets and {"file": sheets.path.name, "sha256": sheets.sha256, "files": sheets.files},
        "settings": [*_settings(pro), *({"file": name, "sha256": one} for name, one in r.settings.items())],
        "notes": r.notes and {"file": r.notes.file, "sha256": r.notes.sha256},
        "studies": [_study(s, pro) for s in r.studies],
        "kicad": r.kicad and {"version": r.kicad.version},
        "reports": r.reports,
        "checked": [{"what": c.what, "state": c.state, "text": _clean(c.text, pro), "needed": c.needed}
                    for c in r.checked],
        "messages": [_clean(m, pro) for m in messages],
        "counts": counts(r.findings),
        "findings": [{**tell.finding(r, f), "group": f.group, "study": list(f.study) or None, "note": _note(f.note)}
                     for f in r.findings],
    }


def report(r):
    """A review for people, as Markdown: what report.md holds."""
    return _markdown(summary(r))


def on_screen(r, see, folder=None):
    """A review for the screen: its report without the table of files and checksums. The beginning of a long text scrolls
    away, so the answer comes again at the end, and then where to go on. see: the command that makes the page. folder:
    where the record was written to."""
    d = summary(r)
    out = [_markdown(d, origin=False), *(f"**{line}**" for line in _answer(d, "above"))]
    out += [f"To see the findings in the drawings: `{see}`"] if d["findings"] else []
    out += [f"Written down in `{report_in(folder)}`"] if folder else []
    return "\n".join(out)


def report_in(folder):
    """The report in the folder of a record, as it can be opened from the current folder."""
    path, here = (Path(folder) / "report.md").absolute(), Path.cwd()
    return str(path.relative_to(here) if path.is_relative_to(here) else path)


def refuse(folder):
    """A ReviewError if a record may not be written there: it takes the place of an older one only, never of a file of
    another tool or a person."""
    for name, mark in MARKS.items():
        file = Path(folder) / name
        try:
            text = read_file(file).decode("utf-8", "replace")
        except FileNotFoundError:
            continue
        except OSError as e:
            raise ReviewError(f"the record cannot be written to {folder}: {e.strerror}") from None
        if text and not re.search(mark, text):
            raise ReviewError(f"{file} is not of kicad-review, and was left as it is: name another folder for the "
                              f"record")


def write(r, folder):
    """Write both files into a folder."""
    refuse(folder)
    data = summary(r)
    files = {"report.md": printable(_markdown(data)), "summary.json": json.dumps(data, indent=1, ensure_ascii=False) + "\n"}
    try:
        write_files({Path(folder) / name: text.encode("utf-8", "replace") for name, text in files.items()})
    except OSError as e:
        raise ReviewError(f"the record cannot be written to {folder}: {e.strerror}") from None


def _settings(project):
    """The files with the rules of a project. The rules in a .kicad_pro have a checksum of their own."""
    out = [{"file": path.name, "sha256": project.sums[path]} for path in (project.pro, project.rules) if path]
    if project.pro:
        rules = {f"{part}.{key}": value for part, some in project.settings.items()
                 for key, value in (some.items() if isinstance(some, dict) else [("", some)])}
        text = json.dumps({key: value for key, value in rules.items() if key not in NO_RULES}, sort_keys=True)
        out[0]["rules_sha256"] = hashlib.sha256(text.encode()).hexdigest()
    return out


def _study(s, project):
    return {"tool": s.tool, "name": s.name, "title": s.title, "state": s.state, "stale": s.stale,
            "file": s.record and s.record.relative_to(project.folder).as_posix(), "sha256": s.sha256, "models": s.models}


def _note(note):
    """A person's note as JSON can hold it: a date becomes a text."""
    return {k: v.isoformat() if isinstance(v, datetime.date) else v for k, v in note.items()} or None


def _clean(text, project):
    """A text without the folders of this computer: the record leaves it. On Windows they are written in two ways."""
    for folder in (project.folder, Path(tempfile.gettempdir()), Path(os.path.expanduser("~"))):
        for name in (str(folder), folder.as_posix()):
            text = text.replace(f"{name}/", "").replace(f"{name}\\", "")
    return text


# ---------------------------------------------------------------- is the record still right?
def status(project, folder, again="kicad-review check"):
    """(exit code, text, data): did the last review pass, and is everything that it was about still the same? again: the
    command that makes the record."""
    path, report = Path(folder) / "summary.json", report_in(folder)
    if path.is_file():
        was = _load(path)
        changes = _changes(was, project)
        left_out = [] if changes else [x for x in _needed(was, project) if x not in was["need"]]
        result = "unchecked" if left_out else was["result"]
        why = f": {' and '.join(left_out)} {'was' if len(left_out) == 1 else 'were'} not asked for" if left_out else ""
        ok = result == "pass" and not changes
        row = (f"review of variant {was['variant']}" if was["variant"] else "review", when(was["generated"]),
               RESULTS.get(result, result) + why, f"STALE: {', '.join(changes)}" if changes else "current")
        more = [f"Run `{again}` to bring the record up to date."] if changes or left_out else [
            *_answer(was, f"`{report}`"), *([] if ok else [f"Read more in `{report}`"])]
        data = {"record": was["generated"], "variant": was["variant"], "status": result, "stale": changes,
                "not_asked_for": left_out}
    else:
        ok, row, more, data = False, ("review", "–", "–", "NO RECORD"), [f"Run `{again}` to make one."], {"record": None}
    text = "\n".join([*_table(["Check", "Recorded", "Result", "Record"], [row]), *more]).rstrip()
    return 0 if ok else 1, text, {"schema": SCHEMA, "check": "status", "status": "ok" if ok else "fail",
                                  "records": {"review": data}}


def _load(path):
    """The data of a record."""
    name = f"{path.parent.name}/{path.name}"
    try:
        was = json.loads(read_file(path).decode("utf-8"))
        if was["schema"] > SCHEMA:
            raise ReviewError(f"{name} is of a newer kicad-review, {was['tool']['version']}: use that one")
        for make in (_markdown, _sums, _states):        # it is a record if these can be made of it
            make(was)
        if not isinstance(was["variant"], str):
            raise ValueError
        # A whole path is only here for a sheet on another drive of Windows, such as N:/blocks/psu.kicad_sch.
        if not _follows(was) or any(Path(file).anchor[:1] in ("/", "\\") for file in _sums(was)):
            raise ValueError
        for file in _sums(was):                         # can a file have this name?
            if any(len(name) > 255 for name in Path(file).parts):
                raise ValueError
            with suppress(FileNotFoundError, NotADirectoryError):
                (path.parent / file).stat()
    except (OSError, ValueError, LookupError, TypeError, AttributeError, RecursionError):
        raise ReviewError(f"{name} is damaged: `kicad-review check` writes it again") from None
    return was


def _follows(was):
    """Is the answer of a record what follows from the rest of it? Not if two of them were merged by hand."""
    blocks = sum(f["blocks"] for f in was["findings"])
    left_out = any(c["needed"] and c["state"] != "done" for c in was["checked"])
    return (was["result"], was["blocks"]) == ("unchecked" if left_out else "fail" if blocks else "pass", blocks)


def _needed(was, project):
    """What a release needs now. This is only asked if nothing has changed, so the notes are those of the record."""
    return notes.load(project.folder / was["notes"]["file"]).need if was["notes"] else notes.NEED


def _changes(was, project):
    """What is not as it was when a record was made, in plain words. The project's own notes count, also if the record was
    made with others."""
    if was["variant"] != project.variant:
        return [f"it is about {'the variant ' + was['variant'] if was['variant'] else 'the default variant'}"]
    top, then = project.schematic, _sums(was)
    its_notes = project.folder / was["notes"]["file"] if was["notes"] else project.notes
    files = {**({f: top.parent / f for f in {**_sheets(was), top.name: ""}} if top else {}),
             **{f.name: f for f in (project.board, project.rules, project.notes, its_notes,
                                    *studies.settings(project)) if f}}
    now = {**{name: sha256(f, then.get(name)) for name, f in files.items() if f.is_file()},
           **{x["file"]: x["rules_sha256"] for x in _settings(project) if "rules_sha256" in x}}
    if then == now:                 # else every study is out of date, which is no news
        board = project.board and Board(project.board, sha256=was["board"]["sha256"])
        some = studies.read(project, board, top and Schematic(top, sha256=was["schematic"]["sha256"]))
        sums = {(s["tool"], s["name"]): s["sha256"] for s in was["studies"]}
        for s in some:
            s.sha256 = sha256(s.record, sums.get((s.tool, s.name))) if s.sha256 else ""
        then, now = _states(was), _states({"studies": [_study(s, project) for s in some]})
    return [f"{x} {'is new' if x not in then else 'is not there' if x not in now else 'has changed'}"
            for x in {**then, **now} if then.get(x) != now.get(x)]


def _sheets(data):
    return data["schematic"]["files"] if data["schematic"] else {}


def _sums(data):
    """{file: its checksum} of the design, its rules and the notes."""
    some = [x for x in (data["board"], *data["settings"], data["notes"]) if x]
    return {**_sheets(data), **{x["file"]: x.get("rules_sha256", x["sha256"]) for x in some}}


def _states(data):
    """{study: what its record says, its models: their checksum}. All else that it was made from is among the files."""
    return {**{f"the study {s['title']} ({s['tool']})": (s["state"], s["sha256"]) for s in data["studies"]},
            **{f"a SPICE model of {s['title']}": s["models"] for s in data["studies"] if s["models"]}}


# ---------------------------------------------------------------- for people
def _markdown(d, origin=True):
    """The report made of the data of a record. Every finding is in it, by its title or as one of a kind. origin: also
    which files it is about."""
    left = [f for f in d["findings"] if not f["blocks"]]
    still, signed, fixed = ([f for f in left if f["status"] == x] for x in ("open", "accepted", "fixed"))
    high, other = ([f for f in signed if (f["severity"] == "high") == x] for x in (True, False))
    out = [f"# Review of {_line(d['name'])}" + (f", variant {_line(d['variant'])}" if d["variant"] else ""), ""]
    for line in _answer(d):
        out += [f"**{line}**", ""]
    out += _list(_blocking(d))

    def section(title, lines):
        out.extend([f"## {title}", "", *lines] if lines else [])

    section("What was not checked", _table(["What", "State", "Why"], [
        (c["what"], c["state"], c["text"]) for c in d["checked"] if c["state"] != "done"]))
    section("What was signed off", _table(["Severity", "Finding", "Reason", "By", "When"], [
        (fs[0]["severity"], _some([f"{_signed(f)} `{f['id']}`" for f in fs]),
         *(fs[0]["decision"][k] or "–" for k in ("reason", "by", "date")))
        for fs in [*([f] for f in high), *_alike(other, "source", "rule", "severity", "reason", "by", "date")]]))
    section("What people have noted", _list(_noted(f) for f in still if f["note"]))
    section("What else was found", _table(["Severity", "How many", "What", "Which"], [
        (fs[0]["severity"], len(fs), fs[0]["group"],
         _some([f["title"].removeprefix(f"{f['group']}: ") for f in fs]) + _later(fs[0]))
        for fs in _alike([f for f in still if not f["note"]], "source", "rule", "severity", "reason")]))
    section("What was fixed", _list(f"{_line(f['title'])} `{f['id']}`" for f in fixed))
    section("To keep in mind", _list(map(_line, d["messages"])))
    section("What was checked", _table(["What", "Result"], [
        (c["what"], c["text"]) for c in d["checked"] if c["state"] == "done"]))
    section("Where this came from", _table(["", ""], _origin(d) if origin else []))
    return "\n".join(out).rstrip() + "\n"


def _answer(d, where="below"):
    """May the design be released? If not, what stands in the way? One or two sentences. where: the place of the
    details."""
    needed = [c["what"] for c in d["checked"] if c["needed"] and c["state"] != "done"]
    others = [c["what"] for c in d["checked"] if not c["needed"] and c["state"] not in ("done", "skipped")]
    out = [f"✗ Not checked, although it is needed: {_line(', '.join(needed))}."] if needed else []
    if d["blocks"]:
        out.append(f"✗ {d['blocks']} finding{' blocks' if d['blocks'] == 1 else 's block'} a release.")
    if not out:
        signed = sum(f["severity"] == "high" and f["status"] == "accepted" for f in d["findings"])
        more = f" {many(signed, 'finding')} that would block {'was' if signed == 1 else 'were'} signed off, see {where}." \
            if signed else ""
        more += f" Not checked: {_line(', '.join(others))}." if others else ""
        out.append(f"✓ Nothing that was checked stands in the way of a release.{more}")
    return out


def _blocking(d):
    """The findings that block, kind by kind. The advice is said once if the next ones have the same."""
    said = ""
    for fs in _alike([f for f in d["findings"] if f["blocks"]], "source", "rule"):
        same = Counter(f["title"] for f in fs)
        for f in fs[:MOST]:
            advice = f"\n  {_line(f['advice'])}" if f["advice"] not in ("", said) else ""
            at = f" at {_at(f['places'][0])}" if f["places"] and (same[f["title"]] > 1 or not f["parts"] + f["nets"]) else ""
            yield _noted(f) if f["note"] else f"{_line(f['title'])}{at} `{f['id']}`{_later(f)}{advice}"
            said = f["advice"]
        if len(fs) > MOST:
            yield f"and {len(fs) - MOST} more: {_line(fs[0]['group'])}"


def _at(place):
    """Where that is, as KiCad shows it at the bottom of its window. Else ten vias with one title are ten equal rows."""
    return f"{place['x']:g}, {place['y']:g} mm" + (f" on the sheet {_line(place['sheet'])}" if "sheet" in place else "")


def _later(f):
    return f", to be fixed: {_line(f['decision']['reason'] or 'no reason given')}" if f["decision"] else ""


def _noted(f):
    """A note that is open, in full: who wrote it and when, what it is about, what it says and what to do."""
    by, on, its = f["note"].get("author"), f["note"].get("date"), ", ".join([*f["parts"], *f["nets"]])
    about = ", ".join(x for x in (f["severity"], by and f"by {by}", on, its and f"about {its}") if x)
    return "\n  - ".join([f"{_line(f['title'])} `{f['id']}` ({_line(about)}){_later(f)}",
                          *(_line(x) for x in (f["text"], f["advice"] and f"Suggestion: {f['advice']}") if x)])


def _signed(f):
    """The title that somebody has signed off, and the one of this check if that is another."""
    said = f["decision"].get("said") or f["title"]
    return said if said == f["title"] else f"{said} (in this check: {f['title']})"


def _origin(d):
    """Which files the review was about, and what made it."""
    rows, board, sheets = [], d["board"], d["schematic"]
    if board:
        rows += [("Board", f"`{board['file']}`"), ("Board checksum (SHA-256)", f"`{board['sha256']}`"),
                 ("Board format", board["format"])]
    if board and board["git"]:
        more = ", but not every file of the design is as it is there" if board["git"]["dirty"] else ""
        rows.append(("Commit", f"`{board['git']['commit']}`{more}"))
    if sheets:
        more = f" and {len(sheets['files']) - 1} more" if len(sheets["files"]) > 1 else ""
        rows += [("Schematic", f"`{sheets['file']}`{more}"),
                 ("Schematic checksum (SHA-256)", f"`{sheets['sha256']}`")]
    rows += [("Settings", f"`{x['file']}`") for x in d["settings"]]
    rows.append(("Notes", f"`{d['notes']['file']}`" if d["notes"] else f"none: there is no `{d['name']}.review.toml`"))
    rows.append(("Asked for", ", ".join(d["need"]) or "nothing"))
    rows += [("KiCad", d["kicad"]["version"])] if d["kicad"] else []
    rows += [(f"Given {x['kind'].upper()} report",
              f"`{x['file']}` of KiCad {x['kicad']}, {x['date'][:16].replace('T', ' ')} local time") for x in d["reports"]]
    return [*rows, ("Tool", f"kicad-review {d['tool']['version']}"), ("Made at", when(d["generated"])),
            ("All checksums and findings", "`summary.json`")]


def _alike(findings, *keys):
    """The findings that have the same under these keys, or in their decisions, in the order of the first of each."""
    out = {}
    for f in findings:
        its = {"reason": None, **f, **(f["decision"] or {})}
        out.setdefault(str([its[k] for k in keys]), []).append(f)
    return list(out.values())


def _some(texts):
    """The first three, each once with how often it is there, and how many more there are."""
    some = [*Counter(texts).items()]
    more = sum(times for _, times in some[3:])
    return "; ".join(f"{text} ({times} times)" if times > 1 else text for text, times in some[:3]) + (
        f"; and {more} more" if more else "")


def _table(head, rows):
    """The lines of a table and an empty one, nothing if it has no rows."""
    lines = ["| " + " | ".join(_line(cell).replace("|", "\\|") for cell in row) + " |" for row in rows]
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head), *lines, ""] if lines else []


def _list(texts):
    """The same for a list."""
    lines = [f"- {text}" for text in texts]
    return [*lines, ""] if lines else []


def _line(text):
    """A text of the project in one line of Markdown. It can be neither HTML nor a link, nor say where "[x]" leads to."""
    return " ".join(str(text).split()).replace("<", "&lt;").replace("](", "]\\(").replace("]:", "]\\:")
