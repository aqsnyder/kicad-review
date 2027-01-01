"""KiCad beside kicad.py, picture.py and simple.py: every drawing is of the layer or the sheet that it is said to be,
the small pictures look like KiCad's own, the simplified ones have everything in its place, and no command leaves a
trace in the project. What needs no KiCad is in test_kicad_runner.py and test_pictures.py.

Some of it is looked at in a Chromium, pixel by pixel. Without one that is skipped, as in test_browser.py."""
import json
import math
import os
import re
import shutil
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

import pytest

from conftest import CLI, MAJOR, needs_kicad
from kicad_review import kicad, pcb, picture, schematic, simple, solid
from kicad_review.errors import ReviewError

pytestmark = needs_kicad
REQUIRED = os.environ.get("KICAD_REVIEW_REQUIRE_BROWSER")
HERE = "/opt/pw-browsers/chromium"
CHROMIUM = os.environ.get("KICAD_REVIEW_CHROMIUM") or (HERE if Path(HERE).exists() else None)


@pytest.fixture(scope="module")
def k():
    return kicad.find(CLI)


def files(folder):
    return {f.relative_to(folder).as_posix(): f.read_bytes() for f in folder.rglob("*") if f.is_file()}


def read(file):
    return Path(file).read_text(encoding="utf-8")


def written(svg):
    """[(text, x, y, width, height), ...]: every text on KiCad's drawing with the box round it, in millimetres. KiCad
    draws it as lines, and puts it there once more, invisible, to be searched for."""
    out = []

    def walk(node, turn):
        for child in node:
            a = child.attrib
            now = turn + a.get("transform", "")
            if child.tag != picture.SVG + "text":
                walk(child, now)
                continue
            x, y, width, height = float(a["x"]), float(a["y"]), float(a["textLength"]), 0.75 * float(a["font-size"])
            x -= {"start": 0, "middle": width / 2, "end": width}[a["text-anchor"]]
            m = picture._matrix(now)
            corners = [(m[0] * u + m[2] * v + m[4], m[1] * u + m[3] * v + m[5])
                       for u in (x, x + width) for v in (y - height, y)]
            left, top, right, bottom = (f(c[k] for c in corners) for f in (min, max) for k in (0, 1))
            out.append((child.text or "", left, top, right - left, bottom - top))

    walk(picture._parse(svg), "")
    return out


# ---------------------------------------------------------------- the right drawing
TITLES = {                                                          # odd ones, and some that make one file name
    "0 F.Cu": "GND", "4 In1.Cu": "gnd", "6 In2.Cu": "GND", "2 B.Cu": "a/b: c*d?", "5 F.SilkS": "x.y",
    "7 B.SilkS": "x_y", "1 F.Mask": "Lötstopp 100%", "3 B.Mask": " blank ", "25 Edge.Cuts": "",
    "39 User.1": "<b>&amp;", "41 User.2": "a,b;c"}


def test_every_layer_gets_its_own_drawing_whatever_its_title_is(k, tmp_path):
    """Every layer has one line, each at a height of its own."""
    names = [layer.split()[1] for layer in TITLES]
    layers = "".join(f'({number} "{name}" {"signal" if ".Cu" in name else "user"} "{title}")'
                     for (number, name), title in zip(map(str.split, TITLES), TITLES.values()))
    lines = "".join(f'(gr_line (start 10 {20 + n}) (end 90 {20 + n}) (stroke (width 0.2) (type solid))'
                    f' (layer "{name}"))' for n, name in enumerate(names))
    board = tmp_path / "odd titles.kicad_pcb"
    board.write_text(f'(kicad_pcb (version 20241229) (generator "pcbnew") (paper "A4") (layers {layers}) {lines})',
                     encoding="utf-8")
    drawn = k.layers(board, names, tmp_path / "svg")
    assert [re.findall(r'd="M\s*10\.0+[ ,]+([\d.]+)', read(drawn[name])) for name in names] == \
        [[f"{20 + n}.0000"] for n in range(len(names))]
    with pytest.raises(ReviewError, match="drew nothing for the layer In3.Cu of odd titles.kicad_pcb"):
        k.layers(board, ["F.Cu", "In3.Cu"], tmp_path / "svg3")


@pytest.mark.parametrize("name", ["complex_hierarchy/complex_hierarchy", "multichannel/multichannel_mixer",
                                  "video/video"])
def test_every_sheet_gets_the_drawing_with_its_own_parts(k, demo, tmp_path, name):
    root = (demo(Path(name).parent) / Path(name).name).with_suffix(".kicad_sch")
    text = read(root)                                               # a sheet's name may hold anything too
    name = re.search(r'\(property "Sheetname" "([^"]+)"', text)[1]
    root.write_text(text.replace(f'"Sheetname" "{name}"', '"Sheetname" "a: \\"b\\" <c> & d-e"'), encoding="utf-8")
    model = schematic.read(root)
    drawn = k.sheets(root, tmp_path / "svg")
    chosen = [k.sheet_file(model, sheet) for sheet in model.sheets]
    assert len(set(chosen)) == len(model.sheets) == len(drawn) and "" not in chosen
    for sheet, file in zip(model.sheets, chosen):
        words = {word for word, *_ in written(read(drawn[file]))}
        words |= {re.sub(r"[A-Z]$", "", word) for word in words}                            # U1A is a unit of U1
        assert {s.ref for s in sheet.symbols if not s.ref.startswith("#")} <= words, sheet.path


# ---------------------------------------------------------------- the project
def test_all_commands_at_once_leave_the_project_as_it_was(k, tiny, tmp_path):
    board, root = tiny / "tiny.kicad_pcb", tiny / "tiny.kicad_sch"
    (tiny / "tiny.kicad_prl").write_text('{"meta": {"filename": "tiny.kicad_prl", "version": 3}}', encoding="utf-8")
    before = files(tiny)
    drc, erc, netlist, layers, sheets, glb = kicad.together([
        partial(k.drc, board), partial(k.erc, root), partial(k.netlist, root), partial(k.layers, board, ["F.Cu"],
        tmp_path / "layers"), partial(k.sheets, root, tmp_path / "sheets"), partial(k.glb, board, tmp_path / "x.glb")])
    assert files(tiny) == before
    assert drc["violations"] == drc["unconnected_items"] == drc["schematic_parity"] == []
    assert [sheet["violations"] for sheet in erc["sheets"]] == [[], []]
    assert netlist.startswith("<?xml") and '<comp ref="R1">' in netlist
    assert list(layers) == ["F.Cu"] and len(sheets) == 2 and glb.stat().st_size


def cut(file):
    file.write_text(read(file)[:3000], encoding="utf-8")


def test_a_damaged_file_is_said_in_one_line_and_never_passes(k, tiny, tmp_path):
    board, root = tiny / "tiny.kicad_pcb", tiny / "tiny.kicad_sch"
    cut(root)                                                       # KiCad 10 and 11 check the board without it then
    alone = tiny / "alone.kicad_pcb"
    shutil.copy(board, alone)
    cut(alone)
    before = files(tiny)
    for work, *files_and_more in ((k.drc, board), (k.erc, root), (k.netlist, root), (k.sheets, root, tmp_path),
                                  (k.drc, alone), (k.layers, alone, ["F.Cu"], tmp_path)):
        with pytest.raises(ReviewError) as e:
            work(*files_and_more)
        said = str(e.value)
        assert re.match(r"KiCad [\d.]+ (could not compare tiny.kicad_pcb with its schematic|\(.*\) failed): ", said)
        assert "\n" not in said and str(tmp_path) not in said
    assert files(tiny) == before


# ---------------------------------------------------------------- custom rules and 3D models
GOOD = '(version 1)\n(rule "a" (layer "TOP") (constraint clearance (min 0.2mm)))\n'
MISTAKES = ['(rule "b" (constraint tracc_width (min 0.1mm)))', '(rule "b" (constraint track_width (min 0.1mm))',
            '(rule "b" (layer "TOPP") (constraint track_width (min 0.1mm)))']
if MAJOR != 9:                                                      # KiCad 9 loses only this rule, and nothing shows it
    MISTAKES.append('(rule "b" (constraint track_width (min 0.1mm)) (condition "A.NetNam == \'/VIN\'"))')


@pytest.mark.parametrize("mistake", ["", *MISTAKES])
def test_a_mistake_in_the_custom_rules_is_found(k, tiny, mistake):
    board, rules = tiny / "tiny.kicad_pcb", tiny / "tiny.kicad_dru"
    board.write_text(read(board).replace('(0 "F.Cu" signal)', '(0 "F.Cu" signal "TOP")'), encoding="utf-8")
    rules.write_text(GOOD + mistake, encoding="utf-8")
    if mistake and MAJOR > 10:
        with pytest.raises(ReviewError, match="custom design rules"):
            k.reads_rules(rules)
    else:
        assert k.reads_rules(rules) is not bool(mistake)


VRML = """#VRML V2.0 utf8
Shape { geometry IndexedFaceSet { coord Coordinate { point [ 0 0 0, 1 0 0, 0 1 0 ] } coordIndex [ 0 1 2 -1 ] } }
"""


def test_the_models_of_an_older_library_and_of_the_project_are_exported(k, tiny, demos, tmp_path):
    """Also if one of them is VRML without a STEP model beside it, on which KiCad 11.0.0 RC1 crashes."""
    model, library, own = next(demos.rglob("Crystal_SMD_4P_2520.step")), tmp_path / "library", tiny / "own"
    for folder in (library, own):
        folder.mkdir()
        shutil.copy(model, folder / "part.step")
    if MAJOR == 9:
        (library / "part.wrl").write_text(VRML, encoding="utf-8")   # since KiCad 10 the library has STEP files only
    (own / "only.wrl").write_text(VRML, encoding="utf-8")
    settings, board = tiny / "tiny.kicad_pro", tiny / "tiny.kicad_pcb"
    data = json.loads(read(settings))
    data["text_variables"] = {**data.get("text_variables", {}), "KICAD6_3DMODEL_DIR": library.as_posix()}
    settings.write_text(json.dumps(data), encoding="utf-8")
    names = {"R1": ["${KICAD6_3DMODEL_DIR}/part.wrl"], "D1": ["own/part.step", "${KIPRJMOD}/own/only.wrl"]}
    text = read(board)
    for ref, some in names.items():
        end = text.index("\n\t)", text.index(f'"Reference" "{ref}"'))
        text = text[:end] + "".join(f'\n(model "{name}" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))'
                                    for name in some) + text[end:]
    board.write_text(text, encoding="utf-8")
    before, model = files(tiny), pcb.read(board)
    glb = k.glb(board, tmp_path / "x.glb")
    parts = solid.read(glb.read_bytes(), model)["parts"]
    assert {model.footprints[part[0]].ref for part in parts} == set(names) and files(tiny) == before


# ---------------------------------------------------------------- pixel by pixel
COMPARE = """async ([a, b, W, H]) => {
  const draw = async text => {
    const image = new Image(), url = URL.createObjectURL(new Blob([text], {type: "image/svg+xml"}));
    await new Promise((done, failed) => { image.onload = done; image.onerror = failed; image.src = url; });
    const g = new OffscreenCanvas(W, H).getContext("2d", {willReadFrequently: true});
    g.fillStyle = "#fff"; g.fillRect(0, 0, W, H); g.drawImage(image, 0, 0, W, H); URL.revokeObjectURL(url);
    return new Uint32Array(g.getImageData(0, 0, W, H).data.buffer);
  };
  const A = await draw(a), B = await draw(b), around = [0, -1, 1, -W, W, -W - 1, -W + 1, W - 1, W + 1];
  const like = (p, q) => p === q || [0, 8, 16].every(n => Math.abs((p >> n & 255) - (q >> n & 255)) < 24);
  const near = (p, Q, i) => around.some(d => like(p, Q[i + d]));
  let painted = 0, lost = 0;
  for (let i = W + 1; i < A.length - W - 1; i++) {
    if (A[i] !== A[0]) painted++;
    if (A[i] !== B[i] && !(near(A[i], B, i) && near(B[i], A, i))) lost++;
  }
  return [painted, lost];
}"""


@pytest.fixture(scope="module")
def compare():
    """compare(svg, other svg, box in mm, pixels per mm) gives how many pixels the first one paints, and how many of one
    of them have nothing like them in the other, also not one pixel beside it."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        if REQUIRED:
            raise
        pytest.skip("Playwright is not installed")

    def sized(svg, box, scale):
        head, rest = svg.split("<svg", 1)[1].split(">", 1)
        head = re.sub(r'\s(width|height|viewBox)="[^"]*"', "", head)
        return f'<svg width="{round(box[2] * scale)}" height="{round(box[3] * scale)}" shape-rendering="crispEdges" ' \
               f'viewBox="{" ".join(map(str, box))}" {head}>{rest}'

    with ThreadPoolExecutor(1) as pool:         # Playwright runs once in a thread, and test_browser.py has it in ours
        try:
            p = pool.submit(lambda: sync_playwright().start()).result()
            browser = pool.submit(p.chromium.launch, executable_path=CHROMIUM).result()
        except Exception as e:
            if REQUIRED:
                raise
            pytest.skip(f"no Chromium: {str(e).splitlines()[0]}")
        tab = pool.submit(browser.new_page).result()
        yield lambda a, b, box, scale: pool.submit(tab.evaluate, COMPARE, [
            sized(a, box, scale), sized(b, box, scale), round(box[2] * scale), round(box[3] * scale)]).result()
        pool.submit(browser.close).result()
        pool.submit(p.stop).result()


def svg(p, black=False):
    """A picture as the page paints it, but for its texts. black: only its shapes, in one colour."""
    def color(name):
        return name if name == "none" else "#000" if black else p["color"] if name == "layer" else name

    out = ['<svg xmlns="http://www.w3.org/2000/svg"><g stroke-linecap="round" stroke-linejoin="round">']
    if p["paper"]:
        out.append(f'<rect width="100%" height="100%" fill="{p["paper"]}"/>')
    out += [f'<image x="{x}" y="{y}" width="{w}" height="{h}" preserveAspectRatio="none" href="{data}"/>'
            for x, y, w, h, data in p["images"]]
    for number, data in p["runs"]:
        fill, opacity, line, line_opacity, width, dash, *more = p["styles"][number]
        clear = "" if black else f'fill-opacity="{opacity}" stroke-opacity="{line_opacity}"'
        rule = "evenodd" if "evenodd" in "".join(more) else "nonzero"
        out.append(f'<path fill="{color(fill)}" stroke="{color(line)}" stroke-width="{width / 1000}" {clear} '
                   f'stroke-dasharray="{dash or "none"}" fill-rule="{rule}" d="{data}"/>')
    return "\n".join(out) + "</g></svg>"


def around(board):
    """The part of the page with the board, as a box."""
    x, y = zip(*[p for some in (*board.outlines, *(f.body for f in board.footprints)) for p in some])
    return min(x) - 1, min(y) - 1, max(x) - min(x) + 2, max(y) - min(y) + 2


STAR = "(pts (xy 20 20) (xy 35 32) (xy 16 32) (xy 31 20) (xy 25 38))"
RARE = [                                                            # the demos have no or few of these
    f'(gr_poly {STAR} (stroke (width 0.2) (type solid)) (fill yes) (layer "LAYER"))',
    '(gr_circle (center 45 28) (end 51 28) (stroke (width 1) (type solid)) (fill yes) (layer "LAYER"))',
    '(gr_rect (start 48 22) (end 60 34) (stroke (width 0) (type solid)) (fill yes) (layer "LAYER"))',
    '(gr_line (start 20 45) (end 60 48) (stroke (width 0.4) (type dash)) (layer "LAYER"))',
    '(gr_arc (start 20 55) (mid 30 50) (end 40 55) (stroke (width 0.3) (type dash_dot)) (layer "LAYER"))',
    '(gr_circle (center 52 55) (end 57 55) (stroke (width 0.2) (type dot)) (fill no) (layer "LAYER"))',
    '(gr_curve (pts (xy 20 65) (xy 30 55) (xy 40 75) (xy 50 65)) (stroke (width 0.3) (type solid)) (layer "LAYER"))',
    '(gr_text "Ring 8 &\\n<b>" (at 60 70 30) (layer "LAYER") (effects (font (size 3 2) (thickness 0.4) (italic yes))'
    ' (justify left mirror)))']


def test_rare_shapes_look_like_kicads_own(k, compare, tmp_path):
    """Also on the mask, where KiCad lets them shine through, so that they add up where they overlap."""
    board = tmp_path / "rare.kicad_pcb"
    shapes = "\n".join(shape.replace("LAYER", name) for name in ("F.SilkS", "F.Mask") for shape in RARE)
    board.write_text('(kicad_pcb (version 20241229) (generator "pcbnew") (paper "A4") (layers (0 "F.Cu" signal) '
                     f'(2 "B.Cu" signal) (5 "F.SilkS" user) (1 "F.Mask" user)) {shapes})', encoding="utf-8")
    for its in k.layers(board, ["F.SilkS", "F.Mask"], tmp_path / "svg").values():
        painted, lost = compare(read(its), svg(picture.from_svg(read(its))), (10, 10, 60, 70), 40)
        assert painted > 5e5 and lost <= painted / 1e4, its.name


@pytest.mark.parametrize("name", ["pic_programmer/pic_programmer", "stickhub/StickHub"])
def test_the_layers_of_a_board_look_like_kicads_own(k, demo, compare, tmp_path, name):
    file = (demo(Path(name).parent) / Path(name).name).with_suffix(".kicad_pcb")
    board = pcb.read(file)
    drawn, total = k.layers(file, [x.name for x in board.layers], tmp_path / "svg"), 0
    for layer, its in drawn.items():
        painted, lost = compare(read(its), svg(picture.from_svg(read(its))), around(board), 40)
        assert lost <= painted / 1000, layer
        total += painted
    assert total > 1e6


@pytest.mark.parametrize("name", ["complex_hierarchy/complex_hierarchy", "interf_u/interf_u"])
def test_the_sheets_look_like_kicads_own(k, demo, compare, tmp_path, name):
    root = (demo(Path(name).parent) / Path(name).name).with_suffix(".kicad_sch")
    for its in k.sheets(root, tmp_path / "svg").values():
        small = picture.from_svg(read(its))
        painted, lost = compare(read(its), svg(small), small["box"], 20)
        assert painted > 1e5 and lost <= painted / 1000, its.name


# ---------------------------------------------------------------- the simplified drawings
@pytest.mark.parametrize("name, without", [
    ("pic_programmer/pic_programmer", ()),
    ("stickhub/StickHub", (".Mask", ".Paste"))])                    # it has margins there, and model.Board has none
def test_the_simplified_layers_have_every_line_where_kicad_has_it(k, demo, compare, tmp_path, name, without):
    file = (demo(Path(name).parent) / Path(name).name).with_suffix(".kicad_pcb")
    board = pcb.read(file)
    names = [x.name for x in board.layers if not x.name.endswith(without)]
    for layer, its in k.layers(file, names, tmp_path / "svg").items():
        lines = re.sub(r'<g class="stroked-text">.*?</g>', "", read(its), flags=re.S)
        painted, lost = compare(svg(picture.from_svg(lines), True), svg(simple.layer(board, layer), True),
                                around(board), 40)
        assert lost <= painted / 1e5, layer


def middle(text, width):
    """Where the middle of a text of the simplified drawing is, if it is so wide: worked out as the page paints it."""
    x, y, size, angle, align, level, _, _, mirror, *_ = text
    along = {"left": width / 2, "center": 0, "right": -width / 2}[align] * (-1 if mirror else 1)
    down, turn = {"top": size / 2, "middle": 0, "bottom": -size / 2}[level], math.radians(-angle)
    return x + along * math.cos(turn) - down * math.sin(turn), y + along * math.sin(turn) + down * math.cos(turn)


def in_place(texts, svg):
    """(how many of these texts of one line KiCad has at the same place, those that it does not have there)"""
    theirs, missed, right = written(svg), [], 0
    for text in texts:
        words, size, upright = text[10].strip(), text[2], abs(math.sin(math.radians(text[3]))) > .5
        if not words or "\n" in words or "~{" in words:
            continue
        same = words, words.removeprefix("File: ")                  # KiCad 11 leaves that out at the box of a sheet
        found = [(x + w / 2, y + h / 2, h if upright else w) for said, x, y, w, h in theirs if said.strip() in same]
        if any(math.dist(middle(text, width), (x, y)) < size * 0.4 for x, y, width in found):
            right += 1
        else:
            missed.append(text)
    return right, missed


def test_the_simplified_drawings_have_every_text_where_kicad_has_it(k, demo, tmp_path):
    file = demo("pic_programmer") / "pic_programmer.kicad_pcb"
    board, model = pcb.read(file), schematic.read(file.with_suffix(".kicad_sch"))
    layers = k.layers(file, [x.name for x in board.layers], tmp_path / "layers")
    sheets = k.sheets(model.path, tmp_path / "sheets")
    of_layers = [in_place(simple.layer(board, layer)["texts"], read(its)) for layer, its in layers.items()]
    of_sheets = [in_place(simple.sheet(model, n)["texts"][1:], read(sheets[k.sheet_file(model, sheet)]))
                 for n, sheet in enumerate(model.sheets)]
    assert sum(right for right, _ in of_layers) > 100 and sum(right for right, _ in of_sheets) > 500
    assert not [text for _, missed in of_layers + of_sheets for text in missed]
