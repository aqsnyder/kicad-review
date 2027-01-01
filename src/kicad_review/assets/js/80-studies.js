// The studies of kicad-physics and kicad-spice: their numbers, limits and pictures.

const STATE = {passed: "Passed", failed: "Failed", measured: "Measured, no limits", error: "Did not finish",
  missing: "Never run", unreadable: "Cannot be read"};
const stateOf = x => x.guessed && x.state === "passed" ? "Passed with guessed models" : STATE[x.state] || x.state;
const verdict = x => ({passed: x.guessed || x.stale.length ? "warn" : "ok", measured: "warn"})[x.state] || "fail";

const studies = {
  now: 0,

  start(box) {
    this.list = h("nav", {class: "studies", "aria-label": "Studies"});
    this.body = h("div", {class: "study"});
    box.append(this.list, this.body);
    this.open(Math.max(0, D.studies.findIndex(x => verdict(x) === "fail")));
    on("findings", () => { const top = this.body.scrollTop; this.open(this.now); this.body.scrollTop = top; });
  },

  show(tool, name) {
    const i = D.studies.findIndex(x => x.tool === tool && x.name === name);
    if (i >= 0) this.open(i);
  },

  open(i) {
    this.now = i;
    const tools = [...new Set(D.studies.map(x => x.tool))];
    renew(this.list, ...tools.flatMap(tool => [h("h4", null, tool), ...D.studies.map((x, k) => x.tool === tool
      && h("button", {class: k === i && "active", "aria-current": k === i, onclick: () => this.open(k)},
        h("span", {class: `dot ${verdict(x)}`}), x.title,
        h("small", null, stateOf(x) + (x.stale.length ? ", out of date" : "")))).filter(Boolean)]));
    const x = D.studies[i];
    if (!x) return;
    const its = allFindings().filter(f => f.decision && (f.study || []).join() === [x.tool, x.name].join());
    this.body.replaceChildren(
      h("h2", null, x.title, " ", h("span", {class: `state ${verdict(x)}`}, stateOf(x))),
      x.stale.length ? h("p", {class: "warn"},
        `Out of date: ${x.stale.join(", ")} changed since this study was made. Run it again.`) : "",
      ...its.map(f => h("p", {class: "remark"}, `${f.title}: ${saidBy(f.decision)}`)),
      x.reason ? h("p", {class: "long"}, x.reason) : "",
      ...x.notes.map(n => h("p", {class: "remark"}, n)),
      ...x.tables.map(t => this.table(t)),
      x.pictures.length ? h("div", {class: "pictures"},
        x.pictures.map(([name, src]) => h("button", {title: "Show it large", onclick: () => this.large(name, src)},
        h("img", {src, alt: name, loading: "lazy"}), h("span", null, name)))) : "",
      h("p", {class: "quiet"}, [x.version ? `${x.tool} ${x.version}` : x.tool, x.made
        && when(x.made)].filter(Boolean).join(", ")));
    this.body.scrollTop = 0;
  },

  table([title, columns, rows]) {
    const places = rows.some(r => r[2] || r[3].length || r[4].length);
    return h("div", {class: "scroll"}, h("table", {class: "numbers"}, title && h("caption", null, title),
      h("thead", null, h("tr", null, h("th", {class: "narrow"}), columns.map(c => h("th", null, c)), places && h("th"))),
      h("tbody", null, rows.map(r => {
        const [cells, state, place, parts, nets] = r;
        return h("tr", {class: state}, h("td", null, state && h("span",
          {class: `dot ${state}`, title: {ok: "in order", fail: "outside its limit", warn: "look at it"}[state]})),
          cells.map(c => h("td", null, c)), places && h("td", null, place || parts.length || nets.length
            ? h("button", {onclick: () => select({kind: "place", back: "studies", parts, nets, places: place ? [place] : [],
              title: [title, cells[0]].filter(Boolean).join(": ")})}, "Show") : ""));
      }))));
  },

  large(name, src) { dialog(name, [h("img", {class: "large", src, alt: name})], [["Close", null]]); },
};
