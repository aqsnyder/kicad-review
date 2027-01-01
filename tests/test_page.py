"""The page as a file: what goes into it, what must never be in it, and where it may be written."""
import base64
import datetime
import hashlib
import json
import re

import pytest
from conftest import read_page
from sample import EVIL, changes, pictures, review
from test_gate import RAIL, uuid, violation, write

from kicad_review import model as m
from kicad_review import page, pagedata, project
from kicad_review.errors import ReviewError
from kicad_review.review import make as make_review


@pytest.fixture(scope="module")
def data():
    return pagedata.make(review(), pictures(), "v1.0", changes())


@pytest.fixture(scope="module")
def html(data):
    return page.html(data)


def test_the_page_gives_back_what_was_put_in(data, html):
    assert read_page(html) == json.loads(json.dumps(data))


def test_dates_of_a_notes_file_come_as_texts():
    r = review()
    r.findings[0].decision = {"decision": "accept", "reason": "Seen", "by": "Ada", "date": datetime.date(2026, 12, 31)}
    assert read_page(page.html(pagedata.make(r, pictures())))["findings"][0]["decision"]["date"] == "2026-12-31"


def test_text_of_the_project_never_becomes_part_of_the_page(html):
    outside = re.sub(r'<script type="[a-z/]+" id="(data|heavy)">.*?</script>', "", html, flags=re.S)
    assert "hacked" not in outside
    light = re.search(r'id="data">(.*?)</script>', html, re.S)[1]
    assert "hacked" in light and "<" not in light and "\u2028" not in light


def test_no_folder_of_the_computer_is_in_the_page(data, html):
    everything = json.dumps(data) + html
    assert "secret" not in everything and "customer" not in everything


def test_only_the_scripts_of_the_page_itself_may_run(html):
    policy = re.search(r'Content-Security-Policy" content="([^"]+)"', html)[1]
    scripts = re.findall(r"<script>(.*?)</script>", html, re.S)
    assert len(scripts) == 1
    digest = base64.b64encode(hashlib.sha256(scripts[0].encode()).digest()).decode()
    assert f"script-src 'sha256-{digest}'" in policy and "default-src 'none'" in policy
    assert "unsafe" not in policy and "http" not in policy


def test_the_scripts_build_the_page_without_html_texts():
    _, _, script = page._assets()
    for word in ("innerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function", "srcdoc", ".outerHTML ="):
        assert word not in script, word


def test_a_net_a_part_and_a_place_are_numbers(data):
    nets = [n[0] for n in data["nets"]]
    assert nets[0] == "" and data["nets"][nets.index("/CH1/OUT")][1] == "OUT"
    track = data["board"]["tracks"][0]
    assert track == [nets.index("/CH1/OUT"), 0, 250, 21000, 20000, 30000, 20000]
    pad = next(p for p in data["board"]["pads"] if p[0] == 2 and p[1] == "2")
    assert pad[:7] == [2, "2", nets.index("/CH1/OUT"), [0], "smd", 38000, 31000]
    assert data["sheets"][1]["syms"][0][0] == 2 and data["parts"][2]["syms"] == [[1, 0]]
    assert data["sheets"][0]["power"][0][:2] == [nets.index("+3V3"), "+3V3"]


def test_what_is_on_a_bus_has_the_numbers_of_its_nets():
    r, some = review(), ["/CH1/OUT", "+3V3"]
    root = r.schematic.sheets[0]
    root.wires.append(m.Wire(0, 0, 9, 0, "~{D}[0..1]", True, nets=some))
    root.labels += [m.Label("local", "D[0..1]", 0, 0, nets=some),
                    m.Label("class", "", 0, 0, nets=["+3V3"]),              # a flag for a class of parts
                    m.Label("class", "HV", 0, 0, nets=["+3V3", "unconnected-(U1-NC-Pad4)"])]
    root.boxes[0].pins.append(m.Label("pin", "D[0..1]", 0, 0, nets=some))
    data = pagedata.make(r, pictures())
    out, power = ([n[0] for n in data["nets"]].index(net) for net in some)
    sheet = data["sheets"][0]
    assert [x[-1] for x in sheet["wires"]] == [0, 0, ["bus", []], ["bus ~D[0..1]", [out, power]]]
    assert [x[-1] for x in sheet["labels"]] == [0, ["bus D[0..1]", [out, power]], ["net class flag HV", [power]]]
    assert [x[-1] for x in sheet["boxes"][0][6]] == [0, ["bus D[0..1]", [out, power]]]


def test_a_bare_hole_is_no_pad_to_click_and_a_hole_to_see(data):
    assert [14000, 14000, 3200, 3200, 0, 0] in data["board"]["holes"]
    assert next(p for p in data["board"]["pads"] if p[0] == 3)[7] == []


def test_a_finding_keeps_its_places_its_decision_and_its_note(data):
    by = {f["id"]: f for f in data["findings"]}
    assert by["DRC-clearance-11111111"]["places"] == [[19500, 20000, 0, -1], [21000, 20000, 0, -1]]
    assert by["ERC-pin_not_connected-33333333"]["places"] == [[110000, 64000, -1, 1]]
    assert by["DRC-silk_overlap-44444444"]["decision"]["by"] == "Ada"
    assert by["N-00000001"]["note"]["title"].endswith(EVIL)


def test_every_finding_comes_from_one_line_of_what_was_checked(tiny):
    """So the page can show in red which checks have found something that blocks."""
    (tiny / "tiny.kicad_pro").unlink()                                  # a finding of kicad-review's own
    (tiny / "tiny.physics.toml").write_text(RAIL, encoding="utf-8")     # one of a study: it was never run
    resistor = (uuid(tiny, '"Tiny:R_0603"'), "Footprint R1")
    write(tiny, drc=[violation("clearance", "error", "Clearance violation", resistor)],
          differences=[violation("missing_footprint", "warning", "Missing footprint R9 (10k)")],
          erc=[violation("pin_not_connected", "error", "Pin not connected",
                         (uuid(tiny, 'lib_id "Tiny:Conn"', "tiny.kicad_sch"), "Symbol J1"))])
    made = pagedata.make(make_review(project.find(tiny), drc=tiny / "drc.json", erc=tiny / "erc.json"))
    lines = [key for *_, key in made["checked"]]
    for f in made["findings"]:
        assert lines.count([f["source"], *(f["study"] or [])]) == 1, f["id"]
    assert {f["source"] for f in made["findings"]} == {"drc", "parity", "erc", "check", "study"}


# ---------------------------------------------------------------- writing it
def test_the_page_never_takes_the_place_of_another_file(data, tmp_path):
    other = tmp_path / "report.html"
    other.write_text("<html><title>Minutes of our KiCad Review, 12 March</title></html>", encoding="utf-8")
    for path in (other, tmp_path, tmp_path / "board.kicad_pcb", tmp_path / "BOARD.KICAD_PCB"):
        with pytest.raises(ReviewError):
            page.write(data, path)
    assert other.read_text(encoding="utf-8") == "<html><title>Minutes of our KiCad Review, 12 March</title></html>"
    assert [f.name for f in tmp_path.iterdir()] == ["report.html"]


def test_the_page_takes_the_place_of_an_older_page_also_of_0_1_0(data, tmp_path):
    new, old = tmp_path / "new.html", tmp_path / "old.html"
    old.write_text("<!DOCTYPE html>\n<html><head><title>Motor Rev B — KiCad Review</title></head>" + 25_000 * " "
                   + "<script>\nconst REVIEW_DATA = {};\n</script></html>", encoding="utf-8")
    for path in (new, new, old):
        assert page.write(data, path).read_text(encoding="utf-8").startswith("<!DOCTYPE html>")


def saved(data, path, change):
    """The page as savePage() in 75-notes.js saves it, after change(what somebody has written in it)."""
    data = json.loads(json.dumps(data))
    now = {"note N-00000001": dict(data["findings"][0]["note"]), "decision DRC-silk_overlap-44444444": {
        **data["notes"]["decisions"][0], "said": "Silkscreen of R2 lies on copper"}}
    del now["decision DRC-silk_overlap-44444444"]["findings"]
    change(now)
    data["notes"] |= {"now": [["check need", ["drc"]], *now.items()], "copied": "2026-12-31T10:00:00Z"}
    path.write_text(page.html(data), encoding="utf-8")


@pytest.mark.parametrize("change, said", [
    (lambda now: now["note N-00000001"].update(x=20, side="front", suggestion=""), ""),                 # all as it was
    (lambda now: now["note N-00000001"].update(status="fixed"), "1 note in"),
    (lambda now: now.update({"note N-2": {"title": "Two"}, "note N-3": {"title": "Three"}}), "2 notes in"),
    (lambda now: now.clear(), "1 note and 1 sign-off in")])
def test_a_page_that_comes_back_with_notes_is_not_lost(data, tmp_path, change, said):
    saved(data, tmp_path / "tiny_review.html", change)
    before = (tmp_path / "tiny_review.html").read_bytes()
    if said:
        with pytest.raises(ReviewError, match=f"changed {said} tiny_review.html, and sample.review.toml does not have that"):
            page.write(data, tmp_path / "tiny_review.html")
    else:
        page.write(data, tmp_path / "tiny_review.html")
    assert ((tmp_path / "tiny_review.html").read_bytes() == before) == bool(said)


def test_a_page_whose_notes_were_taken_over_is_written_anew(data, tmp_path):
    """Also if somebody has changed them since."""
    saved(data, tmp_path / "tiny_review.html", lambda now: now["note N-00000001"].update(text="Two words"))
    data = {**data, "findings": json.loads(json.dumps(data["findings"]))}
    data["findings"][0]["note"] |= {"text": "Two words, and more", "status": "fixed"}
    assert page.write(data, tmp_path / "tiny_review.html")


@pytest.mark.parametrize("seen", [5, [1], None, [["x"]]])
def test_an_odd_page_in_the_place_of_the_new_one_is_written_over(data, tmp_path, seen):
    old = {**data, "notes": {**data["notes"], "now": [], "seen": seen}}
    (tmp_path / "tiny_review.html").write_text(page.html(old), encoding="utf-8")
    assert page.write(data, tmp_path / "tiny_review.html")


def test_codes_for_a_terminal_and_halves_of_letters_are_not_in_the_page(data):
    """They can turn the tool's own words round, and one half of a letter cannot be written at all."""
    read = read_page(page.html({**data, "name": "a\x1b\x7f\u202e\ud800b \\u001b", "sheets": ["\b\ud800\t<"]}))
    assert read["name"] == "a\ufffd\ufffd\ufffd\ufffdb \\u001b" and read["sheets"] == ["\ufffd\ufffd\t<"]


def test_a_place_that_cannot_be_written_is_said_in_one_line(data, tmp_path):
    (tmp_path / "file").write_text("x", encoding="utf-8")
    with pytest.raises(ReviewError) as e:
        page.write(data, tmp_path / "file" / "page.html")
    assert "\n" not in str(e.value)


def test_a_review_without_a_board_or_without_a_schematic_makes_a_page():
    assert '"board": null' in json.dumps(pagedata.make(review(board=None, studies=[], findings=[], parts=[])))
    assert pagedata.make(review(schematic=None, studies=[], findings=[], parts=[]))["sheets"] == []


def test_two_projects_with_one_name_keep_their_notes_apart(data):
    other = review()
    other.schematic.sheets[0].ids = "/another root"
    assert pagedata.make(review(), pictures())["key"] == data["key"] != pagedata.make(other, pictures())["key"]


DOT = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP4z8DwHwAFAAH/VscvDQAAAABJRU5ErkJggg==")


@pytest.mark.parametrize("pillow", [True, False])
def test_the_picture_of_a_study_is_in_the_page(tmp_path, monkeypatch, pillow):
    if not pillow:
        monkeypatch.setattr(pagedata, "Image", None)
    (tmp_path / "map.png").write_bytes(DOT)
    (tmp_path / "other.png").write_bytes(b"no picture")
    said = []
    assert pagedata.image(tmp_path / "map.png", said).startswith(("data:image/png;base64,", "data:image/webp;base64,"))
    assert [pagedata.image(tmp_path / name, said) for name in ("other.png", "gone.png")] == ["", ""]
    assert said[0] == "The picture other.png is left out: it is not a PNG file." and "gone.png" in said[1]
    if pagedata.Image:
        (tmp_path / "cut.png").write_bytes(DOT[:40])
        assert pagedata.image(tmp_path / "cut.png", said) == ""
        assert said[2] == "The picture cut.png is left out: it is damaged."
