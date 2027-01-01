// The list of findings: grouped by kind, filtered, and worked through one by one.

const WORD = {high: "Blocks", medium: "Look at it", low: "Minor"};
const FROM = {drc: "Design rules", erc: "Electrical rules", parity: "Board against schematic", study: "Studies",
  check: "Checks",
  note: "Notes"};
const NEXT = {high: 0, medium: 1, low: 2};

// What the tool found, with what was decided here since, and the notes.
const allFindings = () => notes.list;
const findingCalled = id => allFindings().find(f => f.id === id);
const isOpen = f => f.status === "open";
const toBeFixed = f => isOpen(f) && !!f.decision && f.decision.decision === "fix";
const blocks = f => f.severity === "high" && isOpen(f);
const orderOf = f => NEXT[f.severity] + (isOpen(f) ? 0 : 5);          // the worst first, what is signed off last

const findings = {
  words: "", only: null, from: null, done: false,                 // the filter. only: the severity that is shown alone
  open: new Set(),                                                // the groups that are unfolded
  ids: [], last: null, order: [],             // the list as it is shown, the one chosen last, and the list as it was then

  start(box) {
    this.head = h("div", {class: "heads"});
    this.rows = h("div", {class: "groups", tabindex: 0, role: "group", "aria-label": "Findings"});
    this.field = h("input", {type: "search", placeholder: "Filter: words, a part, a net",
      "aria-label": "Filter the findings",
      oninput: () => { this.words = this.field.value.trim().toLowerCase(); this.filter(); }});
    box.append(this.head, this.field, this.rows);
    this.rows.addEventListener("keydown", e => {
      if (e.key === "ArrowDown") this.step(1); else if (e.key === "ArrowUp") this.step(-1); else return;
      e.preventDefault();
    });
    on("findings", () => this.draw());
    on("select", () => this.follow());
    let rows = 0;                                       // at the start: what blocks a release, as far as it fits
    for (const g of this.groups(allFindings())) {
      if (g.list.length < 2 || !g.list.some(blocks) || rows && rows + g.list.length > 15) continue;
      this.open.add(g.key);
      rows += g.list.length;
    }
    this.draw();
  },

  // Does a finding pass the filter?
  passes(f, only = this.only) {
    if (only && f.severity !== only || this.from && f.source !== this.from || !this.done && !isOpen(f))
      return false;
    if (!this.words) return true;
    const text = [f.id, f.title, f.text, f.group, f.rule, ...f.parts.map(p => D.parts[p].ref), ...f.nets.map(netFull),
      ...f.places.filter(p => p[3] >= 0).map(p => D.sheets[p[3]].name)].join(" ").toLowerCase();
    return this.words.split(/\s+/).every(w => text.includes(w));
  },

  shown() { return allFindings().filter(f => this.passes(f)); },

  // The findings of each kind together, the worst first. more: what else those of one kind have in common.
  groups(list, more = () => []) {
    const all = new Map();
    for (const f of list) {
      const key = [f.source, f.rule, ...more(f)].join(" ");
      if (!all.has(key)) all.set(key, {key, source: f.source, name: f.group || f.title, list: []});
      all.get(key).list.push(f);
    }
    const worst = g => Math.min(...g.list.map(orderOf));
    return [...all.values()].sort((a, b) => worst(a) - worst(b));
  },

  // Other findings are wanted: from now on the steps go by the new list, if the chosen finding is in it.
  filter() {
    this.draw();
    if (this.ids.includes(this.last)) this.order = this.ids;
  },

  showBlocking() {
    Object.assign(this, {words: "", only: "high", from: null, done: false});
    this.field.value = "";
    this.filter();
    showList(true);
    this.rows.focus({preventScroll: true});
  },

  draw() {
    const all = allFindings(), open = all.filter(isOpen), groups = this.groups(this.shown());
    const count = v => open.filter(f => this.passes(f, v)).length;              // so many a click on the button shows
    const from = [...new Set(all.map(f => f.source))];
    this.ids = groups.flatMap(g => g.list.map(f => f.id));
    renew(this.head,
      ...["high", "medium", "low"].map(v => h("button", {class: `filter ${v}`, "aria-pressed": this.only === v,
        title: this.only === v ? "Only these are shown. Click again to show all"
          : `Show only ${{high: "what blocks the release", medium: "what to look at", low: "what is minor"}[v]}`,
        onclick: () => { this.only = this.only === v ? null : v; this.filter(); }}, `${WORD[v]} ${count(v)}`)),
      h("select", {"aria-label": "Where they come from", onchange: e => { this.from = e.target.value
        || null; this.filter(); }},
        h("option", {value: ""}, "From everywhere"),
          from.map(v => h("option", {value: v, selected: v === this.from}, FROM[v] || v))),
      h("label", null, h("input", {type: "checkbox", checked: this.done,
        onchange: e => { this.done = e.target.checked; this.filter(); }}),
        ` signed off (${all.length - open.length})`));
    renew(this.rows, ...(groups.length ? groups.map(g => this.group(g)) : [h("p", {class: "quiet"}, all.length
      ? "No finding passes the filter." : "There are no findings.")]));
    emit("marks");
  },

  unfolded(g) { return g.list.length === 1 || this.open.has(g.key) || !!this.words; },

  group(g) {
    const one = g.list.length === 1, open = this.unfolded(g), rest = g.list.filter(f => isOpen(f) && !toBeFixed(f));
    const worst = g.list.reduce((a, f) => NEXT[f.severity] < NEXT[a] ? f.severity : a, "low");
    const rows = open ? g.list.slice(0, 300).map(f => this.row(f, one ? g : null)) : [];
    if (one) return h("div", {class: "group one"}, rows);
    return h("div", {class: "group"}, h("button", {class: "name", "aria-expanded": open, onclick: () => {
      this.open.has(g.key) ? this.open.delete(g.key) : this.open.add(g.key);
      this.draw();
    }}, h("span", {class: `dot ${g.list.some(isOpen) ? worst : "done"}`}), h("span", {class: "title"}, g.name),
    h("span", {class: "count"}, g.list.length), h("small", null, FROM[g.source] || g.source)), rows,
    open && g.list.length > 300 && h("p", {class: "quiet"}, `${g.list.length - 300} more: use the filter to see them.`),
    open && rest.length > 0 && h("button", {class: "all", onclick: () => decide(rest),
      title: "All that are open, but not those that will be fixed"}, `Sign off all ${rest.length}`));
  },

  row(f, group) {
    const active = !!S.sel && S.sel.finding === f.id;
    return h("button", {class: `finding ${f.status}${active ? " active" : ""}`, "data-id": f.id, "aria-current": active,
      onclick: () => selectFinding(f.id, "list")},
      h("span", {class: `dot ${isOpen(f) ? f.severity : "done"}`, title: WORD[f.severity]}),
        h("span", {class: "title"}, f.title),
      f.status !== "open" && h("small", null, f.status === "fixed" ? "fixed" : "accepted"),
      toBeFixed(f) && h("small", null, "to be fixed"),
      f.old && h("small", null, "open again"),
      group && h("small", null, FROM[group.source] || group.source));
  },

  // The finding after or before the one that was chosen last. That one may have left the list meanwhile, because it was
  // signed off: so the way goes by the list as it was then, to the next one that is still there.
  step(by) {
    const way = by > 0 ? this.order : this.order.toReversed(), i = way.indexOf(this.last);
    const next = [...way.slice(i + 1), ...way.slice(0, i + 1)].find(id => this.ids.includes(id));
    if (this.ids.length) selectFinding(next || this.ids.at(by > 0 ? 0 : -1), "list");
  },

  follow() {
    const id = S.sel && S.sel.finding, rowOf = () => $(`[data-id="${CSS.escape(id)}"]`, this.rows);
    $$(".finding.active", this.rows).forEach(n => { n.classList.remove("active"); n.setAttribute("aria-current", false); });
    if (!this.ids.includes(id)) return;
    Object.assign(this, {last: id, order: this.ids});
    if (!rowOf()) { const f = findingCalled(id); this.open.add(`${f.source} ${f.rule}`); this.draw(); }
    const row = rowOf();
    if (!row) return;                                   // one of the many that a group does not show
    row.classList.add("active");
    row.setAttribute("aria-current", true);
    row.scrollIntoView({block: "nearest"});
    if (this.rows.contains(document.activeElement)) row.focus({preventScroll: true});
  },
};

// The findings that get a mark on the sheets and the board: those that have a row of their own in the list now. So
// unfolding a group shows where its findings are, and folding it clears the drawings. Of very many the worst are taken.
// What comes later lies on top: the worst above the others, and the chosen one, which is always there, above all.
function marked() {
  const chosen = S.sel && S.sel.finding && findingCalled(S.sel.finding);
  const some = findings.groups(findings.shown()).flatMap(g => findings.unfolded(g) ? g.list : []);
  return [...some.filter(f => f !== chosen).slice(0, 400).reverse(), ...(chosen ? [chosen] : [])];
}

// What there is to tell about a finding besides its title, in the bar and on paper.
const told = f => [
  f.text && h("p", {class: "long"}, f.text),
  f.advice && h("p", {class: "long"}, h("b", null, "What to do: "), f.advice),
  f.decision && f.status !== "fixed" && h("p", {class: "said"}, saidBy(f.decision)),
  f.old && h("p", {class: "said"}, `Open again: ${f.old.by} accepted it when it said “${f.old.said}” (${f.old.reason}).`),
];

function aboutFinding(f, sel) {
  if (!f) return [h("p", {class: "quiet"}, "This finding is gone.")];
  const place = f.places[0], tag = isOpen(f) ? WORD[f.severity].toLowerCase() : f.status;
  return [
    h("h3", null, h("span", {class: `dot ${isOpen(f) ? f.severity : "done"}`}), f.title, " ",
      h("span", {class: "flag"}, tag)),
    h("p", {class: "facts"}, firstOf(12, f.parts, partChip), firstOf(6, f.nets, netChip), sheetLinks(sel),
      place && place[3] < 0 && atPlace(place), f.note && h("span", {class: "quiet"}, writtenBy(f.note)),
      h("span", {class: "id"}, f.id)),
    told(f),
  ];
}

// What can be done with a finding.
function findingActs(f) {
  const note = f.source === "note";
  return [
    h("button", {onclick: () => findings.step(-1), title: "The finding before (k)"}, "‹ Back"),
    h("button", {onclick: () => findings.step(1), title: "The next finding (j)"}, "Next ›"),
    note && h("button", {onclick: () => writeNote(f.note)}, "Edit"),
    note && isOpen(f) && h("button", {onclick: () => setNote(f, "fixed")}, "Fixed"),
    isOpen(f) && !toBeFixed(f) ? [h("button", {class: note ? "" : "main", onclick: () => decide([f])}, "Accept …"),
      !note && h("button", {onclick: () => decide([f], "fix")}, "To be fixed …")]
      : h("button", {onclick: () => f.status === "fixed" ? setNote(f, "open") : undecide(f)}, "Open again"),
    note && h("button", {class: "danger", onclick: () => dropNote(f)}, "Delete"),
    f.study && h("button", {onclick: () => { openTab("studies"); studies.show(f.study[0], f.study[1]); }}, "Study"),
    h("button", {onclick: () => copyLink(f)}, "Copy link"),
  ];
}
