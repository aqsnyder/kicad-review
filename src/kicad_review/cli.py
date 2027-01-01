"""kicad-review: look through a KiCad design before it is ordered.

    kicad-review build board.kicad_pcb       one HTML page: sheets, board, 3D, findings, studies and notes, linked
    kicad-review check board.kicad_pcb       may it be ordered? KiCad's checks, the studies and the notes in one answer
    kicad-review status board.kicad_pcb      is the last answer still right, or has something changed since? runs nothing
    kicad-review inspect board.kicad_pcb     what is in the design, as text or as JSON
    kicad-review guide                       how to run a review, for a person or an agent

Every command also takes the project file, the root sheet or the folder of the project.

Exit code 0: done, and for check and status: nothing stands in the way. 1: a finding blocks a release, or status finds no
answer, or one that is out of date or not complete. 2: something could not be checked or read; one line says what.
"""
import argparse
import errno
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import threading
import traceback
import webbrowser
from contextlib import contextmanager, redirect_stderr, redirect_stdout, suppress
from importlib import resources
from pathlib import Path

from . import __version__, diff, findings, kicad, notes, page, pagedata, project, record, review, tell
from .errors import ReviewError
from .text import many, printable

PROG = "kicad-review"


def _review(args, pro, **more):
    """(the review.Review, the diff.Version that --since names or None, [what has changed since then])"""
    cli = None if args.no_kicad else kicad.find(args.kicad_cli)
    if cli and args.command != "inspect" and sys.stderr.isatty():
        print(f"KiCad {cli.version} works on {pro.name}. A large board takes minutes.", file=sys.stderr)

    def make():
        return review.make(pro, cli, args.drc, args.erc, args.notes, variant=args.variant, **more)

    if args.since is None:
        return make(), None, []
    with tempfile.TemporaryDirectory(prefix="kicad-review-", ignore_cleanup_errors=True) as folder:
        old = diff.version(pro, args.since, folder, cli, args.variant)          # before the work, not after it
        r = make()
        return r, old, diff.compare(old.review, r)


def _command(name, args, options, *more):
    """A command about the same board, as it can be typed here, with these options as far as they were given."""
    words = [PROG, name, *([args.board] if args.board != "." else [])]
    for option in options:
        value = getattr(args, option)
        words += ["--" + option.replace("_", "-"), *([] if value is True else [value])] if value else []
    if os.name != "nt":
        return shlex.join([*words, *more])
    line = [subprocess.list2cmdline([word]) for word in (*words, *more)]
    return " ".join(f'"{word}"' if re.search(r"[&|^();,%]", word) and '"' not in word else word for word in line)


def _print(data):
    print(json.dumps(data, indent=1, ensure_ascii=False))


def build(args):
    pro = project.find(args.board, args.variant)
    file = Path(args.out) if args.out else pro.page
    page.refuse(file)                                       # before the work, not after it
    r, old, changes = _review(args, pro, check=not args.no_checks, draw=True)
    page.write(pagedata.make(r, r.pictures, old.title if old else "", changes), file)
    counts = findings.counts(r.findings)
    blocks = sum(f.blocks for f in r.findings)
    changed = sum(c.kind != "note" for c in changes)
    if args.json:
        _print({"page": str(file), "result": r.result, "blocks": blocks, "findings": counts,
                **({"changes": changed} if old else {}), "drawn_by": r.pictures["by"]})
    else:
        by = f"KiCad {r.kicad.version}" if r.pictures["by"] == "kicad" else "kicad-review, simplified"
        print(f"{file}: {file.stat().st_size / 1e6:.1f} MB, "
              f"{many(len(r.schematic.sheets) if r.schematic else 0, 'sheet')}, {many(len(r.parts), 'part')}, drawn by {by}")
        print(f"{many(sum(c['open'] for c in counts.values()), 'open finding')}, {blocks} blocking a release"
              + (f". Not checked: {_unchecked(r)}" if r.result == "unchecked" else ""))
        if old:
            print(f"{many(changed, 'change')} since {old.title}")
    for text in (*pro.warnings, *r.messages, *(c.title for c in changes if c.kind == "note")):
        print(f"note: {text}", file=sys.stderr)
    if args.open:
        webbrowser.open(file.resolve().as_uri())
    return 0


def _unchecked(r):
    return "; ".join(f"{c.what}: {c.text}" for c in r.checked if c.needed and c.state != "done")


def check(args):
    pro = project.find(args.board, args.variant)
    folder = None if args.no_record else Path(args.out) if args.out else pro.record
    if folder:
        record.refuse(folder)                               # before the work, not after it
    r, _, _ = _review(args, pro, need=args.need)
    wrong = [f"not everything was checked. {_unchecked(r)}"] if r.result == "unchecked" else []
    if folder:
        try:
            record.write(r, folder)
        except ReviewError as e:                            # the answer is told all the same
            folder = None
            wrong.append(f"{e}. Name another folder with --out, or write none with --no-record")
    if args.json:
        _print(record.summary(r))
    else:
        see = _command("build", args, ("notes", "drc", "erc", "variant", "kicad_cli", "no_kicad"), "--open")
        print(record.on_screen(r, see, folder))
    if wrong:
        raise ReviewError("; ".join(wrong))
    return 0 if r.result == "pass" else 1


def status(args):
    pro = project.find(args.board, args.variant)
    code, text, data = record.status(pro, Path(args.out) if args.out else pro.record,
                                     _command("check", args, ("variant", "out")))
    _print(data) if args.json else print(text)
    return code


def inspect(args):
    r, old, changes = _review(args, project.find(args.board), check=False)
    data = tell.everything(r, args.part or (), args.net or (), old, changes)
    _print(data) if args.json else print(tell.summary(data))
    return 0


def guide(args):
    print(resources.files("kicad_review").joinpath("guide.md").read_text(encoding="utf-8"))
    return 0


def _need(text):
    words = [w for w in text.lower().replace(" ", "").split(",") if w]
    wrong = [w for w in words if w not in (*notes.NEEDS, "nothing")]
    if wrong or not words:
        raise argparse.ArgumentTypeError(f"a list of {', '.join(notes.NEEDS)}, or nothing, not {text!r}")
    return [w for w in words if w != "nothing"]


def _parser():
    ap = argparse.ArgumentParser(prog=PROG, description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"{PROG} {__version__}")
    sub = ap.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def command(name, run, text):
        p = sub.add_parser(name, help=text, description=text)
        p.set_defaults(run=run)
        if name != "guide":
            p.add_argument("board", nargs="?", default=".",
                           help="the board, the project or its folder (default: this folder)")
        return p

    def variant(p, text):
        p.add_argument("--variant", default="", metavar="NAME", help=f"{text} this design variant (KiCad 10 and newer)")

    def common(p, reports=True, since=True):
        p.add_argument("--notes", default="", metavar="FILE", help="the notes file (default: <board>.review.toml)")
        if since:
            p.add_argument("--since", metavar="VERSION", help="also list what has changed since a git revision, or "
                                                              "since a copy of the project in another folder")
        else:
            p.set_defaults(since=None)
        if reports:
            p.add_argument("--drc", default="", metavar="FILE",
                           help="KiCad's design rule report as JSON, instead of a new one")
            p.add_argument("--erc", default="", metavar="FILE",
                           help="KiCad's electrical rule report as JSON, instead of a new one")
        else:
            p.set_defaults(drc="", erc="")
        variant(p, "review")
        p.add_argument("--kicad-cli", default="", metavar="FILE",
                       help="KiCad's kicad-cli (default: that of the environment variable KICAD_CLI, else the one on the "
                            "PATH, else the newest that is installed)")
        p.add_argument("--no-kicad", action="store_true",
                       help="do without KiCad: simplified drawings, and none of KiCad's rule checks")
        p.add_argument("--json", action="store_true", help="print the result as JSON")

    p = command("build", build, "make the HTML page")
    p.add_argument("-o", "--out", default="", metavar="FILE",
                   help="the page (default: <board>_review.html beside the board)")
    common(p)
    p.add_argument("--no-checks", action="store_true", help="do not let KiCad check the rules: faster, and the page says so")
    p.add_argument("--open", action="store_true", help="open the page in the browser")

    p = command("check", check, "say whether the design may be ordered, and write that down beside the board")
    common(p, since=False)
    p.add_argument("--need", type=_need, metavar="LIST", help="what must have been checked: drc, erc, physics, spice "
                                                             "(default: drc,erc, or what the notes file says)")
    p.add_argument("--out", default="", metavar="FOLDER", help="the folder for the record (default: <board>.review)")
    p.add_argument("--no-record", action="store_true", help="write nothing")

    p = command("status", status, "say whether the last check passed and is still right. It runs nothing")
    p.add_argument("--out", default="", metavar="FOLDER", help="the folder of the record (default: <board>.review)")
    variant(p, "the last check of")
    p.add_argument("--json", action="store_true", help="print the answer as JSON")

    p = command("inspect", inspect, "tell what is in the design")
    p.add_argument("--part", action="append", metavar="REF",
                   help="only this part, with its pins (more than one is fine, R* too)")
    p.add_argument("--net", action="append", metavar="NAME",
                   help="only this net, by its full or short name (more than one is fine, VCC* too)")
    common(p, reports=False)

    command("guide", guide, "how to run a review, for a person or an agent")
    return ap


class _Printable:
    """stdout or stderr for texts that can come from a design: these must not give orders to the terminal."""

    def __init__(self, stream):
        self.stream = stream                                # None if this program was started without it

    def write(self, text):
        if self.stream:
            self.stream.write(printable(text))

    def flush(self):
        if self.stream:
            self.stream.flush()

    def isatty(self):
        return bool(self.stream) and self.stream.isatty()


@contextmanager
def _stoppable():
    """A signal that would end this program ends KiCad and then raises KeyboardInterrupt(its number), as Ctrl+C does, so
    that everything which was begun is tidied up: a time limit and a cancelled job send such signals. Only the main thread
    gets them, and what `nohup` or a program that calls main() has set for a signal stays."""
    def stop(number, _):
        for each in before:                                 # `timeout` sends its signal twice
            signal.signal(each, signal.SIG_IGN)
        kicad.stop()
        raise KeyboardInterrupt(number)

    before = {}
    if threading.current_thread() is threading.main_thread():
        for number in (getattr(signal, name, None) for name in ("SIGINT", "SIGTERM", "SIGHUP", "SIGBREAK")):
            if number and signal.getsignal(number) in (signal.SIG_DFL, signal.default_int_handler):
                before[number] = signal.signal(number, stop)
    try:
        yield
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)
        kicad.stopped.clear()


def _run(argv):
    """Do what the command line says. Returns the exit code. An OSError says that the output cannot be written."""
    try:
        if argv[:1] == ["init-notes"]:
            raise ReviewError("init-notes is gone: write notes in the page and save them there, or see kicad-review guide")
        if "--strict" in argv:
            raise ReviewError("--strict is gone: a finding of severity medium never blocks. Set its rule to error in "
                              "KiCad, or write a note of severity high")
        args = _parser().parse_args(argv)
        with redirect_stdout(_Printable(sys.stdout)), redirect_stderr(_Printable(sys.stderr)), _stoppable():
            code = args.run(args)
            sys.stdout.flush()
            return code
    except ReviewError as e:
        said = " ".join(str(e).split())
    except KeyboardInterrupt as e:
        print(f"{PROG}: stopped", file=sys.stderr)
        return 128 + (e.args or [signal.SIGINT])[0]
    except OSError as e:
        if not e.filename:
            raise
        said = f"{Path(str(e.filename)).name} cannot be read or written: {e.strerror}"
    except Exception:                                       # never 1, which means that the design was checked
        print(printable(traceback.format_exc()), end="", file=sys.stderr)
        said = "this is a mistake in kicad-review, not in the design. Please report it with the lines above"
    print(printable(f"{PROG}: {said}"), file=sys.stderr)
    return 2


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):                 # a Windows console may know fewer letters than a design holds
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        return _run(sys.argv[1:] if argv is None else argv)
    except OSError as e:
        with suppress(OSError):
            if e.errno not in (errno.EPIPE, errno.EINVAL):          # what reads it has stopped, as `head` does; on Windows
                print(f"{PROG}: the output or a temporary file cannot be written: {e.strerror or e}", file=sys.stderr)
        for stream in filter(None, (sys.stdout, sys.stderr)):       # what they still hold is written at the end
            os.dup2(os.open(os.devnull, os.O_WRONLY), stream.fileno())
        return 2


if __name__ == "__main__":                                  # python -m kicad_review.cli, which 0.1 was often run by
    sys.exit(main())
