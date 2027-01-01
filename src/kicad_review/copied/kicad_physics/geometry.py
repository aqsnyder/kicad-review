"""Where a pad or a via has no land, because nothing joins it on that layer.

This file is ours and not a copy. The copied board.py asks kicad-physics' geometry.py for one thing,
`drop_unused_lands`, which works there with shapely and numpy. kicad-review runs on Python alone, so the same rules are
written here without them; tests/test_copies.py compares the two where the sister tool is at hand.

Every piece of copper is one or more parts: a point, a line or an outline, and how far the copper goes beyond it. Two
pieces touch when their parts are closer than the sum of what goes beyond them.
"""
import math

from .board import Pad, Track, in_polygon

TOUCH = 1e-3            # mm: copper closer than a micron is touching
CELL = 2.0              # mm: the squares of the grid in which neighbours are looked for


def drop_unused_lands(board, loose):
    """Take off the lands that KiCad leaves out. `loose` is [(pad or via, layers, poured)]: the layers where its land is
    there only if something of its net joins it, and those of them where a pour does. What else joins it is a track
    that reaches its hole, or a pad or a via that touches it, and that one counts on every layer it crosses, as in
    KiCad 9 and 10 (KiCad 11 counts only the layers where they touch)."""
    for o, layers, _ in loose:
        o.bare = layers
    joined = {(id(o), layer) for o, _, poured in loose for layer in poured}
    nets = {o.net: ([], []) for o, *_ in loose}         # what may lose a land, and all that may join it
    for o, *_ in loose:
        nets[o.net][0].append(o)
    known = set(board.copper)
    for items, layers_of in ((board.tracks, lambda t: (t.layer,)), (board.all_pads(), lambda p: p.layers),
                             (board.vias, lambda v: board.layers_between(*v.layers) if set(v.layers) <= known else ())):
        for o in items:
            if o.net in nets:
                nets[o.net][1].append((o, layers_of(o)))
    for mine, others in nets.values():
        for layer in board.copper:
            for a, layers in _touching(mine, [x for x in others if layer in x[1]], layer):
                joined.update((id(a), q) for q in layers)
    for o, layers, _ in loose:
        o.bare = tuple(q for q in layers if (id(o), q) not in joined)


def _touching(mine, others, layer):
    """(one of `mine`, the layers of one of `others` that touches it on `layer`) for each two that do."""
    here = {id(o) for o, _ in others}
    grid, parts = {}, {}
    for o in mine:
        if id(o) in here:
            parts[id(o)] = _parts(o, layer)
            for cell in _cells(parts[id(o)]):
                grid.setdefault(cell, {})[id(o)] = o
    for b, layers in others if grid else ():
        its, near = parts.get(id(b)) or _parts(b, layer), {}
        for cell in _cells(its):
            near.update(grid.get(cell, ()))
        for key, a in near.items():
            if a is not b and _touch(parts[key], its):
                yield a, layers


def _parts(o, layer):
    """The copper of a track, a pad or a via on a layer: [(points, closed, how far it goes beyond them)]. Where a pad or
    a via has no land it is the wall of its hole."""
    if isinstance(o, Track):
        return [([(o.x1, o.y1), (o.x2, o.y2)], False, o.w / 2)]
    if not isinstance(o, Pad):
        return [([(o.x, o.y)], False, (o.drill if layer in o.bare else o.size) / 2)]
    w, h, shape = (*o.hole, "oval") if layer in o.bare else (o.w, o.h, o.shape)
    out = []
    if shape == "custom":
        out = [(list(q), True, g) for q, g in zip(o.polys, o.pgrow)] + [(list(q), False, g) for q, g in o.lines]
        shape = "circle" if o.anchor == "circle" else "rect"
        h = w if shape == "circle" else h
    r = min(w, h) / 2 if shape in ("circle", "oval") else min(o.rratio, 0.5) * min(w, h) if shape == "roundrect" else 0
    if shape == "circle":
        w = h = 2 * r
    a, b = w / 2 - r, h / 2 - r                       # half the sides of what is left without the round corners
    points = [(-a, -b), (a, -b), (a, b), (-a, b)] if min(a, b) > 1e-6 else [(-a, -b), (a, b)]
    c, s = math.cos(math.radians(o.angle)), math.sin(math.radians(o.angle))
    return out + [([(o.x + u * c + v * s, o.y - u * s + v * c) for u, v in points], len(points) > 2, r)]


def _cells(parts):
    for points, _, r in parts:
        r += TOUCH
        xs, ys = [x for x, _ in points], [y for _, y in points]
        for i in range(math.floor((min(xs) - r) / CELL), math.floor((max(xs) + r) / CELL) + 1):
            for j in range(math.floor((min(ys) - r) / CELL), math.floor((max(ys) + r) / CELL) + 1):
                yield i, j


def _touch(a, b):
    return any(_apart(p, p_closed, q, q_closed) <= r + s + TOUCH for p, p_closed, r in a for q, q_closed, s in b)


def _apart(p, p_closed, q, q_closed):
    """How far two points, lines or filled outlines are from each other: 0 if they cross or one lies in the other."""
    if p_closed and in_polygon(p, *q[0]) or q_closed and in_polygon(q, *p[0]):
        return 0.0
    return min(_sides_apart(a, b, c, d) for a, b in _sides(p, p_closed) for c, d in _sides(q, q_closed))


def _sides(points, closed):
    return zip(points, points[1:] + points[:1]) if closed else zip(points, points[1:] or points)


def _sides_apart(a, b, c, d):
    def turn(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    if turn(a, b, c) * turn(a, b, d) < 0 and turn(c, d, a) * turn(c, d, b) < 0:
        return 0.0
    return min(_to_side(a, c, d), _to_side(b, c, d), _to_side(c, a, b), _to_side(d, a, b))


def _to_side(p, a, b):
    """How far the point p is from the line from a to b."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    long = dx * dx + dy * dy
    t = min(1.0, max(0.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / long)) if long else 0.0
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)
