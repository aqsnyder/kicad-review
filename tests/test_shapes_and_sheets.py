"""What boards and schematics hold beyond the simple case: slots, cut-outs, panels, units, page numbers, set text."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

import kicad_review
from kicad_review.checks import run_prefab_checks
from kicad_review.flow import _classify_net
from kicad_review.pcb import parse_pcb
from kicad_review.schematic import parse_schematic_hierarchy

VIEWER = Path(kicad_review.__file__).parent / "assets" / "viewer.html"


def _board(tmp_path: Path, body: str) -> dict:
    path = tmp_path / "b.kicad_pcb"
    path.write_text(
        f"""(kicad_pcb (version 20241229) (generator "pcbnew") (general (thickness 1.6))
  (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))
  {body}
)""",
        encoding="utf-8",
    )
    return parse_pcb(path)


def _area(ring: list) -> float:
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:] + ring[:1]))) / 2


def test_slots_and_drill_offsets(tmp_path: Path):
    pcb = _board(
        tmp_path,
        """(gr_rect (start 0 0) (end 20 10) (layer "Edge.Cuts"))
  (footprint "USB_C" (layer "F.Cu") (at 5 5) (property "Reference" "J1" (at 0 0))
    (pad "S1" thru_hole oval (at 0 0) (size 1 2.1) (drill oval 0.6 1.7) (layers "*.Cu"))
    (pad "S2" thru_hole oval (at 3 0) (size 2.1 1) (drill oval 1.7 0.6 (offset 0.1 0)) (layers "*.Cu"))
    (pad "1" smd rect (at 6 0) (size 1 1) (drill (offset 0.2 0)) (layers "F.Cu"))
    (pad "2" thru_hole circle (at 9 0) (size 1.6 1.6) (drill 0.9) (layers "*.Cu"))
  )""",
    )
    pads = {p[0]: p for p in pcb["fps"][0]["p"]}
    # A slot counts by its narrow side: that is what the ring around it and the smallest tool go by
    assert [pads[n][8] for n in ("S1", "S2", "1", "2")] == [0.6, 0.6, 0, 0.9]
    assert pads["S1"][13] == [0.6, 1.7]
    assert pads["S2"][13] == [1.7, 0.6]


def test_boards_in_one_file_cut_outs_and_arcs(tmp_path: Path):
    pcb = _board(
        tmp_path,
        """(gr_rect (start 0 0) (end 20 10) (layer "Edge.Cuts"))
  (gr_circle (center 5 5) (end 7 5) (layer "Edge.Cuts"))
  (gr_arc (start 30 0) (mid 35 5) (end 30 10) (layer "Edge.Cuts"))
  (gr_line (start 30 10) (end 30 0) (layer "Edge.Cuts"))
  (footprint "Slot" (layer "F.Cu") (at 15 5 90) (property "Reference" "H1" (at 0 0))
    (fp_rect (start -2 -1) (end 2 1) (layer "Edge.Cuts"))
  )""",
    )
    # Two boards, the larger first, with its round hole and the slot that a footprint brings along
    assert [len(piece) for piece in pcb["pieces"]] == [3, 1]
    outer, *holes = pcb["pieces"][0]
    assert _area(outer) == pytest.approx(200, abs=0.1)
    assert sorted(_area(h) for h in holes) == pytest.approx([8, 12.57], abs=0.15)
    assert _area(pcb["pieces"][1][0]) == pytest.approx(39.27, abs=0.3)
    assert pcb["outline"] == outer
    # The half circle reaches further than its ends do
    assert pcb["bbox"] == pytest.approx([0, 0, 35, 10], abs=0.01)


def test_rounded_outline_and_angles_as_kicad_writes_them(tmp_path: Path):
    pcb = _board(
        tmp_path,
        """(gr_rect (start 30 20) (end 0 0) (radius 3) (layer "Edge.Cuts"))
  (footprint "D" (layer "F.Cu") (at 10 10 90) (property "Reference" "D1" (at 0 0))
    (fp_line (start -1 0) (end -1 1) (layer "F.SilkS"))
    (pad "1" smd rect (at 2 0) (size 1 0.4) (layers "F.Cu"))
    (pad "2" smd rect (at 4 0 90) (size 1 0.4) (layers "F.Cu"))
  )
  (footprint "D" (layer "B.Cu") (at 20 10) (property "Reference" "D2" (at 0 0))
    (fp_line (start -1 0) (end -1 -1) (layer "B.SilkS"))
  )
  (footprint "D" (layer "F.Cu") (at 25 10) (property "Reference" "D3" (at 0 0))
    (fp_line (start -1 0) (end -1 1) (layer "F.SilkS"))
  )""",
    )
    assert _area(pcb["outline"]) == pytest.approx(600 - (4 - 3.14159) * 9, abs=0.6)
    assert pcb["bbox"] == [0, 0, 30, 20]
    d1, d2, d3 = pcb["fps"]
    # A pad's angle is the one on the board, and KiCad leaves out 0
    assert [p[7] for p in d1["p"]] == [0, 90]
    # The part on the back has its drawing mirrored, so it gets one of its own
    assert pcb["tpls"][d1["t"]] == [["L", 0, -1, 0, -1, 1]]
    assert pcb["tpls"][d2["t"]] == [["L", 0, -1, 0, -1, -1]]
    assert d3["t"] == d1["t"] == "D"


def test_only_what_is_printed_counts_as_silkscreen(tmp_path: Path):
    def part(ref: str, place: str) -> str:
        return f"""(footprint "R" (layer "F.Cu") (at 10 10 90) (property "Reference" "{ref}" {place})
  (pad "1" smd rect (at 0 0 90) (size 1 1) (layers "F.Cu")))"""

    pcb = _board(
        tmp_path,
        """(gr_rect (start 0 0) (end 20 20) (layer "Edge.Cuts"))
  (gr_text "GND" (at 1.25 2.5 90) (layer "B.SilkS") (effects (font (size 0.8 0.8) (bold yes)) (justify left mirror)))"""
        + part("R1", '(at 2 0 270) (layer "F.SilkS") (effects (font (size 0.8 0.8)) (justify left bottom))')
        + part("R2", '(at 2 0 180) (unlocked yes) (layer "F.SilkS")')
        + part("R3", '(at 2 0 0) (layer "F.Fab")')
        + part("R4", '(at 2 0 0) (layer "F.SilkS") (hide yes)'),
    )
    # [side, text, x, y, angle, size, across, along, bold]
    assert pcb["texts"] == [[1, "GND", 1.25, 2.5, 90, 0.8, -1, 0, 1]]
    # [x, y, angle, not printed, size, ...]: KiCad keeps a part's texts upright unless they are unlocked
    refs = {fp["r"]: fp["ri"] for fp in pcb["fps"]}
    assert refs["R1"] == [10, 8, 90, 0, 0.8, -1, 1, 0]
    assert refs["R2"][:5] == [10, 8, 180, 0, 1.27]
    assert [refs[r][3] for r in ("R3", "R4")] == [1, 1]
    hidden = next(f for f in run_prefab_checks(pcb, None) if f["title"].startswith("Hidden silkscreen"))
    assert hidden["refs"] == ["R3", "R4"]


def test_contacts_are_flat_and_models_come_from_the_library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    lib = tmp_path / "3dmodels"
    (lib / "Package_X.3dshapes").mkdir(parents=True)
    corners = [(-1, -1, 0), (1, -1, 0), (1, 1, 0.75), (-1, 1, 0.75)]
    points = "".join(
        f"#{i} = CARTESIAN_POINT('',({x},{y},{z}));\n#{i + 20} = VERTEX_POINT('',#{i});\n"
        for i, (x, y, z) in enumerate(corners, start=10)
    )
    (lib / "Package_X.3dshapes" / "X.step").write_text(
        f"ISO-10303-21;\nDATA;\n#1 = ( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) );\n{points}ENDSEC;\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("KICAD10_3DMODEL_DIR", str(lib))
    pcb = _board(
        tmp_path,
        """(gr_rect (start 0 0) (end 20 10) (layer "Edge.Cuts"))
  (footprint "Connector:Contacts_1x02" (layer "F.Cu") (at 5 5) (property "Reference" "J1" (at 0 0))
    (attr exclude_from_pos_files exclude_from_bom)
    (pad "1" connect rect (at 0 0) (size 0.3 2) (layers "F.Cu" "F.Mask"))
    (pad "2" connect rect (at 0.5 0) (size 0.3 2) (layers "F.Cu" "F.Mask"))
  )
  (footprint "Package_X:X" (layer "F.Cu") (at 12 5) (property "Reference" "U1" (at 0 0)) (attr smd)
    (pad "1" smd rect (at -0.5 0) (size 0.6 1.6) (layers "F.Cu"))
    (pad "2" smd rect (at 0.5 0) (size 0.6 1.6) (layers "F.Cu"))
    (model "${KICAD9_3DMODEL_DIR}/Package_X.3dshapes/X.step" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))
  )""",
    )
    shapes = {fp["r"]: fp["m3d"] for fp in pcb["fps"]}
    assert shapes["J1"]["kind"] == "none"
    assert shapes["U1"]["h"] == 0.75


def _sheet(title: str, body: str) -> str:
    return f'(kicad_sch (version 20250114) (title_block (title "{title}") (rev "${{REV}}"))\n{body}\n)'


def _child_sheet(name: str, page: str) -> str:
    return f"""(sheet (at 10 10) (size 30 20)
  (property "Sheetname" "{name}" (at 0 0)) (property "Sheetfile" "{name}.kicad_sch" (at 0 0))
  (instances (project "p" (path "/1" (page "{page}")))))"""


def test_sheets_go_by_their_page_numbers(tmp_path: Path):
    root = tmp_path / "p.kicad_sch"
    root.write_text(_sheet("Cover", _child_sheet("late", "3") + _child_sheet("early", "2")), encoding="utf-8")
    note = '(text "[${#}/${##}] ${TITLE}, ${REVISION}" (at 5 6 90) (effects (font (face "Arial") (size 2 2) (bold yes) ' \
           "(color 255 0 16 1)) (justify left bottom)))"
    for name in ("late", "early"):
        (tmp_path / f"{name}.kicad_sch").write_text(_sheet(name, note), encoding="utf-8")

    sheets = parse_schematic_hierarchy(root, {"REV": "2.1"})["sheets"]
    assert [(s["id"], s["name"]) for s in sheets] == [(1, "Cover"), (2, "early"), (3, "late")]
    assert sheets[2]["texts"] == [["[3/3] late, 2.1", 5, 6, 90, [2, -1, 1, 1, "#ff0010", "Arial"]]]
    assert sheets[2]["rev"] == "2.1"

    # Page numbers that aren't plain numbers, or that two sheets share, leave the order of the file
    for pages in (("B", "A"), ("2", "2"), ("", "")):
        root.write_text(_sheet("Cover", _child_sheet("late", pages[0]) + _child_sheet("early", pages[1])), encoding="utf-8")
        sheets = parse_schematic_hierarchy(root)["sheets"]
        assert [(s["id"], s["name"]) for s in sheets] == [(1, "Cover"), (2, "late"), (3, "early")]


def test_text_boxes_keep_their_border_and_margins(tmp_path: Path):
    root = tmp_path / "p.kicad_sch"
    root.write_text(
        _sheet(
            "Cover",
            """(text_box "Keep this" (at 1 2 0) (size 30 10) (margins 1 2 3 4)
  (stroke (width 0.5) (type solid) (color 0 0 255 1)) (effects (font (size 2 2)) (justify left top)))
(text_box "Title" (at 1 2 0) (size 30 10) (stroke (width -0.0001) (type default)) (effects (font (size 6 6) bold)))""",
        ),
        encoding="utf-8",
    )
    note, title = parse_schematic_hierarchy(root)["sheets"][0]["tboxes"]
    assert note == ["Keep this", 1, 2, 30, 10, [2, -1, -1, 0, "", ""], [0.5, "#0000ff"], [1, 2, 3, 4]]
    assert title[5:] == [[6, 0, 0, 1, "", ""], [-1, ""], [4.5] * 4]


DUAL = """(lib_symbols (symbol "Amp:Dual" (pin_names (offset 1.016)) (pin_numbers (hide yes))
  (symbol "Dual_0_1" (rectangle (start -5 5) (end 5 -5)))
  (symbol "Dual_1_1" (text "FIRST" (at 0 3 900) (effects (font (size 1.27 1.27))))
    (pin input line (at -7.62 0 0) (length 2.54) (name "A_IN") (number "3")))
  (symbol "Dual_2_1"
    (pin input line (at -7.62 0 0) (length 2.54) (name "B_IN") (number "5"))
    (pin power_in line (at -7.62 0 0) (length 2.54) (hide yes) (name "GND") (number "8")))))"""


def _placed(unit: int, x: int, at: str, value_at: str, justify: str, mirror: str = "") -> str:
    return f"""(symbol (lib_id "Amp:Dual") (at {x} {at}) {mirror} (unit {unit})
  (property "Reference" "U1" (at {x} 40 0)) (property "Value" "Dual" (at {value_at}) (effects (font (size 1.27 1.27)) {justify})))"""


def test_units_hidden_pins_and_the_side_of_a_name(tmp_path: Path):
    root = tmp_path / "p.kicad_sch"
    left = "(justify left)"
    root.write_text(
        _sheet(
            "Amps",
            DUAL
            + _placed(1, 50, "50 0", "56 50 0", left)
            + _placed(2, 90, "50 90", "96 50 90", left)
            + _placed(2, 130, "50 0", "136 50 0", left, "(mirror y)")
            + _placed(1, 170, "50 90", "176 50 0", left),
        ),
        encoding="utf-8",
    )
    sch = parse_schematic_hierarchy(root)
    first, turned, mirrored, standing = sch["sheets"][0]["syms"]
    # Each unit shows its own pins only, and KiCad's letter behind the reference
    assert [s["u"] for s in (first, turned)] == ["A", "B"]
    lib = sch["libs"][first["l"]]
    assert [p[4] for p in lib["p"]] == ["A_IN"]
    assert [g[0] for g in lib["g"]] == ["R", "T"]
    assert lib["g"][1][1:5] == ["FIRST", 0, 3, 90]
    # Hidden numbers stay blank, a hidden pin is marked, and both still connect
    second = sch["libs"][turned["l"]]["p"]
    assert [(p[4], p[5], p[6]) for p in second] == [("B_IN", "", 0), ("GND", "", 1)]
    assert len(turned["pins"]) == 2
    # [x, y, angle, [size, across, ...]]: KiCad turns a field with its symbol
    assert [s["vp"][2] for s in (first, turned, mirrored, standing)] == [0, 0, 0, 90]
    assert [s["vp"][3][1] for s in (first, turned, mirrored, standing)] == [-1, 1, 1, -1]


@pytest.mark.parametrize(
    ("net", "kind"),
    [
        ("GND", "ground"), ("AGND", "ground"), ("VSSA", "ground"),
        ("+3V3", "power"), ("VBUS", "power"), ("/Power/VIN", "power"), ("+5V_USB", "power"), ("VDDIO", "power"),
        ("LED_A1", "power_path"), ("SW1", "power_path"), ("MOTOR_U", "power_path"),
        ("PWR_EN", "signal"), ("VBAT_SENSE", "signal"), ("FB_3V3", "signal"), ("SWCLK", "signal"),
        ("UART_SOUT", "signal"), ("DDR_A0", "signal"), ("ADDR3", "signal"),
        ("unconnected-(U1-NC-Pad3)", "nc"),
    ],
)
def test_nets_are_sorted_by_whole_words(net: str, kind: str):
    assert _classify_net(net) == kind


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")
def test_the_3d_view_fills_boards_with_cut_outs(tmp_path: Path):
    """The page's own functions: the triangles of a board with holes in it add up to its area."""
    script = tmp_path / "fill.js"
    script.write_text(
        """
const src = require('fs').readFileSync(process.argv[2], 'utf8');
const names = ['ringArea', 'bridgeCutouts', 'triangulatePoly2D'];
const code = names.map(n => { const i = src.indexOf(`function ${n}(`); return src.slice(i, src.indexOf('\\n}\\n', i) + 3); }).join('\\n');
const f = new Function(code + `; return { ${names} };`)();
const round = (x, y, r, k) => Array.from({ length: k }, (_, i) => [x + r * Math.cos(-2 * Math.PI * i / k), y + r * Math.sin(-2 * Math.PI * i / k)]);
const boards = [
  [[[0, 0], [30, 0], [30, 20], [18, 20], [18, 15], [12, 15], [12, 20], [0, 20]]],
  [[[0, 0], [30, 0], [30, 20], [0, 20]], round(5, 5, 2, 24), round(15, 10, 4, 32), round(25, 15, 1.5, 24)],
  [round(0, 0, 20, 48).reverse(), round(0, 0, 8, 32), round(12, 0, 2, 16), round(-12, 0, 2, 16)],
];
console.log(JSON.stringify(boards.map(rings => {
  const [outer, ...holes] = rings.map(r => Math.abs(f.ringArea(r)));
  const filled = f.triangulatePoly2D(f.bridgeCutouts(rings)).reduce((s, t) => s + Math.abs(f.ringArea(t)), 0);
  return [filled, outer - holes.reduce((a, b) => a + b, 0)];
})));
""",
        encoding="utf-8",
    )
    done = subprocess.run(["node", str(script), str(VIEWER)], capture_output=True, text=True, check=True, timeout=60)
    for filled, wanted in json.loads(done.stdout):
        assert filled == pytest.approx(wanted, rel=1e-6)
