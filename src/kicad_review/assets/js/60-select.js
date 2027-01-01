// What is selected, and the bar at the bottom that tells about it.
//
// A selection is {kind, parts, pins: [[part, number], ...], nets, places}, and for some kinds there is more to it:
//   part;  net: net;  pin: part, pin, net;  finding: finding (its id);  place: title, back (the tab to go back to, if any)
// Who selects something gives what it knows, and `complete` adds the rest.

const S = {sel: null, tool: null, tab: "split", wide: false};
const NOTHING = {parts: [], pins: [], nets: [], places: []};
const onDrawing = () => ["split", "sheets", "board", "solid"].includes(S.tab);   // does the tab show the design itself?

function complete(sel) {
  if (sel.kind === "net") return {...NOTHING, ...sel, nets: [sel.net]};
  if (sel.kind !== "pin") return {...NOTHING, ...sel};
  const net = sel.net ?? (pinOf(sel.part, sel.pin) || [])[2] ?? 0;
  return {...NOTHING, ...sel, net, nets: net ? [net] : [], parts: [sel.part], pins: [[sel.part, sel.pin]]};
}

// from: the drawing it was clicked in, which then stays as it is. The others go there, also those that are hidden now.
function select(what, from = "") {
  const sel = S.sel = what && complete(what);
  if (sel && !onDrawing()) openTab(drawings());
  const holding = sel && from !== "sheets" ? sheets.holding(sel) : [];
  if (holding.length && !holding.includes(sheets.now)) sheets.open(holding[0]);
  // What is clicked on the board can be seen there, also on a layer that is only lent. Only a finding may need another one.
  if (D.board && (from !== "board" || !sel || sel.kind === "finding")) board.lend(sel);
  emit("select", sel, from);
  if (sel && D.board && from !== "board") board.view.reveal(board.box(sel));
  if (sel && D.sheets.length && from !== "sheets") sheets.view.reveal(sheets.box(sel));
  address();
}

const selectNet = (net, from) => select({kind: "net", net}, from);
const selectPart = (part, from) => select({kind: "part", parts: [part]}, from);

function selectFinding(id, from = "") {
  const f = findingCalled(id);
  if (f) select({kind: "finding", finding: id, parts: f.parts, pins: f.pins, nets: f.nets, places: f.places}, from);
}

// ---- links into the page: #ref=U3, #net=/CM5/SDA, #finding=..., #sheet=/CH2/, #tab=parts
function address() {
  const {sel} = S, one = [];
  if (S.tab !== "split") one.push(["tab", S.tab]);
  if (sel && sel.kind === "finding") one.push(["finding", sel.finding]);
  else if (sel && sel.kind === "net") one.push(["net", netName(sel.net)]);
  else if (sel && sel.kind === "pin") one.push(["ref", `${D.parts[sel.part].ref}.${sel.pin}`]);
  else if (sel && sel.parts.length === 1) one.push(["ref", D.parts[sel.parts[0]].ref]);
  else if (sheets.now > 0) one.push(["sheet", D.sheets[sheets.now].path]);
  const hash = one.map(([k, v]) => `${k}=${encodeURIComponent(v).replaceAll("%2F", "/")}`).join("&");
  try { history.replaceState(null, "", "#" + hash); } catch { /* not allowed here */ }
}

// Copies the link to a finding, for somebody else. The folders of this computer are of no use to anybody there, so of a
// page that is a file only its name is copied.
function copyLink(f) {
  address();
  if (location.protocol !== "file:") copy(location.href, "Link");
  else copy(location.pathname.split("/").at(-1) + location.hash, "Link",
    `It works for everybody who has the page${f.note && !notes.inPage(f.id) ? " with this note in it" : ""}.`);
}

// Goes where an address leads. What is wrong with one is told, and none keeps the page from opening.
function follow(hash = location.hash) {
  try { lead(new URLSearchParams(hash.replace(/^#/, "").replaceAll("+", "%2B"))); } catch (e) {
    console.error(e);
    toast("This link does not fit this review.");
  }
}

function lead(all) {
  const has = k => all.has(k), its = k => all.get(k).trim();      // a link from a mail may end with the end of its line
  if (has("tab")) openTab(its("tab"));
  if (has("sheet")) {
    const i = D.sheets.findIndex(x => [x.path, x.name, x.page].includes(its("sheet")));
    if (i < 0) toast(`There is no sheet ${its("sheet")} in this review.`);
    else has("tab") ? sheets.open(i) : toSheet(i);
  }
  if (has("finding")) {
    if (findingCalled(its("finding"))) selectFinding(its("finding"));
    else toast(`There is no finding ${its("finding")} in this review any more.`);
  } else if (has("net")) {
    const some = netsCalled(its("net"));
    if (some.length > 1) toast(`${some.length} nets are called ${its("net")}. `
      + `The link needs the full name of one, such as ${netFull(some[0])}.`);
    else if (some[0] > 0) selectNet(some[0]);
    else toast(`There is no net ${its("net")} in this review.`);
  } else if (has("ref")) {
    const [, ref, pin] = its("ref").match(/^(.*?)(?:\.([^.]+))?$/s), whole = at.refs.get(its("ref"));
    const some = whole || at.refs.get(ref);
    if (!some) toast(`There is no part ${its("ref")} in this review.`);
    else if (!whole && pin && pinOf(some[0], pin)) select({kind: "pin", part: some[0], pin});
    else select({kind: "part", parts: some});
  }
}

// ---- the bar that tells about it
const chip = (text, act, title, kind = "") => h("button", {class: `chip ${kind}`, onclick: act, title}, text);
const netChip = net => net && !D.nets[net][3] ? chip(netShort(net), () => selectNet(net), netFull(net), "net")
  : h("span", {class: "quiet"}, netShort(net));
const atPlace = ([x, y, layer]) => h("span", {class: "quiet"},
  `x ${mm(x, 2)}, y ${mm(y, 2)} mm${layer >= 0 ? `, ${layerName(layer)}` : ""}`);
const partChip = part => chip(D.parts[part].ref || "(no reference)", () => selectPart(part), D.parts[part].value, "part");

// The first n of a list, with "Show more" nearly all of them, and how many more there are.
function firstOf(n, list, make, most = 400) {
  const shown = S.wide ? most : n;
  return [list.slice(0, shown).map(make), list.length > shown
    && h("span", {class: "quiet"}, `and ${list.length - shown} more`)];
}

// Leads to a sheet, in the tab with the sheets if the present one shows none.
function toSheet(i) {
  if (!["split", "sheets"].includes(S.tab)) openTab("sheets");
  sheets.open(i);
}

function sheetLinks(sel) {
  const holding = sheets.holding(sel);
  return holding.length > 0 && h("span", {class: "where"}, holding.length === 1 ? "On sheet " : "On sheets ",
    holding.map(i => chip(sheetName(i), () => { toSheet(i); sheets.view.reveal(sheets.box(S.sel)); }, D.sheets[i].path,
      i === sheets.now ? "here" : "")));
}

function findingsOf(sel) {
  const mine = allFindings().filter(f => f.id !== sel.finding && f.status !== "fixed"
    && (sel.kind === "net" ? f.nets.includes(sel.net)
    : sel.kind === "pin" ? f.pins.some(p => p[0] === sel.part && p[1] === sel.pin) || !f.pins.length
      && f.parts.includes(sel.part)
      : sel.parts.some(p => f.parts.includes(p)))).sort((a, b) => orderOf(a) - orderOf(b));
  return mine.length > 0 && h("span", {class: "where"}, `${plural(mine.length, "finding")}: `, firstOf(4, mine, f =>
    chip(f.title.length > 60 ? f.title.slice(0, 58) + "…" : f.title, () => selectFinding(f.id), f.title,
      isOpen(f) ? f.severity : "quiet"), 12));
}

// What there is to tell about a selection: its title, and then the lines, the most important first, because the last ones
// may be cut off.
const about = {
  part(sel) {
    if (sel.parts.length > 1) {
      return [h("h3", null, plural(sel.parts.length, "part")), h("div", {class: "chips"}, sel.parts.map(partChip))];
    }
    const p = D.parts[sel.parts[0]];
    const flags = [p.dnp && "not fitted", p.nobom && "not in the parts list", p.fp < 0 && "not on the board",
      onBack(p) && "on the back", !p.syms.length && "not in the schematic"].filter(Boolean);
    return [
      h("h3", null, p.ref || "(no reference)", " ", h("small", null, p.value),
        flags.map(f => h("span", {class: "flag"}, f))),
      h("p", {class: "facts"}, sheetLinks(sel), findingsOf(sel)),
      h("p", null, [p.description, p.lib].filter(Boolean).join(" · "), p.datasheet && p.datasheet !== "~"
        ? [" · ", link(p.datasheet, /^https?:/.test(p.datasheet) ? "Datasheet" : p.datasheet)] : null),
      h("details", {open: S.wide}, h("summary", null,
        `${plural(p.pins.length, "pin")}${Object.keys(p.fields).length ? " and fields" : ""}`),
        pinTable(sel.parts[0]), h("dl", null, Object.entries(p.fields).filter(([, v]) => v)
          .map(([k, v]) => [h("dt", null, k), h("dd", null, link(v))]))),
    ];
  },
  pin(sel) {
    const p = D.parts[sel.part], pin = pinOf(sel.part, sel.pin) || [sel.pin, "", sel.net, ""];
    return [
      h("h3", null, `${p.ref || "(no reference)"} pin ${sel.pin}`, " ", h("small", null, pin[1])),
      h("p", {class: "facts"}, "Net", netChip(sel.net), pin[3] && h("span", {class: "quiet"}, pin[3].replaceAll("_", " ")),
        "of", partChip(sel.part), p.value, onBack(p) && h("span", {class: "flag"}, "on the back"), sheetLinks(sel),
        findingsOf(sel)),
      h("details", {open: S.wide}, h("summary", null, plural(p.pins.length, "pin")), pinTable(sel.part, sel.pin)),
    ];
  },
  net(sel) {
    const name = netFull(sel.net), kind = D.nets[sel.net][2], pins = at.netPins[sel.net];
    const widths = [...new Set(at.netTracks[sel.net].map(i => D.board.tracks[i][2]))].sort((a, b) => a - b);
    const layers = [...new Set(at.netTracks[sel.net].map(i => D.board.tracks[i][1]))].sort((a, b) => a - b);
    const zones = at.netZones[sel.net].map(i => D.board.zones[i][3]).filter(filled => filled !== 2);          // no teardrops
    const empty = zones.filter(filled => !filled).length;
    const wide = widths.length > 4 ? `${mm(widths[0])} to ${mm(widths.at(-1))}` : widths.map(w => mm(w)).join(", ");
    return [
      h("h3", null, netShort(sel.net), " ", h("small", null, name === netShort(sel.net) ? "" : name), kind
        && h("span", {class: "flag"}, `class ${kind}`)),
      h("p", null, D.board ? at.netTracks[sel.net].length || at.netVias[sel.net].length || at.netZones[sel.net].length
        ? `${plural(at.netPads[sel.net].length, "pad")}, ${plural(at.netVias[sel.net].length, "via")}`
          + (wide && `, tracks ${D.board.lengths[sel.net]} mm long, ${wide} mm wide on `
            + layers.map(layerName).join(", "))
          + (zones.length ? `, ${plural(zones.length, "zone")}` : "")
          + (empty ? ` (${empty} not filled)` : "")
        : `${plural(at.netPads[sel.net].length, "pad")}, no copper between them` : ""),
      h("p", {class: "facts"}, sheetLinks(sel), findingsOf(sel)),
      h("div", {class: "chips"}, firstOf(60, pins, ([part, pin]) => chip(`${D.parts[part].ref}.${pin}`,
        () => select({kind: "pin", part, pin}), `${D.parts[part].value} ${(pinOf(part, pin) || [])[1] || ""}`))),
    ];
  },
  finding(sel) { return aboutFinding(findingCalled(sel.finding), sel); },
  place(sel) {
    return [
      h("h3", null, sel.title),
      h("p", {class: "facts"}, firstOf(12, sel.parts, partChip), firstOf(8, sel.nets, netChip),
        firstOf(2, sel.places, atPlace), sheetLinks(sel)),
    ];
  },
};

function pinTable(part, chosen = null) {
  return h("table", {class: "pins"}, h("tbody", null, D.parts[part].pins.map(([number, name, net]) =>
    h("tr", {class: number === chosen && "here",
      onclick: e => { if (!e.target.closest(".net")) select({kind: "pin", part, pin: number}); }},
      h("td", null, number), h("td", null, name), h("td", null, netChip(net))))));
}

// Where nothing can be clicked to select it, the bar is there only as long as something is selected.
function tellAbout() {
  const {sel} = S, box = $("#about"), idle = !sel && !onDrawing();
  if (idle && box.contains(document.activeElement)) $(".tabs [aria-selected=true]").focus();
  box.hidden = idle;
  S.wide = S.wide && !!sel;                                                     // "Show more" ends with the selection
  box.classList.toggle("wide", S.wide);
  if (!sel) {
    renew(box, h("p", {class: "quiet"}, D.board && D.sheets.length
      ? "Click a part, a pin, a wire or a track to see it on the sheet and on the board. "
        + "Click again at the same place for what lies below."
      : "Click a part, a pin or a net to see what belongs to it."));
    return;
  }
  const [title, ...more] = about[sel.kind](sel), f = sel.kind === "finding" && findingCalled(sel.finding);
  renew(box, h("header", null, title, h("div", {class: "acts"}, f ? findingActs(f) : sel.kind === "place"
    ? sel.back && h("button", {onclick: () => openTab(sel.back)},
      sel.back === "changes" ? "Back to the changes" : "Back to the study")
    : h("button", {onclick: () => emit("note", sel), title: "Write a review note about this"},
      "Add note"),
    h("button", {"data-id": "more", onclick: () => { S.wide = !S.wide; tellAbout(); }},
      S.wide ? "Show less" : "Show more"),
    h("button", {class: "x", title: "Select nothing (Esc)", "aria-label": "Select nothing", onclick: () => select(null)},
      "✕"))), h("div", {class: "tell"}, more));
}
