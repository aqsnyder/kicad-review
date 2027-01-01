"""KiCad's command line program: find it, and let it draw, check and export a project.

Every call of kicad-cli is in this file. Three things hold for all of them:

- KiCad only reads the project. What it makes goes where the caller says. The one file that KiCad 10 and 11 write
  without being asked, the view settings beside the project (<project>.kicad_prl), is put back as it was.
- KiCad never waits for a person, and it has a time limit: 10 minutes, or the seconds in KICAD_REVIEW_TIMEOUT. If this
  program itself is ended before, stop() ends KiCad.
- If KiCad fails, a ReviewError says in one line what it said last, without the folders of this computer.
"""
import html
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from functools import partial
from pathlib import Path, PurePosixPath

from .errors import ReviewError
from .project import no_link, patiently, program, read_file, read_text
from .text import unescape

OLDEST = 9                      # the first KiCad that can do all of this
LIMIT = 600                     # seconds
THEME = "_builtin_default"      # KiCad's own colours, so that a page looks the same whoever makes it
REPORT = "--format", "json", "--severity-all", "--units", "mm"
OURS = "kicad-review-"          # how the names of our own temporary folders start

# KiCad opens every sheet for writing for a moment, to see whether it may change it. On Windows no other KiCad can read
# the sheet just then: it leaves the sheet out and does not say so. So there only one at a time reads a schematic. (With
# 150 sheets and three KiCad 10.0.9 at a time, 29 of 1053 runs there missed one. One after another, none of 579 did.)
TAKE_TURNS, _turn = os.name == "nt", threading.Lock()

# A board with one text and a custom rule that the text breaks: if KiCad finds that, it has read the rule
TRIAL_BOARD = """(kicad_pcb (version {}) (generator "kicad-review") {}
 (gr_text "trial" (at 100 100) (layer {}) (effects (font (size 1 1) (thickness 0.15)))))
"""
TRIAL_RULE = f"""
(rule "{OURS}trial" (severity error) (condition "A.Text == 'trial'") (constraint assertion "A.Text != 'trial'"))
"""
WORD = r'(?:"(?:[^"\\]|\\.)*"|[^\s()"]+)'                                              # in a file of KiCad
LAYERS = re.compile(rf"\(layers(?=\s*\(\d+\s+({WORD}))(?:\s*\(\d+(?:\s+{WORD})+\s*\))+\s*\)")


class Crash(ReviewError):
    """KiCad ended in the middle of its work."""


# ---------------------------------------------------------------- finding it
def find(wanted=""):
    """The KiCad to work with, or None if this computer has none: the kicad-cli of `wanted` (a path or a name), else of
    the setting KICAD_CLI, else the one on the PATH, else the newest of the standard installs."""
    source, name = ("--kicad-cli", wanted) if wanted else ("the setting KICAD_CLI", os.environ.get("KICAD_CLI"))
    if name:
        programs = [program(name)]
        if not programs[0]:
            raise ReviewError(f"{source} names {name}, and there is no such program")
    else:
        programs = [p for p in (program("kicad-cli"), *_installed()) if p]
    old = None
    for exe in programs:
        kicad = KiCad(exe)
        if kicad.major >= OLDEST:
            return kicad
        old = old or kicad
    if old:
        raise ReviewError(f"{old.exe} is KiCad {old.version}, which is too old: KiCad 9, 10 or 11 is needed. Name its "
                          f"kicad-cli with --kicad-cli or KICAD_CLI, or do without KiCad (--no-kicad)")
    return None


def _installed():
    """The kicad-cli of the standard installs, the newest first. On Linux it is on the PATH."""
    if sys.platform == "darwin":
        return [f for f in [Path("/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli")] if f.is_file()]
    if sys.platform != "win32":
        return []
    folders = {os.environ.get(name) for name in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)")}
    if os.environ.get("LOCALAPPDATA"):
        folders.add(os.path.join(os.environ["LOCALAPPDATA"], "Programs"))
    found = [f for folder in folders if folder for f in Path(folder).glob("KiCad/*/bin/kicad-cli.exe")]
    return sorted(found, key=lambda f: [int(n) for n in re.findall(r"\d+", f.parents[1].name)], reverse=True)


def _limit():
    said = os.environ.get("KICAD_REVIEW_TIMEOUT") or LIMIT
    try:
        if 0 < float(said) < 1e6:
            return float(said)
    except ValueError:
        pass
    raise ReviewError(f"the setting KICAD_REVIEW_TIMEOUT is the time in seconds that KiCad may take, not {said}")


# ---------------------------------------------------------------- what it can do
class KiCad:
    """One kicad-cli: `exe` is its path, `version` what it says of itself ("10.0.9"), `major` the first number of that.
    All methods take and give paths, and several threads can call them at the same time."""

    def __init__(self, exe):
        self.exe, self.limit = Path(exe), _limit()
        run = self._call(["version"], self.exe)
        version = re.search(r"^\d+\.\d+\S*", run.stdout, re.M)
        if run.returncode or not version:
            raise ReviewError(f"{self.exe} does not work as KiCad's kicad-cli: "
                              f"{_last_words(run) or 'it does not say its version'}")
        self.version = version[0]
        self.major = int(self.version.split(".")[0])
        self._drawn = {}        # {root sheet: {name of a drawing: what says which sheet it shows}}, see sheet_file

    # ------------------------------------------------------------ drawings
    def layers(self, board, names, folder, variant=""):
        """KiCad's drawing of some layers of a board, {layer name: SVG file}: the whole page, without its frame."""
        board, names, folder = _path(board), list(names), _made(folder)
        options = ["--page-size-mode", "1", "--exclude-drawing-sheet", "--drill-shape-opt", "0", "--theme", THEME,
                   *self._variant(variant)]

        def one(number):
            file = folder / f"{number}.svg"
            self._run("pcb export svg", board, *options, "--mode-single", "-l", names[number], "-o", file)
            if not file.is_file():
                raise ReviewError(f"KiCad {self.version} drew nothing for the layer {names[number]} of {board.name}")
            return file

        run = self._run("pcb export svg", board, *options, "--mode-multi", "-l", ",".join(names), "-o", folder)
        files = _plotted(run.stdout, len(names), folder)
        missing = [number for number, file in enumerate(files) if not file]
        for number, file in zip(missing, together([partial(one, number) for number in missing])):
            files[number] = file
        return dict(zip(names, files))

    def sheets(self, root, folder, variant=""):
        """KiCad's drawing of every sheet of a schematic, {name of the file without its ending: SVG file}."""
        root, folder = _path(root), _made(folder)
        self._run("sch export svg", root, "--theme", THEME, *self._variant(variant), "-o", folder)
        files = {f.stem: f for f in sorted(folder.glob("*.svg"))}
        if not files:
            raise ReviewError(f"KiCad {self.version} drew no sheet of {root.name}")
        self._drawn[root] = {name: _title(f.read_text(encoding="utf-8", errors="replace")) or _plain(name)
                             for name, f in files.items()}
        return files

    def sheet_file(self, schematic, sheet):
        """Which of the files that sheets() has made shows this sheet of the model. "" if that is not sure.

        KiCad's title block says it: it holds the file and the path of the sheet. The name of the drawing says less.
        KiCad joins the names of the sheets on the way down with "-", so two sheets can have one name, and the one that
        is drawn later replaces the other. The name only counts where a title block of the project's own does not say
        the path."""
        drawn = self._drawn.get(_path(schematic.path), {})
        for what in _title_of, _name_of:
            wanted = what(schematic, sheet)
            found = [name for name, said in drawn.items() if said == wanted]
            if len(found) == 1 and [what(schematic, other) for other in schematic.sheets].count(wanted) == 1:
                return found[0]
        return ""

    def glb(self, board, file, variant=""):
        """The 3D models of a board's parts as one GLB file: one node for each part, named by its reference. The board
        itself is left out, as the page draws it. Where there is a STEP model beside a VRML model it is taken."""
        board, file = _there(board), _new(file)

        def export(source):
            self._run("pcb export glb", source, "--force", "--no-board-body", "--subst-models",
                      *self._variant(variant), "-o", file, ok=(0, 2))           # 2: some model could not be read

        with tempfile.TemporaryDirectory(prefix=OURS, ignore_cleanup_errors=True) as folder:
            try:
                export(board if self.major < 10 else _with_step_models(board, Path(folder)))
            except Crash:           # KiCad 11.0.0 RC1 does so if a VRML model has no STEP model beside it
                export(_with_step_models(board, Path(folder), every=True))
        return _made_of(file, board)

    # ------------------------------------------------------------ nets and checks
    def netlist(self, root):
        """KiCad's netlist of a schematic, in its XML form."""
        return self._written("sch export netlist", root, "--format", "kicadxml")[0]

    def drc(self, board, variant=""):
        """The report of KiCad's design rule check, with all severities, with every error of a track and not only its
        first, behind which a short circuit may be, and with the board compared with the schematic beside it. KiCad 11 and
        newer can do that for a design variant: report["variant"] says for which one it was done."""
        board = _path(board)
        compare = board.with_suffix(".kicad_sch").is_file()
        options = (*REPORT, "--all-track-errors", *["--schematic-parity"] * compare)
        variant = variant if self.major > 10 else ""
        try:
            report, run = self._written("pcb drc", board, *options, *self._variant(variant))
        except ReviewError:                 # a board that was not updated since a variant was drawn does not know it
            if not variant:
                raise
            variant = ""
            report, run = self._written("pcb drc", board, *options)
        # KiCad says how many violations, open connections and differences it has found, each in a line with one number.
        # If it cannot read the schematic it is content without comparing: only the line about differences is missing.
        found = [line for line in run.stdout.splitlines() if len(re.findall(r"\d+", line)) == 1 and OURS not in line]
        if compare and len(found) < 3:
            raise ReviewError(f"KiCad {self.version} could not compare {board.name} with its schematic: "
                              f"{_last_words(run, board)}")
        return {**_json(report), "variant": variant}

    def erc(self, root):
        """The report of KiCad's electrical rule check, with all severities."""
        return _json(self._written("sch erc", root, *REPORT)[0])

    def reads_rules(self, rules):
        """Does KiCad read this file with the custom rules of a board to its end? KiCad 9 and 10 do not say so if they
        leave out rules because of a mistake: all of them, or those after it. (KiCad 11 says so, and checks nothing.)
        So a rule is added at the end, and a small board that breaks it is checked. It has the layers of the real board,
        as rules may name them by their titles. What this does not find: in KiCad 9 a wrong word in a condition loses
        that one rule only."""
        rules = _there(rules)
        board = _there(rules.with_suffix(".kicad_pcb"))
        with tempfile.TemporaryDirectory(prefix=OURS, ignore_cleanup_errors=True) as folder:
            trial = Path(folder) / board.name
            trial.write_text(_trial(board), encoding="utf-8")
            trial.with_suffix(".kicad_dru").write_bytes(read_file(rules) + TRIAL_RULE.encode())
            report = _json(self._written("pcb drc", trial, *REPORT)[0])
        return any(f"{OURS}trial" in found["description"] for found in report["violations"])

    # ------------------------------------------------------------ one call
    def _variant(self, name):
        if name and self.major < 10:
            raise ReviewError(f"KiCad {self.version} knows no design variants, KiCad 10 and newer do")
        return ["--variant", name] if name else []

    def _written(self, command, file, *options):
        """(what a command writes into its file, the run). The folder of the project, which a text with the variable
        ${FILEPATH} brings into a report, is taken out."""
        with tempfile.TemporaryDirectory(prefix=OURS, ignore_cleanup_errors=True) as folder:
            out = Path(folder) / "out"
            run = self._run(command, file, "-o", out, *options)
            text = _made_of(out, Path(file)).read_text(encoding="utf-8", errors="replace")
            own = json.dumps(f"{_path(file).parent}{os.sep}", ensure_ascii=False)[1:-1]
            return text.replace(own, "").replace(own.replace("/", "{slash}"), ""), run          # as in the name of a net

    def _run(self, command, file, *options, ok=(0,)):
        """Let KiCad do a command with a file of a project."""
        file = _there(file)
        doing = f"KiCad {self.version} ({command} {file.name})"
        reads_sheets = command.startswith("sch ") or "--schematic-parity" in options
        with _untouched(file), _turn if TAKE_TURNS and reads_sheets else nullcontext():
            run = self._call([*command.split(), *options, file], doing)
            code = run.returncode
            if code in ok:
                return run
            if code < 0 or code > 128 and code != 255:
                raise Crash(f"{doing} crashed (exit code {code})")
            words = _last_words(run, file) or f"exit code {code}"
            if code == 3 and ":" not in words:              # it cannot load the file, and does not say why
                words += ": the file is damaged, or a newer KiCad has saved it"
            raise ReviewError(f"{doing} failed: {words}")

    def _call(self, args, doing):
        try:
            return _run([str(a) for a in (self.exe, *args)], self.limit)
        except OSError as e:
            raise ReviewError(f"{self.exe} cannot be run: {e.strerror}") from None
        except subprocess.TimeoutExpired:
            raise ReviewError(f"{doing} was stopped after {self.limit:g} seconds. The setting KICAD_REVIEW_TIMEOUT "
                              f"gives it more") from None


_running, stopped = [], threading.Event()


def _run(words, limit):
    """What subprocess.run() does, for a program that stop() can end, whichever thread has started it."""
    with subprocess.Popen(words, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          encoding="utf-8", errors="replace") as run:
        _running.append(run)
        try:
            if stopped.is_set():                        # it was begun while stop() went through the others
                run.kill()
            said, complained = run.communicate(timeout=limit)
        except BaseException:
            run.kill()
            raise
        finally:
            _running.remove(run)
    return subprocess.CompletedProcess(words, run.returncode, said, complained)


def stop():
    """End every KiCad that is running, and each one that is begun from now on, until `stopped` is cleared."""
    stopped.set()
    for run in [*_running]:
        run.kill()


def together(calls):
    """What each of the calls gives, in their order. Three of them run at the same time. If some fail, the error of the
    first of them in order is raised, and those that have not begun yet are left out."""
    with ThreadPoolExecutor(3) as pool:
        jobs = [pool.submit(call) for call in calls]
        try:
            return [job.result() for job in jobs]
        except BaseException:
            pool.shutdown(cancel_futures=True)
            raise


def _path(path):
    return Path(os.path.abspath(path))


def _there(file):
    file = _path(file)
    if not file.is_file():
        raise ReviewError(f"{file.name} does not exist")
    return file


def _made(folder):
    folder = _path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _new(file):
    """The path of a file to make: an old one must not be taken for it."""
    file = _path(file)
    patiently(file.unlink, True)
    return file


def _made_of(file, source):
    if not file.is_file() or not file.stat().st_size:
        raise ReviewError(f"KiCad says that it is done with {source.name}, but it has written nothing")
    return file


def _json(data, name="KiCad's report"):
    try:
        return json.loads(data)
    except ValueError as e:
        raise ReviewError(f"{name} cannot be read: {e}") from None


def _last_words(run, file=None):
    """What KiCad printed last, in one line and without the folders of this computer."""
    lines = [line.strip() for line in (run.stderr.strip() or run.stdout).splitlines() if line.strip()]
    words = " ".join(re.sub(r"^[\d:]+: ", "", line) for line in lines[-3:])     # without the time before it
    words = words.replace("''", "'").replace(os.sep, "/")
    for folder in (file.parent if file else ".", tempfile.gettempdir(), os.path.expanduser("~")):
        words = words.replace(f"{Path(folder).as_posix()}/", "")
    return re.sub(r"([A-Za-z]:)?(/[^/\s'\"]+){2,}/", "", words)[:300]


# ---------------------------------------------------------------- boards made for one call
def _trial(board):
    """The board that breaks the last rule in reads_rules: with the list of layers of this board."""
    text = read_text(board, "replace")
    version, layers = re.search(r"\(version\s+(\d+)", text), LAYERS.search(text)
    if not version or not layers:
        raise ReviewError(f"{board.name} has no list of its layers")
    return TRIAL_BOARD.format(version[1], layers[0], layers[1])


def _with_step_models(board, folder, every=False):
    """The board or, if it names VRML models, a copy of it in `folder` that names STEP models in place of those of
    KiCad's library, or in place of `every` one. The library holds no VRML since KiCad 10, and KiCad looks for a STEP
    model only beside a VRML model that is there."""
    text = read_text(board, "surrogateescape")
    if not re.search(r"\.wr[lz]\b", text, re.I):
        return board

    def step(m):
        quote, name = m.groups()
        if not re.match(r"[$:/\\]", name) and os.path.isfile(board.parent / name):
            name = "${KIPRJMOD}/" + name
        if every or re.match(r"[$:][{(]?(KICAD\d+_3DMODEL_DIR|KISYS3DMOD)\b|[^$:/\\]+\.3dshapes[/\\]", name):
            name = re.sub(r"\.wr[lz]$", ".step", name, flags=re.I)
        return f"(model {quote}{name}"

    copy, text = folder / board.name, re.sub(r'\(model ("?)([^"\n]+?)(?=\1[\s)])', step, text)
    copy.write_text(text, encoding="utf-8", errors="surrogateescape")
    # What names of models may start with: a text variable of the project, its folder, or that of the part's library
    settings, table = board.with_suffix(".kicad_pro"), board.with_name("fp-lib-table")
    data = _json(read_file(settings), settings.name) if settings.is_file() else {}
    data["text_variables"] = {**(data.get("text_variables") or {}), "KIPRJMOD": board.parent.as_posix()}
    copy.with_suffix(".kicad_pro").write_text(json.dumps(data), encoding="utf-8")
    if table.is_file():
        (folder / table.name).write_bytes(read_file(table))
    return copy


# ---------------------------------------------------------------- leaving the project as it is
_projects, _lock = {}, threading.Lock()


@contextmanager
def _untouched(file):
    """While KiCad works on the project of this file. KiCad 10 and 11 write their view settings beside it: when the last
    of our runs there is over, they are as they were before the first. After a failure KiCad's lock file is taken away
    too: a crash leaves it behind, and KiCad would ask people about it. Neither may be a link: KiCad 11 writes its lock
    file to where that leads."""
    settings, lock = (no_link(file.with_name(name)) for name in (f"{file.stem}.kicad_prl", f"~{file.stem}.kicad_pro.lck"))
    with _lock:
        project = _projects.setdefault(settings, {"runs": 0, "settings": _bytes(settings), "locked": lock.exists()})
        project["runs"] += 1
    try:
        yield
    except BaseException:
        project["failed"] = True
        raise
    finally:
        with _lock:
            project["runs"] -= 1
            if not project["runs"]:
                del _projects[settings]
                _put_back(settings, project["settings"])
                if project.get("failed") and not project["locked"]:
                    _put_back(lock, None)


def _bytes(file):
    return read_file(file) if file.is_file() else None


def _put_back(file, was):
    try:
        if _bytes(file) == was:                         # also on a disk where nothing can be changed
            return
        if was is None:
            patiently(file.unlink)
        else:
            patiently(file.write_bytes, was)
    except OSError as e:
        raise ReviewError(f"KiCad has changed {file.name} in the project, and it cannot be put back: "
                          f"{e.strerror}") from None


# ---------------------------------------------------------------- which drawing is which
def _plotted(said, count, folder):
    """The drawing of each of `count` layers, None where it is not sure. KiCad names a drawing after the title that the
    board gives the layer, and prints the names in the order in which it was asked. Layers with one title write over
    each other, and a layer that the board does not have is left out without a word."""
    files = {f.name: f for f in folder.glob("*.svg")}
    alike = {name.casefold(): f for name, f in files.items()}               # for a disk that takes "a" and "A" as one
    names = re.findall(r"[^\\/\n]+\.svg", said)
    if len(names) != count:
        return [None] * count
    found = [files.get(name) or alike.get(name.casefold()) for name in names]
    return [file if found.count(file) == 1 else None for file in found]


def _title(svg):
    """(file, path) of the sheet, as KiCad's title block says it in a drawing. None if the project has one that does
    not."""
    said = re.search(r">File: ([^<]*)</text>.*?>Sheet: (/[^<]*)</text>", svg, re.S)
    return tuple(_tight(html.unescape(words)) for words in said.groups()) if said else None


def _title_of(_, sheet):
    return _tight(PurePosixPath(sheet.file).name), _tight(sheet.path)


def _name_of(schematic, sheet):
    """How KiCad names the drawing of a sheet."""
    names = []
    while sheet.up >= 0:
        names.insert(0, sheet.name)
        sheet = schematic.sheets[sheet.up]
    return _plain("-".join([PurePosixPath(sheet.file).stem, *names]))


def _tight(name):
    """A name without its blanks: KiCad 10 and 11 leave out those at the ends of the names of sheets."""
    return "".join(name.split())


def _plain(name):
    """The name of a drawing without what KiCad and the computer's disk could have changed in it."""
    return re.sub(r"[\\/]", "_", _tight(unescape(name))).casefold()
