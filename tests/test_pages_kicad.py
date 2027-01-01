"""The page of every small demo project of KiCad, made as a person makes it: with KiCad's own drawings, without a word of
complaint, and without a trace in the project."""
import csv
import hashlib
import json
import shutil
from pathlib import Path

import pytest

from conftest import MAJOR, demo_boards, kicad, needs_kicad, read_page
from kicad_review import cli, project, review
from kicad_review import kicad as runner

pytestmark = needs_kicad


def files(folder):
    return {f.relative_to(folder).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest() for f in folder.rglob("*")
            if f.is_file()}


@pytest.mark.parametrize("name", demo_boards())
def test_a_demo_project(name, demo, tmp_path, capsys):
    project = demo(Path(name).parent)
    before, board, file = files(project), project / f"{Path(name).name}.kicad_pcb", tmp_path / "page.html"
    assert cli.main(["build", str(board), "-o", str(file), "--json"]) == 0
    out, err = capsys.readouterr()
    assert json.loads(out)["drawn_by"] == "kicad", err
    assert files(project) == before, "the project was changed"
    text = file.read_text(encoding="utf-8")
    data = read_page(text)
    assert not [p for p in data["pictures"] if p.get("simple")] and str(tmp_path) not in text + json.dumps(data)

    # what is clicked on a sheet, on the board and in the parts list tells the same
    pins = {(i, pin[0]): pin[2] for i, part in enumerate(data["parts"]) for pin in part["pins"]}
    assert all(pins[y[0], pin[0]] == pin[1] for s in data["sheets"] for y in s["syms"] if y[0] >= 0 for pin in y[6])
    whole = json.dumps(data["nets"])
    assert '"/' in whole or '"GND"' in whole or not data["sheets"]

    assert cli.main(["inspect", str(board), "--json"]) == 0
    told = json.loads(capsys.readouterr().out)
    assert len(told["parts"]) == len(data["parts"]) and str(tmp_path) not in json.dumps(told)


@pytest.mark.skipif(MAJOR < 10, reason="KiCad 9 knows no design variants")
def test_the_parts_of_a_design_variant_are_those_of_kicads_own_parts_list(tiny, tmp_path, capsys):
    sheet = tiny / "light.kicad_sch"
    text = sheet.read_text(encoding="utf-8")
    for ref, change in (("R1", '(field (name "Value") (value "4k7")) (field (name "MPN") (value "CHEAP-R"))'),
                        ("D1", "(dnp yes)")):
        text = text.replace(f'(reference "{ref}") (unit 1)',
                            f'(reference "{ref}") (unit 1) (variant (name "Cheap") {change})')
    sheet.write_text(text, encoding="utf-8")
    board = tiny / "tiny.kicad_pcb"                     # it still has the part number of what was there before
    text = board.read_text(encoding="utf-8")
    at = text.index("(property", text.index('"Reference" "D1"'))
    board.write_text(f'{text[:at]}(property "MPN" "OLD" (at 0 0 0) (layer "F.Fab") (hide yes)){text[at:]}', encoding="utf-8")
    seen = []
    for variant in [], ["--variant", "Cheap"]:
        kicad("sch", "export", "bom", *variant, "--fields", "Reference,Value,MPN,DNP", "--labels", "ref,value,mpn,dnp", "-o",
              tmp_path / "parts.csv", tiny / "tiny.kicad_sch")
        with open(tmp_path / "parts.csv", encoding="utf-8", newline="") as f:
            theirs = {row["ref"]: (row["value"], not row["dnp"], row["mpn"]) for row in csv.DictReader(f)}
        assert cli.main(["inspect", str(tiny), "--json", *variant]) == 0
        parts = json.loads(capsys.readouterr().out)["parts"]
        assert {p["ref"]: (p["value"], p["fitted"], p["fields"].get("MPN", "")) for p in parts} == theirs
        seen.append(theirs)
    assert seen[0] != seen[1]


@pytest.mark.skipif(MAJOR < 10, reason="the library of KiCad 9 has VRML models")
def test_a_board_that_names_the_vrml_models_of_an_older_library(tiny, demos, tmp_path, monkeypatch):
    model = next(demos.rglob("Crystal_SMD_4P_2520.step"))
    for folder, name in ((tmp_path / "library" / "Test.3dshapes", "Part.step"), (tiny / "own", "part.step")):
        folder.mkdir(parents=True)
        shutil.copy(model, folder / name)
    monkeypatch.setenv(f"KICAD{MAJOR}_3DMODEL_DIR", str(tmp_path / "library"))
    board = tiny / "tiny.kicad_pcb"
    text = board.read_text(encoding="utf-8")
    for ref, name in ("R1", "${KICAD8_3DMODEL_DIR}/Test.3dshapes/Part.wrl"), ("D1", "${KIPRJMOD}/own/part.step"):
        end = text.index("\n\t)", text.index(f'"Reference" "{ref}"'))
        text = (f'{text[:end]}\n\t\t(model "{name}" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))'
                f'{text[end:]}')
    board.write_text(text, encoding="utf-8")
    r = review.make(project.find(tiny), runner.find(), check=False, draw=True)
    assert not r.project.warnings and {r.board.footprints[p[0]].ref for p in r.pictures["solid"]["parts"]} == {"R1", "D1"}
