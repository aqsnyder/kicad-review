// What is under the mouse: a grid over all items of a board or sheet, how far each is from a point, and what a click there
// selects. Lengths are micrometres.

class Grid {
  constructor(cell) { this.cell = cell; this.cells = new Map(); this.large = []; }

  // An item is {box: [x0, y0, x1, y1], ...}. Very large ones are kept apart, not in thousands of cells.
  add(item) {
    const [x0, y0, x1, y1] = item.box.map(v => Math.floor(v / this.cell));
    if ((x1 - x0 + 1) * (y1 - y0 + 1) > 600) { this.large.push(item); return; }
    for (let x = x0; x <= x1; x++) for (let y = y0; y <= y1; y++) {
      const key = x * 100003 + y;
      this.cells.has(key) ? this.cells.get(key).push(item) : this.cells.set(key, [item]);
    }
  }

  // Every item whose box is within `reach` of the point.
  near(x, y, reach = 0) {
    const found = new Set(), c = this.cell;
    for (let i = Math.floor((x - reach) / c); i <= Math.floor((x + reach) / c); i++)
      for (let j = Math.floor((y - reach) / c); j <= Math.floor((y + reach) / c); j++)
        for (const item of this.cells.get(i * 100003 + j) || []) found.add(item);
    this.large.forEach(item => found.add(item));
    return [...found].filter(({box: b}) => x >= b[0] - reach && x <= b[2] + reach && y >= b[1] - reach && y <= b[3] + reach);
  }
}

function boxOf(flat, grow = 0) {
  let [x0, y0, x1, y1] = [Infinity, Infinity, -Infinity, -Infinity];
  for (let i = 0; i < flat.length; i += 2) {
    x0 = Math.min(x0, flat[i]); x1 = Math.max(x1, flat[i]);
    y0 = Math.min(y0, flat[i + 1]); y1 = Math.max(y1, flat[i + 1]);
  }
  return [x0 - grow, y0 - grow, x1 + grow, y1 + grow];
}

const middle = b => [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2];
const grown = (b, by) => [b[0] - by, b[1] - by, b[2] + by, b[3] + by];
const joinBoxes = boxes => boxes.length ? boxes.reduce((a, b) =>
  [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[2], b[2]), Math.max(a[3], b[3])]) : null;

function shapeBox(shape) {
  const [kind, ...v] = shape;
  if (kind === "c") return [v[0] - v[2], v[1] - v[2], v[0] + v[2], v[1] + v[2]];
  return kind === "o" ? boxOf(v.slice(0, 4), v[4] / 2) : boxOf(v);
}

function toLine(x, y, x1, y1, x2, y2) {
  const [dx, dy] = [x2 - x1, y2 - y1], long = dx * dx + dy * dy;
  const t = long ? clamp(((x - x1) * dx + (y - y1) * dy) / long, 0, 1) : 0;
  return Math.hypot(x - x1 - t * dx, y - y1 - t * dy);
}

function insideOf(x, y, flat) {
  let inside = false;
  for (let i = 0, j = flat.length - 2; i < flat.length; j = i, i += 2) {
    const [ax, ay, bx, by] = [flat[i], flat[i + 1], flat[j], flat[j + 1]];
    if ((ay > y) !== (by > y) && x < (bx - ax) * (y - ay) / (by - ay) + ax) inside = !inside;
  }
  return inside;
}

function toOutline(x, y, flat) {
  if (insideOf(x, y, flat)) return 0;
  let best = Infinity;
  for (let i = 0, j = flat.length - 2; i < flat.length; j = i, i += 2)
    best = Math.min(best, toLine(x, y, flat[j], flat[j + 1], flat[i], flat[i + 1]));
  return best;
}

// How far a point is from a shape: 0 inside it.
function toShape(x, y, shape) {
  const [kind, ...v] = shape;
  if (kind === "c") return Math.max(0, Math.hypot(x - v[0], y - v[1]) - v[2]);
  return kind === "o" ? Math.max(0, toLine(x, y, ...v.slice(0, 4)) - v[4] / 2) : toOutline(x, y, v);
}

// The mark of a finding at one of its places: a drop of 23 pixels with its tip on the place, or a small disc.
function markOf(f, [x, y, layer], small = false) {
  const chosen = !!S.sel && S.sel.finding === f.id;
  return {x, y, layer, small, chosen, id: f.id,
    node: s("g", {class: `mark ${f.severity} ${f.status}${chosen ? " active" : ""}`}, small ? s("circle", {r: 4})
      : [s("path", {d: "M0 0C-2 -7 -8 -9 -8 -15A8 8 0 0 1 8 -15C8 -9 2 -7 0 0z"}),
        s("circle", {class: "dot", cy: -15, r: 3})])};
}

// The marks of a drawing. places: gives the places of a finding there, small: only the first of them gets a drop. The
// finding that is chosen shows more of its places. A selection that is no finding, a row of a study or a change, gets rings.
function marksOf(places, small = false) {
  const sel = S.sel || NOTHING, rings = sel.kind !== "place" ? [] : places(sel).slice(0, 1000).map(([x, y, layer]) =>
    ({x, y, layer, chosen: false, node: s("g", {class: "mark ring"}, s("circle", {r: 9}))}));
  return [...rings, ...marked().flatMap(f => places(f).slice(0, sel.finding === f.id ? 40 : 1)
    .map((p, i) => markOf(f, p, small && i > 0)))];
}

// The marks of findings at a point of the pane, the topmost first. The tip of a drop is left to what lies there, and rings
// are never hit.
function marksAt(view, marks, px, py) {
  return marks.filter(m => m.id).filter(m => {
    const [x, y] = view.spot(m.x, m.y), [dx, dy] = [px - x, py - y];
    return m.small ? Math.hypot(dx, dy) <= 4 : Math.hypot(dx, dy + 15) <= 9 || dy < -3 && dy > -15 && Math.abs(dx) < 5;
  }).reverse();
}

// What lies within 5 pixels is hit.
const reachOf = view => 5 / view.k * 1000;

// A click on a drawing, which is the board or the sheets, selects the topmost thing that lies there, and every further click
// at the same place the next one below. It begins anew when the drawing shows something else or something else is selected.
function clickAt(drawing, from, px, py) {
  const {view, last} = drawing, [x, y] = view.place(px, py), reach = reachOf(view);
  if (S.tool === "note") { S.tool = null; emit("tool"); emit("note", drawing.note_at(x, y, reach)); return; }
  const all = marksAt(view, drawing.marks, px, py).map(m => ({kind: "finding", finding: m.id}))
    .concat(drawing.pick(x, y, reach).map(item => drawing.meaning(item)).filter(Boolean))
    .filter((m, i, all) => all.findIndex(n => same(n, m)) === i);
  const seen = [view.k, ...view.at, drawing.side, drawing.now].join(" ");
  const again = last && last.sel === S.sel && last.seen === seen && Math.hypot(x - last.x, y - last.y) < reach;
  const n = again ? (last.n + 1) % Math.max(1, all.length) : 0, one = all[n] || null;
  if (one && one.kind === "open") sheets.open(one.sheet);
  else if (one && one.kind === "finding") selectFinding(one.finding, from);
  else select(one, from);
  drawing.last = {sel: S.sel, seen, x, y, n};
}

// What there is to read about the topmost thing. The mouse shows whether a click there does something.
function wordsAt(drawing, px, py) {
  const {view} = drawing, item = drawing.pick(...view.place(px, py), reachOf(view))[0];
  const mark = !S.tool && marksAt(view, drawing.marks, px, py)[0];
  view.pane.classList.toggle("over-item", !!(mark || item && drawing.meaning(item)));
  return mark ? drawing.mark_words(mark) : item ? drawing.words(item) : "";
}

// The points along an arc through three points, for measuring.
function arcPoints([ax, ay, bx, by, cx, cy]) {
  const d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by));
  if (Math.abs(d) < 1) return [ax, ay, cx, cy];
  const [a, b, c] = [ax * ax + ay * ay, bx * bx + by * by, cx * cx + cy * cy];
  const x = (a * (by - cy) + b * (cy - ay) + c * (ay - by)) / d, y = (a * (cx - bx) + b * (ax - cx) + c * (bx - ax)) / d;
  const r = Math.hypot(ax - x, ay - y), turn = 2 * Math.PI;
  const [from, middle, to] = [[ax, ay], [bx, by], [cx, cy]].map(p => Math.atan2(p[1] - y, p[0] - x));
  let sweep = ((to - from) % turn + turn) % turn;
  if (((middle - from) % turn + turn) % turn > sweep) sweep -= turn;
  const n = clamp(Math.ceil(Math.abs(sweep) * r / 200), 2, 90), out = [];
  for (let i = 0; i <= n; i++) out.push(x + r * Math.cos(from + sweep * i / n), y + r * Math.sin(from + sweep * i / n));
  return out;
}

// The way of a track as a list of points.
const trackPoints = t => t.length < 9 ? t.slice(3, 7) : arcPoints(t.slice(3));

function toTrack(x, y, points, width) {
  let best = Infinity;
  for (let i = 0; i + 3 < points.length; i += 2)
    best = Math.min(best, toLine(x, y, points[i], points[i + 1], points[i + 2], points[i + 3]));
  return Math.max(0, best - width / 2);
}
