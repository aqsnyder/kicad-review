// A flat drawing that can be moved and zoomed: the board or a sheet.
//
// Places in the data are micrometres. `k` is how many pixels a millimetre takes, `at` the place in the middle of the pane:
// so what is seen does not depend on the size of the pane, and can be set while it is hidden. The picture is heavy (KiCad's
// drawing of a whole sheet or board), so while it moves only its finished image is moved, and it is drawn anew as soon as
// the hand rests. It reaches beyond the edge of the pane, so that there is something to see when it is pulled in. The
// `over` drawing (what is selected, the marks of the findings) is light and always sharp.

const REACH = 0.4;                          // how far the picture reaches beyond the pane, in parts of the pane
const REST = 110;                           // ms without a movement until it is drawn anew
const ROOM = 20;                            // pixels that stay free round what fills the pane

class View {
  constructor(pane, {name, onclick, onhover, onmove = () => {}, onleave = () => {}, near = 60}) {
    this.pane = pane;
    this.near = near;                       // pixels a mm takes at most when the view goes somewhere by itself
    this.all = [0, 0, 1e5, 1e5];            // the box round everything
    this.size = [0, 0];                     // of the pane, as it was seen last
    this.k = 4;
    this.at = [0, 0];
    this.flip = false;                      // seen from behind: x runs to the left
    this.goal = null;                       // {k, at} as long as it glides there
    this.aim = null;                        // what to do when the pane has another size, until a hand moves the drawing
    this.done = {k: 4, at: [0, 0]};         // how the picture was drawn
    this.scene = s("g");
    this.picture = s("svg", {class: "picture", "aria-hidden": "true"}, this.scene);
    this.world = s("g");                    // in micrometres
    this.marks = s("g");                    // in pixels
    this.over = s("svg", {class: "over", "aria-hidden": "true"}, this.world, this.marks);
    this.mouse = null;                      // where in the pane the mouse is
    Object.assign(this, {onmove, onhover});
    pane.append(this.picture, this.over);
    build(pane, {tabindex: 0, role: "group",
      "aria-label": `${name}: arrow keys to move, + and - to zoom, 0 to show all`}, []);
    this.listen(onclick, onleave);
    new ResizeObserver(() => { if (this.measure() && this.aim) this.aim(); }).observe(pane);
  }

  get width() { return this.size[0]; }
  get height() { return this.size[1]; }
  get sign() { return this.flip ? -1 : 1; }

  // From the data to the pane and back.
  spot(x, y, {k, at} = this) {
    return [this.width / 2 + this.sign * (x - at[0]) / 1000 * k, this.height / 2 + (y - at[1]) / 1000 * k];
  }

  place(px, py) {
    const {k, at, sign} = this;
    return [at[0] + sign * (px - this.width / 2) / k * 1000, at[1] + (py - this.height / 2) / k * 1000];
  }

  // Has the pane another size now, perhaps because it was opened a moment ago? A hidden one has none and keeps the last.
  measure() {
    const {clientWidth: w, clientHeight: h} = this.pane;
    if (!w || !h || w === this.width && h === this.height) return false;
    this.size = [w, h];
    this.draw();
    return true;
  }

  // What is seen, to come back to it.
  get state() { return {k: this.k, at: this.at, ...this.goal, aim: this.aim}; }

  back({k, at, aim}) {
    this.go(k, at, false);
    this.aim = aim;
    if (aim) this.aim();
  }

  // Shows all of it.
  home(glide = false) {
    this.aim = this.home;
    this.measure();
    this.go(Math.min(400, this.most(this.all)), middle(this.all), glide);
  }

  // Brings a box [x0, y0, x1, y1] into sight, large enough to be looked at. What can be seen well already stays where it is.
  reveal(box, glide = true) {
    if (!box) return;
    this.aim = () => this.reveal(box, false);
    this.measure();
    const {k} = this.goal || this, share = Math.max(...this.size.map((size, i) => (box[i + 2] - box[i]) / 1000 * k / size));
    const small = share < 1 / 6;            // of the pane
    if (this.sees(box) && (!small || k >= this.near)) return;
    this.go(Math.min(this.most(box), small ? Math.max(k, Math.min(this.near, k / 3 / share)) : k), middle(box), glide);
  }

  // What was clicked at this place stays in sight, also if the pane becomes smaller.
  keep(x, y) {
    if (this.aim === this.home) return;     // then all of it does
    this.aim = () => { if (!this.sees([x, y, x, y])) this.go((this.goal || this).k, [x, y], false); };
  }

  // Does a box lie in the pane, or will it when the view has come to where it glides?
  sees(box) {
    const {k, at} = this.goal || this, to = middle(box);
    return this.size.every((size, i) => Math.abs(to[i] - at[i]) + (box[i + 2] - box[i]) / 2 <= (size / 2 - 8) / k * 1000);
  }

  // The zoom with which a box fills the pane.
  most(box) {
    const fill = (size, long) => (size - 2 * ROOM) / Math.max(1, long) * 1000;
    return Math.max(0.2, Math.min(fill(this.width, box[2] - box[0]), fill(this.height, box[3] - box[1])));
  }

  go(k, at, glide = true) {
    cancelAnimationFrame(this.gliding);
    const goal = {k, at}, there = () => { Object.assign(this, goal, {goal: null}); this.draw(goal); };
    if (!glide || !this.pane.clientWidth || matchMedia("(prefers-reduced-motion: reduce)").matches) { there(); return; }
    this.goal = goal;
    const size = Math.min(...this.size), from = this.at, far = Math.hypot(at[0] - from[0], at[1] - from[1]) / 1000;
    const way = flight(size / this.k, size / k, far), begin = performance.now();
    const seen = t => {
      const [share, wide] = way.at(t);
      return {k: size / wide, at: [0, 1].map(i => from[i] + (at[i] - from[i]) * share)};
    };
    // Every picture takes time, so there are at most two new ones: one as it is seen from the highest point, which shows the
    // whole way, and one as it is seen at the end. Of those that fill the pane the sharpest is shown.
    const top = seen(way.top), step = now => {
      const t = clamp((now - begin) / way.time, 0, 1);
      if (t === 1) { there(); return; }
      Object.assign(this, seen(1 - (1 - t) ** 2));
      this.draw([this.done, goal, top].filter(p => this.fills(p)).sort((a, b) => b.k - a.k)[0] || this.done);
      this.gliding = requestAnimationFrame(step);
    };
    this.gliding = requestAnimationFrame(step);
  }

  // A hand has moved it: from now on it goes nowhere by itself.
  held() {
    cancelAnimationFrame(this.gliding);
    this.goal = this.aim = null;
    this.moved();
  }

  // The place under the hand stays there.
  zoom(factor, px = this.width / 2, py = this.height / 2) {
    const under = this.place(px, py), k = clamp(this.k * factor, 0.2, 2000);
    this.at = [0, 1].map(i => under[i] + (this.at[i] - under[i]) * this.k / k);
    this.k = k;
    this.held();
  }

  pan(dx, dy) {
    this.at = this.place(this.width / 2 - dx, this.height / 2 - dy);
    this.held();
  }

  turn(flip) {
    this.flip = flip;
    this.draw();
  }

  // A hand has moved it: the finished picture follows, and there is a new one when the hand rests, or at once if this one no
  // longer will do.
  moved() {
    clearTimeout(this.resting);
    const good = this.fills(this.done) && this.k < 4 * this.done.k;
    this.draw(good ? this.done : undefined);
    if (good) this.resting = setTimeout(() => this.draw(), REST);
  }

  // Does the picture fill the pane that was drawn as it is seen with `k` and `at`?
  fills({k, at}) {
    return this.size.every((size, i) => Math.abs(this.at[i] - at[i]) / 1000 <= size * ((0.5 + REACH) / k - 0.5 / this.k));
  }

  // Shows the picture as it is seen with `k` and `at`, moved and stretched to where it belongs now. The one that was shown
  // before only has to be moved.
  draw(as = {k: this.k, at: this.at}) {
    const [x, y] = this.spot(0, 0, as), z = this.k / as.k, now = this.spot(0, 0), {style} = this.picture;
    if (as !== this.done) {
      clearTimeout(this.resting);
      const [rx, ry] = this.size.map(v => v * REACH);
      Object.assign(style, {left: `${-rx}px`, top: `${-ry}px`, width: `${this.width + 2 * rx}px`,
        height: `${this.height + 2 * ry}px`, transformOrigin: `${rx}px ${ry}px`});
      this.scene.setAttribute("transform", `matrix(${this.sign * as.k} 0 0 ${as.k} ${x + rx} ${y + ry})`);
      this.done = as;
    }
    style.transform = `translate(${now[0] - x * z}px, ${now[1] - y * z}px) scale(${z})`;
    this.place_over();
  }

  place_over() {
    const k = this.k / 1000, [x, y] = this.spot(0, 0);
    this.world.setAttribute("transform", `matrix(${this.sign * k} 0 0 ${k} ${x} ${y})`);
    this.onmove(this);
  }

  // Puts marks {x, y, node} on their places. One that is out of sight is left out of the drawing: a browser that has left it
  // out by itself may forget to paint it when it comes back.
  put(marks) {
    for (const {x, y, node} of marks) {
      const [px, py] = this.spot(x, y);
      const seen = px > -20 && px < this.width + 20 && py > -20 && py < this.height + 40;
      node.setAttribute("display", seen ? "inline" : "none");
      if (seen) node.setAttribute("transform", `translate(${px.toFixed(1)} ${py.toFixed(1)})`);
    }
    this.look();
  }

  // Tells what the mouse is on. That changes also under a mouse that rests, when the drawing moves or shows something else.
  look() { if (this.mouse) this.onhover(...this.mouse); }

  listen(onclick, onleave) {
    const {pane} = this, down = new Map();
    let moved = 0, two = null;
    const spot = e => { const r = pane.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
    const both = () => {
      const [a, b] = [...down.values()];
      return {x: (a[0] + b[0]) / 2, y: (a[1] + b[1]) / 2, far: Math.max(10, Math.hypot(a[0] - b[0], a[1] - b[1]))};
    };
    pane.addEventListener("pointerdown", e => {
      if (e.button > 1) return;
      pane.setPointerCapture(e.pointerId);
      down.set(e.pointerId, spot(e));
      if (down.size === 1) moved = 0;
      two = down.size === 2 ? both() : null;
    });
    pane.addEventListener("pointermove", e => {
      const [px, py] = spot(e), last = down.get(e.pointerId);
      if (e.pointerType !== "touch") this.mouse = [px, py];
      if (!last) { this.look(); return; }
      down.set(e.pointerId, [px, py]);
      if (two && down.size === 2) {
        const now = both();
        this.pan(now.x - two.x, now.y - two.y);
        this.zoom(now.far / two.far, now.x, now.y);
        two = now;
        moved = 99;
      } else if (down.size === 1) {
        moved += Math.abs(px - last[0]) + Math.abs(py - last[1]);
        if (moved > 4) { pane.classList.add("moving"); this.pan(px - last[0], py - last[1]); }
      }
    });
    const up = e => {
      if (!down.delete(e.pointerId)) return;
      two = null;
      if (down.size) return;
      pane.classList.remove("moving");
      if (e.type !== "pointerup" || moved > 4) return;
      this.keep(...this.place(...spot(e)));
      onclick(...spot(e));
    };
    pane.addEventListener("pointerup", up);
    pane.addEventListener("pointercancel", up);
    pane.addEventListener("pointerleave", () => { if (!down.size) { this.mouse = null; onleave(); } });
    pane.addEventListener("wheel", e => {
      e.preventDefault();
      // As far as the wheel turned: one notch of a mouse is 100 and zooms by 1.16, a trackpad sends many small steps.
      // A pinch on a trackpad comes as a wheel with the control key, in steps ten times smaller.
      const step = e.deltaY * (e.deltaMode === 1 ? 33 : e.deltaMode === 2 ? 300 : 1);
      this.zoom(Math.exp(-clamp(step, -400, 400) * (e.ctrlKey ? 0.01 : 0.0015)), ...spot(e));
    }, {passive: false});
    let scale = 1;                                      // and in Safari on a Mac as a gesture, else the whole page grows
    pane.addEventListener("gesturestart", e => { e.preventDefault(); scale = 1; });
    pane.addEventListener("gesturechange", e => {
      e.preventDefault();
      if (!down.size) this.zoom(e.scale / scale, ...spot(e));     // fingers on a screen are in `down`
      scale = e.scale;
    });
    pane.addEventListener("keydown", e => {
      const step = {ArrowLeft: [60, 0], ArrowRight: [-60, 0], ArrowUp: [0, 60], ArrowDown: [0, -60]}[e.key];
      if (step) this.pan(...step);
      else if (e.key === "+" || e.key === "=") this.zoom(1.3);
      else if (e.key === "-") this.zoom(1 / 1.3);
      else return;
      e.preventDefault();
    });
  }
}

// The way from one view to another that is the smoothest to look at (van Wijk and Nuij, 2003): over a long distance it rises
// until both places can be seen, and comes down again. from, to: how much of the drawing is seen, far: how far it goes, all
// in mm. `at` tells for each part of the way how much of the distance is done and how much is seen, `top` is the part where
// the most is seen.
function flight(from, to, far) {
  far = Math.max(far, (from + to) / 1e4);
  const turn = (wide, way) => -Math.asinh((to * to - from * from + way * 4 * far * far) / (4 * wide * far));
  const [a, b] = [turn(from, 1), turn(to, -1)];
  return {time: Math.min(480, 160 + 80 * (b - a)), top: clamp(-a / (b - a), 0, 1), at: t => {
    const now = a + (b - a) * t;
    return [from / far / 2 * (Math.cosh(a) * Math.tanh(now) - Math.sinh(a)), from * Math.cosh(a) / Math.cosh(now)];
  }};
}
