"""The page in a real browser: every click, drag, note and file that a reviewer relies on.

They need Playwright and a Chromium (`pip install playwright`, `playwright install chromium`, or the setting
KICAD_REVIEW_CHROMIUM with the path of a Chromium). Without them they are skipped, unless KICAD_REVIEW_REQUIRE_BROWSER=1
is set, as on GitHub."""
import csv
import io
import json
import os
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from sample import EVIL, changes, pictures, review

from kicad_review import diff, notes, page, pagedata, tell
from kicad_review import model as m

REQUIRED = os.environ.get("KICAD_REVIEW_REQUIRE_BROWSER")
try:
    from playwright.sync_api import sync_playwright
except ImportError:
    if REQUIRED:
        raise
    pytest.skip("Playwright is not installed", allow_module_level=True)

HERE = "/opt/pw-browsers/chromium"
CHROMIUM = os.environ.get("KICAD_REVIEW_CHROMIUM") or (HERE if Path(HERE).exists() else None)
KIND = os.environ.get("KICAD_REVIEW_BROWSER") or "chromium"             # firefox and webkit are for test_browser_any.py
RUNNING = []


@pytest.fixture(scope="session")
def browser():
    """The same one for every test file that takes this fixture from here: Playwright runs only once at a time."""
    if RUNNING:
        yield RUNNING[0]
        return
    with sync_playwright() as p:
        try:
            b = getattr(p, KIND).launch(executable_path=CHROMIUM if KIND == "chromium" else None)
        except Exception as e:
            if REQUIRED:
                raise
            pytest.skip(f"no {KIND}: {str(e).splitlines()[0]}")
        RUNNING.append(b)
        yield b
        RUNNING.clear()
        b.close()


@pytest.fixture(scope="session")
def file(tmp_path_factory):
    return page.write(pagedata.make(review(), pictures(), "v1.0 " + EVIL, changes()),
                      tmp_path_factory.mktemp("page") / "sample_review.html")


@pytest.fixture
def show(browser):
    """show(file, hash, **options of the browser) opens a page and checks at the end that nothing went wrong in it."""
    contexts, wrong = [], []

    def one(file, hash="", context=None, **options):
        if context is None:
            # without the glide from place to place, so that no test measures while something still moves
            options = {"viewport": {"width": 1400, "height": 860}, "accept_downloads": True, "reduced_motion": "reduce",
                       **options}
            context = browser.new_context(**options)
            context.set_default_timeout(5000)
            contexts.append(context)
        p = context.new_page()
        p.on("pageerror", lambda e: wrong.append(f"error: {e.message} {e.stack}"))
        p.on("console", lambda m: wrong.append(f"console: {m.text}") if m.type == "error" else None)
        p.on("request", lambda r: wrong.append(f"request: {r.url}") if not r.url.startswith(("file:", "data:", "blob:"))
             else None)
        p.goto(Path(file).as_uri() + hash)
        p.evaluate("window.kicadReview.ready.then(() => 1)")
        return p

    yield one
    for context in contexts:
        for p in context.pages:
            assert not p.evaluate("window.hacked"), "a text of the project was run"
        context.close()
    assert not wrong, "\n".join(wrong)


def on(p, view, x, y):
    """The place on the screen of a place on the board or on the sheet (mm)."""
    box = p.locator(f"#{view} .view").bounding_box()
    px, py = p.evaluate(f"window.kicadReview.{view}.view.spot({x * 1000}, {y * 1000})")
    return box["x"] + px, box["y"] + py


def click(p, view, x, y):
    p.mouse.click(*on(p, view, x, y))


def selected(p):
    """What is selected, in words: ["net", "/CH1/OUT"], ["part", "U1"], ["pin", "U1.2"], ["finding", id] or None."""
    return p.evaluate("""() => { const k = window.kicadReview, s = k.selected, d = k.data;
        return !s ? null : s.kind === "net" ? ["net", d.nets[s.net][0]]
          : s.kind === "part" ? ["part", ...s.parts.map(i => d.parts[i].ref)]
          : s.kind === "pin" ? ["pin", d.parts[s.part].ref + "." + s.pin] : [s.kind, s.finding]; }""")


def choose(p, finding):
    p.evaluate("id => window.kicadReview.selectFinding(id)", finding)


def sheet(p):
    """The number of the sheet that is open."""
    return p.evaluate("window.kicadReview.sheets.now")


def seen(p, view="board"):
    """What is seen of a drawing: (how many pixels a millimetre takes, x and y in mm of what is in the middle)."""
    k, x, y = p.evaluate(f"(v => [v.k, ...v.place(v.width / 2, v.height / 2)])(window.kicadReview.{view}.view)")
    return k, x / 1000, y / 1000


def layers(p):
    """The layers of the board that are shown, by name."""
    return sorted(p.evaluate("""() => { const {board, data} = window.kicadReview;
        return [...board.shown].map(i => data.board.layers[i][0]); }"""))


def download(p, what, folder):
    with p.expect_download() as d:
        what()
    path = Path(folder) / d.value.suggested_filename
    d.value.save_as(path)
    return path


# ---------------------------------------------------------------- the drawings
def test_hostile_text_is_shown_as_it_is(show, file):
    p = show(file)
    assert EVIL.rstrip("\u2028") in p.locator(".finding").first.inner_text()
    for tab in ("Studies", "Parts", "3D", "Board", "Schematic", "Side by side"):
        p.click(f".tabs >> text={tab}")
    p.click("#verdict")
    for words in ("Keep in mind <img", "The board holds something <img", "A sheet holds something <img",
                  "A note names X9 <img", "sample.kicad_sch and 1 more file, sha256 "):
        assert words in p.inner_text("dialog")


@pytest.mark.parametrize("x, y, what", [
    (25, 20, ["net", "/CH1/OUT"]), (19, 25, ["net", "+3V3"]), (30, 20, ["net", "/CH1/OUT"]), (38, 31, ["pin", "U1.2"]),
    (40, 32.4, ["part", "U1"]), (14, 14, ["part", "H1"]), (65, 45, ["net", "GND"]), (31.4, 21.5, ["net", "/CH1/OUT"]),
    (57, 37, ["net", "GND"]), (5, 5, None)])
def test_a_click_on_the_board_finds_what_is_there(show, file, x, y, what):
    p = show(file)
    p.click("#board >> text=All")
    click(p, "board", x, y)
    assert selected(p) == what


@pytest.mark.parametrize("sheet, x, y, what", [
    (0, 50, 43, ["net", "+3V3"]), (0, 90, 54, ["net", "/CH1/OUT"]), (0, 50, 50, ["part", "R1"]),
    (0, 80, 46, ["pin", "R2.1"]), (0, 50, 38, ["net", "+3V3"]),
    (0, 105, 53, ["net", "/CH1/OUT"]), (0, 165, 90, None), (1, 75, 70, ["net", "/CH1/OUT"]),
    (1, 100, 70, ["part", "U1"]), (1, 90, 70, ["pin", "U1.2"])])
def test_a_click_on_a_sheet_finds_what_is_there(show, file, sheet, x, y, what):
    p = show(file)
    p.evaluate(f"window.kicadReview.sheets.open({sheet})")
    click(p, "sheets", x, y)
    assert selected(p) == what


def test_a_bus_and_what_is_on_it_light_all_nets_in_it(show, tmp_path):
    r, some, both = review(), ["/CH1/OUT", "+3V3"], ["OUT", "+3V3"]
    root = r.schematic.sheets[0]
    root.wires.append(m.Wire(200, 100, 240, 100, "D[0..1]", True, nets=some))
    root.labels += [m.Label("local", "E[0..1]", 200, 114, 0, (200, 110, 210, 114), nets=some),
                    m.Label("class", "HV", 200, 120, 0, (200, 120, 210, 124), nets=["+3V3"])]
    root.boxes[0].pins.append(m.Label("pin", "D[0..1]", 160, 60, 0, (150, 59, 160, 61), nets=some))
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "bus_review.html"))
    chips, lit = p.locator("#about .chip.net"), p.locator("#sheets .over .label")
    for place, words, names, n in [
            ((220, 100), "bus D[0..1], 2 nets", both, 6), ((205, 112), "bus E[0..1], 2 nets", both, 6),
            ((155, 60), "bus D[0..1], 2 nets", both, 6), ((205, 122), "net class flag HV, 1 net", ["+3V3"], 4)]:
        p.mouse.move(*on(p, "sheets", *place))
        assert p.inner_text("#sheets .readout") == words
        click(p, "sheets", *place)
        assert p.inner_text("#about h3") == words and chips.all_inner_texts() == names and lit.count() == n
        assert "M200000 100000" in p.get_attribute("#sheets .over .wire", "d") and "Back to" not in p.inner_text("#about")
        assert p.locator("#board .over .via").count() == len(names) - 1         # only OUT has one
    p.mouse.move(*on(p, "sheets", 165, 90))
    assert p.inner_text("#sheets .readout") == "bus, no net found"


def test_a_click_on_a_sheets_box_opens_the_sheet_and_the_arrow_leads_back(show, file):
    p = show(file)
    click(p, "sheets", 140, 65)
    assert p.evaluate("window.kicadReview.sheets.now") == 1
    p.click("#up")
    assert p.evaluate("window.kicadReview.sheets.now") == 0


def test_a_part_that_is_on_another_sheet_opens_that_sheet(show, file):
    p = show(file)
    click(p, "board", 40, 32.4)
    assert p.evaluate("window.kicadReview.sheets.now") == 1
    assert p.locator("#sheets .over .part").count() == 1 and p.locator("#board .over .body").count() == 1


def test_a_part_that_is_drawn_in_several_units_opens_the_sheet_with_the_pin(show, tmp_path):
    r = review()
    root, ch1 = r.schematic.sheets
    ch1.symbols[0].pins = ch1.symbols[0].pins[2:]                               # there are the pins 3 and 4 now
    root.symbols.append(m.Symbol("U1", 1, 2, "MCU", "MCU:X", 220, 120, (210, 110, 230, 130), uuid="sym-u1a", pins=[
        m.Pin("1", "VDD", "passive", 210, 114, "+3V3"), m.Pin("2", "PA0", "passive", 210, 120, "/CH1/OUT")]))
    r.parts[2].symbols = [(0, 3), (1, 0)]
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "units_review.html"))
    lit = p.locator("#sheets .over .pin.chosen")
    click(p, "board", 42, 31)
    assert (selected(p), sheet(p), lit.count()) == (["pin", "U1.3"], 1, 1)
    p.evaluate("window.kicadReview.select({kind: 'pin', part: 2, pin: '1'})")
    assert (selected(p), sheet(p), lit.count()) == (["pin", "U1.1"], 0, 1)
    choose(p, "ERC-pin_not_connected-33333333")                                 # it has its place on the other sheet
    assert sheet(p) == 1 and p.locator("#sheets .mark.active").count() == 1
    p.evaluate("window.kicadReview.selectPart(2)")                              # both show it: the open one stays
    assert sheet(p) == 1
    p.select_option("#sheet", "0")
    p.evaluate("window.kicadReview.selectPart(2)")
    assert sheet(p) == 0


def test_a_chosen_finding_is_brought_close_enough_to_see_it(show, file):
    p = show(file)
    whole, pane = seen(p), p.locator("#board .view").bounding_box()
    choose(p, "DRC-clearance-22222222")
    close = pane["width"] / 3 / 4                                               # with 2 mm round it a third of the pane
    assert seen(p) == pytest.approx((close, 38, 31))
    choose(p, "study-rails-VDD-drop")                                           # 2 mm beside it: nothing has to move
    assert seen(p) == pytest.approx((close, 38, 31))
    choose(p, "check-hole-H1")                                                  # out of sight
    assert seen(p) == pytest.approx((close, 14, 14))
    p.keyboard.press("0")
    assert seen(p) == whole
    choose(p, "ERC-pin_not_connected-33333333")
    pane = p.locator("#sheets .view").bounding_box()
    assert seen(p, "sheets") == pytest.approx((pane["width"] / 3 / 16, 110, 64))      # with 8 mm round it
    board = seen(p)
    p.evaluate("""window.kicadReview.select({kind: "place", back: "studies", title: "The net OUT on a sheet",
        places: [[100000, 54000, -1, 0]], nets: [3]})""")                       # nothing of it is on the board
    assert seen(p, "sheets")[1:] == (100, 54) and seen(p) == board
    p.click(".tabs >> text=Board")
    p.keyboard.press("0")
    p.evaluate("window.kicadReview.selectPart(0)")                              # a small part in a large pane
    assert seen(p) == (60, 20, 20)


def test_all_places_of_a_choice_come_into_sight(show, file):
    p = show(file, "#tab=board&finding=DRC-clearance-22222222")
    p.evaluate("""window.kicadReview.select({kind: "place", back: "studies", title: "Both ends",
        places: [[12000, 12000, 0, -1], [68000, 48000, 0, -1]]})""")
    for tab in ("Board", "Side by side"):                                       # and stay there when there is less room
        p.click(f".tabs >> text={tab}")
        p.wait_for_timeout(150)
        pane = p.locator("#board .view").bounding_box()
        for x, y in (on(p, "board", 12, 12), on(p, "board", 68, 48)):
            assert 20 < x - pane["x"] < pane["width"] - 20 and 20 < y - pane["y"] < pane["height"] - 20


def test_the_whole_part_comes_into_sight_if_a_finding_is_about_all_of_it(show, tmp_path):
    r = review(studies=[])
    u1, symbol = r.parts[2], r.schematic.sheets[1].symbols[0]
    r.board.footprints[u1.footprint].body = [(20, 15), (60, 15), (60, 45), (20, 45)]
    symbol.box = (30, 40, 120, 130)
    r.findings = [m.Finding("check-big", "check", "nets", "Nets", "high", "U1 has another footprint", parts=[2],
                            places=[m.Place(40, 30, "F.Cu"), m.Place(symbol.x, symbol.y, sheet=1)])]
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "big_review.html"), "#finding=check-big")
    for name, corners in ("board", [(20, 15), (60, 45)]), ("sheets", [(30, 40), (120, 130)]):
        pane = p.locator(f"#{name} .view").bounding_box()
        for x, y in (on(p, name, *corner) for corner in corners):
            assert 0 < x - pane["x"] < pane["width"] and 0 < y - pane["y"] < pane["height"]


def test_keep_outs_and_zones_without_copper_are_drawn_as_outlines(show, tmp_path):
    r = review(findings=[], studies=[])
    r.board.zones += [m.Zone("", "antenna", ("F.Cu", "In1.Cu"), [(60, 12), (68, 12), (68, 20), (60, 20)],
                             keepout=("tracks", "copperpour"), rule=True),
                      m.Zone("", "", ("F.Cu",), [(44, 12), (50, 12), (50, 16), (44, 16)], rule=True),
                      m.Zone("GND", "late", ("F.Cu",), [(44, 42), (52, 42), (52, 48), (44, 48)])]
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "areas_review.html"))
    drawn = p.locator("#board .picture .area")
    assert drawn.count() == 3 and len({n.evaluate("n => getComputedStyle(n).stroke") for n in drawn.all()}) == 1
    for place, words in {(64, 16): "keep-out antenna: no tracks, zone fills · 2 layers", (47, 14): "rule area · F.Cu",
                         (48, 45): "zone late, not filled · GND · F.Cu"}.items():
        p.mouse.move(*on(p, "board", *place))
        assert p.inner_text("#board .readout").endswith("· " + words)
        click(p, "board", *place)
        assert selected(p) == (["net", "GND"] if "GND" in words else None)
        assert ("over-item" in p.get_attribute("#board .view", "class")) == ("GND" in words)
    assert p.locator("#board .over .area").count() == 1 and "2 zones (1 not filled)" in p.inner_text("#about")


@pytest.mark.parametrize("view, other, x, y", [("board", "sheets", 38, 31), ("sheets", "board", 50, 50)])
def test_the_drawing_that_was_clicked_stays_as_it_is(show, file, view, other, x, y):
    p = show(file)
    before = seen(p, view), seen(p, other)
    click(p, view, x, y)
    assert seen(p, view) == before[0] and seen(p, other) != before[1]


def test_a_pinch_in_safari_on_a_mac_zooms_the_drawing_and_not_the_page(show, file):
    """Safari tells it by events of its own, and no other browser has them."""
    p = show(file)
    k, x, y = seen(p)
    left = p.evaluate("""() => { const pane = document.querySelector("#board .view"), r = pane.getBoundingClientRect();
        return [["gesturestart", 1], ["gesturechange", 1.5], ["gesturechange", 2]].map(([name, scale]) =>
            pane.dispatchEvent(Object.assign(new Event(name, {cancelable: true}),
                {scale, clientX: r.x + r.width / 2, clientY: r.y + r.height / 2}))); }""")
    assert left == [False] * 3 and seen(p) == pytest.approx((2 * k, x, y), abs=.05)


def test_a_sheet_is_seen_again_as_it_was_left(show, file):
    p = show(file)
    p.mouse.move(*on(p, "sheets", 80, 50))
    p.mouse.wheel(0, -900)
    before = seen(p, "sheets")
    p.select_option("#sheet", "1")
    assert seen(p, "sheets") != before
    p.click("#up")
    assert seen(p, "sheets") == before


def test_a_drawing_that_was_hidden_shows_what_was_chosen_meanwhile(show, file):
    p = show(file, "#tab=sheets")
    p.mouse.move(*on(p, "sheets", 250, 180))
    p.mouse.wheel(0, -2000)
    p.click(".tabs >> text=Board")
    p.evaluate("window.kicadReview.selectPart(0)")
    p.click(".tabs >> text=Schematic")
    assert seen(p, "sheets")[1:] == (50, 50)


@pytest.mark.parametrize("hand", [0, 5])
@pytest.mark.parametrize("view, x, y", [("board", 28, 20), ("sheets", 80, 50)])
def test_what_was_clicked_stays_in_sight_when_there_is_less_room(show, file, view, x, y, hand):
    p = show(file, f"#tab={view}&finding=DRC-clearance-11111111")               # it is at the left of what is clicked
    if hand:
        p.evaluate(f"window.kicadReview.{view}.view.pan({hand}, 0)")
    zoom = seen(p, view)[0]
    click(p, view, x, y)
    p.click(".tabs >> text=Side by side")
    p.wait_for_timeout(150)
    assert seen(p, view) == pytest.approx((zoom, x, y), abs=.05)


def test_the_button_of_a_sheet_leads_to_it_from_every_tab(show, file):
    p = show(file, "#tab=board&net=/CH1/OUT")                                   # which is on both sheets
    p.click("#about .where >> text=CH1")
    assert p.evaluate("window.kicadReview.tab") == "sheets" and sheet(p) == 1
    assert "here" in p.get_attribute("#about .where >> text=CH1", "class")
    p.click(".tabs >> text=Side by side")
    p.click("#about .where >> text=sample")
    assert p.evaluate("window.kicadReview.tab") == "split" and sheet(p) == 0


def test_further_clicks_at_the_same_place_take_what_lies_below_and_then_the_top_again(show, file):
    p = show(file)
    for what in ["pin", "U1.2"], ["net", "/CH1/OUT"], ["part", "U1"], ["pin", "U1.2"]:
        click(p, "board", 38, 31)
        assert selected(p) == what


def test_what_lies_there_twice_takes_one_click(show, file):
    p = show(file)
    click(p, "sheets", 120.3, 54)                       # the end of a wire and the pin of a sheet's box
    assert selected(p) == ["net", "/CH1/OUT"]
    click(p, "sheets", 120.3, 54)
    assert sheet(p) == 1


@pytest.mark.parametrize("how", ["wheel", "+", "ArrowUp", "All", "Escape"])
def test_a_click_begins_anew_with_what_lies_on_top(show, file, how):
    p = show(file)
    click(p, "board", 38, 31)
    if how == "wheel":
        p.mouse.wheel(0, -240)
    elif how == "All":
        p.click("#board >> text=All")
    else:
        p.keyboard.press(how)
    click(p, "board", 38, 31)
    assert selected(p) == ["pin", "U1.2"]


def test_a_click_begins_anew_when_something_else_is_at_that_place_of_the_screen(show, tmp_path):
    r = review()
    r.schematic.sheets[1].width, r.schematic.sheets[1].height = 297, 210        # so both sheets are seen alike
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "alike_review.html"))
    place = on(p, "sheets", 90, 70)
    p.mouse.click(*place)
    assert selected(p) is None
    p.select_option("#sheet", "1")
    p.mouse.click(*place)
    assert selected(p) == ["pin", "U1.2"]
    place = on(p, "board", 38, 31)
    p.mouse.click(*place)
    p.evaluate("(v => v.pan(-4 * v.k, 0))(window.kicadReview.board.view)")
    p.mouse.click(*place)
    assert selected(p) == ["pin", "U1.3"]


def test_the_line_at_the_bottom_names_what_comes_to_lie_under_a_mouse_that_rests(show, file):
    p = show(file)
    line, place = p.locator("#board .readout"), on(p, "board", 38, 31)
    p.mouse.move(*place)
    assert "U1 pad 2 PA0" in line.inner_text()
    p.evaluate("(v => v.pan(-4 * v.k, 0))(window.kicadReview.board.view)")
    assert "U1 pad 3 GND" in line.inner_text()
    p.evaluate("window.kicadReview.board.show_layer(0)")
    assert "· U1 MCU" in line.inner_text()
    p.mouse.down()
    p.mouse.move(place[0] + 60, place[1] + 60)
    p.mouse.up()
    assert line.inner_text().startswith("x 42 y 31 mm · U1 MCU")                # the board came along
    p.mouse.move(*on(p, "sheets", 127.3, 99))
    assert p.inner_text("#sheets .readout") == ""
    p.evaluate("window.kicadReview.sheets.open(1)")
    p.evaluate("window.kicadReview.board.view.zoom(2)")                         # without a mouse on it
    assert p.inner_text("#sheets .readout") == "U1 pin 2 PA0 · OUT" and line.inner_text() == ""


def test_only_what_can_be_seen_can_be_clicked(show, file):
    p = show(file)                                      # it starts with the front
    click(p, "board", 24.5, 30)                         # a track of the back
    assert selected(p) is None
    p.click("#board >> text=Back")
    click(p, "board", 24.5, 30)
    assert selected(p) == ["net", "/CH1/OUT"]


def test_a_net_is_followed_onto_layers_that_are_not_shown(show, file):
    p = show(file, "#net=/CH1/OUT")
    far = p.locator("#board .over .track.far")
    assert far.count() and p.locator("#board .over .track:not(.far)").count()
    p.click("#board >> text=All")
    assert far.count() == 0


def test_the_hole_of_a_blind_via_is_seen_only_where_it_goes_to(show, file):
    """In the middle of a track of the other side it looked like a via that is too close."""
    p = show(file)

    def holes():
        return p.evaluate("""() => [[30, 20], [50, 31]].map(([x, y]) => [...document.querySelectorAll("#board .holes")]
            .some(node => node.isPointInFill(new DOMPoint(x * 1000, y * 1000))))""")

    assert holes() == [True, True]                      # one goes through the board, one from F.Cu to In1.Cu
    p.click("#board >> text=Back")
    assert holes() == [True, False]
    p.click("#layers")
    p.click("#layer-list label >> text=In2.Cu")
    assert holes() == [True, False]
    p.click("#layer-list label >> text=GND <img")       # In1.Cu, which has a name of its own
    assert holes() == [True, True]


def test_the_bar_tells_first_how_much_copper_a_net_has(show, tmp_path):
    r = review()
    r.board.tracks += [m.Track("GND", "B.Cu", width, [(60, 15), (65, 15)]) for width in (.5, .1, .2, .3, .4)]
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "x_review.html"), "#net=/CH1/OUT",
             viewport={"width": 1280, "height": 720})
    length, lines = tell.net(r, "/CH1/OUT")["board"]["length_mm"], p.locator("#about .tell p")
    assert lines.first.inner_text() == f"3 pads, 1 via, tracks {length} mm long, 0.25, 0.3 mm wide on F.Cu, B.Cu"
    assert lines.nth(1).inner_text().startswith("On sheets")
    p.evaluate("window.kicadReview.follow('#net=GND')")
    assert ", tracks 25 mm long, 0.1 to 0.5 mm wide on B.Cu, 1 zone" in lines.first.inner_text()


def test_the_bar_tells_what_is_special_about_a_part_and_what_was_found_there(show, tmp_path):
    r = review()
    r.parts[0].nobom = True
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "x_review.html"))

    def about(ref):
        p.evaluate("ref => window.kicadReview.follow('#ref=' + ref)", ref)
        return p.locator("#about .flag").all_inner_texts(), p.locator("#about .where .chip:not(.here)").all_inner_texts()

    assert about("R2") == (["not fitted", "on the back"], ["Silkscreen of R2 lies on copper"])
    assert about("H1") == (["not in the schematic"], ["H1 has no net"])
    flags, found = about("R1")
    assert flags == ["not in the parts list"] and [x[:8] for x in found] == ["Move R1 ", "Track of"]
    assert [x[:8] for x in about("U1.2")[1]] == ["Track of", "Rail VDD"]        # what is about another pin is not named
    choose(p, "N-00000001")
    p.click("#about >> text=Fixed")
    assert [x[:8] for x in about("R1")[1]] == ["Track of"]
    choose(p, "N-00000001")
    p.click("#about >> text=Open again")
    p.click("#about >> text=Accept")
    p.fill("[name=reason]", "Fine here")
    p.fill("[name=by]", "Grace")
    p.click("dialog footer >> text=Accept")
    assert [x[:8] for x in about("R1")[1]] == ["Track of", "Move R1 "]          # signed off: the last, and without a colour
    looks = p.eval_on_selector_all("#about .where .chip:not(.here)", "all => all.map(n => n.className)")
    assert looks == ["chip high", "chip quiet"]


def test_a_row_of_the_pins_of_a_part_leads_to_the_pin_and_its_net_to_the_net(show, file):
    p = show(file)
    for its, what in (("td >> nth=0", ["pin", "U1.3"]), (".chip", ["net", "GND"])):
        p.evaluate("window.kicadReview.follow('#ref=U1')")
        p.click("#about summary")
        p.locator("#about .pins tr").nth(2).locator(its).click()
        assert selected(p) == what


def test_a_layer_that_a_finding_needs_is_shown_only_as_long_as_it_is_chosen(show, file):
    p = show(file)
    silk, front, message = "DRC-silk_overlap-44444444", ["Edge.Cuts", "F.Cu", "F.SilkS"], p.locator("#toast")

    def pressed():
        return p.eval_on_selector_all("#board [data-side][aria-pressed=true]", "all => all.map(b => b.dataset.side)")

    assert (layers(p), pressed()) == (front, ["front"])
    choose(p, silk)
    assert (layers(p), pressed()) == (["B.Cu", *front], []) and "B.Cu is shown now" in message.inner_text()
    choose(p, "DRC-clearance-22222222")
    assert (layers(p), pressed()) == (front, ["front"]) and not message.is_visible()
    assert p.evaluate("window.kicadReview.board.top") == 0                      # as before, F.Cu above the other copper
    choose(p, silk)
    p.click("#layers")
    p.click("#layer-list label >> text=B.SilkS")                                # whoever touches the layers has them so
    choose(p, "DRC-clearance-22222222")
    assert (layers(p), pressed()) == (["B.Cu", "B.SilkS", *front], [])
    p.click("#board >> text=Back")
    assert (layers(p), pressed()) == (["B.Cu", "B.SilkS", "Edge.Cuts"], ["back"])
    p.click("#board >> text=Front")
    choose(p, silk)
    p.click("#board >> text=Front")
    assert (layers(p), pressed()) == (front, ["front"]) and not message.is_visible()
    choose(p, silk)
    p.click("#sheets >> text=Note")
    choose(p, "DRC-clearance-22222222")                                         # only its own message goes with it
    assert layers(p) == front and "Click the place" in message.inner_text()
    p.click(".tabs >> text=Schematic")
    choose(p, silk)                                                             # no board is in sight: no word about it
    assert "B.Cu" in layers(p) and "B.Cu" not in message.inner_text()


def test_what_is_clicked_on_the_layer_of_a_finding_does_not_vanish_under_the_hand(show, file):
    p = show(file)
    choose(p, "DRC-silk_overlap-44444444")
    for what in (["pin", "R2.1"], ["net", "/CH1/OUT"]):                         # the second click takes what lies below
        click(p, "board", 19, 40)
        assert selected(p) == what and "B.Cu" in layers(p)
    click(p, "board", 24, 44)                                                   # nothing is there
    assert selected(p) is None and "B.Cu" not in layers(p)


def with_a_connector(folder):
    """The page of the sample with one more part: a connector of the front that lies over R2, which is on the back. Its one
    pin goes through the board."""
    r = review()
    corners = [(15.5, 39.5), (16.5, 39.5), (16.5, 40.5), (15.5, 40.5)]
    pin = m.Pad("1", "GND", "", "passive", "through", 16, 40, ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu"), [("poly", corners)])
    r.board.footprints.append(m.Footprint("J1", x=20, y=40, uuid="fp-j1", pads=[pin],
                                          body=[(15, 36), (25, 36), (25, 44), (15, 44)]))
    r.parts.append(m.Part("J1", footprint=4, pins=[("1", "", "GND", "passive")]))
    return page.write(pagedata.make(r, pictures()), folder / "connector.html")


def test_a_part_of_the_back_that_was_found_can_be_clicked_and_gets_its_own_note(show, tmp_path):
    p = show(with_a_connector(tmp_path))
    click(p, "board", 20, 40)
    assert selected(p) == ["part", "J1"] and "on the back" not in p.inner_text("#about")
    p.fill("#search input", "R2")
    p.keyboard.press("Enter")
    assert "B.Cu" in layers(p) and "on the back" in p.inner_text("#about h3")
    for x, what in (19, ["pin", "R2.1"]), (20, ["part", "R2"]):                 # on its pad, and between its pads
        click(p, "board", x, 40)
        assert selected(p) == what and "B.Cu" in layers(p) and "on the back" in p.inner_text("#about")
        p.click("#board >> text=Note")
        click(p, "board", x, 40)
        assert p.input_value("[name=parts]") == "R2" and "on the back of the board" in p.inner_text("dialog .place")
        p.click("dialog >> text=Cancel")
    p.evaluate("window.kicadReview.follow('#ref=J1')")
    assert selected(p) == ["part", "J1"] and "B.Cu" not in layers(p)


def test_no_layer_is_lent_to_what_can_be_seen_without_it(show, tmp_path):
    p = show(with_a_connector(tmp_path))
    p.click("#board >> text=Back")
    back = layers(p)
    for parts, lent in ("J1", []), ("R2", []), ("U1", ["F.Cu"]), ("R1 R2", []):         # J1 goes through the board
        p.evaluate("""names => { const {data, select} = window.kicadReview; select({kind: "part",
            parts: names.split(" ").map(name => data.parts.findIndex(part => part.ref === name))}); }""", parts)
        assert selected(p) == ["part", *parts.split()] and layers(p) == sorted(back + lent), parts
    p.evaluate("window.kicadReview.follow('#ref=J1.1')")
    assert selected(p) == ["pin", "J1.1"] and layers(p) == back


def test_nothing_lies_over_the_mark_of_the_chosen_finding(show, file):
    p = show(file)
    p.click(".group .name >> text=Clearance violation")                         # folded and unfolded: drawn anew
    p.click(".group .name >> text=Clearance violation")
    for finding in p.evaluate("window.kicadReview.findings.filter(f => f.places.some(x => x[3] < 0)).map(f => f.id)"):
        for key in ("", "0"):                                                   # close by, and with the whole in sight
            p.keyboard.press(key) if key else choose(p, finding)
            over = p.evaluate("""() => { const all = document.querySelector("#board .over").lastChild;
                const last = all.lastChild, tag = all.querySelector(".tag"), box = node => node.getBoundingClientRect();
                const a = box(last), b = tag ? box(tag) : {left: 1e9};
                return [last.getAttribute("class"),
                  a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom]; }""")
            assert "active" in over[0] and not over[1], (finding, key)


def test_marks_that_are_out_of_sight_come_back(show, file):
    p = show(file)
    mark = p.locator("#board .mark", has=p.locator("path")).last
    choose(p, "check-hole-H1")
    before = mark.bounding_box()
    p.evaluate("window.kicadReview.board.view.pan(0, 3000)")
    assert before and not mark.is_visible()
    p.evaluate("window.kicadReview.board.view.pan(0, -3000)")
    assert mark.bounding_box() == before


def test_the_mark_of_what_is_not_in_sight_is_pale_and_every_mark_tells_its_layer(show, tmp_path):
    layers_ = {"copper": "F.Cu", "mask": "F.Mask", "inside": "In2.Cu", "back": "B.SilkS", "anywhere": ""}
    r = review(findings=[m.Finding(f"check-{name}", "check", name, name, "low", f"Look at the {name}",
                                   places=[m.Place(20 + 8 * i, 45, layer)])
                         for i, (name, layer) in enumerate(layers_.items())])
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "x_review.html"))

    def pale():
        return p.evaluate("""() => window.kicadReview.board.marks.filter(m => m.node.classList.contains("far")
            && getComputedStyle(m.node).opacity < 1).map(m => m.id.slice(6)).sort()""")

    def words(name):
        x, y = on(p, "board", 20 + 8 * [*layers_].index(name), 45)
        p.mouse.move(x, y - 15)
        return p.inner_text("#board .readout").split("mm")[1]

    assert pale() == ["back", "inside"]                                         # what is on the mask is on the pads too
    assert words("copper") == " · F.Cu · Look at the copper" and words("anywhere") == " · Look at the anywhere"
    assert words("back") == " · B.SilkS, not shown · Look at the back"
    p.mouse.down()
    p.mouse.up()
    assert selected(p) == ["finding", "check-back"]
    assert pale() == ["inside"] and words("back") == " · B.SilkS · Look at the back"
    p.click("#board >> text=Back")
    assert pale() == ["copper", "inside", "mask"]
    p.click("#board >> text=All")
    assert pale() == []


def test_the_back_is_seen_from_behind(show, file):
    p = show(file)
    p.click("#board >> text=Back")
    assert on(p, "board", 20, 40)[0] > on(p, "board", 40, 40)[0]


@pytest.mark.parametrize("view", ["board", "sheets"])
def test_the_drawing_stays_under_the_hand(show, file, view):
    p = show(file)
    x, y = on(p, view, 30, 30)
    p.mouse.move(x, y)
    p.mouse.down()
    p.mouse.move(x + 60, y + 25, steps=7)
    assert on(p, view, 30, 30) == pytest.approx((x + 60, y + 25), abs=0.6)
    p.mouse.up()
    assert selected(p) is None                          # a drag is no click
    p.mouse.move(x + 60, y + 25)
    for turn in (-300, 200, -100):
        p.mouse.wheel(0, turn)
        assert on(p, view, 30, 30) == pytest.approx((x + 60, y + 25), abs=0.6)


def shifted(p, view="board"):
    """How far KiCad's picture lies beside the place where a click finds what it shows, in pixels."""
    return p.evaluate(f"""() => {{ const v = window.kicadReview.{view}.view, m = v.scene.getScreenCTM();
        const r = v.pane.getBoundingClientRect(), s = v.spot(38000, 31000);
        return [38 * m.a + 31 * m.c + m.e - r.left - s[0], 38 * m.b + 31 * m.d + m.f - r.top - s[1]]; }}""")


def test_the_picture_lies_under_what_is_clicked_also_after_zooming(show, file):
    p = show(file)
    p.click("#board >> text=Fit")
    p.mouse.move(*on(p, "board", 38, 31))
    p.mouse.wheel(0, -900)
    p.wait_for_timeout(300)
    assert shifted(p) == pytest.approx([0, 0], abs=0.6)


def test_a_pane_that_gets_another_size_while_it_is_hidden_is_drawn_for_it(show, file):
    p = show(file)
    for view in ("sheets", "board"):
        p.click("#sheets >> text=Fit")
        p.click("#board >> text=Fit")
        p.evaluate(f"window.kicadReview.{view}.view.zoom(8)")
        p.evaluate("window.kicadReview.selectPart(0)")
        p.evaluate("window.kicadReview.openTab('parts')")
        p.set_viewport_size({"width": 1100, "height": 700})
        p.click("#parts tbody tr >> text=R1")                                   # it is in sight, so nothing moves
        p.wait_for_timeout(150)
        assert shifted(p, view) == pytest.approx([0, 0], abs=0.6), view
        p.set_viewport_size({"width": 1400, "height": 860})


def test_the_whole_drawing_fits_a_larger_pane_and_a_chosen_view_stays(show, file):
    p = show(file)
    k = "window.kicadReview.board.view.k"
    tab = lambda name: (p.click(f".tabs >> text={name}"), p.wait_for_timeout(150))
    small = p.evaluate(k)
    click(p, "board", 38, 31)                                                   # it moves nothing
    tab("Board")
    large = p.evaluate(k)
    assert large > 1.2 * small
    tab("Side by side")
    assert p.evaluate(k) == pytest.approx(small, rel=0.02)
    p.mouse.move(*on(p, "board", 30, 30))
    p.mouse.wheel(0, -300)
    p.wait_for_timeout(150)
    chosen = p.evaluate(k)
    tab("Board")
    assert chosen > 1.3 * small and p.evaluate(k) == chosen


def test_two_fingers_zoom(show, file):
    p = show(file, has_touch=True)
    x, y = on(p, "board", 30, 30)
    send = p.context.new_cdp_session(p).send

    def fingers(kind, *points):
        send("Input.dispatchTouchEvent",
             {"type": kind, "touchPoints": [{"x": a, "y": b, "id": i} for i, (a, b) in enumerate(points)]})

    before = p.evaluate("window.kicadReview.board.view.k")
    fingers("touchStart", (x - 40, y), (x + 40, y))
    for far in (50, 60, 70, 80):
        fingers("touchMove", (x - far, y), (x + far, y))
    fingers("touchEnd")
    assert p.evaluate("window.kicadReview.board.view.k") == pytest.approx(2 * before, rel=0.05)
    assert on(p, "board", 30, 30) == pytest.approx((x, y), abs=2)


def test_the_ruler_measures_from_middle_to_middle_and_from_edge_to_edge(show, file):
    p = show(file)
    p.click("text=Measure")
    click(p, "board", 38.1, 28.9)
    assert p.inner_text("#board .measure") == "Click the second point."
    click(p, "board", 38.1, 31.1)
    text = p.inner_text("#board .measure")
    assert "2 mm" in text and "x 0, y 2" in text and "edge to edge 1.2 mm" in text
    click(p, "board", 19, 20)
    click(p, "board", 29.2, 20)                                                 # on a track, near the via at its end
    assert "11 mm (x 11, y 0)" in p.inner_text("#board .measure")
    click(p, "board", 25, 20)                                                   # two tracks, far from their ends
    click(p, "board", 25, 29)
    assert "edge to edge 8.63 mm" in p.inner_text("#board .measure")
    p.keyboard.press("Escape")
    assert p.locator("#board .measure").inner_text() == ""


# ---------------------------------------------------------------- the search and links
@pytest.mark.parametrize("words, what", [("out", ["net", "/CH1/OUT"]), ("/ch1/out", ["net", "/CH1/OUT"]),
                                         ("r1", ["part", "R1"]), ("10k", ["part", "R1"]),
                                         ("44444444", ["finding", "DRC-silk_overlap-44444444"]), ("nothing of the kind",
                                             None)])
def test_the_search_finds(show, file, words, what):
    p = show(file)
    p.keyboard.press("/")
    p.keyboard.type(words)
    p.keyboard.press("Enter")
    assert selected(p) == what


@pytest.mark.parametrize("hash, what", [
    ("#net=/CH1/OUT", ["net", "/CH1/OUT"]), ("#net=OUT", ["net", "/CH1/OUT"]), ("#net=+3V3", ["net", "+3V3"]),
    ("#ref=U1", ["part", "U1"]), ("#ref=U1.2", ["pin", "U1.2"]), ("#net=nosuch", None),
    ("#finding=DRC-clearance-22222222", ["finding", "DRC-clearance-22222222"]),
    ("#ref=U1%0A", ["part", "U1"]), ("#ref=U1.2%20%0D%0A", ["pin", "U1.2"]), ("#ref=a%0Ab", None),  # broken by a mail
    ("#tab=nosuch&sheet=9&ref=", None), ("#%", None)])
def test_a_link_opens_the_page_at_its_place(show, file, hash, what):
    p = show(file, hash)
    assert selected(p) == what
    if what:
        assert selected(show(file, p.evaluate("location.hash"))) == what         # and the page's own address does too


def test_a_net_has_the_name_that_kicad_shows(show, tmp_path):
    data, nets = pagedata.make(review(), pictures()), pagedata.Nets({})
    number = [n[0] for n in data["nets"]].index("GND")
    data["nets"][number] = nets.rows[nets("/VPP{slash}MCLR")]
    p = show(page.write(data, tmp_path / "x_review.html"), "#net=/VPP/MCLR")
    assert selected(p) == ["net", "/VPP{slash}MCLR"] and "{slash}" not in p.inner_text("body")
    assert p.inner_text("#about h3").split() == ["VPP/MCLR", "/VPP/MCLR"]
    p.keyboard.press("Escape")
    p.keyboard.press("/")
    p.keyboard.type("/vpp/mc")
    p.keyboard.press("Enter")
    assert selected(p) == ["net", "/VPP{slash}MCLR"]


def test_a_link_opens_a_sheet_or_a_tab(show, file):
    for hash, tab, number in (("#sheet=/CH1/", "split", 1), ("#tab=parts", "parts", 0),
                              ("#tab=board&sheet=2", "board", 1)):
        p = show(file, hash)
        assert (p.evaluate("window.kicadReview.tab"), sheet(p)) == (tab, number), hash
    p = show(file, "#tab=parts")
    p.evaluate("window.kicadReview.follow('#sheet=/CH1/')")                     # from a tab that shows no sheet
    assert sheet(p) == 1 and p.locator("#sheets").is_visible()


@pytest.mark.parametrize("hash, says", [
    ("#sheet=/CH7/", "There is no sheet /CH7/ in this review."), ("#net=X", "There is no net X in this review."),
    ("#ref=R99", "There is no part R99 in this review."),
    ("#finding=X", "There is no finding X in this review any more.")])
def test_a_link_to_something_that_is_not_there_says_so(show, file, hash, says):
    assert show(file, hash).inner_text("#toast") == says


def test_a_link_with_a_name_that_several_nets_have_asks_for_the_full_one(show, tmp_path):
    r = review()
    r.board.tracks.append(m.Track("/CH2/OUT", "F.Cu", .25, [(50, 15), (60, 15)], "t7"))
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "x_review.html"), "#net=OUT")
    assert selected(p) is None and p.inner_text("#toast") == \
        "2 nets are called OUT. The link needs the full name of one, such as /CH1/OUT."
    p.evaluate("window.kicadReview.follow('#net=/CH2/OUT')")
    assert selected(p) == ["net", "/CH2/OUT"]


def copied(p):
    """What "Copy link" copies, and what is said about it."""
    p.evaluate("() => { navigator.clipboard.writeText = async text => { window.copied = text; }; }")
    p.click("#about >> text=Copy link")
    return p.evaluate("window.copied"), p.inner_text("#toast")


def test_a_copied_link_holds_no_folder_of_this_computer(show, tmp_path):
    file = page.write(pagedata.make(review(), pictures()), tmp_path / "Motor #2_review.html")
    p = show(file, "#tab=board&finding=DRC-clearance-22222222")
    link, said = copied(p)
    assert link == "Motor%20%232_review.html#tab=board&finding=DRC-clearance-22222222"
    assert said == "Link copied. It works for everybody who has the page."
    p.goto(tmp_path.as_uri() + "/" + link)                                      # as from another file beside the page
    p.evaluate("window.kicadReview.ready.then(() => 1)")
    assert selected(p) == ["finding", "DRC-clearance-22222222"] and p.evaluate("window.kicadReview.tab") == "board"
    p.evaluate("() => { navigator.clipboard.writeText = async () => { throw new Error('not allowed'); }; }")
    p.click("#about >> text=Copy link")
    assert p.input_value("dialog textarea") == link and "everybody who has the page" in p.inner_text("dialog")


def test_the_link_to_a_page_on_a_server_is_copied_whole(browser, file):
    with ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=file.parent)) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        p, address = browser.new_page(), f"http://127.0.0.1:{server.server_port}/{file.name}"
        p.goto(address + "#finding=DRC-clearance-22222222")
        p.evaluate("window.kicadReview.ready.then(() => 1)")
        assert copied(p) == (address + "#finding=DRC-clearance-22222222", "Link copied.")
        p.close()
        server.shutdown()


def test_no_fault_in_following_a_link_keeps_the_page_from_opening(browser, file):
    p = browser.new_page()
    p.add_init_script("URLSearchParams.prototype.has = () => { throw new Error('a fault that nobody knows yet'); }")
    p.goto(file.as_uri() + "#ref=U1")
    p.evaluate("window.kicadReview.ready.then(() => 1)")
    assert p.inner_text("#toast") == "This link does not fit this review." and p.locator("#board .view").is_visible()
    p.close()


# ---------------------------------------------------------------- findings, notes and sign-off
def test_the_findings_are_grouped_and_can_be_worked_through(show, file):
    p = show(file)
    assert p.locator(".group .name").all_inner_texts()[0].split("\n")[0] == "Clearance violation"
    assert "4 findings block the release" in p.inner_text("#verdict")
    seen = []
    for _ in range(6):
        p.keyboard.press("j")
        seen.append(selected(p)[1])
    assert len(set(seen)) == 6 and "DRC-silk_overlap-44444444" not in seen         # what is signed off is left out
    p.keyboard.press("k")
    assert selected(p)[1] == seen[4]


def test_the_steps_go_on_where_a_finding_was_signed_off(show, file):
    p = show(file)
    way = []
    for _ in range(6):
        p.keyboard.press("j")
        way.append(selected(p)[1])
    choose(p, way[2])
    p.click("#about >> text=Accept")
    p.fill("[name=reason]", "Fine here")
    p.fill("[name=by]", "Grace")
    p.click("dialog footer >> text=Accept")
    for key, chosen in (("j", way[3]), ("k", way[1]), ("Escape", None), ("j", way[3]), ("j", way[4])):
        p.keyboard.press(key)
        assert selected(p) == (chosen and ["finding", chosen]), key
    p.check("#findings input[type=checkbox]")                                   # now it is in the list again
    p.keyboard.press("k")
    p.keyboard.press("k")
    assert selected(p)[1] == way[2]


def test_a_key_that_is_pressed_right_after_a_sign_off_is_not_lost(show, file):
    p = show(file, "#finding=DRC-clearance-22222222")
    p.click("#about >> text=Accept")
    p.fill("[name=reason]", "Fine here")
    p.fill("[name=by]", "Grace")
    p.evaluate("""() => {                                                       // in one breath, as on a busy computer
        document.querySelector("dialog footer .main").click();
        document.activeElement.dispatchEvent(new KeyboardEvent("keydown", {key: "j", bubbles: true})); }""")
    assert selected(p) == ["finding", "study-rails-VDD-drop"]


@pytest.mark.parametrize("width, height", [(1500, 900), (1280, 700), (1024, 768), (768, 1024), (390, 780), (844, 390),
                                           (667, 375), (640, 360)])
def test_the_way_to_the_part_and_to_the_sheet_is_in_sight_for_every_finding(show, tmp_path, width, height):
    r = review()
    r.findings[2].title = "U1 has the footprint motor_driver:Potentiometer_Alps_RK09K_Single_Vertical on the board, " \
                          "but Potentiometer_THT:Potentiometer_Alps_RK09K_Single_Vertical in the schematic"
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "x_review.html"),
             viewport={"width": width, "height": height})
    for finding in p.evaluate("window.kicadReview.findings.map(f => f.id)"):
        choose(p, finding)
        hidden = p.evaluate("""() => {
            const bottom = node => node.getBoundingClientRect().bottom;
            const end = bottom(document.querySelector("#about .tell"));
            return [...document.querySelectorAll("#about .facts button")].filter(b => bottom(b) > end)
                .map(b => b.textContent); }""")
        assert p.locator("#about .facts button").count() and not hidden, finding
    choose(p, r.findings[2].id)
    p.click("#about >> text=Show more")                                         # here the longest title is not cut
    assert p.locator("#about h3").evaluate("n => n.scrollHeight <= n.clientHeight + 1")


def test_show_more_names_what_was_cut_short(show, tmp_path):
    r = review()
    r.parts += [m.Part(f"C{i}", "100n", pins=[("1", "", "GND", "passive")]) for i in range(450)]
    r.findings.append(m.Finding("check-many", "check", "many", "Many", "low", "Many parts", parts=[*range(4, 454)],
                                nets=[f"N{i}" for i in range(9)]))
    r.findings += [m.Finding(f"check-{i}", "check", "other", "Other", "low", f"Other {i}", nets=["GND"]) for i in range(30)]
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "x_review.html"), "#finding=check-many")

    def told(row):
        """How many chips there are, and how many more are said to be left."""
        return p.locator(f"#about {row} .chip").count(), p.locator(f"#about {row} .quiet").all_inner_texts()

    assert told(".facts") == (12 + 6, ["and 438 more", "and 3 more"])
    p.click("#about >> text=Show more")
    assert told(".facts") == (400 + 9, ["and 50 more"])                         # no browser shows a hundred thousand
    p.evaluate("window.kicadReview.follow('#net=GND')")
    assert told(".chips") == (400, ["and 52 more"])
    assert told(".where >> nth=1 >>") == (12, ["and 18 more"])                  # no more, or the pins are out of sight
    p.click("#about >> text=Show less")
    assert told(".chips") == (60, ["and 392 more"]) and told(".where >> nth=1 >>") == (4, ["and 26 more"])


def test_show_more_holds_as_long_as_something_is_selected(show, file):
    p = show(file, "#ref=U1")
    bar = p.locator("#about")
    low = bar.bounding_box()["height"]
    p.click("#about >> text=Show more")
    p.evaluate("window.kicadReview.follow('#net=GND')")
    assert bar.bounding_box()["height"] > 2 * low
    p.keyboard.press("Escape")                                                  # the room goes back to the drawings
    assert bar.bounding_box()["height"] == low
    p.evaluate("window.kicadReview.follow('#ref=R1')")
    assert bar.bounding_box()["height"] == low and p.is_visible("#about >> text=Show more")


def test_the_filter_of_the_findings(show, file):
    p = show(file)
    for words, title in (("track u1", "Track of OUT too close to pad 2"), ("ch1 connected", "Pin 4 of U1"),
                         ("U1 drops", "Rail VDD"), ("+3v3 drops", "Rail VDD")):     # by words, a sheet, a part, a net
        p.fill("#findings input[type=search]", words)
        assert p.locator(".finding").count() == 1 and title in p.inner_text(".finding"), words
    p.fill("#findings input[type=search]", "")
    p.select_option("#findings select", "erc")                                  # the numbers are those of this list
    assert p.locator(".filter").all_inner_texts() == ["Blocks 0", "Look at it 1", "Minor 0"]
    p.select_option("#findings select", "")
    p.check("#findings input[type=checkbox]")
    assert p.locator(".finding.accepted").count() == 1


def test_the_worst_stands_first_and_what_is_signed_off_last(show, file):
    p = show(file)
    marks = p.eval_on_selector_all("#board .mark", "all => all.map(mark => mark.classList[1])")
    assert marks == ["low"] + ["high"] * 4                                      # what comes last in a drawing lies on top
    p.evaluate("window.kicadReview.selectPart(0)")
    p.click("#about >> text=Add note")
    p.fill("dialog [name=title]", "The text is small")
    p.check("dialog [value=low]")
    p.click("dialog >> text=Add the note")
    p.check("#findings input[type=checkbox]")
    dots = p.eval_on_selector_all(".group", "all => all.map(kind => kind.querySelector('.dot').classList[1])")
    assert dots == ["high"] * 3 + ["medium"] + ["low"] * 2 + ["done"]


def test_what_blocks_is_unfolded_at_first_as_far_as_it_fits(show, tmp_path):
    r = review()
    r.findings += [m.Finding(f"DRC-{kind}-{i}", "drc", kind, kind, "high", f"{kind} {i}")
                   for kind, n in (("Many", 14), ("Few", 3)) for i in range(n)]
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "x_review.html"))
    assert p.locator(".name[aria-expanded=true] .title").all_inner_texts() == ["Clearance violation", "Few"]


def test_of_very_many_findings_of_a_kind_the_list_says_how_many_it_does_not_show(show, tmp_path):
    many = [m.Finding(f"ERC-{i}", "erc", "link", "Footprint link", "medium", f"Link {i}") for i in range(320)]
    p = show(page.write(pagedata.make(review(findings=many), pictures()), tmp_path / "x_review.html"))
    p.click(".group .name")
    assert p.locator(".finding").count() == 300 and "20 more: use the filter to see them." in p.inner_text(".group")
    in_sight = """row => {
        const its = row.getBoundingClientRect(), list = row.closest(".groups").getBoundingClientRect();
        return its.top >= list.top - 1 && its.bottom <= list.bottom + 1; }"""
    choose(p, "ERC-250")
    assert p.locator(".finding.active").evaluate(in_sight)
    p.keyboard.press("f")
    choose(p, "ERC-150")                                                        # while the list is hidden
    p.keyboard.press("f")
    assert p.locator(".finding.active").evaluate(in_sight)
    p.click("text=Sign off all 320")
    p.fill("[name=reason]", "Meant like this")
    p.fill("[name=by]", "Ada")
    p.click("dialog footer >> text=Accept")
    assert p.locator(".finding").count() == 0 and "signed off (320)" in p.inner_text(".heads")


def test_a_button_over_the_list_shows_only_its_kind(show, file):
    p = show(file)

    def kinds():
        """Those of the buttons that are pressed, and those that are in the list."""
        pressed = p.locator(".filter[aria-pressed=true]").all_inner_texts()
        return ([text.rsplit(" ", 1)[0] for text in pressed],
                set(p.eval_on_selector_all(".finding .dot", "all => all.map(dot => dot.title)")))

    every = {"Blocks", "Look at it", "Minor"}
    assert kinds() == ([], every)
    for name in "Blocks", "Minor":
        assert "Show only" in p.get_attribute(f".filter >> text={name}", "title")
        p.click(f".filter >> text={name}")
        assert kinds() == ([name], {name}) and "show all" in p.get_attribute(f".filter >> text={name}", "title")
    p.click(".filter >> text=Minor")
    assert kinds() == ([], every)


def test_the_window_behind_the_answer_says_which_check_blocks_and_leads_to_it(show, tmp_path):
    r = review(checked=[m.Checked("Design rules", "done", key=("drc",)), m.Checked("Electrical rules", "done", key=("erc",)),
                        m.Checked("Rails", "done", "failed", False, ("study", "kicad-physics", "rails")),
                        m.Checked("Filter", "done", "passed", False, ("study", "kicad-spice", "input-filter"))])
    r.findings[5].severity = "high"                                             # it is signed off, so it blocks nothing
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "x.html"))

    def lines():
        p.click("#verdict")
        return p.eval_on_selector_all("dialog .numbers tr", """all => all.map(line =>
            `${line.cells[1].textContent}: ${line.querySelector(".dot").classList[1]}`)""")

    assert lines() == ["Design rules: fail", "Rails: fail", "Electrical rules: ok", "Filter: ok"]       # the red ones first
    assert "2\u00a0block" in p.inner_text("dialog tr >> nth=0")
    p.keyboard.press("Escape")
    p.fill("#findings input[type=search]", "R1")                                # another list than that of what blocks
    p.select_option("#findings select", "check")
    p.check("#findings input[type=checkbox]")
    p.click("#listing")
    p.click("#verdict")
    p.click("dialog >> text=Show what blocks")
    assert p.locator("dialog[open]").count() == 0 and p.is_visible("#findings")
    assert p.locator(".finding").count() == p.locator(".finding.open .dot.high").count() == 4
    assert p.get_attribute(".filter.high", "aria-pressed") == "true" and not p.input_value("#findings input[type=search]")
    p.keyboard.press("ArrowDown")                                               # the keys go on from here
    assert selected(p)[0] == "finding"

    def accept(button):
        p.click(button)
        p.fill("[name=reason]", "Fine here")
        p.fill("[name=by]", "Grace")
        p.click("dialog footer >> text=Accept")

    choose(p, "study-rails-VDD-drop")
    accept("#about >> text=Accept")
    assert "Accepted by Grace" in p.text_content("#studies .study")
    assert lines() == ["Design rules: fail", "Electrical rules: ok", "Rails: ok", "Filter: ok"]
    assert "1 signed\u00a0off" in p.inner_text("dialog tr:has-text('Rails')")
    p.keyboard.press("Escape")
    accept(".group .all")
    good = ["Design rules: ok", "Electrical rules: ok", "Rails: ok", "Filter: ok"]
    assert lines() == good and p.is_visible("dialog >> text=Show what blocks")              # a note blocks still
    p.keyboard.press("Escape")
    choose(p, "N-00000001")
    p.click("#about >> text=Fixed")
    assert lines() == good and not p.is_visible("dialog >> text=Show what blocks")


@pytest.mark.parametrize("state, words, dot, line, needed", [
    ("done", "Nothing blocks the release", "ok", "ok", True), ("failed", "Not everything was checked", "warn", "fail", True),
    ("stale", "Not everything was checked", "warn", "fail", True),
    ("missing", "Nothing that was checked blocks the release", "ok", "warn", False)])           # by the notes file
def test_the_page_says_yes_only_if_all_that_is_needed_was_checked(show, tmp_path, state, words, dot, line, needed):
    r = review(findings=[], studies=[], checked=[m.Checked("Design rules (DRC)", state, "", needed),
                                                 m.Checked("Design variants", "skipped", "", False)])
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "x_review.html"))
    assert p.inner_text("#verdict").strip() == words and p.get_attribute("#verdict", "class") == dot
    p.click("#verdict")
    assert p.inner_text("dialog h2") == words and p.get_attribute("dialog .numbers .dot >> nth=0", "class") == f"dot {line}"


def test_the_steps_go_by_the_list_as_it_is_filtered_now(show, file):
    p = show(file)
    words = p.locator("#findings input[type=search]")
    words.fill("u1")
    words.blur()
    p.keyboard.press("k")                                                       # the last one of these
    assert selected(p)[1] == "ERC-pin_not_connected-33333333"
    words.fill("")
    words.blur()
    p.keyboard.press("j")                                                       # the next of all, not the first again
    assert selected(p)[1] == "check-hole-H1"


def test_what_is_unfolded_in_the_list_is_marked_in_the_drawings(show, file):
    p = show(file)
    marks = """() => { const k = window.kicadReview;
        return [...new Set([...k.board.marks, ...k.sheets.marks].map(m => m.id).filter(Boolean))]; }"""
    group = p.locator(".group .name", has_text="Clearance violation")
    assert group.get_attribute("aria-expanded") == "true"               # what blocks is unfolded at the start
    before = p.evaluate(marks)
    group.click()
    after = p.evaluate(marks)
    gone = set(before) - set(after)
    assert len(gone) >= 2 and all("clearance" in i for i in gone) and set(after) < set(before)
    p.evaluate(f"window.kicadReview.selectFinding('{min(gone)}')")              # the chosen one has a mark in any case
    assert min(gone) in p.evaluate(marks)


def write_note(p, title):
    p.click("#about >> text=Add note")
    p.fill("[name=title]", title)
    p.check("[name=severity][value=high]")
    p.fill("[name=text]", "First line\nsecond \"line\" \\ " + EVIL)
    p.fill("[name=author]", "Grace")
    p.click("dialog >> text=Add the note")


def test_a_note_survives_a_reload_and_goes_into_the_file(show, file, tmp_path):
    p = show(file)
    click(p, "board", 38, 31)
    write_note(p, "Look at this " + EVIL)
    assert selected(p)[0] == "finding" and "5 findings block" in p.inner_text("#verdict")
    p.on("dialog", lambda d: d.accept())                # "leave the page?": the notes are not in a file yet
    p.reload()
    p.evaluate("window.kicadReview.ready.then(() => 1)")
    assert p.inner_text("#saving .badge") == "1" and "5 findings block" in p.inner_text("#verdict")
    p.click("#saving")
    saved = notes.load(download(p, lambda: p.click("text=Save the notes file"), tmp_path))
    note = next(n for n in saved.notes if n["title"].startswith("Look at this"))
    assert note["title"] == ("Look at this " + EVIL).strip()
    assert note["severity"] == "high" and note["author"] == "Grace"
    assert note["text"] == ("First line\nsecond \"line\" \\ " + EVIL).strip()
    assert (note["pins"], note["parts"], note["nets"]) == (["U1.2"], ["U1"], ["/CH1/OUT"])
    assert (note["x"], note["y"], note["side"]) == (38, 31, "front")                        # at the pin
    assert len(saved.notes) == 2 and [*saved.decisions[0]["findings"]] == ["DRC-silk_overlap-44444444"]
    assert p.locator("#saving .badge").count() == 0


def test_saving_building_and_saving_again_changes_nothing(show, file, tmp_path):
    p = show(file)
    p.evaluate("window.kicadReview.selectFinding('DRC-clearance-11111111')")
    p.click("#about >> text=Accept")
    p.fill("[name=reason]", "The antenna needs it")
    p.fill("[name=by]", "Grace")
    p.click("dialog footer >> text=Accept")
    p.click("#saving")
    first = download(p, lambda: p.click("text=Save the notes file"), tmp_path)
    r = review(notes=notes.load(first))
    new = page.write(pagedata.make(r, pictures()), tmp_path / "again.html")
    q = show(new)
    q.click("#saving")
    second = download(q, lambda: q.click("text=Save the notes file"), tmp_path / "second")
    assert second.read_text(encoding="utf-8") == first.read_text(encoding="utf-8")


def test_what_was_accepted_is_open_again_when_its_numbers_change(show, tmp_path):
    clearance = "DRC-clearance-11111111"
    decision = {"decision": "accept", "reason": "Tried", "by": "Ada", "date": "2026-12-30"}
    r = review()
    title = next(f.title for f in r.findings if f.id == clearance)
    r.notes.decisions = [{"findings": {clearance: title.replace("0.12", "0.19")}, **decision}]
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "a_review.html"), "#finding=" + clearance)
    assert "4 findings block" in p.inner_text("#verdict")
    assert "Open again: Ada accepted it when it said" in p.inner_text("#about") and "0.19 mm" in p.inner_text("#about")
    assert "open again" in p.inner_text(".finding.active")
    r.notes.decisions = [{"findings": {clearance: title}, **decision}]
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "b_review.html"), "#finding=" + clearance)
    assert "3 findings block" in p.inner_text("#verdict") and "Accepted by Ada" in p.inner_text("#about")


def test_a_finding_is_accepted_only_with_a_reason_and_a_name(show, file):
    p = show(file)
    p.evaluate("window.kicadReview.selectFinding('DRC-clearance-11111111')")
    p.click("#about >> text=Accept")
    p.click("dialog footer >> text=Accept")
    assert p.locator("dialog").count() == 1
    p.fill("[name=reason]", "Fine here")
    p.click("dialog footer >> text=Accept")
    assert p.locator("dialog").count() == 1
    p.fill("[name=by]", "Grace")
    p.click("dialog footer >> text=Accept")
    p.wait_for_selector("dialog", state="detached")
    assert "3 findings block" in p.inner_text("#verdict") and "Accepted by Grace" in p.inner_text("#about")
    p.click("#about >> text=Open again")
    assert "4 findings block" in p.inner_text("#verdict")
    p.click("#about >> text=Accept")
    assert p.input_value("[name=by]") == "Grace"                                # a name is typed only once


def test_what_was_excluded_in_kicad_is_opened_again_only_there(show, tmp_path):
    r = review()
    r.findings[2].status, r.findings[2].decision = "accepted", {"decision": "accept", "reason": "On purpose",
                                                                "by": "excluded in KiCad", "date": "", "said": ""}
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "x_review.html"), "#finding=DRC-clearance-22222222")
    assert p.inner_text("#about .said") == "Excluded in KiCad: On purpose"
    p.click("#about >> text=Open again")
    assert "Open it again there" in p.inner_text("#toast") and "3 findings block" in p.inner_text("#verdict")


@pytest.mark.parametrize("width, height", [(1280, 700), (390, 780)])
def test_a_message_is_in_front_of_the_window_that_is_open(show, file, width, height):
    p = show(file, viewport={"width": width, "height": height})
    in_front = """words => { const box = document.querySelector("#toast"), r = box.getBoundingClientRect();
        const top = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
        return box.contains(top) && box.textContent.includes(words)
          && [...document.querySelectorAll("dialog, dialog .body")].every(n => n.scrollWidth <= n.clientWidth); }"""
    p.evaluate("window.kicadReview.selectPart(0)")
    p.click("#about >> text=Add note")
    p.click("dialog >> text=Add the note")
    assert p.evaluate(in_front, "The note needs a title")
    p.fill("[name=title]", "Look at this")
    p.fill("[name=parts]", "R1, R99_A_LONG_NAME_THAT_IS_NOT_IN_THE_DESIGN")
    p.click("dialog >> text=Add the note")
    assert p.evaluate(in_front, "R99")                                          # and no button is pushed out of it
    p.click("dialog >> text=Add the note")
    p.wait_for_selector("dialog", state="detached")
    assert not p.locator("#toast").is_visible()                                 # it was about the window
    p.click("#sheets >> text=Note")
    assert p.evaluate(in_front, "Click the place the note is about.")
    choose(p, "DRC-clearance-22222222")
    p.click("#about >> text=Accept")
    p.click("dialog footer >> text=Accept")
    assert p.evaluate(in_front, "A reason and a name are needed.")
    p.keyboard.press("Escape")
    p.wait_for_selector("dialog", state="detached")
    assert not p.locator("#toast").is_visible()


def test_a_long_message_stays_long_enough_to_be_read(show, file):
    p = show(file)
    p.clock.install()
    for words, seconds in (("X1", 3), ("A_PART_WITH_A_LONG_NAME_THAT_IS_NOT_IN_THIS_DESIGN", 5)):
        p.evaluate("words => window.kicadReview.follow('#ref=' + words)", words)
        p.clock.run_for(1000 * seconds)
        assert p.locator("#toast").is_visible(), words
        p.clock.run_for(3000)
        assert not p.locator("#toast").is_visible(), words


def test_a_whole_group_is_accepted_at_once(show, file):
    p = show(file)
    p.click("text=Sign off all 2")
    p.fill("[name=reason]", "Seen")
    p.fill("[name=by]", "Grace")
    p.click("dialog footer >> text=Accept")
    assert "2 findings block" in p.inner_text("#verdict")


def test_what_was_typed_is_not_thrown_away_by_escape(show, file):
    p = show(file)
    click(p, "board", 38, 31)
    p.click("#about >> text=Add note")
    p.fill("[name=title]", "Half a note")
    p.keyboard.press("Escape")
    assert p.locator("dialog").count() == 1 and p.locator(".sure").is_visible()
    p.click("text=Keep writing")
    assert p.input_value("[name=title]") == "Half a note"
    p.keyboard.press("Escape")
    p.click(".sure .danger")
    p.wait_for_selector("dialog", state="detached")


def test_changes_of_this_browser_come_on_top_of_a_newer_notes_file(show, tmp_path):
    file = page.write(pagedata.make(review(), pictures()), tmp_path / "sample_review.html")
    p = show(file)
    click(p, "board", 38, 31)
    write_note(p, "From the browser")
    r = review()
    r.notes.notes = [{**r.notes.notes[0], "title": "Changed by hand"}]
    r.findings[0].title, r.findings[0].note = "Changed by hand", r.notes.notes[0]
    page.write({**pagedata.make(r, pictures()), "made": "2100-01-01T00:00:00Z"}, file)       # never in the same second
    p.on("dialog", lambda d: d.accept())
    p.reload()
    p.evaluate("window.kicadReview.ready.then(() => 1)")
    titles = p.evaluate("window.kicadReview.findings.filter(f => f.source === 'note').map(f => f.title)")
    assert sorted(titles) == ["Changed by hand", "From the browser"]


def test_a_colleague_gets_the_page_with_the_notes_or_the_notes_alone(show, file, tmp_path):
    p = show(file)
    click(p, "board", 38, 31)
    write_note(p, "For my colleague")
    p.click("#saving")
    whole = download(p, lambda: p.click("text=Save this page with the notes"), tmp_path)
    p.click("#saving")
    alone = download(p, lambda: p.click("text=Save the notes file"), tmp_path)
    q = show(whole)
    assert "5 findings block" in q.inner_text("#verdict") and "For my colleague" in q.inner_text("#findings")
    other = show(file)
    other.click("#saving")
    with other.expect_file_chooser() as c:
        other.click("text=Load a notes file")
    c.value.set_files(alone)
    other.locator(".finding", has_text="For my colleague").wait_for()
    assert "5 findings block" in other.inner_text("#verdict")


def test_a_note_can_be_changed_done_and_deleted(show, file):
    p = show(file)
    p.evaluate("window.kicadReview.selectFinding('N-00000001')")
    p.click("#about >> text=Edit")
    p.fill("[name=title]", "New words")
    p.click("dialog footer >> text=Save")
    assert "New words" in p.inner_text("#about")
    p.click("#about >> text=Fixed")
    assert "3 findings block" in p.inner_text("#verdict")
    p.check("#findings input[type=checkbox]")
    assert p.inner_text(".finding.fixed small") == "fixed"
    p.click("#about >> text=Delete")
    assert p.evaluate("window.kicadReview.findings.some(f => f.id === 'N-00000001')") is False
    p.click("text=Undo")
    assert p.evaluate("window.kicadReview.findings.some(f => f.id === 'N-00000001')") is True


def test_the_page_reads_toml_as_python_does(show, file):
    import tomllib
    text = '''\ufeff# a comment
format = 1
[board]
file = 'motor.kicad_pcb'   # the board
[[note]]
"title" = "tab\\there \\u00e9 \\U0001F600 \\"quoted\\" \\\\"
text = """
two
lines \\
   joined"""
date = 2026-12-31
x = -1_000.5
parts = [ "R1", # one
  'R2', ]
[[note]]
title = \'\'\'it's 'raw' \\n\'\'\'
yes = true
'''
    p = show(file)
    mine = p.evaluate("t => window.kicadReview.readToml(t)", text)
    real = json.loads(json.dumps(tomllib.loads(text.lstrip("\ufeff")), default=str))
    assert mine == real
    for wrong in ('a = "x', "a = [1", "[[note]", "a 1", "a = b", 'a = "1" b = 2'):
        assert p.evaluate("t => { try { window.kicadReview.readToml(t); return ''; } catch (e) { return e.message; } }",
                          wrong), wrong


# ---------------------------------------------------------------- the rest
def test_the_text_for_github_holds_no_markup_of_the_project(show, file):
    text = show(file).evaluate("window.kicadReview.issueText()")
    assert "\\<img src=x" in text and "<img" not in text.replace("\\<", "")
    assert "DRC-clearance-11111111" in text and "silk" not in text          # what is signed off is not in it


def test_the_text_for_github_says_what_blocks_and_how_many_there_are_more(show, tmp_path):
    r = review()
    r.findings += [m.Finding(f"ERC-{i}", "erc", "link", "Footprint link", "medium", f"Link {i}") for i in range(15)]
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "x_review.html"))
    text = p.evaluate("window.kicadReview.issueText()")
    assert text.count("- [ ] **Blocks:** ") == 4 and "Open findings: 21. Those that block the release: 4." in text
    assert text.count("- [ ] Link ") == 12 and "\n- and 3 more\n" in text


def test_the_parts_list_groups_filters_and_saves(show, file, tmp_path):
    p = show(file)
    p.click(".tabs >> text=Parts")

    def saved(button):
        csv = download(p, lambda: p.click(f"#parts .acts >> text={button}"), tmp_path)
        return csv.name, csv.read_text(encoding="utf-8-sig").split("\n")[1:-1]

    name, whole = saved("Save as CSV")
    assert "4 lines, 3 parts fitted" in p.inner_text("#parts") and len(whole) == 4
    p.fill("#parts input[type=search]", "10k")
    assert p.locator("#parts tbody tr").count() == 1
    assert p.locator("#parts .acts button").all_inner_texts() == ["Save all 4 lines as CSV", "Save only this one"]
    assert saved("Save all 4 lines as CSV") == (name, whole)
    other, lines = saved("Save only this one")
    assert lines == ["1,R1,10k,R_0402,,,1%,,"] and other != name                # nobody takes it for the whole list
    p.click("#parts tbody tr")
    assert selected(p) == ["part", "R1"] and p.evaluate("window.kicadReview.tab") == "split"


def test_parts_that_differ_in_any_field_share_no_line_and_the_file_has_every_field(show, tmp_path):
    usual = {"Sheet": "7", "Sim.Pins": "1=2", **{f"Usual {i}": "the same" for i in range(4)}}
    r = review(findings=[], studies=[], variant="Lite: 1/2", parts=[
        m.Part(f"C{i}", "100n" + " " * (i == 2), lib, *own, fields={**usual, **its}, nobom=i == 10)
        for i, (its, lib, *own) in enumerate([
            [{"MPN": "X7R-1"}, "C:0402"], [{"MPN": " X7R-1"}, "C:0402"], [{"MPN": "X7R-2"}, "C:0402"],
            [{"MPN": " "}, "C:0402"], [{"Sim.Pins": "1=1"}, "C:0402"], [{}, "Own:0402"],
            [{"constructor": "=by\rhand"}, "C:0402"], [{}, "C:0402", "50 V", "https://example.com/7.pdf"],
            [{}, "C:0402", "50 V", "https://example.com/8.pdf"], [{}, "C:0402"]], 1)])
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "x_review.html"), "#tab=parts")
    heads = ["Count", "References", "Value", "Footprint", "MPN"]
    assert p.locator("#parts th").all_inner_texts()[:5] == heads
    assert p.locator("#parts tbody tr").first.locator("td").all_inner_texts()[:5] == ["2", "C1, C2", "100n", "0402", "X7R-1"]
    assert "7 lines, 9 parts fitted, 4 more fields in the CSV file" in p.inner_text("#parts")

    def saved():
        file = download(p, lambda: p.click("text=Save as CSV"), tmp_path)
        assert file.name == "sample_Lite_ 1_2_parts.csv"
        return list(csv.reader(io.StringIO(file.read_text(encoding="utf-8-sig", newline=""))))

    first, *lines = saved()
    assert first[-1] == "Datasheet"
    assert set(first) == {*heads, "Not fitted", *usual, "constructor", "Description", "Datasheet"} - {"Sim.Pins"}
    assert [line[:4] + line[5:6] for line in lines] == [
        ["2", "C1 C2", "100n", "C:0402", "X7R-1"], ["1", "C3", "100n", "C:0402", "X7R-2"],
        ["2", "C4 C5", "100n", "C:0402", ""], ["1", "C6", "100n", "Own:0402", ""],
        *(["1", f"C{i}", "100n", "C:0402", ""] for i in (7, 8, 9))]
    assert lines[4][first.index("constructor")] == "'=by\rhand"                  # no formula for a spreadsheet
    p.evaluate("dispatchEvent(new Event('beforeprint'))")
    assert p.locator("#paper th").evaluate_all("all => all.map(t => t.textContent)")[-6:-1] == heads
    assert "7 lines, 9 parts fitted, 7 more fields in the CSV file" in p.locator("#paper").text_content()
    p.check("#parts input[type=checkbox]")
    assert "8 lines, 10 parts fitted" in p.inner_text("#parts")
    assert [line[1] for line in saved() if line[5] != ""] == ["References", "C10"]


def test_a_long_name_in_the_parts_list_leaves_room_for_the_references(show, tmp_path):
    name = "Connector_PinHeader_2x20_P1.27mm_Vertical_SMD_Pin1Left_With_Two_Mounting_Holes"
    fields = {"MPN": "M50-3532042", "Maker": "Harwin Plc", "Remark": "Solder this one by hand, after all the others"}
    some = [m.Part(f"J{i}", "Header", name, fields=fields) for i in range(1, 41)]
    p = show(page.write(pagedata.make(review(parts=some, findings=[], studies=[])), tmp_path / "x_review.html"),
             "#tab=parts", viewport={"width": 1100, "height": 720})
    cells = p.locator("#parts tbody td")
    assert cells.nth(3).inner_text() == name
    assert cells.nth(1).evaluate("cell => cell.clientWidth / parseFloat(getComputedStyle(cell).fontSize)") >= 12
    assert p.locator("#parts .scroll").evaluate("box => box.scrollWidth <= box.clientWidth")


def test_a_part_without_a_reference_has_a_line_that_says_so(show, tmp_path):
    r = review(findings=[], studies=[])
    r.parts += [m.Part("", "Fiducial", "Fiducial_1mm"), m.Part("", "Fiducial", "Fiducial_1mm")]
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "x_review.html"), "#tab=parts")
    row = p.locator("#parts tbody tr", has_text="Fiducial")
    assert row.locator("td").all_inner_texts()[:3] == ["2", "(no reference)", "Fiducial"]


def test_the_view_glides_to_where_it_would_jump(show, file):
    go = "() => { const k = window.kicadReview; k.board.view.go(400, [9e4, 7e4], false); k.selectPart(0); }"
    p = show(file)
    p.evaluate(go)
    end = p.evaluate("(({k, at}) => [k, ...at])(window.kicadReview.board.view)")
    p = show(file, reduced_motion="no-preference")
    p.evaluate(go)
    assert p.evaluate("window.kicadReview.board.view.k") != end[0]
    p.wait_for_function("""([k, x, y]) => { const v = window.kicadReview.board.view;
        return Math.abs(v.k - k) + Math.abs(v.at[0] - x) + Math.abs(v.at[1] - y) < .01; }""", arg=end)


def test_a_study_shows_its_numbers_and_leads_to_the_place(show, file):
    p = show(file)
    p.click(".tabs >> text=Studies")
    text = p.inner_text(".study")
    assert "212 mV" in text and "150 mV" in text and "no limit set" in text and "Failed" in text
    p.click(".study >> text=Show >> nth=0")
    assert p.evaluate("window.kicadReview.tab") == "split" and p.evaluate("window.kicadReview.selected.kind") == "place"
    p.click("text=Back to the study")
    p.click(".studies >> text=Input filter")
    assert "Out of date: the schematic changed" in p.inner_text(".study")
    p.click(".studies >> text=Temperatures")
    assert "Never run" in p.inner_text(".study")


def test_an_old_study_that_failed_stays_red(show, tmp_path):
    r = review()
    r.studies[0].stale = ["the board"]
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "x_review.html"), "#tab=studies")
    states = [(b.locator("small").inner_text(), b.locator(".dot").get_attribute("class"))
              for b in p.locator("nav.studies button").all()]
    assert states == [("Failed, out of date", "dot fail"), ("Never run", "dot fail"), ("Passed, out of date", "dot warn"),
                      ("Passed with guessed models", "dot warn")]


def test_nothing_is_written_where_there_is_nothing(show, file):
    """A number of things that is 0, or a value that is not there, must not stand in the page as text."""
    p = show(file)
    stray = """() => { const all = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT), found = [];
        while (all.nextNode()) if (/^(0|NaN|null|undefined|true|false|\\[object .*)$/.test(all.currentNode.data)
          && !all.currentNode.parentElement.closest("script, template")) found.push(all.currentNode.parentElement.outerHTML);
        return found; }"""
    for tab in ("split", "solid", "studies", "parts", "changes"):
        p.evaluate("tab => window.kicadReview.openTab(tab)", tab)
        for study in p.locator("nav.studies button").all() if tab == "studies" else [None]:
            if study:
                study.click()
            assert p.evaluate(stray) == [], tab
    for opener in ("#verdict", "#saving"):
        p.click(opener)
        p.locator("dialog").wait_for()
        assert p.evaluate(stray) == [], opener
        p.keyboard.press("Escape")


def test_a_study_with_guessed_models_is_not_plain_green_and_its_layer_is_switched_on(show, file):
    p = show(file)
    p.click(".tabs >> text=Studies")
    p.click(".studies >> text=Gate driver")
    assert p.inner_text(".study h2 .state") == "Passed with guessed models"
    assert "warn" in p.get_attribute(".studies .active .dot", "class")
    back = "[...window.kicadReview.board.shown].some(i => window.kicadReview.data.board.layers[i][0] === 'B.Cu')"
    assert not p.evaluate(back)
    p.click(".study >> text=Show >> nth=0")
    assert p.evaluate(back) and "is shown now" in p.inner_text("#toast")


def test_what_is_known_about_the_other_version_stands_above_its_changes(show, tmp_path):
    note, said = diff.Change("", "note", "There was no variant Cheap then."), []
    for some in [note, *changes()], [note], []:
        file = page.write(pagedata.make(review(), pictures(), "v1.0", some), tmp_path / f"{len(some)}_review.html")
        p = show(file, "#tab=changes")
        said.append((p.locator("#changes .changes > p").all_inner_texts(), p.locator("#changes h3").count()))
    assert said == [([note.title, "Lengths are in mm, angles in degrees."], len({c.group for c in changes()})),
                    ([note.title, "No change was found."], 0), (["Nothing has changed."], 0)]


def test_a_failed_study_that_is_out_of_date_stays_red(show, tmp_path):
    r = review()
    r.studies[0].stale = ["the board"]
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "x_review.html"), "#tab=studies")
    assert "Out of date: the board changed" in p.inner_text(".study")
    for dot in ("[data-tab=studies] .dot", ".studies .active .dot", ".study h2 .state"):
        assert "fail" in p.get_attribute(dot, "class").split(), dot


def test_a_row_of_a_study_that_has_no_place_has_no_button(show, tmp_path):
    r = review()
    r.studies[0].tables[0].rows.append(m.Row(["Sum", "224 mV"]))
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "x_review.html"), "#tab=studies")
    assert p.locator(".study tbody tr").last.locator("td").all_inner_texts() == ["", "Sum", "224 mV", ""]


def test_what_changed_leads_to_its_place(show, file):
    p = show(file, "#tab=changes")
    text = p.inner_text("#changes")
    assert "Changed since v1.0 " + EVIL.replace("\u2028", "") in text.replace("\u2028", "")
    assert "value: 4k7 to <img" in text
    p.click("#changes tr:has-text('C9 100n') button")                        # a part that is gone: a ring where it was
    assert p.evaluate("window.kicadReview.tab") == "split" and p.locator("#board .mark.ring").count() == 1
    x, y = p.evaluate("""() => { const r = document.querySelector("#board .mark.ring").getBoundingClientRect();
        return [r.x + r.width / 2, r.y + r.height / 2]; }""")
    assert [x, y] == pytest.approx(on(p, "board", 60, 20), abs=1)
    p.click("text=Back to the changes")
    p.click("#changes section:has-text('Parts') >> text=Show all")
    assert p.locator("#board .mark.ring").count() == 4
    p.click("text=Back to the changes")
    p.click("#changes tr:has-text('Sheet CH1') button")                     # a change on another sheet opens that sheet
    assert p.evaluate("window.kicadReview.sheets.now") == 1 and p.locator("#sheets .mark.ring").count() == 1
    p.mouse.click(*on(p, "sheets", 75, 70))                                 # a ring hides nothing from a click
    assert selected(p) == ["net", "/CH1/OUT"]


def test_without_another_version_there_is_no_list_of_changes(show, tmp_path):
    p = show(page.write(pagedata.make(review(), pictures()), tmp_path / "x.html"))
    assert p.locator(".tabs >> text=Changes").count() == 0


def test_a_simplified_drawing_says_so(show, file, tmp_path):
    p = show(file)
    assert not p.locator("#sheets .simple").is_visible() and not p.locator("#board .simple").is_visible()
    some = pictures()
    some["sheets"][1]["simple"] = some["layers"]["B.Cu"]["simple"] = 1
    p = show(page.write(pagedata.make(review(), {**some, "by": "simple"}), tmp_path / "simple_review.html"))
    assert not p.locator("#sheets .simple").is_visible() and not p.locator("#board .simple").is_visible()
    p.select_option("#sheet", "1")
    p.click("[data-side=back]")
    assert p.locator("#sheets .simple").is_visible() and p.locator("#board .simple").is_visible()


def test_the_view_in_space_opens_and_a_click_finds_a_part(show, file):
    p = show(file)
    p.click(".tabs >> text=3D")
    p.click("#solid >> text=Front")
    p.wait_for_timeout(500)
    box = p.locator(".space").bounding_box()
    p.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)      # the middle of the board: U1
    assert selected(p) == ["part", "U1"] and p.locator(".tag3d").inner_text() == "U1"


def printed(p):
    """What goes on paper: its text, and the tables by their headings, {heading: [[text of a cell, ...], ...]}."""
    p.emulate_media(media="print")
    p.evaluate("dispatchEvent(new Event('beforeprint'))")
    return p.inner_text("#paper"), p.evaluate("""() => Object.fromEntries([...document.querySelectorAll("#paper h2")]
        .map(title => { let table = title; while (table.tagName !== "TABLE") table = table.nextElementSibling;
          return [title.textContent, [...table.tBodies[0].rows].map(row => [...row.cells].map(cell => cell.innerText))];
        }))""")


def test_paper_holds_what_blocks_in_full_and_one_row_for_each_kind_of_the_rest(show, tmp_path):
    r = review()
    for n in range(6):                                  # five of a kind, and one that is less bad or signed by another
        r.findings.append(m.Finding(f"DRC-text-{n}", "drc", "text", "Text too small", "medium" if n < 5 else "low",
                                    f"Text {n} is small"))
        r.findings.append(m.Finding(f"DRC-line-{n}", "drc", "line", "Line too thin", "low", f"Line {n} is thin"))
        r.notes.decisions.append({"findings": {f"DRC-line-{n}": f"Line {n} is thin"}, "decision": "accept",
                                  "reason": "On purpose", "by": "Ada" if n < 5 else "Grace", "date": "2026-12-31"})
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "x_review.html"))
    text, tables = printed(p)
    assert not p.locator("#app").is_visible() and "sample.kicad_pcb" in text and "Temperatures (kicad-physics)" in text
    assert [*tables] == ["4 findings block the release", "Keep in mind", "What blocks the release (4)",
                         "What else was found (8)", "Signed off (7)", "Parts"]
    full = {row[-1]: row for row in tables["What blocks the release (4)"]}
    assert [*full] == ["N-00000001", "DRC-clearance-11111111", "DRC-clearance-22222222", "study-rails-VDD-drop"]
    weight, its, where, _ = full["DRC-clearance-11111111"]
    assert (weight, where) == ("Blocks", "x\u00a019.5, y\u00a020, F.Cu")
    assert "0.12 mm, needs 0.2 mm" in its and "What to do: Move it." in its
    assert [row for row in tables["What else was found (8)"] if row[2] == "Text too small"] == [
        ["Look\u00a0at\u00a0it", "5", "Text too small", "Text 0 is small; Text 1 is small; Text 2 is small; and 2 more"],
        ["Minor", "1", "Text too small", "Text 5 is small"]]
    assert [row for row in tables["Signed off (7)"] if "Line" in row[1]] == [
        ["5", "Line 0 is thin; Line 1 is thin; Line 2 is thin; and 2 more", "Ada, 2026-12-31", "On purpose"],
        ["1", "Line 5 is thin", "Grace, 2026-12-31", "On purpose"]]
    assert text.count("2 of them are not named here. The page has them all, and so has the record (summary.json).") == 2


def test_paper_tells_what_would_block_what_will_be_fixed_what_a_note_is_about_and_what_to_keep_in_mind(show, tmp_path):
    r, by = review(), {"by": "Grace", "reason": "Agreed with the maker", "date": "2026-12-31"}
    r.checked[0].key = ("drc",)
    for n in range(4):
        r.findings.append(m.Finding(f"DRC-hole-{n}", "drc", "hole", "Hole too small", "high", f"Hole {n} is small"))
        r.notes.decisions.append({"findings": {f"DRC-hole-{n}": ""}, "decision": "accept", **by})
    r.findings.append(m.Finding("DRC-text-0", "drc", "text", "Text too small", "medium", "Text 0 is small"))
    r.notes.decisions.append({"findings": {"DRC-text-0": ""}, "decision": "fix", **by})
    note = {"id": "N-77", "title": "Is it right?", "severity": "low", "status": "open", "parts": ["R2"], "pins": ["U1.3"],
            "nets": ["GND"]}
    r.findings.append(m.Finding("N-77", "note", "N-77", "Is it right?", "low", "Is it right?", note=note))
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "x_review.html"))
    text, tables = printed(p)
    signed = tables["Would block, but was signed off (4)"]
    assert signed == [[f"Hole {n} is small", "", "Grace, 2026-12-31", "Agreed with the maker", f"DRC-hole-{n}"]
                      for n in range(4)]
    [fix] = tables["To be fixed, or to be decided again (1)"]
    assert fix[-1] == "DRC-text-0" and "To be fixed by Grace on 2026-12-31: Agreed with the maker" in fix[1]
    assert "About R2, U1.3, GND" in next(row[1] for row in tables["Notes (1)"] if row[-1] == "N-77")
    mind = [row[0] for row in tables["Keep in mind"]]
    assert any(text.startswith("Keep in mind") for text in mind) and any(text.startswith("A note names X9") for text in mind)
    line = next(row for row in tables["4 findings block the release"] if row[0] == "Design rules (DRC)")
    assert line[1] == "checked, 2\u00a0block, 4 signed\u00a0off"
    assert "  About R2, U1.3, GND\n" in p.evaluate("window.kicadReview.issueText()")
    assert "4 findings that would block were signed off." in text


def test_who_wrote_a_note_stands_in_the_bar_and_on_paper(show, tmp_path):
    r, notes_ = review(), {"Written by Ada on 2026-12-31": {"author": "Ada", "date": "2026-12-31"},
                           "Written by Grace": {"author": "Grace"}, "Written on 2026-12-30": {"date": "2026-12-30"}, "": {}}
    for n, more in enumerate(notes_.values()):
        note = {"id": f"N-{n}", "title": f"Note {n}", "severity": "low", "status": "open", **more}
        r.findings.append(m.Finding(note["id"], "note", note["id"], note["title"], "low", note["title"], note=note))
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "x_review.html"))
    for n, words in enumerate(notes_):
        choose(p, f"N-{n}")
        facts = p.inner_text("#about .facts")
        assert words in facts and ("Written" in facts) == bool(words)
    choose(p, "N-1")
    p.click("#about >> text=Fixed")
    _, tables = printed(p)
    rows = {row[-1]: row for row in tables["Notes (4)"]}
    for n, words in enumerate(notes_):
        weight, text, *_ = rows[f"N-{n}"]
        assert text.split("\n")[-1] == (words or f"Note {n}") and weight == ("fixed" if n == 1 else "Minor")


def test_the_variant_stands_beside_the_name(show, tmp_path):
    made = pagedata.make(review(variant="Light"), pictures(), "v1.0", changes())
    p = show(page.write(made, tmp_path / "x_review.html"), viewport={"width": 1280, "height": 720})
    assert p.inner_text(".brand h1") == "sample variant Light" and p.title() == "sample variant Light review"
    assert p.eval_on_selector(".brand h1", "name => name.scrollWidth <= name.clientWidth")        # a laptop shows it whole
    assert p.get_attribute(".brand h1", "title").startswith("sample, variant Light, rev B\n")      # also if it is cut off
    assert printed(p)[0].startswith("Review of sample, variant Light, rev B")
    assert "# Review of sample, variant Light, rev B\n" in p.evaluate("window.kicadReview.issueText()")
    r = review()
    r.board.title = "sample"                                                    # a title that only repeats the name
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "y_review.html"))
    assert p.inner_text(".brand h1") == "sample" and p.title() == "sample review"
    assert printed(p)[0].startswith("Review of sample, rev B\n\nsample.kicad_pcb")
    assert "not named here" not in printed(p)[0]


def test_the_long_address_of_a_data_sheet_does_not_widen_the_parts_list(show, tmp_path):
    r = review()
    r.parts[0].datasheet = "https://example.com/" + "long_name" * 20
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "x_review.html"))
    p.evaluate("window.kicadReview.openTab('parts')")
    assert 0 < p.eval_on_selector_all("#parts td a", "all => Math.max(...all.map(a => a.parentElement.offsetWidth))") < 200


def test_paper_holds_every_part_and_breaks_no_word(show, tmp_path):
    r = review()
    r.parts.append(m.Part("J1", "SM02B-SRSS-TB(LF)(SN)", "JST_SH_SM02B-SRSS-TB_1x02-1MP_P1.00mm_Horizontal_" * 2))
    file = page.write(pagedata.make(r, pictures()), tmp_path / "x_review.html")
    p = show(file, viewport={"width": 640, "height": 900})
    p.evaluate("window.kicadReview.openTab('parts')")
    p.fill("#parts input[type=search]", "10k")                                  # typed for something else, long ago
    p.emulate_media(media="print")
    p.evaluate("dispatchEvent(new Event('beforeprint'))")
    assert p.locator("#paper table").last.locator("tbody tr").count() == 5
    broken = p.evaluate("""() => {
        const out = [], range = document.createRange(), paper = document.querySelector("#paper");
        const texts = document.createTreeWalker(paper, NodeFilter.SHOW_TEXT);
        while (texts.nextNode()) for (const word of texts.currentNode.data.matchAll(/[\\p{L}\\p{N}]+/gu)) {
          range.setStart(texts.currentNode, word.index);
          range.setEnd(texts.currentNode, word.index + word[0].length);
          if (range.getClientRects().length > 1) out.push(word[0]);
        }
        return [out, paper.scrollWidth - paper.clientWidth]; }""")
    assert broken == [[], 0]


@pytest.mark.parametrize("spoil, says", [
    (lambda text: text[:text.index('id="data">') + 500], "not complete"),
    (lambda text: text[:text.index('id="heavy">') + 500], "not complete"),
    (lambda text: text[:text.index("</body>") - 40], "not complete"),
    (lambda text: text.replace('id="heavy">H4sI', 'id="heavy">H4sJ'), "damaged"),
    (lambda text: text[:text.index("<script>") + 5000], ""),
    (lambda text: text[:text.index("<style>") + 5000], ""),
    (lambda text: text.replace("function ", "Function ", 1), "")])
def test_a_page_that_did_not_arrive_whole_says_so(browser, file, tmp_path, spoil, says):
    spoiled = tmp_path / "x_review.html"
    spoiled.write_text(spoil(file.read_text(encoding="utf-8")), encoding="utf-8")
    p = browser.new_page()
    p.goto(spoiled.as_uri())
    if says:
        words = f"This review cannot be opened: the file is {says}. Fetch it again."
        p.get_by_text(words, exact=True).wait_for(timeout=5000)
    else:                                               # the script does not run at all: after a while the page says it
        late = p.get_by_text("this file is not complete")
        assert p.evaluate("document.styleSheets.length") == 0 or not late.is_visible()
        p.evaluate("document.getAnimations().forEach(a => a.finish())")
        assert late.is_visible()
    p.close()


# ---------------------------------------------------------------- small screens and the keyboard
@pytest.mark.parametrize("width, height", [(390, 780), (360, 640), (915, 412), (844, 390), (667, 375), (640, 360),
                                           (500, 400)])
def test_the_page_works_on_a_phone(show, file, width, height):
    p = show(file, viewport={"width": width, "height": height}, has_touch=True, is_mobile=True)
    assert p.evaluate("document.documentElement.scrollWidth") <= width
    boxes = [p.locator(x).bounding_box()
             for x in ("#verdict", "#search input", ".tabs", "#saving", "#listing", "#theme")]
    assert all(b["width"] >= 24 and b["x"] >= 0 and b["x"] + b["width"] <= width for b in boxes)
    assert boxes[1]["width"] > (300 if height > width else 100)
    assert "4 findings block the release" in p.inner_text("#verdict")
    for i, a in enumerate(boxes):
        for b in boxes[i + 1:]:
            assert a["x"] + a["width"] <= b["x"] or b["x"] + b["width"] <= a["x"] or a["y"] + a["height"] <= b["y"] \
                or b["y"] + b["height"] <= a["y"]
    assert not p.locator("#findings").is_visible()
    p.tap("#listing")
    p.tap(".group .finding >> nth=0")                   # it is chosen, and the list no longer covers it
    assert selected(p)[0] == "finding" and not p.locator("#findings").is_visible()
    panes = [p.locator(f"#{x} .view").bounding_box() for x in ("sheets", "board")]
    assert min(pane[side] for pane in panes for side in ("width", "height")) > 100
    mark, pane = p.locator("#board .mark.active").bounding_box(), panes[1]
    assert pane["y"] < mark["y"] and mark["y"] + mark["height"] < pane["y"] + pane["height"]


@pytest.mark.parametrize("words, what", [
    ("u1", ["part", "U1"]), ("44444444", ["finding", "DRC-silk_overlap-44444444"])])
def test_the_list_does_not_lie_over_what_was_found_with_the_search(show, file, words, what):
    p = show(file, viewport={"width": 768, "height": 1024})
    p.click("#listing")
    assert p.locator("#findings").is_visible()
    p.fill("#search input", words)
    p.keyboard.press("Enter")
    assert selected(p) == what and not p.locator("#findings").is_visible()


@pytest.mark.parametrize("height, variant", [(700, ""), (400, "without radio")])
def test_every_tab_can_be_reached_and_the_answer_be_read_at_every_width(show, tmp_path, height, variant):
    r = review(variant=variant)
    r.project.name, r.board.rev = "a_board_with_quite_a_long_name", "2.0 beta"
    p = show(page.write(pagedata.make(r, pictures(), "v1.0", changes()), tmp_path / "long_review.html"))
    for width in (360, 390, 500, 561, 600, 701, 768, 900, 901, 1000, 1024, 1100, 1200, 1201, 1280, 1366, 1500):
        p.set_viewport_size({"width": width, "height": height})
        answer, search = p.locator("#verdict").bounding_box(), p.locator("#search").bounding_box()
        assert answer["x"] + answer["width"] <= search["x"] or answer["y"] + answer["height"] <= search["y"], width
        assert p.evaluate("""() => { const [name, rev] = [".brand h1", ".rev"].map(n => document.querySelector(n));
            return name.scrollWidth <= name.clientWidth || rev.clientWidth < 10; }"""), width   # the revision goes first
        assert p.locator(".tabs button").count() == 7
        for i in range(7):
            p.evaluate("i => document.querySelectorAll('.tabs button')[i].scrollIntoView()", i)
            tab, strip = p.locator(".tabs button").nth(i).bounding_box(), p.locator(".tabs").bounding_box()
            assert strip["x"] - 1 <= tab["x"], width
            assert tab["x"] + tab["width"] <= min(strip["x"] + strip["width"], width) + 1, width


def test_with_a_mouse_too_every_button_is_reached_in_a_narrow_window(show, file):
    p = show(file, "#finding=DRC-clearance-22222222", viewport={"width": 390, "height": 780})
    in_sight = """n => { const r = n.getBoundingClientRect(), y = r.y + r.height / 2;
        return [3, r.width / 2, r.width - 3].every(x => n.contains(document.elementFromPoint(r.x + x, y))); }"""
    more, tabs = p.locator("#about [data-id=more]"), p.locator(".tabs button")
    assert not more.evaluate(in_sight) and not tabs.last.evaluate(in_sight)
    for row, button in ((".acts", more), (".tabs", tabs.last)):
        p.hover(f"{row} >> nth=-1")
        p.mouse.wheel(0, 900)
        p.wait_for_function(f"n => ({in_sight})(n)", arg=button.element_handle())
    for i in range(6, 0, -1):                                                   # its neighbours are beside the open one
        tabs.nth(i).click()
        box, strip = tabs.nth(i - 1).bounding_box(), p.locator(".tabs").bounding_box()
        assert box["x"] + box["width"] > strip["x"] + 20


def test_the_focus_stays_where_the_hand_is(show, file):
    p = show(file)
    p.click("#layers")

    def press(control, *keys):
        p.locator(control).focus()
        for key in keys:
            p.keyboard.press(key)
        assert p.locator(control).evaluate("node => node === document.activeElement"), control

    press(".group .name >> nth=0", "Enter")
    press(".filter.low", "Enter")
    press("#findings input[type=checkbox]", "Space")
    press("#layer-list input >> nth=1", "Space")
    press("#layer-list button >> nth=1", "Enter")
    choose(p, "DRC-clearance-22222222")
    press("#about >> text=Accept", "Enter", "Escape")                           # a window was open meanwhile
    p.evaluate("window.kicadReview.openTab('parts')")
    press("#parts th button >> nth=2", "Enter")


def test_the_bar_at_the_bottom_takes_no_room_where_nothing_can_be_clicked_for_it(show, file):
    p = show(file)
    bar, tabs = p.locator("#about"), {"studies": False, "sheets": True, "parts": False, "board": True, "changes": False,
                                      "solid": True}
    for tab, there in tabs.items():
        p.evaluate("tab => window.kicadReview.openTab(tab)", tab)
        assert bar.is_visible() == there, tab
    p.evaluate("window.kicadReview.follow('#ref=U1')")
    for tab in tabs:
        p.evaluate("tab => window.kicadReview.openTab(tab)", tab)
        assert bar.is_visible() and "U1" in p.inner_text("#about h3"), tab
    p.click(".tabs >> text=Parts")
    p.locator("#about >> text=✕").press("Enter")
    assert not bar.is_visible() and p.evaluate("document.activeElement.textContent") == "Parts"


def test_the_focus_goes_with_the_steps_and_is_not_lost_by_a_sign_off(show, file):
    p = show(file)
    p.click(".finding >> nth=0")
    for key in ("ArrowDown", "ArrowDown", "j"):
        p.keyboard.press(key)
        assert p.locator(".finding.active").evaluate("row => row === document.activeElement"), key
    for button, place in (("#about >> text=Accept", "#about"), ("text=Sign off all 2", ".groups")):
        p.locator(button).press("Enter")                                        # the button is gone afterwards
        p.fill("[name=reason]", "Seen")
        p.fill("[name=by]", "Grace")
        p.locator("dialog footer .main").press("Enter")
        p.wait_for_selector("dialog", state="detached")
        assert p.locator(place).evaluate("box => box.contains(document.activeElement)"), button


# What has the focus: [has it a ring that nothing round it cuts off, and does nothing lie over it?, what it is]. Over a
# drawing the list of layers may lie.
FOCUS = """() => {
    const n = document.activeElement, r = n.getBoundingClientRect(), look = getComputedStyle(n);
    const by = parseFloat(look.outlineOffset) + parseFloat(look.outlineWidth);
    const fits = (from, to, start, room) => to - from > room || from > start - 1 && to < start + room + 1;
    const free = x => { const top = document.elementFromPoint(x, (r.top + r.bottom) / 2);
      return !top || n.contains(top) || top.contains(n); };
    let seen = look.outlineStyle === "solid", left = r.left, right = r.right;
    for (let box = n.parentElement; box && box !== document.body; box = box.parentElement) {
      if (getComputedStyle(box).overflow === "visible") continue;
      const b = box.getBoundingClientRect(), start = b.left + box.clientLeft;
      seen &&= fits(r.left - by, r.right + by, start, box.clientWidth)
        && fits(r.top - by, r.bottom + by, b.top + box.clientTop, box.clientHeight);
      left = Math.max(left, start);
      right = Math.min(right, start + box.clientWidth);
    }
    seen &&= n.matches(".view") || free(left + 5) && free(right - 5);
    return [n === document.body || seen, n.outerHTML.slice(0, 120)]; }"""


@pytest.mark.parametrize("width, height, font", [(1280, 700, ""), (390, 780, ""), (1280, 700, "monospace")])
def test_what_has_the_focus_can_be_seen(show, file, width, height, font):
    """Also with another font, in which a box with a tick stands higher in its line and the buttons need a second row."""
    p = show(file, "#finding=DRC-clearance-22222222", viewport={"width": width, "height": height})
    p.evaluate("font => font && document.documentElement.style.setProperty('--font', font)", font)
    p.click("#layers")
    now = "[...document.querySelectorAll('*')].indexOf(document.activeElement)"
    for tab in ("split", "solid", "studies", "parts", "changes"):
        p.evaluate("tab => window.kicadReview.openTab(tab)", tab)
        for key in ("Tab", "Shift+Tab"):                                        # once through the page and once back
            p.keyboard.press(key)
            been = set()
            while (stop := p.evaluate(now)) not in been:
                been.add(stop)
                seen, what = p.evaluate(FOCUS)
                assert seen, (tab, key, what)
                p.keyboard.press(key)
            assert len(been) > 20


def test_the_list_of_layers_covers_no_button_of_a_bar_with_two_rows(show, file):
    p = show(file, viewport={"width": 1280, "height": 700})
    p.evaluate("document.querySelector('#flat').style.setProperty('--left', '75%')")
    p.click("#layers")
    assert p.evaluate("""() => {
        const all = [...document.querySelectorAll("#board .bar button")].map(n => [n, n.getBoundingClientRect()]);
        return all.at(-1)[1].top > all[0][1].bottom && all.every(([n, r]) =>
          n.contains(document.elementFromPoint((r.left + r.right) / 2, (r.top + r.bottom) / 2))); }""")


def test_a_row_of_the_parts_list_is_never_hidden_under_the_head_of_the_table(show, tmp_path):
    r = review(findings=[], studies=[])
    r.parts += [m.Part(f"C{i}", f"{i}n", "C_0402") for i in range(1, 50)]
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "many_review.html"), "#tab=parts")
    p.locator("#parts tbody tr").last.focus()
    for _ in range(45):
        p.keyboard.press("Shift+Tab")
        seen, what = p.evaluate(FOCUS)
        assert seen and "<tr" in what, what


def test_everything_that_can_be_used_has_a_name(show, file):
    p = show(file, "#finding=DRC-clearance-22222222")
    for role, name in (("group", "Board: "), ("group", "Sheet: "), ("group", "Findings"), ("combobox", "Search"),
                       ("separator", "Room for the sheet and the board"), ("region", "What is selected")):
        assert p.get_by_role(role, name=name).count() == 1, name
    p.click("#layers")
    p.fill("#search input", "u1")
    for tab in ("split", "solid", "studies", "parts", "changes"):
        p.evaluate("tab => window.kicadReview.openTab(tab)", tab)
        nameless = p.evaluate("""() => {
            const name = n => n.getAttribute("aria-label") || (n.labels || [])[0]?.textContent || n.textContent;
            return [...document.querySelectorAll("button, input, select, [tabindex='0']")]
                .filter(n => n.offsetWidth && !/[a-z0-9]/i.test(name(n))).map(n => n.outerHTML); }""")
        assert nameless == []


def test_the_search_tells_which_line_is_marked(show, file):
    p = show(file)
    p.fill("#search input", "r")
    for key in ("ArrowDown", "ArrowDown", "ArrowUp"):
        p.keyboard.press(key)
        marked = p.get_attribute("#search input", "aria-activedescendant")
        assert p.get_attribute(f"#{marked}", "aria-selected") == "true"
        assert p.locator("#found [aria-selected=true]").count() == 1
    p.keyboard.press("Enter")
    assert selected(p) == ["part", "R2"] and not p.get_attribute("#search input", "aria-activedescendant")


def test_the_keys_of_the_search_do_nothing_while_its_field_is_empty(show, file):
    p = show(file)
    p.keyboard.press("/")
    for words in ("", "r1", ""):
        p.fill("#search input", words)
        p.keyboard.press("ArrowDown")
        assert bool(p.get_attribute("#search input", "aria-activedescendant")) == bool(words)
    p.keyboard.press("Enter")
    assert selected(p) is None


@pytest.mark.parametrize("width, more, side", [(1400, "ArrowRight", "width"), (800, "ArrowDown", "height")])
def test_the_bar_between_the_drawings_is_moved_with_the_keys_and_with_the_mouse(show, file, width, more, side):
    p = show(file, viewport={"width": width, "height": 860})
    bar, room = p.locator(".split-bar"), lambda: p.locator("#sheets").bounding_box()[side]
    before = room()
    bar.focus()
    p.keyboard.press(more)
    assert room() > before + 10 and int(bar.get_attribute("aria-valuenow")) == 53
    box, whole = bar.bounding_box(), p.locator("#flat").bounding_box()
    p.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    p.mouse.down()
    p.mouse.move(whole["x"] + whole["width"] * .3, whole["y"] + whole["height"] * .3, steps=4)
    p.mouse.up()
    assert room() == pytest.approx(whole[side] * .3, abs=6)


def test_escape_right_after_a_window_was_closed_is_for_the_page(show, file):
    """A browser says a moment later that a window is closed, and on a busy computer a key can come first."""
    p = show(file, "#finding=DRC-clearance-11111111")
    p.click("#saving")
    p.evaluate("""() => { document.querySelector("dialog footer button").click();
        document.body.dispatchEvent(new KeyboardEvent("keydown", {key: "Escape", bubbles: true})); }""")
    assert selected(p) is None


def test_escape_ends_one_thing_after_the_other(show, file):
    p = show(file, "#ref=U1")
    p.click("#layers")
    p.keyboard.press("m")
    left = [lambda: p.evaluate("document.body.dataset.tool") == "ruler", lambda: p.is_visible("#layer-list"),
            lambda: selected(p) == ["part", "U1"], lambda: p.is_visible("#findings")]
    for n in (4, 3, 2, 1, 1):                                                   # the findings beside the drawings stay
        assert [there() for there in left] == [False] * (4 - n) + [True] * n
        p.keyboard.press("Escape")


def test_the_word_about_the_place_of_a_note_goes_with_its_tool(show, file):
    p = show(file)
    for end in (lambda: p.keyboard.press("Escape"), lambda: click(p, "board", 38, 31)):
        p.click("#board >> text=Note")
        assert "Click the place" in p.inner_text("#toast")
        end()
        assert p.is_hidden("#toast")


def test_keys_together_with_ctrl_belong_to_the_browser(show, file):
    p = show(file)
    p.keyboard.press("Control+f")                                               # looks for a word in the page
    assert p.is_visible("#findings")
    p.keyboard.press("f")
    assert p.is_hidden("#findings")


def test_light_or_dark_and_the_list_are_kept(show, file):
    p = show(file, color_scheme="dark")
    assert not p.evaluate("document.documentElement.classList.contains('light')") and p.is_visible("#findings")
    p.click("#theme")
    p.click("#listing")
    p.reload()
    p.evaluate("window.kicadReview.ready.then(() => 1)")
    assert p.evaluate("document.documentElement.classList.contains('light')") and p.is_hidden("#findings")


@pytest.mark.parametrize("without", ["board", "schematic"])
def test_a_review_of_only_a_board_or_only_a_schematic(show, tmp_path, without):
    r = review(**{without: None, "studies": [], "findings": [], "parts": []})
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "one.html"))
    names = p.locator(".tabs button").all_inner_texts()
    assert "Side by side" not in names
    assert ("Board" in names, "Schematic" in names) == (without != "board", without != "schematic")


def test_a_teardrop_is_called_so_and_is_no_zone(show, tmp_path):
    r, drop = review(findings=[], studies=[]), [(44, 42), (52, 42), (52, 48), (44, 48)]
    r.board.zones.append(m.Zone("+3V3", "$teardrop_padvia$", ("F.Cu",), drop, [("F.Cu", drop)], True, teardrop=True))
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "drop_review.html"))
    p.mouse.move(*on(p, "board", 48, 45))
    assert p.inner_text("#board .readout").endswith("· teardrop · +3V3 · F.Cu")
    click(p, "board", 48, 45)
    assert "zone" not in p.inner_text("#about")
