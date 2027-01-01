// The board: KiCad's picture of every layer, and what is selected drawn over it from the data.

// KiCad's pictures leave out the areas with a rule (keep-outs) and the zones that were never filled: they are drawn here,
// as dashed outlines.
const isOutline = zone => !!zone[4] || !zone[3];

const board = {
  view: null, layers: [], shown: new Set(), top: -1, side: "front", lent: null, grid: null, last: null,
  marks: [],

  start(pane) {
    const B = D.board;
    this.view = new View(pane, {
      name: "Board", onclick: (px, py) => this.click(px, py), onhover: (px, py) => this.hover(px, py),
      onleave: () => { $("#board .readout").textContent = ""; }, onmove: () => this.place_marks(),
    });
    // From behind to the front: the plate, the copper, the holes, what is printed and drawn on top.
    const plate = B.outlines.concat(B.cutouts).map(outlinePath).join("");
    this.plate = s("path", {class: "plate", d: plate, transform: "scale(0.001)"});
    // The holes by the first and the last copper layer that they join: a buried one is not seen from the outside.
    const holes = {[[0, this.copper().at(-1)]]: B.holes.map(holePath)};
    for (const v of B.vias) (holes[[v[5], v[6]]] ||= []).push(shapePath(["c", v[1], v[2], v[4] / 2]));
    this.holes = Object.entries(holes).map(([ends, d]) => [ends.split(",").map(Number),
      s("path", {class: "holes", d: d.join(""), transform: "scale(0.001)"})]);
    this.layers = B.layers.map(([, , kind, , colour, picture], i) => {
      const node = picture >= 0 ? paint(D.pictures[picture]) : s("g");
      node.setAttribute("class", `layer ${kind}`);
      node.style.color = colour || "#9aa4b2";
      node.dataset.layer = i;
      return node;
    });
    for (const z of B.zones.filter(isOutline)) for (const i of z[2])
      this.layers[i].append(s("path", {class: "area", d: outlinePath(z[5]), transform: "scale(0.001)"}));
    this.hits();
    this.preset("front");
    this.view.all = joinBoxes([B.box, ...B.fps.filter(f => f[5].length).map(f => boxOf(f[5]))]);
    this.view.home();
    on("select", () => this.over());
    on("marks", () => this.make_marks());
  },

  // ---- layers
  which(test) { return D.board.layers.map((l, i) => i).filter(i => test(D.board.layers[i])); },
  copper() { return this.which(l => l[2] === "copper"); },

  // The layers that Front, Back and All stand for.
  usual(side) {
    return this.which(([, , kind, where]) => kind === "edge" || (kind === "copper" || kind === "silk")
      && (side === "all" || where === side));
  },

  preset(side) {
    const copper = this.copper();
    this.side = side;
    this.view.turn(side === "back");
    this.show(this.usual(side), side === "back" ? copper.at(-1) : copper[0]);
  },

  is_preset(side) {
    const usual = this.usual(side);
    return side === this.side && usual.length === this.shown.size && usual.every(i => this.shown.has(i));
  },

  // The layers as somebody wants them. What was only lent to a finding stays on then.
  show(layers, top = this.top) {
    if (this.lent) this.lent.hush();
    Object.assign(this, {shown: new Set(layers), top, lent: null});
    this.restack();
  },

  show_layer(i, yes = !this.shown.has(i)) {
    this.show(yes ? [...this.shown, i] : [...this.shown].filter(k => k !== i));
  },

  // The layer that a selection needs besides the ones that are shown, -1 if none: that of its first place, or else of its
  // first pad. One pad that can be seen is enough, and those that go through the board are seen from both sides.
  needed(sel, shown) {
    const {places, pins, parts} = sel || NOTHING, place = places.find(p => p[2] >= 0);
    const pads = pins.length ? pins.flatMap(p => this.pads_of(p)) : parts.flatMap(i => at.fpPads[D.parts[i].fp] || []);
    const on = place ? [place[2]] : pads.map(p => D.board.pads[p][3]).filter(layers => layers.length === 1).flat();
    return on.some(layer => shown.has(layer)) ? -1 : on[0] ?? -1;
  },

  // Shows the layer that a selection needs as long as it is selected, and nobody touches the layers.
  lend(sel) {
    const had = this.lent, layer = this.needed(sel, had ? had.shown : this.shown);
    if (layer === (had ? had.layer : -1)) return;
    if (had) {
      Object.assign(this, {shown: had.shown, top: had.top, lent: null});
      had.hush();
    }
    if (layer >= 0) {
      const hush = !this.view.pane.clientWidth ? () => {}      // no board is in sight
        : toast(`${layerName(layer)} is shown now, because this is on it.`);
      this.lent = {layer, hush, shown: this.shown, top: this.top};
      this.shown = new Set(this.shown).add(layer);
      if (this.copper().includes(layer)) this.top = layer;
    }
    this.restack();
  },

  // Puts the layers into the order in which they lie, seen from this side, the chosen copper layer on top of the copper.
  restack() {
    const back = this.view.flip, rank = i => {
      const [, , kind, where] = D.board.layers[i];
      if (kind === "copper") return i === this.top ? 100 : back ? 1 + i : 60 - i;
      if (this.lent && this.lent.layer === i) return 300;
      const near = where === (back ? "back" : "front"), order = ["mask", "paste", "adhesive", "silk", "fab", "courtyard"];
      const far = where && !near ? -50 : 200;
      return far + (order.indexOf(kind) + 1 || 10);
    };
    const order = this.layers.map((n, i) => i).filter(i => this.shown.has(i)).sort((a, b) => rank(a) - rank(b));
    const under = order.filter(i => rank(i) <= 100), above = order.filter(i => rank(i) > 100);
    const copper = this.copper(), holes = this.holes.filter(([[first, last]]) => !first && last === copper.at(-1)
      || copper.some(i => i >= first && i <= last && this.shown.has(i)));
    this.view.scene.replaceChildren(this.plate, ...under.map(i => this.layers[i]), ...holes.map(([, node]) => node),
      ...above.map(i => this.layers[i]));
    $("#board .simple").hidden = !order.some(i => (D.pictures[D.board.layers[i][5]] || {}).simple);
    this.over();
    emit("layers");
  },

  // ---- what is where
  hits() {
    const B = D.board, grid = this.grid = new Grid(1500);
    B.pads.forEach((p, i) => p[7].length && grid.add({kind: "pad", i, layers: p[3], rank: 0,
      box: joinBoxes(p[7].map(shapeBox)), far: (x, y) => Math.min(...p[7].map(q => toShape(x, y, q)))}));
    B.vias.forEach((v, i) => grid.add({kind: "via", i, rank: 1,
      layers: this.copper().filter(l => l >= Math.min(v[5], v[6]) && l <= Math.max(v[5], v[6])),
      box: shapeBox(["c", v[1], v[2], v[3] / 2]), far: (x, y) => toShape(x, y, ["c", v[1], v[2], v[3] / 2])}));
    B.tracks.forEach((t, i) => {
      const points = trackPoints(t);
      grid.add({kind: "track", i, layers: [t[1]], rank: 2, box: boxOf(points, t[2] / 2),
        far: (x, y) => toTrack(x, y, points, t[2])});
    });
    B.drawn.forEach((d, i) => d[2].length && grid.add({kind: "drawn", i, layers: [d[1]], rank: 3,
      box: joinBoxes(d[2].map(shapeBox)), far: (x, y) => Math.min(...d[2].map(q => toShape(x, y, q)))}));
    const [front, back] = ["front", "back"].map(side => this.which(l => l[3] === side));
    B.fps.forEach((f, i) => f[5].length > 5 && grid.add({kind: "body", i, layers: f[4] ? back : front, rank: 5,
      box: boxOf(f[5]), size: Math.hypot(boxOf(f[5])[2] - boxOf(f[5])[0], boxOf(f[5])[3] - boxOf(f[5])[1]),
      far: (x, y) => insideOf(x, y, f[5]) ? 0 : Infinity}));
    B.zones.forEach((z, i) => z[6].forEach(([layer, points]) => grid.add({kind: "zone", i, layers: [layer], rank: 7,
      box: boxOf(points), far: (x, y) => insideOf(x, y, points) ? 0 : Infinity})));
    B.zones.forEach((z, i) => isOutline(z) && grid.add({kind: "area", i, layers: z[2], rank: 8, box: boxOf(z[5]),
      far: (x, y) => insideOf(x, y, z[5]) ? 0 : Infinity}));
  },

  // Everything at a place, the likeliest first: copper that is hit (give or take a pixel), then the part whose body it is,
  // then copper that is only close by, then the pour.
  pick(x, y, reach) {
    const seen = i => this.shown.has(i), [side] = this.sides();
    const near = i => i === this.top ? 0 : D.board.layers[i][3] === side ? 1 : 2;
    return this.grid.near(x, y, reach).map(item => {
      const on = item.layers.filter(seen), far = on.length ? item.far(x, y) : Infinity;
      if (far > reach) return null;
      const depth = Math.min(...on.map(near));
      return {item, order: [item.rank < 5 && far > 0.3 * reach ? 6 : item.rank, depth, item.size || far]};
    }).filter(Boolean).sort((a, b) => a.order[0] - b.order[0] || a.order[1] - b.order[1] || a.order[2] - b.order[2])
      .map(found => found.item);
  },

  meaning(item) {
    const B = D.board;
    if (item.kind === "pad") {
      const [fp, number, net] = B.pads[item.i], part = B.fps[fp][0];
      return part >= 0 ? {kind: "pin", part, pin: number, net, pad: item.i} : net ? {kind: "net", net} : null;
    }
    if (item.kind === "body") return {kind: "part", parts: [B.fps[item.i][0]]};
    const net = {via: B.vias, track: B.tracks, drawn: B.drawn, zone: B.zones, area: B.zones}[item.kind][item.i][0];
    return net ? {kind: "net", net} : null;
  },

  words(item) {
    const B = D.board;
    if (item.kind === "pad") {
      const [fp, number, net, layers] = B.pads[item.i], part = D.parts[B.fps[fp][0]];
      const pin = part && part.pins.find(p => p[0] === number);
      return `${part ? part.ref || "(no reference)" : "?"} pad ${number || "?"}`
        + `${pin && pin[1] ? ` ${pin[1]}` : ""} · ${netShort(net)}`
        + (layers.length === 1 ? ` · ${layerName(layers[0])}` : "");
    }
    if (item.kind === "body") {
      const part = D.parts[B.fps[item.i][0]];
      return part ? `${part.ref || "(no reference)"} ${part.value}` : "";
    }
    if (item.kind === "via") {
      const v = B.vias[item.i];
      const kind = v[7] === "through" ? "" : `, ${v[7]} ${layerName(v[5])} to ${layerName(v[6])}`;
      return `via ${mm(v[3])} / ${mm(v[4])}${kind} · ${netShort(v[0])}`;
    }
    if (item.kind === "track") {
      const t = B.tracks[item.i];
      return `track ${mm(t[2])} · ${netShort(t[0])} · ${layerName(t[1])}`;
    }
    if (item.kind === "zone") {
      const [net, name, , filled] = B.zones[item.i], what = filled === 2 ? "teardrop" : `zone${name ? ` ${name}` : ""}`;
      return `${what} · ${netShort(net)} · ${layerName(item.layers[0])}`;
    }
    if (item.kind === "area") {
      const [net, name, layers, , no] = B.zones[item.i], called = name && ` ${name}`;
      const what = !no ? `zone${called}, not filled · ${netShort(net)}` : no === 1 ? `rule area${called}`
        : `keep-out${called}: no ${no.join(", ").replace("copperpour", "zone fills")}`;
      return `${what} · ${layers.length > 1 ? `${layers.length} layers` : layerName(layers[0])}`;
    }
    const [net, , , text] = B.drawn[item.i];
    return `copper ${text ? `text “${text}”` : "drawing"} · ${netShort(net)}`;
  },

  click(px, py) {
    if (S.tool === "ruler") ruler.click(...this.view.place(px, py), reachOf(this.view));
    else clickAt(this, "board", px, py);
  },

  hover(px, py) {
    const [x, y] = this.view.place(px, py), words = wordsAt(this, px, py);
    if (S.tool === "ruler") ruler.hover(x, y, reachOf(this.view));
    $("#board .readout").textContent = `x ${mm(x, 2)}  y ${mm(y, 2)} mm${words ? "  ·  " + words : ""}`;
  },

  // The side that is looked at, and the other one.
  sides() { return this.view.flip ? ["back", "front"] : ["front", "back"]; },

  // The side that something on these layers is on. What is on both or on none is on the side that is looked at.
  side_of(layers) {
    const [near, far] = this.sides(), on = layers.map(i => D.board.layers[i][3]);
    return on.includes(far) && !on.includes(near) ? far : near;
  },

  note_at(x, y, reach) {
    const item = this.pick(x, y, reach)[0];
    return {x, y, side: this.side_of(item ? item.layers : []), ...(item && this.meaning(item) || {})};
  },

  // ---- what is selected
  // The box round what a selection is about: its places here, else its pads, else its parts, else its nets. A place in
  // the middle of one of its parts stands for the whole part.
  box({places, pins, parts, nets}) {
    const fps = parts.map(i => D.parts[i].fp).filter(fp => fp >= 0), whole = fps.map(fp => this.fp_box(fp));
    const spots = places.filter(p => p[3] < 0).map(([x, y]) => {
      const n = fps.findIndex(fp => Math.hypot(...middle(this.body_box(fp)).map((v, i) => v - [x, y][i])) < 10);
      return whole[n] || [x, y, x, y];
    });
    const near = joinBoxes(spots.length ? spots : this.pad_boxes(pins.flatMap(p => this.pads_of(p))));
    if (near) return grown(near, 2000);
    return joinBoxes(whole.length || places.length ? whole : nets.flatMap(net => this.net_boxes(net)));
  },

  pad_boxes(pads) { return pads.flatMap(p => D.board.pads[p][7].map(shapeBox)); },

  body_box(fp) { const f = D.board.fps[fp]; return f[5].length ? boxOf(f[5]) : [f[1], f[2], f[1], f[2]]; },

  fp_box(fp) { return joinBoxes([this.body_box(fp), ...this.pad_boxes(at.fpPads[fp])]); },

  net_boxes(net) {
    const B = D.board, boxes = [...this.pad_boxes(at.netPads[net]),
      ...at.netTracks[net].map(i => boxOf(trackPoints(B.tracks[i]))),
      ...at.netVias[net].map(i => B.vias[i]).map(v => shapeBox(["c", v[1], v[2], v[3] / 2]))];
    return boxes.length ? boxes : at.netZones[net].map(i => boxOf(B.zones[i][5]));
  },

  pads_of([part, pin]) {
    const fp = D.parts[part].fp;
    return fp < 0 ? [] : at.fpPads[fp].filter(p => D.board.pads[p][1] === pin);
  },

  over() {
    const B = D.board, sel = S.sel, group = [], view = this.view;
    const colour = i => this.layers[i].style.color, seen = i => this.shown.has(i);
    const byLayer = new Map();
    const put = (layer, node) => { byLayer.has(layer) ? byLayer.get(layer).push(node) : byLayer.set(layer, [node]); };
    const {nets, parts, pins} = sel || NOTHING;
    const far = i => seen(i) ? "" : " far";                          // on a layer that is not shown: paler
    const pad = (p, extra = "") => {
      const layers = B.pads[p][3].filter(seen), layer = layers.includes(this.top) ? this.top : layers[0] ?? B.pads[p][3][0];
      if (layer !== undefined) put(layer,
        s("path", {class: `pad ${extra}${far(layer)}`, d: B.pads[p][7].map(shapePath).join("")}));
    };
    for (const net of nets) {
      for (const z of at.netZones[net].map(i => B.zones[i])) {
        z[6].forEach(([layer, points]) => seen(layer) && put(layer, s("path", {class: "pour", d: outlinePath(points)})));
        if (isOutline(z)) z[2].filter(seen).forEach(i => put(i, s("path", {class: "area", d: outlinePath(z[5])})));
      }
      const wide = new Map();
      at.netTracks[net].forEach(i => {
        const t = B.tracks[i], key = `${t[1]} ${t[2]}`;
        wide.set(key, (wide.get(key) || "") + trackPath(t));
      });
      wide.forEach((d, key) => {
        const [layer, width] = key.split(" ").map(Number);
        put(layer, s("path", {class: `track${far(layer)}`, d, "stroke-width": width}));
      });
      at.netDrawn[net].forEach(i => put(B.drawn[i][1],
        s("path", {class: far(B.drawn[i][1]).trim(), d: B.drawn[i][2].map(shapePath).join("")})));
      at.netVias[net].forEach(i => { const v = B.vias[i];
        put(1e6, s("path", {class: "via", d: shapePath(["c", v[1], v[2], v[3] / 2])})); });
      at.netPads[net].forEach(p => pad(p));
    }
    for (const part of parts) {
      const fp = D.parts[part].fp;
      if (fp < 0) continue;
      const f = B.fps[fp], b = this.fp_box(fp);
      group.push(s("path", {class: "body", d: f[5].length > 5 ? outlinePath(f[5]) : boxPath(b)}));
      if (sel.kind !== "pin") at.fpPads[fp].forEach(p => pad(p));
    }
    pins.flatMap(p => this.pads_of(p)).forEach(p => pad(p, "chosen"));
    const order = [...byLayer].sort(([a], [b]) => (a === this.top) - (b === this.top)
      || (view.flip ? a - b : b - a) * (a < 1e6 && b < 1e6) || a - b);
    const lit = order.map(([layer, nodes]) => s("g", {style: {color: layer < 1e6 ? colour(layer) : "#d9dee6"}}, nodes));
    const holes = nets.length ? s("path", {class: "holes", d: nets.flatMap(net => at.netVias[net].map(i => B.vias[i])
      .map(v => shapePath(["c", v[1], v[2], v[4] / 2]))).join("")}) : null;
    view.world.replaceChildren(...lit, ...(holes ? [holes] : []), ...group, ...ruler.nodes());
    view.pane.classList.toggle("dim", !!(lit.length || group.length));
    this.make_marks();
  },

  // ---- the marks of the findings: always the same size, the tip on the place
  make_marks() {
    const sel = S.sel || NOTHING, places = f => f.places.filter(p => p[3] < 0), spots = places(sel);
    this.marks = marksOf(places, true);
    this.marks.forEach(m => m.node.classList.toggle("far", this.is_hidden(m.layer)));
    this.line = sel.finding && spots.length === 2 ? {node: s("line", {class: "between"}), spots} : null;
    this.tag = this.label(sel);
    const chosen = this.marks.filter(m => m.chosen), others = this.marks.filter(m => !m.chosen);
    this.view.marks.replaceChildren(...[...others, this.line, this.tag, ...chosen].filter(Boolean).map(m => m.node));
    this.place_marks();
  },

  // Is a place on this layer out of sight? On the front and on the back any layer of that side is enough to see what lies
  // there.
  is_hidden(layer) {
    const side = i => D.board.layers[i][3];
    return layer >= 0 && !this.shown.has(layer)
      && !(["front", "back"].includes(side(layer)) && [...this.shown].some(i => side(i) === side(layer)));
  },

  mark_words({id, layer}) {
    const on = layer < 0 ? "" : `${layerName(layer)}${this.is_hidden(layer) ? ", not shown" : ""}  ·  `;
    return on + findingCalled(id).title;
  },

  // The name of the one part that is selected.
  label({kind, parts, pin}) {
    if (parts.length !== 1 || D.parts[parts[0]].fp < 0) return null;
    const text = D.parts[parts[0]].ref + (kind === "pin" ? `.${pin}` : ""), wide = 12 + 7.2 * text.length;
    return {wide, box: this.fp_box(D.parts[parts[0]].fp), node: s("g", {class: "tag"},
      s("rect", {width: wide, height: 18, rx: 4}), s("text", {x: 6, y: 13}, text))};
  },

  place_marks() {
    this.view.put(this.marks);
    if (this.line) {
      const [a, b] = this.line.spots.map(p => this.view.spot(p[0], p[1]));
      build(this.line.node, {x1: a[0], y1: a[1], x2: b[0], y2: b[1]}, []);
    }
    if (this.tag) this.place_tag();
    ruler.place();
  },

  // The name stands above the part or, if the chosen mark lies there, elsewhere round it, but always in sight.
  place_tag() {
    const {view} = this, {node, box, wide} = this.tag, [a, b] = [view.spot(box[0], box[1]), view.spot(box[2], box[3])];
    const [left, right] = [Math.min(a[0], b[0]), Math.max(a[0], b[0])], [top, bottom] = [a[1], b[1]];
    const seen = right > 0 && left < view.width && bottom > 0 && top < view.height;
    const marks = this.marks.filter(m => m.chosen).map(m => view.spot(m.x, m.y));
    const free = ([x, y]) => !marks.some(([mx, my]) => mx > x - 13 && mx < x + wide + 13 && my > y - 2 && my < y + 52);
    const spots = [[left, top - 22], [right - wide, top - 22], [left, bottom + 4], [right - wide, bottom + 4]]
      .map(([x, y]) => [clamp(x, 4, view.width - wide - 4), clamp(y, 4, view.height - 22)]);
    const [x, y] = spots.find(free) || spots[0];
    build(node, {display: seen ? "inline" : "none", transform: `translate(${x.toFixed(1)} ${y.toFixed(1)})`}, []);
  },
};

// Measures between two points. A click near a pad, a via, the end of a track or a corner of the board takes that point, and
// one farther along a track stays where it is, but belongs to that track.
const ruler = {
  from: null, to: null, fixed: false,

  snap(x, y, reach) {
    const B = D.board, points = [];
    for (const item of board.pick(x, y, reach * 1.6)) {
      if (item.kind === "pad") points.push([B.pads[item.i][5], B.pads[item.i][6], item]);
      if (item.kind === "via") points.push([B.vias[item.i][1], B.vias[item.i][2], item]);
      if (item.kind === "track") { const p = trackPoints(B.tracks[item.i]);
        points.push([p[0], p[1], item], [p.at(-2), p.at(-1), item]); }
      if (points.length && item.rank < 2) return points.at(-1);
    }
    for (const o of B.outlines.concat(B.cutouts)) for (let i = 0; i < o.length; i += 2) points.push([o[i], o[i + 1], null]);
    const best = points.map(p => [Math.hypot(p[0] - x, p[1] - y), p]).sort((a, b) => a[0] - b[0])[0];
    if (best && best[0] <= reach * 1.6) return best[1];
    return [x, y, board.pick(x, y, reach).find(item => item.kind === "track") || null];
  },

  click(x, y, reach) {
    const p = this.snap(x, y, reach);
    if (!this.from || this.fixed) Object.assign(this, {from: p, to: null, fixed: false});
    else Object.assign(this, {to: p, fixed: true});
    board.over();
    this.tell();
  },

  hover(x, y, reach) {
    if (!this.from || this.fixed) return;
    this.to = this.snap(x, y, reach);
    this.place();
    this.tell();
  },

  // Between the edges of the two items, if both ends are on copper.
  gap() {
    const [a, b] = [this.from[2], this.to[2]];
    if (!a || !b || a === b) return null;
    const line = item => {
      const B = D.board;
      if (item.kind === "track") { const p = trackPoints(B.tracks[item.i]); return [p, B.tracks[item.i][2] / 2]; }
      if (item.kind === "via") return [[B.vias[item.i][1], B.vias[item.i][2]], B.vias[item.i][3] / 2];
      return null;
    };
    const far = (item, points, r) => {                 // sampled finely enough for a reading with two decimals
      let best = Infinity;
      for (let i = 0; i < points.length; i += 2) {
        const [x0, y0] = [points[i], points[i + 1]], [x1, y1] = [points[i + 2] ?? x0, points[i + 3] ?? y0];
        const n = Math.ceil(Math.hypot(x1 - x0, y1 - y0) / 20) + 1;
        for (let k = 0; k <= n; k++) best = Math.min(best, item.far(x0 + (x1 - x0) * k / n, y0 + (y1 - y0) * k / n) - r);
      }
      return Math.max(0, best);
    };
    const shapes = item => D.board.pads[item.i][7];
    const edge = shape => shape[0] === "p" ? [[...shape.slice(1), shape[1], shape[2]], 0]
      : shape[0] === "o" ? [shape.slice(1, 5), shape[5] / 2] : [shape.slice(1, 3), shape[3]];
    const lines = item => line(item) ? [line(item)] : shapes(item).map(edge);
    return Math.min(...lines(a).map(([p, r]) => far(b, p, r)));
  },

  tell() {
    if (!this.from) { $("#board .measure").textContent = "Click the first point."; return; }
    const to = this.to || this.from, [dx, dy] = [to[0] - this.from[0], to[1] - this.from[1]], far = Math.hypot(dx, dy);
    if (!this.fixed && far * board.view.k < 1000) {                                  // the mouse is still at the first one
      $("#board .measure").textContent = "Click the second point.";
      return;
    }
    const gap = this.fixed ? this.gap() : null;
    $("#board .measure").textContent = `${mm(far)} mm   (x ${mm(Math.abs(dx))}, y ${mm(Math.abs(dy))})`
      + (gap === null ? "" : `   edge to edge ${mm(gap, 2)} mm`);
  },

  nodes() { return S.tool === "ruler" && this.from ? [this.line = s("path", {class: "ruler"})] : []; },

  place() {
    if (!this.line || !this.from) return;
    const to = this.to || this.from, k = 6 / board.view.k * 1000, [a, b] = [this.from, to];
    const cross = p => `M${p[0] - k} ${p[1]}H${p[0] + k}M${p[0]} ${p[1] - k}V${p[1] + k}`;
    this.line.setAttribute("d", `M${a[0]} ${a[1]}L${b[0]} ${b[1]}${cross(a)}${cross(b)}`);
  },

  stop() { Object.assign(this, {from: null, to: null, fixed: false, line: null}); board.over(); },
};
