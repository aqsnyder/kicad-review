"""The 3D models of a board as KiCad exports them: each stands on its own side, whatever the board is made of."""
import shutil

import pytest
from conftest import needs_kicad

from kicad_review import kicad, pcb, solid

pytestmark = needs_kicad


def stack(copper, mask, core, back=None):
    """The build-up of a two-layer board, as KiCad writes it."""
    rows = [("F.Mask", "Top Solder Mask", mask), ("F.Cu", "copper", copper), ("dielectric 1", "core", core),
            ("B.Cu", "copper", back or copper), ("B.Mask", "Bottom Solder Mask", mask)]
    return "(stackup" + "".join(f'(layer "{name}" (type "{kind}") (thickness {v}))' for name, kind, v in rows if v) + ")"


def part(ref, side, x, lift):
    return f'''(footprint "one" (layer "{side}") (at {x} 60) (property "Reference" "{ref}" (at 0 0) (layer "{side}"))
        (pad "1" smd rect (at 0 0) (size 1 1) (layers "{side}")) (model "${{KIPRJMOD}}/part.step"
        (offset (xyz 0 0 {lift})) (scale (xyz 1 1 1)) (rotate (xyz 0 0 90))))'''


@pytest.mark.parametrize("built", ["", stack(.07, .01, 1.44), stack(.035, .02, .69), stack(.035, 0, 1.53),
                                   stack(.105, .01, 1.44, .035)],
                         ids=["not said", "thick copper", "thin", "no mask", "uneven"])
def test_a_model_stands_on_its_side_of_the_board(built, demos, tmp_path):
    shutil.copy(next(demos.rglob("Crystal_SMD_4P_2520.step")), tmp_path / "part.step")
    board = tmp_path / "x.kicad_pcb"
    board.with_suffix(".kicad_pro").write_text('{"meta": {"filename": "x.kicad_pro", "version": 1}}', encoding="utf-8")
    lifted = {"F1": 0, "F2": 5, "B1": 0, "B2": 5}
    parts = [part(ref, f"{ref[0]}.Cu", 60 + 20 * i, lift) for i, (ref, lift) in enumerate(lifted.items())]
    board.write_text(f'''(kicad_pcb (version 20241229) (generator "pcbnew") (general (thickness 1.6))
        (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (1 "F.Mask" user) (3 "B.Mask" user) (25 "Edge.Cuts" user))
        (setup {built} (pad_to_mask_clearance 0)) (net 0 "") {" ".join(parts)}
        (gr_rect (start 40 40) (end 140 80) (stroke (width 0.1) (type default)) (fill no) (layer "Edge.Cuts")))''',
                     encoding="utf-8")
    b = pcb.read(board)
    shape = solid.read(kicad.find().glb(board, tmp_path / "x.glb").read_bytes(), b)
    heights = {b.footprints[fp].ref: put[11] for fp, _, put in shape["parts"]}
    assert heights == pytest.approx({"F1": 0, "F2": 5, "B1": -b.thickness, "B2": -b.thickness - 5}, abs=1e-4)
