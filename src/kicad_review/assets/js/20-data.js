// The review as the tool wrote it (see pagedata.py for the order of the packed fields), and quick ways into it.

let D;                                     // the review
const at = {                               // what belongs together, by number
  refs: new Map(),                         // reference -> [part]
  nets: new Map(),                         // full net name -> net
  fpPads: [],                              // footprint -> [pad]
  netPads: [], netTracks: [], netVias: [], netZones: [], netDrawn: [], netPins: [],
  netSheets: [],                           // net -> Set of sheets
};

async function load() {
  if (!$("#end")) throw new Error("the file is not complete. Fetch it again");
  try {
    const stream = new Blob([unpack64($("#heavy").textContent)]).stream().pipeThrough(new DecompressionStream("gzip"));
    D = {...JSON.parse($("#data").textContent), ...JSON.parse(await new Response(stream).text())};
  } catch (e) { throw new Error("the file is damaged. Fetch it again", {cause: e}); }
  index();
}

function unpack64(text) {
  if (Uint8Array.fromBase64) return Uint8Array.fromBase64(text);
  const raw = atob(text), out = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
  return out;
}

function index() {
  const list = () => D.nets.map(() => []);
  Object.assign(at, {netPads: list(), netTracks: list(), netVias: list(), netZones: list(), netDrawn: list(),
    netPins: list(), netSheets: D.nets.map(() => new Set())});
  D.nets.forEach((n, i) => at.nets.set(n[0], i));
  D.parts.forEach((p, i) => {
    at.refs.has(p.ref) ? at.refs.get(p.ref).push(i) : at.refs.set(p.ref, [i]);
    p.pins.forEach(pin => at.netPins[pin[2]].push([i, pin[0]]));
  });
  if (D.board) {
    at.fpPads = D.board.fps.map(() => []);
    D.board.pads.forEach((p, i) => { at.fpPads[p[0]].push(i); at.netPads[p[2]].push(i); });
    D.board.tracks.forEach((t, i) => at.netTracks[t[0]].push(i));
    D.board.vias.forEach((v, i) => at.netVias[v[0]].push(i));
    D.board.zones.forEach((z, i) => { if (!z[4]) at.netZones[z[0]].push(i); });
    D.board.drawn.forEach((d, i) => at.netDrawn[d[0]].push(i));
  }
  D.sheets.forEach((sheet, i) => {
    const seen = net => net && at.netSheets[net].add(i);
    sheet.wires.forEach(w => seen(w[0]));
    sheet.syms.forEach(y => y[6].forEach(pin => seen(pin[1])));
    sheet.power.forEach(p => seen(p[0]));
    sheet.labels.forEach(l => seen(l[0]));
    sheet.boxes.forEach(b => b[6].forEach(pin => seen(pin[0])));
  });
}

// What is reviewed: "motor, variant Light, rev B".
const fullName = () => [D.name, D.variant && `variant ${D.variant}`, D.rev && `rev ${D.rev}`].filter(Boolean).join(", ");

// A file that differs has been changed since, or lies where no commit of this repository has it, as in a submodule.
const commitWords = () => D.git.commit.slice(0, 10)
  + (D.git.dirty ? ", but not every file of the design is as it is there" : "");

// The same as the beginning of the name of a file, by the rule of project.py: "motor_Light".
const fileName = () => [D.name, D.variant.replace(/[<>:"/\\|?*\x00-\x1f]/g, "_")].filter(Boolean).join("_");

const netName = net => D.nets[net][0];                        // as the files have it: "/VPP{slash}MCLR"
const netFull = net => D.nets[net][4] || D.nets[net][0];      // as KiCad shows it: "/VPP/MCLR"
const netShort = net => net ? D.nets[net][3] ? "not connected" : D.nets[net][1] : "no net";
const layerName = layer => layer >= 0 ? D.board.layers[layer][1] : "";
const sheetName = i => `${D.sheets[i].page ? D.sheets[i].page + " · " : ""}${D.sheets[i].name}`;

// How people may write a net, as in text.py: as KiCad shows it, with or without its marks for a bar ("~{RST}") and the
// first "/", or only the last part of the name.
function spellings(net) {
  const full = netFull(net), plain = full.replace(/~\{([^{}]*)\}/g, "~$1").replace(/[\^_]\{([^{}]*)\}/g, "$1");
  return [D.nets[net][1], full, plain, full.replace(/^\/+/, ""), plain.replace(/^\/+/, "")];
}

// The net of this name in the files, else all nets that people may call so.
const netsCalled = name => at.nets.has(name) ? [at.nets.get(name)]
  : D.nets.map((n, i) => i).filter(i => i && spellings(i).includes(name));

// The pin of a part: [number, name, net, type].
const pinOf = (part, number) => D.parts[part].pins.find(p => p[0] === number);
const onBack = part => part.fp >= 0 && !!D.board.fps[part.fp][4];

// Parts in the order people count them: R2 before R10.
const byRef = new Intl.Collator("en", {numeric: true, sensitivity: "base"}).compare;
