"""Points along circles, arcs and curves, and the box round some points, in millimetres."""
import math

FINE = 0.005            # how far a chain of straight lines may be from the curve it stands for, as in KiCad
MOST = 10_000           # points of one curve. The largest circle that KiCad can hold needs 4,000, a damaged file millions


def circle(center, a, b=None, turn=0.0, start=0.0, sweep=math.tau, fine=FINE):
    """Points along a circle or an ellipse with the radii a and b, or a part of it. `turn` is where the first radius
    points, `sweep` how far the curve goes on from `start`; a closed one does not repeat its first point."""
    b = a if b is None else b
    n = math.ceil(min(MOST, abs(sweep) / math.sqrt(8 * min(fine / max(a, b, fine), 0.29)))) or 1
    cos, sin, out = math.cos(turn), math.sin(turn), []
    for i in range(n if abs(sweep) == math.tau else n + 1):
        t = start + sweep * i / n
        u, v = a * math.cos(t), b * math.sin(t)
        out.append((center[0] + u * cos - v * sin, center[1] + u * sin + v * cos))
    return out


def arc(start, mid, end, fine=FINE):
    """Points along the arc through three points."""
    (ax, ay), (bx, by), (cx, cy) = start, mid, end
    if start == end:                                    # all the way round, the middle point is opposite
        ring = circle(((ax + bx) / 2, (ay + by) / 2), math.dist(start, mid) / 2, start=math.atan2(ay - by, ax - bx),
                      fine=fine)
        return ring + ring[:1]
    bx, by, cx, cy = bx - ax, by - ay, cx - ax, cy - ay
    d = 2 * (bx * cy - by * cx)
    if abs(d) < 1e-9:                                   # a straight line
        return [start, end]
    b, c = bx * bx + by * by, cx * cx + cy * cy
    x, y = (cy * b - by * c) / d, (bx * c - cx * b) / d                 # the centre of its circle, seen from the start
    first = math.atan2(-y, -x)
    sweep = (math.atan2(cy - y, cx - x) - first) % math.tau
    if (math.atan2(by - y, bx - x) - first) % math.tau > sweep:         # the middle point is on the other way round
        sweep -= math.tau
    return [start, *circle((ax + x, ay + y), math.hypot(x, y), start=first, sweep=sweep, fine=fine)[1:-1], end]


def length(points):
    """How long a track is. One with three points is an arc, and counts along it."""
    if len(points) < 3:
        return math.dist(points[0], points[-1])
    (ax, ay), (bx, by), (cx, cy) = points
    a, b, c = math.dist((bx, by), (cx, cy)), math.dist((ax, ay), (cx, cy)), math.dist((ax, ay), (bx, by))
    area = abs((bx - ax) * (cy - ay) - (cx - ax) * (by - ay)) / 2
    if area < 1e-9:
        return a + c
    radius = a * b * c / (4 * area)
    return radius * 2 * (math.asin(min(1, a / 2 / radius)) + math.asin(min(1, c / 2 / radius)))


def bezier(points, fine=FINE):
    """Points along a cubic curve with four control points."""
    (ax, ay), (bx, by), (cx, cy), (dx, dy) = points
    bend = max(math.hypot(ax - 2 * bx + cx, ay - 2 * by + cy), math.hypot(bx - 2 * cx + dx, by - 2 * cy + dy))
    n = math.ceil(min(MOST, math.sqrt(0.75 * bend / fine))) or 1
    out = []
    for t in (i / n for i in range(n + 1)):
        k = (1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t ** 3
        out.append((k[0] * ax + k[1] * bx + k[2] * cx + k[3] * dx, k[0] * ay + k[1] * by + k[2] * cy + k[3] * dy))
    return out


def slot(x, y, width, height, angle):
    """The shape of a hole, as model.Pad.copper has its shapes."""
    if width == height:
        return "circle", x, y, width / 2
    half, turn = abs(width - height) / 2, math.radians(angle if width > height else angle + 90)
    dx, dy = half * math.cos(turn), -half * math.sin(turn)
    return "oval", x - dx, y - dy, x + dx, y + dy, min(width, height)


def box(points):
    """(x0, y0, x1, y1) round some points."""
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def middle(points):
    """The middle of the box round some points. Without any it is nowhere in particular."""
    x0, y0, x1, y1 = box(points or [(0.0, 0.0)])
    return (x0 + x1) / 2, (y0 + y1) / 2
