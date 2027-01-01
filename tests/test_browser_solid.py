"""The board in space, in a real browser."""
import base64
import struct

import pytest
from sample import pictures, review
from test_browser import browser, file, selected, show    # noqa: F401  (fixtures)

from kicad_review import model as m
from kicad_review import page, pagedata


def walls(p):
    """Every wall of the board's edge and of its holes, seen from above: (x1, y1, x2, y2) in mm on the board."""
    p.click(".tabs >> text=3D")
    flat = p.evaluate("kicadReview.solid.walls.flatMap(w => [...w.places])")
    points = [(round(flat[i] + 40, 3), round(30 - flat[i + 1], 3)) for i in range(0, len(flat), 3)]
    return [(*points[i], *points[i + 1]) for i in range(0, len(points), 6)]


def pixel(p, side, x, y):
    """[red, green, blue, opacity] of the board's "top" or "bottom" at a place in mm."""
    return p.evaluate("""([side, x, y]) => {
        const {[side]: face, box} = kicadReview.solid, g = face.make();
        const at = (v, from) => Math.round((v - from) * face.scale);
        kicadReview.solid.dress({...face, make: () => g}, null);
        return [...g.getImageData(at(x, box[0]), at(y, box[1]), 1, 1).data]; }""", [side, x, y])


def lies(p):
    """Where right and up of the screen point to on the board, once it has stopped turning."""
    axes = p.evaluate("new Promise(done => requestAnimationFrame(() => done(kicadReview.solid.axes())))")
    return tuple([round(v, 3) + 0 for v in axes[name]] for name in ("right", "up"))


def test_a_half_hole_at_the_edge_is_open_to_the_outside(show, tmp_path):
    r = review()
    r.board.footprints[3].pads[0].hole = (10, 30, 3.2, 3.2, 0)                               # its middle lies on the edge
    some = walls(show(page.write(pagedata.make(r, pictures()), tmp_path / "x.html")))
    assert min(min(x1, x2) for x1, _, x2, _ in some) == 10, "a wall stands out of the board"
    left = sorted(sorted((y1, y2)) for x1, y1, x2, y2 in some if x1 == x2 == 10)
    assert left == [[10, pytest.approx(28.4, abs=.02)], [pytest.approx(31.6, abs=.02), 50]]
    round_the_hole = [w for w in some if 10 < w[0] < 11.7 and 28 < w[1] < 32]
    assert len(round_the_hole) in (13, 14) and max(w[0] for w in round_the_hole) == pytest.approx(11.6, abs=.01)


def test_a_hole_in_the_middle_keeps_its_whole_wall(show, file):
    some = walls(show(file))
    assert sum(12 < x < 16 and 12 < y < 16 for x, y, *_ in some) == 28 and len(some) == 28 + 4 + 4


def test_only_a_via_that_goes_through_the_whole_board_is_a_hole_in_it(show, tmp_path):
    r = review()
    r.board.vias += [m.Via("GND", 60, 20, .6, .3, "F.Cu", "B.Cu", "blind"),                 # some files have it so
                     m.Via("GND", 60, 30, .6, .3, "In1.Cu", "B.Cu", "blind")]
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "x.html"))
    p.click(".tabs >> text=3D")
    for side in "top", "bottom":
        assert [pixel(p, side, *at)[3] for at in ((30, 20), (60, 20), (50, 31), (60, 30))] == [0, 0, 255, 255], side


def test_a_part_that_is_not_fitted_is_only_an_outline(show, file, tmp_path):
    triangle = ["#808080", [0, 0, 0], [1, 1, 1], *(base64.b64encode(struct.pack(f"<{len(n)}H", *n)).decode()
                                                   for n in ([0, 0, 1, 1, 0, 1, 0, 1, 1], [0, 1, 2]))]
    shapes = {"models": [[triangle]], "missing": 0, "parts": [
        [fp, 0, [1, 0, 0, x, 0, 1, 0, y, 0, 0, 1, 0]] for fp, x, y in ((0, 20, 20), (1, 20, 40), (2, 40, 30))]}
    p = show(page.write(pagedata.make(review(), {**pictures(), "solid": shapes}), tmp_path / "x.html"))
    p.click(".tabs >> text=3D")
    assert p.evaluate("kicadReview.solid.parts.map(one => one.fp)") == [0, 2]                                # without R2
    assert p.inner_text(".said3d") == "1 part is not fitted: only the outline is drawn."
    assert pixel(p, "bottom", 18.4, 40.6) != pixel(p, "bottom", 17, 40.6)                       # the left side of R2
    assert pixel(p, "top", 18.4, 19.4) == pixel(p, "top", 17, 19.4)                             # R1 has its model instead
    r = review()
    r.parts[1].dnp = False
    p = show(page.write(pagedata.make(r, {**pictures(), "solid": shapes}), tmp_path / "x.html"))
    p.click(".tabs >> text=3D")
    assert p.evaluate("kicadReview.solid.parts.length") == 3 and not p.is_visible(".said3d")
    p = show(file)
    p.click(".tabs >> text=3D")
    assert p.inner_text(".said3d") == ("This page was built without 3D models: parts are drawn as outlines. "
                                       "1 part is not fitted: only the outline is drawn.")
    ground = p.evaluate("getComputedStyle(document.querySelector('.said3d')).backgroundColor")
    assert ground != "rgba(0, 0, 0, 0)", "it cannot be read where the board lies behind it"


def test_the_back_is_turned_over_as_in_kicad(show, file):
    p = show(file)
    p.click(".tabs >> text=3D")
    for side, right in ("Front", 1), ("Back", -1):
        p.click(f"#solid >> text={side}")
        assert lies(p) == ([right, 0, 0], [0, 1, 0]), side          # left and right change places, the top stays at the top


def test_a_part_of_the_other_side_turns_the_board_over(show, file):
    p = show(file)
    p.click(".tabs >> text=3D")
    p.click("#solid >> text=Front")
    assert lies(p) == ([1, 0, 0], [0, 1, 0])
    p.evaluate("kicadReview.selectPart(kicadReview.data.parts.findIndex(x => x.ref === 'R2'))")
    assert lies(p) == ([-1, 0, 0], [0, 1, 0])


def test_a_click_takes_only_what_is_on_the_side_that_is_seen(show, file):
    p = show(file)
    p.click(".tabs >> text=3D")
    for side, *found in ("Front", ["pin", "R1.1"], None), ("Back", None, ["pin", "R2.1"]):
        p.click(f"#solid >> text={side}")
        for what, y in zip(found, (20, 40)):
            p.evaluate("y => { const s = kicadReview.solid; s.at = [19 - s.middle[0], s.middle[1] - y, 0]; }", y)
            p.click("#solid canvas")                                                            # in its middle
            assert selected(p) == what, (side, y)


@pytest.mark.parametrize("width, height", [(1400, 860), (390, 1000)])
def test_the_whole_board_is_seen_at_first_and_stays_under_the_hand(show, tmp_path, width, height):
    r = review()
    r.board.outlines = [[(10, 10), (70, 10), (70, 70), (10, 70)]]                       # a square one is the widest
    p = show(page.write(pagedata.make(r, pictures()), tmp_path / "x.html"), viewport={"width": width, "height": height})
    p.click(".tabs >> text=3D")

    def seen(x, y):
        """Where a place on the front of the board (mm) lies in the window."""
        return p.evaluate("""([x, y]) => new Promise(done => requestAnimationFrame(() => {
            const s = kicadReview.solid, m = s.matrix(), box = s.canvas.getBoundingClientRect(), [cx, cy] = s.middle;
            const [a, b, far] = [0, 1, 3].map(i => m[i] * (x - cx) + m[4 + i] * (cy - y) + m[12 + i]);
            done([box.left + (1 + a / far) / 2 * box.width, box.top + (1 - b / far) / 2 * box.height]); }))""", [x, y])

    box = p.locator("#solid canvas").bounding_box()
    for side in "From the side", "Front":
        p.click(f"#solid >> text={side}")
        for x, y in [seen(*corner) for corner in r.board.outlines[0]]:
            assert 0 < x - box["x"] < box["width"] and 0 < y - box["y"] < box["height"], side
    p.mouse.click(*seen(19, 20))
    assert selected(p) == ["pin", "R1.1"]
    x, y = seen(19, 20)
    p.mouse.move(x, y)
    p.mouse.down(button="right")
    p.mouse.move(x + 60, y + 40)
    p.mouse.up(button="right")
    assert seen(19, 20) == pytest.approx([x + 60, y + 40], abs=1.5)


def test_the_board_turns_the_shorter_way(show, file):
    p = show(file)
    p.click(".tabs >> text=3D")
    p.evaluate("kicadReview.solid.spin = 6 * Math.PI + 0.3")
    p.click("#solid >> text=Front")
    assert p.evaluate("new Promise(done => requestAnimationFrame(() => done(kicadReview.solid.spin)))") == pytest.approx(
        6 * 3.14159265, abs=1e-6)


def test_what_a_simplified_drawing_says_is_printed_on_the_board(show, tmp_path):
    drawn = pictures()
    drawn["layers"]["F.SilkS"].update(simple=1, texts=[[40, 30, 6, 90, "center", "middle", 1, 0, 0, "layer", "R1\nJ22"]])
    p = show(page.write(pagedata.make(review(), drawn), tmp_path / "x.html"))
    p.click(".tabs >> text=3D")
    x0, y0, x1, y1 = p.evaluate("""() => {
        const {top, box} = kicadReview.solid, c = top.plain, silk = kicadReview.data.board.silk;
        const rgb = [1, 3, 5].map(i => parseInt(silk.slice(i, i + 2), 16)), px = c.getContext("2d").getImageData(
          0, 0, c.width, c.height).data, xs = [], ys = [];
        for (let i = 0; i < px.length; i += 4) if (rgb.every((v, k) => Math.abs(px[i + k] - v) < 3)) {
          xs.push(i / 4 % c.width / top.scale + box[0]); ys.push(Math.floor(i / 4 / c.width) / top.scale + box[1]); }
        return [Math.min, Math.max].flatMap(end => [xs, ys].map(v => v.reduce((a, b) => end(a, b)))); }""")
    assert x0 < 37 and x1 > 43 and y0 < 27 and y1 > 33                                  # two lines, upright
    assert (x0 + x1) / 2 == pytest.approx(40, abs=2)
