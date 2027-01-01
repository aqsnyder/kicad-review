// The schematic: KiCad's picture of one sheet at a time, and what is selected drawn over it from the data.

// A bus, what is on it, and the net class flag of an area stand for several nets: [what it is, [its nets]].
const bundleOf = row => Array.isArray(row.at(-1)) ? row.at(-1) : ["", []];

const sheets = {
  view: null, now: -1, marks: [],
  left: [],                                   // what was seen of each sheet when it was left, to come back to

  start(pane) {
    this.view = new View(pane, {
      name: "Sheet", onclick: (px, py) => clickAt(this, "sheets", px, py), near: 14, onmove: () => this.place_marks(),
      onhover: (px, py) => { $("#sheets .readout").textContent = wordsAt(this, px, py); },
      onleave: () => { $("#sheets .readout").textContent = ""; },
    });
    on("select", () => this.over());
    on("marks", () => this.make_marks());
    this.open(0);
  },

  open(i) {
    if (i === this.now || !D.sheets[i]) return;
    const {view} = this, sheet = D.sheets[i], picture = sheet.picture >= 0 ? D.pictures[sheet.picture] : null;
    if (this.now >= 0) this.left[this.now] = view.state;
    this.now = i;
    this.hits();
    view.scene.replaceChildren(s("rect", {class: "paper", width: sheet.size[0] / 1000, height: sheet.size[1] / 1000,
      fill: picture && picture.paper || "#f5f4ef"}), picture ? paint(picture) : "");
    view.all = [0, 0, ...sheet.size];
    this.left[i] ? view.back(this.left[i]) : view.home();
    $("#sheets .simple").hidden = !(picture && picture.simple);
    this.over();
    emit("sheet", i);
  },

  hits() {
    const sheet = D.sheets[this.now], grid = this.grid = new Grid(8000);
    const inside = b => (x, y) => Math.max(b[0] - x, x - b[2], b[1] - y, y - b[3], 0);
    const area = b => (b[2] - b[0]) * (b[3] - b[1]);
    sheet.syms.forEach((y, i) => {
      if (y[0] < 0) return;
      const b = boxOf(y.slice(2, 6));
      grid.add({kind: "symbol", i, rank: 4, box: b, far: inside(b), size: area(b)});
      y[6].forEach((pin, k) => grid.add({kind: "pin", i, k, rank: 0,
        box: [pin[2] - 700, pin[3] - 700, pin[2] + 700, pin[3] + 700],
        far: (x, z) => Math.max(0, Math.hypot(x - pin[2], z - pin[3]) - 700)}));
    });
    sheet.power.forEach((p, i) => { const b = boxOf(p.slice(2, 6));
      grid.add({kind: "power", i, rank: 1, box: b, far: inside(b)}); });
    sheet.labels.forEach((l, i) => { const b = boxOf(l.slice(3, 7));
      grid.add({kind: "label", i, rank: 1, box: b, far: inside(b)}); });
    sheet.wires.forEach((w, i) => grid.add({kind: "wire", i, rank: 2, box: boxOf(w.slice(1, 5)),
      far: (x, y) => toLine(x, y, w[1], w[2], w[3], w[4])}));
    sheet.boxes.forEach((o, i) => {
      const b = boxOf(o.slice(2, 6));
      grid.add({kind: "box", i, rank: 5, box: b, far: inside(b), size: area(b)});
      o[6].forEach((pin, k) => { const c = boxOf(pin.slice(2, 6));
        grid.add({kind: "entry", i, k, rank: 1, box: c, far: inside(c)}); });
    });
  },

  pick(x, y, reach) {
    return this.grid.near(x, y, reach).map(item => ({item, far: item.far(x, y)})).filter(({far}) => far <= reach)
      .sort((a, b) => (a.far > 0.3 * reach) - (b.far > 0.3 * reach) || a.item.rank - b.item.rank || a.far - b.far
        || (a.item.size || 0) - (b.item.size || 0)).map(f => f.item);
  },

  // What the data say about a power symbol, a label, a wire or a pin of a sheet's box. All of them begin with their net.
  row({kind, i, k}) {
    const {power, labels, wires, boxes} = D.sheets[this.now];
    return kind === "entry" ? boxes[i][6][k] : {power, label: labels, wire: wires}[kind][i];
  },

  meaning(item) {
    const sheet = D.sheets[this.now];
    if (item.kind === "symbol") return {kind: "part", parts: [sheet.syms[item.i][0]]};
    if (item.kind === "pin") {
      const y = sheet.syms[item.i], pin = y[6][item.k];
      return {kind: "pin", part: y[0], pin: pin[0], net: pin[1]};
    }
    if (item.kind === "box") return sheet.boxes[item.i][0] >= 0 ? {kind: "open", sheet: sheet.boxes[item.i][0]} : null;
    const row = this.row(item), [, nets] = bundleOf(row);
    return nets.length ? {kind: "place", title: this.words(item), nets} : row[0] ? {kind: "net", net: row[0]} : null;
  },

  words(item) {
    const sheet = D.sheets[this.now];
    if (item.kind === "symbol") { const p = D.parts[sheet.syms[item.i][0]]; return `${p.ref} ${p.value}`; }
    if (item.kind === "pin") {
      const y = sheet.syms[item.i], [number, net] = y[6][item.k], pin = pinOf(y[0], number);
      return `${D.parts[y[0]].ref} pin ${number}${pin && pin[1] ? ` ${pin[1]}` : ""} · ${netShort(net)}`;
    }
    if (item.kind === "box") {
      const [opens, name] = sheet.boxes[item.i];
      return `sheet ${name}: ${opens < 0 ? "its file is missing" : "click to open"}`;
    }
    const row = this.row(item), [name, nets] = bundleOf(row);
    return (name && `${name}, `) + (nets.length ? plural(nets.length, "net") : row[0] ? netShort(row[0]) : "no net found");
  },

  mark_words({id}) { return findingCalled(id).title; },

  note_at(x, y, reach) {
    const one = this.pick(x, y, reach).map(item => this.meaning(item)).find(m => m && m.kind !== "open");
    return {x, y, sheet: this.now, ...(one || {})};
  },

  // The sheets that show a selection, the one to open first of all: that of its first place, else those with its pins, else
  // those of its parts, else those of its nets.
  holding({places, pins, parts, nets}) {
    const uses = part => D.parts[part].syms, has = ([sheet, k], pin) => D.sheets[sheet].syms[k][6].some(p => p[0] === pin);
    const found = [places.map(p => p[3]).filter(i => i >= 0),
      pins.flatMap(([part, pin]) => uses(part).filter(use => has(use, pin)).map(use => use[0])),
      parts.flatMap(part => uses(part).map(use => use[0])).sort((a, b) => a - b),
      places.length ? [] : nets.flatMap(net => [...at.netSheets[net]]).sort((a, b) => a - b)];
    return [...new Set(found.find(some => some.length))];
  },

  // The box round what a selection is about on this sheet: its places, else its pins, else its parts, else its nets. A
  // place in one of its parts stands for the whole part if no pin is named.
  box({places, pins, parts, nets}) {
    const {syms, wires, power, labels, boxes} = D.sheets[this.now];
    const ends = test => syms.flatMap(y => y[6].filter(p => test(y[0], p)).map(([, , x, y]) => [x, y, x, y]));
    const whole = syms.filter(y => parts.includes(y[0])).map(y => boxOf(y.slice(2, 6)));
    const spots = places.filter(p => p[3] === this.now).map(([x, y]) =>
      !pins.length && whole.find(b => x >= b[0] && x <= b[2] && y >= b[1] && y <= b[3]) || [x, y, x, y]);
    const near = joinBoxes(spots.length ? spots : ends((part, [pin]) => pins.some(p => p[0] === part && p[1] === pin)));
    if (near) return grown(near, 8000);
    if (whole.length || places.length) return joinBoxes(whole);
    const on = (list, from) => list.filter(x => nets.includes(x[0])).map(x => boxOf(x.slice(from, from + 4)));
    return joinBoxes([...on(wires, 1), ...on(power, 2), ...on(labels, 3), ...on(boxes.flatMap(o => o[6]), 2),
      ...ends((part, [, net]) => nets.includes(net))]);
  },

  over() {
    if (this.now < 0) return;
    const sheet = D.sheets[this.now], sel = S.sel || NOTHING, nodes = [];
    const nets = new Set(sel.nets), parts = new Set(sel.parts), pins = new Set(sel.pins.map(p => p.join(" ")));
    const lit = row => nets.has(row[0]) || bundleOf(row)[1].some(net => nets.has(net));
    const wires = sheet.wires.filter(lit).map(w => `M${w[1]} ${w[2]}L${w[3]} ${w[4]}`).join("");
    const box = (flat, kind) => { const [x0, y0, x1, y1] = boxOf(flat, 500);
      nodes.push(s("rect", {class: kind, x: x0, y: y0, width: x1 - x0, height: y1 - y0, rx: 500})); };
    sheet.syms.forEach(y => { if (parts.has(y[0])) box(y.slice(2, 6), "part"); });
    if (wires) nodes.push(s("path", {class: "wire", d: wires}));
    sheet.labels.forEach(l => lit(l) && box(l.slice(3, 7), "label"));
    sheet.power.forEach(p => lit(p) && box(p.slice(2, 6), "label"));
    sheet.boxes.forEach(o => o[6].forEach(pin => lit(pin) && box(pin.slice(2, 6), "label")));
    sheet.syms.forEach(y => y[6].forEach(([number, net, x, z]) => {
      const chosen = pins.has(`${y[0]} ${number}`);
      if (chosen || nets.has(net)) nodes.push(s("circle", {class: chosen ? "pin chosen" : "pin", cx: x, cy: z, r: chosen
        ? 900 : 550}));
    }));
    this.view.world.replaceChildren(...nodes);
    this.view.pane.classList.toggle("dim", nodes.length > 0);
    this.make_marks();
  },

  // Findings that have a place on this sheet, or belong to a part of it.
  make_marks() {
    if (this.now < 0) return;
    const {syms} = D.sheets[this.now], corner = y => y && [y[4], y[3]];
    this.marks = marksOf(f => f.places.length ? f.places.filter(p => p[3] === this.now)
      : [corner(syms.find(y => f.parts.includes(y[0])))].filter(Boolean));
    this.view.marks.replaceChildren(...this.marks.map(m => m.node));
    this.place_marks();
  },

  place_marks() { this.view.put(this.marks); },
};
