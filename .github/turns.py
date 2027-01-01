"""Only for a while: do several KiCads that read the same schematic at the same time get in each other's way?"""
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import NAMESPACE_OID, uuid5

from kicad_review import kicad
from kicad_review.errors import ReviewError

SHEETS = 150
FONT = "(effects (font (size 1.27 1.27)))"
work = Path(tempfile.mkdtemp())
many, root, board = work / "many", work / "many" / "many.kicad_sch", work / "many" / "many.kicad_pcb"
tiny, alone = Path("tests/data/tiny"), work / "alone" / "tiny.kicad_pcb"
k = kicad.find()


def uid(name):
    return str(uuid5(NAMESPACE_OID, name))


def make():
    part = f"""(symbol "L:R" (exclude_from_sim no) (in_bom yes) (on_board yes) (property "Reference" "R" (at 0 2 0) {FONT})
  (property "Value" "R" (at 0 -2 0) {FONT}) (property "Footprint" "" (at 0 0 0) {FONT}) (property "Datasheet" "" (at 0 0 0) {FONT})
  (symbol "R_1_1" (pin passive line (at 0 0 0) (length 2.54) (name "~" {FONT}) (number "1" {FONT}))))"""
    head = '(kicad_sch (version 20250114) (generator "eeschema") (generator_version "9.0") (uuid "{}") (paper "A1")'
    many.mkdir()
    alone.parent.mkdir()
    shutil.copy(tiny / "tiny.kicad_pcb", alone)
    (many / "many.kicad_pro").write_text("{}")
    boxes = []
    for n in range(1, SHEETS + 1):
        x, y = 20 + 30 * (n % 20), 20 + 20 * (n // 20)
        boxes.append(f"""(sheet (at {x} {y}) (size 10 5) (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no)
  (stroke (width 0.1) (type solid)) (fill (color 0 0 0 0)) (uuid "{uid(f's{n}')}")
  (property "Sheetname" "s{n}" (at {x} {y} 0) {FONT}) (property "Sheetfile" "s{n}.kicad_sch" (at {x} {y + 7} 0) {FONT})
  (instances (project "many" (path "/{uid('root')}" (page "{n + 1}")))))""")
        (many / f"s{n}.kicad_sch").write_text(f"""{head.format(uid(f'f{n}'))} (lib_symbols {part})
 (symbol (lib_id "L:R") (at 100.33 100.33 0) (unit 1) (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no) (uuid "{uid(f'r{n}')}")
  (property "Reference" "R{n}" (at 100 98 0) {FONT}) (property "Value" "1k" (at 100 103 0) {FONT})
  (property "Footprint" "" (at 100 100 0) {FONT}) (property "Datasheet" "" (at 100 100 0) {FONT}) (pin "1" (uuid "{uid(f'p{n}')}"))
  (instances (project "many" (path "/{uid('root')}/{uid(f's{n}')}" (reference "R{n}") (unit 1))))))
""")
    root.write_text(f"""{head.format(uid('root'))} (lib_symbols) {' '.join(boxes)} (sheet_instances (path "/" (page "1"))))""")
    board.write_text("""(kicad_pcb (version 20241229) (generator "pcbnew") (generator_version "9.0") (general (thickness 1.6)) (paper "A4")
 (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user)) (setup) (net 0 "")
 (gr_rect (start 20 20) (end 60 60) (stroke (width 0.1) (type solid)) (fill no) (layer "Edge.Cuts") (uuid "%s")))""" % uid("edge"))


COUNT = {"netlist": lambda text: f"{text.count('<comp ref=')} parts",
         "erc": lambda text: f"{sum(len(s['violations']) for s in json.loads(text)['sheets'])} errors",
         "drc": lambda text: f"{len(json.loads(text)['schematic_parity'])} differences"}


def raw(kind, n, *words):
    """What one KiCad gives: how much it has found, or what it says."""
    out = work / f"{kind}{n}"
    run = subprocess.run([k.exe, *words[:-1], "-o", out, words[-1]], capture_output=True, text=True, errors="replace")
    if run.returncode:
        return f"exit code {run.returncode}: {(run.stderr.strip() or run.stdout.strip())[-150:]!r}"
    if kind in COUNT:
        found = COUNT[kind](out.read_text(encoding="utf-8", errors="replace"))
        return found + (f", it says {run.stderr.strip()[-200:]!r}" if "Failed" in run.stderr else "")
    return f"{len(out.read_bytes()) if out.is_file() else len([*out.iterdir()])}"


def readers():
    json_ = "--format", "json", "--severity-all"
    return [("drc", lambda n: raw("drc", n, "pcb", "drc", *json_, "--schematic-parity", board)),
            ("erc", lambda n: raw("erc", n, "sch", "erc", *json_, root)),
            ("netlist", lambda n: raw("netlist", n, "sch", "export", "netlist", "--format", "kicadxml", root))]


def ours():
    """The same by kicad-review itself."""
    def one(kind, call):
        def do(n):
            try:
                got = call()
            except ReviewError as e:
                return f"error: {e}"
            return COUNT[kind](got if isinstance(got, str) else json.dumps(got))
        return kind, do
    return [one("drc", lambda: k.drc(board)), one("erc", lambda: k.erc(root)), one("netlist", lambda: k.netlist(root))]


def boards():
    json_ = "--format", "json", "--severity-all"
    layers = "--mode-multi", "--page-size-mode", "1", "--exclude-drawing-sheet", "--layers", "F.Cu,B.Cu,F.SilkS,Edge.Cuts"
    return [("check", lambda n: raw("check", n, "pcb", "drc", *json_, alone)),
            ("drawings", lambda n: raw("drawings", n, "pcb", "export", "svg", *layers, alone)),
            ("body", lambda n: raw("body.glb", n, "pcb", "export", "glb", "--force", alone))]


def phase(title, works, at_once, seconds):
    """The works again and again, so many at the same time. What came out how often."""
    seen, rounds, end = defaultdict(Counter), 0, time.time() + seconds
    with ThreadPoolExecutor(at_once) as pool:
        while time.time() < end:
            jobs = [(name, pool.submit(do, n)) for n, (name, do) in enumerate(works)]
            for name, job in jobs:
                seen[name][job.result()] += 1
            rounds += 1
    print(f"\n{title}: {rounds} rounds", flush=True)
    for name, results in seen.items():
        for what, times in results.most_common():
            print(f"  {name:9} {times:5} times  {what}", flush=True)
    return all(len(results) == 1 for results in seen.values())


if __name__ == "__main__":
    make()
    factor = float(sys.argv[1]) if len(sys.argv) > 1 else 1
    print(f"KiCad {k.version}, {SHEETS} sheets, takes turns: {kicad.TAKE_TURNS}")
    phase("KiCad three times at once", readers(), 3, 200 * factor)
    phase("KiCad six times at once", readers() * 2, 6, 100 * factor)
    same = phase("One KiCad after another", readers(), 1, 100 * factor)
    good = phase("kicad-review as it is now", ours(), 3, 150 * factor)
    phase("Only the board, three times at once", boards(), 3, 100 * factor)
    print(f"\nalways the same: one after another {same}, kicad-review {good}")
    sys.exit(not (same and good))
