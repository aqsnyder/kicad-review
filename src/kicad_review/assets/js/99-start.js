// Puts the page together and starts it.

const CHECKED = {done: "checked", stale: "out of date", failed: "failed", missing: "missing", skipped: "left out"};

// What is needed for a release and was not checked, or no longer counts.
const isLacking = ([, state, , needed]) => needed && state !== "done";

function verdictState() { return allFindings().some(blocks) ? "fail" : D.checked.some(isLacking) ? "warn" : "ok"; }

// The notes file can say that a check is not needed. If it was not done the words say so, as those of the command line do.
function verdictWords() {
  const n = allFindings().filter(blocks).length, all = D.checked.every(([, state]) => ["done", "skipped"].includes(state));
  return {fail: `${plural(n, "finding")} ${n === 1 ? "blocks" : "block"} the release`, warn: "Not everything was checked",
    ok: all ? "Nothing blocks the release" : "Nothing that was checked blocks the release"}[verdictState()];
}

// The answer of the command line says it too: nothing blocks, because somebody has signed it off.
function signedWords() {
  const n = allFindings().filter(f => f.severity === "high" && f.status === "accepted").length;
  return n > 0 && h("p", null, `${plural(n, "finding")} that would block ${n === 1 ? "was" : "were"} signed off.`);
}

const tabs = {
  split: "Side by side", sheets: "Schematic", board: "Board", solid: "3D", studies: "Studies", parts: "Parts",
    changes: "Changes",
};

// The tab with the drawings: both side by side, or the one there is.
const drawings = () => D.board && D.sheets.length ? "split" : D.board ? "board" : "sheets";

function openTab(name) {
  const tab = $(`.tabs [data-tab="${CSS.escape(name)}"]`);
  if (!tab) return;
  S.tab = name;
  $$(".tabs button").forEach(b => b.setAttribute("aria-selected", b === tab));
  tab.scrollIntoView({block: "nearest", inline: "center"});                     // so its neighbours can be seen too
  const flat = ["split", "sheets", "board"].includes(name);
  $("#flat").hidden = !flat;
  $("#flat").className = name;
  for (const page of ["solid", "studies", "parts", "changes"]) $("#" + page).hidden = page !== name;
  emit("tab", name);
  address();
}

// What was checked, and how each of it stands as a colour and in words: red as long as findings that come from it block.
// These lines come first.
function standings() {
  return D.checked.map(line => {
    const [what, state, text, , key] = line;
    const its = allFindings().filter(f => f.severity === "high" && [f.source, ...f.study || []].join() === key.join());
    const n = its.filter(isOpen).length, signed = its.length - n;
    return {what, text, look: n || isLacking(line) ? "fail" : state === "done" ? "ok" : "warn",
      words: [CHECKED[state] || state, n && `${n}\u00a0${n === 1 ? "blocks" : "block"}`, signed
        && `${signed} signed\u00a0off`].filter(Boolean).join(", ")};
  }).sort((a, b) => (b.look === "fail") - (a.look === "fail"));
}

const simplified = () => h("div",
  {class: "simple", title: "KiCad did not draw this. Places and connections are right, fonts and details are not.",
    hidden: true}, "simplified drawing");

function frame() {
  const has = {split: D.board && D.sheets.length, sheets: D.sheets.length, board: D.board, solid: D.board,
    studies: D.studies.length,
    parts: D.parts.length, changes: D.changes};
  const button = (id, text, title, act, kind) => h("button", {id, title, class: kind, onclick: act,
    "aria-label": text && !/[a-z]/i.test(text) ? title : null}, text);
  const zoom = (view, full) => [button(null, "−", "Zoom out (-)", () => view().zoom(1 / 1.4), "zoom"),
    button(null, "+", "Zoom in (+)", () => view().zoom(1.4), "zoom"),
    button(null, "Fit", "Show all of it (0)", () => view().home(true)),
    button(null, "⛶", "Full screen", () => fullScreen(full), "zoom")];
  return [
    h("header", {class: "top"},
      h("div", {class: "brand"},
        h("h1", {title: [fullName(), D.title].filter(Boolean).join("\n")}, D.name,
          D.variant && h("span", {class: "variant"}, ` variant ${D.variant}`)),
        D.rev && h("span", {class: "rev"}, `rev ${D.rev}`),
        button("verdict", "", "What was checked, and what was not", () => tellChecked())),
      h("nav", {class: "tabs", role: "tablist"}, Object.entries(tabs).filter(([k]) => has[k]).map(([k, name]) =>
        h("button", {role: "tab", "data-tab": k, onclick: () => openTab(k)}, name, k === "studies"
          && D.studies.some(x => verdict(x) !== "ok")
          && h("span", {class: `dot ${D.studies.some(x => verdict(x) === "fail") ? "fail" : "warn"}`})))),
      h("div", {class: "right"}, h("div", {id: "search"}), button("saving", "Save", "Save the notes, the page or a list",
        () => tellSaving()),
        button("listing", "Findings", "Show or hide the findings (f)", () => {
          const yes = !listed();
          showList(yes);
          if (!covers()) store.write("list", yes);
        }),
        button("theme", "◐", "Light or dark", () => theme(!document.documentElement.classList.contains("light"))))),
    h("main", null,
      h("section", {class: "stage"},
        h("div", {id: "flat", class: "split"},
          D.sheets.length ? h("div", {id: "sheets", class: "pane"}, h("div", {class: "bar"},
            h("select", {id: "sheet", "aria-label": "Sheet", title: "The sheets of the schematic",
              onchange: e => sheets.open(+e.target.value)},
              D.sheets.map((x, i) => h("option", {value: i, title: x.title},
                `${"\u2003".repeat(depth(i))}${sheetName(i)}`))),
            button("up", "↑", "To the sheet above", () => sheets.open(D.sheets[sheets.now].up)), h("span", {class: "gap"}),
            button(null, "Note", "Click a place on the sheet to write a note about it", () => useTool("note")),
              zoom(() => sheets.view, "sheets")),
          h("div", {class: "view"}), h("div", {class: "readout"}), simplified()) : "",
          h("div", {class: "split-bar", title: "Drag it, or use the arrow keys", tabindex: 0, role: "separator",
            "aria-label": "Room for the sheet and the board"}),
          D.board ? h("div", {id: "board", class: "pane"}, h("div", {class: "bar"},
            ["front", "back", "all"].map(k =>
              h("button", {"data-side": k, title: {front: "The front side only",
                back: "The back side only, seen from behind",
              all: "All copper layers, seen from the front"}[k], onclick: () => board.preset(k)},
                {front: "Front", back: "Back", all: "All"}[k])),
            button("layers", "Layers ▾", "Choose the layers", () => showLayers($("#layer-list").hidden)),
            h("span", {class: "gap"}),
            button("measure", "Measure", "Measure between two points (m)", () => useTool("ruler")),
            button(null, "Note", "Click a place on the board to write a note about it", () => useTool("note")),
              zoom(() => board.view, "board")),
          h("div", {class: "view"}), h("div", {class: "measure"}), h("div", {class: "readout"}), simplified(),
            h("div", {id: "layer-list", class: "menu", hidden: true})) : ""),
        ["solid", "studies", "parts", "changes"].map(id => h("div", {id, class: "sheet-page", hidden: true})),
        h("footer", {id: "about", tabindex: -1, role: "region", "aria-label": "What is selected"})),
      h("aside", {id: "findings", "aria-label": "Findings"})),
    h("div", {id: "toast", role: "status", hidden: true}),
  ];
}

const depth = i => { let n = 0; for (let k = D.sheets[i].up; k >= 0 && n < 20; k = D.sheets[k].up) n++; return n; };

function theme(light) {
  document.documentElement.classList.toggle("light", light);
  store.write("light", light);
  emit("theme");
}

function useTool(name) {
  S.tool = S.tool === name ? null : name;
  emit("tool");
}

function fullScreen(id) {
  if (document.fullscreenElement) document.exitFullscreen();
  else if ($("#" + id).requestFullscreen) $("#" + id).requestFullscreen().catch(() =>
    toast("This browser does not allow full screen here."));
}

// The list of findings stands beside the drawings, on a small screen it covers them.
const listed = () => !document.body.classList.contains("no-list");
const covers = () => getComputedStyle($("#findings")).position === "absolute";

function showList(yes) {
  if (!yes && $("#findings").contains(document.activeElement)) $("#listing").focus();
  document.body.classList.toggle("no-list", !yes);
  $("#listing").setAttribute("aria-expanded", yes);
  const row = yes && $(".finding.active");
  if (row) row.scrollIntoView({block: "nearest"});
}

function showLayers(yes) {
  if (!yes && $("#layer-list").contains(document.activeElement)) $("#layers").focus();
  $("#layer-list").hidden = !yes;
  $("#layers").setAttribute("aria-expanded", yes);
  if (yes) drawLayers();
}

function drawLayers() {
  const groups = {Copper: l => l[2] === "copper", Front: l => l[2] !== "copper" && l[3] === "front",
    Back: l => l[2] !== "copper" && l[3] === "back", Others: l => l[2] !== "copper" && !["front", "back"].includes(l[3])};
  const row = i => {
    const [, name, kind] = D.board.layers[i], copper = kind === "copper";
    return h("div", {class: `layer-row${i === board.top ? " top" : ""}`},
      h("label", null, h("input", {type: "checkbox", checked: board.shown.has(i), onchange: () => board.show_layer(i)}),
        h("span", {class: "swatch", style: {background: board.layers[i].style.color}}), name),
      copper && h("button", {title: "Put this layer on top", onclick: () => board.show([...board.shown, i], i)}, "on top"),
      h("button", {title: "Show only this layer and the edge", onclick: () =>
        board.show([i, ...board.which(l => l[2] === "edge")], copper ? i : board.top)}, "only"));
  };
  renew($("#layer-list"), ...Object.entries(groups).map(([name, mine]) => {
    const some = board.which(l => mine(l) && (l[5] >= 0 || l[2] === "copper"));
    return some.length ? h("div", null, h("h4", null, name), some.map(row)) : "";
  }));
}

function tellChecked() {
  const row = ({look, what, words, text}) => h("tr", {class: look}, h("td", null, h("span", {class: `dot ${look}`})),
    [what, words, text].map(cell => h("td", null, cell)));
  const say = (title, list) => list && list.length ? [h("h3", null, title), h("ul", null, list.map(t => h("li", null, t)))]
    : null;
  dialog(verdictWords(), [
    signedWords(), h("table", {class: "numbers"}, h("tbody", null, standings().map(row))), say("Keep in mind", D.warnings),
      say("Not read from the files", D.unread),
    say("About the notes", D.notes.messages),
    h("h3", null, "This review"), h("dl", null, [["Made", `${when(D.made)} with kicad-review ${D.tool}`],
      ["Drawn by", D.drawn === "kicad" ? `KiCad ${D.kicad}` : "kicad-review itself, simplified"],
      ...D.files.map(f => [f.what === "board" ? "Board" : "Schematic",
        `${f.file}${f.sheets > 1 ? ` and ${plural(f.sheets - 1, "more file")}` : ""}, sha256 ${f.sha256.slice(0, 16)}`]),
      ["Commit", D.git && commitWords()],
      ["Notes", D.notes.copied && `as they were when this page was saved, ${when(D.notes.copied)}`],
      ["Variant", D.variant], ["Size", D.board
        && [`${mm(D.board.box[2] - D.board.box[0], 2)} × ${mm(D.board.box[3] - D.board.box[1], 2)} mm`,
        `${mm(D.board.thickness, 2)} mm thick`, plural(board.copper().length, "copper layer"),
          D.board.finish].filter(Boolean).join(", ")],
    ].filter(([, v]) => v).map(([k, v]) => [h("dt", null, k), h("dd", null, v)])),
  ], [["Close", null], ...allFindings().some(blocks) ? [["Show what blocks", box => {
    box.close();                                        // first, because nothing behind an open window can get the focus
    findings.showBlocking();
  }, "main"]] : []]);
}

function keys(e) {
  const typed = e.target.closest("input:not([type=checkbox]), textarea, select, dialog");
  // A window that was closed a moment ago may still have the focus, but nobody types there any more.
  if (typed && typed.getClientRects().length || e.ctrlKey || e.metaKey || e.altKey) return;
  const act = {
    "/": () => search.input.focus(), j: () => findings.step(1), n: () => findings.step(1), k: () => findings.step(-1),
    m: () => D.board && useTool("ruler"), f: () => $("#listing").click(), Escape: leave,
    0: () => [sheets.view, board.view].forEach(view => view && view.pane.clientWidth && view.home(true)),
  }[e.key];
  if (!act) return;
  e.preventDefault();
  act();
}

// Esc ends one thing after the other: the tool, what covers the drawings, and what is selected.
function leave() {
  if (S.tool) useTool(S.tool);
  else if (D.board && !$("#layer-list").hidden) showLayers(false);
  else if (covers() && listed()) showList(false);
  else if (S.sel) select(null);
}

// The bar between the two drawings, which stand side by side or one above the other. It is dragged, or moved with the arrow
// keys.
function splitter() {
  const bar = $(".split-bar"), flat = $("#flat"), lies = () => bar.offsetWidth > bar.offsetHeight;
  const put = percent => {
    percent = clamp(percent, 15, 85);
    flat.style.setProperty("--left", `${percent.toFixed(1)}%`);
    bar.setAttribute("aria-valuenow", Math.round(percent));
  };
  bar.addEventListener("pointerdown", e => bar.setPointerCapture(e.pointerId));
  bar.addEventListener("pointermove", e => {
    if (!bar.hasPointerCapture(e.pointerId)) return;
    const r = flat.getBoundingClientRect();
    put(100 * (lies() ? (e.clientY - r.top) / r.height : (e.clientX - r.left) / r.width));
  });
  bar.addEventListener("keydown", e => {
    const step = {ArrowLeft: -3, ArrowUp: -3, ArrowRight: 3, ArrowDown: 3}[e.key];
    if (!step) return;
    e.preventDefault();
    put(+bar.getAttribute("aria-valuenow") + step);
  });
  new ResizeObserver(() => bar.setAttribute("aria-orientation", lies() ? "horizontal" : "vertical")).observe(bar);
  put(50);
}

async function begin() {
  if (typeof DecompressionStream === "undefined")
    throw new Error("this browser is too old for the page: use a current Edge, Chrome, Firefox or Safari");
  if (document.readyState === "loading") await new Promise(go => document.addEventListener("DOMContentLoaded", go));
  own = document.documentElement.cloneNode(true);
  const hash = location.hash;                // before the page writes its own
  await load();
  document.documentElement.classList.toggle("light", store.read("light",
    matchMedia("(prefers-color-scheme: light)").matches) === true);
  notes.start();
  $("#app").replaceChildren(...frame().flat(3).filter(Boolean));
  showList(!covers() && store.read("list", true));
  on("select", (sel, from) => {
    tellAbout();
    if (sel && from === "list" && covers()) showList(false);
  });
  on("tab", () => { if (!S.sel) tellAbout(); });
  on("findings", () => { tellHead(); if (S.sel && S.sel.kind === "finding") tellAbout(); });
  let hush = () => {};
  on("tool", () => {
    document.body.dataset.tool = S.tool || "";
    hush();
    if (S.tool === "note") hush = toast("Click the place the note is about.");
    if ($("#measure")) { $("#measure").setAttribute("aria-pressed", S.tool === "ruler"); S.tool === "ruler" ? ruler.tell()
      : ($("#board .measure").textContent = "", ruler.stop()); }
  });
  on("layers", () => {
    $$("#board [data-side]").forEach(b => b.setAttribute("aria-pressed", board.is_preset(b.dataset.side)));
    if (!$("#layer-list").hidden) drawLayers();
  });
  on("sheet", i => {
    $("#sheet").value = i;
    $("#up").disabled = D.sheets[i].up < 0;
    if (S.sel) tellAbout();
    address();
  });
  if (D.board) board.start($("#board .view"));
  if (D.sheets.length) sheets.start($("#sheets .view"));
  search.start($("#search"));
  findings.start($("#findings"));
  if (D.studies.length) studies.start($("#studies"));
  if (D.parts.length) partsList.start($("#parts"));
  if (D.board) solid.start($("#solid"));
  if (D.changes) changes.start($("#changes"));
  splitter();
  openTab(drawings());
  tellHead();
  document.addEventListener("keydown", keys);
  document.addEventListener("focusin", e => {              // a browser is content if only a corner of it can be seen
    if (e.target.matches(":focus-visible")) e.target.scrollIntoView({block: "nearest", inline: "nearest"});
  });
  // The wheel of a mouse pushes a row of buttons that is longer than the window to the side.
  document.addEventListener("wheel", e => {
    const row = e.target.closest(".tabs, .acts, .bar");
    if (row && !e.deltaX) row.scrollLeft += e.deltaY;
  }, {passive: true});
  document.addEventListener("pointerdown", e => {
    if (D.board && !$("#layer-list").hidden && !e.target.closest("#layer-list, #layers")) showLayers(false);
  });
  // A list that was opened with the mouse gives the keys back to the page.
  document.addEventListener("change", () => {
    const field = document.activeElement;
    if (field.matches("select:not(:focus-visible)")) field.blur();
  });
  addEventListener("hashchange", () => follow());
  addEventListener("beforeprint", toPaper);
  if (hash.length > 1) follow(hash);
  if (notes.news) toast(...notes.news);
}

function tellHead() {
  const n = notes.unsaved();
  $("#verdict").className = verdictState();
  $("#verdict").replaceChildren(h("span", {class: `dot ${verdictState()}`}), verdictWords());
  $("#saving").replaceChildren("Save", n
    ? h("span", {class: "badge", title: `${plural(n, "change")} not in a notes file yet`}, n) : "");
}

// For tests, and for whoever wants to drive the page from the browser's console.
window.kicadReview = {
  get data() { return D; }, get selected() { return S.sel; }, get tab() { return S.tab; },
    get findings() { return allFindings(); }, notes, board, sheets, solid, studies, ruler, readToml, writeToml,
  select, selectNet, selectPart, selectFinding, openTab, follow, issueText,
  ready: begin().catch(e => {
    $("#app").replaceChildren(h("p", {class: "wait"}, `This review cannot be opened: ${e.message}.`));
    throw e;
  }),
};
