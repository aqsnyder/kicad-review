"""Unit and end-to-end tests for kicad-review."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_review.cli import main
from kicad_review.render import build_review_bundle, render_html
from kicad_review.sexpr import dp_simplify, parse_sexpr, xform_pcb, xform_sch


def _make_sample_project(tmp_path: Path) -> Path:
    proj = tmp_path / "demo_board"
    proj.mkdir()

    (proj / "demo_board.kicad_pro").write_text(
        json.dumps({"text_variables": {"REVISION": "2.0.0", "RELEASE_DATE": "2026-12-28"}}),
        encoding="utf-8",
    )

    # Root schematic referencing one sub-sheet
    (proj / "demo_board.kicad_sch").write_text(
        """(kicad_sch (version 20250114) (generator "eeschema")
  (title_block (title "Cover") (rev "${REVISION}") (date "${RELEASE_DATE}"))
  (text_box "DESIGN NOTE: Example text for informational design notes." (at 10 10 0) (size 40 20))
  (sheet (at 20 40) (size 30 20)
    (property "Sheetname" "Power" (at 20 39 0))
    (property "Sheetfile" "power.kicad_sch" (at 20 62 0))
  )
)
""",
        encoding="utf-8",
    )

    (proj / "power.kicad_sch").write_text(
        """(kicad_sch (version 20250114) (generator "eeschema")
  (title_block (title "Power Stage") (rev "${REVISION}") (date "${RELEASE_DATE}"))
  (lib_symbols
    (symbol "Device:R"
      (symbol "R_0_1" (rectangle (start -1 2.5) (end 1 -2.5) (fill (type none))))
      (symbol "R_1_1"
        (pin passive line (at 0 3.81 270) (length 1.27) (name "~") (number "1"))
        (pin passive line (at 0 -3.81 90) (length 1.27) (name "~") (number "2"))
      )
    )
    (symbol "power:GND"
      (symbol "GND_0_1" (polyline (pts (xy 0 0) (xy 0 -1.27) (xy 1.27 -1.27) (xy 0 -2.54) (xy -1.27 -1.27) (xy 0 -1.27)) (fill (type none))))
    )
  )
  (wire (pts (xy 50 50) (xy 70 50)))
  (wire (pts (xy 70 50) (xy 70 56.19)))
  (wire (pts (xy 70 63.81) (xy 70 70)))
  (label "VIN" (at 50 50 0))
  (symbol (lib_id "Device:R") (at 70 60 0)
    (property "Reference" "R1" (at 73 59 0))
    (property "Value" "1k" (at 73 61 0))
    (property "Footprint" "Resistor_SMD:R_0603" (at 70 60 0) (effects (hide yes)))
    (property "MPN" "RC0603FR-071KL" (at 70 60 0) (effects (hide yes)))
    (property "Manufacturer" "YAGEO" (at 70 60 0) (effects (hide yes)))
  )
  (symbol (lib_id "power:GND") (at 70 70 0)
    (property "Reference" "#PWR01" (at 70 74 0) (effects (hide yes)))
    (property "Value" "GND" (at 70 73 0))
  )
)
""",
        encoding="utf-8",
    )

    (proj / "demo_board.kicad_pcb").write_text(
        """(kicad_pcb (version 20241229) (generator "pcbnew")
  (general (thickness 3.0))
  (title_block (title "Demo Board") (rev "${REVISION}") (date "${RELEASE_DATE}"))
  (layers
    (0 "F.Cu" signal)
    (1 "In1.Cu" power)
    (2 "B.Cu" signal)
  )
  (setup
    (stackup
      (layer "F.Mask" (type "Top Solder Mask") (color "Black") (thickness 0.02))
      (layer "F.Cu" (type "copper") (thickness 0.07))
      (layer "dielectric 1" (type "core") (material "Aluminum") (thickness 2.82))
      (layer "B.Cu" (type "copper") (thickness 0.07))
      (layer "B.Mask" (type "Bottom Solder Mask") (color "Black") (thickness 0.02))
      (copper_finish "ENIG")
    )
  )
  (net 0 "")
  (net 1 "/Power/VIN")
  (net 2 "GND")
  (gr_rect (start 100 50) (end 140 80) (layer "Edge.Cuts"))
  (gr_text "Rev ${REVISION}" (at 120 55 0) (layer "F.SilkS") (effects (font (size 1.2 1.2))))
  (segment (start 110 65) (end 120 65) (width 0.5) (layer "F.Cu") (net 1))
  (segment (start 120 65) (end 130 65) (width 0.5) (layer "B.Cu") (net 2))
  (via (at 120 65) (size 0.8) (drill 0.4) (layers "F.Cu" "B.Cu") (net 1))
  (footprint "Resistor_SMD:R_0603" (layer "F.Cu") (at 110 65 0)
    (property "Reference" "R1" (at 0 -1.5 0) (layer "F.SilkS") (hide yes))
    (property "Value" "1k" (at 0 1.5 0) (layer "F.Fab"))
    (pad "1" smd roundrect (at -0.8 0 0) (size 0.8 0.9) (layers "F.Cu" "F.Mask") (net 1 "/Power/VIN"))
    (pad "2" smd roundrect (at 0.8 0 0) (size 0.8 0.9) (layers "F.Cu" "F.Mask") (net 2 "GND"))
  )
  (footprint "MountingHole:MountingHole_2.2mm_M2_Pad" (layer "F.Cu") (at 104 54 0)
    (property "Reference" "H1" (at 0 -3 0) (layer "F.SilkS"))
    (property "Value" "MountingHole" (at 0 3 0) (layer "F.Fab"))
    (pad "1" thru_hole circle (at 0 0) (size 4.4 4.4) (drill 2.2) (layers "*.Cu" "*.Mask"))
  )
  (footprint "Connector:JST_XH" (layer "B.Cu") (at 130 65 0)
    (property "Reference" "J1" (at 0 -3 0) (layer "B.SilkS"))
    (property "Value" "S4B-XH" (at 0 3 0) (layer "B.Fab"))
    (pad "1" thru_hole rect (at 0 0) (size 1.4 1.4) (drill 0.9) (layers "*.Cu" "*.Mask") (net 1 "/Power/VIN"))
  )
)
""",
        encoding="utf-8",
    )

    # Add synthetic kicad-spice & kicad-physics study records
    spice_dir = proj / "demo_board.spice" / "startup"
    spice_dir.mkdir(parents=True)
    (spice_dir / "summary.json").write_text(
        json.dumps(
            {
                "schema": 1,
                "check": "spice",
                "circuit": "Power startup",
                "status": "ok",
                "passed": True,
                "simulator": "ngspice 42",
                "parts": ["R1", "J1"],
                "schematic": {"sha256": "stale-sha"},
            }
        ),
        encoding="utf-8",
    )

    phys_dir = proj / "demo_board.physics" / "rails"
    phys_dir.mkdir(parents=True)
    (phys_dir / "summary.json").write_text(
        json.dumps(
            {
                "schema": 1,
                "check": "rails",
                "status": "ok",
                "board": {"sha256": "stale-sha"},
                "rails": [
                    {
                        "name": "VIN: J1 to R1",
                        "net": "/Power/VIN",
                        "current_A": 1.2,
                        "drop_mV": 4.5,
                        "R_mOhm": 3.75,
                        "max_drop_mV": 10.0,
                        "status": "ok",
                        "sources": ["J1:1"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    # Add custom review.toml note
    (proj / "demo_board.review.toml").write_text(
        """[[finding]]
title = "Check R1 thermal pad"
severity = "med"
tag = "Thermal"
summary = "Verify dissipation on R1."
action = "Confirm 0603 rating."
refs = ["R1"]
x = 110.0
y = 65.0
side = "top"
""",
        encoding="utf-8",
    )

    return proj


def test_sexpr_and_transforms():
    tree = parse_sexpr('(foo "bar \\"baz\\"" (child 1 2.5))')
    assert tree[0] == "foo"
    assert tree[1] == 'bar "baz"'
    assert tree[2] == ["child", "1", "2.5"]
    x, y = xform_pcb(10, 20, 90, 1, 0)
    assert pytest.approx((x, y), abs=1e-6) == (10, 19)
    sx, sy = xform_sch(100, 100, 0, "", 2, 3)
    assert pytest.approx((sx, sy), abs=1e-6) == (102, 97)
    pts = dp_simplify([(0, 0), (1, 0.01), (2, 0), (2, 2), (0, 2)], eps=0.05)
    assert len(pts) == 4


def test_full_bundle_checks_and_html_render(tmp_path: Path):
    proj = _make_sample_project(tmp_path)
    project, payload = build_review_bundle(proj)
    assert project.name == "demo_board"
    assert payload["pcb"]["stackup"]["is_metal_core"] is True
    assert len(payload["pcb"]["layers"]) == 3
    assert len(payload["sch"]["sheets"]) == 2
    assert payload["sch"]["default_sheet"] == 2  # Power sheet has wires & parts
    assert payload["spice"]["present"] is True
    assert payload["physics"]["present"] is True
    assert any(ch["id"] == "power" for ch in payload["flow"]["channels"])

    titles = [f["title"] for f in payload["findings"]]
    assert any("Check R1 thermal pad" in t for t in titles)
    assert any("H1 plated through metal core" in t for t in titles)
    assert any("Hidden silkscreen refdes: R1" in t for t in titles)
    assert any("Through-hole connector J1 on 3.0 mm board" in t for t in titles)
    assert any("Template placeholder notes" in t for t in titles)

    html = render_html(payload)
    assert "<!DOCTYPE html>" in html
    assert "demo_board" in html
    assert "Power startup" in html
    # Zero external CDN URLs
    assert "gstatic.com" not in html
    assert "unpkg.com" not in html


def test_cli_commands(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    proj = _make_sample_project(tmp_path)
    out_html = tmp_path / "out.html"

    rc = main(["build", str(proj), "-o", str(out_html), "--json"])
    assert rc == 0
    assert out_html.is_file()
    out = json.loads(capsys.readouterr().out)
    assert out["meta"]["name"] == "demo_board"
    assert out["counts"]["sheets"] == 2

    rc = main(["inspect", str(proj), "--json"])
    assert rc == 0
    insp = json.loads(capsys.readouterr().out)
    assert "VIN" in insp["nets"]

    # High-severity findings exist (H1 plated on metal core, J1 on 3mm board) -> exits 1
    rc = main(["check", str(proj), "--json"])
    assert rc == 1
    chk = json.loads(capsys.readouterr().out)
    assert len(chk) >= 4

    rc = main(["guide"])
    assert rc == 0
    assert "kicad-review" in capsys.readouterr().out


def test_spice_multisheet_freshness_flow_layers_and_3d_bounds(tmp_path: Path):
    from kicad_review.project import schematic_hierarchy_sha256

    proj = _make_sample_project(tmp_path)
    # Write a fresh multi-sheet hash matching kicad-spice's format
    h = schematic_hierarchy_sha256(proj / "demo_board.kicad_sch")
    summ_path = proj / "demo_board.spice" / "startup" / "summary.json"
    summ = json.loads(summ_path.read_text(encoding="utf-8"))
    summ["schematic"] = {
        "file": "demo_board.kicad_sch",
        "sha256": h,
        "files": ["demo_board.kicad_sch", "power.kicad_sch"],
    }
    summ_path.write_text(json.dumps(summ), encoding="utf-8")

    _, payload = build_review_bundle(proj, embed_images=False)
    assert payload["spice"]["circuits"][0]["fresh"] is True
    assert not any("Stale SPICE" in f["title"] for f in payload["findings"])

    # Flow PCB segments must carry their copper layer ID as 5th element
    for ch in payload["flow"]["channels"]:
        for seg in ch["pcb_segs"]:
            assert len(seg) == 5
            assert isinstance(seg[4], int)

    # R1 has two pads at x=-0.8 and x=+0.8 with no Fab lines -> m3d width must span both pads (> 2.0 mm)
    r1 = next(fp for fp in payload["pcb"]["fps"] if fp["r"] == "R1")
    assert r1["m3d"]["w"] >= 2.2

    html = render_html(payload)
    assert "compCombo" in html
    assert "btnSchFull" in html
    assert "rotate3dTrackball" in html
    assert "gstatic.com" not in html
