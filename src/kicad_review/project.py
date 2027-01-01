"""Find a KiCad project and say what belongs to it: its board, its root sheet, its settings and its git state.

A project is named by its folder or by one of its files (.kicad_pro, .kicad_pcb, .kicad_sch). Its files share one name,
so a board never gets the schematic of another board that lies beside it. A folder that holds more than one project is
refused with the list of them, because a review of the wrong board is worse than none.

A project can come from anybody, in an archive or with git. Looking at it must run no program that it names, wait for
nothing and write to no other place. So its files are read with read_file(), files are written with write_files(), a
program is looked up with program(), and git is asked with ask_git().
"""
import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
import uuid
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

from .errors import ReviewError

KINDS = (".kicad_pro", ".kicad_pcb", ".kicad_sch")
# What a review reads of a project, beside the other sheets
FILES = (*KINDS, ".kicad_dru", ".review.toml", ".physics.toml", ".loops.toml", ".physics", ".spice.toml", ".spice")
DEEP = 4                        # how many folders down a project is looked for
BIGGEST = 500_000_000           # bytes: a file of a design is smaller
STAND_IN = b"version https://git-lfs.github.com/"       # how a file starts that Git LFS has not fetched
# What git may not use here: the settings of a repository can name programs, for what has changed and for a signature
CAREFUL = ("-c", "core.fsmonitor=false", "-c", "safe.bareRepository=explicit", "-c", "log.showSignature=false")
AGAIN = (0.1, 0.2, 0.4, 0.6, 0.7) if os.name == "nt" else ()       # seconds, see patiently()


@dataclass
class Project:
    name: str
    folder: Path
    pro: Path = None
    board: Path = None
    schematic: Path = None      # the root sheet
    rules: Path = None          # .kicad_dru: the board's own design rules
    settings: dict = field(default_factory=dict)        # the .kicad_pro as it is
    variables: dict = field(default_factory=dict)       # its text variables
    sums: dict = field(default_factory=dict)            # {pro and rules: their checksums as they were when found}
    warnings: list = field(default_factory=list)
    variant: str = ""           # the design variant that is asked for: its page and its record have names of their own

    @property
    def notes(self):
        return self.folder / f"{self.name}.review.toml"

    @property
    def record(self):
        return no_link(self.folder / f"{self._own}.review", ", or name the place with --out")

    @property
    def page(self):
        return no_link(self.folder / f"{self._own}_review.html", ", or name the place with --out")

    @property
    def _own(self):
        variant = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", self.variant)
        return f"{self.name}_{variant}" if variant else self.name


def no_link(path, more=""):
    """A place in the project that is written to, and that nobody has named. A link there could lead out of the project."""
    if path.is_symlink():
        raise ReviewError(f"{path.name} in the project is a link to another place. Take the link away{more}")
    return path


def find(target, variant=""):
    """The project of a file or folder. A ReviewError if there is none, or more than one."""
    target = Path(os.path.expanduser(target))           # which leaves ~nobody as it is
    if not target.exists():
        raise ReviewError(f"{target} does not exist")
    if target.is_dir():
        return _read(*_only_one(target), variant)
    if target.suffix not in KINDS:
        raise ReviewError(f"{target.name} is not a KiCad project, board or schematic ({', '.join(KINDS)})")
    folder, name = target.parent, target.stem
    with suppress(OSError, StopIteration):              # Windows and macOS also find board.kicad_pcb as BOARD.kicad_pcb
        names = os.listdir(folder)
        if target.name not in names:
            name = Path(next(n for n in names if n.casefold() == target.name.casefold())).stem
    if target.suffix == ".kicad_sch" and not any((folder / (name + k)).is_file() for k in KINDS[:2]):
        pros = sorted(folder.glob("*.kicad_pro"))       # a sheet below the root sheet: its project is meant
        if len(pros) == 1:
            name = pros[0].stem
    return _read(folder, name, variant)


def _only_one(folder):
    """(folder, name) of the one project in a folder or, if it has none itself, in the folders below it."""
    for below in range(DEEP + 1):
        found = _projects(folder, below, KINDS[:2]) or (not below and _projects(folder, 0, KINDS[2:]))
        if found and len(found) == 1:
            return next(iter(found))
        if found:
            names = ", ".join(sorted(p.relative_to(folder).as_posix() for p in found.values()))
            raise ReviewError(f"{folder} holds {len(found)} boards or projects, name the one to review: {names}")
    raise ReviewError(f"there is no KiCad project in {folder}")


def _projects(folder, below, kinds):
    """{(folder, name): file} of the projects `below` folders down, without hidden folders and what KiCad has kept."""
    found = {}
    for kind in kinds:
        for p in sorted(folder.glob("*/" * below + "*" + kind)):
            if not any(part.startswith((".", "_autosave-")) or part.endswith("-backups")
                       for part in p.relative_to(folder).parts):
                found.setdefault((p.parent, p.stem), p)
    return found


def _read(folder, name, variant):
    def file(ending):
        p = folder / (name + ending)
        return p if p.is_file() else None

    folder = folder.resolve()
    for ending in FILES:
        p = folder / (name + ending)
        if p.is_symlink() and not p.exists():           # nobody would be told that the rules or the notes are missing
            raise ReviewError(f"{p.name} is a link, and there is nothing where it leads to: get that file, in a git clone "
                              f"maybe with git submodule update --init, or take the link away")
    for part in (*folder.parts, name):
        try:
            part.encode()
        except UnicodeEncodeError:
            raise ReviewError(f"the name {part} is not in UTF-8, as can happen with an old archive, and then KiCad cannot "
                              f"open the design: rename it") from None
    pro = Project(name, folder, file(".kicad_pro"), file(".kicad_pcb"), file(".kicad_sch"), file(".kicad_dru"),
                  variant=variant)
    for f in filter(None, (pro.pro, pro.rules)):
        try:
            data = read_file(f)
        except OSError as e:
            raise ReviewError(f"{f.name} cannot be read: {e.strerror}") from None
        pro.sums[f] = hashlib.sha256(data).hexdigest()
        if f == pro.pro:
            try:
                pro.settings = json.loads(data.decode("utf-8-sig"), parse_int=lambda x: int(x) if len(x) < 20 else float(x))
                pro.variables = {str(k): str(v) for k, v in (pro.settings.get("text_variables") or {}).items()}
            except (ValueError, AttributeError, RecursionError) as e:
                raise ReviewError(f"{f.name} cannot be read as a KiCad project file: {e}")
    if not pro.board and not pro.schematic:
        raise ReviewError(f"{name} has no board and no schematic: neither {name}.kicad_pcb nor {name}.kicad_sch exists")
    for f, what in ((pro.board, "board"), (pro.schematic, "schematic")):
        if f and (folder / f"~{f.name}.lck").exists():
            pro.warnings.append(f"the {what} is open in KiCad: changes that are not saved there are not in this review")
        saved = f and folder / f"_autosave-{f.name}"
        if saved and saved.is_file() and saved.stat().st_mtime > f.stat().st_mtime:
            pro.warnings.append(f"KiCad has kept changes of the {what} that were never saved ({saved.name}): "
                                f"they are not in this review")
    return pro


# ---------------------------------------------------------------- files
def read_file(path, most=BIGGEST):
    """The bytes of a file. An OSError says why it cannot be read, also if it is a pipe or a device: reading that could
    take for ever."""
    about, why = path.stat(), ""
    if not stat.S_ISREG(about.st_mode):
        why = "it is not a file"
    elif about.st_size > most:
        why = f"it is larger than {most // 1_000_000} MB"
    else:
        with path.open("rb") as f:
            data = f.read(about.st_size)            # and not to the end: some files of Linux itself have none
        if data.startswith(STAND_IN):
            why = "Git LFS keeps it elsewhere. Check this version out with Git LFS installed, and name its folder"
    if why:
        raise OSError(0, why, str(path))
    return data


def read_text(path, errors="strict"):
    """The text of a file, with the line ends of every system made "\\n"."""
    return io.TextIOWrapper(io.BytesIO(read_file(path)), "utf-8", errors).read()


def foreign(path, folder):
    """Does the name of a file in this folder lead to another computer, as "//server/share/x" does on Windows? Only to ask
    whether it is there would tell that computer who asks."""
    return path.drive.startswith("\\\\") and path.drive.lower() != folder.drive.lower()


def write_files(files):
    """Write files, {path: bytes}. If one of them cannot be written to its end, all of them stay as they were."""
    new = {path: path.with_name(f"kicad-review-{uuid.uuid4().hex[:8]}.new") for path in files}
    try:
        for path, data in files.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            new[path].write_bytes(data)
            if path.exists():
                path.open("r+b").close()                # an error if it is protected
                with suppress(OSError):                 # a shared disk can keep no rights, or refuse to change them
                    shutil.copymode(path, new[path])    # a page that only its owner may read stays so
        for path, file in new.items():
            patiently(os.replace, file, path)
    finally:
        for file in new.values():
            if file.exists():
                patiently(file.unlink)


def patiently(act, *args):
    """Give a file another name, write it anew or delete it. Windows refuses that as long as another program has the file
    open, and a virus scanner or a cloud folder opens one that has just been written for a moment. So try it again."""
    for wait in AGAIN:
        try:
            return act(*args)
        except PermissionError:
            time.sleep(wait)
    return act(*args)


def sums(data):
    """The checksums of a file: as it is, and with the line ends LF and CR LF. KiCad writes CR LF on Windows, and git
    changes that on the way to a computer with another system, which is no change of the design."""
    text = data.replace(b"\r\n", b"\n")
    return [hashlib.sha256(x).hexdigest() for x in (data, text, text.replace(b"\n", b"\r\n"))]


def sha256(path, was=""):
    """The checksum of a file. If only its line ends are others than when it had the checksum `was`, it is still that."""
    now, *alike = sums(read_file(path))
    return was if was in alike else now


# ---------------------------------------------------------------- programs
def program(name):
    """The program with this path or, on the PATH, with this name. None if there is none. Windows also looks for a name
    in the current folder, which may be a project from anybody: that one does not count."""
    found = shutil.which(os.path.expanduser(name))
    return Path(os.path.abspath(found)) if found and (os.path.isabs(found) or os.path.dirname(name)) else None


def ask_git(folder, *args, text=b"", out=subprocess.PIPE):
    """What git answers. A ReviewError with its own reason if it cannot. Only for commands that look at no file of the
    project and write none (not status, diff or checkout): those start the filter programs that a repository names.

    A hook can have GIT_DIR, and then git takes every folder for the top of the files. Who keeps the repository elsewhere
    sets GIT_WORK_TREE as well."""
    env = {**os.environ, "LC_ALL": "C", "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "none"}     # and no network
    if "GIT_WORK_TREE" not in env:
        env.pop("GIT_DIR", None)
    exe = program("git")
    if not exe:
        raise ReviewError("git is not installed")
    try:
        run = subprocess.run([str(exe), *CAREFUL, "-C", str(folder), *args], input=text, stdout=out, stderr=subprocess.PIPE,
                             timeout=120, env=env)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ReviewError(f"git does not run: {e}") from None
    if run.returncode:
        said = " ".join(run.stderr.decode("utf-8", "replace").split())
        raise ReviewError(said.rpartition("fatal: ")[2] or f"git {args[0]} has failed")
    return run.stdout


def committed(folder, commit, names):
    """(name, what the file holds in a commit) for each of these files. None: it is not there, or not in this clone. A name
    is that from the top of the repository or, with "./" before it, that from the folder. A link that leads out of the commit
    is left out."""
    names = [name for name in names if "\n" not in name]             # git reads one from each line
    asked = "".join(f"{commit}:{name}\n" for name in names).encode("utf-8", "surrogateescape")
    with tempfile.TemporaryFile() as said:                          # a repository can hold more than the memory can
        try:
            ask_git(folder, "cat-file", "--batch", "--follow-symlinks", text=asked, out=said)
        except ReviewError as e:
            if "promisor remote" not in str(e):
                raise
            yield from dict.fromkeys(names).items()                 # so says git before 2.45 of a clone without all files
            return
        said.seek(0)
        for name in names:
            *_, kind, size = said.readline().split()                # an id, "blob" and a size, or the name and "missing"
            if size == b"missing":
                yield name, None
                continue
            data = said.read(int(size))
            said.readline()
            if kind == b"blob":
                yield name, data


def git(folder, files):
    """{commit, dirty} of the folder, None if it is not in a git repository. Dirty: one of the files read is not as in
    the commit."""
    folder = Path(folder).resolve()
    try:
        commit = ask_git(folder, "rev-parse", "HEAD").decode().strip()
    except ReviewError:
        return None
    try:
        names = {"./" + Path(os.path.relpath(f.parent.resolve() / f.name, folder)).as_posix(): f
                 for f in map(Path, filter(None, files))}
        was = dict(committed(folder, commit, names))
        same = all(_same(read_file(f), was.get(name)) for name, f in names.items())
    except (ReviewError, OSError, ValueError):          # one of them lies outside of the repository
        same = False
    return {"commit": commit, "dirty": not same}


def _same(data, was):
    """Is a file as git has it? Git can change its line ends, and of a file in Git LFS it has only the checksum."""
    return was is not None and (data.replace(b"\r\n", b"\n") == was.replace(b"\r\n", b"\n")
                                or hashlib.sha256(data).hexdigest().encode() in was[:200])
