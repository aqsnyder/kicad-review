// The board in space, drawn with WebGL: its two faces as KiCad draws them, its edge and its holes, and the parts with the
// shapes of their 3D models, if KiCad had them when the page was built. A part without a model, or one that is not fitted,
// is only an outline on the board. Nothing is made up.
//
// Space is in millimetres: x to the right, y to the back, z up, the middle of the board's front at zero.

const MOST_PIXELS = 4096;

// The sides of an outline, each as x1, y1, x2, y2.
const sidesOf = flat => flat.flatMap((_, i) => i % 2 ? [] : [[flat.at(i - 2), flat.at(i - 1), flat[i], flat[i + 1]]]);

// A line cut where it crosses some outlines: the pieces for whose middle `stays` says yes.
function cutAt([x1, y1, x2, y2], outlines, stays) {
  const [dx, dy] = [x2 - x1, y2 - y1], cuts = [0, 1], at = t => [x1 + t * dx, y1 + t * dy];
  for (const [ax, ay, bx, by] of outlines.flatMap(sidesOf)) {
    const [ex, ey, fx, fy] = [bx - ax, by - ay, ax - x1, ay - y1], both = dx * ey - dy * ex;
    if (!both) continue;                                                                         // they run side by side
    const [t, u] = [(fx * ey - fy * ex) / both, (fx * dy - fy * dx) / both];
    if (t > 0 && t < 1 && u >= 0 && u <= 1) cuts.push(t);
  }
  cuts.sort((a, b) => a - b);
  return cuts.slice(1).map((t, i) => [t, cuts[i]]).filter(([t, before]) => t - before > 1e-6)
    .map(([t, before]) => [...at(before), ...at(t)])
    .filter(piece => stays((piece[0] + piece[2]) / 2, (piece[1] + piece[3]) / 2));
}

const fitted = fp => !D.parts[D.board.fps[fp][0]]?.dnp;          // also true for a footprint that is no part

const solid = {
  spin: 0.5, tilt: 0.95, far: 100, at: [0, 0, 0], ready: false,

  start(box) {
    this.canvas = h("canvas", {class: "space", tabindex: 0, "aria-label": "The board in space"});
    this.tag = h("div", {class: "tag3d", hidden: true});
    const absent = D.board.fps.filter((_, fp) => !fitted(fp)).length;
    this.said = h("p", {class: "said3d"}, D.solid ? D.solid.missing
      ? `KiCad gave no 3D model of ${plural(D.solid.missing, "part")}: only the outline is drawn. ` : ""
      : "This page was built without 3D models: parts are drawn as outlines. ",
      absent > 0 && `${plural(absent, "part is", "parts are")} not fitted: only the outline is drawn.`);
    const view = (name, spin, tilt) => h("button", {onclick: () => this.look(spin, tilt)}, name);
    box.append(h("div", {class: "bar"}, view("Front", 0, 0.0001), view("Back", Math.PI, Math.PI - 0.0001),
      view("From the side", 0.5, 0.95),
      D.solid && h("button", {"aria-pressed": true,
        onclick: e => { this.bare = !this.bare; e.target.setAttribute("aria-pressed", !this.bare); this.draw(); }}, "Parts"),
      h("span", {class: "quiet"}, matchMedia("(pointer: coarse)").matches ? "One finger turns, two fingers move and zoom"
        : "Drag to turn, drag with the right button or with shift to move, wheel to zoom"), h("span", {class: "gap"}),
      h("button", {onclick: () => fullScreen("solid"), title: "Full screen", "aria-label": "Full screen"}, "⛶")),
    h("div", {class: "room"}, this.canvas, this.tag, this.said));
    on("tab", name => { if (name === "solid") this.open(); });
    on("select", (sel, from) => { if (S.tab === "solid") this.show(sel, from); else this.old = true; });
    on("theme", () => this.draw());
    new ResizeObserver(() => this.draw()).observe(this.canvas);
    this.listen();
  },

  open() {
    if (!this.ready) {
      this.gl = this.canvas.getContext("webgl2", {antialias: true, alpha: true});
      if (!this.gl) { this.said.textContent = "This browser cannot draw in space (it has no WebGL 2)."; return; }
      this.build();
      this.ready = true;
      this.home();
    }
    if (this.old) { this.old = false; this.show(S.sel, ""); }
    this.draw();
  },

  // ---- what there is to draw
  build() {
    const {gl} = this, B = D.board, [x0, y0, x1, y1] = B.box.map(v => v / 1000);
    this.middle = [(x0 + x1) / 2, (y0 + y1) / 2];
    this.size = Math.max(x1 - x0, y1 - y0);
    this.thick = Math.max(0.2, B.thickness / 1000);
    this.box = [x0 - 1, y0 - 1, x1 + 1, y1 + 1];
    const program = (vertex, fragment) => {
      const p = gl.createProgram();
      for (const [kind, text] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, fragment]]) {
        const one = gl.createShader(kind);
        gl.shaderSource(one, "#version 300 es\nprecision highp float;\n" + text);
        gl.compileShader(one);
        gl.attachShader(p, one);
      }
      gl.linkProgram(p);
      if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
      return p;
    };
    this.faces = program(`in vec3 place; in vec2 spot; uniform mat4 view; out vec2 s;
      void main() { s = spot; gl_Position = view * vec4(place, 1.0); }`, `
      in vec2 s; uniform sampler2D face; uniform float light; out vec4 c;
      void main() { c = texture(face, s); if (c.a < 0.1) discard; c = vec4(c.rgb * light, c.a); }`);
    // A face of a body is lit by how it stands to the eye. Its direction comes from the triangle itself.
    this.bodies = program(`in vec3 place; uniform mat4 view, put; uniform vec3 from, step; out vec3 p;
      void main() { p = (put * vec4(from + place * step, 1.0)).xyz; gl_Position = view * vec4(p, 1.0); }`, `
      in vec3 p; uniform vec3 eye, colour; uniform float lit; out vec4 c;
      void main() {
        vec3 n = normalize(cross(dFdx(p), dFdy(p)));
        float a = abs(dot(n, normalize(eye - p))), b = 0.5 + 0.5 * abs(n.z);
        c = vec4(mix(colour, vec3(1.0, 0.8, 0.15), lit) * (0.35 + 0.45 * a + 0.25 * b), 1.0);
      }`);
    const there = (D.solid ? D.solid.parts : []).filter(([fp]) => fitted(fp));
    this.with = new Set(there.map(([fp]) => fp));
    this.top = this.face(false);
    this.bottom = this.face(true);
    this.walls = this.make_walls();
    const models = (D.solid ? D.solid.models : []).map(bodies => bodies.map(b => this.mesh(b))), [cx, cy] = this.middle;
    this.parts = there.map(([fp, model, m]) => ({fp, meshes: models[model],                               // y runs up here
      put: new Float32Array([m[0], -m[4], m[8], 0, m[1], -m[5], m[9], 0, m[2], -m[6], m[10], 0, m[3] - cx, cy - m[7], m[11],
        1])}));
  },

  // One side of the board as an image: the mask, the copper below it, what the mask leaves open, what is printed.
  face(back) {
    const B = D.board, [x0, y0, x1, y1] = this.box, scale = Math.min(48, MOST_PIXELS / Math.max(x1 - x0, y1 - y0));
    const make = () => {
      const c = document.createElement("canvas");
      c.width = Math.ceil((x1 - x0) * scale);
      c.height = Math.ceil((y1 - y0) * scale);
      const g = c.getContext("2d");
      g.scale(scale, scale);
      g.translate(-x0, -y0);
      g.lineCap = g.lineJoin = "round";
      return g;
    };
    const layer = name => { const l = B.layers.find(x => x[0] === (back ? "B." : "F.") + name); return l && l[5] >= 0
      ? D.pictures[l[5]] : null; };
    const g = make(), all = [x0, y0, x1 - x0, y1 - y0], tint = mix(B.mask, B.mask === "#e9ebee" ? "#000000" : "#ffffff",
      0.16);
    g.fillStyle = B.mask;
    g.fillRect(...all);
    flatPaint(g, layer("Cu"), tint);
    const mask = layer("Mask");
    if (mask) {
      flatPaint(g, mask, B.metal ? "#b9bdc2" : "#b7a271");              // what lies open: the board itself, or its metal
      const open = make(), window = make();
      flatPaint(open, layer("Cu"), /hal|hasl|sn|tin|silver|osp/i.test(B.finish) && !/au|gold|enig/i.test(B.finish)
        ? "#c9ccd0" : "#d8b04a");
      flatPaint(window, mask, "#000");
      open.globalCompositeOperation = "destination-in";
      open.resetTransform();
      open.drawImage(window.canvas, 0, 0);
      g.save();
      g.resetTransform();
      g.drawImage(open.canvas, 0, 0);
      g.restore();
    }
    flatPaint(g, layer("SilkS"), B.silk);
    const cut = make();                                                // what is board, without its holes
    const path = new Path2D(B.outlines.concat(B.cutouts).map(outlinePath).join("") || boxPath(B.box));
    const through = v => v[5] === 0 && v[6] === board.copper().at(-1);          // a file may call such a via blind
    const holes = new Path2D(B.holes.map(holePath).concat(B.vias.filter(v => v[4] >= 250 && through(v))
      .map(v => shapePath(["c", v[1], v[2], v[4] / 2]))).join(""));
    cut.scale(0.001, 0.001);
    cut.fill(path, "evenodd");
    cut.globalCompositeOperation = "destination-out";
    cut.fill(holes);
    g.globalCompositeOperation = "destination-in";
    g.resetTransform();
    g.drawImage(cut.canvas, 0, 0);
    g.globalCompositeOperation = "source-atop";
    const {gl} = this, z = back ? -this.thick : 0, [cx, cy] = this.middle;
    const corners = [[x0, y0, 0, 0], [x1, y0, 1, 0], [x0, y1, 0, 1],
      [x1, y1, 1, 1]].flatMap(([x, y, u, v]) => [x - cx, cy - y, z, u, v]);
    const buffer = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(corners), gl.STATIC_DRAW);
    const texture = gl.createTexture(), one = {back, buffer, texture, plain: g.canvas, scale, make};
    this.dress(one, null);
    return one;
  },

  // Puts the image on the board, with what is selected drawn over it.
  dress(face, sel) {
    const {gl} = this, B = D.board, g = face.make();
    g.save();
    g.resetTransform();
    g.drawImage(face.plain, 0, 0);
    g.restore();
    g.globalCompositeOperation = "source-atop";                      // only where there is board
    g.scale(0.001, 0.001);
    const outer = face.back ? board.copper().at(-1) : 0, lit = "#ffd84d";
    B.fps.forEach(([, , , , back, body], fp) => {                     // the outline of every part without a model
      if (!!back !== face.back || body.length < 6 || this.with.has(fp)) return;
      g.strokeStyle = "rgba(255, 255, 255, 0.35)";
      g.lineWidth = 60;
      g.stroke(new Path2D(outlinePath(body)));
    });
    if (sel) {
      g.fillStyle = g.strokeStyle = lit;
      const nets = sel.kind === "net" || sel.kind === "pin" ? [sel.net].filter(Boolean) : sel.nets || [];
      for (const net of nets) {
        for (const t of at.netTracks[net].map(i => B.tracks[i]).filter(t => t[1] === outer)) {
          g.lineWidth = t[2];
          g.stroke(new Path2D(trackPath(t)));
        }
        for (const p of at.netPads[net].map(i => B.pads[i]).filter(p => p[3].includes(outer)))
          g.fill(new Path2D(p[7].map(shapePath).join("")));
      }
      g.lineWidth = 120;
      for (const part of sel.parts || []) {
        const fp = D.parts[part].fp;
        if (fp < 0 || !!B.fps[fp][4] !== face.back) continue;
        const p = new Path2D(B.fps[fp][5].length > 5 ? outlinePath(B.fps[fp][5]) : boxPath(board.fp_box(fp)));
        g.globalAlpha = 0.25; g.fill(p); g.globalAlpha = 1; g.stroke(p);
      }
    }
    gl.bindTexture(gl.TEXTURE_2D, face.texture);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, g.canvas);
    gl.generateMipmap(gl.TEXTURE_2D);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    const sharp = gl.getExtension("EXT_texture_filter_anisotropic");
    if (sharp) gl.texParameteri(gl.TEXTURE_2D, sharp.TEXTURE_MAX_ANISOTROPY_EXT, 8);
  },

  // The edge of the board and the inside of its larger holes. Where they cross, at a half hole, each ends at the other.
  make_walls() {
    const B = D.board, [cx, cy] = this.middle, low = -this.thick, edge = [], metal = [];
    const lines = B.outlines.concat(B.cutouts), open = new Set();
    const wall = (to, [x1, y1, x2, y2]) => {
      const a = [x1 / 1000 - cx, cy - y1 / 1000], b = [x2 / 1000 - cx, cy - y2 / 1000];
      to.push(...a, 0, ...b, 0, ...a, low, ...b, 0, ...b, low, ...a, low);
    };
    const large = B.holes.filter(([, , w, height]) => Math.min(w, height) >= 600);
    const holes = large.map(([x, y, w, height, angle, plated]) => {
      const r = Math.min(w, height) / 2, half = Math.max(w, height) / 2 - r,
        a = (w > height ? angle : angle + 90) * Math.PI / 180, flat = [];
      for (let i = 0; i < 28; i++) {
        const turn = i / 28 * 2 * Math.PI, side = Math.cos(turn - a) >= 0 ? half : -half;
        flat.push(x + side * Math.cos(a) + r * Math.cos(turn), y - side * Math.sin(a) - r * Math.sin(turn));
      }
      return {flat, plated, over: side => toLine(x, y, ...side) < r + half};
    });
    const onBoard = (x, y) => lines.filter(o => insideOf(x, y, o)).length % 2;
    for (const side of lines.flatMap(sidesOf)) {
      const over = holes.filter(hole => hole.over(side));
      over.forEach(hole => open.add(hole));
      cutAt(side, over.map(hole => hole.flat), (x, y) => !over.some(hole => insideOf(x, y, hole.flat)))
        .forEach(piece => wall(edge, piece));
    }
    for (const hole of holes) for (const side of sidesOf(hole.flat))
      (open.has(hole) ? cutAt(side, lines, onBoard) : [side]).forEach(piece => wall(hole.plated ? metal : edge, piece));
    return [[edge, B.metal ? "#a9adb3" : "#a8935f"], [metal, "#c7a24a"]].filter(([list]) =>
      list.length).map(([list, colour]) =>
      this.body(new Float32Array(list), null, colour, [0, 0, 0], [1, 1, 1]));
  },

  body(places, order, colour, from, step) {
    const {gl} = this, buffer = gl.createBuffer(), numbers = order && gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    gl.bufferData(gl.ARRAY_BUFFER, places, gl.STATIC_DRAW);
    if (order) { gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, numbers);
      gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, order, gl.STATIC_DRAW); }
    return {buffer, numbers, places, order, from, step, count: order ? order.length : places.length / 3, colour: rgb(colour),
      kind: places instanceof Uint16Array ? gl.UNSIGNED_SHORT : gl.FLOAT, wide: order instanceof Uint32Array
        ? gl.UNSIGNED_INT : gl.UNSIGNED_SHORT};
  },

  // One body of a model: [colour, from, step, places, order], packed (see solid.py).
  mesh([colour, from, step, places, order]) {
    const raw = unpack64(places), list = unpack64(order);
    return this.body(new Uint16Array(raw.buffer), raw.length / 6 > 65535 ? new Uint32Array(list.buffer)
      : new Uint16Array(list.buffer), colour, from, step);
  },

  // ---- the eye
  eye() {
    const {spin, tilt, far, at: a} = this;
    return [a[0] + far * Math.sin(tilt) * Math.sin(spin), a[1] - far * Math.sin(tilt) * Math.cos(spin),
      a[2] + far * Math.cos(tilt)];
  },

  axes() {                                   // where right, up and away point to on the screen
    const {spin, tilt} = this;
    const away = [-Math.sin(tilt) * Math.sin(spin), Math.sin(tilt) * Math.cos(spin), -Math.cos(tilt)],
      right = [Math.cos(spin), Math.sin(spin), 0];
    const up = [right[1] * away[2] - right[2] * away[1], right[2] * away[0] - right[0] * away[2],
      right[0] * away[1] - right[1] * away[0]];
    return {right, up, away};
  },

  // How much of what is 1 mm away lies under a pixel. The tighter side of the pane decides, so that the board also fits into
  // a narrow window. A board that is turned needs more width than height.
  pixel() { return 2 * Math.tan(0.3) / Math.max(1, Math.min(this.canvas.clientWidth * 0.8, this.canvas.clientHeight)); },

  matrix() {
    const {right, up, away} = this.axes(), e = this.eye(), {clientWidth: w, clientHeight: height} = this.canvas;
    const pixel = this.pixel(), near = this.far / 50, most = this.far * 10 + this.size * 4,
      dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
    const rows = [[...right, -dot(right, e)], [...up, -dot(up, e)], [...away.map(v => -v), dot(away, e)], [0, 0, 0, 1]];
    const lens = [[2 / w / pixel, 0, 0, 0], [0, 2 / height / pixel, 0, 0],
      [0, 0, (most + near) / (near - most), 2 * most * near / (near - most)], [0, 0, -1, 0]];
    const out = new Float32Array(16);
    for (let r = 0; r < 4; r++) for (let c = 0; c < 4; c++) for (let i = 0; i < 4;
      i++) out[c * 4 + r] += lens[r][i] * rows[i][c];
    return out;
  },

  look(spin, tilt) {
    const turn = 2 * Math.PI, from = [this.spin, this.tilt], begin = performance.now(),
      quiet = matchMedia("(prefers-reduced-motion: reduce)").matches;
    spin += turn * Math.round((this.spin - spin) / turn);                                        // the shorter way round
    const step = now => {
      const t = quiet ? 1 : clamp((now - begin) / 300, 0, 1), e = 1 - (1 - t) ** 3;
      this.spin = from[0] + (spin - from[0]) * e;
      this.tilt = from[1] + (tilt - from[1]) * e;
      this.draw();
      if (t < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  },

  home() {
    this.at = [0, 0, -this.thick / 2];
    this.far = this.size * 2;
  },

  draw() {
    if (this.ready && !this.waiting) this.waiting = requestAnimationFrame(() => { this.waiting = null; this.paint(); });
  },

  paint() {
    const {gl, canvas} = this, dpr = Math.min(2, devicePixelRatio || 1),
      [w, height] = [canvas.clientWidth, canvas.clientHeight];
    if (!w || !height) return;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(height * dpr)) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(height * dpr);
    }
    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.enable(gl.DEPTH_TEST);
    const view = this.view = this.matrix(), eye = this.eye();
    gl.enable(gl.SAMPLE_ALPHA_TO_COVERAGE);                             // smooth edges of the faces
    gl.useProgram(this.faces);
    gl.uniformMatrix4fv(gl.getUniformLocation(this.faces, "view"), false, view);
    for (const face of [this.top, this.bottom]) {
      if (face.back ? eye[2] > -this.thick : eye[2] < 0) continue;     // seen from the other side
      gl.bindTexture(gl.TEXTURE_2D, face.texture);
      gl.uniform1f(gl.getUniformLocation(this.faces, "light"), 0.72 + 0.28 * Math.abs(Math.cos(this.tilt)));
      this.point(this.faces, face.buffer, [["place", 3, 0], ["spot", 2, 12]], 20, gl.FLOAT);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    }
    gl.disable(gl.SAMPLE_ALPHA_TO_COVERAGE);
    gl.useProgram(this.bodies);
    gl.uniformMatrix4fv(gl.getUniformLocation(this.bodies, "view"), false, view);
    gl.uniform3fv(gl.getUniformLocation(this.bodies, "eye"), eye);
    const chosen = new Set((S.sel && S.sel.parts || []).map(p => D.parts[p].fp));
    const spots = ["from", "step", "colour", "lit"].map(name => gl.getUniformLocation(this.bodies, name));
    const where = gl.getUniformLocation(this.bodies, "put"),
      here = new Float32Array([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]);
    const one = (m, lit, put) => {
      gl.uniformMatrix4fv(where, false, put);
      gl.uniform3fv(spots[0], m.from);
      gl.uniform3fv(spots[1], m.step);
      gl.uniform3fv(spots[2], m.colour);
      gl.uniform1f(spots[3], lit);
      this.point(this.bodies, m.buffer, [["place", 3, 0]], 0, m.kind);
      if (!m.numbers) { gl.drawArrays(gl.TRIANGLES, 0, m.count); return; }
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, m.numbers);
      gl.drawElements(gl.TRIANGLES, m.count, m.wide, 0);
    };
    this.walls.forEach(m => one(m, 0, here));
    if (!this.bare) this.parts.forEach(p => p.meshes.forEach(m => one(m, chosen.has(p.fp) ? 0.75 : 0, p.put)));
    this.name();
  },

  point(program, buffer, fields, stride, kind) {
    const {gl} = this;
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    for (const [name, size, from] of fields) {
      const i = gl.getAttribLocation(program, name);
      gl.enableVertexAttribArray(i);
      gl.vertexAttribPointer(i, size, kind, false, stride, from);
    }
  },

  // The name of the part that is selected, beside it.
  name() {
    const parts = S.sel && S.sel.parts || [], fp = parts.length === 1 ? D.parts[parts[0]].fp : -1;
    this.tag.hidden = fp < 0;
    if (fp < 0) return;
    const b = board.fp_box(fp), [cx, cy] = this.middle, back = D.board.fps[fp][4];
    const p = [(b[0] + b[2]) / 2000 - cx, cy - (b[1] + b[3]) / 2000, back ? -this.thick : 0, 1], v = this.view,
      on_screen = [0, 0, 0, 0];
    for (let r = 0; r < 4; r++) for (let c = 0; c < 4; c++) on_screen[r] += v[c * 4 + r] * p[c];
    this.tag.textContent = D.parts[parts[0]].ref;
    this.tag.style.setProperty("left", `${(on_screen[0] / on_screen[3] + 1) / 2 * this.canvas.clientWidth}px`);
    this.tag.style.setProperty("top", `${(1 - on_screen[1] / on_screen[3]) / 2 * this.canvas.clientHeight}px`);
  },

  show(sel, from) {
    if (!this.ready) return;
    this.dress(this.top, sel);
    this.dress(this.bottom, sel);
    const box = sel && from !== "solid" ? board.box(sel) : null;
    if (box) {
      const [cx, cy] = this.middle, part = (sel.parts || [])[0], fp = part === undefined ? -1 : D.parts[part].fp;
      this.at = [(box[0] + box[2]) / 2000 - cx, cy - (box[1] + box[3]) / 2000, 0];
      this.far = Math.min(this.far, Math.max(this.size * 0.5, (box[2] - box[0] + box[3] - box[1]) / 1000 * 3));
      if (fp >= 0 && !!D.board.fps[fp][4] !== this.tilt > Math.PI / 2) {       // turned over like the page of a book
        this.tilt = Math.PI - this.tilt;
        this.spin += Math.PI;
      }
    }
    this.draw();
  },

  // ---- the hand
  listen() {
    const c = this.canvas, down = new Map();
    let moved = 0, two = null;
    const spot = e => { const r = c.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
    const both = () => { const [a, b] = [...down.values()]; return {x: (a[0] + b[0]) / 2, y: (a[1] + b[1]) / 2,
      far: Math.max(10, Math.hypot(a[0] - b[0], a[1] - b[1]))}; };
    c.addEventListener("contextmenu", e => e.preventDefault());
    c.addEventListener("pointerdown", e => {
      c.setPointerCapture(e.pointerId);
      down.set(e.pointerId, spot(e));
      if (down.size === 1) moved = 0;
      two = down.size === 2 ? both() : null;
    });
    c.addEventListener("pointermove", e => {
      const last = down.get(e.pointerId), now = spot(e);
      if (!last) return;
      down.set(e.pointerId, now);
      const [dx, dy] = [now[0] - last[0], now[1] - last[1]];
      moved += Math.abs(dx) + Math.abs(dy);
      if (two && down.size === 2) {
        const next = both();
        this.slide(next.x - two.x, next.y - two.y);
        this.near(two.far / next.far);
        two = next;
      } else if (down.size === 1 && moved > 4) {
        if (e.shiftKey || e.buttons & 6) this.slide(dx, dy); else this.turn(dx, dy);
      }
      this.draw();
    });
    const up = e => {
      if (!down.delete(e.pointerId)) return;
      two = null;
      if (e.type === "pointerup" && !down.size && moved <= 4 && e.button === 0) this.click(...spot(e));
    };
    c.addEventListener("pointerup", up);
    c.addEventListener("pointercancel", up);
    c.addEventListener("wheel", e => {
      e.preventDefault();
      this.near(Math.exp(clamp(e.deltaY * (e.deltaMode === 1 ? 33 : 1), -400, 400) * (e.ctrlKey ? 0.01 : 0.0015)));
      this.draw();
    }, {passive: false});
    let scale = 1;                                      // a pinch in Safari on a Mac, see View.listen
    c.addEventListener("gesturestart", e => { e.preventDefault(); scale = 1; });
    c.addEventListener("gesturechange", e => {
      e.preventDefault();
      if (!down.size) this.near(scale / e.scale);
      scale = e.scale;
      this.draw();
    });
    c.addEventListener("keydown", e => {
      const step = {ArrowLeft: [30, 0], ArrowRight: [-30, 0], ArrowUp: [0, 30], ArrowDown: [0, -30]}[e.key];
      if (step) e.shiftKey ? this.slide(...step) : this.turn(...step);
      else if (e.key === "+" || e.key === "=") this.near(1 / 1.3);
      else if (e.key === "-") this.near(1.3);
      else if (e.key === "0") this.home();
      else return;
      e.preventDefault();
      this.draw();
    });
  },

  near(factor) { this.far = clamp(this.far * factor, 2, this.size * 12); },
  turn(dx, dy) { this.spin -= dx * 0.008; this.tilt = clamp(this.tilt - dy * 0.008, 0.0001, Math.PI - 0.0001); },
  slide(dx, dy) {
    const {right, up} = this.axes(), k = this.far * this.pixel();
    this.at = this.at.map((v, i) => v - right[i] * dx * k + up[i] * dy * k);
  },

  // What is under a point of the screen: the nearest body of a part, or what lies on the board there.
  click(px, py) {
    const {right, up, away} = this.axes(), e = this.eye(), {clientWidth: w, clientHeight: height} = this.canvas;
    const [u, v] = [px - w / 2, height / 2 - py].map(far => far * this.pixel());
    const way = away.map((a, i) => a + right[i] * u + up[i] * v);
    let best = Infinity, found = null;
    for (const part of this.bare ? [] : this.parts) {                  // the line in the frame of the part
      const back = v => [0, 1, 2].map(c => v[0] * part.put[c * 4] + v[1] * part.put[c * 4 + 1] + v[2] * part.put[c * 4 + 2]);
      const [from, along] = [back(e.map((v, i) => v - part.put[12 + i])), back(way)];
      for (const m of part.meshes) {
        const far = this.hit(m, from, along);
        if (far < best) { best = far; found = {kind: "part", parts: [D.board.fps[part.fp][0]]}; }
      }
    }
    const back = e[2] < 0, z = back ? -this.thick : 0, plane = (z - e[2]) / way[2];
    if (plane > 0 && plane < best) {
      const [cx, cy] = this.middle, x = (e[0] + way[0] * plane + cx) * 1000, y = (cy - e[1] - way[1] * plane) * 1000;
      const outer = back ? board.copper().at(-1) : 0, reach = this.far * 8;
      const item = board.grid.near(x, y, reach).filter(o => o.kind !== "zone" && o.layers.includes(outer))
        .map(o => ({o, far: o.far(x, y)})).filter(o => o.far <= reach).sort((a, b) => a.o.rank - b.o.rank
          || (a.o.size || a.far) - (b.o.size || b.far))[0];
      found = item ? board.meaning(item.o) : null;
    }
    select(found && !(found.kind === "part" && found.parts[0] < 0) ? found : null, "solid");
  },

  // How far a line from `e` runs until it meets a body.
  hit(m, e, way) {
    const p = m.places, [fx, fy, fz] = m.from, [sx, sy, sz] = m.step, n = m.count;
    if (m.box ||= this.around(m)) {                                    // past its box: no need to look at the triangles
      let near = 0, far = Infinity;
      for (let i = 0; i < 3; i++) {
        const [a, b] = [(m.box[i] - e[i]) / way[i], (m.box[i + 3] - e[i]) / way[i]];
        near = Math.max(near, Math.min(a, b));
        far = Math.min(far, Math.max(a, b));
      }
      if (near > far) return Infinity;
    }
    let best = Infinity;
    for (let i = 0; i < n; i += 3) {
      const [a, b, c] = m.order ? [m.order[i] * 3, m.order[i + 1] * 3, m.order[i + 2] * 3] : [i * 3, i * 3 + 3, i * 3 + 6];
      const ax = fx + p[a] * sx, ay = fy + p[a + 1] * sy, az = fz + p[a + 2] * sz;
      const ux = fx + p[b] * sx - ax, uy = fy + p[b + 1] * sy - ay, uz = fz + p[b + 2] * sz - az;
      const vx = fx + p[c] * sx - ax, vy = fy + p[c + 1] * sy - ay, vz = fz + p[c + 2] * sz - az;
      const qx = way[1] * vz - way[2] * vy, qy = way[2] * vx - way[0] * vz, qz = way[0] * vy - way[1] * vx,
        d = ux * qx + uy * qy + uz * qz;
      if (Math.abs(d) < 1e-12) continue;
      const tx = e[0] - ax, ty = e[1] - ay, tz = e[2] - az, u = (tx * qx + ty * qy + tz * qz) / d;
      if (u < 0 || u > 1) continue;
      const rx = ty * uz - tz * uy, ry = tz * ux - tx * uz, rz = tx * uy - ty * ux,
        w = (way[0] * rx + way[1] * ry + way[2] * rz) / d;
      if (w < 0 || u + w > 1) continue;
      const far = (vx * rx + vy * ry + vz * rz) / d;
      if (far > 0 && far < best) best = far;
    }
    return best;
  },

  around(m) {
    const low = [Infinity, Infinity, Infinity], high = [-Infinity, -Infinity, -Infinity];
    for (let i = 0; i < m.places.length; i++) {
      const v = m.from[i % 3] + m.places[i] * m.step[i % 3];
      if (v < low[i % 3]) low[i % 3] = v;
      if (v > high[i % 3]) high[i % 3] = v;
    }
    return [...low, ...high];
  },
};

const rgb = hex => [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255);
const mix = (a, b, share) => "#" + rgb(a).map((v, i) =>
  Math.round((v + (rgb(b)[i] - v) * share) * 255).toString(16).padStart(2, "0")).join("");

// One of KiCad's pictures, if there is one, in one colour on a canvas.
function flatPaint(g, picture, colour) {
  if (!picture) return;
  g.fillStyle = g.strokeStyle = colour;
  for (const [style, d] of picture.runs) {
    const [fill, , line, , width, , kind] = picture.styles[style], path = new Path2D(d);
    if (fill !== "none") g.fill(path, /evenodd/.test(kind) ? "evenodd" : "nonzero");
    if (line !== "none") { g.lineWidth = width / 1000; g.stroke(path); }
  }
  for (const text of picture.texts || []) {
    const [x, y, size, angle, align, , bold, italic, mirror] = text;
    g.save();
    g.translate(x, y);
    g.rotate(-angle * Math.PI / 180);
    if (mirror) g.scale(-1, 1);
    g.font = `${italic ? "italic " : ""}${bold ? "bold " : ""}${size * 1.35}px sans-serif`;
    g.textAlign = align;
    for (const [line, at] of textLines(text)) g.fillText(line, 0, at);
    g.restore();
  }
}
