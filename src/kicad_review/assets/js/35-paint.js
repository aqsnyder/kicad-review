// KiCad's pictures and our shapes as drawings.

// One picture (see picture.py) as a group. What has the layer's own colour takes the `color` of the group.
function paint(picture) {
  const colour = c => c === "layer" ? "currentColor" : c;
  const group = s("g", {"stroke-linecap": "round", "stroke-linejoin": "round"});
  for (const [x, y, w, height, href] of picture.images || []) {
    if (/^data:image\/(png|jpeg);base64,/.test(href)) group.append(s("image", {x, y, width: w, height, href,
      preserveAspectRatio: "none"}));
  }
  for (const [style, d] of picture.runs) {
    const [fill, fillOpacity, line, lineOpacity, width, dash, kind] = picture.styles[style];
    group.append(s("path", {d, class: kind, fill: colour(fill), "fill-opacity": fillOpacity < 1 && fillOpacity,
      stroke: line !== "none" && colour(line), "stroke-opacity": lineOpacity < 1 && lineOpacity,
      "stroke-width": line !== "none" && width / 1000, "stroke-dasharray": dash}));
  }
  for (const text of picture.texts || []) {
    const [x, y, size, angle, align, , bold, italic, mirror, fill] = text;
    group.append(s("text", {transform: `translate(${x} ${y}) rotate(${-angle})${mirror ? " scale(-1 1)" : ""}`,
      "font-size": size * 1.35, "text-anchor": {left: "start", center: "middle", right: "end"}[align],
      "font-weight": bold && "bold", "font-style": italic && "italic", fill: colour(fill)},
      textLines(text).map(([line, at]) => s("tspan", {x: 0, y: at}, line))));
  }
  return group;
}

// The lines of a text of a picture, each with its height over or under the place of the text: [[line, y], ...].
function textLines([, , size, , , level, , , , , text]) {
  const lines = text.split("\n"), high = size * 1.6, all = high * (lines.length - 1);
  const first = {top: size, middle: (size - all) / 2, bottom: -all}[level];
  return lines.map((line, i) => [line, first + i * high]);
}

// A shape of the data (micrometres) as path data.
function shapePath(shape) {
  const [kind, ...v] = shape;
  if (kind === "c") {
    const [x, y, r] = v, half = `a${r} ${r} 0 1 0 `;
    return `M${x - r} ${y}${half}${2 * r} 0${half}${-2 * r} 0z`;
  }
  if (kind === "p") return outlinePath(v);
  const [x1, y1, x2, y2, width] = v, r = width / 2, long = Math.hypot(x2 - x1, y2 - y1);
  if (long < 1) return shapePath(["c", x1, y1, r]);
  const [u, w] = [(y1 - y2) / long * r, (x2 - x1) / long * r];
  return `M${x1 + u} ${y1 + w}A${r} ${r} 0 0 1 ${x1 - u} ${y1 - w}L${x2 - u} ${y2 - w}A${r} ${r} 0 0 1 ${x2 + u} ${y2 + w}z`;
}

const outlinePath = flat => flat.length < 4 ? "" : `M${flat[0]} ${flat[1]}L${flat.slice(2).join(" ")}z`;
const boxPath = b => `M${b[0]} ${b[1]}H${b[2]}V${b[3]}H${b[0]}z`;

// The way of a track, [.., x1, y1, x2, y2] or an arc through a middle point, as path data.
function trackPath(t) {
  if (t.length < 9) return `M${t[3]} ${t[4]}L${t[5]} ${t[6]}`;
  const [ax, ay, bx, by, cx, cy] = t.slice(3);
  const turn = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax);
  if (Math.abs(turn) < 1) return `M${ax} ${ay}L${cx} ${cy}`;
  const [a, b, c] = [Math.hypot(bx - cx, by - cy), Math.hypot(ax - cx, ay - cy), Math.hypot(ax - bx, ay - by)];
  const r = a * b * c / 2 / Math.abs(turn);
  const large = a * a + c * c < b * b ? 0 : 1;               // the middle point sees both ends under a blunt angle or not
  return `M${ax} ${ay}A${r} ${r} 0 ${large} ${turn > 0 ? 1 : 0} ${cx} ${cy}`;
}

function holePath([x, y, w, height, angle]) {
  if (w === height) return shapePath(["c", x, y, w / 2]);
  const r = Math.min(w, height) / 2, half = Math.max(w, height) / 2 - r,
    a = (w > height ? angle : angle + 90) * Math.PI / 180;
  const [dx, dy] = [half * Math.cos(a), -half * Math.sin(a)];
  return shapePath(["o", x - dx, y - dy, x + dx, y + dy, 2 * r]);
}
