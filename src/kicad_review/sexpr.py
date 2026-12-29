"""Fast iterative S-expression parser and geometry helpers for KiCad files."""

from __future__ import annotations

import math
import re
from typing import Any

_TOKEN_RE = re.compile(r'"(?:\\.|[^"\\])*"|\(|\)|[^\s()]+')


def parse_sexpr(text: str) -> list[Any]:
    """Parse a KiCad S-expression document into nested Python lists."""
    stack: list[list[Any]] = [[]]
    for tok in _TOKEN_RE.findall(text):
        if tok == "(":
            node: list[Any] = []
            stack[-1].append(node)
            stack.append(node)
        elif tok == ")":
            if len(stack) > 1:
                stack.pop()
        elif tok.startswith('"'):
            val = (
                tok[1:-1]
                .replace("\\n", "\n")
                .replace('\\"', '"')
                .replace("\\\\", "\\")
            )
            stack[-1].append(val)
        else:
            stack[-1].append(tok)
    return stack[0][0] if stack[0] else []


def child(node: list[Any], key: str) -> list[Any] | None:
    """Return the first direct child list whose tag equals key."""
    for item in node[1:]:
        if isinstance(item, list) and item and item[0] == key:
            return item
    return None


def children(node: list[Any], key: str) -> list[list[Any]]:
    """Return all direct child lists whose tag equals key."""
    return [item for item in node[1:] if isinstance(item, list) and item and item[0] == key]


def rd(val: float | str, digits: int = 2) -> int | float:
    """Round a numeric coordinate cleanly, stripping trailing .0."""
    v = round(float(val), digits)
    return int(v) if v == int(v) else v


def xform_pcb(fx: float, fy: float, fang_deg: float, px: float, py: float) -> tuple[float, float]:
    """Transform a footprint-local point (px, py) to PCB coordinates (Y-down)."""
    rad = math.radians(fang_deg)
    c, s = math.cos(rad), math.sin(rad)
    return fx + px * c + py * s, fy - px * s + py * c


def xform_sch(
    sx: float, sy: float, ang_deg: float, mirror: str, px: float, py: float
) -> tuple[float, float]:
    """Transform a KiCad lib_symbol point (Y-up) to schematic sheet coords (Y-down)."""
    rad = math.radians(ang_deg)
    c, s = math.cos(rad), math.sin(rad)
    rx = px * c - py * s
    ry = px * s + py * c
    if mirror == "x":
        ry = -ry
    elif mirror == "y":
        rx = -rx
    return sx + rx, sy - ry


def dp_simplify(pts: list[tuple[float, float]], eps: float = 0.12) -> list[tuple[float, float]]:
    """Iterative Douglas-Peucker polyline simplification."""
    n = len(pts)
    if n <= 4:
        return pts

    def _perp(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
        dx, dy = b[0] - a[0], b[1] - a[1]
        if dx == 0.0 and dy == 0.0:
            return math.hypot(p[0] - a[0], p[1] - a[1])
        t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy)
        t = max(0.0, min(1.0, t))
        return math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy))

    keep = [False] * n
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        i, j = stack.pop()
        max_d = 0.0
        idx = -1
        a, b = pts[i], pts[j]
        for k in range(i + 1, j):
            d = _perp(pts[k], a, b)
            if d > max_d:
                max_d = d
                idx = k
        if max_d > eps and idx != -1:
            keep[idx] = True
            stack.append((i, idx))
            stack.append((idx, j))
    return [pts[i] for i in range(n) if keep[i]]


def sample_arc(
    x1: float, y1: float, xm: float, ym: float, x2: float, y2: float, segments: int = 10
) -> list[tuple[float, float]]:
    """Sample a 3-point KiCad arc into polyline points (including endpoints)."""
    d = 2.0 * (x1 * (ym - y2) + xm * (y2 - y1) + x2 * (y1 - ym))
    if abs(d) < 1e-7:
        return [(x1, y1), (x2, y2)]
    ux = (
        (x1 * x1 + y1 * y1) * (ym - y2)
        + (xm * xm + ym * ym) * (y2 - y1)
        + (x2 * x2 + y2 * y2) * (y1 - ym)
    ) / d
    uy = (
        (x1 * x1 + y1 * y1) * (x2 - xm)
        + (xm * xm + ym * ym) * (x1 - x2)
        + (x2 * x2 + y2 * y2) * (xm - x1)
    ) / d
    r = math.hypot(x1 - ux, y1 - uy)
    a1 = math.atan2(y1 - uy, x1 - ux)
    am = math.atan2(ym - uy, xm - ux)
    a2 = math.atan2(y2 - uy, x2 - ux)

    def _norm(a: float) -> float:
        return a % (2.0 * math.pi)

    # Determine direction passing through midpoint
    ccw_m = _norm(am - a1)
    ccw_2 = _norm(a2 - a1)
    if ccw_m < ccw_2:
        sweep = ccw_2
    else:
        sweep = ccw_2 - 2.0 * math.pi
    pts = []
    for i in range(segments + 1):
        a = a1 + sweep * (i / segments)
        pts.append((ux + r * math.cos(a), uy + r * math.sin(a)))
    return pts
